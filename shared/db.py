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
  slack_channels    웹에서 등록한 슬랙 웹훅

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

from shared import task_store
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
                speaker_key TEXT NOT NULL UNIQUE,
                name TEXT NOT NULL,
                prompt TEXT NOT NULL DEFAULT '',
                audio_path TEXT NOT NULL DEFAULT '',
                embedding TEXT NOT NULL,
                created_at TEXT NOT NULL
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
        # 웹에서 등록한 슬랙 Incoming Webhook. webhook_url은 비밀 값이라
        # API 응답에는 backend/app/slack_export.py가 가린 형태로만 내보냅니다.
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS slack_channels (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL UNIQUE,
                webhook_url TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        # Settings ▸ Email에서 저장한 받는 사람. 보내기는 backend/app/email_export.py.
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS email_recipients (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL DEFAULT '',
                address TEXT NOT NULL UNIQUE,
                created_at TEXT NOT NULL
            )
            """
        )
        # 정기 회의 · 추적 할 일 · 변경 이력 (shared/task_store.py). 기존 표는 건드리지 않고
        # meetings에 series_id 칸만 더합니다(NULL = 일반 회의).
        task_store.init_schema(conn)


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
) -> dict[str, Any]:
    """speaker_links: (저장 화자 id, 이 회의에서의 label). 회의와 같은 트랜잭션에 넣습니다."""
    ts = now_kst()
    with connect(db_path) as conn:
        cur = conn.execute(
            """
            INSERT INTO meetings (title, participants, agenda, status, created_at, updated_at, series_id)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (title, json.dumps(participants or [], ensure_ascii=False), agenda, status, ts, ts, series_id),
        )
        meeting_id = int(cur.lastrowid)
        conn.executemany(
            "INSERT INTO meeting_speakers (meeting_id, profile_id, label) VALUES (?, ?, ?)",
            [(meeting_id, pid, label) for pid, label in (speaker_links or [])],
        )
    return get_meeting(meeting_id, db_path=db_path)  # type: ignore[return-value]


