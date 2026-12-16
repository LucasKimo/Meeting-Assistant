"""로그인 (docs/06-workspaces-plan.md 1단계).

흐름
----
1. POST /api/v1/auth/login {username, password} → 맞으면 세션을 만들고 쿠키 `mr_session`(HttpOnly)을 줍니다.
2. 이후 모든 /api/ 요청은 `auth_middleware`가 쿠키로 사용자를 찾습니다. 없거나 만료면 401.
   예외: 로그인·로그아웃·내 정보(me는 직접 401을 돌려줌)와 /health.
3. 상태를 바꾸는 요청(POST/PUT/PATCH/DELETE)은 CSRF 검사도 거칩니다.
   - `X-Requested-With: meetcap` 헤더가 있어야 함(다른 사이트의 단순 form POST는 이 헤더를 못 붙임).
   - Origin이 있으면 같은 주소이거나 ALLOWED_ORIGINS 안이어야 함.
4. MCP 서버 같은 프로그램은 `Authorization: Bearer <MCP_API_TOKEN>`으로 들어옵니다(.env에 값이 있을 때만).

첫 계정: 서버 시작 때 계정이 하나도 없고 .env에 ADMIN_PASSWORD가 있으면 ADMIN_USERNAME(기본 admin)으로
사이트 관리자를 만듭니다. 그 뒤로는 DB의 비밀번호를 씁니다.
"""

from __future__ import annotations

import hmac
import re
import sqlite3
from typing import Any

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from shared import auth_store, config, db
from shared.i18n import tr

COOKIE = "mr_session"
CSRF_HEADER = "x-requested-with"
CSRF_VALUE = "meetcap"
_UNSAFE = {"POST", "PUT", "PATCH", "DELETE"}
# 로그인 없이 부를 수 있는 (메서드, 경로). GET /me는 스스로 401을 돌려줍니다(PATCH /me는 로그인 필요).
_PUBLIC = {
    ("POST", "/api/v1/auth/login"),
    ("POST", "/api/v1/auth/logout"),
    ("GET", "/api/v1/auth/me"),
    ("GET", "/api/v1/auth/signup"),
    ("POST", "/api/v1/auth/signup"),
    ("GET", "/health"),
}

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


# ── 시작 ─────────────────────────────────────────────────────


def bootstrap() -> None:
    """계정이 없으면 .env의 관리자 계정을 만들고, 만료된 세션을 정리합니다."""
    with db.connect() as conn:
        auth_store.purge_expired(conn)
        if auth_store.count_users(conn) > 0:
            return
        if not config.ADMIN_PASSWORD:
            print(
                "[auth] No accounts yet. Set ADMIN_PASSWORD (and ADMIN_USERNAME) in .env and restart "
                "to create the first admin; until then nobody can log in."
            )
            return
        if len(config.ADMIN_PASSWORD) < 8:
            print("[auth] ADMIN_PASSWORD is shorter than 8 characters; the admin was not created.")
            return
        auth_store.create_user(
            conn, config.ADMIN_USERNAME, config.ADMIN_PASSWORD, display_name=config.ADMIN_USERNAME, is_site_admin=True
        )
        print(f"[auth] Created the first admin account '{config.ADMIN_USERNAME}'. Change its password after logging in.")


# ── 요청 검사 ────────────────────────────────────────────────


def _client_ip(request: Request) -> str:
    if config.TRUST_PROXY_HEADERS:
        forwarded = request.headers.get("cf-connecting-ip") or request.headers.get("x-forwarded-for", "")
        if forwarded:
            return forwarded.split(",")[0].strip()
    return request.client.host if request.client else ""


def _origin_ok(request: Request) -> bool:
    origin = (request.headers.get("origin") or "").rstrip("/")
    if not origin:
        return True  # 같은 주소의 일부 요청·프로그램은 Origin을 안 보냄. 헤더 검사로 막음
    host = request.headers.get("x-forwarded-host") if config.TRUST_PROXY_HEADERS else None
    host = host or request.headers.get("host", "")
    same = origin.split("://", 1)[-1] == host
    return same or origin in config.ALLOWED_ORIGINS


def _bearer_ok(request: Request) -> bool:
    token = config.MCP_API_TOKEN
    header = request.headers.get("authorization", "")
    return bool(token) and header.startswith("Bearer ") and hmac.compare_digest(header[7:].strip(), token)


def _deny(status: int, detail: str) -> JSONResponse:
    return JSONResponse({"detail": detail}, status_code=status)


