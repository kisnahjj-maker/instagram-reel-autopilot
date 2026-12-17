"""Publish orchestration: kill switch → container → poll → publish → log.

Hard guarantees:
  * The global kill switch is checked BEFORE any Meta API call.
  * One PublishAttempt per reel (unique idempotency_key) — retries resume the
    same attempt instead of creating a second one, so a reel can never be
    published twice.
  * Every state transition is appended to attempt.step_log (audit trail).
  * video_url must be a public HTTPS URL — localhost is rejected outright.
"""
from __future__ import annotations

import datetime as dt
import logging
import time
from typing import Any, Callable
from urllib.parse import urlparse

from sqlalchemy.orm import Session as DbSession

from app.config import settings
from app.models import InstagramConnection, PublishAttempt, Reel, Setting, User, utcnow
from app.services.crypto import decrypt
from app.services.meta import MetaAPIError, MetaClient, get_meta_client
from app.services.storage import get_storage

log = logging.getLogger("publisher")

POLL_INTERVAL_SECONDS = 5
POLL_TIMEOUT_SECONDS = 180  # Reels processing is usually < 60s


class PublishBlocked(RuntimeError):
    """Raised when publishing is disallowed (kill switch / config)."""


# ---------------------------------------------------------------------------
# Settings (kill switch, auto-publish)
# ---------------------------------------------------------------------------

_SETTING_DEFAULTS = {
    "kill_switch": "0",        # "1" blocks ALL publishing
    "auto_publish": "0",       # "1" enables auto mode (still needs pre_approval)
}


def get_setting(db: DbSession, key: str) -> str:
    row = db.get(Setting, key)
    if row is None:
        return _SETTING_DEFAULTS.get(key, "0")
    return row.value


def set_setting(db: DbSession, key: str, value: str) -> None:
    row = db.get(Setting, key)
    if row is None:
        db.add(Setting(key=key, value=value))
    else:
        row.value = value
        row.updated_at = utcnow()
    db.commit()


def kill_switch_on(db: DbSession) -> bool:
    return get_setting(db, "kill_switch") == "1"


def ensure_default_settings(db: DbSession) -> None:
    if settings.kill_switch_default and db.get(Setting, "kill_switch") is None:
        db.add(Setting(key="kill_switch", value="1"))
    if settings.auto_publish_default and db.get(Setting, "auto_publish") is None:
        db.add(Setting(key="auto_publish", value="1"))
    for k, v in _SETTING_DEFAULTS.items():
        if db.get(Setting, k) is None:
            db.add(Setting(key=k, value=v))
    db.commit()


# ---------------------------------------------------------------------------
# Idempotency
# ---------------------------------------------------------------------------


def idempotency_key(user_id: int, reel_id: int) -> str:
    """Stable per (user, reel): retries reuse the same attempt row."""
    import hashlib

    return hashlib.sha256(f"publish:{user_id}:{reel_id}".encode()).hexdigest()[:64]


def _log_step(attempt: PublishAttempt, step: str, detail: str = "") -> None:
    log_list = list(attempt.step_log or [])
    log_list.append(
        {
            "step": step,
            "detail": detail[:500],
            "at": utcnow().isoformat(timespec="seconds"),
        }
    )
    attempt.step_log = log_list
    attempt.updated_at = utcnow()


# ---------------------------------------------------------------------------
# URL guard
# ---------------------------------------------------------------------------


def assert_public_video_url(url: str) -> None:
    parsed = urlparse(url)
    if parsed.scheme != "https":
        raise PublishBlocked(
            f"Video URL must use HTTPS (got '{parsed.scheme or 'none'}'). "
            "Set PUBLIC_BASE_URL to a public HTTPS origin or use STORAGE_BACKEND=s3."
        )
    host = (parsed.hostname or "").lower()
    blocked = {
        "localhost", "127.0.0.1", "0.0.0.0", "::1",
        "localhost.localdomain",
    }
    if host in blocked or host.endswith(".local") or host.endswith(".internal"):
        raise PublishBlocked(
            f"Video URL host '{host}' is not publicly reachable. Meta's servers "
            "cannot fetch localhost URLs — configure PUBLIC_BASE_URL (https) or "
            "STORAGE_BACKEND=s3 with a presigned URL."
        )


