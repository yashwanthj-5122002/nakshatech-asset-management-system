"""Projections module: calculations, workflow, permissions, forecasting and exports.

These tests run against the isolated SQLite schema created by ``conftest.py`` and
call the real FastAPI router with overridden authentication (no mocked services).
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.dependencies import get_current_auth
from app.core.database import SessionLocal, get_db
from app.models.entities import User
from app.modules.finance.models import FinanceClient, FinanceProject, FinanceProjectMasterProfile
from app.modules.projections.calculations import (
    financial_summary,
    execution_cost,
    forecast_cost_metrics,
)
from app.modules.projections.router import router
from app.modules.projections.models import BusinessProjection, ProjectForecastVersion


# ---------------------------------------------------------------------------
# Unit: Decimal financial formulas
# ---------------------------------------------------------------------------

def test_expected_profit_margin_and_weighted_values():
    summary = financial_summary(
        expected_value=Decimal("5000000"),
        execution_cost_value=Decimal("3200000"),
        winning_probability=Decimal("80"),
    )
    assert summary["expected_profit"] == Decimal("1800000.00")
    assert summary["expected_profit_margin"] == Decimal("36.00")
    assert summary["weighted_revenue"] == Decimal("4000000.00")
    assert summary["weighted_profit"] == Decimal("1440000.00")


def test_zero_value_negative_profit_and_missing_cost():
    zero = financial_summary(expected_value=Decimal("0"), execution_cost_value=Decimal("0"),
                             winning_probability=Decimal("50"))
    assert zero["expected_profit_margin"] is None
    assert zero["expected_profit"] == Decimal("0.00")

    negative = financial_summary(expected_value=Decimal("100"), execution_cost_value=Decimal("150"),
                                 winning_probability=Decimal("100"))
    assert negative["expected_profit"] == Decimal("-50.00")
    assert negative["expected_profit_margin"] == Decimal("-50.00")

    missing = financial_summary(expected_value=Decimal("1000"), execution_cost_value=None,
                                winning_probability=Decimal("50"))
    assert missing["expected_profit"] is None
    assert missing["cost_available"] is False
    assert missing["weighted_profit"] is None
    assert missing["weighted_revenue"] == Decimal("500.00")


def test_cost_components_never_double_counted():
    explicit = {"estimated_execution_cost": Decimal("100"), "manpower_cost": Decimal("60"),
                "survey_cost": Decimal("50")}
    assert execution_cost(explicit) == (Decimal("100.00"), "explicit_total")
    components = {"estimated_execution_cost": None, "manpower_cost": Decimal("60"),
                  "survey_cost": Decimal("50")}
    assert execution_cost(components) == (Decimal("110.00"), "components")
    assert execution_cost({}) == (None, "not_provided")


def test_cost_at_completion_and_variances():
    metrics = forecast_cost_metrics(
        confirmed_revenue=Decimal("1000"), baseline_cost=Decimal("600"),
        actual_cost=Decimal("200"), remaining_cost=Decimal("500"),
        baseline_profit=Decimal("400"),
    )
    assert metrics["cost_at_completion"] == Decimal("700.00")
    assert metrics["final_profit"] == Decimal("300.00")
    assert metrics["final_profit_margin"] == Decimal("30.00")
    assert metrics["cost_variance"] == Decimal("100.00")
    assert metrics["profit_variance"] == Decimal("-100.00")


# ---------------------------------------------------------------------------
# API fixtures
# ---------------------------------------------------------------------------

@pytest.fixture()
def context():
    with SessionLocal() as db:
        def user(email: str, role: str, department: str | None = None) -> User:
            row = User(
                email=email, full_name=email.split("@")[0], password_hash="test-only",
                role=role, branch="Head Office", department=department,
                email_verified=True, account_status="active", is_active=True,
            )
            db.add(row)
            db.flush()
            return row

        bd_employee = user("prj.bd.employee@nakshatech.com", "bd_employee", "Business Development")
        bd_manager = user("prj.bd.manager@nakshatech.com", "bd", "Business Development")
        management = user("prj.management@nakshatech.com", "management", "Management")
        finance = user("prj.finance@nakshatech.com", "finance", "Finance Department")
        pm = user("prj.pm@nakshatech.com", "ortho", "Ortho")
        other_pm = user("prj.other.pm@nakshatech.com", "ortho", "Ortho")
        employee = user("prj.employee@nakshatech.com", "employee", "Ortho")

        client = FinanceClient(
            client_code="PRJ-CLIENT-1", client_name="Projection Client",
            contact_person_name="Contact", contact_person_phone="9999999999",
            source_team="bd_team", source_person_name=bd_manager.full_name,
            country="India", is_active=True,
        )
        db.add(client)
        db.flush()
        project = FinanceProject(
            project_code="PRJ-PROJ-1", project_name="Projection Project",
            client_id=client.id, client_name=client.client_name,
            start_date=date.today(), end_date=date.today() + timedelta(days=30),
            is_active=True,
        )
        db.add(project)
        db.flush()
        db.add(FinanceProjectMasterProfile(
            project_id=project.id, project_status="active", project_manager_id=pm.id,
            created_by_id=management.id, updated_by_id=management.id,
        ))
        db.commit()
        ids = {
            "bd_employee": bd_employee.id, "bd": bd_manager.id, "management": management.id,
            "finance": finance.id, "pm": pm.id, "other_pm": other_pm.id,
            "employee": employee.id, "project": project.id, "client": client.id,
        }

    app = FastAPI()
    app.include_router(router, prefix="/api")
    identity = {"id": ids["bd_employee"], "role": "bd_employee"}

    def db_override():
        with SessionLocal() as db:
            yield db

    def auth_override():
        with SessionLocal() as db:
            current = db.get(User, identity["id"])
            db.expunge(current)
        return SimpleNamespace(
            user=current, effective_role=identity["role"], claims={"role": identity["role"]},
        )

    app.dependency_overrides[get_db] = db_override
    app.dependency_overrides[get_current_auth] = auth_override
    with TestClient(app) as client_api:
        yield {"client": client_api, "identity": identity, "ids": ids}


def _as(ctx, role_key: str, role: str | None = None) -> None:
    ctx["identity"]["id"] = ctx["ids"][role_key]
    ctx["identity"]["role"] = role or role_key


def _payload(project_manager_id: int) -> dict:
    return {
        "name": "LiDAR corridor survey 2027",
        "expected_project_name": "NH-48 corridor",
        "client_id": None,
        "client_name": "New Projection Client",
        "is_existing_client": False,
        "country": "India",
        "department_code": "lidar",
        "service_type": "lidar",
        "project_type": "regular",
        "stage": "new_opportunity",
        "project_manager_id": project_manager_id,
        "expected_work_order_date": (date.today() + timedelta(days=10)).isoformat(),
        "expected_start_date": (date.today() + timedelta(days=20)).isoformat(),
        "expected_end_date": (date.today() + timedelta(days=80)).isoformat(),
        "expected_delivery_date": (date.today() + timedelta(days=85)).isoformat(),
        "expected_value": "5000000.00",
        "currency": "INR",
        "manpower_cost": "2000000.00",
        "survey_cost": "1200000.00",
        "winning_probability": "80",
        "manpower": [
            {"department_code": "lidar", "role_title": "LiDAR analyst",
             "employee_count": 6, "required_hours": "900", "allocation_percent": "100"},
        ],
        "milestones": [
            {"kind": "invoice", "sequence": 1, "label": "Advance", "expected_amount": "2500000",
             "expected_date": (date.today() + timedelta(days=25)).isoformat()},
            {"kind": "payment", "sequence": 1, "label": "Advance receipt",
             "expected_amount": "2500000",
             "expected_date": (date.today() + timedelta(days=40)).isoformat()},
        ],
    }


def test_business_projection_lifecycle_permissions_and_link(context):
    api = context["client"]
    ids = context["ids"]

    _as(context, "management", "management")
    created = api.post("/api/projections/opportunities", json=_payload(ids["pm"]))
    assert created.status_code == 201, created.text
    body = created.json()
    projection_id = body["id"]
    assert body["opportunity_code"].startswith("PRJ-OPP-")
    assert body["estimated_execution_cost"] is None
    assert body["execution_cost_total"] == 3200000.0
    assert body["expected_profit"] == 1800000.0
    assert body["expected_profit_margin"] == 36.0
    assert body["weighted_revenue"] == 4000000.0
    assert body["weighted_profit"] == 1440000.0
    assert body["required_manpower_total"] == 6

    # Probability override is recorded as a revision.
    patched = api.patch(f"/api/projections/opportunities/{projection_id}",
                        json={"winning_probability": "90", "revision_reason": "Client asked for pilot"})
    assert patched.status_code == 200, patched.text
    assert patched.json()["winning_probability"] == 90.0
    assert patched.json()["probability_overridden"] is True
    assert patched.json()["revision_number"] >= 2
    revisions = api.get(f"/api/projections/opportunities/{projection_id}/revisions").json()["items"]
    assert any(item["action"] == "updated" for item in revisions)

    # All BD users can see every shared pipeline opportunity.
    _as(context, "management", "management")
    second = api.post("/api/projections/opportunities", json={
        **_payload(ids["pm"]), "name": "Second opportunity",
    })
    assert second.status_code == 201, second.text
    _as(context, "bd_employee", "bd_employee")
    listed = api.get("/api/projections/opportunities").json()
    assert listed["total"] == 2
    assert projection_id in {item["id"] for item in listed["items"]}

    # Review workflow in order.
    def action(name: str, expected: int = 200):
        response = api.post(f"/api/projections/opportunities/{projection_id}/workflow",
                            json={"action": name})
        assert response.status_code == expected, response.text
        return response

    action("submit")
    _as(context, "pm", "ortho")
    action("start_pm_estimation")
    action("pm_estimation_complete")
    _as(context, "finance", "finance")
    action("finance_estimation_complete")
    _as(context, "bd", "bd")
    action("bd_review_approve")
    # BD is not allowed to approve at Management level.
    action("management_approve", expected=403)
    _as(context, "management", "management")
    approved = action("management_approve").json()
    assert approved["status"] == "approved"

    dashboard = api.get("/api/projections/dashboard?horizon=6m")
    assert dashboard.status_code == 200, dashboard.text
    cards = dashboard.json()["cards"]
    assert cards["open_opportunities"] == 2
    assert cards["confirmed_project_value"] == 0
    assert cards["weighted_pipeline_revenue"] >= 4500000.0

    # Link the confirmed project once; a repeated confirmation is idempotent.
    linked = api.post(f"/api/projections/opportunities/{projection_id}/link-project",
                      json={"project_id": ids["project"]})
    assert linked.status_code == 200, linked.text
    assert linked.json()["status"] == "confirmed"
    assert linked.json()["linked_project_id"] == ids["project"]
    revision_after_link = linked.json()["revision_number"]

    again = api.post(f"/api/projections/opportunities/{projection_id}/link-project",
                     json={"project_id": ids["project"]})
    assert again.status_code == 200, again.text
    assert again.json()["revision_number"] == revision_after_link

    with SessionLocal() as db:
        assert db.query(FinanceProject).count() == 1
        stored = db.get(BusinessProjection, projection_id)
        assert stored.status == "confirmed"
        assert stored.confirmed_at is not None

    after = api.get("/api/projections/dashboard?horizon=6m").json()["cards"]
    assert after["confirmed_project_value"] == 5000000.0
    assert after["open_opportunities"] == 1


def test_permissions_and_financial_visibility(context):
    api = context["client"]
    ids = context["ids"]
    _as(context, "management", "management")
    created = api.post("/api/projections/opportunities", json=_payload(ids["pm"]))
    assert created.status_code == 201, created.text
    projection_id = created.json()["id"]

    _as(context, "bd_employee", "bd_employee")
    # BD employee cannot read company-wide financial projections.
    assert api.get("/api/projections/financial").status_code == 403
    assert api.get("/api/projections/payments").status_code == 403
    assert api.get("/api/projections/reports/financial?format=xlsx").status_code == 403

    # Production/QA style employees have no projections module access at all.
    _as(context, "employee", "employee")
    assert api.get("/api/projections/dashboard").status_code == 403
    assert api.get(f"/api/projections/opportunities/{projection_id}").status_code == 403

    # A PM outside the project scope cannot read the opportunity.
    _as(context, "other_pm", "ortho")
    assert api.get(f"/api/projections/opportunities/{projection_id}").status_code == 403
    _as(context, "pm", "ortho")
    assert api.get(f"/api/projections/opportunities/{projection_id}").status_code == 200

    _as(context, "finance", "finance")
    assert api.get("/api/projections/financial").status_code == 200
    _as(context, "management", "management")
    report = api.get("/api/projections/reports/management?format=xlsx")
    assert report.status_code == 200, report.text
    assert report.headers["content-type"].startswith(
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    assert len(report.content) > 1000


def test_project_forecast_baseline_revision_and_comparison(context):
    api = context["client"]
    ids = context["ids"]

    _as(context, "pm", "ortho")
    baseline = api.put(f"/api/projections/projects/{ids['project']}/forecast", json={
        "planned_duration_days": 30,
        "planned_production_hours": "120",
        "planned_qc_hours": "30",
        "planned_qa_hours": "10",
        "planned_delivery_date": (date.today() + timedelta(days=30)).isoformat(),
        "planned_manpower_count": 4,
        "planned_execution_cost": "300000",
        "planned_revenue": "500000",
        "revision_reason": "Original approved projection",
    })
    assert baseline.status_code == 200, baseline.text
    assert baseline.json()["created"] is True
    assert baseline.json()["version"] == 1
    assert baseline.json()["forecast"]["is_baseline"] is True
    assert baseline.json()["forecast"]["planned_profit"] == 200000.0
    assert baseline.json()["forecast"]["planned_profit_margin"] == 40.0

    revision = api.put(f"/api/projections/projects/{ids['project']}/forecast", json={
        "planned_duration_days": 35,
        "planned_execution_cost": "330000",
        "planned_revenue": "500000",
        "revision_reason": "Added rework allowance",
    })
    assert revision.status_code == 200, revision.text
    assert revision.json()["version"] == 2

    # The original baseline row is preserved and unchanged.
    with SessionLocal() as db:
        versions = db.query(ProjectForecastVersion).filter(
            ProjectForecastVersion.project_id == ids["project"]
        ).order_by(ProjectForecastVersion.version.asc()).all()
        assert [row.version for row in versions] == [1, 2]
        assert float(versions[0].planned_execution_cost) == 300000.0

    _as(context, "other_pm", "ortho")
    denied = api.put(f"/api/projections/projects/{ids['project']}/forecast",
                     json={"planned_execution_cost": "1"})
    assert denied.status_code == 403

    _as(context, "pm", "ortho")
    detail = api.get(f"/api/projections/projects/{ids['project']}")
    assert detail.status_code == 200, detail.text
    rows = detail.json()["comparison"]
    parameters = {row["parameter"] for row in rows}
    assert {"Project value", "Execution cost", "Profit", "Profit margin",
            "Project duration", "Manpower", "Production hours", "QC hours", "QA hours",
            "Rework hours", "Delivery date"} <= parameters
    assert len(detail.json()["forecast_history"]) == 2


def test_manpower_dashboard_and_report(context):
    api = context["client"]
    _as(context, "management", "management")
    manpower = api.get("/api/projections/manpower?scenario=weighted&months=6")
    assert manpower.status_code == 200, manpower.text
    payload = manpower.json()
    assert payload["scenario"] == "weighted"
    assert len(payload["months_range"]) == 6
    assert payload["departments"]
    assert all("shortage" in row for row in payload["rows"])

    report = api.get("/api/projections/reports/manpower?format=pdf&scenario=all")
    assert report.status_code == 200, report.text
    assert report.headers["content-type"] == "application/pdf"
    assert report.content.startswith(b"%PDF")


def test_bd_pm_permissions_and_client_autofill(context):
    api = context["client"]
    ids = context["ids"]
    _as(context, "bd_employee", "bd_employee")
    payload = {"name": "New BD opportunity", "client_id": ids["client"], "expected_value": 100}
    assert api.post("/api/projections/opportunities", json={**payload, "survey_cost": 10}).status_code == 403
    assert api.post("/api/projections/opportunities", json={**payload, "project_manager_id": ids["pm"]}).status_code == 403
    assert api.post("/api/projections/opportunities", json={**payload, "stage": "quotation_submitted"}).status_code == 422
    created = api.post("/api/projections/opportunities", json=payload)
    assert created.status_code == 201, created.text
    assert created.json()["client_name"] == "Projection Client"
    assert created.json()["expected_value_inr"] == 100
    assert api.get(f"/api/projections/options/clients/{ids['client']}").json()["projects"]
    project_id = created.json()["id"]
    assert api.put(f"/api/projections/opportunities/{project_id}/manpower", json=[]).status_code == 403
    assert api.patch(f"/api/projections/opportunities/{project_id}", json={"expected_start_date": None}).status_code == 403
    _as(context, "pm", "ortho")
    originated = api.post("/api/projections/opportunities", json={"name":"PM originated", "expected_value": 500, "survey_cost": 120})
    assert originated.status_code == 201, originated.text
    pm_id = originated.json()["id"]
    _as(context, "bd_employee", "bd_employee")
    assert pm_id in {item["id"] for item in api.get("/api/projections/opportunities").json()["items"]}
    edit = api.patch(f"/api/projections/opportunities/{pm_id}", json={"expected_value": 600})
    assert edit.status_code == 200, edit.text
    assert edit.json()["cost_breakdown"]["survey_cost"] == 120
    assert api.patch(f"/api/projections/opportunities/{pm_id}", json={"survey_cost": 0}).status_code == 403


def test_currency_live_and_locked(monkeypatch):
    from app.modules.projections import exchange_rates as fx
    from datetime import datetime
    from types import SimpleNamespace
    row = SimpleNamespace(currency="USD", status="draft", expected_value=Decimal("100"),
                          fx_locked=False, fx_rate_to_inr=None, fx_updated_at=None)
    monkeypatch.setattr(fx, "quote", lambda currency: (Decimal("90"), datetime(2026, 12, 10), False))
    fx.save_rate(row)
    assert fx.convert(row.expected_value, fx.rate_for_row(row)[0]) == Decimal("9000.00")
    monkeypatch.setattr(fx, "quote", lambda currency: (Decimal("91"), datetime(2026, 12, 11), False))
    assert fx.convert(row.expected_value, fx.rate_for_row(row)[0]) == Decimal("9100.00")
    fx.save_rate(row, lock=True)
    monkeypatch.setattr(fx, "quote", lambda currency: (Decimal("92"), datetime(2026, 12, 12), False))
    assert fx.convert(row.expected_value, fx.rate_for_row(row)[0]) == Decimal("9100.00")


def test_autofill_previous_manual_client(context):
    api = context["client"]
    _as(context, "bd_employee", "bd_employee")
    old = api.post("/api/projections/opportunities", json={
        "name": "First mapping opportunity", "client_name": "TEST - GeoVision Infrastructure",
        "client_organization": "GeoVision Group", "country": "Canada",
        "project_location": "Toronto", "expected_value": 100,
    })
    assert old.status_code == 201, old.text
    old_id = old.json()["id"]
    assert not old.json()["is_existing_client"]
    matches = api.get("/api/projections/options/clients", params={
        "search": " test - geovision infrastructure ", "include_history": True
    }).json()["items"]
    assert [(m["source"], m["id"]) for m in matches] == [("projection", old_id)]
    detail = api.get(f"/api/projections/options/previous-clients/{old_id}")
    assert detail.status_code == 200, detail.text
    assert detail.json()["country"] == "Canada"
    assert detail.json()["client_organization"] == "GeoVision Group"
    assert detail.json()["opportunities"][0]["name"] == "First mapping opportunity"
    assert detail.json()["opportunities"][0]["project_location"] == "Toronto"

    _as(context, "pm", "ortho")
    assert api.get(f"/api/projections/options/previous-clients/{old_id}").status_code == 404
    assert not api.get("/api/projections/options/clients", params={
        "search": "geovision", "include_history": True
    }).json()["items"]
    _as(context, "bd", "bd")
    second = api.post("/api/projections/opportunities", json={
        "name": "Second mapping opportunity", "client_name": "TEST - GeoVision Infrastructure",
        "is_existing_client": True, "country": "Canada", "expected_value": 500
    })
    assert second.status_code == 201, second.text
    assert second.json()["is_existing_client"]
    assert second.json()["client_id"] is None
    assert len(api.get(f"/api/projections/options/previous-clients/{old_id}").json()["opportunities"]) == 2
    master = api.get("/api/projections/options/clients", params={
        "search": "Projection Client", "include_history": True
    }).json()["items"]
    assert [(m["source"], m["id"]) for m in master] == [("master", context["ids"]["client"])]


    # Once the historical client is registered, prefer its real master ID
    # and still show its earlier manually entered opportunities.
    with SessionLocal() as db:
        client = db.get(FinanceClient, context["ids"]["client"])
        client.client_name = "TEST - GeoVision Infrastructure"
        db.commit()
    matches = api.get("/api/projections/options/clients", params={
        "search": "GeoVision Infrastructure", "include_history": True
    }).json()["items"]
    assert [(m["source"], m["id"]) for m in matches] == [("master", context["ids"]["client"])]
    master_detail = api.get(f"/api/projections/options/clients/{context['ids']['client']}").json()
    assert old_id in {p["id"] for p in master_detail["opportunities"]}
