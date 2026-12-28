"""BD AI analysis tests: legacy endpoints, dynamic department master,
capability validation and AI output validation."""

from __future__ import annotations

import json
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
    "bd-ai-analysis-totp-secret-32-char",
)

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import select  # noqa: E402

from app.core.database import SessionLocal  # noqa: E402
from app.core.departments import (  # noqa: E402
    SUPPORTED_DEPARTMENTS,
    department_options,
)
from auth_helpers import issue_test_session  # noqa: E402
from app.main import app  # noqa: E402
from app.models.entities import User  # noqa: E402
from app.modules.bd_ai import guardrails  # noqa: E402
from app.modules.bd_ai import router as legacy_router  # noqa: E402
from app.modules.bd_ai import workspace_router  # noqa: E402
from app.modules.bd_ai import workspace_service  # noqa: E402
from app.modules.bd_ai.providers import (  # noqa: E402
    Provider,
    validate_structured_response,
)
from app.modules.bd_ai.schemas import BDAIAnalysis, BDAIContext  # noqa: E402
from app.modules.bd_ai.workspace_models import DepartmentCapability  # noqa: E402
from app.modules.bd_ai.workspace_schemas import (  # noqa: E402
    BDAIWorkspaceAnalysis,
    CapabilityAssessmentItem,
    ConfirmedRequirementItem,
    DepartmentDependencyItem,
    DepartmentResponsibilityItem,
)
from fastapi import HTTPException  # noqa: E402


pytestmark = pytest.mark.usefixtures("isolated_application_database")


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


@pytest.fixture()
def bd_users():
    with SessionLocal() as db:
        manager = _make_user(db, "bd.analysis.manager@nakshatech.com", "bd")
        employee = _make_user(
            db, "bd.analysis.employee@nakshatech.com", "bd_employee"
        )
        admin = _make_user(db, "admin.analysis@nakshatech.com", "admin")
        db.commit()
        yield SimpleNamespace(
            manager=manager, employee=employee, admin=admin
        )


def _legacy_analysis() -> BDAIAnalysis:
    return BDAIAnalysis(
        project_objective="Produce an orthophoto for the client site.",
        scope_of_work="Generate orthophoto from supplied imagery.",
        expected_deliverables=["Orthophoto GeoTIFF"],
        technical_specifications=["GSD 10 cm"],
        constraints_deadline="Confirm timeline with client",
        missing_information=["Required accuracy not stated"],
        clarification_questions=["What accuracy is required?"],
        confirmed_requirements=["Client needs an orthophoto"],
        acceptance_criteria=["Visual inspection passed"],
        department_handover_notes=["Ortho: prepare mosaics"],
    )


def _patch_legacy(monkeypatch, analysis: BDAIAnalysis | None = None):
    result = analysis or _legacy_analysis()

    async def fake_generate(context, *, previous=None, answers=None):
        if previous is not None:
            return previous.model_copy(
                update={"clarification_questions": []}
            )
        return result

    monkeypatch.setattr(
        legacy_router, "enforce_bd_ai_rate_limit", lambda user: None
    )
    monkeypatch.setattr(
        legacy_router, "generate_analysis", fake_generate
    )


# --------------------------------------------------
# 1 & 2. Existing summary and refinement functionality
# --------------------------------------------------

def test_existing_summarize_functionality_is_preserved(
    monkeypatch, bd_users
):
    _patch_legacy(monkeypatch)

    payload = {
        "client_name": "Acme Infra",
        "project_reference": "ACM-ORTHO-01",
        "department": "GIS",
        "requirements": (
            "Client requires a 10 cm orthophoto for a 5 km corridor "
            "covering the proposed highway alignment."
        ),
    }

    with TestClient(app) as client:
        response = client.post(
            "/api/bd-ai/summarize",
            json=payload,
            headers=_auth(bd_users.employee),
        )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["project_objective"]
    assert body["scope_of_work"]
    assert body["expected_deliverables"]
    assert body["clarification_questions"] == [
        "What accuracy is required?"
    ]
    assert set(body) == set(BDAIAnalysis.model_fields)


