"""Drafts dashboard: caption editing, approve & publish, kill switch, status."""
from __future__ import annotations

from fastapi import APIRouter, BackgroundTasks, Depends, Form, Request
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session as DbSession

from app.config import settings
from app.db import get_db
from app.deps import require_user
from app.models import PublishAttempt, Reel, User, UserSession, utcnow
from app.rate_limit import limiter
from app.services.jobs import enqueue_job, run_insights_job, run_publish_job, run_render_job
from app.services.publisher import kill_switch_on, idempotency_key
from app.services.validators import sanitize_multiline, sanitize_text
from app.templating import render as render_page

router = APIRouter(tags=["drafts"])


def _redirect(url: str) -> RedirectResponse:
    return RedirectResponse(url, status_code=303)


def _get_reel(db: DbSession, user: User, reel_id: int) -> Reel | None:
    return db.query(Reel).filter(Reel.id == reel_id, Reel.user_id == user.id).first()


@router.post("/reels/{reel_id}/caption")
def update_caption(
    request: Request,
    reel_id: int,
    caption: str = Form(""),
    ctx=Depends(require_user),
):
    user, _, db = ctx
    reel = _get_reel(db, user, reel_id)
    if reel is None:
        return _redirect("/dashboard?err=reel-not-found")
    text = sanitize_multiline(caption, 2200)  # IG hard limit
    # Split trailing hashtag block if present so hashtags stay editable.
    reel.caption = text
    reel.updated_at = utcnow()
    db.commit()
    return _redirect(f"/reels/{reel.id}?saved=1")


@router.post("/reels/{reel_id}/approve")
def approve_and_publish(
    request: Request,
    reel_id: int,
    background: BackgroundTasks,
    ctx=Depends(require_user),
):
    """The ONLY way a post goes out: explicit human approval per reel."""
    user, _, db = ctx
    reel = _get_reel(db, user, reel_id)
    if reel is None:
        return _redirect("/dashboard?err=reel-not-found")
    if reel.status == "published":
        return _redirect(f"/reels/{reel.id}?ok=already-published")

    # Recover from a stale 'publishing' state (e.g. process died mid-publish).
    if reel.status == "publishing":
        import datetime as dt

        from app.models import utcnow

        attempt = (
            db.query(PublishAttempt)
            .filter(PublishAttempt.idempotency_key == idempotency_key(user.id, reel.id))
            .first()
        )
        active_states = ("pending", "creating_container", "container_created",
                         "polling", "publishing")
        fresh = (
            attempt is not None
            and attempt.status in active_states
            and (utcnow() - attempt.updated_at) < dt.timedelta(minutes=3)
        )
        if fresh:
            return _redirect(f"/reels/{reel.id}?err=publishing-in-progress")
        reel.status = "ready"  # stale → safe to retry (idempotency protects)
        db.commit()

    if reel.status != "ready" or not reel.video_path:
        return _redirect(f"/reels/{reel.id}?err=not-ready")
    if kill_switch_on(db):
        return _redirect(f"/reels/{reel.id}?err=kill-switch-on")
    if not limiter.allow(f"publish:{user.id}", settings.rate_limit_publish_per_min):
        return _redirect(f"/reels/{reel.id}?err=publish-rate-limited")

    reel.status = "publishing"
    db.commit()
    job_id = enqueue_job(db, user_id=user.id, kind="publish", target_id=reel.id)
    background.add_task(run_publish_job, job_id, reel.id, user.id)
    return _redirect(f"/reels/{reel.id}?started=publish")


@router.post("/reels/{reel_id}/retry-render")
def retry_render(
    request: Request,
    reel_id: int,
    background: BackgroundTasks,
    ctx=Depends(require_user),
):
    user, _, db = ctx
    reel = _get_reel(db, user, reel_id)
    if reel is None:
        return _redirect("/dashboard?err=reel-not-found")
    if reel.status == "published":
        return _redirect(f"/reels/{reel.id}?err=already-published")
    if not limiter.allow(f"render:{user.id}", settings.rate_limit_render_per_min):
        return _redirect("/dashboard?err=render-rate-limited")
    reel.status = "rendering"
    reel.error = None
    reel.video_path = None
    db.commit()
    job_id = enqueue_job(db, user_id=user.id, kind="render", target_id=reel.id)
    background.add_task(run_render_job, job_id, reel.id)
    return _redirect(f"/reels/{reel.id}?started=render")


@router.post("/reels/{reel_id}/delete")
def delete_draft(
    request: Request,
    reel_id: int,
    ctx=Depends(require_user),
):
    user, _, db = ctx
    reel = _get_reel(db, user, reel_id)
    if reel is None:
        return _redirect("/dashboard?err=reel-not-found")
    if reel.status == "published":
        return _redirect(f"/reels/{reel.id}?err=cannot-delete-published")
    db.delete(reel)
    db.commit()
    return _redirect("/dashboard?ok=draft-deleted")


@router.get("/reels/{reel_id}/status")
def reel_status_fragment(
    request: Request,
    reel_id: int,
    ctx=Depends(require_user),
):
    """HTMX poll target while rendering/publishing."""
    user, _, db = ctx
    reel = _get_reel(db, user, reel_id)
    if reel is None:
        return render_page(request, "_reel_status.html", status_code=404, reel=None)
    attempt = (
        db.query(PublishAttempt)
        .filter(PublishAttempt.idempotency_key == idempotency_key(user.id, reel.id))
        .first()
    )
    video_url = None
    if reel.video_path:
        from app.services.storage import get_storage

        video_url = get_storage().public_url(reel.video_path)
    return render_page(
        request, "_reel_status.html", reel=reel, attempt=attempt, video_url=video_url
    )


# ---------------------------------------------------------------------------
# Global switches
# ---------------------------------------------------------------------------


@router.post("/settings/kill-switch")
def set_kill_switch(
    request: Request,
    value: str = Form(...),
    ctx=Depends(require_user),
):
    _, _, db = ctx
    from app.services.publisher import set_setting

    set_setting(db, "kill_switch", "1" if value == "on" else "0")
    return _redirect(
        "/dashboard?ok=kill-switch-on" if value == "on" else "/dashboard?ok=kill-switch-off"
    )


@router.post("/settings/auto-publish")
def set_auto_publish(
    request: Request,
    value: str = Form(...),
    ctx=Depends(require_user),
):
    _, _, db = ctx
    from app.services.publisher import set_setting

    set_setting(db, "auto_publish", "1" if value == "on" else "0")
    return _redirect(
        "/dashboard?ok=auto-on" if value == "on" else "/dashboard?ok=auto-off"
    )


@router.post("/analytics/refresh")
def refresh_analytics(
    request: Request,
    background: BackgroundTasks,
    ctx=Depends(require_user),
):
    user, _, db = ctx
    job_id = enqueue_job(db, user_id=user.id, kind="insights", target_id=None)
    background.add_task(run_insights_job, job_id, user.id)
    return _redirect("/analytics?started=1")
