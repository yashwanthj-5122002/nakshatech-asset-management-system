"""ChatGPT-style BD AI conversation tests.

Covers draft conversations without a registration form, natural replies,
document-only turns, context continuity, persistence, renaming, linking
with ownership checks, the formal-brief requirements at submission and
access isolation. External AI calls are always mocked.
"""

from __future__ import annotations

from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.core.database import SessionLocal
from app.main import app
from app.modules.bd_ai import workspace_router
from app.modules.bd_ai.workspace_models import (
    BDAIMessage,
    BDAIRecommendationVersion,
)
from app.modules.finance.models import FinanceClient

# Shared fixtures/helpers from the workspace suite (no test functions are
# imported, so nothing is collected twice).
from test_bd_ai_workspace import (  # noqa: F401
    ANALYSIS,
    _auth,
    ai,
    bd_users,
    store_patch,
)
from test_bd_ai_documents import _pdf_with_text

import pytest

pytestmark = pytest.mark.usefixtures("isolated_application_database")


EMPTY_ANALYSIS = {
    key: ("" if isinstance(value, str) else [])
    for key, value in ANALYSIS.items()
}

LIDAR_ANALYSIS = {
    **ANALYSIS,
    "conversation_reply": (
        "Since classified LiDAR already exists, extraction can start "
        "directly from it."
    ),
    "primary_department_code": "lidar",
    # An invented department and an unnecessary acquisition department.
    "supporting_department_codes": ["drone_ops"],
    "department_responsibilities": [
        {
            "department_code": "lidar",
            "responsibilities": ["LOD2 building extraction"],
            "required_inputs": ["Classified LiDAR"],
            "expected_outputs": ["LOD2 CityGML"],
        }
    ],
    "execution_sequence": ["lidar"],
    "interdepartmental_dependencies": [],
}


def _start(client, auth) -> dict:
    response = client.post(
        "/api/bd-ai/workspaces/conversations",
        json={"ai_consent": True},
        headers=auth,
    )
    assert response.status_code == 201, response.text
    return response.json()


def _chat(client, auth, workspace_id, message, expected=200) -> dict:
    response = client.post(
        f"/api/bd-ai/workspaces/{workspace_id}/chat",
        json={"message": message},
        headers=auth,
    )
    assert response.status_code == expected, response.text
    return response.json()


# --------------------------------------------------
# TEST 1 / 2: no registration form, natural greeting
# --------------------------------------------------

def test_conversation_starts_without_project_details(bd_users):
    auth = _auth(bd_users.employee)

    with TestClient(app) as client:
        created = _start(client, auth)
        assert created["title"] == "New conversation"
        assert created["client_name"] == ""
        assert created["project_reference"] == ""

        # AI processing consent remains mandatory.
        refused = client.post(
            "/api/bd-ai/workspaces/conversations",
            json={"ai_consent": False},
            headers=auth,
        )
        assert refused.status_code == 422


def test_hello_gets_a_natural_reply_without_a_report(bd_users, ai):
    auth = _auth(bd_users.employee)
    ai.analysis = {
        **EMPTY_ANALYSIS,
        "conversation_reply": "Hello! Tell me about the project you received.",
    }

    with TestClient(app) as client:
        workspace_id = _start(client, auth)["id"]
        result = _chat(client, auth, workspace_id, "Hello")

        assert result["reply"]["content"].startswith("Hello!")
        assert result["reply"]["sender_type"] == "ai"
        # A greeting must not create an (empty) recommendation version.
        assert result["analysis_updated"] is False
        assert result["version"] == 0
        prompt = ai.calls[-1]
        assert prompt["new_message_from_bd"] == "Hello"
        assert prompt["previous_analysis"] is None
        # No client name or reference is sent to the provider.
        assert "client_name" not in prompt

        # A greeting is not used as the conversation title.
        assert result["title"] == "New conversation"

        titled = _chat(
            client, auth, workspace_id, "Help me understand this tender."
        )
        assert titled["title"] == "Help me understand this tender."



def test_empty_turn_without_documents_is_rejected(bd_users, ai):
    auth = _auth(bd_users.employee)

    with TestClient(app) as client:
        workspace_id = _start(client, auth)["id"]
        _chat(client, auth, workspace_id, "   ", expected=422)
        assert ai.calls == []


# --------------------------------------------------
# TEST 3: document-only message
# --------------------------------------------------

