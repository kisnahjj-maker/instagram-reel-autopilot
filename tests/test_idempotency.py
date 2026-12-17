"""Idempotency: retries never double-post; one attempt row per reel."""
from __future__ import annotations

import pytest

from app.models import PublishAttempt, Reel
from app.services.publisher import idempotency_key, publish_reel, set_setting
from tests.test_publish import FakeMetaClient, make_world


def _publish(db, user, reel, fake, **kw):
    kw.setdefault("sleep", lambda s: None)
    kw.setdefault("poll_interval", 0)
    kw.setdefault("poll_timeout", 5)
    return publish_reel(
        db, user, reel.id, client_factory=lambda token: fake, **kw
    )


def test_second_publish_is_idempotent(db):
    user, reel = make_world(db)
    fake = FakeMetaClient()

    r1 = _publish(db, user, reel, fake)
    assert r1["status"] == "published"
    assert r1.get("idempotent") is False

    r2 = _publish(db, user, reel, fake)
    assert r2["status"] == "published"
    assert r2.get("idempotent") is True
    assert r2["ig_media_id"] == r1["ig_media_id"]

    # ZERO additional Meta API calls on the retry
    assert fake.container_calls == 1
    assert fake.publish_calls == 1

    # Exactly one attempt row exists
    rows = db.query(PublishAttempt).filter_by(reel_id=reel.id).all()
    assert len(rows) == 1
    assert rows[0].idempotency_key == idempotency_key(user.id, reel.id)


def test_key_is_stable_per_user_reel(db):
    user, reel = make_world(db)
    k1 = idempotency_key(user.id, reel.id)
    k2 = idempotency_key(user.id, reel.id)
    assert k1 == k2
    assert k1 != idempotency_key(user.id, reel.id + 1)
    assert k1 != idempotency_key(user.id + 1, reel.id)
    assert len(k1) <= 64


def test_repeated_retries_still_single_post(db):
    user, reel = make_world(db)
    fake = FakeMetaClient()
    for i in range(4):
        r = _publish(db, user, reel, fake)
        assert r["status"] == "published"
    assert fake.publish_calls == 1
    assert fake.container_calls == 1
    db.refresh(reel)
    assert reel.ig_media_id == "ig-media-999"


def test_failed_then_succeeded_leaves_one_row(db):
    user, reel = make_world(db)
    fake_err = FakeMetaClient(status_sequence=["ERROR"])
    r1 = _publish(db, user, reel, fake_err)
    assert r1["status"] == "failed"

    fake_ok = FakeMetaClient(status_sequence=["FINISHED"])
    r2 = _publish(db, user, reel, fake_ok)
    assert r2["status"] == "published"

    rows = db.query(PublishAttempt).filter_by(reel_id=reel.id).all()
    assert len(rows) == 1
    assert rows[0].status == "published"
    assert rows[0].container_id  # final container recorded
    # Full audit trail across both tries
    steps = [s["step"] for s in rows[0].step_log]
    assert steps.count("failed") >= 1
    assert steps.count("published") == 1


def test_kill_switch_then_unblock_uses_same_attempt(db):
    user, reel = make_world(db)
    set_setting(db, "kill_switch", "1")
    fake = FakeMetaClient()
    r1 = _publish(db, user, reel, fake)
    assert r1["status"] == "blocked_kill_switch"
    assert fake.container_calls == 0

    set_setting(db, "kill_switch", "0")
    r2 = _publish(db, user, reel, fake)
    assert r2["status"] == "published"
    rows = db.query(PublishAttempt).filter_by(reel_id=reel.id).all()
    assert len(rows) == 1  # same idempotent row, updated
