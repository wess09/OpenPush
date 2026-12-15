"""Rich transport paths with more narrowly scoped platform requirements."""
from __future__ import annotations

import html
from urllib.parse import urlsplit
from .core import PushError, UnsupportedContent

CONDITIONAL_RICH = frozenset({"pushplus", "wpush", "wechatworkbot", "wechatworkapp"})


def _required(opts, name):
    v = opts.get(name)
    if not isinstance(v, str) or not v.strip():
        raise PushError(f"missing {name}")
    return v


def _response(session, provider, endpoint, timeout, *, method="post", field, expected, **kwargs):
    r = session.request(method, endpoint, timeout=timeout, verify=True, allow_redirects=False, **kwargs)
    if not 200 <= r.status_code < 300:
        raise PushError(f"{provider}: request rejected (HTTP {r.status_code})")
    data = r.json()
    if not isinstance(data, dict) or type(data.get(field)) is not int or data[field] != expected:
        raise PushError(f"{provider}: remote service rejected the message")
    return data


def _body(message):
    text = "<br>".join(html.escape(message.text or message.title).splitlines())
    images = "".join(f'<p><img src="{html.escape(url, quote=True)}" alt="通知图片"></p>' for url in message.images)
    return f"<p>{text}</p>{images}"


def send_conditional(provider, opts, message, session, timeout):
    if provider == "pushplus":
        channel = opts.get("channel") or "wechat"
        if channel != "wechat":
            raise UnsupportedContent("pushplus: rich is restricted to the verified WeChat destination")
        payload = {"token": _required(opts, "token"), "channel": channel, "template": "html",
                   "title": message.title or "OpenPush", "content": _body(message)}
        if opts.get("topic"):
            payload["topic"] = opts["topic"]
        return _response(session, provider, "https://www.pushplus.plus/send", timeout,
                         field="code", expected=200, json=payload)
    if provider == "wpush":
        channel = opts.get("channel") or "wechat"
        if not set(channel.split(",")) <= {"wechat", "mail"}:
            raise UnsupportedContent("wpush: rich is restricted to the verified WeChat and mail destinations")
        payload = {"apikey": _required(opts, "apikey"), "channel": channel,
                   "title": message.title or "OpenPush", "content": _body(message)}
        if opts.get("topic_code"):
            payload["topic_code"] = opts["topic_code"]
        return _response(session, provider, "https://api.wpush.cn/api/v1/send", timeout,
                         field="code", expected=0, json=payload)
    if provider == "wechatworkbot":
        key = _required(opts, "key")
        params = None
        endpoint = "https://qyapi.weixin.qq.com/cgi-bin/webhook/send"
        if key.startswith("https://"):
            parsed = urlsplit(key)
            if parsed.hostname != "qyapi.weixin.qq.com" or parsed.path != "/cgi-bin/webhook/send":
                raise PushError("wechatworkbot: expected an official WeCom webhook URL")
            endpoint = key
        else:
            params = {"key": key}
        if not message.images:
            payload = {"msgtype": "text", "text": {"content": message.combined}}
        else:
            if len(message.images) != 1:
                raise UnsupportedContent("wechatworkbot: one cover image per image-text card")
            link = _required(opts, "link")
            target = urlsplit(link)
            if target.scheme != "https" or not target.hostname or target.username or target.password:
                raise PushError("wechatworkbot: link must be HTTPS")
            payload = {"msgtype": "news", "news": {"articles": [{
                "title": message.title or "OpenPush", "description": message.text or message.title,
                "url": link, "picurl": message.images[0],
            }]}}
        return _response(session, provider, endpoint, timeout, field="errcode", expected=0,
                         params=params, json=payload)
    if provider == "wechatworkapp":
        thumb = _required(opts, "media_id")
        app_host = opts.get("custom_url") or "https://qyapi.weixin.qq.com"
        host = urlsplit(app_host)
        if host.scheme != "https" or not host.hostname or host.username or host.password or host.query or host.fragment:
            raise PushError("wechatworkapp: custom_url must be HTTPS")
        app_host = app_host.rstrip("/")
        token = _response(session, provider, f"{app_host}/cgi-bin/gettoken", timeout, method="get",
                          field="errcode", expected=0, params={"corpid": _required(opts, "corpid"),
                                                              "corpsecret": _required(opts, "corpsecret")})
        payload = {"msgtype": "mpnews", "agentid": int(opts["agentid"]), "touser": _required(opts, "touser"),
                   "mpnews": {"articles": [{"title": message.title or "OpenPush",
                       "thumb_media_id": thumb, "content": _body(message),
                       "digest": (message.text or message.title)[:120]}]}}
        return _response(session, provider, f"{app_host}/cgi-bin/message/send", timeout,
                         field="errcode", expected=0, params={"access_token": token["access_token"]}, json=payload)
    raise UnsupportedContent("this provider has no conditional rich transport")
