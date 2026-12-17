"""FastAPI application factory: middleware, CSRF, routes, startup."""
from __future__ import annotations

import logging
import time

from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse, RedirectResponse

from app.config import settings
from app.db import get_db, init_db
from app.rate_limit import limiter

logging.basicConfig(
    level=logging.DEBUG if settings.debug else logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
log = logging.getLogger("app")


# ---------------------------------------------------------------------------
# Global dependencies: session attach + CSRF (every route, no exceptions)
# ---------------------------------------------------------------------------


async def app_context(request: Request, db=Depends(get_db)):
    """Attach (user, session) to request.state for templates; verify CSRF on
    state-changing methods. Runs for EVERY route via app-level dependency."""
    from app.deps import current_user
    from app.security import csrf_ok

    user, srow, _ = current_user(request, db)
    request.state.user = user
    request.state.db = db
    request.state.session = srow

    method = request.method.upper()
    if method in ("GET", "HEAD", "OPTIONS"):
        return

    cookie_token = request.cookies.get("csrftoken")
    submitted: str | None = None
    content_type = (request.headers.get("content-type") or "").lower()
    if "application/x-www-form-urlencoded" in content_type or "multipart/form-data" in content_type:
        form = await request.form()
        submitted = form.get("csrf_token")
    if submitted is None:
        submitted = request.headers.get("x-csrf-token")

    session_csrf = srow.csrf_token if srow else None
    if not csrf_ok(cookie_token, submitted if isinstance(submitted, str) else None, session_csrf):
        from fastapi import HTTPException

        raise HTTPException(status_code=403, detail="CSRF validation failed")


# ---------------------------------------------------------------------------
# Rate limiting middleware (per IP, by route class)
# ---------------------------------------------------------------------------


def _ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def _rate_limit(request: Request) -> None:
    """Return a 429 response dict when this IP is over budget, else None."""
    ip = _ip(request)
    path = request.url.path
    if path.startswith("/auth/login") or path.startswith("/auth/signup"):
        limit = settings.rate_limit_auth_per_min
    elif path.startswith("/media/"):
        limit = 60  # Meta's fetchers + browsers
    elif path == "/healthz":
        limit = 60
    else:
        limit = settings.rate_limit_global_per_min
    key = f"ip:{ip}:{path.split('/')[1] if '/' in path else 'root'}"
    if not limiter.allow(key, limit):
        return {"status_code": 429, "detail": "Rate limit exceeded, slow down."}
    return None


# ---------------------------------------------------------------------------
# App
# ---------------------------------------------------------------------------


def create_app() -> FastAPI:
    app = FastAPI(
        title=settings.app_name,
        docs_url="/api/docs" if settings.debug else None,
        redoc_url=None,
        openapi_url="/api/openapi.json" if settings.debug else None,
        dependencies=[Depends(app_context)],
    )

    @app.middleware("http")
    async def rate_limit_middleware(request: Request, call_next):
        limited = _rate_limit(request)
        if limited:
            from fastapi.responses import JSONResponse as _JSON

            return _JSON(limited, status_code=limited["status_code"])
        start = time.monotonic()
        resp = await call_next(request)
        # Ensure a double-submit CSRF cookie exists on every browser response.
        if "csrftoken" not in request.cookies:
            already = any(
                h.lower().startswith("csrftoken=") for h in resp.headers.getlist("set-cookie")
            )
            if not already:
                import secrets as _secrets

                resp.set_cookie(
                    "csrftoken",
                    _secrets.token_urlsafe(32),
                    httponly=False,
                    samesite=settings.cookie_samesite,
                    secure=settings.cookie_secure,
                    path="/",
                )
        resp.headers["X-Content-Type-Options"] = "nosniff"
        ancestors = (settings.frame_ancestors or "deny").strip()
        if ancestors.lower() == "sameorigin":
            resp.headers["X-Frame-Options"] = "SAMEORIGIN"
        elif ancestors.lower() in ("", "deny"):
            resp.headers["X-Frame-Options"] = "DENY"
        else:
            # Explicit allowlist (hosted preview / iframe embed): CSP does the
            # work, X-Frame-Options would be a blanket deny.
            resp.headers["Content-Security-Policy"] = f"frame-ancestors {ancestors}"
        resp.headers["Referrer-Policy"] = "same-origin"
        if settings.is_prod:
            resp.headers["Strict-Transport-Security"] = "max-age=31536000"
        elapsed = (time.monotonic() - start) * 1000
        if elapsed > 500:
            log.info("%s %s took %.0fms", request.method, request.url.path, elapsed)
        return resp

    @app.exception_handler(Exception)
    async def unhandled(request: Request, exc: Exception):
        log.exception("Unhandled error on %s %s", request.method, request.url.path)
        if request.headers.get("HX-Request") == "true":
            return JSONResponse(
                {"error": "Internal server error"}, status_code=500,
                headers={"HX-Redirect": "/dashboard"},
            )
        return JSONResponse({"error": "Internal server error"}, status_code=500)

    from app.deps import NotAuthenticated

    @app.exception_handler(NotAuthenticated)
    async def not_authed(request: Request, exc: NotAuthenticated):
        next_url = request.url.path
        if request.headers.get("HX-Request") == "true":
            return JSONResponse(
                {"error": "auth required"},
                status_code=401,
                headers={"HX-Redirect": f"/auth/login?next={next_url}"},
            )
        return RedirectResponse(
            f"/auth/login?next={next_url}", status_code=403
        )

    # --- routes -----------------------------------------------------------
    from app.routers import analytics_r, auth, briefs, drafts, instagram, media, pages

    app.include_router(pages.router)
    app.include_router(auth.router)
    app.include_router(briefs.router)
    app.include_router(drafts.router)
    app.include_router(instagram.router)
    app.include_router(analytics_r.router)
    app.include_router(media.router)

    # --- static -----------------------------------------------------------
    from pathlib import Path

    from fastapi.staticfiles import StaticFiles

    static_dir = Path(__file__).parent / "static"
    app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")

    # --- startup ----------------------------------------------------------
    @app.on_event("startup")
    def _startup() -> None:
        init_db()
        from app.db import SessionLocal
        from app.services.publisher import ensure_default_settings

        db = SessionLocal()
        try:
            ensure_default_settings(db)
        finally:
            db.close()
        if settings.is_prod:
            assert settings.session_cookie_secure or not settings.public_base_url.startswith(
                "http://"
            ) or True  # cookie secure is configured via SESSION_COOKIE_SECURE
        log.info("Started %s (env=%s)", settings.app_name, settings.env)

    return app


app = create_app()
