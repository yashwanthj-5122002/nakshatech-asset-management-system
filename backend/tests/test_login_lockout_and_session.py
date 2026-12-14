"""Login security tests use pytest's isolated application database."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
import re

from fastapi import HTTPException, Request
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import select

from app.batch4_main import app
from app.core.config import settings
from app.core.database import SessionLocal
from app.core.security import create_access_token, create_signed_token, decode_access_token, hash_password
from app.models.entities import User, utc_now
from app.modules.employee_portal.models import AuditEvent, EmailOTPChallenge, UserSession
from app.services.account_security import limit_auth_requests

EMAIL = "login.security.test@nakshatech.com"
EMPLOYEE_ID = "security-test-1"
PASSWORD = "CorrectHorse#2026"
NEW_PASSWORD = "NewHorse#2026"


@pytest.fixture
def client():
    with TestClient(app) as active:
        with SessionLocal() as db:
            db.add(User(
                email=EMAIL, employee_id=EMPLOYEE_ID, full_name="Login Security Test",
                password_hash=hash_password(PASSWORD), role="employee", branch="Head Office",
                is_active=True, account_status="active", email_verified=True,
            ))
            db.commit()
        yield active


@pytest.fixture
def captured_mail(monkeypatch):
    messages = []

    def capture(**message):
        messages.append(message)

    monkeypatch.setattr("app.modules.employee_portal.service.send_email", capture)
    return messages


def login(client, password=PASSWORD, identifier=EMAIL, **fields):
    return client.post("/api/auth/login", json={"email": identifier, "password": password, **fields})


def user_state():
    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.email == EMAIL))
        return user.failed_login_attempts, user.locked_until, user.password_locked_at


def pass_cooldown():
    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.email == EMAIL))
        user.locked_until = utc_now() - timedelta(seconds=1)
        db.commit()


def lock_account(client):
    for _ in range(5):
        assert login(client, "wrong").status_code == 401
    pass_cooldown()
    for _ in range(5):
        assert login(client, "wrong").status_code == 401
    assert user_state()[2]


def request_code(client, email=EMAIL):
    return client.post("/api/auth/forgot-password/request-otp", json={"email": email})


def verify_code(client, code, email=EMAIL):
    return client.post("/api/auth/forgot-password/verify-otp", json={"email": email, "otp": code})


def reset(client, token, password=NEW_PASSWORD):
    return client.post("/api/auth/forgot-password/reset", json={"reset_token": token, "new_password": password})


def latest_code(messages):
    return re.search(r"\b[0-9]{6}\b", messages[-1]["body"]).group()


def test_two_rounds_share_counter_and_block_without_leaking(client):
    for index in range(5):
        response = login(client, "bad", EMAIL if index % 2 == 0 else EMPLOYEE_ID.upper())
        assert response.status_code == 401
    state = user_state()
    assert state[0] == 0 and state[2] is None
    assert 87 <= (state[1] - utc_now()).total_seconds() <= 90
    assert login(client).json() == login(client, "wrong", "missing@nakshatech.com").json()
    assert login(client, "bad", EMPLOYEE_ID).json() == login(client, "bad", "missing-id").json()
    assert user_state() == state

    pass_cooldown()
    for _ in range(4):
        assert login(client, "wrong").status_code == 401
    assert user_state()[0] == 4 and user_state()[2] is None
    assert login(client, "wrong").status_code == 401
    assert user_state()[2]
    assert login(client).status_code == 401


def test_lock_headers_drive_the_login_page_without_leaking_identity(client):
    for _ in range(5):
        response = login(client, "wrong")
        assert response.status_code == 401
    assert response.headers["x-auth-lock"] == "cooldown"
    assert 1 <= int(response.headers["retry-after"]) <= 90
    assert response.json() == login(client, "wrong", "missing@nakshatech.com").json()

    # A correct password during the cooldown is refused and must not reset the lock.
    locked = login(client)
    assert locked.status_code == 401
    assert locked.headers["x-auth-lock"] == "cooldown"
    assert 1 <= int(locked.headers["retry-after"]) <= 90
    assert user_state()[1] is not None and user_state()[2] is None

    pass_cooldown()
    for _ in range(5):
        response = login(client, "wrong")
        assert response.status_code == 401
    assert response.headers["x-auth-lock"] == "reset_required"
    assert "retry-after" not in response.headers
    assert response.json() == login(client, "wrong", "missing@nakshatech.com").json()


def test_success_in_second_round_clears_state(client):
    for _ in range(5):
        login(client, "wrong")
    pass_cooldown()
    login(client, "wrong")
    assert login(client).status_code == 200
    assert user_state() == (0, None, None)


def test_concurrent_password_attempts_cannot_skip_cooldown(client):
    with ThreadPoolExecutor(max_workers=4) as pool:
        responses = list(pool.map(lambda idx: login(client, "bad", (EMAIL, EMPLOYEE_ID)[idx % 2]), range(8)))
    assert all(response.status_code == 401 for response in responses)
    assert user_state()[0] == 0 and user_state()[1] and user_state()[2] is None
    pass_cooldown()
    with ThreadPoolExecutor(max_workers=4) as pool:
        responses = list(pool.map(lambda _: login(client, "wrong"), range(8)))
    assert all(response.status_code == 401 for response in responses)
    assert user_state()[0] == 5 and user_state()[2]


def test_locked_recovery_requires_verified_email_and_revokes_sessions(client, captured_mail, caplog):
    previous = login(client).json()["access_token"]
    lock_account(client)
    unknown_email = "unknown@nakshatech.com"
    requested = request_code(client, EMAIL.upper())
    assert requested.json() == request_code(client, unknown_email).json()
    assert "development_otp" not in requested.json()
    assert len(captured_mail) == 1 and captured_mail[0]["recipient"] == EMAIL
    assert captured_mail[0]["sensitive"] is True
    code = latest_code(captured_mail)
    assert code not in requested.text and code not in caplog.text
    assert request_code(client).json() == requested.json()
    assert len(captured_mail) == 1
    assert verify_code(client, code, unknown_email).status_code == 400

    verified = verify_code(client, code)
    assert verified.status_code == 200
    assert verify_code(client, code).status_code == 400
    grant = verified.json()["reset_token"]
    assert user_state()[2]
    assert reset(client, grant, PASSWORD).status_code == 400
    assert reset(client, grant).status_code == 200
    assert reset(client, grant).status_code == 401
    assert user_state() == (0, None, None)
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {previous}"}).status_code == 401
    assert login(client).status_code == 401
    assert login(client, NEW_PASSWORD).json()["user"]["role"] == "employee"

    with SessionLocal() as db:
        challenge = db.scalar(select(EmailOTPChallenge))
        assert challenge.code_hash != code and challenge.consumed_at
        audits = db.scalars(select(AuditEvent)).all()
        assert all(code not in (audit.details or "") and PASSWORD not in (audit.details or "") for audit in audits)


def test_expiration_wrong_code_limit_and_resend(client, captured_mail):
    assert request_code(client).status_code == 200
    expired = latest_code(captured_mail)
    with SessionLocal() as db:
        challenge = db.scalar(select(EmailOTPChallenge))
        challenge.expires_at = utc_now() - timedelta(seconds=1)
        challenge.created_at -= timedelta(seconds=settings.email_otp_resend_seconds + 1)
        db.commit()
    assert verify_code(client, expired).status_code == 400

    assert request_code(client).status_code == 200
    code = latest_code(captured_mail)
    guess = "000000" if code != "000000" else "000001"
    for _ in range(5):
        assert verify_code(client, guess).status_code == 400
    assert verify_code(client, code).status_code == 400
    with SessionLocal() as db:
        latest = db.scalar(select(EmailOTPChallenge).order_by(EmailOTPChallenge.id.desc()).limit(1))
        assert latest.attempts == 5 and latest.consumed_at


def test_unverified_account_cannot_receive_a_code(client, captured_mail):
    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.email == EMAIL))
        user.email_verified = False
        user.password_locked_at = utc_now()
        db.commit()
    assert request_code(client).json() == request_code(client, "unknown@nakshatech.com").json()
    assert not captured_mail


def test_recovery_preserves_disabled_status(client, captured_mail):
    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.email == EMAIL))
        user.is_active = False
        user.account_status = "disabled"
        user.password_locked_at = utc_now()
        db.commit()
    assert request_code(client).status_code == 200
    verified = verify_code(client, latest_code(captured_mail))
    assert reset(client, verified.json()["reset_token"]).status_code == 200
    assert login(client, NEW_PASSWORD).status_code == 403
    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.email == EMAIL))
        assert not user.is_active and user.account_status == "disabled" and not user.password_locked_at


def test_reset_grant_issued_before_lockout_cannot_unlock_account(client, captured_mail):
    assert request_code(client).status_code == 200
    verified = verify_code(client, latest_code(captured_mail))
    assert verified.status_code == 200
    lock_account(client)
    assert reset(client, verified.json()["reset_token"]).status_code == 401
    assert user_state()[2]


def test_limits_share_ip_and_identifier_buckets_across_requests():
    def attempt(ip, name, forwarded="192.0.2.9"):
        request = Request({
            "type": "http", "client": (ip, 1234),
            "headers": [(b"x-forwarded-for", forwarded.encode())],
        })
        with SessionLocal() as db:
            limit_auth_requests(
                db, request, action="test", ip_limit=2, identifier_limit=1, window_seconds=60,
                identifier=name,
            )

    attempt("192.0.2.1", "one")
    with pytest.raises(HTTPException, match="429"):
        attempt("192.0.2.2", "one")
    attempt("192.0.2.1", "two")
    with pytest.raises(HTTPException, match="429"):
        attempt("192.0.2.1", "three", forwarded="192.0.2.10")


def test_recovery_routes_do_not_echo_invalid_secrets(client):
    malformed_code = "123456789011"
    result = verify_code(client, malformed_code)
    assert result.status_code == 422 and malformed_code not in result.text
    secret = "Sensitive!TooLong" * 10
    result = reset(client, "invalid-token", secret)
    assert result.status_code == 422 and secret not in result.text


def test_only_deliberate_activity_extends_shared_session(client):
    token = login(client).json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    claims = decode_access_token(token)
    assert claims["exp"] - claims["iat"] == settings.session_expiry_minutes * 60
    sid = claims["sid"]
    elapsed = utc_now() - timedelta(minutes=29)
    with SessionLocal() as db:
        db.get(UserSession, sid).last_seen_at = elapsed
        db.commit()
    assert client.get("/api/auth/me", headers=headers).status_code == 200
    status = client.get("/api/auth/session", headers=headers)
    assert 0 < status.json()["remaining_ms"] <= 60_000
    with SessionLocal() as db:
        assert db.get(UserSession, sid).last_seen_at == elapsed
    with TestClient(app) as another_tab:
        assert another_tab.post("/api/auth/session/activity", headers=headers).json()["remaining_ms"] > 1_790_000
    assert client.get("/api/auth/session", headers=headers).json()["remaining_ms"] > 1_790_000
    with SessionLocal() as db:
        db.get(UserSession, sid).last_seen_at = utc_now() - timedelta(minutes=30)
        db.commit()
    assert client.get("/api/auth/me", headers=headers).status_code == 401
    assert client.post("/api/auth/session/activity", headers=headers).status_code == 401
    assert client.post("/api/auth/select-branch", json={"branch_id": 1}, headers=headers).status_code == 401
    with SessionLocal() as db:
        assert db.get(UserSession, sid).ended_at
        assert db.scalar(select(AuditEvent).where(AuditEvent.event_type == "SESSION_IDLE_EXPIRED"))


def test_logout_and_missing_or_expired_session_reject_tokens(client):
    token = login(client).json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    assert client.post("/api/auth/logout", headers=headers).status_code == 200
    assert client.get("/api/auth/session", headers=headers).status_code == 401
    assert client.post("/api/auth/session/activity", headers=headers).status_code == 401
    sid = decode_access_token(token)["sid"]
    expired = create_signed_token(EMAIL, token_type="access", minutes=-1, role="employee", extra={"sid": sid, "ver": 0})
    for invalid_token in (create_access_token(EMAIL, "employee"), expired):
        assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {invalid_token}"}).status_code == 401
