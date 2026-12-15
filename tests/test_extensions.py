"""Offline adapter examples. Run: uv run python -m unittest discover -s tests -p test_extensions.py"""
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from openpush import (
    ENTRY_POINT_GROUP, Capabilities, Delivery, InlineImage, Message, OpenPush, Provider,
    PushError, Registry, SendContext, UnsupportedContent, discover_plugins, providers,
)
from openpush.cli import main

PHOTO = "https://example.org/p.png"
PNG = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAACklEQVQIHWP4DwABAQEALl/UEgAAAABJRU5ErkJggg=="


class Inbox:
    """A minimal third-party adapter using only OpenPush's public interfaces."""

    name = "inbox"
    capabilities = Capabilities(rich=True, base64=True)

    def send(self, message: Message, ctx: SendContext) -> bool:
        images = [image.as_base64() if isinstance(image, InlineImage) else image for image in message.images]
        response = ctx.request("POST", ctx.settings["url"], json={"text": message.combined, "images": images})
        return response.json().get("ok") is True


class AdapterTests(unittest.TestCase):
    def setUp(self):
        self.session = Mock()
        self.session.request.return_value.status_code = 200
        self.session.request.return_value.json.return_value = {"ok": True}
        self.client = OpenPush(session=self.session, timeout=(2, 7))
        self.url = "https://push.example.org/send"

    def test_register_and_send(self):
        channel: Provider = Inbox()
        self.client.register(channel)
        result = self.client.send(" INBOX ", Message("done", "update", (PNG, PHOTO)), url=self.url)
        self.assertEqual(result, Delivery("inbox"))
        self.session.request.assert_called_once_with(
            "POST", self.url, json={"text": "update\n\ndone", "images": [PNG, PHOTO]},
            verify=True, allow_redirects=False, timeout=(2, 7),
        )

    def test_registry_isolation_and_snapshot(self):
        registry = Registry()
        other = OpenPush(registry=registry)
        before = registry.providers()
        registry.register(Inbox())
        after = other.registry.providers()
        self.assertNotIn("inbox", before)
        self.assertNotIn("inbox", providers())
        self.assertIn("inbox", after)
        self.assertEqual(after["telegram"], after["inbox"])
        self.assertTrue(after["pushplus"].conditional)
        self.assertEqual(after["qmsg"], Capabilities())
        self.assertTrue(after["qmsg"].text)
        with self.assertRaises(TypeError):
            after["inbox"] = Capabilities()
        with self.assertRaisesRegex(PushError, "unknown provider"):
            self.client.send("inbox", Message("test"))
        self.session.request.assert_not_called()

    def test_protect_builtins_aliases_duplicates_and_invalid_names(self):
        self.client.register(Inbox())
        for name in [*providers(), "qq", "QQ_OFFICIAL", "FeiShu", "INBOX", " xx ", "pkg:factory", "../abc", ""]:
            with self.subTest(name=name), self.assertRaises(PushError):
                channel = Inbox()
                channel.name = name.upper()
                self.client.register(channel)
        for channel in (Inbox, object(), Mock(capabilities={"text": True})):
            with self.assertRaises(PushError):
                self.client.register(channel)
        self.assertEqual(len(self.client.registry.providers()), 20)

    def test_validate_capabilities(self):
        with self.assertRaises(ValueError):
            Capabilities(base64=True)
        with self.assertRaises(TypeError):
            Capabilities(rich="false")

    def test_preflight_before_call(self):
        for caps, image in [(Capabilities(), PHOTO), (Capabilities(rich=True), PNG),
                            (Inbox.capabilities, "feishu:img_123")]:
            session = Mock()
            client = OpenPush(session=session)
            adapter = Inbox()
            adapter.capabilities = caps
            adapter.send = Mock()
            client.register(adapter)
            adapter.capabilities = Inbox.capabilities  # Registration metadata is a snapshot.
            with self.assertRaises(UnsupportedContent):
                client.send("inbox", Message("text", images=(image,)))
            adapter.send.assert_not_called()
            session.request.assert_not_called()

    def test_requires_explicit_confirmation(self):
        for accepted in (False, 1, None, {"ok": True}):
            provider = Inbox()
            provider.send = Mock(return_value=accepted)
            client = OpenPush(session=self.session)
            client.register(provider)
            with self.assertRaisesRegex(PushError, "did not confirm"):
                client.send("inbox", Message("text"))
            provider.send.assert_called_once()
        self.session.request.assert_not_called()

    def test_no_redirects_no_retries_no_secret_leaks(self):
        self.client.register(Inbox())
        for code in (302, 401, 503):
            self.session.request.reset_mock()
            self.session.request.return_value.status_code = code
            with self.assertRaisesRegex(PushError, f"HTTP {code}"):
                self.client.send("inbox", Message("text"), url=self.url)
            self.session.request.assert_called_once()
        for error in (OSError, PushError, UnsupportedContent):
            self.session.request.reset_mock()
            self.session.request.side_effect = error("token=SECRET")
            with self.assertRaises(UnsupportedContent if error is UnsupportedContent else PushError) as exc:
                self.client.send("inbox", Message("text"), url=self.url)
            self.assertNotIn("SECRET", str(exc.exception))
            self.session.request.assert_called_once()

    def test_unsafe_urls_and_transport_options(self):
        self.client.register(Inbox())
        for url in ("https://a:SECRET@example.com", "http://example.org", "file:///tmp/p", "https://x\n.a"):
            with self.assertRaises(PushError):
                self.client.send("inbox", Message("text"), url=url)
        self.session.request.assert_not_called()
        channel = Inbox()
        channel.name = "policy"
        channel.send = Mock(return_value=True)
        self.client.register(channel)
        self.client.send("policy", Message("text"), token="SECRET")
        ctx = channel.send.call_args.args[1]
        self.assertNotIn("SECRET", repr(ctx))
        with self.assertRaises(TypeError):
            ctx.settings["token"] = "mutated"
        for option in ({"timeout": None}, {"verify": False}, {"allow_redirects": True}):
            with self.assertRaises(TypeError):
                ctx.request("POST", self.url, **option)
        self.session.request.assert_not_called()

    def test_invalid_timeouts(self):
        for value in [float("inf"), float("nan"), 0, -1]:
            with self.assertRaises(ValueError):
                OpenPush(timeout=(value, 1))