async def auth_middleware(request: Request, call_next):
    path = request.url.path
    if not (path.startswith("/api/") or path == "/health"):
        return await call_next(request)  # 화면 파일 등
    if request.method == "OPTIONS":
        return await call_next(request)  # CORS 사전 확인

    bearer = _bearer_ok(request)
    if request.method in _UNSAFE and not bearer:
        if request.headers.get(CSRF_HEADER) != CSRF_VALUE or not _origin_ok(request):
            return _deny(403, tr("허용되지 않은 요청입니다(CSRF).", "Request not allowed (CSRF check)."))

    if not config.AUTH_REQUIRED or (request.method, path) in _PUBLIC:
        return await call_next(request)
    if bearer:
        request.state.user = {"id": 0, "username": "mcp", "display_name": "MCP", "is_site_admin": True}
        return await call_next(request)

    with db.connect() as conn:
        found = auth_store.session_user(conn, request.cookies.get(COOKIE, ""), config.SESSION_DAYS)
    if not found:
        return _deny(401, tr("로그인이 필요합니다.", "Please log in."))
    request.state.user = auth_store.public_user(found[0])
    request.state.session_hash = found[1]
    return await call_next(request)


def current_user(request: Request) -> dict[str, Any]:
    user = getattr(request.state, "user", None)
    if user is None:
        raise HTTPException(status_code=401, detail=tr("로그인이 필요합니다.", "Please log in."))
    return user


# ── 쿠키 ─────────────────────────────────────────────────────


def _secure(request: Request) -> bool:
    if config.COOKIE_SECURE in ("true", "1", "yes"):
        return True
    if config.COOKIE_SECURE in ("false", "0", "no"):
        return False
    proto = request.headers.get("x-forwarded-proto", "") if config.TRUST_PROXY_HEADERS else ""
    return request.url.scheme == "https" or proto == "https"


def _set_cookie(request: Request, response: Response, token: str) -> None:
    response.set_cookie(
        COOKIE,
        token,
        max_age=config.SESSION_DAYS * 86400,
        httponly=True,
        samesite="lax",
        secure=_secure(request),
        path="/",
    )


# ── API ──────────────────────────────────────────────────────


class LoginRequest(BaseModel):
    username: str = Field(..., min_length=1, max_length=64)
    password: str = Field(..., min_length=1, max_length=256)


class PasswordChange(BaseModel):
    current: str = Field(..., min_length=1, max_length=256)
    new: str = Field(..., min_length=8, max_length=256)


class ProfileUpdate(BaseModel):
    display_name: str = Field(..., min_length=1, max_length=50)


class SignupRequest(BaseModel):
    username: str = Field(..., min_length=1, max_length=64)
    display_name: str = Field(..., min_length=1, max_length=50)
    password: str = Field(..., min_length=1, max_length=256)
    code: str = Field("", max_length=200)


# 아이디: 3~32자, 영문·숫자·. _ - (로그인할 때 대소문자 구분 없음)
_USERNAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{2,31}$")


_BAD_LOGIN = ("아이디 또는 비밀번호가 틀렸습니다.", "Wrong username or password.")


@router.post("/login")
def login(payload: LoginRequest, request: Request, response: Response):
    username = payload.username.strip()
    keys = [f"user:{username.lower()}", f"ip:{_client_ip(request)}"]
    # 예외를 db.connect() 블록 안에서 던지면 실패 기록까지 롤백되므로, 블록을 닫은 뒤에 던집니다.
    wait = 0
    token = ""
    with db.connect() as conn:
        wait = auth_store.locked_for(conn, keys)
        if not wait:
            user = auth_store.get_user_by_username(conn, username)
            if user is None:
                auth_store.burn_time(payload.password)
                ok = False
            else:
                ok = bool(user["is_active"]) and auth_store.verify_password(payload.password, user["password_hash"])
            if ok:
                auth_store.clear_failures(conn, keys)
                token = auth_store.create_session(
                    conn, user["id"], config.SESSION_DAYS, request.headers.get("user-agent", "")
                )
            else:
                auth_store.record_failure(conn, keys)
    if wait:
        raise HTTPException(
            status_code=429,
            detail=tr(
                f"로그인 시도가 너무 많습니다. {wait}초 뒤에 다시 하세요.",
                f"Too many login attempts. Try again in {wait} seconds.",
            ),
        )
    if not token:
        raise HTTPException(status_code=401, detail=tr(*_BAD_LOGIN))
    _set_cookie(request, response, token)
    return {"user": auth_store.public_user(user)}


@router.post("/logout")
def logout(request: Request, response: Response):
    token = request.cookies.get(COOKIE, "")
    if token:
        with db.connect() as conn:
            auth_store.delete_session(conn, token)
    response.delete_cookie(COOKIE, path="/")
    return {"ok": True}


