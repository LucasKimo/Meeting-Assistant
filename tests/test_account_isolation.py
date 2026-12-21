"""계정별 분리: 어떤 계정도(사이트 관리자 포함) 다른 계정의 회의·정기 회의·저장 화자·채팅·작업을
보거나 바꿀 수 없음. 남의 id는 "없음"과 똑같이 404 (backend/app/main.py _guard_ids, shared/db.py)."""

from tests import _env

import sqlite3
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from backend.app import main
from backend.app.main import app
from shared import auth_store, db

CSRF = {"X-Requested-With": "meetcap"}


def login(username: str, password: str) -> TestClient:
    client = TestClient(app)
    res = client.post("/api/v1/auth/login", json={"username": username, "password": password}, headers=CSRF)
    assert res.status_code == 200, res.text
    return client


class Isolation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with db.connect() as conn:
            cls.root_id = auth_store.create_user(conn, "root1", "root-pass-123", is_site_admin=True)
            cls.ann_id = auth_store.create_user(conn, "ann", "ann-pass-1234")
            cls.ben_id = auth_store.create_user(conn, "ben", "ben-pass-1234")
        cls.root = login("root1", "root-pass-123")
        cls.ann = login("ann", "ann-pass-1234")
        cls.ben = login("ben", "ben-pass-1234")

        # Ann의 데이터: 정기 회의, 그 회차인 회의, 저장 화자, 채팅
        cls.series_id = cls.ann.post("/api/v1/series", json={"name": "Ann Weekly"}, headers=CSRF).json()["id"]
        res = cls.ann.post(
            "/api/v1/meetings",
            json={"title": "Ann Secret", "participants": ["A"], "agenda": "secret plan", "series_id": cls.series_id},
            headers=CSRF,
        )
        assert res.status_code == 200, res.text
        cls.meeting_id = res.json()["id"]
        db.update_meeting(
            cls.meeting_id,
            transcript=[{"seq": 1, "speaker": "Speaker 1", "text": "launch codes"}],
            summary="secret summary",
            status="analyzed",
        )
        cls.profile = db.add_speaker_profile("ann-voice", "Ann", "", "", [0.1, 0.2], cls.ann_id)
        res = cls.ann.post("/api/v1/chat/s-ann/messages", json={"role": "user", "content": "ann question"}, headers=CSRF)
        assert res.status_code == 200, res.text

    @classmethod
    def tearDownClass(cls):
        db.delete_meeting(cls.meeting_id)
        db.delete_speaker_profile(cls.profile["id"], cls.ann_id)

    # ── 목록에 안 보임 ───────────────────────────────────────

    def test_owner_sees_own_data(self):
        self.assertIn(self.meeting_id, [m["id"] for m in self.ann.get("/api/v1/meetings").json()])
        self.assertEqual(self.ann.get(f"/api/v1/meetings/{self.meeting_id}").status_code, 200)
        self.assertIn(self.series_id, [s["id"] for s in self.ann.get("/api/v1/series").json()])
        self.assertEqual(self.ann.get(f"/api/v1/series/{self.series_id}").status_code, 200)
        self.assertEqual([s["speaker_key"] for s in self.ann.get("/api/v1/speakers").json()], ["ann-voice"])
        self.assertEqual([s["session_id"] for s in self.ann.get("/api/v1/chat/sessions").json()], ["s-ann"])
        self.assertEqual(len(self.ann.get("/api/v1/chat/s-ann").json()), 1)
        self.assertEqual([m["id"] for m in self.ann.get("/api/v1/meetings/search/launch").json()], [self.meeting_id])

    def test_lists_hide_other_accounts(self):
        for other in (self.ben, self.root):  # 사이트 관리자도 못 봄
            self.assertNotIn(self.meeting_id, [m["id"] for m in other.get("/api/v1/meetings").json()])
            self.assertEqual(other.get("/api/v1/meetings/search/launch").json(), [])
            self.assertNotIn(self.series_id, [s["id"] for s in other.get("/api/v1/series").json()])
            self.assertEqual(other.get("/api/v1/speakers").json(), [])
            self.assertEqual(other.get("/api/v1/chat/sessions").json(), [])
            self.assertEqual(other.get("/api/v1/chat/s-ann").json(), [])

    # ── id로 열기·바꾸기 = 404 ───────────────────────────────

    def test_other_accounts_get_404_by_id(self):
        m, s = self.meeting_id, self.series_id
        calls = [
            ("GET", f"/api/v1/meetings/{m}", None),
            ("GET", f"/api/v1/meetings/{m}/task-changes", None),
            ("GET", f"/api/v1/meetings/{m}/voices", None),
            ("PATCH", f"/api/v1/meetings/{m}", {"title": "hacked"}),
            ("POST", f"/api/v1/meetings/{m}/speakers/rename", {"renames": {"Speaker 1": "X"}}),
            ("POST", f"/api/v1/meetings/{m}/headline", None),
            ("POST", f"/api/v1/meetings/{m}/slack", {}),
            ("POST", f"/api/v1/meetings/{m}/email", {"addresses": ["someone@example.com"]}),
            ("POST", f"/api/v1/meetings/{m}/finish", None),
            ("POST", f"/api/v1/jobs/finish/{m}", None),
            ("PUT", f"/api/v1/meetings/{m}/transcript", {"meeting_id": m, "utterances": []}),
            ("POST", "/api/v1/meetings/analyze", {"meeting_id": m}),
            ("POST", "/api/v1/jobs/analyze", {"meeting_id": m}),
            ("POST", "/api/v1/chat", {"question": "what?", "meeting_id": m}),
            ("GET", f"/api/v1/series/{s}", None),
            ("DELETE", f"/api/v1/speakers/{self.profile['id']}", None),
            ("DELETE", "/api/v1/chat/s-ann", None),
            ("DELETE", f"/api/v1/meetings/{m}", None),
        ]
        for other in (self.ben, self.root):
            for method, path, body in calls:
                res = other.request(method, path, json=body, headers=CSRF)
                self.assertEqual(res.status_code, 404, f"{method} {path}: {res.status_code} {res.text}")
        # 아무것도 바뀌거나 지워지지 않음
        meeting = db.get_meeting(self.meeting_id)
        self.assertEqual(meeting["title"], "Ann Secret")
        self.assertEqual(meeting["transcript"][0]["speaker"], "Speaker 1")
        self.assertEqual(len(db.list_chat_messages("s-ann", self.ann_id)), 1)
        self.assertEqual(len(db.list_speaker_profiles(self.ann_id)), 1)

    def test_cannot_attach_others_series_or_speaker(self):
        res = self.ben.post("/api/v1/meetings", json={"title": "x", "series_id": self.series_id}, headers=CSRF)
        self.assertEqual(res.status_code, 400)
        res = self.ben.post("/api/v1/meetings", json={"title": "x", "speaker_ids": [self.profile["id"]]}, headers=CSRF)
        self.assertEqual(res.status_code, 400)
        self.assertEqual(db.list_meetings(self.ben_id), [])

    def test_same_chat_session_id_stays_separate(self):
        res = self.ben.post("/api/v1/chat/s-ann/messages", json={"role": "user", "content": "ben q"}, headers=CSRF)
        self.assertEqual(res.status_code, 200)
        try:
            self.assertEqual([c["content"] for c in self.ben.get("/api/v1/chat/s-ann").json()], ["ben q"])
            self.assertEqual([c["content"] for c in self.ann.get("/api/v1/chat/s-ann").json()], ["ann question"])
        finally:
            db.delete_chat_session("s-ann", self.ben_id)

    def test_same_speaker_id_for_different_accounts(self):
        other = db.add_speaker_profile("ann-voice", "Ben's Ann", "", "", [0.3], self.ben_id)
        try:
            self.assertEqual([s["name"] for s in db.list_speaker_profiles(self.ben_id)], ["Ben's Ann"])
            with self.assertRaises(db.DuplicateSpeakerError):
                db.add_speaker_profile("ann-voice", "Again", "", "", [0.3], self.ann_id)
        finally:
            db.delete_speaker_profile(other["id"], self.ben_id)

    def test_jobs_are_private(self):
        job_id = main._start_once(self.meeting_id, "test", lambda job: {"ok": True})
        self.assertEqual(self.ann.get(f"/api/v1/jobs/{job_id}").status_code, 200)
        self.assertEqual(self.ben.get(f"/api/v1/jobs/{job_id}").status_code, 404)
        self.assertEqual(self.ben.get("/api/v1/jobs/not-a-real-job").status_code, 404)

    def test_deleting_last_meeting_keeps_other_peoples_chats(self):
        mine = _env.add_meeting("Ben only", self.ben_id)
        db.add_chat_message("s-ben", "user", "keep?", owner_id=self.ben_id)
        db.delete_meeting(mine)  # Ben의 마지막 회의 → Ben의 대화만 지워짐
        self.assertEqual(db.list_chat_messages("s-ben", self.ben_id), [])
        self.assertEqual(len(db.list_chat_messages("s-ann", self.ann_id)), 1)


