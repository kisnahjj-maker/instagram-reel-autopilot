"""Publish flow with a MOCKED Meta API: container → poll → publish, plus
kill switch, localhost guard, and ERROR/EXPIRED handling."""
from __future__ import annotations

import datetime as dt

import pytest

from app.models import Brief, InstagramConnection, PublishAttempt, Reel, User
from app.services.crypto import encrypt
from app.services.publisher import publish_reel, set_setting
from app.services.storage import get_storage
from app.db import SessionLocal
from app.models import utcnow


class FakeMetaClient:
    """Stands in for app.services.meta.MetaClient."""

    def __init__(self, status_sequence=None):
        self.status_sequence = status_sequence or ["IN_PROGRESS", "FINISHED"]
        self._i = 0
        self.container_calls = 0
        self.publish_calls = 0
        self.status_calls = 0
        self.last_video_url = None
        self.last_caption = None

    def create_reel_container(self, ig_user_id, *, video_url, caption,
                              share_to_feed=False, cover_url=None, access_token=None):
        self.container_calls += 1
        self.last_video_url = video_url
        self.last_caption = caption
        return {"id": f"container-{self.container_calls}"}

    def get_container_status(self, container_id, access_token=None):
        self.status_calls += 1
        idx = min(self._i, len(self.status_sequence) - 1)
        code = self.status_sequence[idx]
        self._i += 1
        return {"status_code": code, "status": code}

    def publish_container(self, ig_user_id, creation_id, access_token=None):
        self.publish_calls += 1
        return {"id": "ig-media-999"}

    def refresh_long_lived(self, token):
        return {"access_token": token, "expires_in": 5_000_000}


def make_world(db, *, public_url_video=True):
    user = User(email="pub@test.dev", password_hash="x")
    db.add(user)
    db.commit()
    conn = InstagramConnection(
        user_id=user.id,
        ig_user_id="17841400000000000",
        ig_username="testshop",
        access_token_enc=encrypt("EAAG-fake-token"),
        token_expires_at=utcnow() + dt.timedelta(days=30),
        scopes="instagram_business_content_publish",
    )
    db.add(conn)
    brief = Brief(user_id=user.id, title="Pub Product", template="bold",
                  duration_seconds=15)
    db.add(brief)
    db.commit()
    reel = Reel(
        user_id=user.id,
        brief_id=brief.id,
        status="ready",
        video_path="reels/1/deadbeef.mp4",
        caption="Great product\n\n#shopnow",
        template="bold",
        duration_seconds=15,
    )
    db.add(reel)
    db.commit()
    return user, reel


def _publish(db, user, reel, fake, **kw):
    kw.setdefault("sleep", lambda s: None)
    kw.setdefault("poll_interval", 0)
    kw.setdefault("poll_timeout", 5)
    return publish_reel(
        db, user, reel.id,
        client_factory=lambda token: fake,
        **kw,
    )


@pytest.fixture()
def world(db):
    return make_world(db)


def test_publish_happy_path(db, world):
    user, reel = world
    fake = FakeMetaClient()
    result = _publish(db, user, reel, fake)

    assert result["status"] == "published"
    assert result["ig_media_id"] == "ig-media-999"
    assert fake.container_calls == 1
    assert fake.status_calls >= 2  # IN_PROGRESS → FINISHED
    assert fake.publish_calls == 1
    assert fake.last_video_url.startswith("https://")
    assert "localhost" not in fake.last_video_url and "127.0.0.1" not in fake.last_video_url
    assert "Great product" in fake.last_caption

    db.refresh(reel)
    assert reel.status == "published"
    assert reel.ig_media_id == "ig-media-999"
    assert reel.published_at is not None

    attempt = db.query(PublishAttempt).filter_by(reel_id=reel.id).one()
    assert attempt.status == "published"
    steps = [s["step"] for s in attempt.step_log]
    assert "create_container" in steps
    assert "poll" in steps
    assert "published" in steps


