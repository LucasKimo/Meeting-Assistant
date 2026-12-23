"""채널은 등록한 사람 것: 로그인한 누구나 추가·삭제하지만 남의 채널은 보기·보내기·삭제 모두 불가
(관리자 포함). .env 기본 채널은 관리자만 (backend/app/main.py, slack_export.py)."""

from tests import _env

import unittest
from unittest import mock

from fastapi.testclient import TestClient

from backend.app import slack_export
from backend.app.main import app
from shared import auth_store, config, db

SLACK_A = "https://hooks.slack.com/services/T000/B000/aaaaSECRETa"
SLACK_B = "https://hooks.slack.com/services/T000/B000/bbbbSECRETb"
DEFAULT = "https://hooks.slack.com/services/T000/B000/ddddSECRETd"
CSRF = {"X-Requested-With": "meetcap"}


def login(username: str, password: str) -> TestClient:
    client = TestClient(app)
    res = client.post("/api/v1/auth/login", json={"username": username, "password": password}, headers=CSRF)
    assert res.status_code == 200, res.text
    return client


class ChannelOwner(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with db.connect() as conn:
            cls.admin_id = auth_store.create_user(conn, "boss", "boss-pass-123", display_name="Boss", is_site_admin=True)
            cls.alice_id = auth_store.create_user(conn, "alice", "alice-pass-123", display_name="Alice")
            cls.bob_id = auth_store.create_user(conn, "bob", "bob-pass-123", display_name="Bob")
        cls.admin = login("boss", "boss-pass-123")
        cls.alice = login("alice", "alice-pass-123")
        cls.bob = login("bob", "bob-pass-123")
        # 회의도 사람마다 따로라, 각자 자기 회의로 보냅니다.
        cls.meetings = {
            uid: _env.add_meeting("Weekly", uid, summary="We met.", status="analyzed")
            for uid in (cls.admin_id, cls.alice_id, cls.bob_id)
        }
        cls.meeting_id = cls.meetings[cls.alice_id]

    @classmethod
    def tearDownClass(cls):
        for meeting_id in cls.meetings.values():
            db.delete_meeting(meeting_id)

    def setUp(self):
        self.sent: list[str] = []
        patcher = mock.patch.object(slack_export, "_send", lambda url, text: self.sent.append(url))
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        for owner in (self.admin_id, self.alice_id, self.bob_id):
            for c in db.list_slack_channels(owner):
                db.delete_slack_channel(c["id"], owner)

    def add(self, client: TestClient, name: str, url: str) -> int:
        res = client.post("/api/v1/slack/channels", json={"name": name, "webhook_url": url}, headers=CSRF)
        self.assertEqual(res.status_code, 200, res.text)
        return res.json()["id"]

    def names(self, client: TestClient) -> list[str]:
        return [c["name"] for c in client.get("/api/v1/slack/channels").json()["channels"]]

    def test_everyone_can_add_and_remove_their_own(self):
        self.assertTrue(self.alice.get("/api/v1/slack/channels").json()["editable"])
        cid = self.add(self.alice, "dev", SLACK_A)
        self.assertEqual(self.names(self.alice), ["dev"])
        self.assertEqual(self.alice.delete(f"/api/v1/slack/channels/{cid}", headers=CSRF).status_code, 200)
        self.assertEqual(self.names(self.alice), [])

    def test_others_cannot_see_send_or_delete(self):
        cid = self.add(self.alice, "dev", SLACK_A)
        for other, uid in ((self.bob, self.bob_id), (self.admin, self.admin_id)):  # 관리자도 불가
            self.assertNotIn("dev", self.names(other))
            res = other.post(f"/api/v1/meetings/{self.meetings[uid]}/slack", json={"channel_id": cid}, headers=CSRF)
            self.assertEqual(res.status_code, 404)
            res = other.post("/api/v1/slack/message", json={"text": "hi", "channel_id": cid}, headers=CSRF)
            self.assertEqual(res.status_code, 404)
            res = other.delete(f"/api/v1/slack/channels/{cid}", headers=CSRF)
            self.assertEqual(res.status_code, 404)
        self.assertEqual(self.sent, [])  # 아무것도 보내지지 않음
        self.assertEqual(self.names(self.alice), ["dev"])  # 그대로 남음

    def test_owner_can_send(self):
        cid = self.add(self.alice, "dev", SLACK_A)
        res = self.alice.post(f"/api/v1/meetings/{self.meeting_id}/slack", json={"channel_id": cid}, headers=CSRF)
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(self.sent, [SLACK_A])

    def test_same_name_for_different_people(self):
        self.add(self.alice, "dev", SLACK_A)
        self.add(self.bob, "dev", SLACK_B)
        res = self.alice.post("/api/v1/slack/channels", json={"name": "dev", "webhook_url": SLACK_B}, headers=CSRF)
        self.assertEqual(res.status_code, 409)

    def test_description_saved_and_listed(self):
        res = self.alice.post(
            "/api/v1/slack/channels",
            json={"name": "dev", "description": "  Daily   updates ", "webhook_url": SLACK_A},
            headers=CSRF,
        )
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(res.json()["description"], "Daily updates")
        self.add(self.alice, "general", SLACK_B)  # no description
        listed = {c["name"]: c["description"] for c in self.alice.get("/api/v1/slack/channels").json()["channels"]}
        self.assertEqual(listed, {"dev": "Daily updates", "general": ""})
        long = self.alice.post(
            "/api/v1/slack/channels", json={"name": "x", "description": "a" * 201, "webhook_url": SLACK_A}, headers=CSRF
        )
        self.assertEqual(long.status_code, 422)

    def test_edit_name_and_description(self):
        cid = self.add(self.alice, "dev", SLACK_A)
        self.add(self.alice, "general", SLACK_B)
        url = f"/api/v1/slack/channels/{cid}"
        res = self.alice.put(url, json={"name": " #team-dev ", "description": " New   desc "}, headers=CSRF)
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual((res.json()["name"], res.json()["description"]), ("team-dev", "New desc"))
        stored = db.get_slack_channel(cid, self.alice_id)
        self.assertEqual(stored["webhook_url"], SLACK_A)  # the webhook URL is not changed
        # same name as another of my channels -> 409, empty name -> 400
        self.assertEqual(self.alice.put(url, json={"name": "general"}, headers=CSRF).status_code, 409)
        self.assertEqual(self.alice.put(url, json={"name": "  #  "}, headers=CSRF).status_code, 400)
        # someone else's channel -> 404
        self.assertEqual(self.bob.put(url, json={"name": "mine"}, headers=CSRF).status_code, 404)

    def test_old_table_gets_description_column(self):
        import sqlite3
        conn = sqlite3.connect(":memory:")
        conn.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, is_site_admin INTEGER)")
        conn.execute(
            "CREATE TABLE slack_channels (id INTEGER PRIMARY KEY AUTOINCREMENT, owner_id INTEGER, name TEXT NOT NULL, "
            "webhook_url TEXT NOT NULL, created_at TEXT NOT NULL, kind TEXT NOT NULL DEFAULT 'slack', UNIQUE(owner_id, name))"
        )
        conn.execute("INSERT INTO slack_channels (owner_id, name, webhook_url, created_at) VALUES (1, 'old', 'u', 't')")
        db._init_channels(conn)
        db._init_channels(conn)  # running again changes nothing
        self.assertEqual(conn.execute("SELECT name, description FROM slack_channels").fetchall(), [("old", "")])

    def test_default_channel_is_admin_only(self):
        with mock.patch.object(config, "SLACK_WEBHOOK_URL", DEFAULT):
            self.assertTrue(any(c["default"] for c in self.admin.get("/api/v1/slack/channels").json()["channels"]))
            self.assertFalse(any(c["default"] for c in self.alice.get("/api/v1/slack/channels").json()["channels"]))
            res = self.alice.post(f"/api/v1/meetings/{self.meeting_id}/slack", json={}, headers=CSRF)
            self.assertEqual(res.status_code, 400)
            res = self.admin.post(f"/api/v1/meetings/{self.meetings[self.admin_id]}/slack", json={}, headers=CSRF)
            self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(self.sent, [DEFAULT])

    def test_meeting_list_has_no_transcript(self):
        meeting_id = _env.add_meeting("Light", self.bob_id, transcript=[{"seq": 1, "speaker": "A", "text": "hi"}])
        try:
            row = next(r for r in self.bob.get("/api/v1/meetings").json() if r["id"] == meeting_id)
            self.assertNotIn("transcript", row)
            self.assertEqual(row["utterance_count"], 1)
            self.assertEqual(len(self.bob.get(f"/api/v1/meetings/{meeting_id}").json()["transcript"]), 1)
        finally:
            db.delete_meeting(meeting_id)


