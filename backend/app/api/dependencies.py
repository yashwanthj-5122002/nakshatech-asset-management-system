from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
import jwt
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import get_db
from app.core.security import decode_access_token
from app.models.entities import User, utc_now
from app.core.roles import VALID_ROLES, role_is_allowed
from app.services.development_test_accounts import development_test_identity_enabled, is_legacy_development_identity
from app.modules.employee_portal.models import UserSession
from app.modules.employee_portal.service import record_audit

security = HTTPBearer(auto_error=False)
SESSION_ENDED = "This session has ended. Sign in again."


def idle_timeout() -> timedelta:
    return timedelta(minutes=settings.session_idle_minutes)


def absolute_session_deadline(session: UserSession) -> datetime:
    return session.created_at + timedelta(minutes=settings.session_expiry_minutes)


def session_deadline(session: UserSession) -> datetime:
    return min(
        absolute_session_deadline(session),
        session.last_seen_at + idle_timeout(),
    )


@dataclass
class CurrentAuth:
    user: User
    claims: dict[str, Any]
    session: UserSession

    @property
    def effective_role(self) -> str:
        claimed_role = str(self.claims.get("role") or "").strip().lower()
        return claimed_role if claimed_role in VALID_ROLES else self.user.role


def get_current_auth(
    credentials: HTTPAuthorizationCredentials | None = Depends(security),
    db: Session = Depends(get_db),
) -> CurrentAuth:
    try:
        if credentials is None:
            raise jwt.InvalidTokenError("Missing access token")
        payload = decode_access_token(credentials.credentials)
        email = payload.get("sub")
        if payload.get("type") != "access" or type(payload.get("sid")) is not int or "exp" not in payload:
            raise jwt.InvalidTokenError("Not an access token")
    except jwt.PyJWTError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or expired token") from exc

    user = db.scalar(select(User).where(func.lower(User.email) == str(email or "").lower()))
    if not user or is_legacy_development_identity(user.email):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Inactive or unknown user")
    if user.designation == "Development Test Account" and not development_test_identity_enabled(user.role, user.email, user.employee_id):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Development fixture authentication is disabled")
    development_session = payload.get("development_test") is True
    if development_session and not development_test_identity_enabled(user.role, user.email, user.employee_id):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Development test authentication is disabled")
    if not user.is_active and not development_session:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Inactive or unknown user")
    if int(payload.get("ver", 0)) != int(user.token_version or 0):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="This session is no longer valid")

    session = db.get(UserSession, payload["sid"])
    if not session or session.user_id != user.id or session.ended_at is not None:
        raise HTTPException(status_code=401, detail=SESSION_ENDED)
    now = utc_now()
    cutoff = now - idle_timeout()
    if absolute_session_deadline(session) <= now:
        raise HTTPException(status_code=401, detail=SESSION_ENDED)
    if session.last_seen_at <= cutoff:
        # A concurrent deliberate action can win only while the session is valid.
        expired = db.execute(
            update(UserSession)
            .where(UserSession.id == session.id, UserSession.ended_at.is_(None), UserSession.last_seen_at <= cutoff)
            .values(ended_at=now)
        ).rowcount
        if expired:
            record_audit(
                db, event_type="SESSION_IDLE_EXPIRED", user=user, module="authentication",
                target_type="session", target_id=session.id,
            )
            db.commit()
            raise HTTPException(status_code=401, detail="Your session expired after inactivity. Sign in again.")
        db.refresh(session)
        if session.ended_at is not None:
            raise HTTPException(status_code=401, detail=SESSION_ENDED)
    return CurrentAuth(user=user, claims=payload, session=session)


def get_current_user(auth: CurrentAuth = Depends(get_current_auth)) -> User:
    return auth.user


def require_roles(*roles: str):
    allowed = set(roles)

    def checker(auth: CurrentAuth = Depends(get_current_auth)) -> User:
        if not role_is_allowed(auth.effective_role, allowed):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Insufficient permission")
        return auth.user

    return checker