# ---------------------------------------------------------------------------
# Token access (decrypt + refresh)
# ---------------------------------------------------------------------------


def _get_connection(db: DbSession, user_id: int) -> InstagramConnection | None:
    return (
        db.query(InstagramConnection)
        .filter(InstagramConnection.user_id == user_id)
        .first()
    )


def _decrypted_token(conn: InstagramConnection) -> str:
    return decrypt(conn.access_token_enc)


def maybe_refresh_token(db: DbSession, conn: InstagramConnection,
                        client: MetaClient | None = None) -> bool:
    """Refresh the long-lived token if it expires within 7 days."""
    if conn.token_expires_at is None:
        return False
    threshold = utcnow() + dt.timedelta(days=7)
    if conn.token_expires_at > threshold:
        return False
    client = client or get_meta_client()
    try:
        data = client.refresh_long_lived(_decrypted_token(conn))
    except MetaAPIError as exc:
        log.warning("Token refresh failed for user %s: %s", conn.user_id, exc)
        return False
    token = data.get("access_token")
    if not token:
        return False
    from app.services.crypto import encrypt

    conn.access_token_enc = encrypt(token)
    if data.get("expires_in"):
        conn.token_expires_at = utcnow() + dt.timedelta(seconds=int(data["expires_in"]))
    conn.updated_at = utcnow()
    db.commit()
    log.info("Refreshed long-lived token for user %s", conn.user_id)
    return True


# ---------------------------------------------------------------------------
# The publish flow
# ---------------------------------------------------------------------------


