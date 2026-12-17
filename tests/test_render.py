"""Render pipeline tests: ffmpeg output exists, 1080x1920, correct duration."""
from __future__ import annotations

import time

import pytest

from app.models import Brief
from app.services.render import probe_video, render_reel, verify_render
from app.services.validators import clamp_duration


def _brief(**kw) -> Brief:
    defaults = dict(
        title="Copper Bottle Test",
        description="Keeps water cool for 24 hours.",
        price="₹899",
        cta="Order now",
        template="bold",
        duration_seconds=15,
        music=False,
    )
    defaults.update(kw)
    return Brief(**defaults)


def test_duration_clamping():
    assert clamp_duration(5) == 15
    assert clamp_duration(999) == 30
    assert clamp_duration(20) == 20
    assert clamp_duration(None) == 20


@pytest.mark.parametrize("template", ["bold", "countdown"])
def test_render_output_verified(template):
    """Render two templates end-to-end and verify container specs."""
    start = time.time()
    result = render_reel(_brief(template=template), image_src=None)
    try:
        assert result.video_path.exists()
        assert result.video_path.stat().st_size > 50_000, "video suspiciously small"
        duration, width, height = probe_video(result.video_path)
        assert (width, height) == (1080, 1920)
        assert 13.0 <= duration <= 17.0, f"duration {duration}s outside 15±2s"
        # verify_render is the same gate used in production
        v_dur, v_w, v_h = verify_render(result.video_path, 15)
        assert (v_w, v_h) == (1080, 1920)
        assert result.thumb_path is None or result.thumb_path.exists()
    finally:
        from app.services.render import cleanup

        cleanup(result.workdir)
    print(f"[render:{template}] took {time.time() - start:.1f}s")


def test_render_with_product_image():
    """Spotlight template with an actual product image."""
    import io

    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (1200, 1200), (200, 60, 30)).save(buf, "PNG")
    import tempfile
    from pathlib import Path

    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as f:
        f.write(buf.getvalue())
        img_path = Path(f.name)
    try:
        result = render_reel(_brief(template="spotlight"), image_src=img_path)
        try:
            duration, width, height = probe_video(result.video_path)
            assert (width, height) == (1080, 1920)
            assert 13.0 <= duration <= 17.0
        finally:
            from app.services.render import cleanup

            cleanup(result.workdir)
    finally:
        img_path.unlink(missing_ok=True)


def test_full_e2e_render_via_dashboard(auth_client):
    """POST /briefs → POST /briefs/{id}/render → reel becomes ready.

    TestClient runs BackgroundTasks synchronously.
    """
    r = auth_client.post(
        "/briefs",
        data={
            "csrf_token": auth_client.cookies.get("csrftoken", ""),
            "title": "E2E Product",
            "description": "End to end test",
            "template": "countdown",
            "duration_seconds": "15",
            "price": "₹499",
            "cta": "Buy",
        },
    )
    assert r.status_code == 303, r.text

    from app.db import SessionLocal
    from app.models import Brief as BriefModel
    from app.models import Reel

    db = SessionLocal()
    try:
        brief = db.query(BriefModel).order_by(BriefModel.id.desc()).first()
        assert brief is not None
        brief_id = brief.id
    finally:
        db.close()

    r = auth_client.post(
        f"/briefs/{brief_id}/render",
        data={"csrf_token": auth_client.cookies.get("csrftoken", "")},
    )
    assert r.status_code == 303
    location = r.headers["location"]
    reel_id = int(location.split("/reels/")[1].split("?")[0])

    db = SessionLocal()
    try:
        reel = db.get(Reel, reel_id)
        assert reel.status == "ready", f"status={reel.status} err={reel.error}"
        assert reel.video_path and reel.video_path.endswith(".mp4")
        assert reel.caption and len(reel.caption) > 10
        assert "1080x1920" in (reel.resolution or "")
        from app.services.storage import get_storage

        assert get_storage().exists(reel.video_path)
        # video URL is signed + https (publishable)
        url = get_storage().public_url(reel.video_path)
        assert url.startswith("https://cdn.example.com/media/")
        assert "sig=" in url and "exp=" in url
    finally:
        db.close()

    # Draft detail page renders with a working preview
    page = auth_client.get(location.split("?")[0])
    assert page.status_code == 200
    assert "Approve" in page.text
