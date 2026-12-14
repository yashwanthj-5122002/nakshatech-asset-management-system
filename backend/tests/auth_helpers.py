from sqlalchemy.orm import Session

from app.core.security import create_access_token
from app.models.entities import User
from app.modules.employee_portal.models import UserSession


def issue_test_session(db: Session, user: User, role: str | None = None) -> str:
    """Create the server-side session for a fixture user without going through login."""
    session = UserSession(user_id=user.id)
    db.add(session)
    db.flush()
    return create_access_token(
        user.email, role or user.role, token_version=int(user.token_version or 0), session_id=session.id,
    )
