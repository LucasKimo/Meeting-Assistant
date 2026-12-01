"""정기 회의 · 추적 할 일 · 변경 이력 저장 (SQLite).

용어
----
  정기 회의(recurring_meetings)  여러 회차를 묶는 공간. 예: 주간 개발 회의
  회차                           meetings 행 중 series_id가 정기 회의 id인 것
  일반 회의                      series_id가 NULL인 meetings 행 (기존 회의 전부)

표
--
  recurring_meetings  id, name, description
  tracked_tasks       정기 회의 안에서 추적하는 할 일. 현재 담당자·기한·상태를 들고 있음
  task_changes        할 일 필드 하나의 값이 한 회차에서 확정된 기록 (이력)
                      UNIQUE(task_id, meeting_id, field) → 같은 회차를 다시 분석해도 한 줄
  task_reviews        자동 반영하지 않은 '확인 필요' 항목 (제안, 모호한 후보, 근거 부족 등)

최신 값 보호 정책 (이벤트 → 현재값 재계산)
-----------------------------------------
tracked_tasks의 담당자·기한·상태는 직접 덮어쓰지 않습니다. 언제나 task_changes에서
"회차 순서(meetings.id)가 가장 늦은 기록"을 골라 다시 계산합니다(recompute_task).
그래서 2차를 나중에 다시 분석해도 3차에서 확정한 담당자가 남습니다.
한 회차를 다시 분석하면 그 회차의 기록만 지우고 새로 넣은 뒤, 같은 트랜잭션에서
현재값을 다시 계산합니다. 중간에 실패하면 전부 되돌아가 현재값과 이력이 어긋나지 않습니다.
"""

from __future__ import annotations

import json
import sqlite3
from typing import Any, Iterable

FIELDS = ("assignee", "due", "status")

