from __future__ import annotations

import argparse
import os
import sys
import tomllib
from pathlib import Path

from .core import Message, OpenPush, PushError, providers
from .extensions import discover_plugins
from .images import InlineImage, MAX_IMAGE_BYTES


def _expand(value):
    if isinstance(value, str) and value.startswith("env:"):
        name = value[4:]
        if not name or name not in os.environ:
            raise PushError(f"missing environment variable {name!r}")
        return os.environ[name]
    if isinstance(value, list):
        return [_expand(item) for item in value]
    if isinstance(value, dict):
        return {k: _expand(v) for k, v in value.items()}
    return value


def main(argv=None):
    parser = argparse.ArgumentParser(prog="openpush", description="Send text or image-text notifications")
    sub = parser.add_subparsers(dest="command", required=True)
    listing = sub.add_parser("providers", help="list configured transport capabilities")
    listing.add_argument("--plugins", action="store_true",
                         help="also list installed v1 plugin names without importing them")
    sender = sub.add_parser("send", allow_abbrev=False, help="send with a named TOML profile")
    sender.add_argument("profile")
    sender.add_argument("--plugin", metavar="NAME", help="explicitly load a trusted plugin matching this profile")
    sender.add_argument("--config", type=Path, default=Path("openpush.toml"))
    sender.add_argument("--title", default="")
    body = sender.add_mutually_exclusive_group()
    body.add_argument("--text", default="")
    body.add_argument("--stdin", action="store_true")
    sender.add_argument("--image", action="append", default=[], help="HTTPS URL or Base64 image")
    sender.add_argument("--image-file", action="append", type=Path, default=[], help="local PNG, JPEG, GIF or WebP")
    args = parser.parse_args(argv)
    try:
        if args.command == "providers":
            for name, level in providers().items():
                print(f"{name}\t{level}")
            if args.plugins:
                for name in discover_plugins():
                    print(f"{name}\tplugin (not loaded)")
            return 0
        with args.config.open("rb") as config:
            root = tomllib.load(config)
        profiles = root.get("profiles", {})
        if not isinstance(profiles, dict) or args.profile not in profiles:
            raise PushError("profile not found")
        if not isinstance(profiles[args.profile], dict):
            raise PushError("profile must be a TOML table")
        profile = _expand(profiles[args.profile])
        provider = profile.pop("provider", args.profile)
        if not isinstance(provider, str):
            raise PushError("profile provider must be a string")
        client = OpenPush()
        if args.plugin is not None:
            if args.plugin.lower() != provider.strip().lower():
                raise PushError("--plugin must match the selected profile's provider")
            client.load_plugin(args.plugin)
        images = list(args.image)
        for path in args.image_file:
            with path.open("rb") as image_file:
                images.append(InlineImage.from_bytes(image_file.read(MAX_IMAGE_BYTES + 1)))
        message = Message(sys.stdin.read() if args.stdin else args.text, args.title, images)
        result = client.send(provider, message, **profile)
    except (OSError, ValueError, PushError) as exc:
        print(f"openpush: {exc}", file=sys.stderr)
        return 1
    print(f"{result.provider}: {result.state}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