class Migration(unittest.TestCase):
    def test_old_table_moves_to_first_admin(self):
        """옛 표(이름 전체 UNIQUE, owner_id 없음)가 새 표로 옮겨지고 주인은 첫 관리자."""
        import sqlite3
        import tempfile
        from pathlib import Path

        path = Path(tempfile.mkdtemp(prefix="meetcap-mig-")) / "old.db"
        conn = sqlite3.connect(path)
        conn.execute(
            "CREATE TABLE slack_channels (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE,"
            " webhook_url TEXT NOT NULL, created_at TEXT NOT NULL)"
        )
        conn.execute("INSERT INTO slack_channels (name, webhook_url, created_at) VALUES ('미팅', ?, 'x')", (SLACK_A,))
        conn.commit()
        conn.close()
        db.init_db(path)  # users 표가 비어 있으니 주인은 NULL(아무에게도 안 보임)
        with db.connect(path) as c:
            uid = auth_store.create_user(c, "root", "root-pass-123", is_site_admin=True)
            c.execute("UPDATE slack_channels SET owner_id = ? WHERE owner_id IS NULL", (uid,))  # bootstrap과 같은 일
            rows = c.execute("SELECT name, owner_id, kind FROM slack_channels").fetchall()
        self.assertEqual([tuple(r) for r in rows], [("미팅", uid, "slack")])


if __name__ == "__main__":
    unittest.main()
