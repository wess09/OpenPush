"""Offline protocol tests; fake HTTP/WS transports never log in or send messages."""
import json
import unittest
from unittest.mock import Mock, patch

import requests

from openpush import Message, OneBotV11, OpenPush, PushError, providers


OK = {"status": "ok", "retcode": 0, "data": {"message_id": -12}}


def response(value=OK, status=200):
    reply = Mock(status_code=status)
    reply.json.return_value = value
    return reply


class OneBotTests(unittest.TestCase):
    def setUp(self):
        self.http = Mock()
        self.http.post.return_value = response()

    def test_list_renamed_but_old_profile_still_uses_native_send(self):
        self.assertIn("onebotv11", providers())
        self.assertNotIn("gocqhttp", providers())
        with patch("onepush.get_notifier", side_effect=AssertionError("must not use OnePush GoCQHTTP")):
            result = OpenPush(session=self.http).send(
                "gocqhttp", Message("Updated"), endpoint="127.0.0.1:3000",
                group_id=42, token="fake-bearer",
            )
        self.assertEqual(result.provider, "onebotv11")
        self.http.post.assert_called_once_with(
            "http://127.0.0.1:3000/send_group_msg",
            json={"group_id": 42, "message": [{"type": "text", "data": {"text": "Updated"}}]},
            headers={"Authorization": "Bearer fake-bearer"}, timeout=(5, 15),
            verify=True, allow_redirects=False,
        )

    def test_private_http_preserves_literal_cq_text_and_image_order(self):
        text = "Use [CQ:at,qq=all] literally."
        result = OneBotV11("https://bot.example/fwd", session=self.http).send(
            text, user_id="31234", images=("https://example.com/p.png",),
        )
        self.assertEqual(result, {"message_id": -12})
        args, kw = self.http.post.call_args
        self.assertEqual(args[0], "https://bot.example/fwd/send_private_msg")
        self.assertEqual(kw["json"], {"user_id": 31234, "message": [
            {"type": "text", "data": {"text": text}},
            {"type": "image", "data": {"file": "https://example.com/p.png"}},
        ]})

    def test_explicit_compatibility_action_validates_target(self):
        bot = OneBotV11("http://localhost:3000", session=self.http)
        bot.send("hello", group_id=22, path="/send_msg")
        args, kw = self.http.post.call_args
        self.assertTrue(args[0].endswith("/send_msg"))
        self.assertEqual(kw["json"]["message_type"], "group")
        self.http.reset_mock()
        for settings in ({}, {"user_id": 1, "group_id": 2}, {"user_id": -5},
                         {"user_id": 2**63}, {"user_id": 1, "path": "/send_group_msg"},
                         {"user_id": 1, "path": "/get_login_info"}, {"user_id": 1, "message_type": "group"}):
            with self.subTest(settings=settings), self.assertRaises(PushError):
                bot.send("hello", **settings)
        self.http.post.assert_not_called()

    def test_http_failure_is_redacted_and_not_retried(self):
        self.http.post.return_value = response({"status": "failed", "retcode": 100,
                                                "message": "do not show test secrets"})
        bot = OneBotV11("https://bot.example", access_token="test-secret", session=self.http)
        with self.assertRaisesRegex(PushError, "retcode 100") as error:
            bot.send("hello", user_id=123)
        self.assertNotIn("secret", str(error.exception))
        self.http.post.assert_called_once()
        self.http.reset_mock()
        self.http.post.side_effect = requests.Timeout("secret in URL")
        with self.assertRaisesRegex(PushError, "delivery unconfirmed") as error:
            bot.send("hello", user_id=123)
        self.assertNotIn("secret", str(error.exception))
        self.http.post.assert_called_once()

    def test_forward_ws_matches_echo_and_ignores_events(self):
        ws, factory = Mock(), Mock()
        factory.return_value = ws

        def recv():
            action = json.loads(ws.send.call_args.args[0])
            for answer in ({"post_type": "meta_event"}, {**OK, "echo": "someone-else"},
                           {**OK, "echo": action["echo"]}):
                yield json.dumps(answer)

        frames = None

        def next_frame():
            nonlocal frames
            if frames is None:
                frames = recv()
            return next(frames)

        ws.recv.side_effect = next_frame
        bot = OneBotV11("ws://127.0.0.1:3001/api", access_token="test-token",
                       ws_connect=factory, timeout=(3, 7))
        self.assertEqual(bot.send("hello", group_id=5), {"message_id": -12})
        factory.assert_called_once_with("ws://127.0.0.1:3001/api", header={"Authorization": "Bearer test-token"},
                                        timeout=3, redirect_limit=0)
        ws.send.assert_called_once()
        action = json.loads(ws.send.call_args.args[0])
        self.assertEqual(action["action"], "send_group_msg")
        self.assertEqual(action["params"]["group_id"], 5)
        self.assertIsInstance(action["echo"], str)
        self.assertEqual(ws.recv.call_count, 3)
        ws.close.assert_called_once()

    def test_ws_eof_does_not_reconnect_or_resend(self):
        ws = Mock()
        ws.recv.return_value = ""
        client = Mock(return_value=ws)
        with self.assertRaisesRegex(PushError, "no matching"):
            OneBotV11("wss://bot.example/", ws_connect=client).send("hello", user_id=8)
        client.assert_called_once()
        ws.send.assert_called_once()
        ws.close.assert_called_once()

    def test_credentials_disallowed_in_urls(self):
        for url in ("https://user:pw@bot.example", "ws://bot.example:3000", "https://bot.example/?access_token=secret"):
            with self.subTest(url=url), self.assertRaises(PushError) as err:
                OneBotV11(url)
            self.assertNotIn("=secret", str(err.exception))
