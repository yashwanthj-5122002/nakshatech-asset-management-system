"""Shared password-attempt and auth endpoint limits."""

from datetime import timedelta
import hmac
import math
from ipaddress import ip_address
import secrets

from fastapi import HTTPException, Request
from sqlalchemy import case, delete, func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.security import hash_password, verify_password
from app.models.entities import User, utc_now
from app.modules.employee_portal.models import AuthRateLimit
from app.modules.employee_portal.service import record_audit

LOGIN_ERROR = (
    "Unable to sign in with those credentials. If you have tried several times, "
    "wait and try again or use Forgot password to recover access."
)
_DUMMY_HASH = hash_password(secrets.token_urlsafe(32))


def _lock_error(seconds: int | None = None, *, reset_required: bool = False) -> HTTPException:
    """Keep the generic body, but tell the login page to show the lock."""
    if reset_required:
        headers = {"X-Auth-Lock": "reset_required"}
    else:
        remaining = max(1, int(seconds or 0))
        headers = {"Retry-After": str(remaining), "X-Auth-Lock": "cooldown"}
    return HTTPException(status_code=401, detail=LOGIN_ERROR, headers=headers)


def _client_key(request: Request) -> str:
    host = request.client.host if request.client else ""
    try:
        address = ip_address(host)
        # Collapse IPv4-mapped addresses and IPv6 privacy addresses.
        if address.version == 6:
            return str(address.ipv4_mapped or (int(address) >> 64))
        return str(address)
    except ValueError:
        return "unknown"


def limit_auth_requests(
    db: Session,
    request: Request,
    *,
    action: str,
    ip_limit: int,
    window_seconds: int,
    identifier: str | None = None,
    identifier_limit: int = 0,
) -> None:
    """Atomic fixed windows shared by every API worker."""
    now = utc_now()
    if secrets.randbelow(128) == 0:
        db.execute(delete(AuthRateLimit).where(AuthRateLimit.expires_at <= now))
        db.commit()
    insert = sqlite_insert if db.get_bind().dialect.name == "sqlite" else pg_insert
    limits = [(f"ip:{_client_key(request)}", ip_limit)]
    if identifier is not None:
        limits.append((f"identity:{identifier}", identifier_limit))
    for scope, limit in limits:
        key = hmac.digest(settings.jwt_secret.encode(), f"{action}:{scope}".encode(), "sha256").hex()
        expires_at = now + timedelta(seconds=window_seconds)
        expired = AuthRateLimit.expires_at <= now
        statement = insert(AuthRateLimit).values(key=key, attempts=1, expires_at=expires_at)
        count = db.scalar(
            statement.on_conflict_do_update(
                index_elements=[AuthRateLimit.key],
                set_={
                    "attempts": case((expired, 1), else_=AuthRateLimit.attempts + 1),
                    "expires_at": case((expired, expires_at), else_=AuthRateLimit.expires_at),
                },
                where=expired | (AuthRateLimit.attempts < limit),
            ).returning(AuthRateLimit.attempts)
        )
        db.commit()
        if count is None:
            raise HTTPException(status_code=429, detail="Too many requests. Please try again later.")


def lock_user(db: Session, condition) -> User | None:
    # SQLite has no SELECT FOR UPDATE. Take its writer lock before reading the row.
    if db.get_bind().dialect.name == "sqlite":
        db.execute(update(User).where(condition).values(id=User.id))
    return db.scalar(select(User).where(condition).with_for_update().execution_options(populate_existing=True))


def clear_failed_login(user: User) -> None:
    user.failed_login_attempts = 0
    user.locked_until = None
    user.password_locked_at = None


def authenticate_password(
    db: Session, request: Request, identifier: str, password: str, *, current_session_version: int | None = None
) -> User:
    normalized = identifier.strip().lower()
    limit_auth_requests(
        db, request, action="password_login", ip_limit=120, window_seconds=60,
        identifier=normalized, identifier_limit=30,
    )
    column = User.email if "@" in normalized else User.employee_id
    user = lock_user(db, func.lower(column) == normalized)
    if current_session_version is not None and (
        not user or not user.is_active or current_session_version != int(user.token_version or 0)
    ):
        raise HTTPException(status_code=401, detail="This session is no longer valid")
    now = utc_now()
    reason = "invalid_credentials"
    lock: HTTPException | None = None
    if not user:
        verify_password(password, _DUMMY_HASH)
    elif user.password_locked_at or (user.locked_until and user.locked_until > now):
        verify_password(password, _DUMMY_HASH)
        if user.password_locked_at:
            reason = "account_locked"
            lock = _lock_error(reset_required=True)
        else:
            reason = "cooldown_active"
            lock = _lock_error(math.ceil((user.locked_until - now).total_seconds()))
    elif verify_password(password, user.password_hash):
        if user.email.rsplit("@", 1)[-1].lower() in settings.allowed_email_domain_list:
            return user
        lock = None
    else:
        lock = None
        user.failed_login_attempts = (user.failed_login_attempts or 0) + 1
        if user.failed_login_attempts >= max(1, settings.login_max_failed_attempts):
            if user.locked_until is not None:  # An elapsed timestamp marks the second round.
                user.password_locked_at = now
                reason = "account_locked"
                lock = _lock_error(reset_required=True)
            else:
                user.failed_login_attempts = 0
                seconds = max(1, settings.login_lockout_seconds)
                user.locked_until = now + timedelta(seconds=seconds)
                reason = "cooldown_started"
                lock = _lock_error(seconds)
    record_audit(
        db, event_type="LOGIN_FAILED", request=request, user=user, result="failed",
        module="authentication", details={"reason": reason},
    )
    db.commit()
    if current_session_version is not None:
        raise HTTPException(status_code=400, detail="Unable to verify the current password. Try again later or use Forgot password.")
    raise lock or HTTPException(status_code=401, detail=LOGIN_ERROR)
