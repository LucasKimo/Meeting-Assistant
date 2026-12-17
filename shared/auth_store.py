"""계정·로그인 세션·로그인 실패 기록 저장 (SQLite). 계획: docs/06-workspaces-plan.md 1단계.

표
--
  users           계정. password_hash는 scrypt 결과(원문 비밀번호는 어디에도 저장하지 않음).
  sessions        로그인 세션. id_hash = 쿠키 값의 SHA-256. 쿠키 원문은 DB에 없습니다.
  login_attempts  아이디·IP별 연속 실패 수와 잠금 끝 시각(비밀번호 맞히기 공격 늦추기).

시간 칸은 모두 UTC epoch 초(int)입니다. 만료 비교를 문자열 날짜로 하지 않기 위해서입니다.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import sqlite3
import time
from typing import Any, Optional

SCHEMA = (
    """
    CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        username TEXT NOT NULL UNIQUE COLLATE NOCASE,
        display_name TEXT NOT NULL DEFAULT '',
        password_hash TEXT NOT NULL,
        is_site_admin INTEGER NOT NULL DEFAULT 0,
        is_active INTEGER NOT NULL DEFAULT 1,
        created_at INTEGER NOT NULL,
        updated_at INTEGER NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS sessions (
        id_hash TEXT PRIMARY KEY,
        user_id INTEGER NOT NULL,
        created_at INTEGER NOT NULL,
        expires_at INTEGER NOT NULL,
        last_seen_at INTEGER NOT NULL,
        user_agent TEXT NOT NULL DEFAULT ''
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id)",
    """
    CREATE TABLE IF NOT EXISTS signup_pending (
        email TEXT PRIMARY KEY COLLATE NOCASE,
        username TEXT NOT NULL,
        display_name TEXT NOT NULL DEFAULT '',
        password_hash TEXT NOT NULL,
        code_hash TEXT NOT NULL,
        attempts INTEGER NOT NULL DEFAULT 0,
        expires_at INTEGER NOT NULL,
        last_sent_at INTEGER NOT NULL,
        created_at INTEGER NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS login_attempts (
        key TEXT PRIMARY KEY,
        failed_count INTEGER NOT NULL DEFAULT 0,
        locked_until INTEGER NOT NULL DEFAULT 0,
        updated_at INTEGER NOT NULL
    )
    """,
)


def init_schema(conn: sqlite3.Connection) -> None:
    for sql in SCHEMA:
        conn.execute(sql)
    # email: 가입할 때 받는 이메일(소문자로 저장). 이 칸이 생기기 전 계정(.env 관리자 등)은 NULL.
    # 한 이메일에 계정 하나(대소문자 무시). 로그인할 때 아이디 대신 쓸 수 있습니다.
    if "email" not in {row[1] for row in conn.execute("PRAGMA table_info(users)")}:
        conn.execute("ALTER TABLE users ADD COLUMN email TEXT")
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_users_email ON users(email COLLATE NOCASE)"
        " WHERE email IS NOT NULL AND email <> ''"
    )


def now() -> int:
    return int(time.time())


