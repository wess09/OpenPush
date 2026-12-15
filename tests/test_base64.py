"""Wire contract tests for local photos. No live account or network."""
import base64
import json
import unittest
from unittest.mock import Mock, patch

from openpush import InlineImage, Message, OpenPush, UnsupportedContent


BASE64 = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAACklEQVQIHWP4DwABAQEALl/UEgAAAABJRU5ErkJggg=="
RAW = base64.b64decode(BASE64)
IMAGE = InlineImage.from_base64(BASE64)
PHOTO = "https://example.org/other.png"


def response(data, code=200):
    m = Mock(status_code=code)
    m.json.return_value = data
    return m


class Base64Tests(unittest.TestCase):
    def test_inputs_and_validation(self):
        for value in (BASE64, f"data:image/png;base64,{BASE64}", f"base64://{BASE64}", IMAGE):
            self.assertEqual(Message("test", images=(value,)).images, (IMAGE,))
        with self.assertRaises(ValueError):
            Message("test", images=(f"data:image/jpeg;base64,{BASE64}",))
        with self.assertRaises(ValueError):
            InlineImage.from_base64("not base64")
        with self.assertRaises(ValueError):
            InlineImage.from_base64(base64.b64encode(b"<svg></svg>").decode())
        with self.assertRaises(ValueError):
            InlineImage.from_base64("A" * (14_000_000))

    def test_no_network_for_url_only_or_text_only(self):
        session = Mock()
        p = OpenPush(session=session)
        for provider in ("qmsg", "gotify", "lark"):
            with self.assertRaises(UnsupportedContent):
                p.send(provider, Message("test", images=(BASE64,)))
        self.assertEqual(session.mock_calls, [])

    def test_telegram_single_photo_multipart(self):
        s = Mock()
        s.post.return_value = response({"ok": True, "result": {"message_id": 11}})
        OpenPush(session=s).send("telegram", Message("caption", images=(BASE64,)), token="123:abc", chat_id=42)
        args, opts = s.post.call_args
        self.assertTrue(args[0].endswith("/sendPhoto"))
        self.assertEqual(opts["files"]["photo"], ("image-1.png", RAW, "image/png"))
        self.assertEqual(opts["data"], {"chat_id": 42, "caption": "caption"})
        self.assertNotIn("json", opts)

    def test_telegram_album_combines_url_and_binary(self):
        s = Mock()
        s.post.return_value = response({"ok": True, "result": []})
        OpenPush(session=s).send("telegram", Message("caption", images=(PHOTO, BASE64)),
                                 token="123:abc", chat_id=42)
        args, opts = s.post.call_args
        self.assertTrue(args[0].endswith("/sendMediaGroup"))
        media = json.loads(opts["data"]["media"])
        self.assertEqual(media[0], {"type": "photo", "media": PHOTO, "caption": "caption"})
        self.assertEqual(media[1]["media"], "attach://image1")
        self.assertEqual(opts["files"]["image1"][1], RAW)

    def test_discord_embeds_reference_multipart_files(self):
        s = Mock()
        s.post.return_value = response({"id": "11"})
        OpenPush(session=s).send("discord", Message("caption", images=(BASE64, PHOTO)),
                                 webhook="https://discord.com/api/webhooks/123/abc")
        args, opts = s.post.call_args
        payload = json.loads(opts["data"]["payload_json"])
        self.assertEqual(payload["embeds"][0]["image"]["url"], "attachment://image-1.png")
        self.assertEqual(payload["embeds"][1]["image"]["url"], PHOTO)
        self.assertEqual(payload["attachments"][0]["id"], 0)
        self.assertEqual(opts["files"]["files[0]"][1], RAW)
        self.assertTrue(args[0].endswith("?wait=true"))

    def test_onebot_uses_base64_segment_in_one_message(self):
        s = Mock()
        s.post.return_value = response({"status": "ok", "retcode": 0, "data": {"message_id": 7}})
        OpenPush(session=s).send("onebotv11", Message("caption", images=(BASE64,)),
                                 endpoint="http://127.0.0.1:3000", group_id=123456)
        sent = s.post.call_args.kwargs["json"]["message"]
        self.assertEqual(sent[0]["data"]["text"], "caption")
        self.assertEqual(sent[1]["data"]["file"], "base64://" + BASE64)
        s.post.assert_called_once()

    def test_qq_uploads_base64_and_sends_caption_as_one_message(self):
        s = Mock()
        s.post.side_effect = [response({"access_token": "fake", "expires_in": 7200}),
                              response({"file_info": "qq-file"}), response({"id": "qq-message"})]
        OpenPush(session=s).send("qqbot", Message("caption", images=(BASE64,)), app_id="id",
                                 app_secret="secret", target="openid", allow_proactive=True)
        _, upload, send = s.post.call_args_list
        self.assertTrue(upload.args[0].endswith("/files"))
        self.assertEqual(upload.kwargs["json"], {"file_type": 1, "srv_send_msg": False, "file_data": BASE64})
        self.assertTrue(send.args[0].endswith("/messages"))
        self.assertEqual(send.kwargs["json"], {"msg_type": 7, "media": {"file_info": "qq-file"}, "content": "caption"})

    def test_qq_rejects_multiple_inline_images_before_network(self):
        s = Mock()
        with self.assertRaises(UnsupportedContent):
            OpenPush(session=s).send("qqbot", Message("caption", images=(BASE64, PHOTO)))
        self.assertEqual(s.mock_calls, [])

    def test_smtp_embeds_bytes_not_external_link(self):
        with patch("openpush.core.smtplib.SMTP_SSL") as factory:
            server = factory.return_value.__enter__.return_value
            server.send_message.return_value = {}
            OpenPush().send("smtp", Message("caption", images=(BASE64,)),
                            host="mail.example.net", user="u@example.net", password="fake")
        msg = server.send_message.call_args.args[0]
        image = next(part for part in msg.walk() if part.get_content_type() == "image/png")
        self.assertEqual(image.get_payload(decode=True), RAW)
        self.assertIn("cid:" + image["Content-ID"][1:-1], msg.get_body(("html",)).get_content())
