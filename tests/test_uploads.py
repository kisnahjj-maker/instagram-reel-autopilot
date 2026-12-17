"""Upload validation: MIME, size, dimensions, corrupt files."""
from __future__ import annotations

import io

from PIL import Image

from tests.conftest import csrf_post, csrf_post_files


def _png_bytes(w: int, h: int) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (w, h), (120, 40, 200)).save(buf, "PNG")
    return buf.getvalue()


def _post_brief(client, content: bytes, content_type: str, filename: str = "img.png"):
    return csrf_post_files(
        client,
        "/briefs",
        {"title": "Test Product", "description": "desc", "template": "bold",
         "duration_seconds": "15"},
        {"image": (filename, content, content_type)},
    )


def test_valid_png_upload_accepted(auth_client):
    r = _post_brief(auth_client, _png_bytes(800, 800), "image/png")
    assert r.status_code == 303, r.text
    # File exists in storage
    from app.db import SessionLocal
    from app.models import Brief
    from app.services.storage import get_storage

    db = SessionLocal()
    try:
        brief = db.query(Brief).order_by(Brief.id.desc()).first()
        assert brief.image_path is not None
        assert get_storage().exists(brief.image_path)
        assert brief.image_path.startswith("briefs/")
    finally:
        db.close()


def test_wrong_mime_rejected(auth_client):
    r = _post_brief(auth_client, b"#!/bin/sh\nrm -rf /", "text/plain", "evil.sh")
    assert r.status_code == 400
    assert "Unsupported file type" in r.text


def test_oversize_rejected(auth_client):
    from app.config import settings

    big = b"\x89PNG\r\n\x1a\n" + b"0" * (settings.max_upload_mb * 1024 * 1024 + 100)
    r = _post_brief(auth_client, big, "image/png")
    assert r.status_code == 400
    assert "exceeds" in r.text


def test_too_small_dimensions_rejected(auth_client):
    r = _post_brief(auth_client, _png_bytes(10, 10), "image/png")
    assert r.status_code == 400
    assert "too small" in r.text


def test_corrupt_image_rejected(auth_client):
    junk = b"\x89PNG\r\n\x1a\n" + b"not actually a png at all" * 10
    r = _post_brief(auth_client, junk, "image/png")
    assert r.status_code == 400
    assert "not a valid image" in r.text


def test_xss_in_title_is_escaped(auth_client):
    r = csrf_post(
        auth_client,
        "/briefs",
        {"title": '<script>alert("xss")</script>',
         "description": '"><img src=x onerror=alert(1)>'},
    )
    assert r.status_code == 303
    page = auth_client.get("/dashboard")
    assert "<script>alert" not in page.text
    assert "&lt;script&gt;" in page.text or "script" not in page.text.replace("&lt;script&gt;", "")


def test_duration_clamped(auth_client):
    r = csrf_post(auth_client, "/briefs",
                  {"title": "Long reel", "duration_seconds": "999"})
    assert r.status_code == 303
    from app.db import SessionLocal
    from app.models import Brief

    db = SessionLocal()
    try:
        brief = db.query(Brief).order_by(Brief.id.desc()).first()
        assert brief.duration_seconds == 30
    finally:
        db.close()
