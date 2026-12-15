"""Offline wire-contract tests: no QQ account, credentials or network needed."""

import unittest
from unittest.mock import Mock, patch

import requests

from openpush.qq import QQBot, QQError


API = "https://api.bot.qq.com"
PHOTO = "https://cdn.example.org/report(1).png"
AUTH = {"access_token": "example-token", "expires_in": "7200"}


def response(data, status=200):
    result = Mock(status_code=status)
    result.json.return_value = data
    return result


class QQTests(unittest.TestCase):
    def bot(self, *responses, proactive=False):
        self.session = Mock()
        self.session.post.side_effect = list(responses)
        return QQBot(
            "app-id", "example-secret", allow_proactive=proactive,
            session=self.session, timeout=(3, 10),
        )

    @property
    def calls(self):
        return self.session.post.call_args_list

    def test_text_reply_and_token_reuse(self):
        bot = self.bot(response(AUTH), response({"id": "one"}), response({"id": "two"}))
        self.assertEqual(bot.send("USER", "完成", message_id="first"), {"id": "one"})
        bot.send("GROUP", "ok", event_id="second", target_type="group")
        self.assertEqual(len(self.calls), 3)
        auth, user, group = self.calls
        self.assertEqual(auth.args, (API + "/app/getAppAccessToken",))
        self.assertEqual(auth.kwargs["json"], {"appId": "app-id", "clientSecret": "example-secret"})
        self.assertNotIn("Authorization", auth.kwargs["headers"])
        for request in self.calls:
            self.assertEqual(request.kwargs["timeout"], (3, 10))
            self.assertIs(request.kwargs["allow_redirects"], False)
        self.assertEqual(user.args, (API + "/v2/users/USER/messages",))
        self.assertEqual(user.kwargs["headers"]["Authorization"], "QQBot example-token")
        self.assertEqual(user.kwargs["json"], {
            "msg_id": "first", "msg_seq": 1, "msg_type": 0, "content": "完成",
        })
        self.assertEqual(group.args, (API + "/v2/groups/GROUP/messages",))
        self.assertEqual(group.kwargs["json"], {"event_id": "second", "msg_type": 0, "content": "ok"})

    def test_proactive_only_with_explicit_opt_in(self):
        bot = self.bot(response(AUTH), response({"id": "sent"}), proactive=True)
        bot.send("USER", "report")
        self.assertEqual(self.calls[-1].kwargs["json"], {"msg_type": 0, "content": "report"})
        with self.assertRaises(ValueError):
            QQBot("id", "secret", allow_proactive="false")

    def test_validation_happens_before_auth(self):
        bot = self.bot()
        for target, text, options in [
            ("USER", "ok", {}),
            ("USER", "ok", {"message_id": "  "}),
            ("USER", "ok", {"message_id": "1", "event_id": "2"}),
            ("../other", "ok", {"message_id": "1"}),
            ("USER", "ok", {"target_type": "channel", "message_id": "1"}),
            ("USER", "", {"message_id": "1"}),
            ("USER", "ok", {"images": PHOTO, "message_id": "1"}),
            ("USER", "ok", {"images": ("http://example.org/p.png",), "message_id": "1"}),
            ("USER", "ok", {"images": ("https://me:pw@example.org/p.png",), "message_id": "1"}),
            ("USER", "ok", {"images": ("https://cdn/a\nb.png",), "message_id": "1"}),
        ]:
            with self.subTest(target=target, options=options), self.assertRaises(ValueError):
                bot.send(target, text, **options)
        self.session.post.assert_not_called()

    def test_inline_markdown_is_one_native_message(self):
        bot = self.bot(response(AUTH), response({"id": "one"}), proactive=True)
        content = "# 报告\n![图 #200px #140px](https://cdn.example.org/a.png)\n结束"
        bot.send("GROUP", content, target_type="group", markdown=True)
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(self.calls[1].kwargs["json"], {
            "msg_type": 2, "markdown": {"content": content, "force_verify_image_resource": True},
        })

    def test_plain_caption_and_images_are_not_split(self):
        bot = self.bot(response(AUTH), response({"id": "one"}), proactive=True)
        bot.send("USER", "**literal**", images=(PHOTO, "https://cdn.example.org/b.png"))
        self.assertEqual(len(self.calls), 2)
        data = self.calls[-1].kwargs["json"]
        self.assertNotIn("content", data)
        self.assertEqual(data["msg_type"], 2)
        self.assertEqual(data["markdown"]["content"], (
            "\\*\\*literal\\*\\*\n\n![image](https://cdn.example.org/report%281%29.png)"
            "\n\n![image](https://cdn.example.org/b.png)"
        ))

    def test_single_standalone_image_uses_correct_upload_scope(self):
        for target_type in ("user", "group"):
            with self.subTest(target_type=target_type):
                bot = self.bot(response(AUTH), response({"file_info": "ref"}), response({"id": "ok"}))
                bot.send("OPENID", "", target_type=target_type, images=(PHOTO,), event_id="event")
                base = API + f"/v2/{target_type}s/OPENID"
                self.assertEqual(self.calls[1].args, (base + "/files",))
                self.assertEqual(self.calls[1].kwargs["json"], {
                    "file_type": 1, "url": PHOTO, "srv_send_msg": False,
                })
                self.assertEqual(self.calls[2].args, (base + "/messages",))
                self.assertEqual(self.calls[2].kwargs["json"], {
                    "event_id": "event", "msg_type": 7, "media": {"file_info": "ref"},
                })

    def test_upload_failure_never_sends_a_partial_message(self):
        bot = self.bot(response(AUTH), response({}), proactive=True)
        with self.assertRaisesRegex(QQError, "file_info"):
            bot.send("USER", "", images=(PHOTO,))
        self.assertEqual(len(self.calls), 2)

    def test_refresh_60_seconds_before_expiry(self):
        bot = self.bot(
            response(AUTH), response({"id": "1"}), response({"id": "2"}),
            response({"access_token": "new", "expires_in": 7200}), response({"id": "3"}),
            proactive=True,
        )
        with patch("openpush.qq.time.monotonic", side_effect=[10, 7149, 7150]):
            for text in ("one", "two", "three"):
                bot.send("USER", text)
        self.assertEqual(len(self.calls), 5)
        self.assertEqual(self.calls[-1].kwargs["headers"]["Authorization"], "QQBot new")

    def test_bad_tokens_fail_closed(self):
        for auth in [
            {}, {"access_token": "example-secret", "expires_in": "xx"},
            {"access_token": "bad\nheader", "expires_in": 123},
            {"access_token": "ignored", "expires_in": 0},
        ]:
            bot = self.bot(response(auth), proactive=True)
            with self.subTest(auth=auth), self.assertRaises(QQError):
                bot.send("USER", "ping")
            self.assertEqual(len(self.calls), 1)

    def test_no_raw_errors_or_automatic_replay(self):
        malformed = response(None)
        malformed.json.side_effect = ValueError("example-secret")
        for failure in [
            malformed, response([]), response({}), response({"id": "fake"}, 302),
            response({"code": 40034105, "message": "example-secret"}),
            response({"code": "example-secret"}, 400),
            requests.exceptions.Timeout("example-token example-secret"),
        ]:
            bot = self.bot(response(AUTH), failure, proactive=True)
            with self.subTest(failure=failure), self.assertRaises(QQError) as caught:
                bot.send("USER", "ping")
            self.assertNotIn("example-", str(caught.exception))
            self.assertEqual(len(self.calls), 2)

    def test_unauthorized_invalidates_only_for_next_call(self):
        bot = self.bot(
            response(AUTH), response({"code": 123}, 401), response(AUTH), response({"id": "two"}),
            proactive=True,
        )
        with self.assertRaisesRegex(QQError, "HTTP 401, code 123"):
            bot.send("USER", "one")
        self.assertEqual(len(self.calls), 2)
        bot.send("USER", "two")
        self.assertEqual(len(self.calls), 4)
        self.assertEqual(self.calls[2].args, (API + "/app/getAppAccessToken",))


if __name__ == "__main__":
    unittest.main()
