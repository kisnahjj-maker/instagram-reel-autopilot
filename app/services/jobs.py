"""Background jobs (FastAPI BackgroundTasks runner).

Each job owns its own DB session so it can outlive the request.
TODO(prod): swap to RQ/Celery + Redis when running multiple workers.
"""
from __future__ import annotations

import logging
import uuid

from app.db import SessionLocal
from app.models import Brief, Job, Reel, User, utcnow
from app.services import captions as caption_svc
from app.services.publisher import get_setting, kill_switch_on, publish_reel
from app.services.render import cleanup, render_reel
from app.services.storage import get_storage

log = logging.getLogger("jobs")


def _set_job(db, job_id: int | None, status: str, error: str | None = None) -> None:
    if job_id is None:
        return
    job = db.get(Job, job_id)
    if job:
        job.status = status
        job.error = error
        job.updated_at = utcnow()
        db.commit()


def enqueue_job(db, *, user_id: int, kind: str, target_id: int | None) -> int:
    job = Job(user_id=user_id, kind=kind, target_id=target_id, status="queued")
    db.add(job)
    db.commit()
    return job.id


# ---------------------------------------------------------------------------
# Render
# ---------------------------------------------------------------------------


def run_render_job(job_id: int, reel_id: int) -> None:
    db = SessionLocal()
    try:
        _set_job(db, job_id, "running")
        reel = db.get(Reel, reel_id)
        if reel is None:
            raise RuntimeError(f"Reel {reel_id} vanished")
        brief = db.get(Brief, reel.brief_id)
        if brief is None:
            raise RuntimeError("Brief missing for reel")
        user = db.get(User, reel.user_id)

        storage = get_storage()
        image_src = None
        if brief.image_path:
            import tempfile
            from pathlib import Path

            tmpdir = Path(tempfile.mkdtemp(prefix="img_"))
            try:
                image_src = storage.download(brief.image_path, tmpdir / "src.img")
            except FileNotFoundError:
                log.warning("brief image missing: %s", brief.image_path)
                cleanup(tmpdir)
                image_src = None

        try:
            result = render_reel(brief, image_src)
        finally:
            if image_src is not None:
                cleanup(image_src.parent)

        stem = uuid.uuid4().hex
        video_rel = f"reels/{user.id}/{stem}.mp4"
        storage.put_file(video_rel, result.video_path)
        thumb_rel = None
        if result.thumb_path:
            thumb_rel = f"reels/{user.id}/{stem}_thumb.jpg"
            storage.put_file(thumb_rel, result.thumb_path)

        # Caption + hashtags (deterministic, editable later)
        caption, hashtags = caption_svc.generate_caption(brief)

        reel.video_path = video_rel
        reel.caption = caption
        reel.hashtags = hashtags
        reel.status = "ready"
        reel.duration_seconds = int(round(result.duration))
        reel.resolution = f"{result.width}x{result.height}"
        reel.error = None
        db.commit()

        _set_job(db, job_id, "done")
        log.info("Render done reel=%s → %s", reel.id, video_rel)

        # Auto-publish ONLY when every gate is open: setting on, kill switch
        # off, and the user explicitly pre-approved this brief. Otherwise the
        # draft waits for the manual "Approve and Publish" button.
        if (
            get_setting(db, "auto_publish") == "1"
            and not kill_switch_on(db)
            and brief.pre_approved
        ):
            try:
                publish_reel(db, user, reel.id, initiated_by="auto")
            except Exception as exc:
                log.warning("auto-publish failed reel=%s: %s", reel.id, exc)
    except Exception as exc:
        log.exception("Render job %s failed", job_id)
        db.rollback()
        reel = db.get(Reel, reel_id)
        if reel:
            reel.status = "failed"
            reel.error = str(exc)[:2000]
            db.commit()
        _set_job(db, job_id, "failed", str(exc)[:2000])
    finally:
        db.close()


# ---------------------------------------------------------------------------
# Publish
# ---------------------------------------------------------------------------


def run_publish_job(job_id: int, reel_id: int, user_id: int) -> None:
    db = SessionLocal()
    try:
        _set_job(db, job_id, "running")
        user = db.get(User, user_id)
        if user is None:
            raise RuntimeError("User missing")
        result = publish_reel(db, user, reel_id, initiated_by="manual")
        if result.get("status") == "published":
            _set_job(db, job_id, "done")
        else:
            _set_job(db, job_id, "failed", result.get("message", "publish failed"))
    except Exception as exc:
        log.exception("Publish job %s failed", job_id)
        db.rollback()
        _set_job(db, job_id, "failed", str(exc)[:2000])
    finally:
        db.close()


# ---------------------------------------------------------------------------
# Insights
# ---------------------------------------------------------------------------


def run_insights_job(job_id: int, user_id: int) -> None:
    db = SessionLocal()
    try:
        _set_job(db, job_id, "running")
        from app.services.insights import refresh_all_for_user

        user = db.get(User, user_id)
        if user is None:
            raise RuntimeError("User missing")
        n = refresh_all_for_user(db, user)
        _set_job(db, job_id, "done", None if n else "No published reels with insights yet")
    except Exception as exc:
        log.exception("Insights job %s failed", job_id)
        db.rollback()
        _set_job(db, job_id, "failed", str(exc)[:2000])
    finally:
        db.close()
