"""BD Dashboard cards: Outstanding Payments and Rework in Progress.

Both counts are new summary fields (``outstanding_payments`` / ``rework_in_progress``); the legacy
``pending_finance`` and ``returned`` fields stay in the payload untouched.
"""
from datetime import date
from decimal import Decimal

import pytest

from app.core.database import SessionLocal
from app.models.entities import User
import app.main  # noqa: F401  (registers every model so the dashboard payload has all its tables)
from app.modules.finance.models import FinanceClient, FinanceProject
from app.modules.operations.lifecycle_models import (
    ProjectFeedbackResponse,
    ProjectInvoice,
    ProjectInvoiceBadDebt,
    ProjectInvoicePayment,
    ProjectReworkCycle,
)
from app.modules.operations.models import ProjectWorkflow
from app.modules.operations.workflow_service import bd_dashboard

ON = date(2026, 12, 5)


def _user(db, email, role="bd"):
    user = User(email=email, full_name=email, role=role, password_hash="test-only", is_active=True)
    db.add(user)
    db.flush()
    return user


def _project(db, code, owner):
    client = FinanceClient(client_code=f"CL-{code}", client_name=f"Client {code}", contact_person_name="C",
                           contact_person_phone="9999999999", source_person_name="S", source_team="bd_team",
                           created_by_id=owner.id)
    db.add(client)
    db.flush()
    project = FinanceProject(project_code=code, project_name=f"Project {code}", client_name=client.client_name,
                             client_id=client.id, project_source_team="bd_team", created_by_id=owner.id, is_active=True)
    db.add(project)
    db.flush()
    db.add(ProjectWorkflow(project_id=project.id, bd_owner_user_id=owner.id, performing_department_code="ortho", status="IN_PROGRESS",
                           created_by_id=owner.id, updated_by_id=owner.id))
    db.flush()
    return project


def _invoice(db, project, number, amount, owner, status="INVOICE_RAISED"):
    invoice = ProjectInvoice(project_id=project.id, invoice_number=number, status=status, invoice_date=ON, due_date=ON,
                             amount=Decimal(amount), tax_amount=Decimal("0"), currency="INR", total_inr=Decimal(amount),
                             created_by_id=owner.id)
    db.add(invoice)
    db.flush()
    return invoice


def _pay(db, invoice, ref, amount, owner):
    db.add(ProjectInvoicePayment(project_id=invoice.project_id, invoice_id=invoice.id, payment_reference=ref,
                                 payment_date=ON, amount=Decimal(amount), recorded_by_id=owner.id))
    db.flush()


def _rework(db, project, owner, number, status):
    response = ProjectFeedbackResponse(project_id=project.id, response_type="NEGATIVE")
    db.add(response)
    db.flush()
    db.add(ProjectReworkCycle(project_id=project.id, cycle_number=number, source_feedback_response_id=response.id,
                              status=status, correction_scope="fix", opened_by_id=owner.id))
    db.flush()


@pytest.fixture()
def world():
    with SessionLocal() as db:
        yield db, _user(db, "bd.owner@nakshatech.com"), _user(db, "bd.other@nakshatech.com")


def _summary(db, actor):
    return bd_dashboard(db, actor=actor, role="bd")["summary"]


def test_outstanding_payments_counts_each_project_once_and_applies_billing_rules(world):
    db, owner, _ = world
    unpaid = _project(db, "OP-UNPAID", owner)
    _invoice(db, unpaid, "I-1", "1000", owner)
    _invoice(db, unpaid, "I-2", "500", owner)             # second open invoice: still one project
    partial = _project(db, "OP-PARTIAL", owner)
    _pay(db, _invoice(db, partial, "I-3", "1000", owner), "P-1", "400", owner)
    settled = _project(db, "OP-SETTLED", owner)
    _pay(db, _invoice(db, settled, "I-4", "1000", owner), "P-2", "1000", owner)
    draft = _project(db, "OP-DRAFT", owner)
    _invoice(db, draft, "I-5", "1000", owner, status="INVOICE_DRAFT")
    cancelled = _project(db, "OP-CANCELLED", owner)
    _invoice(db, cancelled, "I-6", "1000", owner, status="INVOICE_CANCELLED")
    _project(db, "OP-NOINVOICE", owner)
    db.commit()

    summary = _summary(db, owner)
    assert summary["outstanding_payments"] == 2          # unpaid + partially paid
    assert {"pending_finance", "returned"} <= set(summary)   # legacy fields preserved


def test_approved_write_off_clears_outstanding_balance(world):
    db, owner, _ = world
    project = _project(db, "OP-WO", owner)
    invoice = _invoice(db, project, "I-7", "1000", owner)
    _pay(db, invoice, "P-3", "600", owner)
    assert _summary(db, owner)["outstanding_payments"] == 1
    db.add(ProjectInvoiceBadDebt(invoice_id=invoice.id, project_id=project.id, status="APPROVED",
                                 proposed_amount=Decimal("400"), approved_amount=Decimal("400"),
                                 recovered_amount=Decimal("0"), reason="uncollectable",
                                 collection_attempts="calls", proposed_by_id=owner.id))
    db.commit()
    assert _summary(db, owner)["outstanding_payments"] == 0


