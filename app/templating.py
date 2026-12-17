"""Shared Jinja2 environment (autoescape on) + base template context + flashes."""
from __future__ import annotations

from pathlib import Path

from fastapi import Request
from fastapi.templating import Jinja2Templates

TEMPLATE_DIR = Path(__file__).parent / "templates"

templates = Jinja2Templates(directory=str(TEMPLATE_DIR))

_ERR_MESSAGES = {
    "brief-not-found": "Brief not found.",
    "reel-not-found": "Reel not found.",
    "not-ready": "This draft has no finished video yet.",
    "publishing-in-progress": "A publish attempt is already running — give it a moment.",
    "kill-switch-on": "⛔ The global kill switch is ON — publishing is blocked.",
    "publish-rate-limited": "Too many publish attempts — wait a minute.",
    "render-rate-limited": "Too many render jobs — wait a minute.",
    "already-published": "This reel is already published.",
    "cannot-delete-published": "Published reels cannot be deleted.",
    "meta-not-configured": "Meta app credentials missing (META_APP_ID / META_APP_SECRET).",
    "oauth-rate-limited": "Too many OAuth attempts — wait a minute.",
    "oauth-denied": "You denied the Facebook permissions.",
    "missing-code": "OAuth callback missing the authorization code.",
    "bad-state": "OAuth state mismatch — please retry connecting.",
    "no-pages": "No Facebook Pages found on your account.",
    "no-ig": "No Page is linked to an Instagram Professional account.",
    "meta-api": "Meta API error",
}

_OK_MESSAGES = {
    "kill-switch-on": "Kill switch ENABLED — all publishing is blocked.",
    "kill-switch-off": "Kill switch disabled — manual publishing allowed.",
    "auto-on": "Auto-publish mode ON (still requires pre-approved briefs).",
    "auto-off": "Auto-publish mode OFF (default).",
    "brief-archived": "Brief archived.",
    "draft-deleted": "Draft deleted.",
    "connected": "Instagram connected ✅",
    "disconnected": "Instagram disconnected.",
    "already-published": "Already published — nothing new was posted.",
}


def _collect_flashes(request: Request) -> list[tuple[str, str]]:
    flashes: list[tuple[str, str]] = []
    qp = request.query_params
    for raw in qp.getlist("err"):
        code, _, detail = raw.partition(":")
        base = _ERR_MESSAGES.get(code, code.replace("-", " "))
        flashes.append(("error", f"{base} {detail}".strip()))
    for raw in qp.getlist("ok"):
        flashes.append(("ok", _OK_MESSAGES.get(raw, raw.replace("-", " "))))
    if qp.get("saved"):
        flashes.append(("ok", "Saved."))
    if qp.get("created"):
        flashes.append(("ok", "Brief created — render it to make a Reel."))
    started = qp.get("started")
    if started:
        flashes.append(
            ("ok", {
                "1": "Render queued — the preview will update automatically.",
                "render": "Re-render queued.",
                "publish": "Publishing started — follow the attempt log below.",
            }.get(started, "Job started."))
        )
    return flashes


def base_context(request: Request) -> dict:
    """Context every page shares: csrf token + auth state + feature flags."""
    from app.config import settings
    from app.services.publisher import get_setting

    user = getattr(request.state, "user", None)
    db = getattr(request.state, "db", None)
    csrf = request.cookies.get("csrftoken", "")
    srow = getattr(request.state, "session", None)
    if srow is not None:
        csrf = srow.csrf_token  # session-bound token wins
    ctx = {
        "request": request,
        "app_name": settings.app_name,
        "csrf_token": csrf,
        "user": user,
        "public_base_url": settings.public_base_url.rstrip("/"),
        "env": settings.env,
        "flashes": _collect_flashes(request),
    }
    if db is not None and user is not None:
        try:
            ctx["kill_switch"] = get_setting(db, "kill_switch") == "1"
            ctx["auto_publish"] = get_setting(db, "auto_publish") == "1"
        except Exception:
            ctx["kill_switch"] = False
            ctx["auto_publish"] = False
    else:
        ctx["kill_switch"] = False
        ctx["auto_publish"] = False
    return ctx


def render(request: Request, name: str, status_code: int = 200, **kwargs):
    ctx = base_context(request)
    ctx.update(kwargs)
    return templates.TemplateResponse(request, name, ctx, status_code=status_code)