def test_existing_refine_functionality_is_preserved(
    monkeypatch, bd_users
):
    _patch_legacy(monkeypatch)

    context = {
        "client_name": "Acme Infra",
        "project_reference": "ACM-ORTHO-01",
        "department": "GIS",
        "requirements": (
            "Client requires a 10 cm orthophoto for a 5 km corridor "
            "covering the proposed highway alignment."
        ),
    }

    with TestClient(app) as client:
        response = client.post(
            "/api/bd-ai/refine",
            json={
                "context": context,
                "previous": _legacy_analysis().model_dump(),
                "answers": [
                    {
                        "question": "What accuracy is required?",
                        "answer": "Client confirmed 10 cm GSD.",
                    }
                ],
            },
            headers=_auth(bd_users.employee),
        )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["clarification_questions"] == []
    assert set(body) == set(BDAIAnalysis.model_fields)


# --------------------------------------------------
# 3 & 4. Dynamic department master and invented IDs
# --------------------------------------------------

def test_department_endpoint_returns_active_master(bd_users):
    with TestClient(app) as client:
        response = client.get(
            "/api/bd-ai/departments",
            headers=_auth(bd_users.employee),
        )

    assert response.status_code == 200, response.text
    departments = response.json()["departments"]

    assert [item["code"] for item in departments] == list(
        SUPPORTED_DEPARTMENTS
    )
    assert [item["label"] for item in departments] == [
        option["label"] for option in department_options()
    ]
    # No capability is invented: every record starts unverified.
    assert all(item["capability"] is None for item in departments)


def test_department_endpoint_rejects_unauthenticated_users():
    with TestClient(app) as client:
        response = client.get("/api/bd-ai/departments")

    assert response.status_code in (401, 403)


def test_invented_department_rejected_on_legacy_endpoint(
    monkeypatch, bd_users
):
    _patch_legacy(monkeypatch)

    payload = {
        "client_name": "Acme Infra",
        "project_reference": "ACM-DRONE-01",
        "department": "Time Travel Division",
        "requirements": (
            "Client requires mapping services for the proposed "
            "site using any department available."
        ),
    }

    with TestClient(app) as client:
        response = client.post(
            "/api/bd-ai/summarize",
            json=payload,
            headers=_auth(bd_users.employee),
        )

    assert response.status_code == 422
    assert "valid technical department" in response.json()["detail"]


def test_master_department_values_are_accepted_on_legacy_endpoint(
    monkeypatch, bd_users
):
    """Master labels (e.g. Survey/Ortho) are accepted alongside the
    legacy free-text department names without removing them."""

    _patch_legacy(monkeypatch)

    for department in ("Survey", "Ortho", "Mobile Mapping", "Photogrammetry"):
        payload = {
            "client_name": "Acme Infra",
            "project_reference": f"ACM-{department}-01",
            "department": department,
            "requirements": (
                "Client requires mapping services for the proposed "
                "site with a clear deliverable list."
            ),
        }

        with TestClient(app) as client:
            response = client.post(
                "/api/bd-ai/summarize",
                json=payload,
                headers=_auth(bd_users.employee),
            )

        assert response.status_code == 200, (department, response.text)


def test_workspace_create_rejects_invented_department(bd_users):
    payload = {
        "title": "Drone mapping",
        "client_name": "Acme",
        "project_reference": "ACM-1",
        "requirements": "Client requires drone mapping of the site.",
        "department_code": "drone_capture",
        "ai_consent": True,
    }

    with TestClient(app) as client:
        response = client.post(
            "/api/bd-ai/workspaces",
            json=payload,
            headers=_auth(bd_users.employee),
        )

    assert response.status_code == 422
    assert "valid technical department" in response.json()["detail"]


# --------------------------------------------------
# 5 & 6. Capability matching and the LiDAR extraction scenario
# --------------------------------------------------

def _catalog(db, *, with_capabilities: bool = False) -> list[dict]:
    if with_capabilities:
        for code in SUPPORTED_DEPARTMENTS:
            db.add(
                DepartmentCapability(
                    department_code=code,
                    services=["Extraction"],
                    is_active=True,
                )
            )
        db.commit()

    return workspace_service.department_catalog(db)


