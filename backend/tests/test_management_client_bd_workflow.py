from datetime import date

import pytest
from sqlalchemy import func, select

from app.core.database import SessionLocal
from app.modules.finance.models import FinanceProject
from app.modules.management_clients.models import ManagementAdditionalProjectRequest, ManagementClientIntake
from app.modules.management_projects.models import ManagementProjectLink
from app.modules.notifications.models import GlobalNotification
from app.modules.notifications.service import create_global_notification
from app.modules.operations.lifecycle_models import ProjectFeedbackResponse, ProjectInvoice, ProjectReworkCycle
from app.modules.operations.lifecycle_schemas import InvoiceDraftCreate, InvoicePaymentCreate, InvoiceRaise
from app.modules.operations.lifecycle_service import (
    complete_rework_operation, create_invoice_draft, raise_invoice, record_invoice_payment,
)
from app.modules.operations.models import OrthoWorkPackage, ProjectWorkflow
from test_commercial_workflow_alignment_v8_1 import AuthAs, detached, make_user


REGISTER = "/api/management/client-register"
WORKFLOW = "/api/operations/workflow"
LIFECYCLE = "/api/operations/lifecycle"
FINANCE_MANAGEMENT = "/api/finance/management-projects"


@pytest.mark.parametrize(("project_type", "pilot_payment_type"), [
    ("regular", None), ("pilot", "free"), ("pilot", "paid"),
])
def test_finance_can_fulfil_a_legacy_request_and_assign_the_project_manager(project_type, pilot_payment_type):
    with SessionLocal() as db:
        management = make_user(db, "vinod@nakshatech.com", "management")
        finance = make_user(db, "legacy-finance@example.com", "finance")
        pm = make_user(db, "legacy-ortho@example.com", "ortho")
        intake = ManagementClientIntake(
            client_code="LEGACY", client_name="Legacy Management Client", contact_person_name="Client contact",
            source_person_name=management.full_name, created_by_id=management.id, is_active=True,
        )
        db.add(intake)
        db.commit()
        client_id = intake.id
        management, finance, pm = [detached(db, user) for user in (management, finance, pm)]

    if pilot_payment_type == "paid":
        # Current registration disallows new legacy Paid Pilot requests. An old
        # pending row still needs the same fulfillment path as other requests.
        target_url = "/finance/management-projects"
        with SessionLocal() as db:
            pending = ManagementAdditionalProjectRequest(
                management_client_id=client_id, requested_by_id=management.id,
                project_name="Legacy Project", scope_text="Complete the legacy deliverable",
                project_type="pilot", pilot_payment_type="paid", status="PENDING",
            )
            db.add(pending)
            db.flush()
            request_id = pending.id
            create_global_notification(
                db, event_type="management.additional_project.requested", category="approval",
                title="Legacy Paid Pilot", message="Project requested", target_url=target_url,
                recipient_user_ids=[finance.id], dedupe_key=f"mgmt_add_project_request_{request_id}",
            )
            db.commit()
    else:
        target_url = "/finance/projects/legacy-requests" + ("?type=pilot" if project_type == "pilot" else "")
        with AuthAs(management) as api:
            submitted = api.post(f"{REGISTER}/additional-project-requests", json={
                "management_client_id": client_id, "project_name": "Legacy Project",
                "scope_text": "Complete the legacy deliverable", "project_type": project_type,
                "pilot_payment_type": pilot_payment_type,
            })
            assert submitted.status_code == 201, submitted.text
            request_id = submitted.json()["id"]

    free = pilot_payment_type == "free"
    body = {
        "management_client_id": client_id, "additional_request_id": request_id,
        "project_code": "LEGACY-1", "project_name": "Legacy Project",
        "scope_text": "Complete the legacy deliverable", "project_type": project_type,
        "pilot_payment_type": pilot_payment_type, "performing_department_code": "ortho",
        "start_date": "2026-12-01", "end_date": "2026-12-24",
        "commercial": {
            "billing_type": "fixed_price", "scope_description": "Complete the legacy deliverable",
            "payment_terms": None if free else "30 days", "currency_code": "INR",
            "estimated_amount": 0 if free else 5000, "tax_percent": 0,
        },
    }
    with AuthAs(finance) as api:
        assert api.post(FINANCE_MANAGEMENT, json=body).status_code == 422
        result = api.post(FINANCE_MANAGEMENT, json={**body, "project_manager_id": pm.id})
        assert result.status_code == 201, result.text
        project_id = result.json()["project_id"]
        assert result.json()["workflow_status"] == "pm_assigned"
        assert api.post(FINANCE_MANAGEMENT, json={**body, "project_manager_id": pm.id}).status_code == 409
        row = api.get(f"{FINANCE_MANAGEMENT}/additional-project-requests").json()[0]
        assert row["status"] == "CREATED" and row["created_project_id"] == project_id
        project = next(row for row in api.get("/api/finance/report-projects").json() if row["id"] == project_id)
        assert project["project_source_team"] == "management"
        assert project["project_manager_id"] == pm.id
    with SessionLocal() as db:
        notification = db.scalar(select(GlobalNotification).where(
            GlobalNotification.dedupe_key == f"mgmt_add_project_request_{request_id}",
        ))
        assert notification.target_url == target_url
        assert notification.resolved_at is not None


