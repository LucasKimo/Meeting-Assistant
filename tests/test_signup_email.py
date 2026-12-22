"""회원가입: Username·Email(필수, 계정 하나에 하나)·Password → 메일로 받은 6자리 코드를 넣어야 계정 생성.
로그인은 아이디 또는 이메일 (backend/app/auth.py, shared/auth_store.py)."""

from tests import _env  # noqa: F401

import unittest
from unittest import mock

from fastapi.testclient import TestClient

from backend.app import auth, mailer
from backend.app.main import app
from shared import auth_store, db

CSRF = {"X-Requested-With": "meetcap"}
PASSWORD = "pass-word-123"


def login(username: str, password: str = PASSWORD):
    return TestClient(app).post("/api/v1/auth/login", json={"username": username, "password": password}, headers=CSRF)


class Signup(unittest.TestCase):
    def setUp(self):
        # 진짜 메일 대신 코드를 가로챔
        self.mails: list[tuple[str, str]] = []
        self.addCleanup(mock.patch.stopall)
        mock.patch.object(mailer, "is_configured", return_value=True).start()
        mock.patch.object(mailer, "send_mail", side_effect=lambda to, subject, text, html=None: self.mails.append((to, subject))).start()
        with db.connect() as conn:  # 테스트마다 잠금·대기 가입 초기화
            conn.execute("DELETE FROM login_attempts")
            conn.execute("DELETE FROM signup_pending")

    def last_code(self) -> str:
        return self.mails[-1][1].rsplit(" ", 1)[-1]

    def start(self, client: TestClient, username: str, email: str):
        return client.post(
            "/api/v1/auth/signup",
            json={"username": username, "email": email, "password": PASSWORD, "code": ""},
            headers=CSRF,
        )

    def verify(self, client: TestClient, email: str, code: str):
        return client.post("/api/v1/auth/signup/verify", json={"email": email, "code": code}, headers=CSRF)

    def signup(self, username: str, email: str):
        client = TestClient(app)
        res = self.start(client, username, email)
        self.assertEqual(res.status_code, 200, res.text)
        return client, self.verify(client, email, self.last_code())

    def user(self, username: str):
        with db.connect() as conn:
            return auth_store.get_user_by_username(conn, username)

    def test_no_account_until_code(self):
        client = TestClient(app)
        res = self.start(client, "carol", "Carol@Example.com")
        self.assertEqual(res.json(), {"pending": True, "email": "carol@example.com"})
        self.assertEqual(self.mails[-1][0], "carol@example.com")
        self.assertIsNone(self.user("carol"))  # 아직 계정 없음
        self.assertEqual(login("carol").status_code, 401)
        self.assertEqual(client.get("/api/v1/auth/me").status_code, 401)  # 로그인 쿠키도 없음
        res = self.verify(client, "carol@example.com", self.last_code())
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(res.json()["user"]["display_name"], "carol")
        self.assertEqual(client.get("/api/v1/auth/me").status_code, 200)  # 바로 로그인됨
        self.assertEqual(self.user("carol")["email"], "carol@example.com")
        self.assertEqual(login("carol").status_code, 200)
        self.assertEqual(login("CAROL@EXAMPLE.COM").status_code, 200)
        self.assertEqual(login("carol@example.com", "wrong-password").status_code, 401)

    def test_password_and_code_not_stored_in_plain(self):
        self.start(TestClient(app), "pat", "pat@example.com")
        code = self.last_code()
        with db.connect() as conn:
            row = dict(conn.execute("SELECT * FROM signup_pending").fetchone())
        self.assertNotIn(PASSWORD, str(row))
        self.assertNotIn(code, row["code_hash"])

    def test_wrong_code_five_times_starts_over(self):
        client = TestClient(app)
        self.start(client, "dan", "dan@example.com")
        good = self.last_code()
        bad = "000000" if good != "000000" else "111111"
        for _ in range(4):
            self.assertEqual(self.verify(client, "dan@example.com", bad).status_code, 400)
        self.assertEqual(self.verify(client, "dan@example.com", bad).status_code, 410)  # 5번째: 폐기
        # 이 IP도 1분 잠김(5번 틀림)
        self.assertEqual(self.verify(client, "dan@example.com", good).status_code, 429)
        with db.connect() as conn:
            conn.execute("DELETE FROM login_attempts")  # 잠금이 풀린 뒤라고 치면
        self.assertEqual(self.verify(client, "dan@example.com", good).status_code, 410)  # 맞는 코드도 이제 안 됨
        self.assertIsNone(self.user("dan"))

    def test_expired_code(self):
        client = TestClient(app)
        self.start(client, "eve", "eve@example.com")
        code = self.last_code()
        with mock.patch.object(auth_store, "now", return_value=auth_store.now() + auth_store.CODE_TTL + 1):
            self.assertEqual(self.verify(client, "eve@example.com", code).status_code, 410)
        self.assertIsNone(self.user("eve"))

    def test_resend_waits_60_seconds(self):
        client = TestClient(app)
        self.start(client, "fay", "fay@example.com")
        first = self.last_code()
        self.assertEqual(client.post("/api/v1/auth/signup/resend", json={"email": "fay@example.com"}, headers=CSRF).status_code, 429)
        self.assertEqual(self.start(client, "fay", "fay@example.com").status_code, 429)  # 양식 다시 내기로도 못 우회
        self.assertEqual(len(self.mails), 1)
        later = auth_store.now() + auth_store.RESEND_GAP + 1
        with mock.patch.object(auth_store, "now", return_value=later):
            res = client.post("/api/v1/auth/signup/resend", json={"email": "fay@example.com"}, headers=CSRF)
            self.assertEqual(res.status_code, 200, res.text)
            self.assertEqual(len(self.mails), 2)
            if self.last_code() != first:  # 옛 코드는 더 이상 안 됨
                self.assertEqual(self.verify(client, "fay@example.com", first).status_code, 400)
            self.assertEqual(self.verify(client, "fay@example.com", self.last_code()).status_code, 200)

    def test_email_required_and_checked(self):
        for bad in ["", "no-at-sign", "a@b", "a b@c.com"]:
            with self.subTest(email=bad):
                res = self.start(TestClient(app), f"user{len(bad)}x", bad)
                self.assertIn(res.status_code, (400, 422), res.text)
        self.assertEqual(self.mails, [])

    def test_one_account_per_email_and_username(self):
        self.assertEqual(self.signup("gus", "gus@example.com")[1].status_code, 200)
        res = self.start(TestClient(app), "gus2", "GUS@example.com")
        self.assertEqual(res.status_code, 409)
        self.assertIn("이메일", res.json()["detail"])  # DEFAULT_LANG=ko (tests/_env.py)
        self.assertEqual(self.start(TestClient(app), "GUS", "gus2@example.com").status_code, 409)

    def test_username_waiting_for_code_is_reserved(self):
        self.start(TestClient(app), "hal", "hal@example.com")
        self.assertEqual(self.start(TestClient(app), "hal", "other@example.com").status_code, 409)

    def test_someone_finished_first(self):
        """코드를 기다리는 사이 같은 이메일로 계정이 생기면 409."""
        client = TestClient(app)
        self.start(client, "ivy", "ivy@example.com")
        with db.connect() as conn:
            auth_store.create_user(conn, "ivy-other", PASSWORD, email="ivy@example.com")
        self.assertEqual(self.verify(client, "ivy@example.com", self.last_code()).status_code, 409)

    def test_no_smtp_prints_code_instead(self):
        mock.patch.object(mailer, "is_configured", return_value=False).start()
        with mock.patch("builtins.print") as fake_print:
            res = self.start(TestClient(app), "jon", "jon@example.com")
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(self.mails, [])
        self.assertIn("jon@example.com", str(fake_print.call_args))

    def test_mail_failure_is_502_without_secrets(self):
        mock.patch.object(mailer, "send_mail", side_effect=RuntimeError("boom")).start()
        res = self.start(TestClient(app), "kim", "kim@example.com")
        self.assertEqual(res.status_code, 502)
        self.assertNotIn("boom", res.text)

    def test_account_without_email_logs_in_by_username(self):
        """이메일 칸이 생기기 전 계정(.env 관리자 등)은 이메일 없이 아이디로 로그인."""
        with db.connect() as conn:
            auth_store.create_user(conn, "oldadmin", PASSWORD, is_site_admin=True)
        self.assertEqual(login("oldadmin").status_code, 200)


