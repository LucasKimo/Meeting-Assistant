"""테스트 공통 준비: 진짜 DB(data/meeting.db) 대신 임시 폴더의 새 DB를 씁니다.

shared.config가 처음 import될 때 DATABASE_PATH를 읽으므로, 모든 테스트 파일은
다른 프로젝트 모듈보다 먼저 `from tests import _env` 를 import해야 합니다.
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

TMP = Path(tempfile.mkdtemp(prefix="meetcap-test-"))
os.environ["DATABASE_PATH"] = str(TMP / "test.db")
# 녹음 폴더도 임시 폴더로: db.delete_meeting()이 VOICE_DIR/<id>, CAPTURE_DIR/<id>를 지우므로,
# 진짜 폴더를 쓰면 테스트 회의와 번호가 같은 실제 회의의 녹음이 지워집니다.
os.environ["VOICE_DIR"] = str(TMP / "voices")
os.environ["CAPTURE_DIR"] = str(TMP / "captures")
os.environ["TEAMS_ENABLED"] = "false"
os.environ["SLACK_WEBHOOK_URL"] = ""
os.environ["SLACK_WEB_CHANNELS"] = "true"
os.environ["AUTH_REQUIRED"] = "true"
os.environ["DEFAULT_LANG"] = "ko"
os.environ["COOKIE_SECURE"] = "false"

from shared import config, db  # noqa: E402

assert Path(config.DATABASE_PATH) == TMP / "test.db", "tests must never touch data/meeting.db"
assert Path(config.VOICE_DIR).is_relative_to(TMP) and Path(config.CAPTURE_DIR).is_relative_to(TMP), (
    "tests must never touch data/voices or data/captures"
)
db.init_db()


def add_meeting(title: str, owner_id: int | None = None, **fields) -> int:
    """회의 한 건을 만들고 필요한 칸을 채워 id를 돌려줍니다. owner_id는 회의 주인(users.id)."""
    meeting = db.create_meeting(title, fields.pop("participants", []), fields.pop("agenda", ""), owner_id=owner_id)
    meeting_id = int(meeting["id"])
    if fields:
        db.update_meeting(meeting_id, **fields)
    return meeting_id