def test_document_only_turn_analyses_the_uploaded_pdf(
    bd_users, ai, store_patch
):
    auth = _auth(bd_users.employee)

    with TestClient(app) as client:
        workspace_id = _start(client, auth)["id"]

        upload = client.post(
            f"/api/bd-ai/workspaces/{workspace_id}/documents",
            files={
                "file": (
                    "tender.pdf",
                    _pdf_with_text(),
                    "application/pdf",
                )
            },
            headers=auth,
        )
        assert upload.status_code == 201, upload.text
        assert upload.json()["status"] == "processed"

        result = _chat(client, auth, workspace_id, "")

        prompt = ai.calls[-1]
        documents = prompt["uploaded_documents"]
        assert documents and documents[0]["filename"] == "tender.pdf"
        assert "LOD2 building extraction" in documents[0]["text"]
        assert "attached documents" in prompt["new_message_from_bd"]

        assert result["analysis_updated"] is True
        assert result["version"] == 1
        assert result["user_message"] is None
        assert result["title"] == "tender.pdf"


# --------------------------------------------------
# TEST 4 / 5 / 7: clarification, memory, persistence
# --------------------------------------------------

def test_context_is_remembered_and_persisted_across_turns(bd_users, ai):
    auth = _auth(bd_users.employee)

    with TestClient(app) as client:
        workspace_id = _start(client, auth)["id"]

        ai.analysis = {
            **ANALYSIS,
            "conversation_reply": "Do you already have LiDAR or imagery?",
            "clarification_questions": ["Is LiDAR data available?"],
        }
        first = _chat(
            client, auth, workspace_id, "Client requires 3D building mapping."
        )
        assert first["analysis_updated"] is True

        ai.analysis = {
            **ANALYSIS,
            "conversation_reply": "Understood, LOD2 from existing LiDAR.",
            "clarification_questions": [],
        }
        second = _chat(
            client,
            auth,
            workspace_id,
            "Existing classified LiDAR is available. LOD2 is required.",
        )
        assert second["version"] == 2

        # The second turn carries the first exchange and previous analysis.
        prompt = ai.calls[-1]
        spoken = [item["content"] for item in prompt["conversation"]]
        assert "Client requires 3D building mapping." in spoken
        assert "Do you already have LiDAR or imagery?" in spoken
        assert prompt["previous_analysis"]["clarification_questions"] == [
            "Is LiDAR data available?"
        ]

        # "Refresh": a new request returns the full conversation.
        detail = client.get(
            f"/api/bd-ai/workspaces/{workspace_id}", headers=auth
        ).json()
        contents = [message["content"] for message in detail["messages"]]
        assert contents == [
            "Client requires 3D building mapping.",
            "Do you already have LiDAR or imagery?",
            "Existing classified LiDAR is available. LOD2 is required.",
            "Understood, LOD2 from existing LiDAR.",
        ]
        assert detail["current_analysis"]["clarification_questions"] == []
        assert detail["original_ai_analysis"]["clarification_questions"] == [
            "Is LiDAR data available?"
        ]


# --------------------------------------------------
# TEST 6: existing LiDAR — no invented / unnecessary departments
# --------------------------------------------------

def test_existing_lidar_chat_drops_invented_departments(bd_users, ai):
    auth = _auth(bd_users.employee)
    ai.analysis = LIDAR_ANALYSIS

    with TestClient(app) as client:
        workspace_id = _start(client, auth)["id"]
        _chat(
            client,
            auth,
            workspace_id,
            "Client has classified LiDAR and needs building extraction.",
        )

        current = client.get(
            f"/api/bd-ai/workspaces/{workspace_id}", headers=auth
        ).json()["current_analysis"]

        assert current["primary_department_code"] == "lidar"
        assert current["supporting_department_codes"] == []
        assert "survey" not in current["execution_sequence"]


# --------------------------------------------------
# TEST 8 / 10: brief generation and submission details
# --------------------------------------------------

def test_brief_from_conversation_and_submit_requires_details(bd_users, ai):
    auth = _auth(bd_users.employee)

    with TestClient(app) as client:
        workspace_id = _start(client, auth)["id"]
        _chat(client, auth, workspace_id, "Corridor survey for a highway.")

        # "Generate Technical Brief" uses the analyse endpoint and works
        # from the conversation even with no requirement text.
        brief = client.post(
            f"/api/bd-ai/workspaces/{workspace_id}/analyse",
            json={"message": "Generate the complete technical brief."},
            headers=auth,
        )
        assert brief.status_code == 200, brief.text

        submit_body = {"human_verified": True, "pending_acknowledged": True}
        refused = client.post(
            f"/api/bd-ai/workspaces/{workspace_id}/submit",
            json=submit_body,
            headers=auth,
        )
        assert refused.status_code == 422
        assert "client name" in refused.json()["detail"]

        patched = client.patch(
            f"/api/bd-ai/workspaces/{workspace_id}",
            json={
                "client_name": "Acme Infra",
                "project_reference": "ACM-2026-020",
                "requirements": "Corridor topographic survey for 12 km.",
            },
            headers=auth,
        )
        assert patched.status_code == 200, patched.text

        submitted = client.post(
            f"/api/bd-ai/workspaces/{workspace_id}/submit",
            json=submit_body,
            headers=auth,
        )
        assert submitted.status_code == 201, submitted.text


