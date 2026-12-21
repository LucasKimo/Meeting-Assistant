"""회의 메일 보내기 (backend/app/email_export.py, POST /api/v1/meetings/{id}/email, /api/v1/email/recipients).
실제 메일은 보내지 않습니다: smtplib.SMTP를 가짜로 바꿔 보낸 메시지를 확인합니다."""

from tests import _env

import unittest
from unittest import mock

from fastapi.testclient import TestClient

from backend.app import mailer
from backend.app.main import app
from shared import auth_store, config, db

CSRF = {"X-Requested-With": "meetcap"}


class FakeSMTP:
    """smtplib.SMTP 대신. 보낸 메시지를 sent에 모읍니다."""

    sent: list = []

    def __init__(self, host, port, timeout=None):
        self.host = host

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def starttls(self, context=None):
        pass

    def login(self, user, password):
        pass

    def send_message(self, msg):
        FakeSMTP.sent.append(msg)


def login(username: str, password: str) -> TestClient:
    client = TestClient(app)
    res = client.post("/api/v1/auth/login", json={"username": username, "password": password}, headers=CSRF)
    assert res.status_code == 200, res.text
    return client


class EmailExport(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with db.connect() as conn:
            cls.eve_id = auth_store.create_user(
                conn, "erin", "erin-pass-1234", display_name="Erin Kim", email="erin@example.com"
            )
            cls.max_id = auth_store.create_user(conn, "maxx", "max-pass-1234")  # 이메일 없는 옛 계정
        cls.eve = login("erin", "erin-pass-1234")
        cls.max = login("maxx", "max-pass-1234")
        cls.meeting_id = _env.add_meeting(
            "Budget Review",
            cls.eve_id,
            participants=["Eve", "Sam"],
            summary="We reviewed the <b>Q3</b> budget.",
            decisions=["Cut travel by 10%"],
            action_items=[{"assignee": "Sam", "task": "Send the new plan"}],
            headline="Budget trimmed for Q3",
            status="analyzed",
        )

    @classmethod
    def tearDownClass(cls):
        db.delete_meeting(cls.meeting_id)

    def setUp(self):
        FakeSMTP.sent = []
        self.patches = [
            mock.patch.object(config, "SMTP_HOST", "smtp.example.com"),
            mock.patch.object(config, "SMTP_USER", "noreply@meetcap.test"),
            mock.patch.object(config, "SMTP_FROM", ""),
            mock.patch.object(config, "SMTP_SECURITY", "starttls"),
            mock.patch.object(mailer.smtplib, "SMTP", FakeSMTP),
        ]
        for p in self.patches:
            p.start()
        with db.connect() as conn:
            conn.execute("DELETE FROM email_sends")
            conn.execute("DELETE FROM email_recipients")

    def tearDown(self):
        mock.patch.stopall()

    def send(self, client=None, **body):
        return (client or self.eve).post(f"/api/v1/meetings/{self.meeting_id}/email", json=body, headers=CSRF)

    # ── 보내기 ───────────────────────────────────────────────

    def test_sends_one_mail_with_summary_to_everyone(self):
        saved = self.eve.post(
            "/api/v1/email/recipients", json={"name": "Sam Lee", "address": "Sam@Example.com"}, headers=CSRF
        ).json()
        res = self.send(recipient_ids=[saved["id"]], addresses=["pat@example.org", "sam@example.com"])
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(res.json()["to"], ["sam@example.com", "pat@example.org"])  # 중복 제거
        self.assertEqual(len(FakeSMTP.sent), 1)
        msg = FakeSMTP.sent[0]
        self.assertEqual(msg["To"], "sam@example.com, pat@example.org")
        self.assertEqual(msg["Reply-To"], "erin@example.com")
        self.assertIn("noreply@meetcap.test", msg["From"])
        self.assertIn("Budget Review", msg["Subject"])
        text = msg.get_body(preferencelist=("plain",)).get_content()
        for expected in ("Budget trimmed for Q3", "Cut travel by 10%", "Sam: Send the new plan", "Erin Kim"):
            self.assertIn(expected, text)
        html_body = msg.get_body(preferencelist=("html",)).get_content()
        self.assertIn("&lt;b&gt;Q3&lt;/b&gt;", html_body)  # 회의 내용의 태그는 글자로
        self.assertNotIn("<b>Q3</b>", html_body)

    def test_no_reply_to_without_account_email(self):
        mid = _env.add_meeting("Max meeting", self.max_id, summary="ok")
        try:
            res = self.max.post(f"/api/v1/meetings/{mid}/email", json={"addresses": ["a@example.com"]}, headers=CSRF)
            self.assertEqual(res.status_code, 200, res.text)
            self.assertIsNone(FakeSMTP.sent[0]["Reply-To"])
        finally:
            db.delete_meeting(mid)

    def test_rejects_header_injection_and_bad_addresses(self):
        for bad in ("a@example.com\nBcc: x@evil.com", "a@example.com, b@example.com", "<a@example.com>", "nope"):
            res = self.send(addresses=[bad])
            self.assertEqual(res.status_code, 400, bad)
        self.assertEqual(FakeSMTP.sent, [])

    def test_needs_at_least_one_recipient(self):
        self.assertEqual(self.send(addresses=[]).status_code, 400)

    def test_recipient_limit(self):
        too_many = [f"p{i}@example.com" for i in range(config.EMAIL_MAX_RECIPIENTS + 1)]
        self.assertEqual(self.send(addresses=too_many).status_code, 400)
        self.assertEqual(FakeSMTP.sent, [])

    def test_hourly_limit(self):
        with mock.patch.object(config, "EMAIL_SENDS_PER_HOUR", 2):
            self.assertEqual(self.send(addresses=["a@example.com"]).status_code, 200)
            self.assertEqual(self.send(addresses=["a@example.com"]).status_code, 200)
            res = self.send(addresses=["a@example.com"])
            self.assertEqual(res.status_code, 429, res.text)
            # 한도는 계정별: 다른 계정은 그대로 보냄
            mid = _env.add_meeting("Max meeting", self.max_id, summary="ok")
            try:
                res = self.max.post(f"/api/v1/meetings/{mid}/email", json={"addresses": ["a@example.com"]}, headers=CSRF)
                self.assertEqual(res.status_code, 200, res.text)
            finally:
                db.delete_meeting(mid)
        self.assertEqual(len(FakeSMTP.sent), 3)

    def test_not_configured(self):
        with mock.patch.object(config, "SMTP_HOST", ""):
            res = self.send(addresses=["a@example.com"])
            self.assertEqual(res.status_code, 400)
            status = self.eve.get("/api/v1/email/recipients").json()
            self.assertFalse(status["configured"])
            self.assertEqual(status["sender"], "")

    def test_smtp_failure_is_502_without_secrets(self):
        with mock.patch.object(FakeSMTP, "send_message", side_effect=OSError("secret-server-reply")):
            res = self.send(addresses=["a@example.com"])
        self.assertEqual(res.status_code, 502)
        self.assertNotIn("secret-server-reply", res.text)
        self.assertEqual(db.email_sends_since(self.eve_id, 0), [])  # 실패는 한도에 안 셈

    def test_status_hides_smtp_login(self):
        body = self.eve.get("/api/v1/email/recipients").json()
        self.assertTrue(body["configured"])
        self.assertEqual(body["sender"], "noreply@meetcap.test")
        self.assertNotIn("password", str(body).lower())

    # ── 주소록은 계정별 ──────────────────────────────────────

    def test_address_book_is_private(self):
        saved = self.eve.post(
            "/api/v1/email/recipients", json={"name": "Sam", "address": "sam@example.com"}, headers=CSRF
        ).json()
        self.assertEqual([r["address"] for r in self.eve.get("/api/v1/email/recipients").json()["recipients"]], ["sam@example.com"])
        self.assertEqual(self.max.get("/api/v1/email/recipients").json()["recipients"], [])
        # 남의 주소 id로 보내기·지우기 = 404
        mid = _env.add_meeting("Max meeting", self.max_id, summary="ok")
        try:
            res = self.max.post(f"/api/v1/meetings/{mid}/email", json={"recipient_ids": [saved["id"]]}, headers=CSRF)
            self.assertEqual(res.status_code, 404)
        finally:
            db.delete_meeting(mid)
        self.assertEqual(self.max.delete(f"/api/v1/email/recipients/{saved['id']}", headers=CSRF).status_code, 404)
        self.assertEqual(self.eve.delete(f"/api/v1/email/recipients/{saved['id']}", headers=CSRF).status_code, 200)

    def test_edit_recipient(self):
        add = lambda name, addr: self.eve.post(  # noqa: E731
            "/api/v1/email/recipients", json={"name": name, "address": addr}, headers=CSRF
        ).json()
        sam = add("Sam", "sam@example.com")
        pat = add("Pat", "pat@example.com")
        put = lambda client, rid, body: client.put(f"/api/v1/email/recipients/{rid}", json=body, headers=CSRF)  # noqa: E731
        res = put(self.eve, sam["id"], {"name": "  Sam   Lee ", "address": " Sam.Lee@Example.com "})
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual((res.json()["name"], res.json()["address"]), ("Sam Lee", "sam.lee@example.com"))
        listed = {r["id"]: r for r in self.eve.get("/api/v1/email/recipients").json()["recipients"]}
        self.assertEqual(listed[sam["id"]]["address"], "sam.lee@example.com")
        # Same address as another saved row → 409; a bad address or a blank name → 400.
        self.assertEqual(put(self.eve, sam["id"], {"name": "Sam", "address": "PAT@example.com"}).status_code, 409)
        self.assertEqual(put(self.eve, sam["id"], {"name": "Sam", "address": "a@b.com\nBcc: x@y.com"}).status_code, 400)
        self.assertEqual(put(self.eve, sam["id"], {"name": "   ", "address": "sam@example.com"}).status_code, 400)
        # Keeping its own address is fine.
        self.assertEqual(put(self.eve, pat["id"], {"name": "Pat Kim", "address": "pat@example.com"}).status_code, 200)
        # Another account cannot edit it (404), and the row stays as it was.
        self.assertEqual(put(self.max, pat["id"], {"name": "Hacked", "address": "h@example.com"}).status_code, 404)
        self.assertEqual(put(self.eve, 999999, {"name": "X", "address": "x@example.com"}).status_code, 404)
        listed = {r["id"]: r for r in self.eve.get("/api/v1/email/recipients").json()["recipients"]}
        self.assertEqual((listed[pat["id"]]["name"], listed[pat["id"]]["address"]), ("Pat Kim", "pat@example.com"))

    def test_address_book_validation(self):
        add = lambda body: self.eve.post("/api/v1/email/recipients", json=body, headers=CSRF)  # noqa: E731
        self.assertEqual(add({"name": "Sam", "address": "sam@example.com"}).status_code, 200)
        self.assertEqual(add({"name": "Sam 2", "address": "SAM@example.com"}).status_code, 409)  # 같은 주소
        self.assertEqual(add({"name": "Bad", "address": "not-an-address"}).status_code, 400)
        self.assertEqual(add({"name": "   ", "address": "x@example.com"}).status_code, 400)

    def test_other_account_cannot_send_my_meeting(self):
        self.assertEqual(self.send(self.max, addresses=["a@example.com"]).status_code, 404)
        self.assertEqual(FakeSMTP.sent, [])




class OldEmailTableMigration(unittest.TestCase):
    """An old DB still has the pre-account email_recipients table (no owner_id): it is rebuilt per account."""

    def test_rebuilds_table_without_owner_id(self):
        import sqlite3

        conn = sqlite3.connect(":memory:")
        conn.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, is_site_admin INTEGER NOT NULL DEFAULT 0)")
        conn.execute("INSERT INTO users (id, is_site_admin) VALUES (7, 1)")
        conn.execute(
            "CREATE TABLE email_recipients (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL DEFAULT '',"
            " address TEXT NOT NULL UNIQUE, created_at TEXT NOT NULL)"
        )
        conn.execute("INSERT INTO email_recipients (name, address, created_at) VALUES ('Old', ' Old@Example.com', 'x')")
        db._init_email(conn)
        db._init_email(conn)  # running again changes nothing
        self.assertIn("owner_id", db._cols(conn, "email_recipients"))
        rows = conn.execute("SELECT owner_id, name, address FROM email_recipients").fetchall()
        self.assertEqual(rows, [(7, "Old", "old@example.com")])  # kept, given to the first admin
        self.assertIsNone(conn.execute("SELECT name FROM sqlite_master WHERE name = 'email_recipients_old'").fetchone())
        conn.execute("INSERT INTO email_recipients (owner_id, name, address, created_at) VALUES (8, 'B', 'old@example.com', 'y')")
        conn.close()


if __name__ == "__main__":
    unittest.main()
