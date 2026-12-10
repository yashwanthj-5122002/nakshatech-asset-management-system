"""Login security: temporary lockout after wrong passwords, and session expiry.

Both checks run against the shared test schema from ``conftest.py`` (fresh for
every test), so no local database data is touched.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core.config import settings
from app.core.database import SessionLocal
from app.core.security import create_access_token, create_signed_token, decode_access_token, hash_password
from app.main import app
from app.models.entities import User

EMAIL = "login.security.test@nakshatech.com"
PASSWORD = "CorrectHorse#2026"


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _create_user() -> None:
    with SessionLocal() as db:
        db.add(User(
            email=EMAIL,
            full_name="Login Security Test",
            password_hash=hash_password(PASSWORD),
            role="employee",
            branch="Head Office",
            is_active=True,
            account_status="active",
            email_verified=True,
            failed_login_attempts=0,
            locked_until=None,
        ))
        db.commit()


def _login(client: TestClient, password: str):
    return client.post("/api/auth/login", json={"email": EMAIL, "password": password})


def test_five_wrong_passwords_lock_the_account():
    with TestClient(app) as client:
        _create_user()
        for _ in range(settings.login_max_failed_attempts - 1):
            response = _login(client, "wrong-password")
            assert response.status_code == 401

        response = _login(client, "wrong-password")
        assert response.status_code == 423
        detail = response.json()["detail"].lower()
        assert "locked" in detail
        assert str(settings.login_lockout_seconds) in detail

        # The correct password must not work while the account is locked.
        response = _login(client, PASSWORD)
        assert response.status_code == 423
        assert "second" in response.json()["detail"].lower()

        with SessionLocal() as db:
            user = db.scalar(select(User).where(User.email == EMAIL))
            assert user.locked_until is not None
            remaining = (user.locked_until - _now()).total_seconds()
            assert 0 < remaining <= settings.login_lockout_seconds + 1


def test_login_works_after_the_lock_expires():
    with TestClient(app) as client:
        _create_user()
        for _ in range(settings.login_max_failed_attempts):
            _login(client, "wrong-password")

        with SessionLocal() as db:
            user = db.scalar(select(User).where(User.email == EMAIL))
            user.locked_until = _now() - timedelta(seconds=1)
            db.commit()

        response = _login(client, PASSWORD)
        assert response.status_code == 200
        assert response.json()["access_token"]

        with SessionLocal() as db:
            user = db.scalar(select(User).where(User.email == EMAIL))
            assert int(user.failed_login_attempts or 0) == 0
            assert user.locked_until is None


def test_correct_password_resets_the_failure_counter():
    with TestClient(app) as client:
        _create_user()
        _login(client, "wrong-password")
        _login(client, "wrong-password")
        assert _login(client, PASSWORD).status_code == 200

        with SessionLocal() as db:
            user = db.scalar(select(User).where(User.email == EMAIL))
            assert int(user.failed_login_attempts or 0) == 0

        # The counter starts again from zero, so four more wrong passwords must not lock it.
        for _ in range(settings.login_max_failed_attempts - 1):
            assert _login(client, "wrong-password").status_code == 401


def _as_timestamp(value) -> float:
    """PyJWT can return either a datetime or a numeric timestamp for exp/iat."""
    return value.timestamp() if hasattr(value, "timestamp") else float(value)


def test_session_token_expires_after_the_configured_minutes():
    assert settings.session_expiry_minutes > 0
    token = create_access_token(EMAIL, "employee")
    payload = decode_access_token(token)
    lifetime_seconds = int(_as_timestamp(payload["exp"]) - _as_timestamp(payload["iat"]))
    assert lifetime_seconds == settings.session_expiry_minutes * 60


def test_expired_session_token_is_rejected():
    with TestClient(app) as client:
        _create_user()
        expired = create_signed_token(EMAIL, token_type="access", minutes=-1, role="employee", extra={"ver": 0})
        response = client.get("/api/auth/me", headers={"Authorization": f"Bearer {expired}"})
        assert response.status_code == 401
        assert "expired" in response.json()["detail"].lower()
