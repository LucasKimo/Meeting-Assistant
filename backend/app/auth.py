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

from backend.app import mailer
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
    ("POST", "/api/v1/auth/signup/verify"),
    ("POST", "/api/v1/auth/signup/resend"),
    ("GET", "/health"),
}

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


# ── 시작 ─────────────────────────────────────────────────────


def bootstrap() -> None:
    """계정이 없으면 .env의 관리자 계정을 만들고, 만료된 세션을 정리합니다."""
    with db.connect() as conn:
        auth_store.purge_expired(conn)
        if auth_store.count_users(conn) > 0:
            db.claim_orphans(conn)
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
        # 주인 없는 옛 데이터(회의·정기 회의·저장 화자·채팅·채널)는 첫 사이트 관리자 것이 됩니다.
        db.claim_orphans(conn)


def _mcp_user() -> dict[str, Any]:
    """MCP 토큰으로 들어온 요청이 쓸 계정. .env MCP_USERNAME, 비우면 첫 사이트 관리자.
    그 계정의 데이터만 보입니다(계정이 없으면 id 0: 아무 데이터도 없음)."""
    with db.connect() as conn:
        row = auth_store.get_user_by_username(conn, config.MCP_USERNAME) if config.MCP_USERNAME else None
        if row is None and not config.MCP_USERNAME:
            first = conn.execute("SELECT MIN(id) FROM users WHERE is_site_admin = 1").fetchone()[0]
            row = auth_store.get_user(conn, first) if first is not None else None
    if row is None:
        return {"id": 0, "username": "mcp", "display_name": "MCP", "is_site_admin": False}
    return auth_store.public_user(row)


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
        request.state.user = _mcp_user()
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
    username: str = Field(..., min_length=1, max_length=254)  # 아이디 또는 이메일
    password: str = Field(..., min_length=1, max_length=256)


class PasswordChange(BaseModel):
    current: str = Field(..., min_length=1, max_length=256)
    new: str = Field(..., min_length=1, max_length=256)  # 실제 규칙은 password_problem


class ProfileUpdate(BaseModel):
    display_name: str = Field(..., min_length=1, max_length=50)


class SignupRequest(BaseModel):
    username: str = Field(..., min_length=1, max_length=64)
    email: str = Field(..., min_length=1, max_length=254)
    display_name: str = Field("", max_length=50)  # 비우면 아이디가 이름(나중에 Profile에서 바꿈)
    password: str = Field(..., min_length=1, max_length=256)
    code: str = Field("", max_length=200)


class SignupVerifyRequest(BaseModel):
    email: str = Field(..., min_length=1, max_length=254)
    code: str = Field(..., min_length=1, max_length=12)


class SignupResendRequest(BaseModel):
    email: str = Field(..., min_length=1, max_length=254)


# 아이디: 3~32자, 영문·숫자·. _ - (로그인할 때 대소문자 구분 없음). @를 못 쓰므로 로그인 칸의
# "@ 있음 = 이메일"과 겹치지 않습니다.
_USERNAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{2,31}$")
# 이메일: 모양만 봅니다(인증 메일은 아직 없음).
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

# 비밀번호 규칙 (가입·비밀번호 변경. 로그인은 검사하지 않아서 옛 비밀번호로도 들어올 수 있습니다)
#   8~32자 · 영문 자판의 글자만(ASCII 33~126: 영문·숫자·특수문자, 공백·한글·이모지 안 됨)
#   숫자 1개 이상 · 특수문자 1개 이상 · 아이디와 다를 것(대소문자 무시). 화면 검사: web/src/passwordRules.ts
PASSWORD_MIN, PASSWORD_MAX = 8, 32
_PASSWORD_SPECIALS = "!\"#$%&'()*+,-./:;<=>?@[\\]^_`{|}~"


def password_problem(password: str, username: str = "") -> str | None:
    """규칙에 어긋나면 사용자에게 보여 줄 문구, 맞으면 None. 첫 번째로 걸린 규칙 하나만 알려 줍니다."""
    if not PASSWORD_MIN <= len(password) <= PASSWORD_MAX:
        return tr(
            f"비밀번호는 {PASSWORD_MIN}~{PASSWORD_MAX}자로 정하세요.",
            f"Use {PASSWORD_MIN}–{PASSWORD_MAX} characters for the password.",
        )
    if any(ch.isspace() for ch in password):
        return tr("비밀번호에는 공백을 쓸 수 없습니다.", "Spaces are not allowed in the password.")
    if any(not (33 <= ord(ch) <= 126) for ch in password):
        return tr(
            "비밀번호에는 영문·숫자·특수문자만 쓸 수 있습니다(한글·이모지 안 됨).",
            "Use only English letters, numbers and special characters (no Korean or emoji).",
        )
    if not any(ch.isdigit() for ch in password):
        return tr("비밀번호에 숫자를 하나 이상 넣으세요.", "Include at least one number in the password.")
    if not any(ch in _PASSWORD_SPECIALS for ch in password):
        return tr(
            "비밀번호에 특수문자(예: ! @ # $ %)를 하나 이상 넣으세요.",
            "Include at least one special character (e.g. ! @ # $ %) in the password.",
        )
    if username and password.lower() == username.lower():
        return tr("비밀번호를 아이디와 다르게 정하세요.", "The password must differ from the username.")
    return None


