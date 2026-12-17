"""Teams Workflows 웹훅 주소 검사와 카드 모양 (backend/app/teams_export.py). 기능은 꺼져 있어도 코드는 검사."""

from tests import _env  # noqa: F401

import json
import unittest

from backend.app import teams_export

GOOD = [
    "https://prod-12.westus.logic.azure.com:443/workflows/0123456789abcdef0123456789abcdef"
    "/triggers/manual/paths/invoke?api-version=2016-06-01&sp=%2Ftriggers%2Fmanual%2Frun&sv=1.0&sig=SECRET1",
    "https://default0123.45.environment.api.powerplatform.com:443/powerautomate/automations/direct"
    "/workflows/abcdef0123456789/triggers/manual/paths/invoke?api-version=1&sv=1.0&sig=SECRET2",
]
BAD = [
    "https://evil.com/workflows/x/triggers/manual/paths/invoke?sig=a",
    "https://prod-1.logic.azure.com.evil.com/workflows/x/triggers/manual/paths/invoke?sig=a",
    "http://prod-1.westus.logic.azure.com/workflows/x/triggers/manual/paths/invoke?sig=a",
    "https://prod-1.westus.logic.azure.com/workflows/x/triggers/manual/paths/invoke",
    "https://user@prod-1.westus.logic.azure.com/workflows/x/triggers/manual/paths/invoke?sig=a",
    "https://prod-1.westus.logic.azure.com:8443/workflows/x/triggers/manual/paths/invoke?sig=a",
]


class WebhookCheck(unittest.TestCase):
    def test_good(self):
        for url in GOOD:
            with self.subTest(url=url[:40]):
                self.assertTrue(teams_export.is_webhook(url))

    def test_bad(self):
        for url in BAD:
            with self.subTest(url=url):
                self.assertFalse(teams_export.is_webhook(url))

    def test_mask_hides_sig(self):
        for url in GOOD:
            self.assertNotIn("SECRET", teams_export.mask_webhook(url))


class Card(unittest.TestCase):
    def test_meeting_card(self):
        card = teams_export.meeting_card(
            {"title": "Weekly", "agenda": "", "sections": [{"heading": "Summary", "lines": ["We *met*"]}]}
        )
        attachment = card["attachments"][0]
        self.assertEqual(attachment["contentType"], "application/vnd.microsoft.card.adaptive")
        texts = [b["text"] for b in attachment["content"]["body"]]
        self.assertEqual(texts[0], "Weekly")
        self.assertIn("We \\*met\\*", texts)  # 마크다운으로 해석되지 않게
        json.dumps(card)  # JSON으로 보낼 수 있어야 함

    def test_escape_md(self):
        self.assertEqual(teams_export.escape_md("[x](y) _a_ (b)"), "\\[x\\](y) \\_a\\_ (b)")


if __name__ == "__main__":
    unittest.main()