def _analysis(**overrides) -> BDAIWorkspaceAnalysis:
    base = dict(
        conversation_reply="Existing classified LiDAR data is sufficient.",
        project_summary="Building extraction from existing LiDAR.",
        project_objective="Produce LOD2 building models.",
        scope_of_work="Extract buildings from classified LiDAR.",
        technical_specifications=["LOD2", "EPSG:32643"],
        confirmed_requirements=[
            ConfirmedRequirementItem(
                text="Client requires LOD2 models",
                source="Tender PDF, page 12",
            )
        ],
        missing_information=[],
        clarification_questions=[],
        primary_department_code="ortho",
        supporting_department_codes=["lidar"],
        department_responsibilities=[
            DepartmentResponsibilityItem(
                department_code="ortho",
                responsibilities=["Building extraction"],
                required_inputs=["Classified LiDAR"],
                expected_outputs=["LOD2 models"],
            )
        ],
        execution_sequence=["ortho"],
        interdepartmental_dependencies=[
            DepartmentDependencyItem(
                department_codes=["ortho", "lidar"],
                description="LiDAR team reviews classification quality.",
            )
        ],
        parallel_activities=["Prepare output schema"],
        technical_methodology=["Classify, extract, validate"],
        software_recommendations=["CloudCompare"],
        equipment_recommendations=[],
        required_input_data=["Existing classified LiDAR"],
        expected_deliverables=["LOD2 models"],
        quality_control_requirements=["Spot check 10 percent"],
        acceptance_criteria=["Model matches control points"],
        project_constraints=["Deliver within 4 weeks"],
        potential_risks=["Classification gaps"],
        capability_assessments=[
            CapabilityAssessmentItem(
                requirement="LOD2 building extraction",
                department_code="ortho",
                status="available_internally",
                explanation="Extraction from LiDAR is performed in-house.",
            )
        ],
        potential_outsourcing=[],
        assumptions=["Client data is classified"],
        document_references=[],
    )
    base.update(overrides)
    return BDAIWorkspaceAnalysis(**base)


def test_sanitize_removes_invented_department_ids():
    with SessionLocal() as db:
        catalog = workspace_service.department_catalog(db)

    analysis = _analysis(
        primary_department_code="drone_capture",
        supporting_department_codes=["gis_team", "lidar"],
        execution_sequence=["drone_capture", "ortho"],
        department_responsibilities=[
            DepartmentResponsibilityItem(
                department_code="drone_capture",
                responsibilities=["Fly drones"],
            ),
            DepartmentResponsibilityItem(
                department_code="ortho",
                responsibilities=["Extract"],
            ),
        ],
    )

    result = workspace_service.sanitize_analysis(analysis, catalog)

    assert result.primary_department_code == ""
    assert result.supporting_department_codes == ["lidar"]
    assert result.execution_sequence == ["ortho"]
    assert [
        item.department_code
        for item in result.department_responsibilities
    ] == ["ortho"]
    assert any(
        "not in the department master" in question
        for question in result.clarification_questions
    )


def test_capability_claim_without_record_is_marked_unverified():
    with SessionLocal() as db:
        catalog = _catalog(db, with_capabilities=False)

    analysis = _analysis(
        capability_assessments=[
            CapabilityAssessmentItem(
                requirement="LOD2 building extraction",
                department_code="ortho",
                status="available_internally",
                explanation="In-house.",
            ),
            CapabilityAssessmentItem(
                requirement="Ground survey",
                department_code="survey",
                status="capability_not_verified",
                explanation="Not verified.",
            ),
        ]
    )

    result = workspace_service.sanitize_analysis(analysis, catalog)

    assert (
        result.capability_assessments[0].status
        == "capability_not_verified"
    )
    assert "No verified capability record" in (
        result.capability_assessments[0].explanation
    )
    assert any(
        "no verified capability record" in question
        for question in result.clarification_questions
    )
    # Already-unverified assessments stay untouched.
    assert (
        result.capability_assessments[1].status
        == "capability_not_verified"
    )
    assert (
        result.capability_assessments[1].explanation == "Not verified."
    )


