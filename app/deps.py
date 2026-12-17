"""Shared FastAPI dependencies: current user, login enforcement."""
from __future__ import annotations

import fastapi
from sqlalchemy.orm import Session as DbSession

from app.config import settings
from app.db import get_db
from app.models import User, UserSession
from app.security import get_session

__all__ = ["get_db", "current_user", "require_user", "NotAuthenticated"]


class NotAuthenticated(Exception):
    """Raised when an anonymous user hits a protected route."""


def _raw_token(request: fastapi.Request) -> str | None:
    return request.cookies.get(settings.session_cookie_name)


def current_user(
    request: fastapi.Request, db: DbSession = fastapi.Depends(get_db)
) -> tuple[User | None, UserSession | None, DbSession]:
    """Resolves to (user, session_row, db). user is None when anonymous."""
    raw = _raw_token(request)
    srow = get_session(db, raw)
    if srow is None:
        return None, None, db
    user = db.get(User, srow.user_id)
    if user is None or not user.is_active:
        return None, None, db
    return user, srow, db


def require_user(
    ctx: tuple[User | None, UserSession | None, DbSession] = fastapi.Depends(current_user),
) -> tuple[User, UserSession, DbSession]:
    user, srow, db = ctx
    if user is None or srow is None:
        raise NotAuthenticated()
    return user, srow, db
