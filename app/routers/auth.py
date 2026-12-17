"""Auth: signup, login, logout. Session cookie is httpOnly + SameSite=Lax."""
from __future__ import annotations

import re

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import Session as DbSession

from app.config import settings
from app.db import get_db
from app.models import User
from app.rate_limit import limiter
from app.security import create_session, destroy_session, hash_password, verify_password
from app.templating import render

router = APIRouter(prefix="/auth", tags=["auth"])

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def _set_session_cookie(resp: RedirectResponse, raw: str) -> None:
    resp.set_cookie(
        key=settings.session_cookie_name,
        value=raw,
        max_age=settings.session_ttl_hours * 3600,
        httponly=True,
        samesite=settings.cookie_samesite,
        secure=settings.cookie_secure,
        path="/",
    )


def _wants_hx(request: Request) -> bool:
    return request.headers.get("HX-Request") == "true"


def _error_response(request: Request, template: str, message: str, status: int = 400):
    return render(request, template, status_code=status, error=message)


@router.get("/login")
def login_page(request: Request):
    return render(request, "login.html")


@router.get("/signup")
def signup_page(request: Request):
    return render(request, "signup.html")


@router.post("/signup")
async def signup(
    request: Request,
    email: str = Form(...),
    password: str = Form(...),
    csrf_token: str = Form(""),
    db: DbSession = Depends(get_db),
):
    email = (email or "").strip().lower()
    if not _EMAIL_RE.match(email) or len(email) > 255:
        return _error_response(request, "signup.html", "Enter a valid email address.")
    if len(password) < 8:
        return _error_response(request, "signup.html", "Password must be at least 8 characters.")
    if not limiter.allow(f"auth:{_client_ip(request)}", settings.rate_limit_auth_per_min):
        return _error_response(request, "signup.html", "Too many attempts. Try again in a minute.", 429)

    if db.execute(select(User).where(User.email == email)).scalars().first():
        return _error_response(request, "signup.html", "That email is already registered.")

    try:
        pw_hash = hash_password(password)
    except ValueError as exc:
        return _error_response(request, "signup.html", str(exc))

    user = User(email=email, password_hash=pw_hash)
    db.add(user)
    db.commit()

    raw, _ = create_session(
        db, user, ip=_client_ip(request), user_agent=request.headers.get("user-agent")
    )
    resp = RedirectResponse("/dashboard", status_code=303)
    _set_session_cookie(resp, raw)
    # Rotate CSRF cookie to a session-bound token.
    resp.set_cookie(
        "csrftoken",
        _session_csrf(db, raw),
        httponly=False,
        samesite=settings.cookie_samesite,
        secure=settings.cookie_secure,
        path="/",
    )
    return resp


def _session_csrf(db: DbSession, raw_token: str) -> str:
    from app.security import get_session

    srow = get_session(db, raw_token)
    return srow.csrf_token if srow else ""


@router.post("/login")
async def login(
    request: Request,
    email: str = Form(...),
    password: str = Form(...),
    csrf_token: str = Form(""),
    db: DbSession = Depends(get_db),
):
    email = (email or "").strip().lower()
    ip = _client_ip(request)
    if not limiter.allow(f"auth:{ip}", settings.rate_limit_auth_per_min) or not limiter.allow(
        f"login:{email}", settings.rate_limit_auth_per_min
    ):
        return _error_response(
            request, "login.html", "Too many login attempts. Wait a minute and try again.", 429
        )

    user = db.execute(select(User).where(User.email == email)).scalars().first()
    # Constant-ish behavior on unknown users.
    if user is None or not verify_password(password, user.password_hash) or not user.is_active:
        return _error_response(request, "login.html", "Invalid email or password.", 401)

    raw, _ = create_session(db, user, ip=ip, user_agent=request.headers.get("user-agent"))
    next_url = request.query_params.get("next", "/dashboard")
    if not next_url.startswith("/"):
        next_url = "/dashboard"
    resp = RedirectResponse(next_url, status_code=303)
    _set_session_cookie(resp, raw)
    resp.set_cookie(
        "csrftoken",
        _session_csrf(db, raw),
        httponly=False,
        samesite=settings.cookie_samesite,
        secure=settings.cookie_secure,
        path="/",
    )
    return resp


@router.post("/logout")
async def logout(request: Request, db: DbSession = Depends(get_db)):
    raw = request.cookies.get(settings.session_cookie_name)
    destroy_session(db, raw)
    resp = RedirectResponse("/auth/login", status_code=303)
    resp.delete_cookie(settings.session_cookie_name, path="/")
    return resp
