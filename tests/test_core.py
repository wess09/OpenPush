import unittest
from unittest.mock import Mock, patch

import onepush

from openpush import Message, OpenPush, PushError, UnsupportedContent, providers
from openpush.core import BASELINE


class CoreTests(unittest.TestCase):
    def setUp(self):
        self.session = Mock()
        self.response = Mock(status_code=200)
        self.session.request.return_value = self.response
        self.session.post.return_value = self.response

    def test_baseline_matches_onepush_1_11(self):
        self.assertEqual(BASELINE, set(onepush.all_providers()))
        self.assertEqual(len(providers()), 19)

    def test_plain_and_images_non_empty(self):
        with self.assertRaises(ValueError):
            Message()
        for url in ("http://example.com/x", "https://user:pass@example.com/x", "file:///tmp/private", "https://"):
            with self.assertRaises(ValueError):
                Message("foo", images=(url,))

    def test_unsupported_does_not_send(self):
        with self.assertRaises(UnsupportedContent):
            OpenPush(session=self.session).send("qmsg", Message("foo", images=("https://example.com/image.png",)))
        self.assertEqual(self.session.mock_calls, [])

    def test_safe_generic_transport(self):
        self.response.json.return_value = {"status": "ok"}
        p = OpenPush(session=self.session, timeout=(2, 8))
        result = p.send("custom", Message("任务失败", "标题"), url="https://hook.example.com/test", method="post",
                        headers={"Authorization": "Bearer dummy"}, data={"message": "报警：${content}"})
        self.assertEqual(result.state, "accepted")
        kw = self.session.request.call_args.kwargs
        self.assertEqual(kw["json"]["message"], "报警：任务失败")
        self.assertEqual(kw["headers"]["Authorization"], "Bearer dummy")
        self.assertTrue(kw["verify"])
        self.assertFalse(kw["allow_redirects"])
        self.assertEqual(kw["timeout"], (2, 8))

    def test_error_never_leaks_url(self):
        self.session.request.side_effect = ValueError("https://example.com?token=secret-dummy")
        with self.assertRaises(PushError) as exc:
            OpenPush(session=self.session).send("custom", Message("body"), url="https://example.com?token=secret-dummy")
        self.assertNotIn("secret-dummy", str(exc.exception))

    def test_telegram_native(self):
        self.response.json.return_value = {"ok": True, "result": {"message_id": 10}}
        result = OpenPush(session=self.session).send("telegram", Message("OK", "Title"), chat_id="12", token="123:abc")
        self.assertEqual(result.provider, "telegram")
        self.assertEqual(self.session.post.call_args.kwargs["json"]["text"], "Title\n\nOK")

    def test_qq_requires_reply_or_proactive_opt_in(self):
        with self.assertRaises(PushError):
            OpenPush(session=self.session).send("qq", Message("Body"), app_id="id", app_secret="secret", target="target")
        self.session.post.assert_not_called()

    def test_pushplus_html(self):
        self.response.json.return_value = {"code": 200}
        message = Message("<notification>", "foo", ("https://example.com/image.png",))
        OpenPush(session=self.session).send("pushplus", message, token="not-real")
        data = self.session.request.call_args.kwargs["json"]
        self.assertIn("&lt;notification&gt;", data["content"])
        self.assertIn("<img", data["content"])
        with self.assertRaises(UnsupportedContent):
            OpenPush(session=self.session).send("pushplus", message, token="not-real", channel="qq")

    def test_wp_text_only_downstream_rejected_before_transmit(self):
        with self.assertRaises(UnsupportedContent):
            OpenPush(session=self.session).send("wpush", Message("m", images=("https://example.com/img",)),
                                               apikey="dummy", channel="sms")
        self.session.request.assert_not_called()

    def test_wecom_plain(self):
        self.response.json.return_value = {"errcode": 0}
        OpenPush(session=self.session).send("wechatworkbot", Message("告警"), key="dummy")
        self.assertEqual(self.session.request.call_args.kwargs["json"]["text"]["content"], "告警")

    def test_smtp_image_text_same_email(self):
        with patch("openpush.core.smtplib.SMTP_SSL") as factory:
            server = factory.return_value.__enter__.return_value
            server.send_message.return_value = {}
            OpenPush().send("smtp", Message("hi", "title", ("https://example.com/x",)),
                            host="mail.example.com", user="a@example.com", password="dummy")
        email = server.send_message.call_args.args[0]
        self.assertIn("hi", email.get_body(("plain",)).get_content())
        self.assertIn("https://example.com/x", email.get_body(("html",)).get_content())
