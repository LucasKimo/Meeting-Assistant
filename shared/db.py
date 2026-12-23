"""회의·목소리 지문·챗봇 대화를 파일 하나(SQLite)에 저장합니다.

이론 — 왜 SQLite인가
---------------------
서버 프로세스마다 따로 띄운 MySQL이 없어도, data/meeting.db 파일 하나로
회의 CRUD가 됩니다. 수업·로컬 실행에서 설치 대상을 줄이기 위한 선택입니다.

주요 표:
  meetings          회의 메타데이터, 발화(transcript), 요약, 결정, 액션
  voice_profiles    그 회의에서만 쓰는 참가자 이름과 목소리 임베딩(실수 리스트)
  speaker_profiles  회의와 무관하게 저장해 둔 화자(이름, 고유 ID, 임베딩)
  meeting_speakers  회의 ↔ 저장 화자 연결 (그 회의의 매칭 후보가 됨)
  auto_speakers     등록 안 된 목소리를 실시간으로 묶은 자동 화자(Speaker 1, 2…)와 평균 지문
  chat_messages     챗봇 세션의 질문·답·근거 회의
  slack_channels    웹에서 등록한 슬랙·Teams 웹훅 (kind로 구분, owner_id = 등록한 사람만 사용)
  email_recipients  회의 메일 주소록 (owner_id = 저장한 사람만 보고 씀)
  email_sends       회의 메일 발송 기록 (계정당 시간당 한도 세기용)

계정별 분리: meetings · recurring_meetings · speaker_profiles · chat_messages · slack_channels에는
owner_id(= users.id) 칸이 있고, 목록·검색·생성 함수는 owner_id를 받아 그 사람 것만 다룹니다.
회의에 딸린 표(voice_profiles, meeting_speakers, auto_speakers, tracked_tasks 등)는 회의·정기 회의를
통해 주인이 정해집니다. id로 여는 API는 backend/app/main.py의 _guard_ids가 주인을 확인합니다(남의 것은 404).

transcript, decisions, action_items, embedding은 표 칸을 늘리지 않고
JSON 문자열로 넣습니다. 읽을 때 json.loads, 쓸 때 json.dumps입니다.
한 회의의 발화 개수가 매번 달라서, 행마다 컬럼을 고정하기 어렵기 때문입니다.

connect()는 성공하면 commit, 예외면 rollback 뒤 연결을 닫습니다.
row_factory = sqlite3.Row 라서 컬럼 이름으로 값을 읽습니다.
"""

from __future__ import annotations

import json
import re
import shutil
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any, Iterator, Optional

from shared import auth_store, task_store
from shared.config import CAPTURE_DIR, DATABASE_PATH, VOICE_DIR
from shared.i18n import tr

KST = timezone(timedelta(hours=9))


def now_kst() -> str:
    return datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S")


@contextmanager
def connect(db_path: Optional[Path] = None) -> Iterator[sqlite3.Connection]:
    path = Path(db_path or DATABASE_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db(db_path: Optional[Path] = None) -> None:
    _backup_before_owner_migration(Path(db_path or DATABASE_PATH))
    with connect(db_path) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS meetings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                participants TEXT NOT NULL DEFAULT '[]',
                agenda TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'draft',
                transcript TEXT NOT NULL DEFAULT '[]',
                summary TEXT NOT NULL DEFAULT '',
                decisions TEXT NOT NULL DEFAULT '[]',
                action_items TEXT NOT NULL DEFAULT '[]',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS voice_profiles (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                meeting_id INTEGER NOT NULL,
                speaker TEXT NOT NULL,
                prompt TEXT NOT NULL,
                audio_path TEXT NOT NULL,
                embedding TEXT NOT NULL,
                created_at TEXT NOT NULL,
                UNIQUE(meeting_id, speaker)
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS chat_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id TEXT NOT NULL,
                meeting_id INTEGER,
                role TEXT NOT NULL,
                content TEXT NOT NULL,
                sources TEXT NOT NULL DEFAULT '[]',
                created_at TEXT NOT NULL
            )
            """
        )
        # 회의와 무관하게 한 번 등록해 두는 화자. speaker_key는 사람마다 고유한 ID라
        # 이름이 같은 두 사람도 구분됩니다. 임베딩 형식은 voice_profiles와 같습니다.
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS speaker_profiles (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                owner_id INTEGER,
                speaker_key TEXT NOT NULL,
                name TEXT NOT NULL,
                prompt TEXT NOT NULL DEFAULT '',
                audio_path TEXT NOT NULL DEFAULT '',
                embedding TEXT NOT NULL,
                created_at TEXT NOT NULL,
                UNIQUE(owner_id, speaker_key)
            )
            """
        )
        # 회의에 고른 저장 화자. label은 그 회의 회의록에 찍히는 이름입니다.
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS meeting_speakers (
                meeting_id INTEGER NOT NULL,
                profile_id INTEGER NOT NULL,
                label TEXT NOT NULL,
                PRIMARY KEY (meeting_id, profile_id)
            )
            """
        )
        # 등록되지 않은 목소리를 실시간으로 묶은 자동 화자(Speaker 1, 2…).
        # embedding은 그 화자 발화들의 평균 지문(길이 1), count는 평균에 들어간 발화 수입니다.
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS auto_speakers (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                meeting_id INTEGER NOT NULL,
                label TEXT NOT NULL,
                embedding TEXT NOT NULL,
                count INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL,
                UNIQUE(meeting_id, label)
            )
            """
        )
        # 정기 회의 · 추적 할 일 · 변경 이력 (shared/task_store.py). 기존 표는 건드리지 않고
        # meetings에 series_id 칸만 더합니다(NULL = 일반 회의).
        task_store.init_schema(conn)
        # 계정·로그인 세션 (shared/auth_store.py)
        auth_store.init_schema(conn)
        # 보낼 채널 (users 표 다음: 옛 채널의 주인을 관리자로 정하려면 users가 있어야 함)
        _init_channels(conn)
        # 회의 메일 주소록·발송 기록 (backend/app/email_export.py)
        _init_email(conn)
        # 회의·정기 회의·저장 화자·채팅의 주인 칸 (역시 users 표 다음)
        _init_owners(conn)


# 주인(owner_id) 칸을 더하는 표. speaker_profiles는 UNIQUE가 바뀌어 따로 옮깁니다(_init_speaker_owner).
_OWNED_TABLES = ("meetings", "recurring_meetings", "chat_messages")
_FIRST_ADMIN = "(SELECT MIN(id) FROM users WHERE is_site_admin = 1)"


def _cols(conn: sqlite3.Connection, table: str) -> set[str]:
    return {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}


def _backup_before_owner_migration(path: Path) -> None:
    """계정별 분리 전의 옛 DB(meetings에 owner_id 없음)면 옮기기 전에 파일을 복사해 둡니다(되돌리기용)."""
    if not path.is_file():
        return
    try:
        conn = sqlite3.connect(str(path))
        try:
            cols = {row[1] for row in conn.execute("PRAGMA table_info(meetings)")}
        finally:
            conn.close()
    except sqlite3.Error:
        return
    if cols and "owner_id" not in cols:
        backup = path.with_name(f"{path.name}.bak-{datetime.now(KST).strftime('%Y%m%d-%H%M%S')}")
        shutil.copy2(path, backup)
        print(f"[db] Backed up the database before splitting data by account: {backup}")