def list_meetings(db_path: Optional[Path] = None) -> list[dict[str, Any]]:
    with connect(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM meetings ORDER BY id DESC"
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
    최대 번호로 낮춰, 다음 번호가 건너뛰지 않게 합니다. 이때 '전체 회의' 범위의 챗봇 대화도
    지웁니다. 남겨 두면 근거로 적힌 옛 회의 번호가 새 회의를 가리키게 되기 때문입니다.
    """
    with connect() as conn:
        cur = conn.execute("DELETE FROM meetings WHERE id = ?", (meeting_id,))
        if cur.rowcount == 0:
            return False
        conn.execute("DELETE FROM voice_profiles WHERE meeting_id = ?", (meeting_id,))
        conn.execute("DELETE FROM meeting_speakers WHERE meeting_id = ?", (meeting_id,))
        conn.execute("DELETE FROM auto_speakers WHERE meeting_id = ?", (meeting_id,))
        conn.execute("DELETE FROM chat_messages WHERE meeting_id = ?", (meeting_id,))
        # 이 회차가 남긴 할 일 이력을 지우고, 남은 이력으로 현재값을 다시 계산합니다.
        task_store.drop_session(conn, meeting_id, now_kst())
        # speaker_profiles(저장 화자)는 회의에 속하지 않으므로 여기서 지우지 않습니다.
        if conn.execute("SELECT COUNT(*) FROM meetings").fetchone()[0] == 0:
            conn.execute("DELETE FROM voice_profiles")
            conn.execute("DELETE FROM meeting_speakers")
            conn.execute("DELETE FROM auto_speakers")
            conn.execute("DELETE FROM chat_messages")
            conn.execute(
                "DELETE FROM sqlite_sequence "
                "WHERE name IN ('meetings', 'voice_profiles', 'chat_messages')"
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


def search_meetings(query: str) -> list[dict[str, Any]]:
    q = f"%{query.strip()}%"
    with connect() as conn:
        rows = conn.execute(
            """
            SELECT * FROM meetings
            WHERE title LIKE ? OR agenda LIKE ? OR summary LIKE ? OR transcript LIKE ?
            ORDER BY id DESC
            """,
            (q, q, q, q),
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


def speaker_key_exists(speaker_key: str) -> bool:
    with connect() as conn:
        row = conn.execute(
            "SELECT 1 FROM speaker_profiles WHERE speaker_key = ?", (speaker_key,)
        ).fetchone()
    return row is not None


def add_speaker_profile(
    speaker_key: str,
    name: str,
    prompt: str,
    audio_path: str,
    embedding: list[float],
) -> dict[str, Any]:
    """임베딩까지 성공한 뒤에만 부릅니다. ID가 겹치면 DuplicateSpeakerError."""
    try:
        with connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO speaker_profiles
                    (speaker_key, name, prompt, audio_path, embedding, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (speaker_key, name, prompt, audio_path, json.dumps(embedding), now_kst()),
            )
            profile_id = int(cur.lastrowid)
            row = conn.execute(
                "SELECT * FROM speaker_profiles WHERE id = ?", (profile_id,)
            ).fetchone()
    except sqlite3.IntegrityError as exc:
        raise _duplicate_speaker(speaker_key) from exc
    return _row_to_speaker(row)


def list_speaker_profiles() -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT id, speaker_key, name, created_at FROM speaker_profiles ORDER BY name, speaker_key"
        ).fetchall()
    return [_row_to_speaker(r) for r in rows]


def get_speaker_profiles(ids: list[int]) -> list[dict[str, Any]]:
    """요청한 순서대로 돌려줍니다. 없는 id는 빠집니다."""
    if not ids:
        return []
    marks = ",".join("?" for _ in ids)
    with connect() as conn:
        rows = conn.execute(
            f"SELECT id, speaker_key, name, created_at FROM speaker_profiles WHERE id IN ({marks})",
            list(ids),
        ).fetchall()
    by_id = {r["id"]: _row_to_speaker(r) for r in rows}
    return [by_id[i] for i in ids if i in by_id]


def delete_speaker_profile(profile_id: int) -> Optional[dict[str, Any]]:
    """저장 화자와 회의 연결을 지웁니다. 지운 행(audio_path 포함)을 돌려줍니다.

    이미 저장된 회의록은 이름 문자열을 갖고 있어서 그대로 읽힙니다.
    """
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM speaker_profiles WHERE id = ?", (profile_id,)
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
) -> dict[str, Any]:
    ts = now_kst()
    with connect() as conn:
        cur = conn.execute(
            """
            INSERT INTO chat_messages (session_id, meeting_id, role, content, sources, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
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


def list_chat_sessions(limit: int = 50) -> list[dict[str, Any]]:
    """대화 목록(최근 순). 제목은 그 세션의 첫 질문입니다. 웹 사이드바가 씁니다."""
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
                    WHERE f.session_id = c.session_id AND f.role = 'user'
                    ORDER BY f.id LIMIT 1
                ) AS title
            FROM chat_messages c
            GROUP BY c.session_id
            ORDER BY last_id DESC
            LIMIT ?
            """,
            (limit,),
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


def delete_chat_session(session_id: str) -> int:
    """한 대화의 메시지를 모두 지웁니다. 지운 개수를 돌려줍니다."""
    with connect() as conn:
        cur = conn.execute("DELETE FROM chat_messages WHERE session_id = ?", (session_id,))
        return int(cur.rowcount or 0)


def list_chat_messages(session_id: str, limit: int = 50) -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute(
            """
            SELECT * FROM chat_messages
            WHERE session_id = ?
            ORDER BY id DESC
            LIMIT ?
            """,
            (session_id, limit),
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


# ── 슬랙 채널 (웹에서 등록한 Incoming Webhook) ──────────────────


def list_slack_channels() -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT id, name, webhook_url, created_at FROM slack_channels ORDER BY id"
        ).fetchall()
    return [dict(row) for row in rows]


def get_slack_channel(channel_id: int) -> Optional[dict[str, Any]]:
    with connect() as conn:
        row = conn.execute(
            "SELECT id, name, webhook_url, created_at FROM slack_channels WHERE id = ?",
            (channel_id,),
        ).fetchone()
    return dict(row) if row else None


class DuplicateChannelError(ValueError):
    """같은 이름의 슬랙 채널이 이미 있을 때 (API는 409)."""


def add_slack_channel(name: str, webhook_url: str) -> dict[str, Any]:
    """이름이 이미 있으면 DuplicateChannelError. 주소 형식 검사는 호출하는 쪽(slack_export)이 합니다."""
    try:
        with connect() as conn:
            cur = conn.execute(
                "INSERT INTO slack_channels (name, webhook_url, created_at) VALUES (?, ?, ?)",
                (name, webhook_url, now_kst()),
            )
            channel_id = int(cur.lastrowid)
    except sqlite3.IntegrityError as exc:
        raise DuplicateChannelError(
            tr(f"'{name}' 이름의 채널이 이미 있습니다.", f"A channel named '{name}' already exists.")
        ) from exc
    channel = get_slack_channel(channel_id)
    assert channel is not None
    return channel


def delete_slack_channel(channel_id: int) -> bool:
    with connect() as conn:
        cur = conn.execute("DELETE FROM slack_channels WHERE id = ?", (channel_id,))
        return cur.rowcount > 0


# ── 이메일 받는 사람 (backend/app/email_export.py) ─────────────


def list_email_recipients() -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT id, name, address, created_at FROM email_recipients ORDER BY name = '', name, address"
        ).fetchall()
    return [dict(row) for row in rows]


class DuplicateRecipientError(ValueError):
    """같은 주소가 이미 저장돼 있을 때 (API는 409)."""


def add_email_recipient(name: str, address: str) -> dict[str, Any]:
    """주소 형식 검사는 호출하는 쪽(email_export)이 합니다."""
    try:
        with connect() as conn:
            cur = conn.execute(
                "INSERT INTO email_recipients (name, address, created_at) VALUES (?, ?, ?)",
                (name, address, now_kst()),
            )
            rid = int(cur.lastrowid)
    except sqlite3.IntegrityError as exc:
        raise DuplicateRecipientError(
            tr(f"{address} 은(는) 이미 저장되어 있습니다.", f"{address} is already saved.")
        ) from exc
    return {"id": rid, "name": name, "address": address, "created_at": now_kst()}


def delete_email_recipient(recipient_id: int) -> bool:
    with connect() as conn:
        cur = conn.execute("DELETE FROM email_recipients WHERE id = ?", (recipient_id,))
        return cur.rowcount > 0


# ── 정기 회의 (shared/task_store.py 머리 주석 참고) ─────────────


def create_series(name: str, description: str = "") -> dict[str, Any]:
    ts = now_kst()
    with connect() as conn:
        cur = conn.execute(
            "INSERT INTO recurring_meetings (name, description, created_at, updated_at) VALUES (?, ?, ?, ?)",
            (name, description, ts, ts),
        )
        series_id = int(cur.lastrowid)
    series = get_series(series_id)
    assert series is not None
    return series


def get_series(series_id: int) -> Optional[dict[str, Any]]:
    with connect() as conn:
        row = conn.execute("SELECT * FROM recurring_meetings WHERE id = ?", (series_id,)).fetchone()
    return dict(row) if row else None


def list_series() -> list[dict[str, Any]]:
    """정기 회의 목록. 회차 수, 마지막 회차 시각, 남은 할 일 수를 함께 돌려줍니다."""
    with connect() as conn:
        rows = conn.execute(
            """
            SELECT r.*,
                (SELECT COUNT(*) FROM meetings m WHERE m.series_id = r.id) AS session_count,
                (SELECT MAX(m.created_at) FROM meetings m WHERE m.series_id = r.id) AS last_session_at,
                (SELECT COUNT(*) FROM tracked_tasks t WHERE t.series_id = r.id AND t.status != 'done') AS open_tasks
            FROM recurring_meetings r
            ORDER BY COALESCE(last_session_at, r.created_at) DESC, r.id DESC
            """
        ).fetchall()
    return [dict(r) for r in rows]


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
