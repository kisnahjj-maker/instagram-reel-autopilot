"""Input sanitization + upload validation (MIME, size, dimensions).

v1 has NO image-fetch-from-URL feature, so there is nothing to SSRF-guard yet.
Any future URL fetch must go through services/ssrf_guard (TODO) with a domain
allowlist and blocked private/link-local IP ranges.
"""
from __future__ import annotations

import io
import re
import uuid
from dataclasses import dataclass

from fastapi import UploadFile
from PIL import Image, UnidentifiedImageError

from app.config import settings

_CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_WS = re.compile(r"\s+")

TEMPLATES = ("bold", "spotlight", "countdown", "beforeafter")


class ValidationError(ValueError):
    """User-facing validation failure."""


def sanitize_text(value: str | None, max_len: int = 5000) -> str:
    """Strip control chars, normalize whitespace, hard-cap length."""
    if value is None:
        return ""
    value = _CONTROL_CHARS.sub("", str(value))
    value = _WS.sub(" ", value).strip()
    return value[:max_len]


def sanitize_multiline(value: str | None, max_len: int = 5000) -> str:
    if value is None:
        return ""
    value = "".join(ch if ch in "\n\t" or ord(ch) >= 32 else "" for ch in str(value))
    value = value.replace("\r\n", "\n").replace("\r", "\n")
    lines = [ln.strip() for ln in value.split("\n")]
    out: list[str] = []
    blank = False
    for ln in lines:
        if not ln:
            if not blank:
                out.append("")
            blank = True
        else:
            out.append(ln)
            blank = False
    return "\n".join(out).strip()[:max_len]


def clamp_duration(value: int | None) -> int:
    v = int(value or settings.reel_default_seconds)
    return max(settings.reel_min_seconds, min(settings.reel_max_seconds, v))


def validate_template(name: str | None) -> str:
    t = (name or "bold").strip().lower()
    if t not in TEMPLATES:
        raise ValidationError(f"Unknown template '{t}'. Choose one of: {', '.join(TEMPLATES)}")
    return t


@dataclass
class ValidatedImage:
    data: bytes
    ext: str  # png | jpg | webp
    width: int
    height: int
    filename: str


_ALLOWED_EXT = {"PNG": "png", "JPEG": "jpg", "WEBP": "webp"}


async def validate_image_upload(upload: UploadFile) -> ValidatedImage:
    """Validate an uploaded product image: MIME, size, real format, dimensions.

    The file is re-encoded via PIL (EXIF stripped) so no metadata or polyglot
    payload survives into storage. The stored name is a server-generated UUID.
    """
    max_bytes = settings.max_upload_mb * 1024 * 1024

    declared = (upload.content_type or "").split(";")[0].strip().lower()
    allowed = {m.strip().lower() for m in settings.allowed_image_mime.split(",") if m.strip()}
    if declared not in allowed:
        raise ValidationError(f"Unsupported file type '{declared}'. Allowed: {sorted(allowed)}")

    data = await upload.read(max_bytes + 1)
    if len(data) == 0:
        raise ValidationError("Empty file")
    if len(data) > max_bytes:
        raise ValidationError(f"File exceeds {settings.max_upload_mb} MB limit")

    try:
        img = Image.open(io.BytesIO(data))
        img.load()  # force full decode — rejects truncated/polyglot files
    except (UnidentifiedImageError, OSError) as exc:
        raise ValidationError("File is not a valid image") from exc

    fmt = (img.format or "").upper()
    if fmt not in _ALLOWED_EXT:
        raise ValidationError(f"Image format '{fmt or 'unknown'}' not allowed")
    # Trust detected format, not the client's content-type.
    if f"image/{_ALLOWED_EXT[fmt].replace('jpg', 'jpeg')}" not in allowed and not (
        fmt == "JPEG" and "image/jpeg" in allowed
    ):
        raise ValidationError(f"Image format '{fmt}' not allowed by server policy")

    w, h = img.size
    if w < 200 or h < 200:
        raise ValidationError(f"Image too small ({w}x{h}); minimum is 200x200")
    if w > 8000 or h > 8000:
        raise ValidationError(f"Image too large ({w}x{h}); maximum is 8000x8000")

    # Re-encode (strips EXIF/metadata), downscale huge assets.
    if max(w, h) > 2048:
        img.thumbnail((2048, 2048), Image.LANCZOS)
        w, h = img.size
    if img.mode not in ("RGB", "RGBA"):
        img = img.convert("RGB")
    buf = io.BytesIO()
    if fmt == "PNG":
        img.save(buf, format="PNG", optimize=True)
        ext = "png"
    elif fmt == "WEBP":
        img.save(buf, format="WEBP", quality=90)
        ext = "webp"
    else:
        img = img.convert("RGB")
        img.save(buf, format="JPEG", quality=90)
        ext = "jpg"

    return ValidatedImage(
        data=buf.getvalue(),
        ext=ext,
        width=w,
        height=h,
        filename=f"{uuid.uuid4().hex}.{ext}",
    )
