"""Original-format ERP fixtures for the isolated localhost:8188 clone."""

from functools import lru_cache

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.departments import DEPARTMENT_LABELS, DEPARTMENT_PM_ROLE
from app.core.security import hash_password, verify_password
from app.models.entities import User


@lru_cache(maxsize=1)
def account_specs() -> tuple[tuple[str, str, str, str | None, str | None], ...]:
    """Email, display name, role, department and stable fixture Employee ID."""
    specs = [
        ("admin@nakshatech.com", "NakshaTech Administrator", "admin", None, None),
        ("vinod@nakshatech.com", "Vinod Kumar CS", "management", None, None),
        ("chethan@nakshatech.com", "Chethan Kumar KG", "management", None, None),
        ("software.team@nakshatech.com", "Software Team", "software_team", None, None),
        ("it-support@nakshatech.com", "IT Support", "it", None, None),
        ("finance@nakshatech.com", "Finance Team", "finance", None, None),
        ("hr@nakshatech.com", "HR Team", "hr", None, None),
        ("bd@nakshatech.com", "BD Manager Test", "bd", "Business Development", "TEST-BD-MGR"),
        ("drone@nakshatech.com", "Drone Department Test", "drone", "Drone", "TEST-DRONE-PM"),
    ]
    for number in range(1, 6):
        specs.append((f"bd{number:02d}@nakshatech.com", f"BD Employee {number:02d}", "bd_employee", "Business Development", f"BD{number:02d}"))
    slugs = {"ortho": "ortho", "lidar": "lidar", "mobile_mapping": "mobilemapping", "laser_scanning": "laserscanning", "civil": "civil", "survey": "survey", "software": "software"}
    if set(slugs) != set(DEPARTMENT_PM_ROLE) or set(DEPARTMENT_PM_ROLE) != set(DEPARTMENT_LABELS):
        raise RuntimeError("Development fixture department mappings are incomplete")
    for code, role in DEPARTMENT_PM_ROLE.items():
        slug = slugs[code]
        label = DEPARTMENT_LABELS[code]
        pm_email = "survey.manager.test@nakshatech.com" if code == "survey" else f"{slug}@nakshatech.com"
        specs.append((pm_email, f"{label} Project Manager Test", role, label, f"TEST-{slug.upper()}-PM"))
        for number in range(1, 16):
            employee_id = f"NT-TEST-EMP-{number:03d}" if code == "ortho" else f"NT-TEST-{slug.upper()}-{number:03d}"
            specs.append((f"{slug}.employee{number:02d}.test@nakshatech.com", f"{label} Employee {number}", "employee", label, employee_id))
    for number in range(1, 16):
        specs.append((f"drone.employee{number:02d}.test@nakshatech.com", f"Drone Employee {number}", "employee", "Drone", f"NT-TEST-DRONE-{number:03d}"))
    return tuple(specs)


@lru_cache(maxsize=1)
def _legacy_emails() -> frozenset[str]:
    keys = {"admin", "management1", "management2", "software", "it", "finance", "hr", "bdmanager", "droneemployee"}
    keys.update(f"bd{i}" for i in range(1, 6))
    for code in DEPARTMENT_PM_ROLE:
        keys.update({f"{code}pm", f"{code}employee"})
    return frozenset(f"dev.{key}@nakshatech.com" for key in keys)


def is_legacy_development_identity(email: str) -> bool:
    return email.strip().lower() in _legacy_emails()


def is_development_test_identity(role: str, email: str, employee_id: str | None = None) -> bool:
    normalized = email.strip().lower()
    return any(normalized == address and role == spec_role and (fixture_id is None or employee_id == fixture_id)
               for address, _, spec_role, _, fixture_id in account_specs())


def development_test_identity_enabled(role: str, email: str, employee_id: str | None = None) -> bool:
    return (settings.development_test_auth_enabled and not settings.is_production
            and settings.environment.strip().lower() == "development"
            and settings.app_env.strip().lower() in {"", "development"}
            and settings.development_test_instance == "localhost:8188"
            and is_development_test_identity(role, email, employee_id))


@lru_cache(maxsize=2)
def _development_password_hash(password: str) -> str:
    return hash_password(password)


def verify_development_password(password: str) -> bool:
    return bool(settings.development_test_auth_enabled and verify_password(password, _development_password_hash(settings.development_test_password)))


def ensure_development_test_accounts(db: Session) -> None:
    if not settings.development_test_auth_enabled:
        return
    settings.validate_production_settings()
    for email, name, role, department, employee_id in account_specs():
        existing = db.scalar(select(User).where(func.lower(User.email) == email))
        if existing is not None:
            if existing.role != role or (employee_id is not None and existing.employee_id != employee_id):
                raise RuntimeError(f"Development fixture identity collision: {email}")
            continue
        if employee_id and db.scalar(select(User.id).where(User.employee_id == employee_id)):
            raise RuntimeError(f"Development fixture Employee ID collision: {employee_id}")
        db.add(User(
            email=email, full_name=name, password_hash=hash_password(settings.development_test_password),
            role=role, branch="Head Office", employee_id=employee_id,
            department=department, designation="Development Test Account",
            email_verified=True, account_status="active", mfa_required=False,
            must_change_password=False, is_active=True,
        ))
    db.commit()