def _init_owners(conn: sqlite3.Connection) -> None:
    """계정별 분리. 옛 행(주인 없음)은 첫 사이트 관리자 것이 됩니다. 관리자가 아직 없으면 NULL로 두고
    누구에게도 안 보이다가, backend/app/auth.py bootstrap()이 관리자를 만든 뒤 넘겨줍니다."""
    for table in _OWNED_TABLES:
        if "owner_id" not in _cols(conn, table):
            conn.execute(f"ALTER TABLE {table} ADD COLUMN owner_id INTEGER")
        conn.execute(f"CREATE INDEX IF NOT EXISTS idx_{table}_owner ON {table}(owner_id)")
    _init_speaker_owner(conn)
    claim_orphans(conn)


def _init_speaker_owner(conn: sqlite3.Connection) -> None:
    """옛 speaker_profiles(speaker_key가 전체에서 UNIQUE)를 (owner_id, speaker_key) UNIQUE 표로 옮깁니다.
    SQLite는 UNIQUE를 ALTER로 못 바꿔서 새 표를 만들고 복사합니다(id는 그대로라 회의 연결도 그대로)."""
    if "owner_id" in _cols(conn, "speaker_profiles"):
        return
    conn.execute(
        """
        CREATE TABLE speaker_profiles_new (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            owner_id INTEGER,
            speaker_key TEXT NOT NULL,
            name TEXT NOT NULL,
            prompt TEXT NOT NULL DEFAULT '',
            audio_path TEXT NOT NULL DEFAULT '',
            embedding TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE(owner_id, speaker_key)
        )
        """
    )
    conn.execute(
        """
        INSERT INTO speaker_profiles_new (id, owner_id, speaker_key, name, prompt, audio_path, embedding, created_at)
        SELECT id, NULL, speaker_key, name, prompt, audio_path, embedding, created_at FROM speaker_profiles
        """
    )
    conn.execute("DROP TABLE speaker_profiles")
    conn.execute("ALTER TABLE speaker_profiles_new RENAME TO speaker_profiles")


def claim_orphans(conn: sqlite3.Connection) -> None:
    """주인 없는 행(계정별 분리 전에 만든 것)을 첫 사이트 관리자에게 줍니다. 관리자가 없으면 그대로 둡니다."""
    if conn.execute(f"SELECT {_FIRST_ADMIN}").fetchone()[0] is None:
        return
    for table in (*_OWNED_TABLES, "speaker_profiles", "slack_channels"):
        conn.execute(f"UPDATE {table} SET owner_id = {_FIRST_ADMIN} WHERE owner_id IS NULL")


def meeting_owner(meeting_id: int) -> Optional[int]:
    """회의 주인의 users.id. 회의가 없으면 None(주인 없는 옛 회의도 -1이라 누구 것도 아님)."""
    with connect() as conn:
        row = conn.execute("SELECT owner_id FROM meetings WHERE id = ?", (meeting_id,)).fetchone()
    if row is None:
        return None
    return -1 if row[0] is None else int(row[0])


def series_owner(series_id: int) -> Optional[int]:
    with connect() as conn:
        row = conn.execute("SELECT owner_id FROM recurring_meetings WHERE id = ?", (series_id,)).fetchone()
    if row is None:
        return None
    return -1 if row[0] is None else int(row[0])


def owns_meeting(meeting_id: int, owner_id: int) -> bool:
    return meeting_owner(meeting_id) == owner_id


def owns_series(series_id: int, owner_id: int) -> bool:
    return series_owner(series_id) == owner_id


_CHANNELS_SQL = """
    CREATE TABLE IF NOT EXISTS {name} (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        owner_id INTEGER,
        name TEXT NOT NULL,
        webhook_url TEXT NOT NULL,
        created_at TEXT NOT NULL,
        kind TEXT NOT NULL DEFAULT 'slack',
        description TEXT NOT NULL DEFAULT '',
        UNIQUE(owner_id, name)
    )
"""


def _init_channels(conn: sqlite3.Connection) -> None:
    """웹에서 등록한 슬랙(·Teams) 웹훅. 채널은 등록한 사람(owner_id = users.id) 것이고,
    그 사람만 보고·보내고·지울 수 있습니다(관리자도 남의 채널은 못 봄).
    webhook_url은 비밀 값이라 API 응답에는 backend/app/slack_export.py가 가린 형태로만 내보냅니다.

    옛 표(이름이 전체에서 UNIQUE, owner_id 없음)는 새 표로 옮깁니다. SQLite는 UNIQUE 조건을
    ALTER로 바꿀 수 없어서 새로 만들고 복사합니다. 옛 채널의 주인은 첫 사이트 관리자입니다
    (관리자가 아직 없으면 NULL로 두고, 누구에게도 안 보이다가 backend/app/auth.py bootstrap()이 관리자에게 줌).
    """
    cols = {row[1] for row in conn.execute("PRAGMA table_info(slack_channels)")}
    if not cols:
        conn.execute(_CHANNELS_SQL.format(name="slack_channels"))
        return
    if "owner_id" not in cols:
        kind = "kind" if "kind" in cols else "'slack'"
        conn.execute(_CHANNELS_SQL.format(name="slack_channels_new"))
        conn.execute(
            f"""
            INSERT INTO slack_channels_new (id, owner_id, name, webhook_url, created_at, kind)
            SELECT id, (SELECT MIN(id) FROM users WHERE is_site_admin = 1), name, webhook_url, created_at, {kind}
            FROM slack_channels
            """
        )
        conn.execute("DROP TABLE slack_channels")
        conn.execute("ALTER TABLE slack_channels_new RENAME TO slack_channels")
    # 채널 설명(2026-12-23). 그 전 표에는 이 칸이 없어서 붙입니다(기존 채널은 빈 설명).
    cols = {row[1] for row in conn.execute("PRAGMA table_info(slack_channels)")}
    if "description" not in cols:
        conn.execute("ALTER TABLE slack_channels ADD COLUMN description TEXT NOT NULL DEFAULT ''")



def _row_to_meeting(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "title": row["title"],
        "participants": json.loads(row["participants"] or "[]"),
        "agenda": row["agenda"] or "",
        "status": row["status"],
        "transcript": json.loads(row["transcript"] or "[]"),
        "summary": row["summary"] or "",
        "decisions": json.loads(row["decisions"] or "[]"),
        "action_items": json.loads(row["action_items"] or "[]"),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "series_id": row["series_id"] if "series_id" in row.keys() else None,
        "audio_source": (row["audio_source"] if "audio_source" in row.keys() else None) or "mic",
        "headline": (row["headline"] if "headline" in row.keys() else None) or "",
    }