_BAD_LOGIN = ("아이디(이메일) 또는 비밀번호가 틀렸습니다.", "Wrong username/email or password.")


@router.post("/login")
def login(payload: LoginRequest, request: Request, response: Response):
    identifier = payload.username.strip()  # 아이디 또는 이메일
    # 예외를 db.connect() 블록 안에서 던지면 실패 기록까지 롤백되므로, 블록을 닫은 뒤에 던집니다.
    wait = 0
    token = ""
    with db.connect() as conn:
        user = auth_store.get_user_by_login(conn, identifier)
        # 잠금은 계정 단위: 아이디로 하든 이메일로 하든 같은 열쇠(같은 계정)로 셉니다.
        account = (user["username"] if user is not None else identifier).lower()
        keys = [f"user:{account}", f"ip:{_client_ip(request)}"]
        wait = auth_store.locked_for(conn, keys)
        if not wait:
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
        if problem := password_problem(payload.new, row["username"]):
            raise HTTPException(status_code=400, detail=problem)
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
    email = payload.email.strip().lower()
    name = " ".join(payload.display_name.split()) or username
    error: tuple[int, str] | None = None
    code = ""
    with db.connect() as conn:
        wait = auth_store.locked_for(conn, keys)
        if wait:
            error = (429, tr(f"시도가 너무 많습니다. {wait}초 뒤에 다시 하세요.", f"Too many attempts. Try again in {wait} seconds."))
        elif config.SIGNUP_CODE and not hmac.compare_digest(payload.code.strip(), config.SIGNUP_CODE):
            auth_store.record_failure(conn, keys)  # 코드 맞히기를 늦춤(로그인과 같은 잠금 규칙)
            error = (403, tr("가입 코드가 틀렸습니다.", "Wrong sign-up code."))
        elif not _USERNAME_RE.fullmatch(username):
            error = (400, tr("아이디는 3~32자의 영문·숫자·. _ - 로 정하세요.", "Use 3–32 letters, numbers, dots, underscores or dashes for the username."))
        elif not _EMAIL_RE.fullmatch(email):
            error = (400, tr("이메일 주소를 확인하세요 (예: name@example.com).", "Enter a valid email address (e.g. name@example.com)."))
        elif auth_store.get_user_by_email(conn, email) is not None:
            error = (409, tr("이미 쓰고 있는 이메일입니다.", "That email is already in use."))
        elif problem := password_problem(payload.password, username):
            error = (400, problem)
        elif auth_store.get_user_by_username(conn, username) is not None or auth_store.pending_username_taken(
            conn, username, email
        ):
            error = (409, tr("이미 쓰고 있는 아이디입니다.", "That username is taken."))
        elif (resend_wait := auth_store.resend_wait(conn, email)) > 0:
            # 같은 주소로 양식을 계속 내서 메일 폭탄을 만들지 못하게(재발송과 같은 60초 간격)
            error = (429, tr(f"방금 코드를 보냈습니다. {resend_wait}초 뒤에 다시 하세요.", f"A code was just sent. Try again in {resend_wait} seconds."))
        else:
            # 계정은 아직 만들지 않음: 이메일로 받은 코드를 넣어야 생김(signup_verify).
            code = auth_store.start_signup(conn, email, username, name, payload.password)
            # 메일 보낸 횟수를 IP별로 셈: 인증 없이 5통 넘게 보내면 잠깐 잠김(인증하면 초기화)
            auth_store.record_failure(conn, keys)
    if error:
        raise HTTPException(status_code=error[0], detail=error[1])
    _send_code(email, code)
    return {"pending": True, "email": email}


