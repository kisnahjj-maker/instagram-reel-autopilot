"""Pytest configuration: isolated DB, fixed secrets, CSRF-aware client.

Environment is set BEFORE any app import so pydantic-settings picks it up.
"""
from __future__ import annotations

import os
import re
import tempfile
from pathlib import Path

_TMP = Path(tempfile.mkdtemp(prefix="autopilot_test_"))
os.environ["ENV"] = "dev"
os.environ["DEBUG"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{_TMP / 'test.db'}"
os.environ["SECRET_KEY"] = "test-secret-key-do-not-use-in-prod-0123456789"
os.environ["PUBLIC_BASE_URL"] = "https://cdn.example.com"  # publish guard needs https
os.environ["SESSION_COOKIE_SECURE"] = "0"
os.environ["RATE_LIMIT_GLOBAL_PER_MIN"] = "10000"
os.environ["RATE_LIMIT_AUTH_PER_MIN"] = "10000"
os.environ["RATE_LIMIT_RENDER_PER_MIN"] = "1000"
os.environ["RATE_LIMIT_PUBLISH_PER_MIN"] = "1000"

from cryptography.fernet import Fernet  # noqa: E402

os.environ["TOKEN_ENCRYPTION_KEY"] = Fernet.generate_key().decode()

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.db import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.rate_limit import limiter  # noqa: E402
from app.services.publisher import ensure_default_settings  # noqa: E402


@pytest.fixture(autouse=True)
def fresh_db():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        ensure_default_settings(db)
    finally:
        db.close()
    limiter.reset()
    yield
    limiter.reset()


@pytest.fixture()
def client():
    # follow_redirects=False so tests can assert exact 303 statuses
    with TestClient(app, follow_redirects=False) as c:
        yield c


def _csrf_from(client: TestClient) -> str:
    tok = client.cookies.get("csrftoken")
    if not tok:
        client.get("/auth/login")
        tok = client.cookies.get("csrftoken") or ""
    return tok


def csrf_post(client: TestClient, url: str, data: dict | None = None, **kw):
    """POST with the double-submit CSRF token attached."""
    data = dict(data or {})
    data["csrf_token"] = _csrf_from(client)
    return client.post(url, data=data, **kw)


def csrf_post_files(client: TestClient, url: str, data: dict, files: dict, **kw):
    data = dict(data)
    data["csrf_token"] = _csrf_from(client)
    return client.post(url, data=data, files=files, **kw)


@pytest.fixture()
def auth_client(client):
    """Signed-up + logged-in client (fresh user per test)."""
    email = f"user_{os.getpid()}_{id(client)}@test.dev"
    r = csrf_post(client, "/auth/signup", {"email": email, "password": "password123"})
    assert r.status_code in (303, 307), r.text
    client.test_user_email = email  # type: ignore[attr-defined]
    return client


@pytest.fixture()
def db():
    session = SessionLocal()
    yield session
    session.close()
