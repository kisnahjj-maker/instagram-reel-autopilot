"""Password hashing, session management, CSRF, media URL signing.

- Passwords: bcrypt (passlib is unmaintained and broken on Python 3.13).
- Sessions: random token in an httpOnly cookie; only its SHA-256 hash is stored.
- CSRF: double-submit cookie, bound to the session when one exists.
- Media URLs: HMAC-signed, expiring capability URLs for Meta's video fetcher.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import time

import bcrypt
from sqlalchemy.orm import Session as DbSession

from app.config import settings
from app.models import User, UserSession, utcnow

# ---------------------------------------------------------------------------
# Passwords
# ---------------------------------------------------------------------------

_BCRYPT_ROUNDS = 12


def hash_password(password: str) -> str:
    if len(password) < 8:
        raise ValueError("Password must be at least 8 characters")
    raw = password.encode("utf-8")[:72]  # bcrypt input limit
    return bcrypt.hashpw(raw, bcrypt.gensalt(rounds=_BCRYPT_ROUNDS)).decode("ascii")


def verify_password(password: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(password.encode("utf-8")[:72], hashed.encode("ascii"))
    except Exception:
        return False


# ---------------------------------------------------------------------------
# Sessions
# ---------------------------------------------------------------------------


def _hash_token(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def new_csrf_token() -> str:
    return secrets.token_urlsafe(32)


def create_session(
    db: DbSession, user: User, ip: str | None = None, user_agent: str | None = None
) -> tuple[str, str]:
    """Create a session. Returns (raw_cookie_token, csrf_token)."""
    raw = secrets.token_urlsafe(32)
    csrf = new_csrf_token()
    exp = utcnow() + __import__("datetime").timedelta(hours=settings.session_ttl_hours)
    row = UserSession(
        token_hash=_hash_token(raw),
        user_id=user.id,
        csrf_token=csrf,
        expires_at=exp,
        ip=(ip or "")[:64] or None,
        user_agent=(user_agent or "")[:255] or None,
    )
    db.add(row)
    db.commit()
    return raw, csrf


def get_session(db: DbSession, raw_token: str | None) -> UserSession | None:
    if not raw_token:
        return None
    row = db.get(UserSession, _hash_token(raw_token))
    if row is None:
        return None
    if row.expires_at <= utcnow():
        db.delete(row)
        db.commit()
        return None
    # Sliding expiry: extend when past halfway point.
    import datetime as dt

    ttl = dt.timedelta(hours=settings.session_ttl_hours)
    if row.expires_at - utcnow() < ttl / 2:
        row.expires_at = utcnow() + ttl
        db.commit()
    return row


def destroy_session(db: DbSession, raw_token: str | None) -> None:
    if not raw_token:
        return
    row = db.get(UserSession, _hash_token(raw_token))
    if row:
        db.delete(row)
        db.commit()


# ---------------------------------------------------------------------------
# CSRF
# ---------------------------------------------------------------------------


def csrf_ok(cookie_token: str | None, submitted: str | None, session_csrf: str | None) -> bool:
    if not cookie_token or not submitted:
        return False
    if session_csrf is not None:
        # Session-bound: token must be the one issued with this session.
        return hmac.compare_digest(cookie_token, submitted) and hmac.compare_digest(
            cookie_token, session_csrf
        )
    return hmac.compare_digest(cookie_token, submitted)


# ---------------------------------------------------------------------------
# Signed media URLs (capability URLs for Meta's server-side fetcher)
# ---------------------------------------------------------------------------


def sign_media(relative_path: str, ttl_seconds: int | None = None) -> str:
    ttl = ttl_seconds if ttl_seconds is not None else settings.video_url_ttl_seconds
    exp = int(time.time()) + ttl
    msg = f"{relative_path}|{exp}".encode("utf-8")
    sig = hmac.new(settings.secret_key.encode("utf-8"), msg, hashlib.sha256).hexdigest()[:32]
    return f"{relative_path}?exp={exp}&sig={sig}"


def verify_media_sig(relative_path: str, exp: str | None, sig: str | None) -> bool:
    if not exp or not sig:
        return False
    try:
        exp_i = int(exp)
    except ValueError:
        return False
    if exp_i < time.time():
        return False
    msg = f"{relative_path}|{exp_i}".encode("utf-8")
    expected = hmac.new(settings.secret_key.encode("utf-8"), msg, hashlib.sha256).hexdigest()[:32]
    return hmac.compare_digest(expected, sig)


def b64url_key() -> str:
    return base64.urlsafe_b64encode(secrets.token_bytes(32)).decode()
