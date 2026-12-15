"""Outbound image messages. No image downloads, callbacks or automatic retries.

Lark bots require uploaded image keys, not URLs. Bark supports one attachment;
the other supported transports send ordered URLs in an embed, segment or Markdown.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import ipaddress
import re
import time
from urllib.parse import parse_qsl, quote, urlencode, urlsplit

import json

import requests

from .images import InlineImage, normalize_images


def _required(settings, key):
    value = settings.get(key)
    if not isinstance(value, str) or not value.strip() or "\r" in value or "\n" in value:
        raise ValueError(f"missing or invalid setting: {key}")
    return value


def _optional(settings, *keys):
    return {key: settings[key] for key in keys if settings.get(key) is not None}


def _url(value, *, local=False):
    """HTTPS only, except local HTTP services explicitly configured by the sender."""
    try:
        if not isinstance(value, str) or re.search(r'[\s\x00-\x1f\x7f\\]', value):
            raise ValueError
        parsed = urlsplit(value)
        host = parsed.hostname
        if not host or parsed.username is not None or parsed.port == 0:
            raise ValueError
        if parsed.scheme == "https":
            return value
        if local and parsed.scheme == "http" and (
            host == "localhost" or ipaddress.ip_address(host).is_private
        ):
            return value
    except ValueError:
        pass
    raise ValueError("expected an HTTPS URL without credentials")


def _signature(key, data=""):
    digest = hmac.new(key.encode(), data.encode(), hashlib.sha256).digest()
    return base64.b64encode(digest).decode("ascii")


def _markdown(text, images):
    # Preserve signed URL queries; prevent parentheses from ending the Markdown link.
    urls = (image.replace("(", "%28").replace(")", "%29").replace("<", "%3C")
            .replace(">", "%3E") for image in images)
    return "\n\n".join(part for part in [text, *(f"![image]({url})" for url in urls)] if part)


def _discord(s, title, text, images):
    if len(images) > 10 or len(title) > 256 or len(text) > 4096:
        raise ValueError("Discord accepts up to 10 images, a 256-char title and 4096-char description")
    hook = urlsplit(_url(_required(s, "webhook")))
    query = dict(parse_qsl(hook.query, keep_blank_values=True))
    query["wait"] = "true"
    url = hook._replace(query=urlencode(query)).geturl()
    embeds, files, attachments = [], {}, []
    for image in images:
        if isinstance(image, InlineImage):
            i = len(attachments)
            filename = image.filename(i)
            files[f"files[{i}]"] = (filename, image.data, image.mime)
            attachments.append({"id": i, "filename": filename})
            embeds.append({"image": {"url": f"attachment://{filename}"}})
        else:
            embeds.append({"image": {"url": image}})
    if title:
        embeds[0]["title"] = title
    if text:
        embeds[0]["description"] = text
    if s.get("color") is not None:
        color = str(s["color"])
        if not re.fullmatch(r"[0-9]{1,8}", color) or int(color) > 0xFFFFFF:
            raise ValueError("invalid Discord color")
        embeds[0]["color"] = int(color)
    data = _optional(s, "username", "avatar_url")
    data.update(embeds=embeds, allowed_mentions={"parse": []})
    if files:
        data["attachments"] = attachments
        return url, {"data": {"payload_json": json.dumps(data, ensure_ascii=False)}, "files": files}
    return url, {"json": data}


def _gocqhttp(s, title, text, images):
    endpoint = _required(s, "endpoint")
    if "://" not in endpoint:
        endpoint = "http://" + endpoint
    endpoint = _url(endpoint, local=True).rstrip("/")
    if urlsplit(endpoint).query or urlsplit(endpoint).fragment:
        raise ValueError("put the GoCQHTTP token in token, not in the endpoint")
    targets = _optional(s, "group_id", "user_id")
    if len(targets) != 1:
        raise ValueError("choose exactly one of group_id or user_id")
    target, value = next(iter(targets.items()))
    if not re.fullmatch(r"[1-9][0-9]{0,18}", str(value)):
        raise ValueError("invalid OneBot target ID")
    kind = "group" if target == "group_id" else "private"
    path = s.get("path") or "/send_msg"
    if s.get("message_type", kind) != kind or path not in ("/send_msg", f"/send_{kind}_msg"):
        raise ValueError("OneBot message_type and send path must match target ID")
    segments = [{"type": "text", "data": {"text": "\n\n".join(filter(None, (title, text)))}}]
    segments.extend({"type": "image", "data": {"file": ("base64://" + image.as_base64()
                         if isinstance(image, InlineImage) else image)}} for image in images)
    data = {target: int(value), "message": segments}
    if path == "/send_msg":
        data["message_type"] = kind
    headers = {}
    if s.get("token") or s.get("access_token"):
        token = _required(s, "token" if s.get("token") else "access_token")
        headers["Authorization"] = f"Bearer {token}"
    return endpoint + path, {"json": data, "headers": headers}


def _lark(s, title, text, images):
    if not all(isinstance(key, str) and re.fullmatch(r"[A-Za-z0-9_-]+", key) for key in images):
        raise ValueError("Lark requires previously uploaded image_key values, not URLs")
    body = "\n".join(filter(None, (text, s.get("keyword"))))
    blocks = [[{"tag": "text", "text": body}]] if body else []
    blocks.extend([{"tag": "img", "image_key": key}] for key in images)
    post = {"zh_cn": {"title": title, "content": blocks}}
    data = {"msg_type": "post", "content": {"post": post}}
    if s.get("sign"):
        timestamp = str(int(time.time()))
        data.update(timestamp=timestamp, sign=_signature(timestamp + "\n" + _required(s, "sign")))
    return _url(_required(s, "webhook")), {"json": data}


def _dingtalk(s, title, text, images):
    token = _required(s, "token")
    if "://" in token:
        url = _url(token)
        params = {}
    else:
        url = "https://oapi.dingtalk.com/robot/send"
        params = {"access_token": token}
    if s.get("secret"):
        secret = _required(s, "secret")
        stamp = str(int(time.time() * 1000))
        params.update(timestamp=stamp, sign=_signature(secret, stamp + "\n" + secret))
    body = "\n\n".join(filter(None, (title, text)))
    md = {"title": title or "OpenPush", "text": _markdown(body, images)}
    return url, {"json": {"msgtype": "markdown", "markdown": md}, "params": params}


def _ntfy(s, title, text, images):
    url = _url(_required(s, "url"), local=True)
    data = _optional(s, "tags", "priority", "actions", "click", "icon", "delay", "sequence_id")
    if isinstance(data.get("tags"), str):
        data["tags"] = [tag.strip() for tag in data["tags"].split(",") if tag.strip()]
    if "priority" in data:
        levels = {"min": 1, "low": 2, "default": 3, "high": 4, "max": 5, "urgent": 5}
        value = str(data["priority"]).lower()
        level = levels.get(value, value)
        if str(level) not in ("1", "2", "3", "4", "5"):
            raise ValueError("invalid ntfy priority")
        data["priority"] = int(level)
    data.update(topic=_required(s, "topic"), message=_markdown(text, images), markdown=True)
    if title:
        data["title"] = title
    headers = {}
    if s.get("username") or s.get("password"):
        credentials = _required(s, "username") + ":" + _required(s, "password")
        headers["Authorization"] = "Basic " + base64.b64encode(credentials.encode()).decode()
    elif s.get("token"):
        headers["Authorization"] = "Bearer " + _required(s, "token")
    return url, {"json": data, "headers": headers}


def _gotify(s, title, text, images):
    base = _url(_required(s, "url"), local=True).rstrip("/")
    data = {"title": title, "message": _markdown(text, images), "priority": s.get("priority", 0),
            "extras": {"client::display": {"contentType": "text/markdown"}}}
    return base + "/message", {"json": data, "headers": {"X-Gotify-Key": _required(s, "token")}}


def _serverchan(s, title, text, images, *, turbo=False):
    if "\r" in title or "\n" in title:
        raise ValueError("ServerChan title must be a single line")
    key = _required(s, "sctkey" if turbo else "sckey")
    origin = "https://sctapi.ftqq.com" if turbo else "https://sc.ftqq.com"
    third = re.match(r"^sctp([0-9]+)t", key)
    if turbo and third:
        origin = f"https://{third[1]}.push.ft07.com/send"
    data = _optional(s, "channel", "openid") if turbo else {}
    data["title" if turbo else "text"] = title or "OpenPush"
    data["desp"] = _markdown(text, images)
    return f"{origin}/{quote(key, safe='')}.send", {"data": data}


def _serverchanturbo(s, title, text, images):
    return _serverchan(s, title, text, images, turbo=True)


def _pushdeer(s, title, text, images):
    url = _url(s.get("url") or "https://api2.pushdeer.com/message/push", local=True)
    data = {"pushkey": _required(s, "pushkey"), "text": title or "OpenPush",
            "desp": _markdown(text, images), "type": "markdown"}
    return url, {"json": data}


def _bark(s, title, text, images):
    if len(images) != 1:
        raise ValueError("Bark supports one image attachment per notification")
    if any(s.get(key) for key in ("cipherkey", "ciphermethod", "ciphertext", "iv")):
        raise ValueError("refusing to downgrade encrypted Bark messages to plain text")
    if s.get("image") or s.get("markdown") or s.get("delete"):
        raise ValueError("conflicting Bark content settings")
    url = _url(s.get("base_url") or "https://api.day.app", local=True).rstrip("/")
    if not url.endswith("/push"):
        url += "/push"
    data = _optional(s, "subtitle", "level", "volume", "badge", "call", "autoCopy", "copy",
                     "sound", "icon", "group", "isArchive", "url", "action", "id")
    for alias, name in (("autocopy", "autoCopy"), ("isarchive", "isArchive")):
        if alias in s:
            data.setdefault(name, s[alias])
    key = _required(s, "device_key" if s.get("device_key") else "key")
    data.update(device_key=key, title=title, body=text or title, image=images[0])
    return url, {"json": data}


_BUILDERS = {
    "bark": _bark, "discord": _discord, "gocqhttp": _gocqhttp, "lark": _lark,
    "feishu": _lark, "dingtalk": _dingtalk, "ntfy": _ntfy, "gotify": _gotify,
    "serverchan": _serverchan, "serverchanturbo": _serverchanturbo, "pushdeer": _pushdeer,
}
RICH_PROVIDERS = frozenset(_BUILDERS)


def _accepted(provider, body):
    if not isinstance(body, dict) or body.get("ok") is False or body.get("error"):
        return False
    if provider in {"discord", "ntfy", "gotify"}:
        return bool(body.get("id")) and "code" not in body
    if provider == "gocqhttp":
        return body.get("status") == "ok" and str(body.get("retcode")) == "0"
    if provider == "bark":
        return str(body.get("code")) == "200"
    if provider == "dingtalk":
        return str(body.get("errcode")) == "0"
    if provider in {"lark", "feishu"}:
        keys = {"code", "StatusCode"} & body.keys()
        return bool(keys) and all(str(body[key]) == "0" for key in keys)
    if provider == "pushdeer":
        content = body.get("content", {})
        return (str(body.get("code")) == "0" and isinstance(content, dict)
                and content.get("result") != [])
    if provider in {"serverchan", "serverchanturbo"}:
        keys = {"code", "errno"} & body.keys()
        details = body.get("data")
        if isinstance(details, dict) and str(details.get("errno", 0)) != "0":
            return False
        return bool(keys) and all(str(body[key]) == "0" for key in keys)
    return False


def send_rich(provider: str, settings: dict, *, title: str, text: str,
              images: tuple[str, ...], session=None, timeout=(5, 15)) -> dict:
    """Submit a single notification; return acceptance, not a delivery guarantee."""
    if provider not in _BUILDERS:
        raise ValueError("unsupported image provider")
    if not isinstance(images, (tuple, list)) or not images:
        raise ValueError("expected a nonempty sequence of images")
    if not isinstance(title, str) or not isinstance(text, str) or not (title.strip() or text.strip()):
        raise ValueError("a title or text is required")
    if provider not in {"lark", "feishu"}:
        images = normalize_images(images)
        for image in images:
            if isinstance(image, InlineImage):
                if provider not in {"discord", "gocqhttp"}:
                    raise ValueError(f"{provider} requires HTTPS image URLs")
            else:
                _url(image)
    url, kwargs = _BUILDERS[provider](settings, title, text, images)
    client = session if session is not None else requests
    try:
        response = client.post(url, timeout=timeout, allow_redirects=False, verify=True, **kwargs)
    except (requests.RequestException, OSError, ValueError, TypeError):
        raise RuntimeError(f"{provider}: request failed") from None
    status = response.status_code
    if not 200 <= status < 300:
        raise RuntimeError(f"{provider}: HTTP {status}")
    if provider == "discord" and status == 204:
        return {"provider": provider, "ok": True}
    try:
        body = response.json()
    except ValueError:
        raise RuntimeError(f"{provider}: invalid response") from None
    if not _accepted(provider, body):
        raise RuntimeError(f"{provider}: message not accepted")
    result = {"provider": provider, "ok": True}
    if provider in {"discord", "ntfy", "gotify"}:
        result["message_id"] = body["id"]
    if provider == "gocqhttp" and isinstance(body.get("data"), dict):
        result["message_id"] = body["data"].get("message_id")
    return result
