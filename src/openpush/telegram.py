"""Outgoing Telegram Bot API requests. No polling, webhook, or retry loop."""

from collections.abc import Iterable
import json
import re
from urllib.parse import urlsplit

import requests

from .images import InlineImage, normalize_images


class TelegramError(RuntimeError):
    """The Bot API did not confirm delivery. Never includes a token or URL."""


def _photo(url: str) -> dict:
    if isinstance(url, str) and not re.search(r"[\s\x00-\x1f\x7f\\]", url):
        try:
            parsed = urlsplit(url)
            _ = parsed.port  # Trigger range and format checks.
            if parsed.scheme == "https" and parsed.hostname and parsed.username is None:
                return {"type": "photo", "media": url}
        except ValueError:
            pass
    raise ValueError("Telegram requires HTTPS image URLs without credentials")


class TelegramBot:
    """Send text, photos, albums or ordered blocks via https://core.telegram.org/bots/api."""

    def __init__(self, token: str, *, session=None, timeout=(5, 15)):
        if not isinstance(token, str) or not re.fullmatch(r"[a-zA-Z0-9_:-]+", token):
            raise ValueError("Invalid Telegram bot token")
        self._token = token
        self._session = requests if session is None else session
        self._timeout = timeout

    def send(self, target: str, text: str, *, images=(), markdown=False) -> dict:
        """Send one text message, captioned photo or album (caption on first item).

        When markdown=True, supply Telegram MarkdownV2, including any required
        escapes. The length checks conservatively count the input before parsing.
        Returns the Telegram success envelope; never truncates or splits text.
        """
        images = normalize_images(images)
        if not isinstance(text, str) or not isinstance(markdown, bool):
            raise TypeError("Expected a text string and a boolean markdown flag")
        if len(images) > 10:
            raise ValueError("A Telegram album can contain at most 10 photos")
        media, uploads = [], {}
        for index, image in enumerate(images):
            if isinstance(image, InlineImage):
                key = f"image{index}"
                uploads[key] = (image.filename(index), image.data, image.mime)
                media.append({"type": "photo", "media": f"attach://{key}"})
            else:
                media.append(_photo(image))
        formatting = {"parse_mode": "MarkdownV2"} if markdown and text else {}
        if not media:
            if not text.strip() or len(text) > 4096:
                raise ValueError("Telegram text must be nonblank and at most 4096 characters")
            return self._post("sendMessage", target, text=text, **formatting)
        if len(text) > 1024:
            raise ValueError("A Telegram photo or album caption cannot exceed 1024 characters")
        caption = {"caption": text, **formatting} if text else {}
        if len(media) == 1:
            if uploads:
                return self._post("sendPhoto", target, files={"photo": uploads["image0"]}, **caption)
            return self._post("sendPhoto", target, photo=media[0]["media"], **caption)
        media[0].update(caption)
        return self._post("sendMediaGroup", target, files=uploads, media=media)

    def send_rich(self, target: str, parts: Iterable[tuple[str, str]]) -> dict:
        """Send ordered plain paragraphs and HTTPS images via sendRichMessage.

        Example: bot.send_rich("@news", [("text", "Before"),
            ("image", "https://example.org/a.jpg"), ("text", "After")])
        Requires Bot API support and media permissions. Never falls back to
        separate messages or treats plain text as HTML/Markdown.
        """
        blocks = []
        for kind, value in parts:
            if kind == "text" and isinstance(value, str) and value.strip():
                blocks.append({"type": "paragraph", "text": value})
            elif kind == "image":
                blocks.append({"type": "photo", "photo": _photo(value)})
            else:
                raise ValueError("Use ('text', nonblank_text) or ('image', https_url)")
        if not blocks:
            raise ValueError("Telegram rich messages require at least one block")
        return self._post("sendRichMessage", target, rich_message={"blocks": blocks})

    def _post(self, method, target, *, files=None, **body):
        if isinstance(target, bool) or not isinstance(target, (str, int)) or not str(target).strip():
            raise ValueError("A Telegram chat ID or channel username is required")
        # The token is in the request path. Never expose a Requests exception,
        # a redirect location or an upstream response body in error messages.
        params = {"chat_id": target, **body}
        request_data = ({"files": files, "data": {k: (json.dumps(v, ensure_ascii=False) if
                         isinstance(v, (dict, list, bool)) else v) for k, v in params.items()}}
                        if files else {"json": params})
        try:
            response = self._session.post(
                f"https://api.telegram.org/bot{self._token}/{method}",
                **request_data,
                timeout=self._timeout,
                allow_redirects=False,
            )
        except requests.RequestException:
            response = None
        if response is None:
            raise TelegramError("Telegram transport failed; delivery is unconfirmed")
        status = response.status_code
        if not 200 <= status < 300:
            raise TelegramError(f"Telegram {method} failed (HTTP {status})")
        try:
            data = response.json()
        except ValueError:
            data = None
        if not isinstance(data, dict) or data.get("ok") is not True or "result" not in data:
            code = data.get("error_code") if isinstance(data, dict) else None
            detail = f" (code {code})" if type(code) is int else ""
            raise TelegramError(f"Telegram {method} not confirmed{detail}")
        return data