def test_verified_capability_keeps_internal_status():
    with SessionLocal() as db:
        catalog = _catalog(db, with_capabilities=True)

        analysis = _analysis(
            capability_assessments=[
                CapabilityAssessmentItem(
                    requirement="LOD2 building extraction",
                    department_code="ortho",
                    status="available_internally",
                    explanation="In-house.",
                )
            ]
        )

        result = workspace_service.sanitize_analysis(analysis, catalog)

    assert (
        result.capability_assessments[0].status
        == "available_internally"
    )
    assert result.clarification_questions == []


def test_lidar_extraction_scenario_recommends_no_acquisition():
    """Existing classified LiDAR data means extraction only: no fresh
    drone/survey acquisition may be added to the recommendation."""

    with SessionLocal() as db:
        catalog = workspace_service.department_catalog(db)

    analysis = _analysis(
        capability_assessments=[
            CapabilityAssessmentItem(
                requirement="LOD2 building extraction from existing "
                "classified LiDAR",
                department_code="ortho",
                status="capability_not_verified",
                explanation="No capability record on file.",
            )
        ],
    )

    result = workspace_service.sanitize_analysis(analysis, catalog)

    assert result.primary_department_code == "ortho"
    assert "survey" not in result.supporting_department_codes
    assert "survey" not in result.execution_sequence
    assert set(result.supporting_department_codes) <= set(
        SUPPORTED_DEPARTMENTS
    )

    # The prompt only ever exposes department master entries.
    prompt = workspace_service.build_prompt_data(
        workspace=SimpleNamespace(
            requirements_text=(
                "Client requires building extraction from existing "
                "classified LiDAR data."
            ),
            department_code="ortho",
        ),
        messages=[],
        extractions=[],
        previous_analysis=None,
        user_message="",
        catalog=catalog,
        task="Generate the initial analysis.",
    )

    exposed_codes = [item["code"] for item in prompt["department_catalog"]]
    assert set(exposed_codes) == set(SUPPORTED_DEPARTMENTS)
    assert "drone" not in exposed_codes

    instruction = workspace_service.WORKSPACE_SYSTEM_INSTRUCTION
    assert "Do not recommend new data acquisition" in instruction
    assert "Never invent, guess or rename a department" in instruction


# --------------------------------------------------
# 23 & 24. AI provider failure and invalid AI output
# --------------------------------------------------

class _FakeProviderResponse:
    def __init__(self, payload):
        self._payload = payload

    def json(self):
        return self._payload


def _gemini_payload(text: str, *, in_scope: bool | None = True) -> dict:
    parsed = json.loads(text)
    if in_scope is not None:
        parsed["in_scope"] = in_scope
    return {
        "candidates": [
            {
                "finishReason": "STOP",
                "content": {"parts": [{"text": json.dumps(parsed)}]},
            }
        ]
    }


def _provider() -> Provider:
    return Provider("gemini", "test-model", "test-key")


def test_invalid_ai_output_is_rejected_with_502():
    analysis = _analysis()
    payload = analysis.model_dump(mode="json")
    payload.pop("project_summary")

    response = _FakeProviderResponse(
        _gemini_payload(json.dumps(payload))
    )

    with pytest.raises(HTTPException) as excinfo:
        validate_structured_response(
            _provider(), response, BDAIWorkspaceAnalysis
        )

    assert excinfo.value.status_code == 502


def test_out_of_scope_ai_output_is_rejected_with_422():
    response = _FakeProviderResponse(
        _gemini_payload(
            json.dumps(_analysis().model_dump(mode="json")),
            in_scope=False,
        )
    )

    with pytest.raises(HTTPException) as excinfo:
        validate_structured_response(
            _provider(), response, BDAIWorkspaceAnalysis
        )

    assert excinfo.value.status_code == 422


def test_malformed_ai_output_is_rejected_with_502():
    response = _FakeProviderResponse(
        {
            "candidates": [
                {
                    "finishReason": "STOP",
                    "content": {"parts": [{"text": "not json"}]},
                }
            ]
        }
    )

    with pytest.raises(HTTPException) as excinfo:
        validate_structured_response(
            _provider(), response, BDAIWorkspaceAnalysis
        )

    assert excinfo.value.status_code == 502


