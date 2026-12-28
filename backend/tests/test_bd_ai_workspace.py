"""BD AI intelligent workspace tests.

Covers the project-wise persistent workspace, the interactive conversation,
employee recommendation versions, manager sharing/approval through the
EXISTING submission endpoints, cross-project isolation and provider
failure handling. External AI calls are always mocked.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

os.environ.setdefault(
    "TOTP_ENCRYPTION_KEY",
    "bd-ai-workspace-totp-secret-32-char",
)

from fastapi import HTTPException  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import select  # noqa: E402

from app.core.database import SessionLocal  # noqa: E402
from app.core.departments import (  # noqa: E402
    TECHNICAL_PM_ROLES,
    pm_role_for_department,
)
from auth_helpers import issue_test_session  # noqa: E402
from app.main import app  # noqa: E402
from app.models.entities import User  # noqa: E402
from app.modules.bd_ai import workspace_router  # noqa: E402
from app.modules.bd_ai.providers import (  # noqa: E402
    Provider,
    validate_structured_response,
)
from app.modules.bd_ai.submission_models import BDAISubmission  # noqa: E402
from app.modules.bd_ai.workspace_models import (  # noqa: E402
    BDAIDocument,
    BDAIRecommendationVersion,
    BDAIWorkspace,
    BDAIWorkspaceParticipant,
)
from app.modules.bd_ai.workspace_schemas import (  # noqa: E402
    BDAIWorkspaceAnalysis,
)
from app.modules.notifications.models import GlobalNotification  # noqa: E402


pytestmark = pytest.mark.usefixtures("isolated_application_database")


# --------------------------------------------------
# Fixtures and helpers
# --------------------------------------------------

def _make_user(db, email: str, role: str) -> User:
    row = User(
        email=email,
        full_name=email.split("@", 1)[0],
        password_hash="test-only",
        role=role,
        branch="Head Office",
        email_verified=True,
        account_status="active",
        is_active=True,
    )
    db.add(row)
    db.flush()
    return row


def _auth(user: User) -> dict[str, str]:
    with SessionLocal() as db:
        token = issue_test_session(db, user)
        db.commit()
    return {"Authorization": f"Bearer {token}"}


REQUIREMENTS = (
    "Client requires corridor topographic survey and LiDAR capture "
    "for a 12 km highway stretch with LOD deliverables."
)


# Deterministic AI fixture. Every key is a real field of
# BDAIWorkspaceAnalysis. ``capability_not_verified`` keeps the analysis
# honest until an authorised admin records a verified capability.
ANALYSIS: dict = {
    "conversation_reply": "Initial analysis generated for the corridor scope.",
    "project_summary": "Corridor survey and LiDAR capture for a highway.",
    "project_objective": "Produce a verified corridor dataset for design.",
    "scope_of_work": "12 km corridor topographic survey and point cloud.",
    "technical_specifications": ["20 cm RMSE vertical accuracy"],
    "confirmed_requirements": [
        {"text": "12 km corridor length", "source": "Client email"}
    ],
    "missing_information": [],
    "clarification_questions": [],
    "primary_department_code": "survey",
    "supporting_department_codes": ["lidar"],
    "department_responsibilities": [
        {
            "department_code": "survey",
            "responsibilities": ["Corridor control and detail survey"],
            "required_inputs": ["Control points"],
            "expected_outputs": ["Topographic plan"],
        }
    ],
    "execution_sequence": ["survey"],
    "interdepartmental_dependencies": [
        {"department_codes": ["lidar"], "description": "Point cloud delivery"}
    ],
    "parallel_activities": [],
    "technical_methodology": ["DGPS traverse"],
    "software_recommendations": ["Civil 3D"],
    "equipment_recommendations": ["RTK receiver"],
    "required_input_data": ["Control points"],
    "expected_deliverables": ["Topographic plan", "LOD2 models"],
    "quality_control_requirements": ["Independent check"],
    "acceptance_criteria": ["20 cm RMSE"],
    "project_constraints": ["Monsoon working window"],
    "potential_risks": ["Right-of-way access restrictions"],
    "capability_assessments": [
        {
            "requirement": "Corridor topographic survey",
            "department_code": "survey",
            "status": "capability_not_verified",
            "explanation": "No verified capability record yet.",
            "verification_required": "Confirm before relying on this.",
        }
    ],
    "potential_outsourcing": [],
    "assumptions": ["No land acquisition is required"],
    "document_references": [],
}


class _AIStub:
    """Mock replacement for ``generate_workspace_analysis``."""

    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.analysis: dict = dict(ANALYSIS)

    async def generate(self, prompt_data: dict) -> BDAIWorkspaceAnalysis:
        self.calls.append(prompt_data)
        return BDAIWorkspaceAnalysis.model_validate(self.analysis)


@pytest.fixture()
def ai(monkeypatch) -> _AIStub:
    stub = _AIStub()
    monkeypatch.setattr(
        workspace_router, "generate_workspace_analysis", stub.generate
    )
    monkeypatch.setattr(
        workspace_router, "enforce_bd_ai_rate_limit", lambda user: None
    )
    return stub


@pytest.fixture()
def store_patch(monkeypatch) -> None:
    monkeypatch.setattr(
        workspace_router,
        "store_workspace_document",
        lambda workspace_id, *, filename, data, mime_type: (
            f"bd-ai-workspaces/{workspace_id}/test-object"
        ),
    )
    monkeypatch.setattr(
        workspace_router,
        "delete_workspace_document_object",
        lambda storage_key: None,
    )

    def _stream(storage_key: str):
        def iterator():
            yield b"stored document bytes"

        return iterator

    monkeypatch.setattr(
        workspace_router, "stream_workspace_document", _stream
    )


@pytest.fixture()
def bd_users():
    with SessionLocal() as db:
        manager = _make_user(db, "bd.ws.manager@nakshatech.com", "bd")
        employee = _make_user(
            db, "bd.ws.employee@nakshatech.com", "bd_employee"
        )
        other = _make_user(db, "bd.ws.other@nakshatech.com", "bd_employee")
        third = _make_user(db, "bd.ws.third@nakshatech.com", "bd_employee")
        admin = _make_user(db, "admin.ws@nakshatech.com", "admin")
        outsider = _make_user(db, "general.ws@nakshatech.com", "employee")
        pm = _make_user(
            db,
            "pm.survey.ws@nakshatech.com",
            pm_role_for_department("survey"),
        )
        db.commit()
        yield SimpleNamespace(
            manager=manager,
            employee=employee,
            other=other,
            third=third,
            admin=admin,
            outsider=outsider,
            pm=pm,
        )


def _create_workspace(client, auth, **overrides) -> dict:
    payload = {
        "title": "Highway Corridor Survey",
        "client_name": "Acme Infra",
        "project_reference": "ACM-2026-014",
        "requirements": REQUIREMENTS,
        "department_code": "survey",
        "ai_consent": True,
    }
    payload.update(overrides)
    response = client.post(
        "/api/bd-ai/workspaces", json=payload, headers=auth
    )
    assert response.status_code == 201, response.text
    return response.json()


def _analyse(client, auth, workspace_id, message="") -> dict:
    response = client.post(
        f"/api/bd-ai/workspaces/{workspace_id}/analyse",
        json={"message": message},
        headers=auth,
    )
    assert response.status_code == 200, response.text
    return response.json()


# --------------------------------------------------
# Workspace lifecycle and persistence
# --------------------------------------------------

def test_workspace_is_created_persisted_and_reopened(bd_users, ai):
    auth = _auth(bd_users.employee)

    with TestClient(app) as client:
        created = _create_workspace(client, auth)
        workspace_id = created["id"]
        assert created["owner_user_id"] == bd_users.employee.id
        assert created["department_code"] == "survey"
        assert created["submission_id"] is None

        listing = client.get("/api/bd-ai/workspaces", headers=auth)
        assert listing.status_code == 200
        body = listing.json()
        assert body["total"] == 1
        assert body["items"][0]["id"] == workspace_id
        assert body["items"][0]["message_count"] == 1

    # A brand new client session (simulating an application restart) can
    # reopen the same workspace with its conversation intact.
    with TestClient(app) as client:
        detail = client.get(
            f"/api/bd-ai/workspaces/{workspace_id}", headers=auth
        )
        assert detail.status_code == 200
        payload = detail.json()
        assert payload["workspace"]["title"] == "Highway Corridor Survey"
        assert payload["requirements_text"] == REQUIREMENTS
        assert payload["ai_consent"] is True
        assert payload["is_owner"] is True
        assert len(payload["messages"]) == 1
        assert "Client requirements recorded" in payload["messages"][0]["content"]
        assert payload["documents"] == []
        assert payload["versions"] == []
        assert payload["current_analysis"] is None
        assert payload["submission"] is None

    with SessionLocal() as db:
        row = db.get(BDAIWorkspace, workspace_id)
        assert row is not None
        assert row.owner_user_id == bd_users.employee.id
        assert row.ai_consent is True


def test_analysis_is_structured_persistent_and_versioned(bd_users, ai):
    auth = _auth(bd_users.employee)

    with TestClient(app) as client:
        workspace = _create_workspace(client, auth)
        result = _analyse(client, auth, workspace["id"])

        assert result["version"] == 1
        analysis = result["analysis"]
        assert analysis["primary_department_code"] == "survey"
        assert analysis["confirmed_requirements"][0]["source"] == "Client email"
        assert analysis["capability_assessments"][0]["status"] in {
            "available_internally",
            "partially_available",
            "capability_not_verified",
            "potential_external_requirement",
        }
        assert result["ai_message"]["kind"] == "analysis"
        assert result["ai_message"]["sender_type"] == "ai"

        # The analysis survives a new session.
        detail = client.get(
            f"/api/bd-ai/workspaces/{workspace['id']}", headers=auth
        ).json()
        assert detail["current_analysis"]["project_objective"]
        assert detail["original_ai_analysis"]["project_objective"]
        assert detail["current_version"] == 1
        assert detail["current_source"] == "ai"
        assert [v["version_number"] for v in detail["versions"]] == [1]
        assert detail["versions"][0]["source"] == "ai"

    with SessionLocal() as db:
        versions = db.scalars(select(BDAIRecommendationVersion)).all()
        assert len(versions) == 1
        assert versions[0].source == "ai"


def test_conversation_context_is_never_restarted(bd_users, ai):
    auth = _auth(bd_users.employee)

    with TestClient(app) as client:
        workspace = _create_workspace(client, auth)
        first = _analyse(
            client, auth, workspace["id"], message="Add a geotech package."
        )
        assert first["user_message"]["content"] == "Add a geotech package."

        posted = client.post(
            f"/api/bd-ai/workspaces/{workspace['id']}/messages",
            json={"content": "The client also needs drainage drawings."},
            headers=auth,
        )
        assert posted.status_code == 200, posted.text

        second = _analyse(
            client, auth, workspace["id"], message="Please re-check scope."
        )
        assert second["version"] == 2

        detail = client.get(
            f"/api/bd-ai/workspaces/{workspace['id']}", headers=auth
        ).json()
        assert len(detail["messages"]) == 6
        assert [m["kind"] for m in detail["messages"]] == [
            "message",
            "message",
            "analysis",
            "message",
            "message",
            "analysis",
        ]

    # First prompt: only the recorded requirements message.
    first_prompt = ai.calls[0]
    assert first_prompt["previous_analysis"] is None
    assert first_prompt["new_message_from_bd"] == "Add a geotech package."
    assert any(
        "Client requirements recorded" in item["content"]
        for item in first_prompt["conversation"]
    )

    # Second prompt: full conversation history plus the previous analysis.
    second_prompt = ai.calls[1]
    contents = [item["content"] for item in second_prompt["conversation"]]
    assert any("Add a geotech package." in text for text in contents)
    assert any("drainage drawings" in text for text in contents)
    assert second_prompt["new_message_from_bd"] == "Please re-check scope."
    assert second_prompt["previous_analysis"] is not None
    assert second_prompt["previous_analysis"]["project_objective"]
    assert "Update the previous analysis" in second_prompt["task"]


def test_uploaded_documents_reach_the_analysis_prompt(
    bd_users, ai, store_patch
):
    auth = _auth(bd_users.employee)

    with TestClient(app) as client:
        workspace = _create_workspace(client, auth)

        uploaded = client.post(
            f"/api/bd-ai/workspaces/{workspace['id']}/documents",
            files={
                "file": (
                    "site-notes.txt",
                    b"Control points at chainage 0.",
                    "text/plain",
                )
            },
            headers=auth,
        )
        assert uploaded.status_code == 201, uploaded.text
        assert uploaded.json()["extraction"]["status"] == "processed"

        _analyse(client, auth, workspace["id"])

    documents = ai.calls[-1]["uploaded_documents"]
    assert [item["filename"] for item in documents] == ["site-notes.txt"]
    assert "Control points" in documents[0]["text"]
    assert documents[0]["status"] == "processed"

    with SessionLocal() as db:
        assert db.scalar(select(BDAIDocument)) is not None


# --------------------------------------------------
# Cross-project isolation
# --------------------------------------------------

def test_workspaces_are_isolated_per_project(bd_users, ai, store_patch):
    owner_auth = _auth(bd_users.employee)
    other_auth = _auth(bd_users.other)

    with TestClient(app) as client:
        one = _create_workspace(client, owner_auth, title="Project One")
        two = _create_workspace(client, owner_auth, title="Project Two")

        _analyse(client, owner_auth, one["id"], message="Project one only.")

        client.post(
            f"/api/bd-ai/workspaces/{one['id']}/documents",
            files={"file": ("one.txt", b"project one document", "text/plain")},
            headers=owner_auth,
        )

        detail_one = client.get(
            f"/api/bd-ai/workspaces/{one['id']}", headers=owner_auth
        ).json()
        detail_two = client.get(
            f"/api/bd-ai/workspaces/{two['id']}", headers=owner_auth
        ).json()

        assert detail_one["current_analysis"] is not None
        assert detail_two["current_analysis"] is None
        assert detail_two["documents"] == []
        assert len(detail_two["messages"]) == 1
        assert all(
            "Project one only" not in message["content"]
            for message in detail_two["messages"]
        )

        # An unrelated employee can reach neither project nor its document.
        document_id = detail_one["documents"][0]["id"]
        assert (
            client.get(
                f"/api/bd-ai/workspaces/{one['id']}", headers=other_auth
            ).status_code
            == 404
        )
        assert (
            client.get(
                f"/api/bd-ai/workspaces/{one['id']}/documents/{document_id}",
                headers=other_auth,
            ).status_code
            == 404
        )
        assert (
            client.get(
                f"/api/bd-ai/workspaces/{one['id']}/documents/"
                f"{document_id}/content",
                headers=other_auth,
            ).status_code
            == 404
        )
        assert (
            client.post(
                f"/api/bd-ai/workspaces/{one['id']}/messages",
                json={"content": "hello"},
                headers=other_auth,
            ).status_code
            == 404
        )
        assert (
            client.post(
                f"/api/bd-ai/workspaces/{one['id']}/analyse",
                json={},
                headers=other_auth,
            ).status_code
            == 404
        )
        assert (
            client.post(
                f"/api/bd-ai/workspaces/{one['id']}/submit",
                json={"human_verified": True},
                headers=other_auth,
            ).status_code
            == 404
        )

        # The other employee's own list stays empty.
        listing = client.get("/api/bd-ai/workspaces", headers=other_auth)
        assert listing.json()["items"] == []


# --------------------------------------------------
# Employee recommendation versions
# --------------------------------------------------

def test_employee_modification_preserves_the_original_ai_version(
    bd_users, ai
):
    owner_auth = _auth(bd_users.employee)
    manager_auth = _auth(bd_users.manager)

    with TestClient(app) as client:
        workspace = _create_workspace(client, owner_auth)
        _analyse(client, owner_auth, workspace["id"])

        response = client.post(
            f"/api/bd-ai/workspaces/{workspace['id']}/recommendation",
            json={
                "expected_version": 1,
                "analysis": {
                    **ANALYSIS,
                    "conversation_reply": "Employee revised the scope.",
                },
                "remarks": "LiDAR optional after site visit.",
            },
            headers=owner_auth,
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["version"] == 2
        assert body["recommendation"]["source"] == "employee"
        assert body["recommendation"]["remarks"] == (
            "LiDAR optional after site visit."
        )
        assert body["analysis"]["conversation_reply"] == (
            "Employee revised the scope."
        )

        detail = client.get(
            f"/api/bd-ai/workspaces/{workspace['id']}", headers=manager_auth
        ).json()
        assert detail["current_source"] == "employee"
        assert detail["current_version"] == 2
        # The original AI output is immutable and still available.
        assert detail["original_ai_analysis"]["conversation_reply"] == (
            "Initial analysis generated for the corridor scope."
        )
        assert [v["source"] for v in detail["versions"]] == ["ai", "employee"]

    with SessionLocal() as db:
        versions = db.scalars(
            select(BDAIRecommendationVersion).order_by(
                BDAIRecommendationVersion.version_number
            )
        ).all()
        assert [v.version_number for v in versions] == [1, 2]
        assert [v.source for v in versions] == ["ai", "employee"]


def test_stale_expected_version_is_rejected_with_conflict(bd_users, ai):
    auth = _auth(bd_users.employee)

    with TestClient(app) as client:
        workspace = _create_workspace(client, auth)
        _analyse(client, auth, workspace["id"])

        url = f"/api/bd-ai/workspaces/{workspace['id']}/recommendation"

        first = client.post(
            url,
            json={"expected_version": 1, "analysis": ANALYSIS},
            headers=auth,
        )
        assert first.status_code == 200

        stale = client.post(
            url,
            json={"expected_version": 1, "analysis": ANALYSIS},
            headers=auth,
        )
        assert stale.status_code == 409

        current = client.post(
            url,
            json={"expected_version": 2, "analysis": ANALYSIS},
            headers=auth,
        )
        assert current.status_code == 200
        assert current.json()["version"] == 3

    with SessionLocal() as db:
        versions = db.scalars(select(BDAIRecommendationVersion)).all()
        assert len(versions) == 3


def test_recommendation_update_before_first_analysis(bd_users, ai):
    auth = _auth(bd_users.employee)

    with TestClient(app) as client:
        workspace = _create_workspace(client, auth)
        response = client.post(
            f"/api/bd-ai/workspaces/{workspace['id']}/recommendation",
            json={"expected_version": 0, "analysis": ANALYSIS},
            headers=auth,
        )
        assert response.status_code == 200, response.text
        assert response.json()["version"] == 1

        detail = client.get(
            f"/api/bd-ai/workspaces/{workspace['id']}", headers=auth
        ).json()
        assert detail["current_source"] == "employee"
        assert detail["original_ai_analysis"] is None


# --------------------------------------------------
# Manager sharing
# --------------------------------------------------

def test_manager_shares_with_multiple_employees_with_remarks(
    bd_users, ai
):
    manager_auth = _auth(bd_users.manager)
    other_auth = _auth(bd_users.other)
    third_auth = _auth(bd_users.third)

    with TestClient(app) as client:
        workspace = _create_workspace(client, _auth(bd_users.employee))

        eligible = client.get(
            "/api/bd-ai/workspaces/eligible-employees", headers=manager_auth
        )
        assert eligible.status_code == 200
        eligible_ids = {row["id"] for row in eligible.json()["items"]}
        assert bd_users.employee.id in eligible_ids
        assert bd_users.other.id in eligible_ids
        assert bd_users.third.id in eligible_ids

        response = client.post(
            f"/api/bd-ai/workspaces/{workspace['id']}/share",
            json={
                "user_ids": [bd_users.other.id, bd_users.third.id],
                "remarks": "Please validate the LiDAR scope.",
                "clarification": "Is LiDAR budgeted by the client?",
            },
            headers=manager_auth,
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["remarks"] == "Please validate the LiDAR scope."
        assert body["clarification"] == "Is LiDAR budgeted by the client?"
        assert len(body["participants"]) == 2
        assert {row["user_id"] for row in body["shared"]} == {
            bd_users.other.id,
            bd_users.third.id,
        }

        # Both employees now see the workspace.
        for auth in (other_auth, third_auth):
            listing = client.get("/api/bd-ai/workspaces", headers=auth)
            assert [row["id"] for row in listing.json()["items"]] == [
                workspace["id"]
            ]

        detail = client.get(
            f"/api/bd-ai/workspaces/{workspace['id']}", headers=other_auth
        ).json()
        share_messages = [
            message
            for message in detail["messages"]
            if message["kind"] == "share"
        ]
        assert len(share_messages) == 1
        assert "Remarks: Please validate the LiDAR scope." in (
            share_messages[0]["content"]
        )
        assert "Clarification required: Is LiDAR budgeted by the client?" in (
            share_messages[0]["content"]
        )

        # Sharing an unknown id is rejected.
        invalid = client.post(
            f"/api/bd-ai/workspaces/{workspace['id']}/share",
            json={"user_ids": [999999]},
            headers=manager_auth,
        )
        assert invalid.status_code == 422

    with SessionLocal() as db:
        notifications = db.scalars(
            select(GlobalNotification).where(
                GlobalNotification.event_type == "bd_ai.workspace_shared"
            )
        ).all()
        assert {row.recipient_user_id for row in notifications} == {
            bd_users.other.id,
            bd_users.third.id,
        }


def test_only_manager_can_share_and_only_owner_can_modify(
    bd_users, ai
):
    employee_auth = _auth(bd_users.employee)
    manager_auth = _auth(bd_users.manager)
    other_auth = _auth(bd_users.other)

    with TestClient(app) as client:
        workspace = _create_workspace(client, employee_auth)
        _analyse(client, employee_auth, workspace["id"])

        # Employees cannot share workspaces.
        denied = client.post(
            f"/api/bd-ai/workspaces/{workspace['id']}/share",
            json={"user_ids": [bd_users.other.id]},
            headers=employee_auth,
        )
        assert denied.status_code == 403

        # The manager cannot edit the employee recommendation.
        manager_edit = client.post(
            f"/api/bd-ai/workspaces/{workspace['id']}/recommendation",
            json={"expected_version": 1, "analysis": ANALYSIS},
            headers=manager_auth,
        )
        assert manager_edit.status_code == 403

        # The manager cannot edit workspace metadata either.
        manager_patch = client.patch(
            f"/api/bd-ai/workspaces/{workspace['id']}",
            json={"title": "Renamed by manager"},
            headers=manager_auth,
        )
        assert manager_patch.status_code == 403

        # A participant without ownership cannot submit.
        client.post(
            f"/api/bd-ai/workspaces/{workspace['id']}/share",
            json={"user_ids": [bd_users.other.id]},
            headers=manager_auth,
        )
        participant_submit = client.post(
            f"/api/bd-ai/workspaces/{workspace['id']}/submit",
            json={"human_verified": True},
            headers=other_auth,
        )
        assert participant_submit.status_code == 403

        # The owner can still submit.
        own_submit = client.post(
            f"/api/bd-ai/workspaces/{workspace['id']}/submit",
            json={"human_verified": True},
            headers=employee_auth,
        )
        assert own_submit.status_code == 201, own_submit.text


# --------------------------------------------------
# Existing manager approval workflow
# --------------------------------------------------

def _submit(client, auth, workspace_id, **extra) -> dict:
    payload = {"human_verified": True, **extra}
    response = client.post(
        f"/api/bd-ai/workspaces/{workspace_id}/submit",
        json=payload,
        headers=auth,
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_submit_uses_the_existing_manager_approval_workflow(bd_users, ai):
    employee_auth = _auth(bd_users.employee)
    manager_auth = _auth(bd_users.manager)

    with TestClient(app) as client:
        workspace = _create_workspace(client, employee_auth)
        _analyse(client, employee_auth, workspace["id"])

        submitted = _submit(client, employee_auth, workspace["id"])
        assert submitted["workflow_action"] == "submitted"
        assert submitted["status"] == "pending_review"
        assert submitted["department"] == "Survey"
        submission_id = submitted["id"]

        detail = client.get(
            f"/api/bd-ai/workspaces/{workspace['id']}", headers=employee_auth
        ).json()
        assert detail["submission"]["status"] == "pending_review"
        assert detail["submission"]["id"] == submission_id

        approved = client.post(
            f"/api/bd-ai/manager/submissions/{submission_id}/approve",
            json={"expected_revision": 1},
            headers=manager_auth,
        )
        assert approved.status_code == 200, approved.text
        assert approved.json()["status"] == "approved"

        detail = client.get(
            f"/api/bd-ai/workspaces/{workspace['id']}", headers=manager_auth
        ).json()
        assert detail["submission"]["status"] == "approved"
        # Approving never touches the workspace AI analysis.
        assert detail["current_analysis"]["project_objective"]
        assert detail["original_ai_analysis"]["project_objective"]

    with SessionLocal() as db:
        row = db.get(BDAISubmission, submission_id)
        assert row is not None
        assert row.status == "approved"
        assert row.manager_user_id == bd_users.manager.id


def test_manager_return_and_employee_resubmit(bd_users, ai):
    employee_auth = _auth(bd_users.employee)
    manager_auth = _auth(bd_users.manager)

    with TestClient(app) as client:
        workspace = _create_workspace(client, employee_auth)
        _analyse(client, employee_auth, workspace["id"])

        submitted = _submit(client, employee_auth, workspace["id"])
        submission_id = submitted["id"]

        returned = client.post(
            f"/api/bd-ai/manager/submissions/{submission_id}/return",
            json={
                "expected_revision": 1,
                "note": "Clarify the LiDAR scope before approval.",
            },
            headers=manager_auth,
        )
        assert returned.status_code == 200, returned.text
        assert returned.json()["status"] == "returned"

        second = _submit(
            client,
            employee_auth,
            workspace["id"],
            revision_note="Clarified the LiDAR scope.",
        )
        assert second["workflow_action"] == "resubmitted"
        assert second["status"] == "pending_review"
        assert second["revision_number"] == 2

    with SessionLocal() as db:
        row = db.get(BDAISubmission, submission_id)
        assert row is not None
        assert row.status == "pending_review"
        assert row.current_revision == 2

    # Returning without manager remarks keeps the existing validation.
    with TestClient(app) as client:
        rejected = client.post(
            f"/api/bd-ai/manager/submissions/{submission_id}/return",
            json={"expected_revision": 2, "note": ""},
            headers=manager_auth,
        )
        assert rejected.status_code == 422


def test_submit_without_analysis_or_consent_is_rejected(bd_users, ai):
    auth = _auth(bd_users.employee)

    with TestClient(app) as client:
        workspace = _create_workspace(client, auth)

        no_analysis = client.post(
            f"/api/bd-ai/workspaces/{workspace['id']}/submit",
            json={"human_verified": True},
            headers=auth,
        )
        assert no_analysis.status_code == 409
        assert "AI analysis" in no_analysis.json()["detail"]

        no_verification = client.post(
            f"/api/bd-ai/workspaces/{workspace['id']}/submit",
            json={"human_verified": False},
            headers=auth,
        )
        assert no_verification.status_code == 422

        consent = client.post(
            "/api/bd-ai/workspaces",
            json={
                "title": "No consent",
                "client_name": "Acme Infra",
                "project_reference": "ACM-2026-015",
                "requirements": REQUIREMENTS,
                "ai_consent": False,
            },
            headers=auth,
        )
        assert consent.status_code == 422
        assert "AI provider" in consent.json()["detail"]


def test_no_department_pm_is_ever_notified_by_the_bd_workflow(
    bd_users, ai
):
    employee_auth = _auth(bd_users.employee)
    manager_auth = _auth(bd_users.manager)

    with TestClient(app) as client:
        workspace = _create_workspace(client, employee_auth)
        _analyse(client, employee_auth, workspace["id"])
        _submit(client, employee_auth, workspace["id"])

        detail = client.get(
            f"/api/bd-ai/workspaces/{workspace['id']}", headers=employee_auth
        ).json()
        submission_id = detail["submission"]["id"]

        client.post(
            f"/api/bd-ai/manager/submissions/{submission_id}/approve",
            json={"expected_revision": 1},
            headers=manager_auth,
        )

    with SessionLocal() as db:
        notifications = db.scalars(select(GlobalNotification)).all()
        assert notifications, "The workflow must notify manager and employee"

        recipients = {row.recipient_user_id for row in notifications}
        assert bd_users.pm.id not in recipients
        assert bd_users.outsider.id not in recipients

        for row in notifications:
            assert row.event_type.startswith("bd_ai."), row.event_type
            assert row.recipient_role not in TECHNICAL_PM_ROLES, row.event_type
            assert row.recipient_user_id in {
                bd_users.employee.id,
                bd_users.manager.id,
            }

        # The technical PM account never becomes a participant either.
        participant_ids = {
            row.user_id
            for row in db.scalars(select(BDAIWorkspaceParticipant)).all()
        }
        assert bd_users.pm.id not in participant_ids


# --------------------------------------------------
# Provider failure handling
# --------------------------------------------------

def test_provider_failure_returns_503_and_keeps_the_workspace_clean(
    bd_users, monkeypatch
):
    async def _unavailable(prompt_data):
        raise HTTPException(
            status_code=503,
            detail="All BD AI providers are temporarily unavailable.",
        )

    monkeypatch.setattr(
        workspace_router, "generate_workspace_analysis", _unavailable
    )
    monkeypatch.setattr(
        workspace_router, "enforce_bd_ai_rate_limit", lambda user: None
    )

    auth = _auth(bd_users.employee)

    with TestClient(app) as client:
        workspace = _create_workspace(client, auth)
        response = client.post(
            f"/api/bd-ai/workspaces/{workspace['id']}/analyse",
            json={},
            headers=auth,
        )
        assert response.status_code == 503

        detail = client.get(
            f"/api/bd-ai/workspaces/{workspace['id']}", headers=auth
        ).json()
        assert detail["current_analysis"] is None
        assert detail["versions"] == []

    with SessionLocal() as db:
        assert db.scalars(select(BDAIRecommendationVersion)).all() == []
        row = db.get(BDAIWorkspace, workspace["id"])
        assert row is not None
        assert row.current_version == 0


def test_invalid_provider_output_returns_502(bd_users, ai, monkeypatch):
    async def _invalid(prompt_data):
        # Exactly what the provider layer raises when the payload does
        # not match the workspace analysis contract.
        raise HTTPException(
            status_code=502,
            detail="AI returned an invalid analysis response.",
        )

    monkeypatch.setattr(
        workspace_router, "generate_workspace_analysis", _invalid
    )

    auth = _auth(bd_users.employee)

    with TestClient(app) as client:
        workspace = _create_workspace(client, auth)
        response = client.post(
            f"/api/bd-ai/workspaces/{workspace['id']}/analyse",
            json={},
            headers=auth,
        )
        assert response.status_code == 502

    with SessionLocal() as db:
        assert db.scalars(select(BDAIRecommendationVersion)).all() == []


def test_structured_response_validation_rejects_malformed_payloads():
    class _Response:
        def __init__(self, payload) -> None:
            self._payload = payload

        def json(self):
            return self._payload

    provider = Provider(name="gemini", model="test-model", api_key="x")

    # Missing mandatory fields.
    with pytest.raises(HTTPException) as excinfo:
        validate_structured_response(
            provider,
            _Response({"project_objective": "only one field"}),
            BDAIWorkspaceAnalysis,
        )
    assert excinfo.value.status_code == 502

    # Non-object payload.
    with pytest.raises(HTTPException) as excinfo:
        validate_structured_response(
            provider,
            _Response(["not", "an", "object"]),
            BDAIWorkspaceAnalysis,
        )
    assert excinfo.value.status_code == 502


# --------------------------------------------------
# Access control
# --------------------------------------------------

def test_unauthenticated_and_non_bd_access_is_denied(bd_users):
    employee_auth = _auth(bd_users.employee)
    outsider_auth = _auth(bd_users.outsider)
    workspace_payload = {
        "title": "Blocked",
        "client_name": "Acme Infra",
        "project_reference": "ACM-2026-016",
        "requirements": REQUIREMENTS,
        "ai_consent": True,
    }

    with TestClient(app) as client:
        anonymous = client.get("/api/bd-ai/workspaces")
        assert anonymous.status_code == 401

        for method, path in (
            ("GET", "/api/bd-ai/workspaces"),
            ("POST", "/api/bd-ai/workspaces"),
            ("GET", "/api/bd-ai/departments"),
        ):
            response = client.request(
                method,
                path,
                headers=outsider_auth,
                json=workspace_payload if method == "POST" else None,
            )
            assert response.status_code == 403, (path, response.text)

        # Capability administration is admin-equivalent only.
        capability = client.put(
            "/api/bd-ai/departments/survey/capability",
            json={"services": ["Corridor survey"], "is_active": True},
            headers=employee_auth,
        )
        assert capability.status_code == 403

        # A workspace is unreachable without a session.
        created = _create_workspace(client, employee_auth)
        anonymous_detail = client.get(
            f"/api/bd-ai/workspaces/{created['id']}"
        )
        assert anonymous_detail.status_code == 401

        anonymous_analyse = client.post(
            f"/api/bd-ai/workspaces/{created['id']}/analyse", json={}
        )
        assert anonymous_analyse.status_code == 401