class OwnerMigration(unittest.TestCase):
    def test_old_rows_go_to_first_admin_and_db_is_backed_up(self):
        folder = Path(tempfile.mkdtemp(prefix="meetcap-own-"))
        path = folder / "old.db"
        conn = sqlite3.connect(path)
        conn.execute(
            "CREATE TABLE meetings (id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL,"
            " participants TEXT NOT NULL DEFAULT '[]', agenda TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'draft',"
            " transcript TEXT NOT NULL DEFAULT '[]', summary TEXT NOT NULL DEFAULT '', decisions TEXT NOT NULL DEFAULT '[]',"
            " action_items TEXT NOT NULL DEFAULT '[]', created_at TEXT NOT NULL, updated_at TEXT NOT NULL)"
        )
        conn.execute("INSERT INTO meetings (title, created_at, updated_at) VALUES ('Old', 'x', 'x')")
        conn.execute(
            "CREATE TABLE speaker_profiles (id INTEGER PRIMARY KEY AUTOINCREMENT, speaker_key TEXT NOT NULL UNIQUE,"
            " name TEXT NOT NULL, prompt TEXT NOT NULL DEFAULT '', audio_path TEXT NOT NULL DEFAULT '',"
            " embedding TEXT NOT NULL, created_at TEXT NOT NULL)"
        )
        conn.execute("INSERT INTO speaker_profiles (id, speaker_key, name, embedding, created_at) VALUES (7, 'k', 'K', '[]', 'x')")
        conn.execute(
            "CREATE TABLE chat_messages (id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT NOT NULL, meeting_id INTEGER,"
            " role TEXT NOT NULL, content TEXT NOT NULL, sources TEXT NOT NULL DEFAULT '[]', created_at TEXT NOT NULL)"
        )
        conn.execute("INSERT INTO chat_messages (session_id, role, content, created_at) VALUES ('s', 'user', 'hi', 'x')")
        conn.commit()
        conn.close()

        db.init_db(path)  # 계정이 아직 없음 → 주인 NULL(아무에게도 안 보임)
        self.assertEqual(len(list(folder.glob("old.db.bak-*"))), 1)
        with db.connect(path) as c:
            self.assertEqual(c.execute("SELECT owner_id FROM meetings").fetchone()[0], None)
            uid = auth_store.create_user(c, "first", "first-pass-123", is_site_admin=True)
            db.claim_orphans(c)  # bootstrap()이 하는 일
            for table in ("meetings", "speaker_profiles", "chat_messages"):
                self.assertEqual(c.execute(f"SELECT owner_id FROM {table}").fetchone()[0], uid, table)
            self.assertEqual(c.execute("SELECT id FROM speaker_profiles").fetchone()[0], 7)  # id 유지
        db.init_db(path)  # 두 번째 시작: 더 옮길 것이 없으니 백업도 다시 안 만듦
        self.assertEqual(len(list(folder.glob("old.db.bak-*"))), 1)


if __name__ == "__main__":
    unittest.main()
