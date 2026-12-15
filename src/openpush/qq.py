"""Outbound-only QQ Bot API v2 adapter, for C2C and group OpenIDs."""

from __future__ import annotations

import re
import time
from threading import Lock
from typing import Optional
from urllib.parse import urlsplit

import requests

from .images import InlineImage, normalize_images

_API = "https://api.bot.qq.com"
_TARGETS = {"user": "users", "group": "groups"}


class QQError(RuntimeError):
    """QQ could not confirm delivery. Never includes raw replies or credentials."""


def _nonempty(value) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _image_url(value: str) -> str:
    if not _nonempty(value) or re.search(r'[\s\\<>\x00-\x1f\x7f]', value):
        raise ValueError("QQ images require HTTPS URLs")
    try:
        url = urlsplit(value)
        valid = url.scheme == "https" and url.hostname and url.username is None and url.port != 0
    except ValueError:
        valid = False
    if not valid:
        raise ValueError("QQ images require HTTPS URLs without credentials")
    return value


def _markdown(text: str, images: tuple, raw: bool) -> dict:
    # Keep plain text literal when automatically promoting a caption to Markdown.
    if not raw:
        text = re.sub(r"([\\\x60*_{}\[\]()#+!~<>|=-])", r"\\\1", text)
    parts = [text] if text else []
    for url in images:
        encoded = url.replace("(", "%28").replace(")", "%29")
        parts.append(f"![image]({encoded})")
    return {
        "msg_type": 2,
        "markdown": {"content": "\n\n".join(parts), "force_verify_image_resource": True},
    }


class QQBot:
    """One POST to send each message; no listeners, commands or automatic retries.

    Supply a genuine message_id or event_id, or explicitly enable proactive
    notifications subject to QQ's account permissions and rate limits. Targets
    are bot-specific OpenIDs, not numeric QQ account or group numbers.
    """

    def __init__(
        self, app_id: str, app_secret: str, *, allow_proactive: bool = False,
        session=None, timeout=(5, 15),
    ):
        if not _nonempty(app_id) or not _nonempty(app_secret):
            raise ValueError("QQ app_id and app_secret are required")
        if not isinstance(allow_proactive, bool):
            raise ValueError("allow_proactive must be a boolean")
        self._app_id = app_id
        self._app_secret = app_secret
        self._allow_proactive = allow_proactive
        self._session = requests if session is None else session
        self._timeout = timeout
        self._token = ""
        self._expires = 0.0
        self._lock = Lock()

    def _post(self, path: str, body: dict, token: str = "") -> dict:
        headers = {"Authorization": f"QQBot {token}"} if token else {}
        step = path.rsplit("/", 1)[-1]
        try:
            response = self._session.post(
                _API + path, json=body, headers=headers,
                timeout=self._timeout, allow_redirects=False,
            )
        except requests.exceptions.RequestException:
            raise QQError(f"QQ {step}: network failure; delivery not confirmed") from None
        status = response.status_code
        if status == 401 and token:
            with self._lock:
                if self._token == token:
                    self._token = ""
        try:
            result = response.json()
        except ValueError:
            raise QQError(f"QQ {step}: HTTP {status}, invalid JSON") from None
        if not isinstance(result, dict):
            raise QQError(f"QQ {step}: HTTP {status}, invalid response")
        code = result.get("code", 0)
        if not 200 <= status < 300 or code not in (0, "0"):
            detail = f", code {code}" if re.fullmatch(r"-?[0-9]{1,10}", str(code)) else ""
            raise QQError(f"QQ {step}: HTTP {status}{detail}")
        return result

    def _access_token(self) -> str:
        with self._lock:
            now = time.monotonic()
            if self._token and now < self._expires:
                return self._token
            reply = self._post(
                "/app/getAppAccessToken",
                {"appId": self._app_id, "clientSecret": self._app_secret},
            )
            token, ttl = reply.get("access_token"), reply.get("expires_in")
            if not isinstance(token, str) or not re.fullmatch(r"[!-~]+", token):
                raise QQError("QQ: invalid access token")
            if not re.fullmatch(r"[0-9]{1,9}", str(ttl)) or int(ttl) <= 0:
                raise QQError("QQ: invalid token expiry")
            self._token = token
            self._expires = now + int(ttl) - 60
            return token

    def send(
        self, target: str, text: str, *, target_type: str = "user",
        message_id: Optional[str] = None, event_id: Optional[str] = None,
        images: tuple[str | InlineImage, ...] = (), markdown: bool = False,
    ) -> dict:
        """Return QQ's message receipt (including id).

        Use markdown=True with inline ![label](https://...) for arbitrary image
        placement. Extra HTTPS images follow the text in order. Base64 sends
        one image with optional plain text via QQ's media upload. A reply uses QQ's first/default
        sequence number; don't reuse its message_id for several pushes.
        """
        if not isinstance(target, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", target):
            raise ValueError("QQ target must be a single OpenID")
        if target_type not in ("user", "group"):
            raise ValueError("QQ target_type must be 'user' or 'group'")
        if not isinstance(text, str) or not isinstance(markdown, bool):
            raise ValueError("QQ text must be a string and markdown a boolean")
        if not isinstance(images, (tuple, list)):
            raise ValueError("QQ images must be a sequence of image inputs")
        sources = normalize_images(images)
        binary = [image for image in sources if isinstance(image, InlineImage)]
        if binary and (len(sources) != 1 or markdown):
            raise ValueError("QQ Base64 messages accept one image with plain text")
        urls = tuple(_image_url(url) for url in sources if isinstance(url, str))
        if not text.strip() and not sources:
            raise ValueError("QQ requires non-empty text or an image")
        if message_id is not None and event_id is not None:
            raise ValueError("Provide message_id or event_id, not both")
        body = {}
        if message_id is not None or event_id is not None:
            if not _nonempty(message_id) and not _nonempty(event_id):
                raise ValueError("QQ reply ID must be a non-empty string")
            if message_id is not None:
                body.update(msg_id=message_id, msg_seq=1)
            else:
                body["event_id"] = event_id
        elif not self._allow_proactive:
            raise ValueError("Provide message_id/event_id or explicitly set allow_proactive=True")

        base = f"/v2/{_TARGETS[target_type]}/{target}"
        token = self._access_token()
        if binary or (not markdown and len(urls) == 1 and not text.strip()):
            source = {"file_data": binary[0].as_base64()} if binary else {"url": urls[0]}
            upload = self._post(
                base + "/files", {"file_type": 1, **source, "srv_send_msg": False}, token,
            )
            if not _nonempty(upload.get("file_info")):
                raise QQError("QQ: media upload did not return file_info")
            body.update(msg_type=7, media={"file_info": upload["file_info"]})
            if text.strip():
                body["content"] = text
        elif markdown or urls:
            body.update(_markdown(text, urls, markdown))
        else:
            body.update(msg_type=0, content=text)
        result = self._post(base + "/messages", body, token)
        if not _nonempty(result.get("id")):
            raise QQError("QQ: no message ID returned; delivery not confirmed")
        return result