def test_rework_in_progress_follows_cycle_lifecycle_and_repeats(world):
    db, owner, _ = world
    active = _project(db, "RW-ACTIVE", owner)
    _rework(db, active, owner, 1, "REWORK_QC")
    delivered = _project(db, "RW-DELIVERED", owner)
    _rework(db, delivered, owner, 1, "REWORK_DELIVERED")      # delivered but not yet resubmitted
    resubmitted = _project(db, "RW-DONE", owner)
    _rework(db, resubmitted, owner, 1, "REWORK_RESUBMITTED")
    repeat = _project(db, "RW-REPEAT", owner)
    _rework(db, repeat, owner, 1, "REWORK_RESUBMITTED")
    _rework(db, repeat, owner, 2, "REWORK_PRODUCTION")        # second cycle counts again
    _project(db, "RW-NEGATIVE-ONLY", owner)                   # negative feedback without a cycle
    db.commit()

    assert _summary(db, owner)["rework_in_progress"] == 3     # active, delivered, repeat


def test_counts_respect_bd_project_visibility(world):
    db, owner, other = world
    _invoice(db, _project(db, "VIS-MINE-INV", owner), "I-8", "100", owner)
    _rework(db, _project(db, "VIS-MINE-RW", owner), owner, 1, "REWORK_QA")
    _invoice(db, _project(db, "VIS-THEIRS-INV", other), "I-9", "100", other)
    _rework(db, _project(db, "VIS-THEIRS-RW", other), other, 1, "REWORK_QA")
    db.commit()

    summary = _summary(db, owner)
    assert summary["outstanding_payments"] == 1 and summary["rework_in_progress"] == 1


# ---- lifecycle reconciliation: every project in exactly one card -----------------------------------------

def _set_status(db, project, status):
    workflow = db.query(ProjectWorkflow).filter(ProjectWorkflow.project_id == project.id).one()
    workflow.status = status
    db.flush()


def _cards(summary):
    return (summary["draft"], summary["active_projects"], summary["outstanding_payments"],
            summary["rework_in_progress"], summary["completion_pending"], summary["closed"])


def test_ready_for_billing_without_invoice_is_active_not_outstanding(world):
    db, owner, _ = world
    project = _project(db, "RECON-RFB", owner)
    _set_status(db, project, "READY_FOR_BILLING")
    db.commit()
    summary = _summary(db, owner)
    assert summary["active_projects"] == 1 and summary["outstanding_payments"] == 0


def test_ready_for_billing_with_raised_open_invoice_is_outstanding(world):
    db, owner, _ = world
    project = _project(db, "RECON-RFB-INV", owner)
    _set_status(db, project, "READY_FOR_BILLING")
    _invoice(db, project, "I-R1", "1000", owner)
    db.commit()
    summary = _summary(db, owner)
    assert summary["outstanding_payments"] == 1 and summary["active_projects"] == 0


def test_closed_project_with_historical_open_rework_counts_only_as_closed(world):
    db, owner, _ = world
    project = _project(db, "RECON-CLOSED", owner)
    _set_status(db, project, "CLOSED")
    _rework(db, project, owner, 1, "REWORK_RESUBMITTED")
    _rework(db, project, owner, 2, "REWORK_DELIVERED")        # stale open cycle on a closed project
    db.commit()
    summary = _summary(db, owner)
    assert summary["closed"] == 1 and summary["rework_in_progress"] == 0


def test_every_project_is_counted_in_exactly_one_card(world):
    db, owner, _ = world
    specs = [("R-DRAFT", "DRAFT"), ("R-PM", "PM_ASSIGNED"), ("R-TEAM", "TEAM_ASSIGNED"),
             ("R-RFB", "READY_FOR_BILLING"), ("R-CLP", "FINANCE_CLOSURE_PENDING"), ("R-CLOSED", "CLOSED"),
             ("R-REWORK", "REWORK_QA"), ("R-OVERDUE", "PAYMENT_OVERDUE"), ("R-LEGACY", "PENDING_FINANCE_APPROVAL")]
    projects = {}
    for code, status in specs:
        projects[code] = _project(db, code, owner)
        _set_status(db, projects[code], status)
    _rework(db, projects["R-REWORK"], owner, 1, "REWORK_QA")
    _invoice(db, projects["R-OVERDUE"], "I-R2", "500", owner)
    _rework(db, projects["R-CLOSED"], owner, 1, "REWORK_PRODUCTION")   # closed + stale rework
    _rework(db, projects["R-OVERDUE"], owner, 1, "REWORK_RESUBMITTED")  # finished rework must not count
    db.commit()

    data = bd_dashboard(db, actor=owner, role="bd")
    summary = data["summary"]
    categories = [p["dashboard_category"] for p in data["projects"]]
    assert len(categories) == summary["total"] == len(specs)          # all projects present, none duplicated
    assert sum(_cards(summary)) == summary["total"]                    # cards reconcile with the total
    by_code = {p["project_code"]: p["dashboard_category"] for p in data["projects"]}
    assert by_code["R-REWORK"] == "rework_in_progress" and by_code["R-CLOSED"] == "closed"
    assert by_code["R-OVERDUE"] == "outstanding_payments" and by_code["R-RFB"] == "active_projects"
    assert by_code["R-LEGACY"] == "active_projects"                    # legacy status is never dropped
    for card, key in (("draft", "draft"), ("active_projects", "active_projects"),
                      ("outstanding_payments", "outstanding_payments"), ("rework_in_progress", "rework_in_progress"),
                      ("closure_pending", "completion_pending"), ("closed", "closed")):
        assert summary[key] == categories.count(card)                  # card count == its project list
