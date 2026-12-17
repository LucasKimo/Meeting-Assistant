"""챗봇 자료: 단어가 안 겹치는 질문에도 전체 회의 목록이 들어가고 번호(#id)는 없음 (backend/app/graph/chat.py)."""

from tests import _env

import unittest

from backend.app.graph.chat import retrieve_node
from shared import db


OWNER = 9001  # 이 테스트 회의들의 주인(users.id). 다른 계정 회의는 목록에 안 들어감.


class Catalog(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ids = [
            _env.add_meeting("Saturday Meeting", OWNER, agenda="Test Meeting", status="live"),
            _env.add_meeting("Weekly Meeting — Session 1", OWNER, agenda="Test", status="analyzed", summary="S1"),
            _env.add_meeting("Weekly Meeting — Session 2", OWNER, agenda="Test2", status="analyzed", summary="S2"),
            _env.add_meeting("Speaker Test", OWNER, agenda="Test", status="analyzed", summary="ST"),
        ]
        cls.ids.append(_env.add_meeting("Someone Else's Meeting", OWNER + 1, agenda="Secret"))

    @classmethod
    def tearDownClass(cls):
        for meeting_id in cls.ids:
            db.delete_meeting(meeting_id)

    def test_list_question_sees_every_meeting(self):
        context = retrieve_node({"question": "현재 미팅들 리스트로 보여줘", "meeting_id": None, "owner_id": OWNER})["context"]
        catalog = context.split("\n\n")[0]
        for title in ["Saturday Meeting", "Weekly Meeting — Session 1", "Weekly Meeting — Session 2", "Speaker Test"]:
            self.assertIn(title, catalog)
        self.assertNotIn("Someone Else", context)
        self.assertNotIn("#", catalog)
        self.assertIn("요약 전", catalog)  # Saturday Meeting (live)

    def test_one_meeting_has_no_catalog(self):
        context = retrieve_node({"question": "요약", "meeting_id": self.ids[3], "owner_id": OWNER})["context"]
        self.assertNotIn("Saturday Meeting", context)
        self.assertIn("Speaker Test", context)

    def test_other_owners_meeting_gives_no_material(self):
        context = retrieve_node({"question": "요약", "meeting_id": self.ids[-1], "owner_id": OWNER})["context"]
        self.assertNotIn("Secret", context)


if __name__ == "__main__":
    unittest.main()