@router.get("/me")
def me(request: Request):
    if not config.AUTH_REQUIRED:
        return {"user": {"id": 0, "username": "dev", "display_name": "Dev", "is_site_admin": True}, "auth": False}
    with db.connect() as conn:
        found = auth_store.session_user(conn, request.cookies.get(COOKIE, ""), config.SESSION_DAYS)
    if not found:
        raise HTTPException(status_code=401, detail=tr("로그인이 필요합니다.", "Please log in."))
    return {"user": auth_store.public_user(found[0]), "auth": True}


@router.patch("/me")
def update_me(payload: ProfileUpdate, request: Request):
    user = current_user(request)
    name = " ".join(payload.display_name.split())
    if not name:
        raise HTTPException(status_code=400, detail=tr("이름을 입력하세요.", "Enter a name."))
    with db.connect() as conn:
        auth_store.set_display_name(conn, user["id"], name)
        row = auth_store.get_user(conn, user["id"])
    return {"user": auth_store.public_user(row)}


@router.post("/password")
def change_password(payload: PasswordChange, request: Request):
    user = current_user(request)
    with db.connect() as conn:
        row = auth_store.get_user(conn, user["id"])
        if row is None or not auth_store.verify_password(payload.current, row["password_hash"]):
            raise HTTPException(status_code=400, detail=tr("지금 비밀번호가 틀렸습니다.", "The current password is wrong."))
        auth_store.set_password(conn, user["id"], payload.new)
        # 다른 기기의 로그인은 끊고, 지금 쓰는 세션만 남깁니다.
        auth_store.delete_other_sessions(conn, user["id"], getattr(request.state, "session_hash", None))
    return {"ok": True}


# ── 회원가입 ─────────────────────────────────────────────────
# 1단계에는 workspace가 없어서, 가입한 사람은 모든 회의를 봅니다(2단계에서 팀별로 나눔).
# 그래서 데모를 밖에 열 때는 SIGNUP_CODE로 아는 사람만 가입하게 하는 것을 권합니다.


@router.get("/signup")
def signup_info():
    return {"enabled": config.SIGNUP_ENABLED, "code_required": bool(config.SIGNUP_CODE)}


@router.post("/signup")
def signup(payload: SignupRequest, request: Request, response: Response):
    if not config.SIGNUP_ENABLED:
        raise HTTPException(status_code=403, detail=tr("회원가입이 꺼져 있습니다. 관리자에게 계정을 요청하세요.", "Sign-up is turned off. Ask your admin for an account."))
    keys = [f"signup-ip:{_client_ip(request)}"]
    username = payload.username.strip()
    name = " ".join(payload.display_name.split())
    error: tuple[int, str] | None = None
    token = ""
    with db.connect() as conn:
        wait = auth_store.locked_for(conn, keys)
        if wait:
            error = (429, tr(f"시도가 너무 많습니다. {wait}초 뒤에 다시 하세요.", f"Too many attempts. Try again in {wait} seconds."))
        elif config.SIGNUP_CODE and not hmac.compare_digest(payload.code.strip(), config.SIGNUP_CODE):
            auth_store.record_failure(conn, keys)  # 코드 맞히기를 늦춤(로그인과 같은 잠금 규칙)
            error = (403, tr("가입 코드가 틀렸습니다.", "Wrong sign-up code."))
        elif not _USERNAME_RE.fullmatch(username):
            error = (400, tr("아이디는 3~32자의 영문·숫자·. _ - 로 정하세요.", "Use 3–32 letters, numbers, dots, underscores or dashes for the username."))
        elif not name:
            error = (400, tr("이름을 입력하세요.", "Enter your name."))
        elif len(payload.password) < 8:
            error = (400, tr("비밀번호는 8자 이상으로 정하세요.", "Use at least 8 characters for the password."))
        elif payload.password.lower() == username.lower():
            error = (400, tr("비밀번호를 아이디와 다르게 정하세요.", "The password must differ from the username."))
        else:
            try:
                user_id = auth_store.create_user(conn, username, payload.password, display_name=name)
            except sqlite3.IntegrityError:
                error = (409, tr("이미 쓰고 있는 아이디입니다.", "That username is taken."))
            else:
                auth_store.clear_failures(conn, keys)
                token = auth_store.create_session(conn, user_id, config.SESSION_DAYS, request.headers.get("user-agent", ""))
                user = auth_store.get_user(conn, user_id)
    if error:
        raise HTTPException(status_code=error[0], detail=error[1])
    _set_cookie(request, response, token)
    print(f"[auth] New account '{username}' signed up.")
    return {"user": auth_store.public_user(user)}

