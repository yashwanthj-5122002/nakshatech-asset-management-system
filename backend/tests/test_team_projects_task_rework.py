from datetime import date, timedelta

from fastapi.testclient import TestClient

from app.core.database import SessionLocal
from app.core.management_access import SOFTWARE_TEAM_ACCOUNTS
from app.core.security import hash_password
from app.main import app
from app.models.entities import User
from app.modules.employee_portal.models import AuthenticatorCredential, EmployeeMaster
from app.modules.team_projects.models import Grant
from tests.auth_helpers import issue_test_session


def _create_user(db, email: str, role: str, full_name: str) -> User:
    user = User(
        email=email,
        full_name=full_name,
        password_hash=hash_password("StrongPass123!"),
        role=role,
        is_active=True,
        account_status="active",
        email_verified=True,
    )
    db.add(user)
    db.flush()
    return user


def test_internal_task_rework_and_reassignment_workflow(monkeypatch):
    monkeypatch.setenv("TEAM_PROJECTS_ENABLED", "true")
    monkeypatch.setenv("TEAM_PROJECTS_AUTO_PROGRESS", "true")

    today = date.today()
    due = (today + timedelta(days=7)).isoformat()

    with SessionLocal() as db:
        mgr = _create_user(db, SOFTWARE_TEAM_ACCOUNTS[0].email, "software_team", "SW Manager")
        # Startup keeps only enrolled, allowlisted software managers active.
        db.add(AuthenticatorCredential(
            user_id=mgr.id, encrypted_secret="test-only-placeholder", is_confirmed=True
        ))
        db.add(Grant(user_id=mgr.id, department_code="software_team", permission="manager"))

        u1 = _create_user(db, "emp1@nakshatech.local", "employee", "Employee One")
        u2 = _create_user(db, "emp2@nakshatech.local", "employee", "Employee Two")

        emp1 = EmployeeMaster(
            access_card_no="AC-SW-001",
            access_card_no_normalized="acsw001",
            employee_number="NT-SW-001",
            employee_number_normalized="ntsw001",
            employee_name="Employee One",
            phone="9999999901",
            phone_normalized="9999999901",
            department_raw="Software Team",
            department_code="software_team",
            designation_raw="Developer",
            email="emp1@nakshatech.local",
            email_normalized="emp1@nakshatech.local",
            employment_status="active",
            linked_user_id=u1.id,
            source_batch_id="test-batch-1",
        )
        emp2 = EmployeeMaster(
            access_card_no="AC-SW-002",
            access_card_no_normalized="acsw002",
            employee_number="NT-SW-002",
            employee_number_normalized="ntsw002",
            employee_name="Employee Two",
            phone="9999999902",
            phone_normalized="9999999902",
            department_raw="Software Team",
            department_code="software_team",
            designation_raw="Developer",
            email="emp2@nakshatech.local",
            email_normalized="emp2@nakshatech.local",
            employment_status="active",
            linked_user_id=u2.id,
            source_batch_id="test-batch-1",
        )
        db.add_all([emp1, emp2])
        db.flush()

        mgr_token = issue_test_session(db, mgr)
        u1_token = issue_test_session(db, u1)
        u2_token = issue_test_session(db, u2)
        emp1_id, emp2_id = emp1.id, emp2.id
        db.commit()

    mgr_headers = {"Authorization": f"Bearer {mgr_token}"}
    u1_headers = {"Authorization": f"Bearer {u1_token}"}
    u2_headers = {"Authorization": f"Bearer {u2_token}"}

    with TestClient(app) as client:
        # 1. Create internal project
        r = client.post(
            "/api/team-projects/internal",
            headers=mgr_headers,
            json={
                "name": "Internal Rework QA Project",
                "department": "software_team",
                "scope": "Build and verify internal module",
                "start_date": today.isoformat(),
                "due_date": due,
                "priority": "high",
            },
        )
        assert r.status_code == 200, r.text
        cid = r.json()["id"]

        # 2. Add two tasks assigned to emp1
        t1 = client.post(
            f"/api/team-projects/contributions/{cid}/tasks",
            headers=mgr_headers,
            json={"title": "Auth Module", "employee_id": emp1_id, "due_date": due},
        )
        assert t1.status_code == 200, t1.text
        t1_id = t1.json()["id"]

        t2 = client.post(
            f"/api/team-projects/contributions/{cid}/tasks",
            headers=mgr_headers,
            json={"title": "UI Polish", "employee_id": emp1_id, "due_date": due},
        )
        assert t2.status_code == 200, t2.text
        t2_id = t2.json()["id"]

        # 3. emp1 completes Task 1 -> progress should become 50%
        my1 = client.get("/api/team-projects/my-tasks", headers=u1_headers)
        assert my1.status_code == 200, my1.text
        assert len(my1.json()) == 2
        t1_version = next(x["version"] for x in my1.json() if x["id"] == t1_id)

        done1 = client.patch(
            f"/api/team-projects/my-tasks/{t1_id}",
            headers=u1_headers,
            json={"status": "completed", "version": t1_version, "reason": ""},
        )
        assert done1.status_code == 200, done1.text

        det = client.get(f"/api/team-projects/contributions/{cid}", headers=mgr_headers)
        assert det.status_code == 200
        assert det.json()["contribution"]["progress"] == 50.0
        t1_ver_after_done = next(x["version"] for x in det.json()["tasks"] if x["id"] == t1_id)

        # 4. Rework without reason must fail (422)
        bad_rework = client.post(
            f"/api/team-projects/contributions/{cid}/tasks/{t1_id}/rework",
            headers=mgr_headers,
            json={"version": t1_ver_after_done, "reason": "", "employee_id": emp2_id},
        )
        assert bad_rework.status_code == 422

        # 5. Manager sends Task 1 for rework and reassigns to emp2
        rework_res = client.post(
            f"/api/team-projects/contributions/{cid}/tasks/{t1_id}/rework",
            headers=mgr_headers,
            json={
                "version": t1_ver_after_done,
                "reason": "Missing validation and tests",
                "employee_id": emp2_id,
            },
        )
        assert rework_res.status_code == 200, rework_res.text
        body = rework_res.json()
        assert body["status"] == "rework"
        assert body["employee_id"] == emp2_id
        assert body["rework_reason"] == "Missing validation and tests"
        assert body["rework_count"] == 1
        assert body["completed_at"] is None

        # 6. Progress drops back to 0%
        det2 = client.get(f"/api/team-projects/contributions/{cid}", headers=mgr_headers)
        assert det2.status_code == 200
        assert det2.json()["contribution"]["progress"] == 0.0

        # 7. emp1 no longer sees Task 1; emp2 sees Task 1 in rework with feedback
        u1_tasks = client.get("/api/team-projects/my-tasks", headers=u1_headers).json()
        assert [x["id"] for x in u1_tasks] == [t2_id]

        u2_tasks = client.get("/api/team-projects/my-tasks", headers=u2_headers).json()
        assert len(u2_tasks) == 1
        assert u2_tasks[0]["id"] == t1_id
        assert u2_tasks[0]["status"] == "rework"
        assert u2_tasks[0]["rework_reason"] == "Missing validation and tests"
        assert u2_tasks[0]["rework_count"] == 1

        # 8. emp2 completes Task 1 -> progress goes back to 50% and rework_count stays 1
        done_emp2 = client.patch(
            f"/api/team-projects/my-tasks/{t1_id}",
            headers=u2_headers,
            json={"status": "completed", "version": u2_tasks[0]["version"], "reason": ""},
        )
        assert done_emp2.status_code == 200, done_emp2.text

        det3 = client.get(f"/api/team-projects/contributions/{cid}", headers=mgr_headers)
        assert det3.status_code == 200
        assert det3.json()["contribution"]["progress"] == 50.0
        t1_final = next(x for x in det3.json()["tasks"] if x["id"] == t1_id)
        assert t1_final["rework_count"] == 1
        assert t1_final["employee_id"] == emp2_id

        # 9. Edit endpoint also supports rework with required reason
        t2_ver = next(x["version"] for x in det3.json()["tasks"] if x["id"] == t2_id)
        edit_no_reason = client.patch(
            f"/api/team-projects/contributions/{cid}/tasks/{t2_id}",
            headers=mgr_headers,
            json={
                "title": "UI Polish",
                "employee_id": emp1_id,
                "due_date": due,
                "status": "rework",
                "version": t2_ver,
                "reason": "",
            },
        )
        assert edit_no_reason.status_code == 422

        edit_rework = client.patch(
            f"/api/team-projects/contributions/{cid}/tasks/{t2_id}",
            headers=mgr_headers,
            json={
                "title": "UI Polish",
                "employee_id": emp1_id,
                "due_date": due,
                "status": "rework",
                "version": t2_ver,
                "reason": "Fix alignment",
            },
        )
        assert edit_rework.status_code == 200, edit_rework.text
        assert edit_rework.json()["status"] == "rework"
        assert edit_rework.json()["rework_count"] == 1