def _register(manager, assignee, code):
    with AuthAs(manager) as api:
        body = {
            "client_code": code, "client_name": f"Client {code}", "contact_person_name": "Client contact",
            "contact_person_email": "client@example.com",
        }
        assert api.post(REGISTER, json=body).status_code == 422
        response = api.post(REGISTER, json={**body, "assigned_bd_user_id": assignee.id})
        assert response.status_code == 201, response.text
        assert response.json()["assigned_bd_name"] == assignee.full_name
        return response.json()["id"]


@pytest.mark.parametrize(("manager_email", "owner_role", "kind"), [
    ("vinod@nakshatech.com", "bd_employee", "regular"),
    ("chethan@nakshatech.com", "bd_employee", "paid_pilot"),
    ("vinod@nakshatech.com", "bd", "free_pilot"),
])
def test_management_assignment_finance_review_and_feedback(manager_email, owner_role, kind):
    with SessionLocal() as db:
        users = [
            make_user(db, manager_email, "management"),
            make_user(db, "assigned@example.com", owner_role),
            make_user(db, "other@example.com", "bd_employee"),
            make_user(db, "finance@example.com", "finance"),
            make_user(db, "ortho@example.com", "ortho"),
        ]
        db.commit()
        manager, owner, other, finance, pm = [detached(db, user) for user in users]

    client_id = _register(manager, owner, "MGMT-A")
    _register(manager, other, "MGMT-B")
    with SessionLocal() as db:
        assert db.get(ManagementClientIntake, client_id).created_by_id == manager.id
        assert db.scalar(select(func.count(ManagementAdditionalProjectRequest.id))) == 0
        assert db.scalar(select(func.count(FinanceProject.id))) == 0

    body = {
        "client_id": client_id, "project_code": "MGMT-P1", "project_name": "Assigned project",
        "scope_text": "Prepare the technical deliverables", "start_date": "2026-12-01",
        "end_date": "2026-12-24", "project_type": kind,
    }
    if kind != "free_pilot":
        body["commercial"] = {
            "billing_type": "fixed_price", "scope_description": "Prepare the technical deliverables",
            "payment_terms": "30 days", "currency_code": "INR", "estimated_amount": "5000",
            "tax_percent": "0", "po_wo_reference": "PO-1",
        }
    with AuthAs(other) as api:
        assert [row["client_code"] for row in api.get(f"{REGISTER}/assigned").json()["clients"]] == ["MGMT-B"]
        assert api.post(f"{REGISTER}/assigned/projects", json=body).status_code == 404
    owner_projects = (
        "/api/bd-employee/direct/projects" if owner_role == "bd_employee" else f"{WORKFLOW}/bd/projects"
    )
    with AuthAs(owner) as api:
        assert [row["id"] for row in api.get(f"{REGISTER}/assigned").json()["clients"]] == [client_id]
        created = api.post(f"{REGISTER}/assigned/projects", json=body)
        assert created.status_code == 201, created.text
        project_id = created.json()["project_id"]
        assert api.get(f"{REGISTER}/assigned/assignment-options").json()["departments"]
        assert str(project_id) in api.get(f"{REGISTER}/assigned/summary").json()["projects"]
        assert str(project_id) in api.get(f"{REGISTER}/assigned/tracking").json()["projects"]
        assert api.get(f"{REGISTER}/assigned/{project_id}/tracking").status_code == 200
        assert api.get("/api/finance/management-projects/summary").status_code == 403
        assert api.post(f"{REGISTER}/assigned/projects", json=body).status_code in {409, 422}
        submitted = api.post(f"{owner_projects}/{project_id}/submit-finance")
        assert submitted.status_code == 200, submitted.text
        assert submitted.json()["workflow_status"] == "finance_approved"
        assert api.post(f"{owner_projects}/{project_id}/submit-finance").status_code >= 400
        assigned = api.post(f"{owner_projects}/{project_id}/assign-pm", json={"project_manager_id": pm.id})
        assert assigned.status_code == 200, assigned.text
    with AuthAs(other) as api:
        assert api.get(f"{REGISTER}/assigned/summary").json()["projects"] == {}
        assert api.get(f"{REGISTER}/assigned/tracking").json()["projects"] == {}
        assert api.get(f"{REGISTER}/assigned/{project_id}/tracking").status_code == 404
    with SessionLocal() as db:
        project = db.get(FinanceProject, project_id)
        link = db.get(ManagementProjectLink, project_id)
        assert link.bd_managed and link.management_client_id == client_id
        assert project.project_source_team == "management"
        assert project.project_source_person_name == manager.full_name
        assert project.created_by_id == owner.id
        assert db.get(ProjectWorkflow, project_id).bd_owner_user_id == owner.id
        assert db.scalar(select(func.count(GlobalNotification.id)).where(
            GlobalNotification.event_type == "workflow.project.bd_finance_review_only",
        )) == 1

    with AuthAs(finance) as api:
        review = api.post(f"{WORKFLOW}/finance/projects/{project_id}/review", json={"decision": "approve"})
        assert review.status_code == 403, review.text
        assignment = api.post(f"/api/finance/management-projects/{project_id}/assign-pm",
                              json={"project_manager_id": pm.id})
        assert assignment.status_code == 403, assignment.text
    with SessionLocal() as db:
        # The production regression suite executes the stages that lead to this delivery state.
        workflow = db.get(ProjectWorkflow, project_id)
        workflow.status = "in_progress"
        db.add(OrthoWorkPackage(
            project_id=project_id, package_code="PKG-1", package_name="Delivered package",
            current_stage="delivered", created_by_id=pm.id,
        ))
        db.commit()
    with AuthAs(pm) as api:
        completion = api.post(f"{WORKFLOW}/ortho/projects/{project_id}/complete", json={
            "completion_date": "2026-12-24", "final_delivery_reference": "shared://delivery",
        })
        assert completion.status_code == 200, completion.text
        assert completion.json()["workflow_status"] == "FEEDBACK_NOT_SENT"

    manual_path = f"{LIFECYCLE}/projects/{project_id}/feedback-responses/manual"
    with AuthAs(other) as api:
        assert api.get(f"{LIFECYCLE}/projects/{project_id}").status_code == 403
        assert api.post(manual_path, json={"response_type": "accepted", "comments": "Client accepted"}).status_code == 403
    with AuthAs(manager) as api:
        tracking = api.get(f"{REGISTER}/project-tracking").json()["projects"][0]
        assert tracking["assigned_bd_name"] == owner.full_name
        assert tracking["project_creator_name"] == owner.full_name
        assert not tracking["can_approve"] and not tracking["can_revoke"]
        for action in ("approve", "revoke-approval"):
            assert api.post(f"{REGISTER}/projects/{project_id}/{action}").status_code == 403

    with AuthAs(owner) as api:
        if kind == "regular":
            negative = api.post(manual_path, json={
                "response_type": "correction", "comments": "A correction is needed",
                "correction_description": "Correct the boundary on the delivered drawing",
            })
            assert negative.status_code == 201, negative.text
            classified = api.post(f"{LIFECYCLE}/feedback-responses/{negative.json()['id']}/classification",
                                  json={"classification": "correction"})
            assert classified.status_code == 200, classified.text
            with SessionLocal() as db:
                cycle_id = classified.json()["id"]
                cycle = db.get(ProjectReworkCycle, cycle_id)
                assert cycle.project_manager_user_id == pm.id
                assert cycle.opened_by_id == owner.id
                workflow = db.get(ProjectWorkflow, project_id)
                assert workflow.bd_owner_user_id == owner.id
                cycle.status = workflow.status = "REWORK_DELIVERED"
                complete_rework_operation(db, actor=pm, cycle_id=cycle_id, completion_date=date(2026, 12, 25))
                db.commit()
            resubmitted = api.post(f"{LIFECYCLE}/rework-cycles/{cycle_id}/resubmit", json={})
            assert resubmitted.status_code == 200, resubmitted.text
        positive = api.post(manual_path, json={"response_type": "accepted", "comments": "Client accepted"})
        assert positive.status_code == 201, positive.text
        response_id = positive.json()["id"]
        accepted = api.post(f"{LIFECYCLE}/feedback-responses/{response_id}/confirm-acceptance")
        assert accepted.status_code == 200, accepted.text
        assert accepted.json()["workflow_status"] == "READY_FOR_BILLING"

    with SessionLocal() as db:
        feedback = db.get(ProjectFeedbackResponse, response_id)
        assert feedback.classified_by_id == owner.id and feedback.classified_at is not None
        if kind == "free_pilot":
            with pytest.raises(ValueError, match="cannot be invoiced"):
                create_invoice_draft(db, actor=finance, project_id=project_id, payload=InvoiceDraftCreate(
                    invoice_number="FREE-PILOT", invoice_date=date(2026, 12, 24),
                    due_date=date(2026, 12, 31), amount=100,
                ))
        else:
            invoice = create_invoice_draft(db, actor=finance, project_id=project_id, payload=InvoiceDraftCreate(
                invoice_number="MGMT-INV-1", invoice_date=date(2026, 12, 24),
                due_date=date(2026, 12, 31), amount=5000,
            ))
            raise_invoice(db, actor=finance, invoice_id=invoice.id, payload=InvoiceRaise())
            record_invoice_payment(db, actor=finance, invoice_id=invoice.id, payload=InvoicePaymentCreate(
                payment_reference="MGMT-PAY-1", payment_date=date(2026, 12, 26), amount=5000,
            ))
            db.commit()
    with AuthAs(finance) as api:
        closed = api.post(f"{WORKFLOW}/finance/projects/{project_id}/close", json={"remarks": "Review complete"})
        assert closed.status_code == 200, closed.text
    with SessionLocal() as db:
        assert db.get(ProjectWorkflow, project_id).status.upper() == "CLOSED"
        assert db.scalar(select(func.count(ProjectInvoice.id)).where(
            ProjectInvoice.project_id == project_id,
        )) == (0 if kind == "free_pilot" else 1)
    with AuthAs(owner) as api:
        financial = api.get(f"{REGISTER}/assigned/summary").json()["projects"][str(project_id)]
        assert financial["received_inr"] == (0 if kind == "free_pilot" else 5000)
