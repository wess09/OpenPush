from __future__ import annotations

import html
import math
import smtplib
import re
import ssl
from dataclasses import dataclass
from email.message import EmailMessage
from email.utils import make_msgid
from types import MappingProxyType
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from .images import InlineImage, normalize_images

if TYPE_CHECKING:
    from .extensions import Provider, Registry


BASELINE = frozenset({
    "bark", "custom", "dingtalk", "discord", "gocqhttp", "gotify", "lark",
    "ntfy", "pushdeer", "pushplus", "qmsg", "serverchan", "serverchanturbo",
    "smtp", "telegram", "wechatworkapp", "wechatworkbot", "wpush",
})
_BUILTINS = (BASELINE - {"gocqhttp"}) | {"qqbot", "onebotv11"}
_ALIASES = {"feishu": "lark", "qq": "qqbot", "qq_official": "qqbot",
            "gocqhttp": "onebotv11", "onebot-v11": "onebotv11", "onebot_v11": "onebotv11"}


class PushError(Exception):
    """The request was not accepted or could not safely be attempted."""


class UnsupportedContent(PushError):
    """The channel cannot render the requested message as supplied."""


@dataclass(frozen=True, slots=True)
class Message:
    text: str = ""
    title: str = ""
    images: tuple[str | InlineImage, ...] = ()

    def __post_init__(self):
        if not isinstance(self.text, str) or not isinstance(self.title, str):
            raise TypeError("title and text must be strings")
        object.__setattr__(self, "images", normalize_images(self.images))
        if not self.text.strip() and not self.title.strip():
            raise ValueError("at least a title or text is required")
        for image in self.images:
            if isinstance(image, InlineImage):
                continue
            if not isinstance(image, str) or any(c.isspace() or ord(c) < 32 for c in image):
                raise ValueError("image must be an absolute HTTPS URL")
            if re.fullmatch(r"feishu:img_[A-Za-z0-9_-]+", image):
                continue
            try:
                url = urlsplit(image)
                if url.scheme != "https" or not url.hostname or url.username or url.password:
                    raise ValueError
                _ = url.port
            except ValueError:
                raise ValueError("image must be an absolute HTTPS URL without credentials") from None

    @property
    def combined(self) -> str:
        return "\n\n".join(part for part in (self.title, self.text) if part)


@dataclass(frozen=True, slots=True)
class Delivery:
    provider: str
    state: str = "accepted"


def providers():
    """Return configured transport capabilities, not a delivery guarantee."""
    from .rich import RICH_PROVIDERS
    media = {name: "text_and_images" for name in set(RICH_PROVIDERS) | {"smtp", "telegram"}}
    from .extras import CONDITIONAL_RICH
    media.update({name: "conditional_rich" for name in CONDITIONAL_RICH})
    media["qqbot"] = media["onebotv11"] = "text_and_images"
    return MappingProxyType({name: media.get(name, "text") for name in sorted(_BUILTINS)})


BASE64_PROVIDERS = frozenset({"telegram", "discord", "onebotv11", "smtp", "qqbot"})


def _short_failure(provider, status=None):
    if isinstance(status, int):
        return PushError(f"{provider}: request rejected (HTTP {status})")
    return PushError(f"{provider}: request failed; check credentials, endpoint and network")


def _accepted(provider, response):
    if response is None:
        raise _short_failure(provider)
    if isinstance(response, dict):
        if response:
            raise _short_failure(provider)
        return
    status = getattr(response, "status_code", None)
    if not isinstance(status, int) or not 200 <= status < 300:
        raise _short_failure(provider, status)
    try:
        data = response.json()
    except ValueError:
        return
    if not isinstance(data, dict):
        return
    if data.get("ok") is False or str(data.get("status", "")).lower() in {"failed", "error"}:
        raise _short_failure(provider)
    success_codes = {"dingtalk": ("errcode", {0}), "wechatworkapp": ("errcode", {0}),
        "wechatworkbot": ("errcode", {0}), "lark": ("code", {0}),
        "pushplus": ("code", {200}), "serverchan": ("code", {0}),
        "serverchanturbo": ("code", {0}), "pushdeer": ("code", {0}),
        "bark": ("code", {200})}
    if provider in success_codes:
        key, valid = success_codes[provider]
        if key in data and str(data[key]) not in {str(code) for code in valid}:
            raise _short_failure(provider)