def _send_code(email: str, code: str) -> None:
    """인증 코드 메일. 메일 설정이 없으면(개발용) 서버 창에만 출력합니다."""
    if not mailer.is_configured():
        print(f"[auth] No SMTP settings in .env, so no email was sent. Sign-up code for {email}: {code}")
        return
    subject = tr(f"Meetcap 인증 코드: {code}", f"Your Meetcap code: {code}")
    text = tr(
        f"Meetcap 가입 인증 코드입니다.\n\n    {code}\n\n10분 동안 유효합니다. 직접 가입한 것이 아니면 이 메일을 무시하세요.",
        f"Your Meetcap sign-up code is:\n\n    {code}\n\nIt is valid for 10 minutes. If you did not sign up, ignore this email.",
    )
    html = (
        '<div style="font-family:sans-serif;font-size:15px;color:#222">'
        f"<p>{tr('Meetcap 가입 인증 코드입니다.', 'Your Meetcap sign-up code is:')}</p>"
        f'<p style="font-size:32px;font-weight:700;letter-spacing:6px">{code}</p>'
        f"<p style=\"color:#666\">{tr('10분 동안 유효합니다. 직접 가입한 것이 아니면 이 메일을 무시하세요.', 'It is valid for 10 minutes. If you did not sign up, ignore this email.')}</p>"
        "</div>"
    )
    try:
        mailer.send_mail(email, subject, text, html)
    except (RuntimeError, ValueError) as exc:
        print(f"[auth] Could not send the sign-up email: {exc}")
        raise HTTPException(
            status_code=502,
            detail=tr("인증 메일을 보내지 못했습니다. 잠시 뒤 다시 하거나 관리자에게 알려 주세요.", "Could not send the verification email. Try again later or tell your admin."),
        ) from None


_CODE_GONE = (
    "코드가 만료됐거나 너무 많이 틀렸습니다. 가입을 처음부터 다시 하세요.",
    "The code expired or was entered wrong too many times. Start the sign-up again.",
)


@router.post("/signup/verify")
def signup_verify(payload: SignupVerifyRequest, request: Request, response: Response):
    """메일로 받은 코드가 맞으면 계정을 만들고 로그인합니다."""
    if not config.SIGNUP_ENABLED:
        raise HTTPException(status_code=403, detail=tr("회원가입이 꺼져 있습니다.", "Sign-up is turned off."))
    email = payload.email.strip().lower()
    # 코드 맞히기 잠금은 메일 보내기 잠금(signup-ip)과 따로 셈. 코드 하나는 5번 틀리면 폐기되고,
    # 이 IP 잠금은 여러 주소를 돌려 가며 맞히는 것을 늦춥니다.
    keys = [f"verify-ip:{_client_ip(request)}"]
    error: tuple[int, str] | None = None
    token = ""
    user = None
    with db.connect() as conn:
        wait = auth_store.locked_for(conn, keys)
        result = "" if wait else auth_store.check_code(conn, email, payload.code)
        if wait:
            error = (429, tr(f"시도가 너무 많습니다. {wait}초 뒤에 다시 하세요.", f"Too many attempts. Try again in {wait} seconds."))
        elif result == "wrong":
            auth_store.record_failure(conn, keys)
            error = (400, tr("코드가 틀렸습니다.", "That code is wrong."))
        elif result == "gone":
            auth_store.record_failure(conn, keys)
            error = (410, tr(*_CODE_GONE))
        else:
            pending = auth_store.get_pending(conn, email)
            try:
                user_id = auth_store.create_user(
                    conn,
                    pending["username"],
                    "",
                    display_name=pending["display_name"],
                    email=email,
                    password_hash=pending["password_hash"],
                )
            except sqlite3.IntegrityError:
                # 기다리는 사이 다른 사람이 같은 아이디·이메일로 가입을 끝냄
                auth_store.delete_pending(conn, email)
                error = (409, tr("그 사이 같은 아이디나 이메일로 가입된 계정이 있습니다. 다시 가입하세요.", "Someone signed up with that username or email in the meantime. Sign up again."))
            else:
                auth_store.delete_pending(conn, email)
                auth_store.clear_failures(conn, keys + [f"signup-ip:{_client_ip(request)}"])
                token = auth_store.create_session(conn, user_id, config.SESSION_DAYS, request.headers.get("user-agent", ""))
                user = auth_store.get_user(conn, user_id)
    if error:
        raise HTTPException(status_code=error[0], detail=error[1])
    _set_cookie(request, response, token)
    print(f"[auth] New account '{user['username']}' signed up (email verified).")
    return {"user": auth_store.public_user(user)}


@router.post("/signup/resend")
def signup_resend(payload: SignupResendRequest):
    if not config.SIGNUP_ENABLED:
        raise HTTPException(status_code=403, detail=tr("회원가입이 꺼져 있습니다.", "Sign-up is turned off."))
    email = payload.email.strip().lower()
    with db.connect() as conn:
        code, wait = auth_store.resend_code(conn, email)
    if wait < 0:
        raise HTTPException(status_code=410, detail=tr(*_CODE_GONE))
    if wait > 0:
        raise HTTPException(status_code=429, detail=tr(f"{wait}초 뒤에 다시 보낼 수 있습니다.", f"You can resend in {wait} seconds."))
    _send_code(email, code)
    return {"ok": True}

