"""Auth tests: signup/login/logout, session cookie, CSRF, rate limits."""
from __future__ import annotations

from tests.conftest import csrf_post


def test_signup_creates_session_and_protects_dashboard(client):
    # Anonymous → redirected to login
    r = client.get("/dashboard")
    assert r.status_code == 403
    assert "/auth/login" in r.headers.get("location", "")

    r = csrf_post(client, "/auth/signup", {"email": "a@b.com", "password": "password123"})
    assert r.status_code == 303
    assert client.cookies.get("autopilot_session")

    r = client.get("/dashboard")
    assert r.status_code == 200
    assert "a@b.com" in r.text


def test_password_is_hashed_not_plaintext(client, db):
    from app.models import User

    csrf_post(client, "/auth/signup", {"email": "hash@test.dev", "password": "password123"})
    user = db.query(User).filter(User.email == "hash@test.dev").first()
    assert user is not None
    assert "password123" not in user.password_hash
    assert user.password_hash.startswith("$2b$")


def test_login_logout_flow(client, db):
    from app.models import User
    from app.security import hash_password

    db.add(User(email="x@y.com", password_hash=hash_password("password123")))
    db.commit()

    # Wrong password
    r = csrf_post(client, "/auth/login", {"email": "x@y.com", "password": "wrong-pass"})
    assert r.status_code == 401
    assert "Invalid email or password" in r.text

    # Right password
    r = csrf_post(client, "/auth/login", {"email": "x@y.com", "password": "password123"})
    assert r.status_code == 303
    assert client.get("/dashboard").status_code == 200

    # Logout destroys the session
    r = csrf_post(client, "/auth/logout")
    assert r.status_code == 303
    r = client.get("/dashboard")
    assert r.status_code == 403


def test_csrf_required_on_post(client):
    client.get("/auth/login")  # obtain csrftoken cookie
    # POST without csrf field → 403
    r = client.post("/auth/login", data={"email": "a@b.com", "password": "password123"})
    assert r.status_code == 403

    # POST with mismatched token → 403
    r = client.post(
        "/auth/login",
        data={"email": "a@b.com", "password": "password123", "csrf_token": "wrong"},
    )
    assert r.status_code == 403


def test_session_cookie_is_httponly(client):
    csrf_post(client, "/auth/signup", {"email": "c@d.com", "password": "password123"})
    set_cookies = [v for k, v in client.cookies if k == "autopilot_session"] if False else None
    # httpx stores cookies; inspect via jar attributes through a raw request
    r = client.get("/dashboard")
    raw = r.request.headers.get("cookie", "")
    assert "autopilot_session=" in raw
    # The session cookie must not be readable from JS: verify via Set-Cookie flags
    # (TestClient keeps the jar; re-login to capture the header)
    r2 = csrf_post(client, "/auth/login", {"email": "c@d.com", "password": "password123"})
    sc = r2.headers.get("set-cookie", "").lower()
    assert "httponly" in sc
    assert "samesite=lax" in sc


def test_rate_limit_on_login(client):
    from app.config import settings

    client.get("/auth/login")
    old = settings.rate_limit_auth_per_min
    settings.rate_limit_auth_per_min = 3
    try:
        statuses = []
        for _ in range(4):
            r = client.post(
                "/auth/login",
                data={"email": "z@z.com", "password": "password123",
                      "csrf_token": client.cookies.get("csrftoken", "")},
            )
            statuses.append(r.status_code)
        assert 429 in statuses, statuses
    finally:
        settings.rate_limit_auth_per_min = old


def test_isolation_user_cannot_see_others_data(client, auth_client):
    # auth_client created its own user; create a second user with a brief
    other = csrf_post(client, "/auth/signup",
                      {"email": "other@test.dev", "password": "password123"})
    assert other.status_code == 303
    csrf_post(client, "/briefs", {"title": "Secret product", "description": "x"})
    r = client.get("/dashboard")
    assert "Secret product" in r.text

    # Log out, log in as the FIRST user (auth_client's user) — brief must not appear
    csrf_post(client, "/auth/logout")
    email = auth_client.test_user_email
    csrf_post(client, "/auth/login", {"email": email, "password": "password123"})
    r = client.get("/dashboard")
    assert "Secret product" not in r.text