def _smtp(settings, msg: Message, timeout):
    opts = dict(settings)
    host = opts.pop("host")
    user = opts.pop("user")
    password = opts.pop("password")
    sender = opts.pop("From", None) or user
    recipient = opts.pop("To", None) or user
    subject = opts.pop("subject", None) or msg.title or "OpenPush"
    port = int(opts.pop("port", 0) or 0)
    ssl_value = opts.pop("ssl", None)
    use_ssl = ssl_value if ssl_value is not None else port != 587
    starttls = opts.pop("starttls", not use_ssl)
    allow_insecure = opts.pop("allow_insecure", False)
    if not all(isinstance(flag, bool) for flag in (use_ssl, starttls, allow_insecure)):
        raise PushError("smtp: ssl, starttls and allow_insecure must be booleans")
    if use_ssl and starttls:
        raise PushError("smtp: configure either implicit TLS or STARTTLS, not both")
    if not use_ssl and not starttls and not allow_insecure:
        raise PushError("smtp: refusing to send credentials without TLS")
    if not port:
        port = 465 if use_ssl else (587 if starttls else 25)
    email = EmailMessage()
    email["Subject"], email["From"], email["To"] = subject, sender, recipient
    email.set_content(msg.text or msg.title)
    if msg.images:
        paragraphs = "<br>".join(html.escape(msg.text or msg.title).splitlines())
        related, tags = [], []
        for i, image in enumerate(msg.images):
            if isinstance(image, InlineImage):
                cid = make_msgid()
                related.append((image, i, cid))
                src = "cid:" + cid[1:-1]
            else:
                src = image
            tags.append(f'<p><img src="{html.escape(src, quote=True)}" alt="Image"></p>')
        email.add_alternative(f"<html><body><p>{paragraphs}</p>{''.join(tags)}</body></html>", subtype="html")
        part = email.get_body(("html",))
        for image, i, cid in related:
            part.add_related(image.data, maintype="image", subtype=image.mime.split("/")[1],
                             cid=cid, disposition="inline", filename=image.filename(i))
    context = ssl.create_default_context()
    with (smtplib.SMTP_SSL(host, port, timeout=timeout[1], context=context) if use_ssl else
          smtplib.SMTP(host, port, timeout=timeout[1])) as server:
        if starttls:
            server.starttls(context=context)
        server.login(user, password)
        rejected = server.send_message(email)
        if rejected:
            raise _short_failure("smtp")