def test_kill_switch_blocks_before_any_meta_call(db, world):
    user, reel = world
    set_setting(db, "kill_switch", "1")
    fake = FakeMetaClient()
    result = _publish(db, user, reel, fake)

    assert result["status"] == "blocked_kill_switch"
    assert fake.container_calls == 0
    assert fake.publish_calls == 0

    attempt = db.query(PublishAttempt).filter_by(reel_id=reel.id).one()
    assert attempt.status == "blocked_kill_switch"
    # Reel itself untouched
    db.refresh(reel)
    assert reel.status == "ready"


def test_container_error_fails_and_clears_container(db, world):
    user, reel = world
    fake = FakeMetaClient(status_sequence=["IN_PROGRESS", "ERROR"])
    result = _publish(db, user, reel, fake)
    assert result["status"] == "failed"
    attempt = db.query(PublishAttempt).filter_by(reel_id=reel.id).one()
    assert attempt.status == "failed"
    assert attempt.container_id is None  # retry will create a fresh container
    assert fake.publish_calls == 0

    # Retry succeeds with a NEW container (same attempt row)
    fake2 = FakeMetaClient(status_sequence=["FINISHED"])
    result2 = _publish(db, user, reel, fake2)
    assert result2["status"] == "published"
    assert fake2.container_calls == 1
    db.refresh(reel)
    assert reel.status == "published"


def test_container_expired(db, world):
    user, reel = world
    fake = FakeMetaClient(status_sequence=["EXPIRED"])
    result = _publish(db, user, reel, fake)
    assert result["status"] == "failed"
    assert "EXPIRED" in result["message"]
    assert fake.publish_calls == 0


def test_poll_timeout(db, world):
    user, reel = world
    fake = FakeMetaClient(status_sequence=["IN_PROGRESS"])
    result = _publish(db, user, reel, fake, poll_timeout=0.01)
    assert result["status"] == "failed"
    assert "Timed out" in result["message"]


def test_localhost_video_url_rejected(db, world, monkeypatch):
    from app.config import settings

    # Host is localhost but scheme is https → host guard must fire
    monkeypatch.setattr(settings, "public_base_url", "https://localhost:8000")
    user, reel = world
    fake = FakeMetaClient()
    result = _publish(db, user, reel, fake)
    assert result["status"] == "failed"
    assert "localhost" in result["message"].lower()
    assert fake.container_calls == 0  # guard fires BEFORE the API call

    # Plain http anywhere → scheme guard must also fire
    monkeypatch.setattr(settings, "public_base_url", "http://99.99.99.99:8000")
    fake2 = FakeMetaClient()
    result2 = _publish(db, user, reel, fake2)
    assert result2["status"] == "failed"
    assert "https" in result2["message"].lower()
    assert fake2.container_calls == 0


def test_no_connection_fails_gracefully(db):
    user = User(email="noconn@test.dev", password_hash="x")
    db.add(user)
    db.commit()
    brief = Brief(user_id=user.id, title="T")
    db.add(brief)
    db.commit()
    reel = Reel(user_id=user.id, brief_id=brief.id, status="ready",
                video_path="reels/1/x.mp4")
    db.add(reel)
    db.commit()
    fake = FakeMetaClient()
    result = _publish(db, user, reel, fake)
    assert result["status"] == "failed"
    assert "Connect your Instagram" in result["message"]
    assert fake.container_calls == 0


def test_approve_route_respects_kill_switch(auth_client, db):
    """The dashboard button itself refuses when the kill switch is on."""
    from app.services.publisher import set_setting

    user = db.query(User).filter(User.email == auth_client.test_user_email).one()
    brief = Brief(user_id=user.id, title="Own product", template="bold",
                  duration_seconds=15)
    db.add(brief)
    db.commit()
    reel = Reel(user_id=user.id, brief_id=brief.id, status="ready",
                video_path="reels/1/own.mp4", caption="cap")
    db.add(reel)
    db.commit()

    set_setting(db, "kill_switch", "1")
    r = auth_client.post(
        f"/reels/{reel.id}/approve",
        data={"csrf_token": auth_client.cookies.get("csrftoken", "")},
    )
    assert r.status_code == 303
    assert "kill-switch-on" in r.headers["location"]
    db.refresh(reel)
    assert reel.status == "ready"