SCHEMA = (
    """
    CREATE TABLE IF NOT EXISTS recurring_meetings (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        description TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS tracked_tasks (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        series_id INTEGER NOT NULL,
        title TEXT NOT NULL,
        assignee TEXT,
        due_date TEXT,
        status TEXT NOT NULL DEFAULT 'open',
        assignee_meeting_id INTEGER,
        due_meeting_id INTEGER,
        status_meeting_id INTEGER,
        created_meeting_id INTEGER NOT NULL,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_tracked_tasks_series ON tracked_tasks(series_id)",
    """
    CREATE TABLE IF NOT EXISTS task_changes (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        task_id INTEGER NOT NULL,
        series_id INTEGER NOT NULL,
        meeting_id INTEGER NOT NULL,
        field TEXT NOT NULL,
        kind TEXT NOT NULL,
        old_value TEXT,
        new_value TEXT,
        raw_text TEXT,
        speaker TEXT,
        evidence_seqs TEXT NOT NULL DEFAULT '[]',
        created_at TEXT NOT NULL,
        UNIQUE(task_id, meeting_id, field)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_task_changes_meeting ON task_changes(meeting_id)",
    """
    CREATE TABLE IF NOT EXISTS task_reviews (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        series_id INTEGER NOT NULL,
        meeting_id INTEGER NOT NULL,
        task_id INTEGER,
        candidate_ids TEXT NOT NULL DEFAULT '[]',
        title TEXT NOT NULL DEFAULT '',
        field TEXT,
        proposed_value TEXT,
        raw_text TEXT,
        reason_code TEXT NOT NULL,
        speaker TEXT,
        evidence_seqs TEXT NOT NULL DEFAULT '[]',
        created_at TEXT NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_task_reviews_meeting ON task_reviews(meeting_id)",
    # 변경 감지를 마친 회차. '변경 사항 없음'과 '아직 분석 안 함'을 구분합니다.
    """
    CREATE TABLE IF NOT EXISTS task_runs (
        meeting_id INTEGER PRIMARY KEY,
        series_id INTEGER NOT NULL,
        candidates INTEGER NOT NULL DEFAULT 0,
        ran_at TEXT NOT NULL
    )
    """,
)


def init_schema(conn: sqlite3.Connection) -> None:
    for sql in SCHEMA:
        conn.execute(sql)
    cols = {row[1] for row in conn.execute("PRAGMA table_info(meetings)")}
    if "series_id" not in cols:
        # 기존 회의는 모두 NULL = 일반 회의. 데이터는 그대로입니다.
        conn.execute("ALTER TABLE meetings ADD COLUMN series_id INTEGER")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_meetings_series ON meetings(series_id)")
    if "audio_source" not in cols:
        # 녹음 입력: NULL/'mic' = 브라우저 마이크(기존), 'device' = 장치 재생음(WASAPI loopback).
        conn.execute("ALTER TABLE meetings ADD COLUMN audio_source TEXT")
    if "headline" not in cols:
        # 요약을 한 줄로 줄인 문장(회의 요약 화면 맨 위). 기존 회의는 비어 있다가 처음 볼 때 만듭니다.
        conn.execute("ALTER TABLE meetings ADD COLUMN headline TEXT NOT NULL DEFAULT ''")


# ── 현재값 재계산 ─────────────────────────────────────────────


def recompute_task(conn: sqlite3.Connection, task_id: int, ts: str) -> None:
    """이력을 회차 순서대로 다시 훑어 old_value와 현재값을 맞춥니다. 이력이 없으면 할 일을 지웁니다."""
    rows = conn.execute(
        "SELECT id, field, new_value, meeting_id FROM task_changes WHERE task_id = ? ORDER BY meeting_id, id",
        (task_id,),
    ).fetchall()
    if not rows:
        conn.execute("DELETE FROM tracked_tasks WHERE id = ?", (task_id,))
        return
    current: dict[str, Any] = {f: None for f in FIELDS}
    source: dict[str, Any] = {f: None for f in FIELDS}
    for row in rows:
        field = row["field"]
        conn.execute("UPDATE task_changes SET old_value = ? WHERE id = ?", (current.get(field), row["id"]))
        current[field] = row["new_value"]
        source[field] = row["meeting_id"]
    conn.execute(
        """
        UPDATE tracked_tasks SET
            assignee = ?, due_date = ?, status = ?,
            assignee_meeting_id = ?, due_meeting_id = ?, status_meeting_id = ?,
            updated_at = ?
        WHERE id = ?
        """,
        (
            current["assignee"],
            current["due"],
            current["status"] or "open",
            source["assignee"],
            source["due"],
            source["status"],
            ts,
            task_id,
        ),
    )


def drop_session(conn: sqlite3.Connection, meeting_id: int, ts: str) -> set[int]:
    """한 회차가 남긴 이력·확인 필요 항목을 지우고 영향받은 할 일을 재계산합니다.

    다른 회차의 이력이 없는(이 회차가 만든) 할 일은 함께 지워집니다.
    """
    touched = {
        r[0] for r in conn.execute("SELECT DISTINCT task_id FROM task_changes WHERE meeting_id = ?", (meeting_id,))
    }
    touched |= {r[0] for r in conn.execute("SELECT id FROM tracked_tasks WHERE created_meeting_id = ?", (meeting_id,))}
    conn.execute("DELETE FROM task_changes WHERE meeting_id = ?", (meeting_id,))
    conn.execute("DELETE FROM task_reviews WHERE meeting_id = ?", (meeting_id,))
    conn.execute("DELETE FROM task_runs WHERE meeting_id = ?", (meeting_id,))
    for task_id in touched:
        recompute_task(conn, task_id, ts)
    return touched


def delete_series_data(conn: sqlite3.Connection, series_id: int) -> None:
    conn.execute("DELETE FROM task_changes WHERE series_id = ?", (series_id,))
    conn.execute("DELETE FROM task_reviews WHERE series_id = ?", (series_id,))
    conn.execute("DELETE FROM task_runs WHERE series_id = ?", (series_id,))
    conn.execute("DELETE FROM tracked_tasks WHERE series_id = ?", (series_id,))


# ── 읽기 ─────────────────────────────────────────────────────


def task_row(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "series_id": row["series_id"],
        "title": row["title"],
        "assignee": row["assignee"],
        "due_date": row["due_date"],
        "status": row["status"],
        "created_meeting_id": row["created_meeting_id"],
        "updated_at": row["updated_at"],
    }


def evidence_of(transcript: list[dict[str, Any]], seqs: Iterable[int]) -> list[dict[str, Any]]:
    """저장된 회의록에서 발언을 찾아 화자·시각·문장을 돌려줍니다. 모델이 쓴 인용문은 쓰지 않습니다."""
    by_seq = {int(u["seq"]): u for u in transcript if u.get("seq") is not None}
    out = []
    for seq in seqs:
        u = by_seq.get(int(seq))
        if u:
            out.append(
                {"seq": int(seq), "speaker": u.get("speaker"), "timestamp": u.get("timestamp"), "text": u.get("text")}
            )
    return out


def loads(value: str | None) -> Any:
    return json.loads(value or "[]")