class OpenPush:
    def __init__(self, *, session=None, timeout: tuple[float, float] = (5, 15),
                 registry: Registry | None = None):
        from .extensions import Registry

        if len(timeout) != 2 or any(not math.isfinite(t) or t <= 0 for t in timeout):
            raise ValueError("timeout must contain positive connect and read timeout values")
        self._session = session
        self.timeout = tuple(timeout)
        self._qq_clients = {}
        self.registry = Registry() if registry is None else registry

    def register(self, provider: Provider) -> None:
        """Register a local adapter without changing other clients."""
        self.registry.register(provider)

    def load_plugin(self, name: str) -> None:
        """Load a trusted provider by its installed entry point name."""
        self.registry.load_plugin(name)

    def _http(self):
        if self._session is None:
            import requests
            self._session = requests.Session()
        return self._session

    def send(self, provider: str, message: Message, **settings) -> Delivery:
        if not isinstance(message, Message):
            raise TypeError("message must be a Message")
        provider = provider.strip().lower()
        provider = _ALIASES.get(provider, provider)
        local_options = dict(settings)
        if provider != "lark" and any(isinstance(image, str) and image.startswith("feishu:") for image in message.images):
            raise UnsupportedContent("Feishu image keys are valid only for Lark/Feishu")
        if provider not in _BUILTINS:
            return self.registry._send(provider, message, local_options, self._http, self.timeout)
        has_base64 = any(isinstance(image, InlineImage) for image in message.images)
        if has_base64 and provider not in BASE64_PROVIDERS:
            if providers()[provider] == "text":
                raise UnsupportedContent(f"{provider}: this channel supports text only")
            raise UnsupportedContent(f"{provider}: this channel expects an HTTPS image URL or an uploaded image key, not Base64")
        if has_base64 and provider == "qqbot" and (len(message.images) != 1 or local_options.get("markdown")):
            raise UnsupportedContent("qqbot: Base64 supports a single picture with plain text; inline Markdown still requires URLs")
        try:
            session = self._http() if provider != "smtp" else None
            if provider == "telegram":
                from .telegram import TelegramBot
                token = local_options.pop("token")
                target = local_options.pop("chat_id", None) or local_options.pop("userid", None)
                markdown = local_options.pop("markdown", False)
                # Legacy flags remain usable when no images need the native adapter.
                if local_options and not message.images:
                    self._legacy(provider, message, {**local_options, "token": token, "userid": target}, session)
                elif local_options:
                    raise UnsupportedContent("telegram: this option is unavailable with image messages")
                else:
                    TelegramBot(token, session=session, timeout=self.timeout).send(
                        target, message.combined, images=message.images, markdown=markdown
                    )
            elif provider == "qqbot":
                from .qq import QQBot
                app_id = local_options.pop("app_id")
                app_secret = local_options.pop("app_secret")
                target = local_options.pop("target")
                proactive = local_options.pop("allow_proactive", False)
                key = (app_id, app_secret, proactive)
                if key not in self._qq_clients:
                    self._qq_clients[key] = QQBot(app_id, app_secret, allow_proactive=proactive,
                                                  session=session, timeout=self.timeout)
                self._qq_clients[key].send(target, message.combined, images=message.images, **local_options)
            elif provider == "onebotv11":
                from .onebot_v11 import OneBotV11
                endpoint = local_options.pop("endpoint")
                token = local_options.pop("token", None)
                access_token = local_options.pop("access_token", None)
                if token and access_token and token != access_token:
                    raise PushError("onebotv11: token and access_token disagree")
                OneBotV11(endpoint, access_token=access_token or token, session=session,
                           timeout=self.timeout).send(message.combined, images=message.images, **local_options)
            elif provider == "smtp":
                _smtp(local_options, message, self.timeout)
            elif provider == "wechatworkbot" and not message.images and not local_options.get("markdown"):
                from .extras import send_conditional
                send_conditional(provider, local_options, message, session, self.timeout)
            elif message.images:
                from .extras import CONDITIONAL_RICH, send_conditional
                if provider in CONDITIONAL_RICH:
                    send_conditional(provider, local_options, message, session, self.timeout)
                    return Delivery(provider)
                from .rich import RICH_PROVIDERS, send_rich
                if provider not in RICH_PROVIDERS:
                    raise UnsupportedContent(f"{provider}: a same-message image and text layout is not supported")
                images = message.images
                if provider == "lark":
                    if any(not image.startswith("feishu:") for image in images):
                        raise UnsupportedContent("lark: use uploaded Feishu image keys prefixed by feishu:")
                    images = tuple(image.removeprefix("feishu:") for image in images)
                send_rich(provider, local_options, title=message.title, text=message.text,
                          images=images, session=session, timeout=self.timeout)
            else:
                self._legacy(provider, message, local_options, session)
        except PushError:
            raise
        except KeyError as exc:
            setting = exc.args[0] if exc.args and exc.args[0] in {
                "app_id", "app_secret", "target", "token", "host", "user", "password", "endpoint",
            } else "required configuration"
            raise PushError(f"{provider}: missing {setting}") from None
        except Exception:
            raise _short_failure(provider) from None
        return Delivery(provider)

    def _legacy(self, provider, msg, opts, session):
        import onepush

        notifier = onepush.get_notifier(provider)
        def request(method, url, proxies=None, **kwargs):
            kwargs["timeout"] = self.timeout
            kwargs["verify"] = True
            kwargs["allow_redirects"] = False
            if proxies:
                kwargs["proxies"] = proxies
            return session.request(method, url, **kwargs)

        # Override the individual provider, not global library state. Never retry with verify=False.
        notifier.request = request
        if provider == "custom":
            if str(opts.get("method", "post")).lower() == "post":
                opts.setdefault("datatype", "json")
            if isinstance(opts.get("data", {}), dict):
                data = dict(opts.get("data") or {})
                data.update(title=msg.title, content=msg.text)
                if isinstance(data.get("message"), str):
                    data["message"] = data["message"].replace("${content}", msg.text)
                opts["data"] = data
        opts.update(title=msg.title, content=msg.text)
        _accepted(provider, notifier.notify(**opts))
