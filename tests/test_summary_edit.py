"""Summary ▸ Edit: PATCH /api/v1/meetings/{id} with headline · summary · decisions · action_items."""

from tests import _env

import unittest

from fastapi.testclient import TestClient

from backend.app.main import app
from shared import auth_store, db

CSRF = {"X-Requested-With": "meetcap"}


def login(username: str, password: str) -> TestClient:
    client = TestClient(app)
    res = client.post("/api/v1/auth/login", json={"username": username, "password": password}, headers=CSRF)
    assert res.status_code == 200, res.text
    return client


class SummaryEdit(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with db.connect() as conn:
            cls.owner_id = auth_store.create_user(conn, "sumedit", "sum-edit-pass1!")
            auth_store.create_user(conn, "sumother", "sum-other-pass1!")
        cls.owner = login("sumedit", "sum-edit-pass1!")
        cls.other = login("sumother", "sum-other-pass1!")

    def setUp(self):
        self.mid = _env.add_meeting(
            "Planning",
            self.owner_id,
            summary="Old summary",
            headline="Old headline",
            decisions=["Old decision"],
            action_items=[{"assignee": "Sam", "task": "Old task", "status": "open"}],
            status="analyzed",
        )
        self.addCleanup(db.delete_meeting, self.mid)

    def patch(self, client, body):
        return client.patch(f"/api/v1/meetings/{self.mid}", json=body, headers=CSRF)

    def test_saves_and_cleans_up(self):
        res = self.patch(
            self.owner,
            {
                "headline": "  New   headline ",
                "summary": "  New summary\nsecond line  ",
                "decisions": ["  Ship on Friday ", "", "   "],
                "action_items": [
                    {"assignee": " Pat ", "task": "  Write  the notes ", "due": " Fri ", "status": "open"},
                    {"assignee": "Nobody", "task": "   "},  # no task → dropped
                ],
            },
        )
        self.assertEqual(res.status_code, 200, res.text)
        m = db.get_meeting(self.mid)
        self.assertEqual(m["headline"], "New headline")
        self.assertEqual(m["summary"], "New summary\nsecond line")
        self.assertEqual(m["decisions"], ["Ship on Friday"])
        self.assertEqual(m["action_items"], [{"assignee": "Pat", "task": "Write the notes", "due": "Fri", "status": "open"}])
        self.assertEqual(m["title"], "Planning")  # untouched fields stay

    def test_can_clear_lists(self):
        self.assertEqual(self.patch(self.owner, {"decisions": [], "action_items": []}).status_code, 200)
        m = db.get_meeting(self.mid)
        self.assertEqual((m["decisions"], m["action_items"]), ([], []))
        self.assertEqual(m["summary"], "Old summary")

    def test_title(self):
        self.assertEqual(self.patch(self.owner, {"title": "  Q3   Planning "}).status_code, 200)
        self.assertEqual(db.get_meeting(self.mid)["title"], "Q3 Planning")
        self.assertEqual(self.patch(self.owner, {"title": "   "}).status_code, 400)
        self.assertEqual(self.patch(self.owner, {"title": "x" * 201}).status_code, 422)
        self.assertEqual(db.get_meeting(self.mid)["title"], "Q3 Planning")

    def test_participants_and_agenda(self):
        res = self.patch(self.owner, {"participants": [" Alex ", "", "Sam", "Alex", "Jordan  Lee"], "agenda": "  Budget  "})
        self.assertEqual(res.status_code, 200, res.text)
        m = db.get_meeting(self.mid)
        self.assertEqual(m["participants"], ["Alex", "Sam", "Jordan Lee"])
        self.assertEqual(m["agenda"], "Budget")
        self.assertEqual(self.patch(self.owner, {"participants": [], "agenda": ""}).status_code, 200)
        m = db.get_meeting(self.mid)
        self.assertEqual((m["participants"], m["agenda"]), ([], ""))

    def test_other_account_cannot_edit(self):
        self.assertEqual(self.patch(self.other, {"summary": "Hacked"}).status_code, 404)
        self.assertEqual(db.get_meeting(self.mid)["summary"], "Old summary")


if __name__ == "__main__":
    unittest.main()
