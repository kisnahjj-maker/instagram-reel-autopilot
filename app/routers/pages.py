"""Server-rendered pages: login, dashboard, draft detail, history, analytics."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse

from app.deps import require_user
from app.models import Brief, InsightSnapshot, PublishAttempt, Reel, utcnow
from app.services.publisher import idempotency_key
from app.templating import render as render_page

router = APIRouter(tags=["pages"])


@router.get("/")
def home(request: Request):
    from app.deps import current_user
    from app.db import SessionLocal

    db = SessionLocal()
    try:
        user, _, _ = current_user(request, db)
    finally:
        db.close()
    return RedirectResponse("/dashboard" if user else "/auth/login", status_code=303)


@router.get("/healthz")
def healthz():
    # Deliberate public exception: returns no data, used for uptime probes.
    return {"status": "ok"}


@router.get("/dashboard")
def dashboard(request: Request, ctx=Depends(require_user)):
    user, _, db = ctx
    briefs = (
        db.query(Brief)
        .filter(Brief.user_id == user.id, Brief.status == "active")
        .order_by(Brief.created_at.desc())
        .all()
    )
    reels = (
        db.query(Reel)
        .filter(Reel.user_id == user.id)
        .order_by(Reel.created_at.desc())
        .limit(50)
        .all()
    )
    stats = {
        "drafts": sum(1 for r in reels if r.status in ("ready", "rendering", "failed")),
        "published": sum(1 for r in reels if r.status == "published"),
        "rendering": sum(1 for r in reels if r.status == "rendering"),
    }
    return render_page(
        request, "dashboard.html", briefs=briefs, reels=reels, stats=stats
    )


@router.get("/reels/{reel_id}")
def reel_detail(request: Request, reel_id: int, ctx=Depends(require_user)):
    user, _, db = ctx
    reel = db.query(Reel).filter(Reel.id == reel_id, Reel.user_id == user.id).first()
    if reel is None:
        return RedirectResponse("/dashboard?err=reel-not-found", status_code=303)
    brief = db.get(Brief, reel.brief_id)
    attempt = (
        db.query(PublishAttempt)
        .filter(PublishAttempt.idempotency_key == idempotency_key(user.id, reel.id))
        .first()
    )
    snapshots = (
        db.query(InsightSnapshot)
        .filter(InsightSnapshot.reel_id == reel.id)
        .order_by(InsightSnapshot.fetched_at.desc())
        .limit(1)
        .all()
    )
    video_url = None
    thumb_url = None
    if reel.video_path:
        from app.services.storage import get_storage

        storage = get_storage()
        video_url = storage.public_url(reel.video_path)
        thumb_rel = reel.video_path.replace(".mp4", "_thumb.jpg")
        if storage.exists(thumb_rel):
            thumb_url = storage.public_url(thumb_rel)
    return render_page(
        request,
        "draft_detail.html",
        reel=reel,
        brief=brief,
        attempt=attempt,
        snapshot=snapshots[0] if snapshots else None,
        video_url=video_url,
        thumb_url=thumb_url,
    )


@router.get("/history")
def history(request: Request, ctx=Depends(require_user)):
    user, _, db = ctx
    reels = (
        db.query(Reel)
        .filter(Reel.user_id == user.id)
        .order_by(Reel.created_at.desc())
        .limit(200)
        .all()
    )
    attempts_by_reel: dict[int, PublishAttempt] = {}
    for a in (
        db.query(PublishAttempt)
        .filter(PublishAttempt.user_id == user.id)
        .order_by(PublishAttempt.created_at.desc())
        .limit(200)
        .all()
    ):
        attempts_by_reel.setdefault(a.reel_id, a)
    return render_page(
        request, "history.html", reels=reels, attempts=attempts_by_reel
    )


@router.get("/analytics")
def analytics(request: Request, ctx=Depends(require_user)):
    user, _, db = ctx
    reels = (
        db.query(Reel)
        .filter(Reel.user_id == user.id, Reel.ig_media_id.isnot(None))
        .order_by(Reel.published_at.desc())
        .limit(30)
        .all()
    )
    rows = []
    for reel in reels:
        snap = (
            db.query(InsightSnapshot)
            .filter(InsightSnapshot.reel_id == reel.id)
            .order_by(InsightSnapshot.fetched_at.desc())
            .first()
        )
        rows.append((reel, snap))

    # Server-rendered SVG bar chart of reach (no external JS/CDN).
    chart_svg = _reach_chart(rows)
    totals = {
        "reach": sum((s.reach or 0) for _, s in rows if s),
        "likes": sum((s.likes or 0) for _, s in rows if s),
        "comments": sum((s.comments or 0) for _, s in rows if s),
        "saves": sum((s.saves or 0) for _, s in rows if s),
        "shares": sum((s.shares or 0) for _, s in rows if s),
    }
    return render_page(
        request, "analytics.html", rows=rows, chart_svg=chart_svg, totals=totals
    )


def _reach_chart(rows: list[tuple[Reel, InsightSnapshot | None]]) -> str:
    data = [
        (r.title[:18], (s.reach or 0) if s else 0)
        for r, s in reversed(rows)
        if s is not None and (s.reach or 0) > 0
    ]
    if not data:
        return '<p class="muted">No insight data yet — publish a Reel, then hit “Refresh insights”.</p>'
    width, height = 720, 260
    pad = 30
    max_v = max(v for _, v in data) or 1
    n = len(data)
    bw = max(20, min(60, (width - 2 * pad) // max(n, 1) - 8))
    bars = []
    for i, (label, val) in enumerate(data):
        x = pad + i * ((width - 2 * pad) // n)
        h = int((height - 2 * pad) * (val / max_v))
        y = height - pad - h
        bars.append(
            f'<rect x="{x}" y="{y}" width="{bw}" height="{h}" fill="#7c4dff" rx="3"/>'
            f'<text x="{x + bw // 2}" y="{y - 6}" text-anchor="middle" '
            f'font-size="12" fill="#c5cae9">{val}</text>'
            f'<text x="{x + bw // 2}" y="{height - pad + 16}" text-anchor="middle" '
            f'font-size="11" fill="#9fa8da">{label}</text>'
        )
    return (
        f'<svg viewBox="0 0 {width} {height + 20}" width="100%" '
        f'style="max-width:{width}px" xmlns="http://www.w3.org/2000/svg">'
        f'<line x1="{pad}" y1="{height - pad}" x2="{width - pad}" '
        f'y2="{height - pad}" stroke="#3949ab"/>{"".join(bars)}</svg>'
    )
