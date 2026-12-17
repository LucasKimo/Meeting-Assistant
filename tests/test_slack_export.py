"""Slack 메시지 모양과 채널 등록 규칙 (backend/app/slack_export.py)."""

from tests import _env  # noqa: F401  (임시 DB 먼저)

import unittest

from backend.app import slack_export
from shared import db

SLACK = "https://hooks.slack.com/services/T000/B000/abcDEF123secret"
TEAMS = (
    "https://prod-12.westus.logic.azure.com:443/workflows/0123456789abcdef0123456789abcdef"
    "/triggers/manual/paths/invoke?api-version=2016-06-01&sv=1.0&sig=TEAMSSECRET"
)


class FormatMeetingMessage(unittest.TestCase):
    def test_sections_in_order(self):
        text = slack_export.format_meeting_message(
            {
                "title": "Weekly",
                "agenda": "Plan",
                "summary": "We planned.",
                "decisions": ["Ship Friday"],
                "action_items": [{"assignee": "Alex", "task": "Write notes"}, {"task": "Book room"}],
            }
        )
        lines = text.split("\n")
        self.assertEqual(lines[0], "*Weekly*")
        self.assertIn("• Ship Friday", lines)
        self.assertIn("• Alex: Write notes", lines)
        # 담당자가 없으면 "미정/Unassigned"
        self.assertTrue(any(line.endswith(": Book room") and line != "• Alex: Book room" for line in lines))
        self.assertLess(text.index("Ship Friday"), text.index("Write notes"))

    def test_transcript_fallback_and_limit(self):
        transcript = [{"speaker": "A", "text": f"line {i}"} for i in range(45)]
        text = slack_export.format_meeting_message({"title": "T", "transcript": transcript})
        self.assertIn("A: line 0", text)
        self.assertNotIn("A: line 40", text)  # 40줄까지만
        self.assertLessEqual(len(text), 3500)

    def test_nothing_to_send(self):
        with self.assertRaises(ValueError):
            slack_export.format_meeting_message({"title": "Empty"})


OWNER = 101  # 채널 주인(users.id). 이 파일은 계정 없이 id만 씁니다.


class Channels(unittest.TestCase):
    def tearDown(self):
        for owner in (OWNER, OWNER + 1):
            for c in db.list_slack_channels(owner):
                db.delete_slack_channel(c["id"], owner)

    def test_add_slack_channel_hides_url(self):
        channel = slack_export.add_channel("#dev", SLACK, OWNER)
        self.assertEqual(channel["name"], "dev")
        self.assertEqual(channel["kind"], "slack")
        self.assertNotIn("secret", str(slack_export.list_channels(OWNER, False)))
        self.assertTrue(channel["masked"].endswith("cret"[-4:]))

    def test_rejects_other_urls(self):
        for bad in ["https://example.com/hook", "http://hooks.slack.com/services/a/b/c", ""]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                slack_export.add_channel("x", bad, OWNER)

    def test_teams_url_rejected_while_teams_off(self):
        with self.assertRaises(ValueError):
            slack_export.add_channel("teams", TEAMS, OWNER)

    def test_duplicate_name_per_owner(self):
        slack_export.add_channel("dup", SLACK, OWNER)
        with self.assertRaises(db.DuplicateChannelError):
            slack_export.add_channel("dup", SLACK, OWNER)
        # 다른 사람은 같은 이름을 써도 됨
        slack_export.add_channel("dup", SLACK, OWNER + 1)

    def test_other_owner_cannot_see_use_or_delete(self):
        channel = slack_export.add_channel("mine", SLACK, OWNER)
        self.assertEqual(slack_export.list_channels(OWNER + 1, True), [])  # 관리자여도 안 보임
        with self.assertRaises(LookupError):
            slack_export.post_text("hi", channel["id"], owner_id=OWNER + 1, is_admin=True)
        self.assertFalse(slack_export.delete_channel(channel["id"], OWNER + 1))
        self.assertEqual(len(slack_export.list_channels(OWNER, False)), 1)

    def test_escape_mrkdwn(self):
        self.assertEqual(slack_export.escape_mrkdwn("<!channel> & <@U1>"), "&lt;!channel&gt; &amp; &lt;@U1&gt;")


if __name__ == "__main__":
    unittest.main()
