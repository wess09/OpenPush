import base64
import hashlib
import hmac
import unittest
from unittest.mock import patch

import requests

from openpush.rich import RICH_PROVIDERS, send_rich


URL = "https://example.org/image.png?size=1&key=a%2Fb"
HOOK = "https://example.org/hook/secret"


class FakeSession:
    def __init__(self, payload=None, status=200):
        self.payload = payload
        self.status_code = status
        self.calls = []

    def post(self, url, **params):
        self.calls.append((url, params))
        if isinstance(self.payload, requests.RequestException):
            raise self.payload
        return self

    def json(self):
        if isinstance(self.payload, ValueError):
            raise self.payload
        return self.payload


class RichTest(unittest.TestCase):
    def send(self, name, settings, payload, images=(URL,), status=200):
        fake = FakeSession(payload, status)
        original = settings.copy()
        result = send_rich(name, settings, title="状态", text="完成", images=images,
                           session=fake, timeout=(3, 7))
        self.assertEqual(settings, original)
        self.assertEqual(result["provider"], name)
        self.assertIs(result["ok"], True)
        self.assertEqual(len(fake.calls), 1)
        url, args = fake.calls[0]
        self.assertEqual(args["timeout"], (3, 7))
        self.assertIs(args["allow_redirects"], False)
        self.assertIs(args["verify"], True)
        return url, args

    def test_discord_single_request_for_multiple_embeds(self):
        url, args = self.send("discord", {"webhook": HOOK + "?thread_id=12&wait=false",
                                          "color": "123"}, {"id": "100"}, (URL, URL + "2"))
        self.assertIn("thread_id=12", url)
        self.assertIn("wait=true", url)
        self.assertNotIn("wait=false", url)
        self.assertEqual(args["json"]["allowed_mentions"], {"parse": []})
        first, second = args["json"]["embeds"]
        self.assertEqual(first, {"title": "状态", "description": "完成",
                                 "image": {"url": URL}, "color": 123})
        self.assertEqual(second, {"image": {"url": URL + "2"}})
        self.send("discord", {"webhook": HOOK}, None, status=204)

    def test_onebot_group_and_private(self):
        opts = {"endpoint": "127.0.0.1:5700/", "group_id": "123", "token": "secret"}
        url, args = self.send("gocqhttp", opts, {"status": "ok", "retcode": 0})
        self.assertEqual(url, "http://127.0.0.1:5700/send_msg")
        self.assertEqual(args["headers"], {"Authorization": "Bearer secret"})
        self.assertEqual(args["json"], {"message_type": "group", "group_id": 123, "message": [
            {"type": "text", "data": {"text": "状态\n\n完成"}},
            {"type": "image", "data": {"file": URL}},
        ]})
        opts = {"endpoint": "https://bot.example", "user_id": 12, "path": "/send_private_msg"}
        url, args = self.send("gocqhttp", opts, {"status": "ok", "retcode": 0})
        self.assertEqual(url, "https://bot.example/send_private_msg")
        self.assertEqual(args["json"]["user_id"], 12)
        self.assertNotIn("message_type", args["json"])

    @patch("openpush.rich.time.time", return_value=1700000000)
    def test_lark_sign_and_post(self, _):
        opts = {"webhook": HOOK, "keyword": "关键词", "sign": "secret"}
        for channel in ("lark", "feishu"):
            _, args = self.send(channel, opts, {"StatusCode": 0}, ("img_1", "img_2"))
            data = args["json"]
            self.assertEqual(data["timestamp"], "1700000000")
            digest = hmac.new(b"1700000000\nsecret", b"", hashlib.sha256).digest()
            self.assertEqual(data["sign"], base64.b64encode(digest).decode())
            self.assertEqual(data["msg_type"], "post")
            self.assertEqual(data["content"]["post"]["zh_cn"]["content"], [
                [{"tag": "text", "text": "完成\n关键词"}],
                [{"tag": "img", "image_key": "img_1"}],
                [{"tag": "img", "image_key": "img_2"}],
            ])

    @patch("openpush.rich.time.time", return_value=1700000000)
    def test_dingtalk_markdown_and_signature(self, _):
        opts = {"token": "token", "secret": "secret"}
        url, args = self.send("dingtalk", opts, {"errcode": 0}, ("https://example.org/p(1).png",))
        self.assertEqual(url, "https://oapi.dingtalk.com/robot/send")
        digest = hmac.new(b"secret", b"1700000000000\nsecret", hashlib.sha256).digest()
        self.assertEqual(args["params"], {"access_token": "token", "timestamp": "1700000000000",
                                          "sign": base64.b64encode(digest).decode()})
        self.assertEqual(args["json"]["msgtype"], "markdown")
        self.assertIn("![image](https://example.org/p%281%29.png)", args["json"]["markdown"]["text"])

    def test_ntfy_json_auth_and_gotify_extras(self):
        opts = {"url": "https://ntfy.sh", "topic": "topic", "tags": "a, b",
                "priority": "high", "token": "secret"}
        url, args = self.send("ntfy", opts, {"id": "A"})
        self.assertEqual(url, "https://ntfy.sh")
        self.assertEqual(args["headers"]["Authorization"], "Bearer secret")
        self.assertEqual(args["json"], {"topic": "topic", "markdown": True,
                                        "message": f"完成\n\n![image]({URL})", "title": "状态",
                                        "tags": ["a", "b"], "priority": 4})
        _, args = self.send("ntfy", dict(opts, username="u", password="p"), {"id": "B"})
        self.assertEqual(args["headers"]["Authorization"], "Basic dTpw")
        url, args = self.send("gotify", {"url": "https://example.org/", "token": "secret"}, {"id": 1})
        self.assertEqual(url, "https://example.org/message")
        self.assertEqual(args["headers"]["X-Gotify-Key"], "secret")
        self.assertEqual(args["json"]["extras"]["client::display"]["contentType"], "text/markdown")
        self.assertIn(URL, args["json"]["message"])

    def test_serverchan_variants(self):
        url, args = self.send("serverchan", {"sckey": "SCK"}, {"errno": 0})
        self.assertEqual(url, "https://sc.ftqq.com/SCK.send")
        self.assertEqual(args["data"], {"text": "状态", "desp": f"完成\n\n![image]({URL})"})
        url, args = self.send("serverchanturbo", {"sctkey": "SCT", "channel": 3},
                              {"code": 0, "data": {"errno": 0}})
        self.assertEqual(url, "https://sctapi.ftqq.com/SCT.send")
        self.assertEqual(args["data"]["channel"], 3)
        self.assertEqual(args["data"]["title"], "状态")
        url, _ = self.send("serverchanturbo", {"sctkey": "sctp42tKEY"}, {"code": 0})
        self.assertEqual(url, "https://42.push.ft07.com/send/sctp42tKEY.send")

    def test_pushdeer_and_bark(self):
        _, args = self.send("pushdeer", {"pushkey": "key"}, {"code": 0, "content": {"result": ["ok"]}})
        self.assertEqual(args["json"], {"type": "markdown", "pushkey": "key", "text": "状态",
                                        "desp": f"完成\n\n![image]({URL})"})
        url, args = self.send("bark", {"key": "key", "base_url": "https://example.org/push/"},
                              {"code": 200})
        self.assertEqual(url, "https://example.org/push")
        self.assertEqual(args["json"], {"title": "状态", "body": "完成", "device_key": "key", "image": URL})

    def test_invalid_inputs_never_sent(self):
        samples = [
            ("qmsg", {}, (URL,)), ("discord", {"webhook": HOOK}, (URL,) * 11),
            ("lark", {"webhook": HOOK}, (URL,)), ("bark", {"key": "a"}, (URL, URL)),
            ("bark", {"key": "a", "cipherkey": "secret"}, (URL,)),
            ("gocqhttp", {"endpoint": "localhost:123", "group_id": 2, "user_id": 1}, (URL,)),
            ("ntfy", {"url": "http://example.org", "topic": "topic"}, (URL,)),
            ("dingtalk", {"token": "t"}, ("http://example.org/image",)),
            ("dingtalk", {"token": "t"}, ("https://x:y@example.org/image",)),
            ("dingtalk", {"token": "t"}, ("https://example.org/\nx",)),
        ]
        for channel, settings, images in samples:
            session = FakeSession()
            with self.subTest(channel=channel), self.assertRaises(ValueError):
                send_rich(channel, settings, title="通知", text="", images=images, session=session)
            self.assertFalse(session.calls)

    def test_rejections_on_http_success(self):
        scenarios = {
            "lark": ({"webhook": HOOK}, {"code": 19001, "StatusCode": 0}),
            "feishu": ({"webhook": HOOK}, {"StatusCode": 1}),
            "bark": ({"key": "key"}, {"code": 400}),
            "gocqhttp": ({"endpoint": "localhost:3000", "user_id": 3}, {"status": "failed", "retcode": 100}),
            "discord": ({"webhook": HOOK}, {"code": 50001}),
            "dingtalk": ({"token": "key"}, {"errcode": 123}),
            "ntfy": ({"url": HOOK, "topic": "x"}, {"error": "bad"}),
            "gotify": ({"url": HOOK, "token": "key"}, {"error": "bad"}),
            "pushdeer": ({"pushkey": "key"}, {"code": 0, "content": {"result": []}}),
            "serverchan": ({"sckey": "key"}, {"errno": 1}),
            "serverchanturbo": ({"sctkey": "key"}, {"code": 0, "data": {"errno": 1}}),
        }
        self.assertEqual(set(scenarios), RICH_PROVIDERS)
        for name, (settings, response) in scenarios.items():
            with self.subTest(name=name), self.assertRaises(RuntimeError):
                self.send(name, settings, response, ("img_1",) if name in {"lark", "feishu"} else (URL,))

    def test_no_retries_or_secret_in_errors(self):
        for payload, status in [(ValueError(HOOK), 200), (requests.Timeout(HOOK), 200),
                                ({"id": "1"}, 302), ({"error": HOOK}, 200), (None, 403)]:
            fake = FakeSession(payload, status)
            with self.assertRaises(RuntimeError) as exc:
                send_rich("discord", {"webhook": HOOK}, title="x", text="", images=(URL,), session=fake)
            self.assertNotIn("secret", str(exc.exception))
            self.assertEqual(len(fake.calls), 1)
