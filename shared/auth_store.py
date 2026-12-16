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
    conn: sqlite3.Connection, username: str, password: str, display_name: str = "", is_site_admin: bool = False
) -> int:
    ts = now()
    cur = conn.execute(
        """
        INSERT INTO users (username, display_name, password_hash, is_site_admin, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (username, display_name, hash_password(password), int(is_site_admin), ts, ts),
    )
    return int(cur.lastrowid)


def get_user_by_username(conn: sqlite3.Connection, username: str) -> Optional[sqlite3.Row]:
    return conn.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()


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