def test_wrong_type_ai_output_is_rejected_with_502():
    payload = _analysis().model_dump(mode="json")
    payload["project_summary"] = 42

    response = _FakeProviderResponse(
        _gemini_payload(json.dumps(payload))
    )

    with pytest.raises(HTTPException) as excinfo:
        validate_structured_response(
            _provider(), response, BDAIWorkspaceAnalysis
        )

    assert excinfo.value.status_code == 502


def test_valid_ai_output_passes_structured_validation():
    response = _FakeProviderResponse(
        _gemini_payload(
            json.dumps(_analysis().model_dump(mode="json"))
        )
    )

    result = validate_structured_response(
        _provider(), response, BDAIWorkspaceAnalysis
    )

    assert result.primary_department_code == "ortho"


# --------------------------------------------------
# Capability administration (authorised mechanism only)
# --------------------------------------------------

def test_capability_admin_requires_admin_role(bd_users):
    payload = {"services": ["Extraction"], "is_active": True}

    with TestClient(app) as client:
        response = client.put(
            "/api/bd-ai/departments/ortho/capability",
            json=payload,
            headers=_auth(bd_users.employee),
        )

    assert response.status_code == 403


def test_capability_roundtrip_through_admin(bd_users):
    payload = {
        "services": ["Building extraction"],
        "supported_input_data": ["Classified LiDAR"],
        "supported_output_formats": ["LOD2 CityGML"],
        "technical_limitations": ["No field survey"],
        "dependencies": ["lidar"],
        "is_active": True,
    }

    with TestClient(app) as client:
        created = client.put(
            "/api/bd-ai/departments/ortho/capability",
            json=payload,
            headers=_auth(bd_users.admin),
        )
        assert created.status_code == 200, created.text

        fetched = client.get(
            "/api/bd-ai/departments/ortho/capability",
            headers=_auth(bd_users.admin),
        )
        assert fetched.status_code == 200
        assert fetched.json()["exists"] is True
        assert (
            fetched.json()["capability"]["services"]
            == ["Building extraction"]
        )

        # The workspace department endpoint now exposes the record.
        departments = client.get(
            "/api/bd-ai/departments",
            headers=_auth(bd_users.employee),
        ).json()["departments"]
        ortho = next(
            item for item in departments if item["code"] == "ortho"
        )
        assert ortho["capability"]["services"] == [
            "Building extraction"
        ]

        # Unknown dependency department is rejected.
        rejected = client.put(
            "/api/bd-ai/departments/ortho/capability",
            json={**payload, "dependencies": ["not_a_department"]},
            headers=_auth(bd_users.admin),
        )
        assert rejected.status_code == 422

        # Unknown department code is rejected.
        unknown = client.put(
            "/api/bd-ai/departments/drone/capability",
            json=payload,
            headers=_auth(bd_users.admin),
        )
        assert unknown.status_code == 404


def test_capability_upsert_is_idempotent(bd_users):
    payload = {"services": ["Survey"], "is_active": True}

    with TestClient(app) as client:
        for _ in range(2):
            response = client.put(
                "/api/bd-ai/departments/survey/capability",
                json=payload,
                headers=_auth(bd_users.admin),
            )
            assert response.status_code == 200

        with SessionLocal() as db:
            rows = db.scalars(
                select(DepartmentCapability).where(
                    DepartmentCapability.department_code == "survey"
                )
            ).all()

    assert len(rows) == 1
    assert rows[0].services == ["Survey"]


# --------------------------------------------------
# Guardrail regression: dynamic acceptance is a strict superset
# --------------------------------------------------

def test_legacy_department_validation_accepts_superset():
    def _context(department: str) -> BDAIContext:
        return BDAIContext(
            client_name="Acme",
            project_reference="ACM-1",
            department=department,
            requirements="Client requires mapping services for a site.",
        )

    # Legacy free-text department names stay accepted (strict superset).
    for department in ("GIS", "BIM", "Photogrammetry"):
        guardrails.validate_bd_ai_request(_context(department))

    # Department master values are accepted too.
    for department in ("Survey", "Ortho", "software", "Mobile Mapping"):
        guardrails.validate_bd_ai_request(_context(department))

    for department in ("Drone Piloting", "", "marketing"):
        with pytest.raises(HTTPException) as excinfo:
            guardrails.validate_bd_ai_request(_context(department))
        assert excinfo.value.status_code == 422
