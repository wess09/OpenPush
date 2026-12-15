"""Canonical Base64 images. No file fetches or image hosting."""
from __future__ import annotations

import base64
import binascii
import re
from dataclasses import dataclass

MAX_IMAGE_BYTES = 10 * 1024 * 1024
MAX_MESSAGE_IMAGE_BYTES = 25 * 1024 * 1024

_TYPES = {
    "image/png": "png", "image/jpeg": "jpg", "image/gif": "gif", "image/webp": "webp",
}


def _mime(data: bytes) -> str:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if len(data) >= 12 and data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return "image/webp"
    raise ValueError("Base64 image must contain PNG, JPEG, GIF or WebP data")


@dataclass(frozen=True, slots=True, repr=False)
class InlineImage:
    data: bytes
    mime: str

    def __post_init__(self):
        if not isinstance(self.data, bytes) or not 0 < len(self.data) <= MAX_IMAGE_BYTES:
            raise ValueError("image must contain at most 10 MiB of bytes")
        if _mime(self.data) != self.mime:
            raise ValueError("Base64 image type does not match the declared media type")

    @classmethod
    def from_bytes(cls, data: bytes):
        if not isinstance(data, bytes):
            raise TypeError("image data must be bytes")
        return cls(data, _mime(data))

    @classmethod
    def from_base64(cls, value: str):
        if not isinstance(value, str):
            raise TypeError("Base64 image must be a string")
        declared = None
        if value.startswith("data:"):
            header, delimiter, value = value.partition(",")
            match = re.fullmatch(r"data:(image/(?:png|jpeg|gif|webp));base64", header)
            if not delimiter or not match:
                raise ValueError("unsupported Base64 image data URI")
            declared = match.group(1)
        elif value.startswith("base64://"):
            value = value.removeprefix("base64://")
        if len(value) > 4 * ((MAX_IMAGE_BYTES + 2) // 3):
            raise ValueError("Base64 image is larger than 10 MiB")
        try:
            raw = base64.b64decode(value, validate=True)
        except (ValueError, binascii.Error):
            raise ValueError("invalid Base64 image") from None
        return cls(raw, declared or _mime(raw))

    def as_base64(self) -> str:
        return base64.b64encode(self.data).decode("ascii")

    def filename(self, index: int) -> str:
        return f"image-{index + 1}.{_TYPES[self.mime]}"


def image_input(value: str | InlineImage) -> str | InlineImage:
    if isinstance(value, InlineImage):
        return value
    if not isinstance(value, str):
        raise TypeError("image must be a Base64 string, InlineImage or HTTPS URL")
    if value.startswith(("https://", "feishu:")):
        return value
    return InlineImage.from_base64(value)


def normalize_images(values) -> tuple[str | InlineImage, ...]:
    if isinstance(values, (str, bytes, InlineImage)):
        raise TypeError("images must be an iterable of image inputs")
    result = []
    total = 0
    for image in values:
        normalized = image_input(image)
        if isinstance(normalized, InlineImage):
            total += len(normalized.data)
            if total > MAX_MESSAGE_IMAGE_BYTES:
                raise ValueError("Base64 images exceed 25 MiB for a single notification")
        result.append(normalized)
    return tuple(result)
