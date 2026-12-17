"""Briefs CRUD + image upload + render trigger."""
from __future__ import annotations

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session as DbSession

from app.config import settings
from app.db import get_db
from app.deps import require_user
from app.models import Brief, Reel, User, UserSession, utcnow
from app.rate_limit import limiter
from app.services import captions as caption_svc
from app.services.jobs import enqueue_job, run_render_job
from app.services.storage import get_storage
from app.services.validators import (
    ValidationError,
    clamp_duration,
    sanitize_multiline,
    sanitize_text,
    validate_image_upload,
    validate_template,
)
from app.templating import render as render_page

router = APIRouter(prefix="/briefs", tags=["briefs"])


def _redirect(url: str) -> RedirectResponse:
    return RedirectResponse(url, status_code=303)


def _err(request: Request, msg: str, status: int = 400):
    # Re-render the brief form with the error.
    return render_page(request, "brief_form.html", status_code=status, error=msg)


@router.get("/new")
def new_brief(
    request: Request,
    ctx=Depends(require_user),
):
    return render_page(request, "brief_form.html")


@router.post("")
async def create_brief(
    request: Request,
    title: str = Form(...),
    description: str = Form(""),
    price: str = Form(""),
    cta: str = Form(""),
    template: str = Form("bold"),
    duration_seconds: int = Form(20),
    music: str = Form("0"),
    pre_approved: str = Form("0"),
    image: UploadFile | None = File(None),
    ctx=Depends(require_user),
):
    user, _, db = ctx
    try:
        title_v = sanitize_text(title, 200)
        if len(title_v) < 3:
            raise ValidationError("Title must be at least 3 characters.")
        desc_v = sanitize_multiline(description, 2000)
        price_v = sanitize_text(price, 60)
        cta_v = sanitize_text(cta, 120)
        template_v = validate_template(template)
        dur_v = clamp_duration(duration_seconds)
    except ValidationError as exc:
        return _err(request, str(exc))

    image_path: str | None = None
    if image is not None and image.filename:
        try:
            validated = await validate_image_upload(image)
        except ValidationError as exc:
            return _err(request, str(exc))
        rel = f"briefs/{user.id}/{validated.filename}"
        get_storage().put(rel, validated.data)
        image_path = rel

    brief = Brief(
        user_id=user.id,
        title=title_v,
        description=desc_v,
        price=price_v or None,
        cta=cta_v or None,
        image_path=image_path,
        template=template_v,
        duration_seconds=dur_v,
        music=music == "1",
        pre_approved=pre_approved == "1",
    )
    db.add(brief)
    db.commit()
    return _redirect(f"/briefs/{brief.id}?created=1")


@router.get("/{brief_id}")
def edit_brief(
    request: Request,
    brief_id: int,
    ctx=Depends(require_user),
):
    user, _, db = ctx
    brief = (
        db.query(Brief).filter(Brief.id == brief_id, Brief.user_id == user.id).first()
    )
    if brief is None:
        return _redirect("/dashboard?err=brief-not-found")
    return render_page(request, "brief_form.html", brief=brief)


@router.post("/{brief_id}")
async def update_brief(
    request: Request,
    brief_id: int,
    title: str = Form(...),
    description: str = Form(""),
    price: str = Form(""),
    cta: str = Form(""),
    template: str = Form("bold"),
    duration_seconds: int = Form(20),
    music: str = Form("0"),
    pre_approved: str = Form("0"),
    image: UploadFile | None = File(None),
    ctx=Depends(require_user),
):
    user, _, db = ctx
    brief = (
        db.query(Brief).filter(Brief.id == brief_id, Brief.user_id == user.id).first()
    )
    if brief is None:
        return _redirect("/dashboard?err=brief-not-found")
    try:
        title_v = sanitize_text(title, 200)
        if len(title_v) < 3:
            raise ValidationError("Title must be at least 3 characters.")
        brief.title = title_v
        brief.description = sanitize_multiline(description, 2000)
        brief.price = sanitize_text(price, 60) or None
        brief.cta = sanitize_text(cta, 120) or None
        brief.template = validate_template(template)
        brief.duration_seconds = clamp_duration(duration_seconds)
        brief.music = music == "1"
        brief.pre_approved = pre_approved == "1"
        brief.updated_at = utcnow()
    except ValidationError as exc:
        return render_page(request, "brief_form.html", status_code=400,
                           error=str(exc), brief=brief)

    if image is not None and image.filename:
        try:
            validated = await validate_image_upload(image)
        except ValidationError as exc:
            return render_page(request, "brief_form.html", status_code=400,
                               error=str(exc), brief=brief)
        rel = f"briefs/{user.id}/{validated.filename}"
        get_storage().put(rel, validated.data)
        brief.image_path = rel

    db.commit()
    return _redirect(f"/briefs/{brief.id}?saved=1")


@router.post("/{brief_id}/archive")
def archive_brief(
    request: Request,
    brief_id: int,
    ctx=Depends(require_user),
):
    user, _, db = ctx
    brief = (
        db.query(Brief).filter(Brief.id == brief_id, Brief.user_id == user.id).first()
    )
    if brief:
        brief.status = "archived"
        brief.updated_at = utcnow()
        db.commit()
    return _redirect("/dashboard?ok=brief-archived")


# ---------------------------------------------------------------------------
# Render trigger (queued via FastAPI BackgroundTasks)
# ---------------------------------------------------------------------------

from fastapi import BackgroundTasks  # noqa: E402


@router.post("/{brief_id}/render")
def start_render(
    request: Request,
    brief_id: int,
    background: BackgroundTasks,
    ctx=Depends(require_user),
):
    user, _, db = ctx
    if not limiter.allow(f"render:{user.id}", settings.rate_limit_render_per_min):
        return _redirect("/dashboard?err=render-rate-limited")
    brief = (
        db.query(Brief).filter(Brief.id == brief_id, Brief.user_id == user.id).first()
    )
    if brief is None or brief.status != "active":
        return _redirect("/dashboard?err=brief-not-found")

    reel = Reel(
        user_id=user.id,
        brief_id=brief.id,
        status="rendering",
        template=brief.template,
        duration_seconds=brief.duration_seconds,
        caption="",
        hashtags="",
    )
    db.add(reel)
    db.commit()
    job_id = enqueue_job(db, user_id=user.id, kind="render", target_id=reel.id)
    background.add_task(run_render_job, job_id, reel.id)
    return _redirect(f"/reels/{reel.id}?started=1")