class DiscoveryTests(unittest.TestCase):
    def test_metadata_and_conflicts_never_load_implicitly(self):
        ep = Mock()
        ep.name = "inbox"
        conflict = Mock()
        conflict.name = "InBoX"
        with patch("importlib.metadata.entry_points", return_value=[ep, conflict]) as read:
            client = OpenPush()
            with self.assertRaises(PushError):
                client.send("inbox", Message("text"))
            for name in ("QQ", "feishu", "telegram"):
                with self.assertRaises(PushError):
                    client.load_plugin(name)
            read.assert_not_called()
            self.assertEqual(discover_plugins(), ("inbox",))
            read.assert_called_once_with(group="openpush.providers.v1")
            with self.assertRaisesRegex(PushError, "multiple"):
                client.load_plugin("inbox")
            with self.assertRaisesRegex(PushError, "no installed"):
                client.load_plugin("missing")
            ep.load.assert_not_called()
            conflict.load.assert_not_called()

    def test_bad_factory_never_registers(self):
        ep = Mock()
        ep.name = "different"
        client = OpenPush()
        with patch("importlib.metadata.entry_points", return_value=[ep]):
            ep.load.return_value = Inbox
            with self.assertRaisesRegex(PushError, "does not match"):
                client.load_plugin("different")
            ep.load.side_effect = ImportError("SECRET")
            with self.assertRaises(PushError) as exc:
                client.load_plugin("different")
            self.assertNotIn("SECRET", str(exc.exception))
            self.assertEqual(len(client.registry.providers()), 19)

    def test_cli_real_entry_point_and_sdk_with_fake_transport(self):
        # A wheel installation contributes a module and .dist-info/entry_points.txt.
        # Create that layout locally; no setuptools, pip, external package or service needed.
        with TemporaryDirectory() as temp:
            path = Path(temp)
            dist = path / "openpush_demo-1.0.dist-info"
            dist.mkdir()
            (dist / "METADATA").write_text("Metadata-Version: 2.1\nName: openpush-demo\nVersion: 1.0\n")
            (dist / "entry_points.txt").write_text(
                f"[{ENTRY_POINT_GROUP}]\nsample_box = openpush_demo:Box\nother_box = do_not_import:Other\n"
                "[openpush.providers.v2]\nfuture_box = do_not_import:Future\n"
            )
            (path / "openpush_demo.py").write_text(
                "from openpush import Capabilities\n"
                "class Box:\n"
                "    name = 'sample_box'\n"
                "    capabilities = Capabilities()\n"
                "    def send(self, message, ctx):\n"
                "        r = ctx.request('POST', ctx.settings['url'], json={'body': message.combined})\n"
                "        return r.json()['ok'] is True\n"
            )
            config = path / "profile.toml"
            config.write_text('[profiles.test]\nprovider = "sample_box"\nurl = "env:DEMO_TEST_URL"\n')
            args = ["send", "test", "--text", "ready", "--config", str(config)]
            output, errors = StringIO(), StringIO()
            url = "https://example.org/box"
            session = Mock()
            session.request.return_value.status_code = 200
            session.request.return_value.json.return_value = {"ok": True}
            self.addCleanup(sys.modules.pop, "openpush_demo", None)
            with (patch.object(sys, "path", [temp, *sys.path]), patch.dict(os.environ, DEMO_TEST_URL=url),
                  patch("requests.Session", return_value=session), redirect_stdout(output), redirect_stderr(errors)):
                self.assertEqual(main(["providers", "--plugins"]), 0)
                self.assertIn("sample_box\tplugin (not loaded)", output.getvalue())
                self.assertNotIn("future_box", output.getvalue())
                self.assertEqual(main(args), 1)
                self.assertEqual(main([*args, "--plugin", "other_box"]), 1)
                self.assertIn("must match", errors.getvalue())
                self.assertNotIn("openpush_demo", sys.modules)
                session.request.assert_not_called()
                self.assertEqual(main([*args, "--plugin", "sample_box"]), 0)
                self.assertIn("sample_box: accepted", output.getvalue())
                session.request.assert_called_once_with("POST", url, json={"body": "ready"},
                                                        verify=True, allow_redirects=False, timeout=(5, 15))
                client = OpenPush(session=session)
                client.load_plugin("sample_box")
                self.assertEqual(client.send("sample_box", Message("ok"), url=url), Delivery("sample_box"))
                with self.assertRaisesRegex(PushError, "already registered"):
                    client.load_plugin("sample_box")
                self.assertEqual(session.request.call_count, 2)


if __name__ == "__main__":
    unittest.main()
