"""Instagram Login OAuth (Facebook Login) → long-lived token → IG user.

Flow (official):
  1. GET /instagram/connect  → redirect to /dialog/oauth (state = signed uid)
  2. GET /instagram/callback → code exchange → short-lived token
  3. → long-lived token (fb_exchange_token)
  4. GET /me/accounts → page → instagram_business_account → IG profile
  5. Store Fernet-encrypted long-lived user token + expiry
"""
from __future__ import annotations

import logging
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session as DbSession
from itsdangerous import BadSignature, URLSafeTimedSerializer

from app.config import settings
from app.db import get_db
from app.deps import require_user
from app.models import InstagramConnection, User, UserSession, utcnow
from app.rate_limit import limiter
from app.services.crypto import encrypt
from app.services.meta import MetaAPIError, get_meta_client
from app.templating import render as render_page

log = logging.getLogger("instagram")
router = APIRouter(prefix="/instagram", tags=["instagram"])

_STATE_SALT = "instagram-oauth-state"


def _redirect(url: str) -> RedirectResponse:
    return RedirectResponse(url, status_code=303)


def _serializer() -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(settings.secret_key, salt=_STATE_SALT)


def _make_state(user_id: int) -> str:
    return _serializer().dumps({"uid": user_id})


def _read_state(state: str) -> int | None:
    try:
        data = _serializer().loads(state, max_age=600)
        return int(data["uid"])
    except (BadSignature, KeyError, ValueError, TypeError):
        return None


@router.get("/connect")
def connect(
    request: Request,
    ctx=Depends(require_user),
):
    user, _, _ = ctx
    if not settings.meta_app_id or not settings.meta_app_secret:
        return _redirect("/instagram?err=meta-not-configured")
    if not limiter.allow(f"oauth:{user.id}", 10):
        return _redirect("/instagram?err=oauth-rate-limited")

    params = {
        "client_id": settings.meta_app_id,
        "redirect_uri": settings.meta_redirect_uri,
        "scope": settings.meta_scopes,
        "response_type": "code",
        "state": _make_state(user.id),
    }
    return RedirectResponse(
        f"https://www.facebook.com/{settings.graph_api_version}/dialog/oauth?{urlencode(params)}",
        status_code=302,
    )


@router.get("/callback")
def callback(
    request: Request,
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
    error_reason: str | None = None,
    db: DbSession = Depends(get_db),
):
    # Callback comes back on the user's browser WITH their session cookie.
    from app.deps import current_user

    user, _, _ = current_user(request, db)
    if user is None:
        return _redirect("/auth/login?next=/instagram/connect")
    if error:
        return _redirect(f"/instagram?err=oauth-denied:{error_reason or error}")
    if not code or not state:
        return _redirect("/instagram?err=missing-code")
    uid = _read_state(state)
    if uid is None or uid != user.id:
        return _redirect("/instagram?err=bad-state")
    if not limiter.allow(f"oauth:{user.id}", 10):
        return _redirect("/instagram?err=oauth-rate-limited")

    client = get_meta_client()
    try:
        short = client.exchange_code(code, settings.meta_redirect_uri)
        long_lived = client.exchange_long_lived(short["access_token"])
        token = long_lived["access_token"]
        expires_in = int(long_lived.get("expires_in") or 0)

        pages = client.get_pages(token)
        if not pages:
            return _redirect(
                "/instagram?err=no-pages:Your Facebook account has no Pages. "
                "A Page linked to an Instagram Professional account is required."
            )
        # Pick the first page that has an IG business/creator account.
        chosen = None
        ig_info: dict = {}
        for page in pages:
            info = client.get_page_ig_user(page["id"], page["access_token"])
            acct = (info.get("instagram_business_account") or {})
            if acct.get("id"):
                chosen = (page, acct)
                break
        if chosen is None:
            return _redirect(
                "/instagram?err=no-ig:None of your Pages is linked to an "
                "Instagram Professional (Business/Creator) account."
            )
        page, acct = chosen
        ig_id = acct["id"]
        profile = client.get_ig_profile(ig_id, token)
    except MetaAPIError as exc:
        log.warning("OAuth failed for user %s: %s", user.id, exc)
        return _redirect(f"/instagram?err=meta-api:{str(exc)[:160]}")

    conn = db.query(InstagramConnection).filter(
        InstagramConnection.user_id == user.id
    ).first()
    expires_at = (utcnow() + __import__("datetime").timedelta(seconds=expires_in)) if expires_in else None
    if conn is None:
        conn = InstagramConnection(user_id=user.id)
        db.add(conn)
    conn.fb_user_id = str(user.id)
    conn.page_id = page["id"]
    conn.page_name = page.get("name")
    conn.ig_user_id = ig_id
    conn.ig_username = profile.get("username") or acct.get("username")
    conn.account_type = profile.get("account_type")
    conn.access_token_enc = encrypt(token)
    conn.token_expires_at = expires_at
    conn.scopes = long_lived.get("scopes") or settings.meta_scopes
    conn.updated_at = utcnow()
    db.commit()

    log.info("Connected IG @%s for user %s", conn.ig_username, user.id)
    return _redirect("/instagram?ok=connected")


@router.post("/disconnect")
def disconnect(
    request: Request,
    ctx=Depends(require_user),
):
    user, _, db = ctx
    conn = db.query(InstagramConnection).filter(
        InstagramConnection.user_id == user.id
    ).first()
    if conn:
        db.delete(conn)
        db.commit()
    return _redirect("/instagram?ok=disconnected")


@router.get("")
def instagram_page(
    request: Request,
    ctx=Depends(require_user),
):
    user, _, db = ctx
    conn = db.query(InstagramConnection).filter(
        InstagramConnection.user_id == user.id
    ).first()
    return render_page(request, "instagram.html", conn=conn)