# --------------------------------------------------
# Rename, linking ownership and access isolation (TEST 13)
# --------------------------------------------------

def test_owner_renames_and_others_cannot(bd_users, ai):
    employee_auth = _auth(bd_users.employee)
    manager_auth = _auth(bd_users.manager)
    other_auth = _auth(bd_users.other)

    with TestClient(app) as client:
        mine = _start(client, employee_auth)["id"]
        renamed = client.patch(
            f"/api/bd-ai/workspaces/{mine}",
            json={"title": "Pune LOD2 tender"},
            headers=employee_auth,
        )
        assert renamed.status_code == 200
        assert renamed.json()["title"] == "Pune LOD2 tender"

        # The BD Manager can rename the manager's own conversation.
        managers = _start(client, manager_auth)["id"]
        assert client.patch(
            f"/api/bd-ai/workspaces/{managers}",
            json={"title": "Manager notes"},
            headers=manager_auth,
        ).status_code == 200

        # Another employee cannot see, rename or chat in it.
        assert client.patch(
            f"/api/bd-ai/workspaces/{mine}",
            json={"title": "Hijack"},
            headers=other_auth,
        ).status_code == 404
        assert client.get(
            f"/api/bd-ai/workspaces/{mine}", headers=other_auth
        ).status_code == 404
        _chat(client, other_auth, mine, "Hello", expected=404)

        listed = client.get(
            "/api/bd-ai/workspaces", headers=other_auth
        ).json()["items"]
        assert mine not in [item["id"] for item in listed]


def test_employee_cannot_link_a_client_they_do_not_own(bd_users):
    auth = _auth(bd_users.employee)

    with SessionLocal() as db:
        foreign = FinanceClient(
            client_code="CL-FOREIGN-1",
            client_name="Foreign Client",
            contact_person_name="Someone",
            contact_person_phone="0000000000",
            source_team="bd_team",
            source_person_name="Another BD",
            is_active=True,
        )
        db.add(foreign)
        db.commit()
        foreign_id = foreign.id

    with TestClient(app) as client:
        workspace_id = _start(client, auth)["id"]
        response = client.patch(
            f"/api/bd-ai/workspaces/{workspace_id}",
            json={"client_id": foreign_id},
            headers=auth,
        )
        assert response.status_code == 404

        options = client.get(
            "/api/bd-ai/workspaces/link-options", headers=auth
        )
        assert options.status_code == 200
        assert foreign_id not in [
            item["id"] for item in options.json()["clients"]
        ]


# --------------------------------------------------
# Provider failure and retry; manager in the conversation
# --------------------------------------------------

def test_provider_failure_saves_nothing_and_retry_succeeds(bd_users, ai):
    auth = _auth(bd_users.employee)

    async def failing(prompt_data):
        raise HTTPException(503, "AI provider unavailable")

    with TestClient(app) as client:
        workspace_id = _start(client, auth)["id"]

        original = workspace_router.generate_workspace_analysis
        workspace_router.generate_workspace_analysis = failing
        try:
            _chat(client, auth, workspace_id, "Hello", expected=503)
        finally:
            workspace_router.generate_workspace_analysis = original

        with SessionLocal() as db:
            assert db.query(BDAIMessage).filter_by(
                workspace_id=workspace_id
            ).count() == 0
            assert db.query(BDAIRecommendationVersion).filter_by(
                workspace_id=workspace_id
            ).count() == 0

        retried = _chat(client, auth, workspace_id, "Hello")
        assert retried["user_message"]["content"] == "Hello"


def test_manager_uses_the_same_assistant_on_an_employee_conversation(
    bd_users, ai
):
    employee_auth = _auth(bd_users.employee)
    manager_auth = _auth(bd_users.manager)

    with TestClient(app) as client:
        workspace_id = _start(client, employee_auth)["id"]
        _chat(client, employee_auth, workspace_id, "Corridor survey needed.")

        result = _chat(
            client,
            manager_auth,
            workspace_id,
            "Which departments are required for this work?",
        )
        assert result["user_message"]["sender_type"] == "manager"