class Mailer(unittest.TestCase):
    def test_header_injection_refused(self):
        for bad in ["a@b.com\nBcc: x@y.com", "a@b.com, c@d.com", "<a@b.com>"]:
            self.assertFalse(mailer.valid_address(bad))
        self.assertTrue(mailer.valid_address("kim.lee+meet@example.co.kr"))



class PasswordRules(unittest.TestCase):
    """8–32자 · 영문 자판 글자만(공백·한글·이모지 안 됨) · 숫자 1개 이상 · 특수문자 1개 이상 · 아이디와 다름.
    가입과 비밀번호 변경에 적용되고, 로그인은 검사하지 않습니다."""

    BAD = {
        "short": "ab1!",
        "too long (33)": "a" * 30 + "1!x",
        "space": "abc def1!",
        "korean": "비밀번호abc1!",
        "emoji": "abcdefg1!😀",
        "no number": "abcdefgh!!",
        "no special": "abcdefgh12",
    }

    def setUp(self):
        self.addCleanup(mock.patch.stopall)
        mock.patch.object(mailer, "is_configured", return_value=True).start()
        self.mails: list[str] = []
        mock.patch.object(mailer, "send_mail", side_effect=lambda to, *a, **k: self.mails.append(to)).start()
        with db.connect() as conn:
            conn.execute("DELETE FROM login_attempts")
            conn.execute("DELETE FROM signup_pending")

    def test_rule_function(self):
        for label, pw in self.BAD.items():
            with self.subTest(label):
                self.assertIsNotNone(auth.password_problem(pw))
        for ok in ("abcdefg1!", "A1!" + "b" * 29, "Pass_word-2026", "~1aaaaaa"):
            with self.subTest(ok=ok):
                self.assertIsNone(auth.password_problem(ok))
        self.assertIsNotNone(auth.password_problem("Rule-user1", "rule-USER1"))  # 아이디와 같음(대소문자 무시)

    def test_signup_refuses_bad_passwords(self):
        for i, (label, pw) in enumerate(self.BAD.items()):
            with self.subTest(label):
                res = TestClient(app).post(
                    "/api/v1/auth/signup",
                    json={"username": f"ruleuser{i}", "email": f"rule{i}@example.com", "password": pw, "code": ""},
                    headers=CSRF,
                )
                self.assertEqual(res.status_code, 400, res.text)
        self.assertEqual(self.mails, [])  # 코드 메일도 안 감

    def test_change_password_uses_rules_but_old_password_still_logs_in(self):
        with db.connect() as conn:  # 옛 규칙으로 만든 비밀번호(숫자·특수문자 없음)
            auth_store.create_user(conn, "oldrules", "longpasswordonly", email="oldrules@example.com")
        client = TestClient(app)
        self.assertEqual(
            client.post("/api/v1/auth/login", json={"username": "oldrules", "password": "longpasswordonly"}, headers=CSRF).status_code,
            200,
        )
        change = lambda new: client.post(  # noqa: E731
            "/api/v1/auth/password", json={"current": "longpasswordonly", "new": new}, headers=CSRF
        )
        for label, pw in self.BAD.items():
            with self.subTest(label):
                self.assertEqual(change(pw).status_code, 400)
        self.assertEqual(change("New-pass1").status_code, 200)
        self.assertEqual(login("oldrules", "New-pass1").status_code, 200)


if __name__ == "__main__":
    unittest.main()
