"""Offline Bot API contract tests; the session never sends traffic."""
import unittest
from unittest.mock import Mock

import requests

from openpush.telegram import TelegramBot, TelegramError


TOKEN = "123456:test-token"
PHOTO = "https://example.org/a.jpg"
OTHER = "https://example.org/b.jpg"


class TelegramTests(unittest.TestCase):
    def setUp(self):
        self.session = Mock()
        self.response = self.session.post.return_value
        self.response.status_code = 200
        self.outcome = {"ok": True, "result": {"message_id": 42}}
        self.response.json.return_value = self.outcome
        self.bot = TelegramBot(TOKEN, session=self.session)

    def check_post(self, method, **body):
        self.session.post.assert_called_once_with(
            f"https://api.telegram.org/bot{TOKEN}/{method}",
            json={"chat_id": "@news", **body},
            timeout=(5, 15),
            allow_redirects=False,
        )

    def test_text(self):
        text = "字" * 4096
        self.assertEqual(self.bot.send("@news", text), self.outcome)
        self.check_post("sendMessage", text=text)

    def test_markdown(self):
        self.bot.send("@news", "*news*", markdown=True)
        self.check_post("sendMessage", text="*news*", parse_mode="MarkdownV2")

    def test_photo(self):
        self.bot.send("@news", "字" * 1024, images=(PHOTO,))
        self.check_post("sendPhoto", photo=PHOTO, caption="字" * 1024)

    def test_no_caption(self):
        self.bot.send("@news", "", images=(PHOTO,), markdown=True)
        self.check_post("sendPhoto", photo=PHOTO)

    def test_album(self):
        media = [{"type": "photo", "media": PHOTO}, {"type": "photo", "media": OTHER}]
        media[0].update(caption="*news*", parse_mode="MarkdownV2")
        self.response.json.return_value = {"ok": True, "result": [{"message_id": 1}, {"message_id": 2}]}
        self.bot.send("@news", "*news*", images=(PHOTO, OTHER), markdown=True)
        self.check_post("sendMediaGroup", media=media)

    def test_album_limit(self):
        self.bot.send("@news", "", images=(PHOTO,) * 10)
        self.check_post("sendMediaGroup", media=[{"type": "photo", "media": PHOTO}] * 10)

    def test_rich_blocks(self):
        parts = [("text", "<no markup>"), ("image", PHOTO), ("text", "after"), ("image", OTHER)]
        self.bot.send_rich("@news", parts)
        self.check_post("sendRichMessage", rich_message={"blocks": [
            {"type": "paragraph", "text": "<no markup>"},
            {"type": "photo", "photo": {"type": "photo", "media": PHOTO}},
            {"type": "paragraph", "text": "after"},
            {"type": "photo", "photo": {"type": "photo", "media": OTHER}},
        ]})

    def test_validation_before_network(self):
        for text, images in [
            ("", ()), ("  ", ()), ("字" * 4097, ()), ("a" * 1025, (PHOTO,)),
            ("a" * 1025, (PHOTO, OTHER)), ("a", (PHOTO,) * 11), ("a", PHOTO),
            ("a", ("http://example.org",)), ("a", ("https://u:p@example.org",)),
            ("a", ("https://",)), ("a", ("https://bad:99999",)), ("a", ("https://e/\n",)),
        ]:
            with self.subTest(n=len(text)), self.assertRaises((ValueError, TypeError)):
                self.bot.send("@news", text, images=images)
        for parts in ([], [("image", "file:///tmp")], [("html", "foo")], [("text", " ")]):
            with self.assertRaises(ValueError):
                self.bot.send_rich("@news", parts)
        with self.assertRaises(ValueError):
            self.bot.send("", "hello")
        self.session.post.assert_not_called()

    def test_transport_redaction_and_no_retry(self):
        self.session.post.side_effect = requests.Timeout(f"https://example.org/{TOKEN}")
        with self.assertRaises(TelegramError) as exc:
            self.bot.send("@news", "hello")
        self.assertIsNone(exc.exception.__context__)
        self.assertNotIn(TOKEN, str(exc.exception))
        self.assertNotIn("https:", str(exc.exception))
        self.assertEqual(self.session.post.call_count, 1)

    def test_response_errors_are_sanitized(self):
        for status, data in [
            (302, self.outcome), (401, {"description": TOKEN}), (200, []),
            (200, {"ok": True}), (200, {"ok": False, "error_code": 400, "description": TOKEN}),
        ]:
            self.response.status_code = status
            self.response.json.return_value = data
            with self.assertRaises(TelegramError) as exc:
                self.bot.send("@news", "hello")
            self.assertNotIn(TOKEN, str(exc.exception))
        self.response.json.side_effect = ValueError(TOKEN)
        with self.assertRaises(TelegramError) as exc:
            self.bot.send("@news", "hello")
        self.assertNotIn(TOKEN, str(exc.exception))
        self.assertIsNone(exc.exception.__context__)


if __name__ == "__main__":
    unittest.main()
