"""The v1 provider API. Only load packages you trust: plugins run Python code."""
from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from importlib import metadata
from types import MappingProxyType
from typing import Any, Protocol

from requests import Response, Session

from .core import (
    BASE64_PROVIDERS, Delivery, Message, PushError, UnsupportedContent,
    _ALIASES, _BUILTINS, _short_failure, providers,
)
from .images import InlineImage
from .rich import _url

ENTRY_POINT_GROUP = "openpush.providers.v1"
_NAME = re.compile(r"[a-z][a-z0-9_-]{0,63}", re.ASCII | re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class Capabilities:
    """Every channel accepts text. Rich channels may also accept inline images."""

    text: bool = field(default=True, init=False)
    rich: bool = False
    base64: bool = False
    conditional: bool = False

    def __post_init__(self):
        if not all(type(v) is bool for v in (self.rich, self.base64, self.conditional)):
            raise TypeError("capability flags must be booleans")
        if (self.base64 or self.conditional) and not self.rich:
            raise ValueError("base64 and conditional require rich=True")


@dataclass(frozen=True, slots=True, repr=False)
class SendContext:
    """One send's profile and HTTP client. Never forward settings wholesale."""

    settings: Mapping[str, Any]
    timeout: tuple[float, float]
    _session: Callable[[], Session]

    def request(self, method: str, url: str, **kwargs: Any) -> Response:
        """Send once over HTTPS. Check the service's own success field on 2xx."""
        if kwargs.keys() - {"params", "headers", "data", "json", "files"}:
            raise TypeError("unsupported request option")
        endpoint = _url(url)
        response = self._session().request(method, endpoint, timeout=self.timeout,
                                           verify=True, allow_redirects=False, **kwargs)
        if not 200 <= response.status_code < 300:
            raise _Rejected(response.status_code)
        return response


class Provider(Protocol):
    """Register an instance, or publish a zero-argument factory in openpush.providers.v1.

    Example (the endpoint returns {"ok": true} when it accepts a message):

        class Inbox:
            name = "inbox"
            capabilities = Capabilities()

            def send(self, message: Message, ctx: SendContext) -> bool:
                result = ctx.request("POST", ctx.settings["url"], json={"text": message.combined})
                return result.json().get("ok") is True

        client = OpenPush()
        client.register(Inbox())
        client.send("inbox", Message("Ready"), url="https://example.org/inbox")
    """

    @property
    def name(self) -> str: ...

    @property
    def capabilities(self) -> Capabilities: ...

    def send(self, message: Message, ctx: SendContext, /) -> bool:
        """Return True only on acceptance. Raise UnsupportedContent before sending."""
        ...


class _Rejected(Exception):
    """A failed HTTP status. Do not include URLs or response bodies."""


def _name(value: str) -> str:
    if not isinstance(value, str) or not _NAME.fullmatch(value):
        raise PushError("invalid provider name; use an ASCII letter then letters, digits, '_' or '-' (max 64)")
    return value.lower()


def _entries() -> dict[str, list[metadata.EntryPoint]]:
    try:
        entries: dict[str, list[metadata.EntryPoint]] = {}
        for ep in metadata.entry_points(group=ENTRY_POINT_GROUP):
            if _NAME.fullmatch(ep.name):
                entries.setdefault(ep.name.lower(), []).append(ep)
        return entries
    except Exception:
        raise PushError("could not read installed plugin metadata") from None


def discover_plugins() -> tuple[str, ...]:
    """List installed v1 entry point names without importing any plugin."""
    return tuple(sorted(_entries()))


class Registry:
    """Per-client registry. Register or load each name once, before sending."""

    def __init__(self) -> None:
        self._channels: dict[str, tuple[Capabilities, Provider]] = {}

    def providers(self) -> Mapping[str, Capabilities]:
        """Return a read-only snapshot covering built-ins and registered extensions."""
        info = {
            name: Capabilities(rich=level != "text", base64=name in BASE64_PROVIDERS,
                               conditional=level == "conditional_rich")
            for name, level in providers().items()
        }
        info.update({name: caps for name, (caps, _) in self._channels.items()})
        return MappingProxyType(dict(sorted(info.items())))

    def _check_available(self, name: str) -> None:
        if name in _BUILTINS or name in _ALIASES or name in self._channels:
            raise PushError(f"provider already registered: {name}")

    def register(self, provider: Provider) -> None:
        """Attach a provider to this registry. Built-ins and aliases are reserved."""
        self._register(provider)

    def _register(self, provider: Provider, *, expected: str | None = None) -> None:
        try:
            name, caps, send = provider.name, provider.capabilities, provider.send
        except Exception:
            raise PushError("provider must expose name, capabilities and send") from None
        name = _name(name)
        if expected is not None and expected != name:
            raise PushError(f"{expected}: provider name does not match entry point")
        if isinstance(provider, type) or not isinstance(caps, Capabilities) or not callable(send):
            raise PushError(f"{name}: expected a provider instance with Capabilities and a send method")
        self._check_available(name)
        self._channels[name] = (caps, provider)

    def load_plugin(self, name: str) -> None:
        """Import one explicitly selected plugin; reject collisions before import."""
        name = _name(name)
        self._check_available(name)
        candidates = _entries().get(name, ())
        if not candidates:
            raise PushError(f"{name}: no installed {ENTRY_POINT_GROUP} plugin")
        if len(candidates) != 1:
            raise PushError(f"{name}: multiple installed plugins claim this name")
        try:
            factory = candidates[0].load()
            provider = factory()
        except Exception:
            raise PushError(f"{name}: cannot load provider; check plugin dependencies and factory") from None
        self._register(provider, expected=name)

    def _send(self, name: str, message: Message, settings: dict[str, Any],
              session: Callable[[], Session], timeout: tuple[float, float]) -> Delivery:
        name = _name(name)
        if name not in self._channels:
            raise PushError(f"unknown provider: {name}")
        caps, provider = self._channels[name]
        if message.images and not caps.rich:
            raise UnsupportedContent(f"{name}: this channel supports text only")
        if not caps.base64 and any(isinstance(image, InlineImage) for image in message.images):
            raise UnsupportedContent(f"{name}: this channel does not accept Base64 images")
        ctx = SendContext(MappingProxyType(settings), timeout, session)
        try:
            accepted = provider.send(message, ctx)
        except _Rejected as exc:
            raise _short_failure(name, exc.args[0]) from None
        except UnsupportedContent:
            raise UnsupportedContent(f"{name}: unsupported message content") from None
        except Exception:
            # Even plugin-defined PushError messages may contain a token or URL.
            raise _short_failure(name) from None
        if accepted is not True:
            raise PushError(f"{name}: provider did not confirm acceptance")
        return Delivery(name)
