"""Native outbound OneBot v11 over HTTP or a forward WebSocket.

Supports the standard send_group_msg and send_private_msg actions, JSON
message segments and Base64 image inputs. It does not log in to QQ, consume
events, or automatically send a request again when delivery is uncertain.
"""
from __future__ import annotations

import ipaddress
import json
import math
import re
import time
import uuid
from collections.abc import Callable
from urllib.parse import urlsplit

import requests

from .core import PushError
from .images import InlineImage, normalize_images

_ACTIONS = {"private": "send_private_msg", "group": "send_group_msg"}
_IDENTIFIERS = {"private": "user_id", "group": "group_id"}
_MAX_INCOMING_FRAMES = 128
_MAX_FRAME_CHARS = 1024 * 1024


def _endpoint(value: str):
    if not isinstance(value, str) or not value or re.search(r"[\s\x00-\x1f\x7f\\]", value):
        raise PushError("onebotv11: provide a valid endpoint without credentials")
    if "://" not in value:
        value = "http://" + value
    try:
        u = urlsplit(value)
        if (not u.hostname or u.username is not None or u.query or u.fragment
                or u.port == 0 or u.scheme not in {"http", "https", "ws", "wss"}):
            raise ValueError
        if u.scheme in {"http", "ws"} and u.hostname not in {"localhost"}:
            address = ipaddress.ip_address(u.hostname)
            if not (address.is_loopback or address.is_private) or address.is_unspecified:
                raise ValueError
    except ValueError:
        raise PushError("onebotv11: use HTTPS/WSS or HTTP/WS to a local/private IP; put access_token in settings") from None
    return u


def _image_url(value: str) -> str:
    if re.search(r"[\s\x00-\x1f\x7f\\]", value):
        raise PushError("onebotv11: invalid image URL")
    try:
        u = urlsplit(value)
        if u.scheme == "https" and u.hostname and u.username is None and u.port != 0:
            return value
    except ValueError:
        pass
    raise PushError("onebotv11: use a Base64 image or an HTTPS image URL without credentials")


def _reply(data):
    if not isinstance(data, dict) or data.get("status") != "ok" or (
        type(data.get("retcode")) is not int or data["retcode"] != 0
    ):
        code = data.get("retcode") if isinstance(data, dict) else None
        detail = f" (retcode {code})" if type(code) is int else ""
        raise PushError(f"onebotv11: server did not accept the message{detail}")
    payload = data.get("data")
    message_id = payload.get("message_id") if isinstance(payload, dict) else None
    if not (type(message_id) is int or (isinstance(message_id, str) and message_id.strip())):
        raise PushError("onebotv11: server did not return a message ID")
    return {"message_id": message_id}


class OneBotV11:
    """Connect to a OneBot v11 host, such as a running NapCat instance."""

    def __init__(self, endpoint: str, *, access_token: str | None = None,
                 session=None, ws_connect: Callable | None = None, timeout=(5, 15)):
        self._endpoint = _endpoint(endpoint)
        if access_token is not None and (not isinstance(access_token, str) or not access_token
                or re.search(r"[\s\x00-\x1f\x7f]", access_token)):
            raise PushError("onebotv11: invalid access token")
        if len(timeout) != 2 or any(not math.isfinite(t) or t <= 0 for t in timeout):
            raise ValueError("timeout must be a positive connect/read pair")
        self._token = access_token
        self._session = session if session is not None else requests
        self._ws_connect = ws_connect
        self._timeout = tuple(timeout)

    def send(self, text: str, *, user_id=None, group_id=None, images=(),
             path=None, message_type=None) -> dict:
        """Send one private/group message. Set exactly one recipient ID."""
        if (user_id is None) == (group_id is None):
            raise PushError("onebotv11: set exactly one of user_id or group_id")
        kind, value = ("private", user_id) if group_id is None else ("group", group_id)
        if not isinstance(value, (int, str)) or not re.fullmatch(r"[1-9][0-9]{0,18}", str(value)) or int(value) >= 2**63:
            raise PushError("onebotv11: invalid recipient ID")
        if not isinstance(text, str):
            raise PushError("onebotv11: text must be a string")
        action = _ACTIONS[kind]
        if message_type not in (None, kind):
            raise PushError("onebotv11: message_type does not match the recipient")
        if path not in (None, f"/{action}", "/send_msg"):
            raise PushError("onebotv11: send path must match the recipient")
        parts = [{"type": "text", "data": {"text": text}}] if text else []
        for image in normalize_images(images):
            spec = "base64://" + image.as_base64() if isinstance(image, InlineImage) else _image_url(image)
            parts.append({"type": "image", "data": {"file": spec}})
        if not parts:
            raise PushError("onebotv11: provide text or an image")
        params = {_IDENTIFIERS[kind]: int(value), "message": parts}
        if path == "/send_msg":
            action = "send_msg"
            params["message_type"] = kind
        headers = {"Authorization": f"Bearer {self._token}"} if self._token else {}
        if self._endpoint.scheme in {"ws", "wss"}:
            return self._send_ws(action, params, headers)
        return self._send_http(action, params, headers)

    def _send_http(self, action, params, headers):
        endpoint = self._endpoint.geturl().rstrip("/") + "/" + action
        try:
            response = self._session.post(endpoint, json=params, headers=headers,
                                          timeout=self._timeout, allow_redirects=False, verify=True)
            if not 200 <= response.status_code < 300:
                raise PushError(f"onebotv11: request rejected (HTTP {response.status_code})")
            data = response.json()
        except PushError:
            raise
        except (requests.RequestException, OSError, ValueError):
            raise PushError("onebotv11: HTTP request failed; delivery unconfirmed") from None
        return _reply(data)

    def _send_ws(self, action, params, headers):
        from websocket import WebSocketException, create_connection

        connect = self._ws_connect or create_connection
        connection = None
        echo = uuid.uuid4().hex
        try:
            # Redirects must not forward authentication to another origin.
            connection = connect(self._endpoint.geturl(), header=headers,
                                 timeout=self._timeout[0], redirect_limit=0)
            deadline = time.monotonic() + self._timeout[1]
            connection.settimeout(self._timeout[1])
            connection.send(json.dumps({"action": action, "params": params, "echo": echo}, ensure_ascii=False))
            for _ in range(_MAX_INCOMING_FRAMES):
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                connection.settimeout(remaining)
                raw = connection.recv()
                if not raw:
                    break
                if len(raw) > _MAX_FRAME_CHARS:
                    raise PushError("onebotv11: oversized WebSocket response")
                reply = json.loads(raw)
                if isinstance(reply, dict) and reply.get("echo") == echo:
                    return _reply(reply)
        except PushError:
            raise
        except (WebSocketException, OSError, ValueError, TypeError):
            raise PushError("onebotv11: WebSocket request failed; delivery unconfirmed") from None
        finally:
            if connection is not None:
                try:
                    connection.close(timeout=min(1, self._timeout[1]))
                except Exception:
                    pass
        raise PushError("onebotv11: no matching WebSocket reply; delivery unconfirmed")