def create_meeting(
    title: str,
    participants: list[str] | None = None,
    agenda: str = "",
    db_path: Optional[Path] = None,
    speaker_links: list[tuple[int, str]] | None = None,
    status: str = "draft",
    series_id: Optional[int] = None,
    owner_id: Optional[int] = None,
) -> dict[str, Any]:
    """speaker_links: (저장 화자 id, 이 회의에서의 label). 회의와 같은 트랜잭션에 넣습니다.
    owner_id: 만든 사람(users.id). 비우면 주인 없는 회의가 되어 다음 시작 때 첫 관리자 것이 됩니다(스크립트용)."""
    ts = now_kst()
    with connect(db_path) as conn:
        cur = conn.execute(
            """
            INSERT INTO meetings (title, participants, agenda, status, created_at, updated_at, series_id, owner_id)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (title, json.dumps(participants or [], ensure_ascii=False), agenda, status, ts, ts, series_id, owner_id),
        )
        meeting_id = int(cur.lastrowid)
        conn.executemany(
            "INSERT INTO meeting_speakers (meeting_id, profile_id, label) VALUES (?, ?, ?)",
            [(meeting_id, pid, label) for pid, label in (speaker_links or [])],
        )
    return get_meeting(meeting_id, db_path=db_path)  # type: ignore[return-value]


def list_meetings(owner_id: int, db_path: Optional[Path] = None) -> list[dict[str, Any]]:
    """그 사람의 회의만(최신순)."""
    with connect(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM meetings WHERE owner_id = ? ORDER BY id DESC", (owner_id,)
        ).fetchall()
    return [_row_to_meeting(r) for r in rows]


def get_meeting(meeting_id: int, db_path: Optional[Path] = None) -> Optional[dict[str, Any]]:
    with connect(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM meetings WHERE id = ?", (meeting_id,)
        ).fetchone()
    return _row_to_meeting(row) if row else None


def update_meeting(meeting_id: int, **fields: Any) -> Optional[dict[str, Any]]:
    allowed = {
        "title",
        "participants",
        "agenda",
        "status",
        "transcript",
        "summary",
        "headline",
        "decisions",
        "action_items",
        "audio_source",
    }
    payload: dict[str, Any] = {}
    for key, value in fields.items():
        if key not in allowed or value is None:
            continue
        if key in {"participants", "transcript", "decisions", "action_items"}:
            payload[key] = json.dumps(value, ensure_ascii=False)
        else:
            payload[key] = value
    if not payload:
        return get_meeting(meeting_id)

    payload["updated_at"] = now_kst()
    assignments = ", ".join(f"{k} = ?" for k in payload)
    values = list(payload.values()) + [meeting_id]
    with connect() as conn:
        conn.execute(f"UPDATE meetings SET {assignments} WHERE id = ?", values)
    return get_meeting(meeting_id)


def delete_meeting(meeting_id: int) -> bool:
    """회의와 그 회의에 딸린 목소리 등록·챗봇 대화·녹음 파일을 함께 지웁니다.

    세 표의 DELETE는 한 트랜잭션이라, 중간에 실패하면 모두 되돌아갑니다.
    녹음 폴더는 DB 삭제가 끝난 뒤에 지웁니다.

    AUTOINCREMENT는 지운 번호를 다시 쓰지 않으려고 sqlite_sequence 표에
    지금까지의 최대 번호를 기억합니다. 회의가 하나도 남지 않으면 그 기록을 지워
    다음 회의가 1번부터 시작하게 합니다. 회의가 남아 있으면 그 기록을 남은 회의의
    최대 번호로 낮춰, 다음 번호가 건너뛰지 않게 합니다. 그 사람의 회의가 하나도 남지 않으면
    그 사람의 '전체 회의' 범위 챗봇 대화도 지웁니다. 남겨 두면 근거로 적힌 옛 회의 번호가 새 회의를
    가리키게 되기 때문입니다(그 번호가 남의 회의가 되어도 열 때 주인 확인에서 404).
    """
    with connect() as conn:
        found = conn.execute("SELECT owner_id FROM meetings WHERE id = ?", (meeting_id,)).fetchone()
        if found is None:
            return False
        owner_id = found[0]
        conn.execute("DELETE FROM meetings WHERE id = ?", (meeting_id,))
        conn.execute("DELETE FROM voice_profiles WHERE meeting_id = ?", (meeting_id,))
        conn.execute("DELETE FROM meeting_speakers WHERE meeting_id = ?", (meeting_id,))
        conn.execute("DELETE FROM auto_speakers WHERE meeting_id = ?", (meeting_id,))
        conn.execute("DELETE FROM chat_messages WHERE meeting_id = ?", (meeting_id,))
        # 이 회차가 남긴 할 일 이력을 지우고, 남은 이력으로 현재값을 다시 계산합니다.
        task_store.drop_session(conn, meeting_id, now_kst())
        # speaker_profiles(저장 화자)는 회의에 속하지 않으므로 여기서 지우지 않습니다.
        # 이 사람의 마지막 회의였으면 그 사람의 '전체 회의' 대화도 지웁니다(다른 사람 대화는 그대로).
        if owner_id is not None and conn.execute(
            "SELECT COUNT(*) FROM meetings WHERE owner_id = ?", (owner_id,)
        ).fetchone()[0] == 0:
            conn.execute("DELETE FROM chat_messages WHERE owner_id = ?", (owner_id,))
        if conn.execute("SELECT COUNT(*) FROM meetings").fetchone()[0] == 0:
            conn.execute("DELETE FROM voice_profiles")
            conn.execute("DELETE FROM meeting_speakers")
            conn.execute("DELETE FROM auto_speakers")
            # 채팅은 지우지 않습니다: 회의가 없는 다른 사람의 대화도 남아 있을 수 있습니다.
            conn.execute(
                "DELETE FROM sqlite_sequence "
                "WHERE name IN ('meetings', 'voice_profiles')"
            )
        else:
            # 다음 회의 번호를 "남은 회의 중 가장 큰 번호 + 1"로 맞춥니다.
            # 지운 회의가 마지막 번호였다면 그 번호를 다시 씁니다(중간 번호는 비어 있을 수 있음).
            conn.execute(
                "UPDATE sqlite_sequence SET seq = (SELECT MAX(id) FROM meetings) "
                "WHERE name = 'meetings'"
            )
    shutil.rmtree(Path(VOICE_DIR) / str(meeting_id), ignore_errors=True)
    shutil.rmtree(Path(CAPTURE_DIR) / str(meeting_id), ignore_errors=True)
    return True


def search_meetings(query: str, owner_id: int) -> list[dict[str, Any]]:
    q = f"%{query.strip()}%"
    with connect() as conn:
        rows = conn.execute(
            """
            SELECT * FROM meetings
            WHERE owner_id = ?
              AND (title LIKE ? OR agenda LIKE ? OR summary LIKE ? OR transcript LIKE ?)
            ORDER BY id DESC
            """,
            (owner_id, q, q, q, q),
        ).fetchall()
    return [_row_to_meeting(r) for r in rows]


def upsert_voice_profile(
    meeting_id: int,
    speaker: str,
    prompt: str,
    audio_path: str,
    embedding: list[float],
) -> None:
    ts = now_kst()
    payload = json.dumps(embedding)
    with connect() as conn:
        conn.execute(
            """
            INSERT INTO voice_profiles
                (meeting_id, speaker, prompt, audio_path, embedding, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(meeting_id, speaker) DO UPDATE SET
                prompt = excluded.prompt,
                audio_path = excluded.audio_path,
                embedding = excluded.embedding,
                created_at = excluded.created_at
            """,
            (meeting_id, speaker, prompt, audio_path, payload, ts),
        )


def list_voice_profiles(meeting_id: int) -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute(
            """
            SELECT speaker, prompt, audio_path, created_at
            FROM voice_profiles
            WHERE meeting_id = ?
            ORDER BY speaker
            """,
            (meeting_id,),
        ).fetchall()
    return [
        {
            "speaker": row["speaker"],
            "prompt": row["prompt"],
            "audio_path": row["audio_path"],
            "created_at": row["created_at"],
        }
        for row in rows
    ]


def list_voice_embeddings(meeting_id: int) -> list[dict[str, Any]]:
    """이 회의의 매칭 후보: 회의별 등록 + 이 회의에 고른 저장 화자(label 이름으로).

    다른 회의에서만 고른 저장 화자는 여기 들어오지 않습니다.
    """
    with connect() as conn:
        rows = conn.execute(
            """
            SELECT speaker, embedding
            FROM voice_profiles
            WHERE meeting_id = ?
            UNION ALL
            SELECT ms.label AS speaker, sp.embedding AS embedding
            FROM meeting_speakers ms
            JOIN speaker_profiles sp ON sp.id = ms.profile_id
            WHERE ms.meeting_id = ?
            """,
            (meeting_id, meeting_id),
        ).fetchall()
    return [
        {"speaker": row["speaker"], "embedding": json.loads(row["embedding"])}
        for row in rows
    ]


def voice_registration(meeting_id: int) -> dict[str, Any] | None:
    meeting = get_meeting(meeting_id)
    if not meeting:
        return None
    linked = list_meeting_speakers(meeting_id)
    registered = [item["speaker"] for item in list_voice_profiles(meeting_id)]
    for item in linked:
        if item["label"] not in registered:
            registered.append(item["label"])
    participants = list(meeting.get("participants") or [])
    ready = bool(participants) and all(name in registered for name in participants)
    return {
        "meeting_id": meeting_id,
        "participants": participants,
        "registered": registered,
        "profiles": linked,
        "ready": ready,
    }


# ── 자동 화자 (Speaker 1, 2…) ───────────────────────────────────
#
# 목소리를 등록하지 않은 사람은 실시간으로 지문끼리 묶어 번호를 붙입니다(voice_engine.assign_speaker).
# 라벨은 UI 언어를 따르므로 "Speaker 3"과 "화자 3"은 같은 번호로 봅니다.

AUTO_LABEL_RE = re.compile(r"^(?:Speaker|화자) (\d+)$")


def auto_label(n: int) -> str:
    return tr(f"화자 {n}", f"Speaker {n}")


def auto_label_no(label: str) -> int | None:
    m = AUTO_LABEL_RE.match(label or "")
    return int(m.group(1)) if m else None


def list_auto_speakers(meeting_id: int) -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT id, label, embedding, count FROM auto_speakers WHERE meeting_id = ? ORDER BY id",
            (meeting_id,),
        ).fetchall()
    return [
        {"id": r["id"], "label": r["label"], "embedding": json.loads(r["embedding"]), "count": r["count"]}
        for r in rows
    ]


def add_auto_speaker(meeting_id: int, label: str, embedding: list[float]) -> int:
    with connect() as conn:
        cur = conn.execute(
            "INSERT INTO auto_speakers (meeting_id, label, embedding, count, created_at) VALUES (?, ?, ?, 1, ?)",
            (meeting_id, label, json.dumps(embedding), now_kst()),
        )
        return int(cur.lastrowid)


def update_auto_speaker(speaker_id: int, embedding: list[float], count: int) -> None:
    with connect() as conn:
        conn.execute(
            "UPDATE auto_speakers SET embedding = ?, count = ? WHERE id = ?",
            (json.dumps(embedding), count, speaker_id),
        )


def _merge_vectors(a: list[float], na: int, b: list[float], nb: int) -> list[float]:
    total = max(na + nb, 1)
    mixed = [(x * na + y * nb) / total for x, y in zip(a, b)]
    norm = sum(v * v for v in mixed) ** 0.5 or 1.0
    return [v / norm for v in mixed]


def _relabel_auto_speakers(conn: sqlite3.Connection, meeting_id: int, mapping: dict[str, str]) -> None:
    """auto_speakers 라벨을 바꿉니다. 바뀐 라벨이 겹치면 평균 지문을 합쳐 한 줄로 만듭니다."""
    rows = conn.execute(
        "SELECT id, label, embedding, count FROM auto_speakers WHERE meeting_id = ? ORDER BY id",
        (meeting_id,),
    ).fetchall()
    merged: dict[str, dict[str, Any]] = {}
    for r in rows:
        label = mapping.get(r["label"], r["label"])
        vec, n = json.loads(r["embedding"]), int(r["count"])
        if label in merged:
            keep = merged[label]
            keep["embedding"] = _merge_vectors(keep["embedding"], keep["count"], vec, n)
            keep["count"] += n
            keep["drop"].append(r["id"])
        else:
            merged[label] = {"id": r["id"], "embedding": vec, "count": n, "drop": []}
    # 임시 라벨을 거쳐 바꿔서, 1↔2처럼 서로 바꾸는 경우에도 UNIQUE에 걸리지 않게 합니다.
    for item in merged.values():
        for drop_id in item["drop"]:
            conn.execute("DELETE FROM auto_speakers WHERE id = ?", (drop_id,))
        conn.execute("UPDATE auto_speakers SET label = ? WHERE id = ?", (f"__tmp_{item['id']}", item["id"]))
    for label, item in merged.items():
        conn.execute(
            "UPDATE auto_speakers SET label = ?, embedding = ?, count = ? WHERE id = ?",
            (label, json.dumps(item["embedding"]), item["count"], item["id"]),
        )


def relabel_auto_speakers(meeting_id: int, mapping: dict[str, str]) -> None:
    with connect() as conn:
        _relabel_auto_speakers(conn, meeting_id, mapping)


def _label_forms(label: str) -> list[str]:
    """자유 문장에서 찾을 형태. 자동 라벨은 한/영 두 형태를 모두 찾습니다."""
    n = auto_label_no(label)
    if n is None:
        return [label]
    return [f"Speaker {n}", f"화자 {n}"]


def _text_replacer(mapping: dict[str, str]):
    """여러 라벨을 한 번에 바꾸는 함수. "Speaker 1"이 "Speaker 10"에 걸리지 않게 앞뒤를 확인합니다.

    뒤에는 한글이 와도 됩니다("Speaker 1이" → "김철수이").
    """
    forms: dict[str, str] = {}
    for old, new in mapping.items():
        for form in _label_forms(old):
            forms[form] = new
    if not forms:
        return lambda text: text
    alts = "|".join(re.escape(f) for f in sorted(forms, key=len, reverse=True))
    pattern = re.compile(rf"(?<![A-Za-z0-9_])(?:{alts})(?![A-Za-z0-9_])")
    return lambda text: pattern.sub(lambda m: forms[m.group(0)], text) if text else text


def rename_speakers(meeting_id: int, mapping: dict[str, str]) -> Optional[dict[str, Any]]:
    """회의록 화자 이름을 바꾸고, 그 이름이 쓰인 곳(요약·결정·액션·할 일 추적)을 한 트랜잭션으로 고칩니다.

    mapping: {"Speaker 1": "김철수", ...}. 두 라벨을 같은 이름으로 바꾸면 한 사람으로 합쳐집니다.
    """
    mapping = {old: new for old, new in mapping.items() if old != new}
    with connect() as conn:
        row = conn.execute("SELECT * FROM meetings WHERE id = ?", (meeting_id,)).fetchone()
        if not row:
            return None
        if not mapping:
            return _row_to_meeting(row)
        meeting = _row_to_meeting(row)
        sub = _text_replacer(mapping)

        transcript = [
            dict(u, speaker=mapping.get(u.get("speaker"), u.get("speaker"))) for u in meeting["transcript"]
        ]
        participants: list[str] = []
        for name in meeting["participants"]:
            name = mapping.get(name, name)
            if name not in participants:
                participants.append(name)
        actions = []
        for item in meeting["action_items"]:
            if isinstance(item, dict):
                item = dict(item)
                who = str(item.get("assignee") or "")
                if who:
                    item["assignee"] = mapping.get(who) or sub(who)
                item["task"] = sub(str(item.get("task") or ""))
            actions.append(item)
        conn.execute(
            """
            UPDATE meetings
            SET transcript = ?, participants = ?, summary = ?, headline = ?, decisions = ?, action_items = ?,
                updated_at = ?
            WHERE id = ?
            """,
            (
                json.dumps(transcript, ensure_ascii=False),
                json.dumps(participants, ensure_ascii=False),
                sub(meeting["summary"]),
                sub(meeting["headline"]),
                json.dumps([sub(str(d)) for d in meeting["decisions"]], ensure_ascii=False),
                json.dumps(actions, ensure_ascii=False),
                now_kst(),
                meeting_id,
            ),
        )

        def rename_value(value: Any) -> Any:
            return mapping.get(value, value) if isinstance(value, str) else value

        # 정기 회의 할 일: 이 회차가 정한 담당자, 이 회차의 변경 이력·검토 항목.
        for r in conn.execute(
            "SELECT id, assignee FROM tracked_tasks WHERE assignee_meeting_id = ?", (meeting_id,)
        ).fetchall():
            conn.execute("UPDATE tracked_tasks SET assignee = ? WHERE id = ?", (rename_value(r["assignee"]), r["id"]))
        for r in conn.execute(
            "SELECT id, field, new_value, speaker FROM task_changes WHERE meeting_id = ?", (meeting_id,)
        ).fetchall():
            new_value = rename_value(r["new_value"]) if r["field"] == "assignee" else r["new_value"]
            conn.execute(
                "UPDATE task_changes SET new_value = ?, speaker = ? WHERE id = ?",
                (new_value, rename_value(r["speaker"]), r["id"]),
            )
        for r in conn.execute(
            "SELECT id, field, proposed_value, speaker FROM task_reviews WHERE meeting_id = ?", (meeting_id,)
        ).fetchall():
            proposed = rename_value(r["proposed_value"]) if r["field"] == "assignee" else r["proposed_value"]
            conn.execute(
                "UPDATE task_reviews SET proposed_value = ?, speaker = ? WHERE id = ?",
                (proposed, rename_value(r["speaker"]), r["id"]),
            )
        _relabel_auto_speakers(conn, meeting_id, mapping)
        row = conn.execute("SELECT * FROM meetings WHERE id = ?", (meeting_id,)).fetchone()
    return _row_to_meeting(row)


# ── 저장 화자 (회의와 무관) ─────────────────────────────────────


class DuplicateSpeakerError(ValueError):
    """같은 화자 ID가 이미 있을 때 (API는 409)."""


def _duplicate_speaker(speaker_key: str) -> DuplicateSpeakerError:
    return DuplicateSpeakerError(
        tr(
            f"화자 ID '{speaker_key}'는 이미 등록되어 있습니다. 다른 ID를 쓰세요.",
            f"Speaker ID '{speaker_key}' is already registered. Use a different ID.",
        )
    )


def _row_to_speaker(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "speaker_key": row["speaker_key"],
        "name": row["name"],
        "created_at": row["created_at"],
    }


# 저장 화자는 등록한 사람 것입니다. 화자 ID(speaker_key)는 사람마다 따로라 다른 계정과 겹쳐도 됩니다.


def speaker_key_exists(speaker_key: str, owner_id: int) -> bool:
    with connect() as conn:
        row = conn.execute(
            "SELECT 1 FROM speaker_profiles WHERE speaker_key = ? AND owner_id = ?", (speaker_key, owner_id)
        ).fetchone()
    return row is not None


def add_speaker_profile(
    speaker_key: str,
    name: str,
    prompt: str,
    audio_path: str,
    embedding: list[float],
    owner_id: int,
) -> dict[str, Any]:
    """임베딩까지 성공한 뒤에만 부릅니다. 같은 사람에게 ID가 겹치면 DuplicateSpeakerError."""
    try:
        with connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO speaker_profiles
                    (owner_id, speaker_key, name, prompt, audio_path, embedding, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (owner_id, speaker_key, name, prompt, audio_path, json.dumps(embedding), now_kst()),
            )
            profile_id = int(cur.lastrowid)
            row = conn.execute(
                "SELECT * FROM speaker_profiles WHERE id = ?", (profile_id,)
            ).fetchone()
    except sqlite3.IntegrityError as exc:
        raise _duplicate_speaker(speaker_key) from exc
    return _row_to_speaker(row)


def list_speaker_profiles(owner_id: int) -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT id, speaker_key, name, created_at FROM speaker_profiles WHERE owner_id = ? "
            "ORDER BY name, speaker_key",
            (owner_id,),
        ).fetchall()
    return [_row_to_speaker(r) for r in rows]


def get_speaker_profiles(ids: list[int], owner_id: int) -> list[dict[str, Any]]:
    """요청한 순서대로 돌려줍니다. 없는 id와 남의 화자는 빠집니다."""
    if not ids:
        return []
    marks = ",".join("?" for _ in ids)
    with connect() as conn:
        rows = conn.execute(
            f"SELECT id, speaker_key, name, created_at FROM speaker_profiles WHERE owner_id = ? AND id IN ({marks})",
            [owner_id, *ids],
        ).fetchall()
    by_id = {r["id"]: _row_to_speaker(r) for r in rows}
    return [by_id[i] for i in ids if i in by_id]


def delete_speaker_profile(profile_id: int, owner_id: int) -> Optional[dict[str, Any]]:
    """저장 화자와 회의 연결을 지웁니다. 지운 행(audio_path 포함)을 돌려줍니다. 남의 화자면 None(없음과 같음).

    이미 저장된 회의록은 이름 문자열을 갖고 있어서 그대로 읽힙니다.
    """
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM speaker_profiles WHERE id = ? AND owner_id = ?", (profile_id, owner_id)
        ).fetchone()
        if not row:
            return None
        conn.execute("DELETE FROM meeting_speakers WHERE profile_id = ?", (profile_id,))
        conn.execute("DELETE FROM speaker_profiles WHERE id = ?", (profile_id,))
    return {**_row_to_speaker(row), "audio_path": row["audio_path"]}


def list_meeting_speakers(meeting_id: int) -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute(
            """
            SELECT sp.id, sp.speaker_key, sp.name, ms.label
            FROM meeting_speakers ms
            JOIN speaker_profiles sp ON sp.id = ms.profile_id
            WHERE ms.meeting_id = ?
            ORDER BY ms.label
            """,
            (meeting_id,),
        ).fetchall()
    return [
        {"id": r["id"], "speaker_key": r["speaker_key"], "name": r["name"], "label": r["label"]}
        for r in rows
    ]


def append_utterance(
    meeting_id: int, speaker: str, text: str, timestamp: str | None = None
) -> dict[str, Any] | None:
    """timestamp를 주면(장치 녹음: 녹음 시작 + 발화 시작 위치) 그 시각을, 아니면 지금 시각을 씁니다."""
    meeting = get_meeting(meeting_id)
    if not meeting:
        return None
    cleaned = text.strip()
    transcript = list(meeting.get("transcript") or [])
    if transcript:
        last = transcript[-1]
        if last.get("speaker") == speaker and last.get("text") == cleaned:
            return meeting
    transcript.append(
        {
            "seq": len(transcript) + 1,
            "speaker": speaker,
            "text": cleaned,
            "timestamp": timestamp or now_kst(),
        }
    )
    return update_meeting(meeting_id, transcript=transcript, status="live")


def add_chat_message(
    session_id: str,
    role: str,
    content: str,
    meeting_id: Optional[int] = None,
    sources: Optional[list[dict[str, Any]]] = None,
    *,
    owner_id: int,
) -> dict[str, Any]:
    """대화는 사람마다 따로입니다: 대화 하나는 (owner_id, session_id)로 정해집니다."""
    ts = now_kst()
    with connect() as conn:
        cur = conn.execute(
            """
            INSERT INTO chat_messages (owner_id, session_id, meeting_id, role, content, sources, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                owner_id,
                session_id,
                meeting_id,
                role,
                content,
                json.dumps(sources or [], ensure_ascii=False),
                ts,
            ),
        )
        row_id = int(cur.lastrowid)
    return {
        "id": row_id,
        "session_id": session_id,
        "meeting_id": meeting_id,
        "role": role,
        "content": content,
        "sources": sources or [],
        "created_at": ts,
    }


def list_chat_sessions(owner_id: int, limit: int = 50) -> list[dict[str, Any]]:
    """그 사람의 대화 목록(최근 순). 제목은 그 세션의 첫 질문입니다. 웹 사이드바가 씁니다."""
    with connect() as conn:
        rows = conn.execute(
            """
            SELECT
                c.session_id AS session_id,
                MAX(c.id) AS last_id,
                MAX(c.created_at) AS updated_at,
                COUNT(*) AS message_count,
                (
                    SELECT f.content FROM chat_messages f
                    WHERE f.session_id = c.session_id AND f.owner_id = c.owner_id AND f.role = 'user'
                    ORDER BY f.id LIMIT 1
                ) AS title
            FROM chat_messages c
            WHERE c.owner_id = ?
            GROUP BY c.session_id
            ORDER BY last_id DESC
            LIMIT ?
            """,
            (owner_id, limit),
        ).fetchall()
    return [
        {
            "session_id": row["session_id"],
            "title": (row["title"] or "").strip(),
            "updated_at": row["updated_at"],
            "message_count": row["message_count"],
        }
        for row in rows
    ]


def delete_chat_session(session_id: str, owner_id: int) -> int:
    """그 사람의 한 대화 메시지를 모두 지웁니다. 지운 개수를 돌려줍니다."""
    with connect() as conn:
        cur = conn.execute(
            "DELETE FROM chat_messages WHERE session_id = ? AND owner_id = ?", (session_id, owner_id)
        )
        return int(cur.rowcount or 0)


def list_chat_messages(session_id: str, owner_id: int, limit: int = 50) -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute(
            """
            SELECT * FROM chat_messages
            WHERE session_id = ? AND owner_id = ?
            ORDER BY id DESC
            LIMIT ?
            """,
            (session_id, owner_id, limit),
        ).fetchall()
    items = []
    for row in reversed(rows):
        items.append(
            {
                "id": row["id"],
                "session_id": row["session_id"],
                "meeting_id": row["meeting_id"],
                "role": row["role"],
                "content": row["content"],
                "sources": json.loads(row["sources"] or "[]"),
                "created_at": row["created_at"],
            }
        )
    return items


# ── 보낼 채널 (웹에서 등록한 Slack Incoming Webhook / Teams Workflows 웹훅) ──────────────────


# 모든 함수가 owner_id를 받아 그 사람의 채널만 다룹니다. 남의 채널 id를 넣으면 "없음"과 똑같이 동작합니다.
_CHANNEL_COLS = "id, owner_id, name, webhook_url, created_at, kind, description"


def list_slack_channels(owner_id: int) -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute(
            f"SELECT {_CHANNEL_COLS} FROM slack_channels WHERE owner_id = ? ORDER BY id", (owner_id,)
        ).fetchall()
    return [dict(row) for row in rows]


def get_slack_channel(channel_id: int, owner_id: int) -> Optional[dict[str, Any]]:
    with connect() as conn:
        row = conn.execute(
            f"SELECT {_CHANNEL_COLS} FROM slack_channels WHERE id = ? AND owner_id = ?",
            (channel_id, owner_id),
        ).fetchone()
    return dict(row) if row else None


class DuplicateChannelError(ValueError):
    """같은 사람에게 같은 이름의 채널이 이미 있을 때 (API는 409)."""


def add_slack_channel(
    name: str, webhook_url: str, owner_id: int, kind: str = "slack", description: str = ""
) -> dict[str, Any]:
    """같은 사람에게 같은 이름이 있으면 DuplicateChannelError(다른 사람과는 겹쳐도 됨).
    주소 형식·kind 판별은 호출하는 쪽(slack_export)이 합니다."""
    try:
        with connect() as conn:
            cur = conn.execute(
                "INSERT INTO slack_channels (owner_id, name, webhook_url, created_at, kind, description) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (owner_id, name, webhook_url, now_kst(), kind, description),
            )
            channel_id = int(cur.lastrowid)
    except sqlite3.IntegrityError as exc:
        raise DuplicateChannelError(
            tr(f"'{name}' 이름의 채널이 이미 있습니다.", f"You already have a channel named '{name}'.")
        ) from exc
    channel = get_slack_channel(channel_id, owner_id)
    assert channel is not None
    return channel


def update_slack_channel(
    channel_id: int, owner_id: int, name: str, description: str
) -> Optional[dict[str, Any]]:
    """이름·설명 바꾸기(웹훅 주소는 그대로). 남의 것이거나 없으면 None.
    같은 사람의 다른 채널과 이름이 겹치면 DuplicateChannelError."""
    try:
        with connect() as conn:
            cur = conn.execute(
                "UPDATE slack_channels SET name = ?, description = ? WHERE id = ? AND owner_id = ?",
                (name, description, channel_id, owner_id),
            )
            if cur.rowcount == 0:
                return None
    except sqlite3.IntegrityError as exc:
        raise DuplicateChannelError(
            tr(f"'{name}' 이름의 채널이 이미 있습니다.", f"You already have a channel named '{name}'.")
        ) from exc
    return get_slack_channel(channel_id, owner_id)


def delete_slack_channel(channel_id: int, owner_id: int) -> bool:
    with connect() as conn:
        cur = conn.execute("DELETE FROM slack_channels WHERE id = ? AND owner_id = ?", (channel_id, owner_id))
        return cur.rowcount > 0


# ── 회의 메일 주소록 · 발송 기록 (backend/app/email_export.py) ─────────────────────────────
# 채널과 같이 모든 함수가 owner_id를 받습니다. 남의 주소 id는 "없음"과 똑같이 동작합니다.


def _init_email(conn: sqlite3.Connection) -> None:
    # 예전(계정별 분리 전) 회의 메일 기능이 남긴 email_recipients 표에는 owner_id가 없습니다.
    # CREATE TABLE IF NOT EXISTS는 그 표를 그대로 두므로, 새 구조로 옮기고 남은 주소는 첫 관리자 것으로 합니다.
    if "email_recipients" in {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")} and (
        "owner_id" not in _cols(conn, "email_recipients")
    ):
        conn.execute("ALTER TABLE email_recipients RENAME TO email_recipients_old")
        _create_email_recipients(conn)
        conn.execute(
            f"""
            INSERT OR IGNORE INTO email_recipients (owner_id, name, address, created_at)
            SELECT {_FIRST_ADMIN}, name, lower(trim(address)), created_at FROM email_recipients_old
            WHERE {_FIRST_ADMIN} IS NOT NULL
            """
        )
        conn.execute("DROP TABLE email_recipients_old")
    _create_email_recipients(conn)
    _create_email_sends(conn)


def _create_email_recipients(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS email_recipients (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            owner_id INTEGER NOT NULL,
            name TEXT NOT NULL DEFAULT '',
            address TEXT NOT NULL COLLATE NOCASE,
            created_at TEXT NOT NULL,
            UNIQUE(owner_id, address)
        )
        """
    )


def _create_email_sends(conn: sqlite3.Connection) -> None:
    # sent_at은 UTC epoch 초(int): "최근 1시간" 비교를 숫자로 하려고.
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS email_sends (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            owner_id INTEGER NOT NULL,
            meeting_id INTEGER,
            recipients INTEGER NOT NULL DEFAULT 0,
            sent_at INTEGER NOT NULL
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_email_sends_owner ON email_sends(owner_id, sent_at)")


_RECIPIENT_COLS = "id, name, address, created_at"


def list_email_recipients(owner_id: int) -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute(
            f"SELECT {_RECIPIENT_COLS} FROM email_recipients WHERE owner_id = ? ORDER BY name COLLATE NOCASE, address",
            (owner_id,),
        ).fetchall()
    return [dict(row) for row in rows]


class DuplicateRecipientError(ValueError):
    """같은 사람의 주소록에 같은 주소가 이미 있을 때 (API는 409)."""


def add_email_recipient(owner_id: int, name: str, address: str) -> dict[str, Any]:
    """주소 형식 검사는 호출하는 쪽(email_export)이 합니다. 주소는 소문자로 저장."""
    try:
        with connect() as conn:
            cur = conn.execute(
                "INSERT INTO email_recipients (owner_id, name, address, created_at) VALUES (?, ?, ?, ?)",
                (owner_id, name, address.strip().lower(), now_kst()),
            )
            row = conn.execute(
                f"SELECT {_RECIPIENT_COLS} FROM email_recipients WHERE id = ?", (cur.lastrowid,)
            ).fetchone()
    except sqlite3.IntegrityError as exc:
        raise DuplicateRecipientError(
            tr(f"{address}는 이미 주소록에 있습니다.", f"{address} is already in your address book.")
        ) from exc
    return dict(row)


def update_email_recipient(recipient_id: int, owner_id: int, name: str, address: str) -> Optional[dict[str, Any]]:
    """이름·주소 바꾸기. 남의 것이거나 없으면 None. 다른 항목과 주소가 겹치면 DuplicateRecipientError."""
    try:
        with connect() as conn:
            cur = conn.execute(
                "UPDATE email_recipients SET name = ?, address = ? WHERE id = ? AND owner_id = ?",
                (name, address.strip().lower(), recipient_id, owner_id),
            )
            if cur.rowcount == 0:
                return None
            row = conn.execute(f"SELECT {_RECIPIENT_COLS} FROM email_recipients WHERE id = ?", (recipient_id,)).fetchone()
    except sqlite3.IntegrityError as exc:
        raise DuplicateRecipientError(
            tr(f"{address}는 이미 주소록에 있습니다.", f"{address} is already in your address book.")
        ) from exc
    return dict(row)


def delete_email_recipient(recipient_id: int, owner_id: int) -> bool:
    with connect() as conn:
        cur = conn.execute("DELETE FROM email_recipients WHERE id = ? AND owner_id = ?", (recipient_id, owner_id))
        return cur.rowcount > 0


def record_email_send(owner_id: int, meeting_id: int, recipients: int, sent_at: int) -> None:
    with connect() as conn:
        conn.execute(
            "INSERT INTO email_sends (owner_id, meeting_id, recipients, sent_at) VALUES (?, ?, ?, ?)",
            (owner_id, meeting_id, recipients, sent_at),
        )


def email_sends_since(owner_id: int, since: int) -> list[int]:
    """since(epoch 초) 이후 이 사람이 보낸 메일들의 sent_at(오래된 것부터)."""
    with connect() as conn:
        rows = conn.execute(
            "SELECT sent_at FROM email_sends WHERE owner_id = ? AND sent_at > ? ORDER BY sent_at",
            (owner_id, since),
        ).fetchall()
    return [int(r[0]) for r in rows]


# ── 정기 회의 (shared/task_store.py 머리 주석 참고) ─────────────


def create_series(name: str, description: str = "", *, owner_id: int) -> dict[str, Any]:
    ts = now_kst()
    with connect() as conn:
        cur = conn.execute(
            "INSERT INTO recurring_meetings (name, description, created_at, updated_at, owner_id) VALUES (?, ?, ?, ?, ?)",
            (name, description, ts, ts, owner_id),
        )
        series_id = int(cur.lastrowid)
    series = get_series(series_id)
    assert series is not None
    return series


def get_series(series_id: int) -> Optional[dict[str, Any]]:
    with connect() as conn:
        row = conn.execute("SELECT * FROM recurring_meetings WHERE id = ?", (series_id,)).fetchone()
    if not row:
        return None
    series = dict(row)
    series.pop("owner_id", None)
    return series


def list_series(owner_id: int) -> list[dict[str, Any]]:
    """그 사람의 정기 회의 목록. 회차 수, 마지막 회차 시각, 남은 할 일 수를 함께 돌려줍니다."""
    with connect() as conn:
        rows = conn.execute(
            """
            SELECT r.*,
                (SELECT COUNT(*) FROM meetings m WHERE m.series_id = r.id) AS session_count,
                (SELECT MAX(m.created_at) FROM meetings m WHERE m.series_id = r.id) AS last_session_at,
                (SELECT COUNT(*) FROM tracked_tasks t WHERE t.series_id = r.id AND t.status != 'done') AS open_tasks
            FROM recurring_meetings r
            WHERE r.owner_id = ?
            ORDER BY COALESCE(last_session_at, r.created_at) DESC, r.id DESC
            """,
            (owner_id,),
        ).fetchall()
    out = [dict(r) for r in rows]
    for item in out:
        item.pop("owner_id", None)
    return out


def list_series_sessions(series_id: int) -> list[dict[str, Any]]:
    """회차 목록(오래된 순). session_no는 1부터 매기는 회차 번호입니다."""
    with connect() as conn:
        rows = conn.execute("SELECT * FROM meetings WHERE series_id = ? ORDER BY id", (series_id,)).fetchall()
    out = []
    for i, row in enumerate(rows, start=1):
        m = _row_to_meeting(row)
        out.append(
            {
                "id": m["id"],
                "session_no": i,
                "title": m["title"],
                "status": m["status"],
                "created_at": m["created_at"],
                "summary": m["summary"],
                "utterances": len(m["transcript"]),
            }
        )
    return out


def session_info(meeting: dict[str, Any]) -> Optional[dict[str, Any]]:
    """회차라면 {id, name, session_no}, 일반 회의면 None."""
    series_id = meeting.get("series_id")
    if not series_id:
        return None
    series = get_series(int(series_id))
    if not series:
        return None
    with connect() as conn:
        no = conn.execute(
            "SELECT COUNT(*) FROM meetings WHERE series_id = ? AND id <= ?", (series_id, meeting["id"])
        ).fetchone()[0]
    return {"id": series["id"], "name": series["name"], "session_no": int(no)}


def list_series_tasks(series_id: int) -> list[dict[str, Any]]:
    """정기 회의의 할 일과 각 할 일의 이력(근거 발언 포함)."""
    with connect() as conn:
        tasks = conn.execute(
            "SELECT * FROM tracked_tasks WHERE series_id = ? ORDER BY status = 'done', id", (series_id,)
        ).fetchall()
        changes = conn.execute(
            "SELECT * FROM task_changes WHERE series_id = ? ORDER BY meeting_id, id", (series_id,)
        ).fetchall()
    sessions = {s["id"]: s["session_no"] for s in list_series_sessions(series_id)}
    transcripts: dict[int, list[dict[str, Any]]] = {}

    def transcript_of(meeting_id: int) -> list[dict[str, Any]]:
        if meeting_id not in transcripts:
            m = get_meeting(meeting_id)
            transcripts[meeting_id] = (m or {}).get("transcript") or []
        return transcripts[meeting_id]

    by_task: dict[int, list[dict[str, Any]]] = {}
    for c in changes:
        by_task.setdefault(c["task_id"], []).append(
            {
                "meeting_id": c["meeting_id"],
                "session_no": sessions.get(c["meeting_id"]),
                "field": c["field"],
                "kind": c["kind"],
                "old_value": c["old_value"],
                "new_value": c["new_value"],
                "raw_text": c["raw_text"],
                "speaker": c["speaker"],
                "evidence": task_store.evidence_of(
                    transcript_of(c["meeting_id"]), task_store.loads(c["evidence_seqs"])
                ),
            }
        )
    out = []
    for t in tasks:
        item = task_store.task_row(t)
        item["created_session_no"] = sessions.get(t["created_meeting_id"])
        item["history"] = by_task.get(t["id"], [])
        out.append(item)
    return out


def session_task_changes(meeting_id: int) -> Optional[dict[str, Any]]:
    """한 회차의 '이번 회차의 변경 사항'. 근거는 이 회차 회의록에서 찾아 붙입니다."""
    meeting = get_meeting(meeting_id)
    if not meeting:
        return None
    info = session_info(meeting)
    if not info:
        return {"series": None, "tracked": False, "changes": [], "reviews": []}
    transcript = meeting.get("transcript") or []
    with connect() as conn:
        changes = conn.execute(
            """
            SELECT c.*, t.title AS task_title FROM task_changes c
            JOIN tracked_tasks t ON t.id = c.task_id
            WHERE c.meeting_id = ? ORDER BY c.task_id, c.id
            """,
            (meeting_id,),
        ).fetchall()
        reviews = conn.execute(
            """
            SELECT r.*, t.title AS task_title FROM task_reviews r
            LEFT JOIN tracked_tasks t ON t.id = r.task_id
            WHERE r.meeting_id = ? ORDER BY r.id
            """,
            (meeting_id,),
        ).fetchall()
        task_ids = {c["task_id"] for c in changes}
        current = {}
        for task_id in task_ids:
            row = conn.execute("SELECT * FROM tracked_tasks WHERE id = ?", (task_id,)).fetchone()
            if row:
                current[task_id] = task_store.task_row(row)
        tracked = conn.execute(
            "SELECT 1 FROM task_runs WHERE meeting_id = ?", (meeting_id,)
        ).fetchone() is not None
    return {
        "series": info,
        "tracked": tracked,
        "changes": [
            {
                "task_id": c["task_id"],
                "task_title": c["task_title"],
                "field": c["field"],
                "kind": c["kind"],
                "old_value": c["old_value"],
                "new_value": c["new_value"],
                "raw_text": c["raw_text"],
                "speaker": c["speaker"],
                "evidence": task_store.evidence_of(transcript, task_store.loads(c["evidence_seqs"])),
                "current": current.get(c["task_id"]),
            }
            for c in changes
        ],
        "reviews": [
            {
                "task_id": r["task_id"],
                "task_title": r["task_title"],
                "candidate_ids": task_store.loads(r["candidate_ids"]),
                "title": r["title"],
                "field": r["field"],
                "proposed_value": r["proposed_value"],
                "raw_text": r["raw_text"],
                "reason_code": r["reason_code"],
                "speaker": r["speaker"],
                "evidence": task_store.evidence_of(transcript, task_store.loads(r["evidence_seqs"])),
            }
            for r in reviews
        ],
    }