# ── 비밀번호 ────────────────────────────────────────────────
# scrypt: 일부러 느리고 메모리를 많이 쓰는 해시라 유출된 해시로 비밀번호를 맞히기 어렵습니다.
_N, _R, _P = 2**14, 8, 1


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=_N, r=_R, p=_P, dklen=32)
    return f"scrypt${_N}${_R}${_P}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, n, r, p, salt_hex, digest_hex = stored.split("$")
        if algo != "scrypt":
            return False
        digest = hashlib.scrypt(
            password.encode("utf-8"), salt=bytes.fromhex(salt_hex), n=int(n), r=int(r), p=int(p), dklen=32
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(digest.hex(), digest_hex)


# 아이디가 없을 때도 같은 시간이 걸리게 하는 가짜 해시(아이디 존재 여부를 응답 시간으로 알 수 없게).
_DUMMY_HASH = hash_password(secrets.token_urlsafe(12))


def burn_time(password: str) -> None:
    verify_password(password, _DUMMY_HASH)


# ── 계정 ────────────────────────────────────────────────────


def public_user(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "username": row["username"],
        "display_name": row["display_name"] or row["username"],
        "is_site_admin": bool(row["is_site_admin"]),
    }


def count_users(conn: sqlite3.Connection) -> int:
    return int(conn.execute("SELECT COUNT(*) FROM users").fetchone()[0])


def create_user(
    conn: sqlite3.Connection,
    username: str,
    password: str,
    display_name: str = "",
    is_site_admin: bool = False,
    email: str | None = None,
    password_hash: str | None = None,
) -> int:
    """password_hash를 주면 그대로 씀(이메일 인증 대기 중에 미리 해시해 둔 비밀번호)."""
    ts = now()
    cur = conn.execute(
        """
        INSERT INTO users (username, display_name, password_hash, is_site_admin, created_at, updated_at, email)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            username,
            display_name,
            password_hash or hash_password(password),
            int(is_site_admin),
            ts,
            ts,
            (email or "").strip().lower() or None,
        ),
    )
    return int(cur.lastrowid)


def get_user_by_username(conn: sqlite3.Connection, username: str) -> Optional[sqlite3.Row]:
    return conn.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()


def get_user_by_email(conn: sqlite3.Connection, email: str) -> Optional[sqlite3.Row]:
    return conn.execute("SELECT * FROM users WHERE email = ? COLLATE NOCASE", (email.strip(),)).fetchone()


def get_user_by_login(conn: sqlite3.Connection, identifier: str) -> Optional[sqlite3.Row]:
    """로그인 칸의 값으로 계정 찾기: @가 있으면 이메일, 없으면 아이디(아이디에는 @를 못 씀)."""
    ident = identifier.strip()
    return get_user_by_email(conn, ident) if "@" in ident else get_user_by_username(conn, ident)


def get_user(conn: sqlite3.Connection, user_id: int) -> Optional[sqlite3.Row]:
    return conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()


def set_password(conn: sqlite3.Connection, user_id: int, password: str) -> None:
    conn.execute(
        "UPDATE users SET password_hash = ?, updated_at = ? WHERE id = ?", (hash_password(password), now(), user_id)
    )


def set_display_name(conn: sqlite3.Connection, user_id: int, display_name: str) -> None:
    conn.execute("UPDATE users SET display_name = ?, updated_at = ? WHERE id = ?", (display_name, now(), user_id))


# ── 세션 ────────────────────────────────────────────────────


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def create_session(conn: sqlite3.Connection, user_id: int, days: int, user_agent: str = "") -> str:
    """새 세션을 만들고 쿠키에 넣을 원문 토큰을 돌려줍니다(DB에는 해시만)."""
    token = secrets.token_urlsafe(32)
    ts = now()
    conn.execute(
        "INSERT INTO sessions (id_hash, user_id, created_at, expires_at, last_seen_at, user_agent) VALUES (?, ?, ?, ?, ?, ?)",
        (_hash_token(token), user_id, ts, ts + days * 86400, ts, user_agent[:200]),
    )
    return token


def session_user(conn: sqlite3.Connection, token: str, days: int) -> Optional[tuple[sqlite3.Row, str]]:
    """유효한 세션의 (사용자, 세션 해시). 만료·비활성이면 None.

    마지막 사용 후 `days`일 동안 유효하고, 쓸 때마다 다시 연장합니다(하루에 한 번만 DB에 씀).
    """
    if not token:
        return None
    id_hash = _hash_token(token)
    row = conn.execute("SELECT * FROM sessions WHERE id_hash = ?", (id_hash,)).fetchone()
    ts = now()
    if not row:
        return None
    if row["expires_at"] <= ts:
        conn.execute("DELETE FROM sessions WHERE id_hash = ?", (id_hash,))
        return None
    user = get_user(conn, row["user_id"])
    if not user or not user["is_active"]:
        return None
    if ts - row["last_seen_at"] >= 86400:
        conn.execute(
            "UPDATE sessions SET last_seen_at = ?, expires_at = ? WHERE id_hash = ?", (ts, ts + days * 86400, id_hash)
        )
    return user, id_hash


def delete_session(conn: sqlite3.Connection, token: str) -> None:
    conn.execute("DELETE FROM sessions WHERE id_hash = ?", (_hash_token(token),))


def delete_other_sessions(conn: sqlite3.Connection, user_id: int, keep_hash: str | None) -> None:
    conn.execute("DELETE FROM sessions WHERE user_id = ? AND id_hash IS NOT ?", (user_id, keep_hash))


def purge_expired(conn: sqlite3.Connection) -> None:
    conn.execute("DELETE FROM sessions WHERE expires_at <= ?", (now(),))
    conn.execute("DELETE FROM signup_pending WHERE expires_at <= ?", (now(),))


# ── 이메일 인증 대기 가입 (backend/app/auth.py signup) ─────────
# 가입 양식을 내면 계정 대신 여기에 저장하고 6자리 코드를 메일로 보냅니다. 코드가 맞아야 계정이 생깁니다.
# 비밀번호는 해시로만, 코드도 해시로만 저장합니다.
CODE_TTL = 10 * 60      # 코드 유효 시간
CODE_MAX_TRIES = 5      # 이만큼 틀리면 대기 가입을 지움(처음부터 다시)
RESEND_GAP = 60         # 재발송 간격(초)


def new_code() -> str:
    return f"{secrets.randbelow(10**6):06d}"


def _code_hash(email: str, code: str) -> str:
    return hashlib.sha256(f"{email.lower()}:{code}".encode()).hexdigest()


def start_signup(
    conn: sqlite3.Connection, email: str, username: str, display_name: str, password: str
) -> str:
    """대기 가입 저장(같은 이메일이면 덮어씀). 새 코드를 돌려줌."""
    email = email.strip().lower()
    code = new_code()
    ts = now()
    conn.execute(
        """
        INSERT INTO signup_pending
            (email, username, display_name, password_hash, code_hash, attempts, expires_at, last_sent_at, created_at)
        VALUES (?, ?, ?, ?, ?, 0, ?, ?, ?)
        ON CONFLICT(email) DO UPDATE SET
            username = excluded.username, display_name = excluded.display_name,
            password_hash = excluded.password_hash, code_hash = excluded.code_hash, attempts = 0,
            expires_at = excluded.expires_at, last_sent_at = excluded.last_sent_at, created_at = excluded.created_at
        """,
        (email, username, display_name, hash_password(password), _code_hash(email, code), ts + CODE_TTL, ts, ts),
    )
    return code


def get_pending(conn: sqlite3.Connection, email: str) -> Optional[sqlite3.Row]:
    row = conn.execute("SELECT * FROM signup_pending WHERE email = ?", (email.strip().lower(),)).fetchone()
    if row is not None and row["expires_at"] <= now():
        delete_pending(conn, email)
        return None
    return row


def pending_username_taken(conn: sqlite3.Connection, username: str, email: str) -> bool:
    """다른 이메일로 인증 대기 중인 같은 아이디가 있는지(만료 전)."""
    return (
        conn.execute(
            "SELECT 1 FROM signup_pending WHERE username = ? COLLATE NOCASE AND email <> ? AND expires_at > ?",
            (username, email.strip().lower(), now()),
        ).fetchone()
        is not None
    )


def check_code(conn: sqlite3.Connection, email: str, code: str) -> str:
    """'ok' | 'wrong' | 'gone'(없음·만료·너무 많이 틀림). 틀리면 시도 수를 올리고, 한도면 지움."""
    row = get_pending(conn, email)
    if row is None:
        return "gone"
    if hmac.compare_digest(row["code_hash"], _code_hash(row["email"], code.strip())):
        return "ok"
    attempts = row["attempts"] + 1
    if attempts >= CODE_MAX_TRIES:
        delete_pending(conn, email)
        return "gone"
    conn.execute("UPDATE signup_pending SET attempts = ? WHERE email = ?", (attempts, row["email"]))
    return "wrong"


def resend_wait(conn: sqlite3.Connection, email: str) -> int:
    """이 이메일로 코드를 다시 보내려면 기다릴 초(0이면 지금 가능)."""
    row = get_pending(conn, email)
    return max(0, row["last_sent_at"] + RESEND_GAP - now()) if row is not None else 0


def resend_code(conn: sqlite3.Connection, email: str) -> tuple[str, int]:
    """(새 코드, 0) 또는 ("", 기다릴 초). 대기 가입이 없으면 ("", -1)."""
    row = get_pending(conn, email)
    if row is None:
        return "", -1
    wait = row["last_sent_at"] + RESEND_GAP - now()
    if wait > 0:
        return "", wait
    code = new_code()
    ts = now()
    conn.execute(
        "UPDATE signup_pending SET code_hash = ?, attempts = 0, expires_at = ?, last_sent_at = ? WHERE email = ?",
        (_code_hash(row["email"], code), ts + CODE_TTL, ts, row["email"]),
    )
    return code, 0


def delete_pending(conn: sqlite3.Connection, email: str) -> None:
    conn.execute("DELETE FROM signup_pending WHERE email = ?", (email.strip().lower(),))


# ── 로그인 실패 잠금 ─────────────────────────────────────────
# 5번 연속 실패하면 1분 잠금, 그 뒤로 실패할 때마다 두 배(최대 15분). 성공하면 초기화.
FREE_TRIES = 5
BASE_LOCK = 60
MAX_LOCK = 15 * 60


def locked_for(conn: sqlite3.Connection, keys: list[str]) -> int:
    """잠금이 남은 초(가장 긴 것). 0이면 시도 가능."""
    ts = now()
    left = 0
    for key in keys:
        row = conn.execute("SELECT locked_until FROM login_attempts WHERE key = ?", (key,)).fetchone()
        if row and row["locked_until"] > ts:
            left = max(left, row["locked_until"] - ts)
    return left


def record_failure(conn: sqlite3.Connection, keys: list[str]) -> None:
    ts = now()
    for key in keys:
        row = conn.execute("SELECT failed_count FROM login_attempts WHERE key = ?", (key,)).fetchone()
        count = (row["failed_count"] if row else 0) + 1
        locked = ts + min(MAX_LOCK, BASE_LOCK * 2 ** (count - FREE_TRIES)) if count >= FREE_TRIES else 0
        conn.execute(
            """
            INSERT INTO login_attempts (key, failed_count, locked_until, updated_at) VALUES (?, ?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET failed_count = excluded.failed_count,
                locked_until = excluded.locked_until, updated_at = excluded.updated_at
            """,
            (key, count, locked, ts),
        )


def clear_failures(conn: sqlite3.Connection, keys: list[str]) -> None:
    conn.executemany("DELETE FROM login_attempts WHERE key = ?", [(k,) for k in keys])