def publish_reel(
    db: DbSession,
    user: User,
    reel_id: int,
    *,
    initiated_by: str = "manual",   # manual | auto
    client_factory: Callable[[str], MetaClient] | None = None,
    sleep: Callable[[float], None] = time.sleep,
    poll_timeout: float = POLL_TIMEOUT_SECONDS,
    poll_interval: float = POLL_INTERVAL_SECONDS,
) -> dict[str, Any]:
    """Run the full publish flow for a reel. Returns a status dict.

    Safe to call multiple times: idempotency guarantees one published post.
    """
    factory = client_factory or (lambda tok: get_meta_client(tok))

    reel = db.query(Reel).filter(Reel.id == reel_id, Reel.user_id == user.id).first()
    if reel is None:
        raise PublishBlocked("Reel not found or not owned by this user")

    key = idempotency_key(user.id, reel.id)
    attempt = db.query(PublishAttempt).filter(PublishAttempt.idempotency_key == key).first()

    # --- Idempotent short-circuit ---------------------------------------
    if attempt is not None and attempt.status == "published":
        return {
            "status": "published",
            "idempotent": True,
            "ig_media_id": attempt.ig_media_id,
            "attempt_id": attempt.id,
            "message": "Already published — no duplicate post created.",
        }

    if attempt is None:
        attempt = PublishAttempt(
            reel_id=reel.id, user_id=user.id, idempotency_key=key, status="pending",
            step_log=[],
        )
        db.add(attempt)
        db.commit()

    def _fail(message: str, *, status: str = "failed",
              attempt_status: str | None = None) -> dict[str, Any]:
        """Record the failure and return the reel to 'ready' so the user can
        fix the problem and retry (publishing is always manual)."""
        attempt.status = attempt_status or status
        attempt.error = message[:2000]
        _log_step(attempt, "failed", message)
        if reel.status in ("publishing", "ready") or status == "failed":
            if reel.status != "published":
                reel.status = "ready"
        db.commit()
        return {"status": status, "attempt_id": attempt.id, "message": message}

    # --- Kill switch (BEFORE any Meta call) ------------------------------
    if kill_switch_on(db):
        attempt.status = "blocked_kill_switch"
        _log_step(attempt, "blocked", "Global kill switch is ON — publish aborted.")
        if reel.status != "published":
            reel.status = "ready"  # undo the optimistic 'publishing' set by the route
        db.commit()
        return {"status": "blocked_kill_switch", "attempt_id": attempt.id,
                "message": "Publishing is disabled by the global kill switch."}

    if reel.status == "published" and reel.ig_media_id:
        attempt.status = "published"
        attempt.ig_media_id = reel.ig_media_id
        _log_step(attempt, "idempotent", "Reel already marked published.")
        db.commit()
        return {"status": "published", "idempotent": True,
                "ig_media_id": reel.ig_media_id, "attempt_id": attempt.id,
                "message": "Already published — no duplicate post created."}

    # --- Connection & token ---------------------------------------------
    conn = _get_connection(db, user.id)
    if conn is None:
        return _fail("Connect your Instagram account first.")

    token = _decrypted_token(conn)
    client = factory(token)
    maybe_refresh_token(db, conn, client=get_meta_client())
    token = _decrypted_token(conn)  # re-read after possible refresh
    client = factory(token)

    # --- Video URL --------------------------------------------------------
    if not reel.video_path:
        return _fail("Reel has no rendered video.")

    video_url = get_storage().public_url(reel.video_path)
    try:
        assert_public_video_url(video_url)
    except PublishBlocked as exc:
        return _fail(str(exc))

    # --- Step 1: create media container ----------------------------------
    if not attempt.container_id:
        attempt.status = "creating_container"
        _log_step(attempt, "create_container", f"video_url host={urlparse(video_url).netloc}")
        db.commit()
        try:
            result = client.create_reel_container(
                conn.ig_user_id,
                video_url=video_url,
                caption=(reel.caption or "")[:2200],
            )
        except MetaAPIError as exc:
            return _fail(f"Container creation failed: {exc}")
        attempt.container_id = result.get("id")
        attempt.status = "container_created"
        _log_step(attempt, "container_created", f"container_id={attempt.container_id}")
        db.commit()
    else:
        _log_step(attempt, "resume", f"resuming with container {attempt.container_id}")
        db.commit()

    # --- Step 2: poll until FINISHED -------------------------------------
    attempt.status = "polling"
    db.commit()
    deadline = time.monotonic() + poll_timeout
    status_code = "IN_PROGRESS"
    while True:
        try:
            status = client.get_container_status(attempt.container_id, token)
        except MetaAPIError as exc:
            # Container gone/expired → clear so a retry recreates it.
            attempt.container_id = None
            db.commit()
            return _fail(f"Status check failed: {exc}")
        status_code = (status.get("status_code") or "IN_PROGRESS").upper()
        _log_step(attempt, "poll", f"status_code={status_code} {status.get('status') or ''}")
        db.commit()
        if status_code == "FINISHED":
            break
        if status_code in ("ERROR", "EXPIRED"):
            detail = status.get("status") or status_code
            attempt.container_id = None  # next retry creates a fresh container
            db.commit()
            return _fail(f"Container {status_code}: {detail}")
        if time.monotonic() > deadline:
            return _fail(f"Timed out after {poll_timeout:.0f}s waiting for FINISHED")
        sleep(poll_interval)

    # --- Step 3: publish --------------------------------------------------
    attempt.status = "publishing"
    _log_step(attempt, "publish", f"creation_id={attempt.container_id}")
    db.commit()
    try:
        pub = client.publish_container(conn.ig_user_id, attempt.container_id, token)
    except MetaAPIError as exc:
        # Keep container_id: publish errors are often transient; retry reuses it
        # while it is still FINISHED (containers expire after 24h).
        db.commit()
        return _fail(f"Publish failed: {exc}")

    media_id = pub.get("id")
    attempt.status = "published"
    attempt.ig_media_id = media_id
    _log_step(attempt, "published", f"ig_media_id={media_id}")
    reel.status = "published"
    reel.ig_media_id = media_id
    reel.published_at = utcnow()
    reel.error = None
    db.commit()
    log.info("Published reel %s → ig_media_id=%s (attempt %s, by=%s)",
             reel.id, media_id, attempt.id, initiated_by)
    return {"status": "published", "ig_media_id": media_id, "attempt_id": attempt.id,
            "idempotent": False, "message": "Published to Instagram."}
