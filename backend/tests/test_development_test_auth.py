from collections import Counter

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core.config import Settings, settings
from app.core.database import SessionLocal
from app.core.department_access import ensure_department_access
from app.core.departments import DEPARTMENT_PM_ROLE
from app.core.security import hash_password
from app.main import app
from app.models.entities import User
from app.modules.employee_portal.service import ensure_default_branch
from app.modules.finance.models import FinanceProject, FinanceProjectAssignment, FinanceProjectMasterProfile
from app.services.development_test_accounts import account_specs, ensure_development_test_accounts


def _enable(monkeypatch):
    monkeypatch.setattr(settings, "development_test_auth_enabled", True)
    monkeypatch.setattr(settings, "development_test_instance", "localhost:8188")
    monkeypatch.setattr(settings, "development_test_password", "SyntheticTestPassword@2026")


def test_original_format_fixture_login_roles_dashboards_and_project_links(monkeypatch):
    _enable(monkeypatch)
    stored_hash = hash_password("ExistingAccountPassword@2026")
    with SessionLocal() as db:
        ensure_default_branch(db)
        admin = User(email="admin@nakshatech.com", full_name="Existing Admin", password_hash=stored_hash,
                     role="admin", account_status="pending_mfa", mfa_required=True, is_active=False)
        bd = User(email="bd01@nakshatech.com", full_name="Existing BD 01", password_hash=stored_hash,
                  role="bd_employee", employee_id="BD01", department="Business Development")
        db.add_all([admin, bd])
        db.flush()
        project = FinanceProject(project_code="DEV-PROJECT-1", project_name="Existing Demo Project")
        db.add(project)
        db.flush()
        db.add(FinanceProjectAssignment(project_id=project.id, user_id=bd.id, is_active=True))
        admin_id, bd_id, project_id = admin.id, bd.id, project.id
        db.commit()
        ensure_development_test_accounts(db)
        ortho_pm = db.scalar(select(User).where(User.email == "ortho@nakshatech.com"))
        db.add(FinanceProjectMasterProfile(project_id=project_id, project_manager_id=ortho_pm.id))
        db.commit()
        ensure_development_test_accounts(db)
        users = {u.email: u for u in db.scalars(select(User)).all()}
        assert len(users) == 141
        assert {
            "admin@nakshatech.com", "vinod@nakshatech.com", "chethan@nakshatech.com",
            "software.team@nakshatech.com", "it-support@nakshatech.com",
            "finance@nakshatech.com", "hr@nakshatech.com", "bd@nakshatech.com",
            *(f"bd{number:02d}@nakshatech.com" for number in range(1, 6)),
        }.issubset(users)
        assert all(sum(user.role == role for user in users.values()) == 1 for role in DEPARTMENT_PM_ROLE.values())
        assert len(users) == len(account_specs())
        assert not any(email.startswith("dev.") for email in users)
        assert users["admin@nakshatech.com"].id == admin_id
        assert users["admin@nakshatech.com"].password_hash == stored_hash
        assert users["admin@nakshatech.com"].mfa_required is True
        assert users["admin@nakshatech.com"].account_status == "pending_mfa"
        assert users["bd01@nakshatech.com"].id == bd_id
        assert users["bd01@nakshatech.com"].password_hash == stored_hash
        assert db.scalar(select(FinanceProjectAssignment).where(FinanceProjectAssignment.project_id == project_id)).user_id == bd_id
        assert db.get(FinanceProject, project_id).project_name == "Existing Demo Project"
        assert db.get(FinanceProjectMasterProfile, project_id).project_manager_id == ortho_pm.id
        for email, _, role, department, employee_id in account_specs():
            user = users[email]
            assert user.role == role
            assert user.employee_id == employee_id
            if department:
                assert user.department == department
        counts = Counter(email.split(".employee", 1)[0] for email in users if ".employee" in email)
        assert all(counts[slug] == 15 for slug in ("ortho", "lidar", "mobilemapping", "laserscanning", "civil", "survey", "software", "drone"))
        ortho = users["ortho@nakshatech.com"]
        ensure_department_access(db, ortho, ortho.role, "ortho")
        with pytest.raises(HTTPException) as denied:
            ensure_department_access(db, ortho, ortho.role, "lidar")
        assert denied.value.status_code == 403

    client = TestClient(app)
    login_clients = [TestClient(app, client=(f"127.0.0.{number}", 50000)) for number in (1, 2)]
    tokens = {}
    for index, (email, _, role, _, _) in enumerate(account_specs()):
        response = login_clients[index // 100].post("/api/auth/login", json={"email": email, "password": settings.development_test_password, "role": role})
        assert response.status_code == 200, (email, response.text)
        assert response.json()["mfa_setup_required"] is False
        assert response.json()["access_token"]
        tokens[email] = response.json()["access_token"]
    wrong = client.post("/api/auth/login", json={"email": "admin@nakshatech.com", "password": "WrongPassword@2026", "role": "admin"})
    assert wrong.status_code == 401
    admin_headers = {"Authorization": f"Bearer {tokens['admin@nakshatech.com']}"}
    finance_headers = {"Authorization": f"Bearer {tokens['finance@nakshatech.com']}"}
    summary = client.get("/api/dashboard/summary", headers=admin_headers)
    assert summary.status_code == 200
    assert summary.json()["role"] == "admin"
    assert summary.json()["assets_total"] == 0
    assert client.get("/api/dashboard/summary", headers=finance_headers).status_code == 403
    assert client.get("/api/assets", headers=admin_headers).status_code == 200
    assert client.get("/api/assets", headers=finance_headers).status_code == 403
    ortho_dashboard = client.get("/api/operations/ortho/dashboard", headers={"Authorization": f"Bearer {tokens['ortho@nakshatech.com']}"})
    assert ortho_dashboard.status_code == 200
    assert "projects" in ortho_dashboard.json()
    assert any(p["project_code"] == "DEV-PROJECT-1" for p in ortho_dashboard.json()["project_master"])
    assert client.get("/api/bd-employee/dashboard", headers={"Authorization": f"Bearer {tokens['bd01@nakshatech.com']}"}).status_code == 200
    employee_headers = {"Authorization": f"Bearer {tokens['ortho.employee01.test@nakshatech.com']}"}
    selected = client.post("/api/auth/select-branch", json={"branch_id": 1}, headers=employee_headers)
    assert selected.status_code == 200
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {selected.json()['access_token']}"}).status_code == 200
    assert client.get("/api/auth/me", headers=admin_headers).status_code == 200
    monkeypatch.setattr(settings, "development_test_auth_enabled", False)
    assert client.get("/api/auth/me", headers=admin_headers).status_code == 401
    assert client.post("/api/auth/login", json={"email": "survey.manager.test@nakshatech.com", "password": "SyntheticTestPassword@2026", "role": "survey"}).status_code == 403


def test_fixture_collision_preserves_existing_user(monkeypatch):
    _enable(monkeypatch)
    with SessionLocal() as db:
        db.add(User(email="bd01@nakshatech.com", full_name="Real User", password_hash="unchanged",
                    role="bd_employee", employee_id="REAL-1"))
        db.commit()
        with pytest.raises(RuntimeError, match="collision"):
            ensure_development_test_accounts(db)
        assert db.scalar(select(User).where(User.email == "bd01@nakshatech.com")).password_hash == "unchanged"


@pytest.mark.parametrize("environment,app_env,instance", [
    ("production", "production", "localhost:8188"),
    ("development", "production", "localhost:8188"),
    ("development", "development", ""),
])
def test_nonlocal_or_production_rejects_development_auth(environment, app_env, instance):
    with pytest.raises(RuntimeError, match="DEVELOPMENT_TEST_AUTH_ENABLED"):
        Settings(environment=environment, app_env=app_env, development_test_instance=instance,
                 development_test_auth_enabled=True, development_test_password="SyntheticTestPassword@2026").validate_production_settings()
