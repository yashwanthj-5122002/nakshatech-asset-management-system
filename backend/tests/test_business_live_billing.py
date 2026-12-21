"""Business & Total Sell must show live Finance billing without manual re-entry.

Covers the live invoice/payment integration, month-end pending, FX safety, snapshot
preservation, BD Executive attribution and reconciliation of the three analytics panels.
"""
from datetime import date, datetime
from decimal import Decimal

import pytest

from app.core.database import SessionLocal
from app.models.entities import User
from app.modules.bd_employee.handoff_models import BdClientHandoff, BdEmployeeProjectLink
from app.modules.business.models import BusinessRecord
from app.modules.business.service import (
    UNASSIGNED_BD_KEY,
    business_employee_overview,
    business_overview,
)
from app.modules.finance.models import FinanceClient, FinanceProject
from app.modules.management_clients.models import ManagementClientIntake
from app.modules.management_projects.models import ManagementProjectLink
from app.modules.operations.lifecycle_models import (
    ProjectInvoice,
    ProjectInvoiceBadDebt,
    ProjectInvoicePayment,
)
from app.modules.operations.models import ProjectWorkflow

MONTH = "2026-12"


def _user(db, email, role, name):
    user = User(email=email, full_name=name, role=role, password_hash="test-only", is_active=True)
    db.add(user)
    db.flush()
    return user


def _client(db, code, creator_id=None, source="bd_team"):
    client = FinanceClient(client_code=code, client_name=f"Client {code}", contact_person_name="Contact", contact_person_phone="9999999999", source_person_name="Source", source_team=source, created_by_id=creator_id)
    db.add(client)
    db.flush()
    return client


def _project(db, code, *, client, creator, owner, department="ortho"):
    project = FinanceProject(
        project_code=code, project_name=f"Project {code}", client_name=client.client_name,
        client_id=client.id, project_source_team="bd_team", created_by_id=creator.id, is_active=True,
    )
    db.add(project)
    db.flush()
    db.add(ProjectWorkflow(
        project_id=project.id, bd_owner_user_id=owner.id, performing_department_code=department,
        created_by_id=creator.id, updated_by_id=creator.id,
    ))
    db.flush()
    return project


def _invoice(db, project, number, *, on, amount, tax="0", status="INVOICE_RAISED", currency="INR",
             total_inr=None, creator):
    total = Decimal(amount) + Decimal(tax)
    invoice = ProjectInvoice(
        project_id=project.id, invoice_number=number, status=status, invoice_date=on, due_date=on,
        amount=Decimal(amount), tax_amount=Decimal(tax), currency=currency, created_by_id=creator.id,
        total_inr=Decimal(total_inr) if total_inr is not None else (total if currency == "INR" else None),
    )
    db.add(invoice)
    db.flush()
    return invoice


def _payment(db, invoice, ref, *, on, amount, creator, inr=None, currency=None):
    payment = ProjectInvoicePayment(
        project_id=invoice.project_id, invoice_id=invoice.id, payment_reference=ref, payment_date=on,
        amount=Decimal(amount), recorded_by_id=creator.id, payment_currency=currency,
        inr_equivalent=Decimal(inr) if inr is not None else None,
    )
    db.add(payment)
    db.flush()
    return payment


@pytest.fixture()
def world():
    with SessionLocal() as db:
        management = _user(db, "mgmt@nakshatech.com", "management", "Management Viewer")
        manager = _user(db, "bdmanager@nakshatech.com", "bd", "BD Manager")
        emp_a = _user(db, "bd.a@nakshatech.com", "bd_employee", "BD Alpha")
        emp_b = _user(db, "bd.b@nakshatech.com", "bd_employee", "BD Bravo")
        emp_x = _user(db, "bd.x@nakshatech.com", "bd_employee", "BD Extra Not Test Account")
        finance = _user(db, "fin@nakshatech.com", "finance", "Finance Owner")
        yield db, dict(management=management, manager=manager, a=emp_a, b=emp_b, x=emp_x, finance=finance)


def _overview(db, actor, **kwargs):
    return business_overview(db, actor=actor, role="management", month=kwargs.get("month", MONTH))


def test_live_invoices_and_payments_show_without_saved_records_and_create_nothing(world):
    db, u = world
    client = _client(db, "C1", u["a"].id)
    project = _project(db, "P1", client=client, creator=u["a"], owner=u["a"])
    invoice = _invoice(db, project, "INV-1", on=date(2026, 12, 5), amount="1000", tax="180", creator=u["finance"])
    _payment(db, invoice, "PAY-1", on=date(2026, 12, 20), amount="500", creator=u["finance"])
    db.commit()

    data = _overview(db, u["management"])

    assert data.totals.total == 1180.0
    assert data.totals.released == 500.0
    assert data.totals.pending == 680.0
    row = next(r for r in data.rows if r.project_id == project.id)
    assert row.figure_source == "live" and row.record_id is None
    # Opening the dashboard must never create BusinessRecord rows.
    assert db.query(BusinessRecord).count() == 0
    assert MONTH in data.months


def test_draft_and_cancelled_invoices_are_excluded(world):
    db, u = world
    project = _project(db, "P2", client=_client(db, "C2", u["a"].id), creator=u["a"], owner=u["a"])
    _invoice(db, project, "INV-OK", on=date(2026, 12, 2), amount="100", creator=u["finance"])
    _invoice(db, project, "INV-DRAFT", on=date(2026, 12, 3), amount="999", status="INVOICE_DRAFT", creator=u["finance"])
    _invoice(db, project, "INV-CANC", on=date(2026, 12, 4), amount="888", status="INVOICE_CANCELLED", creator=u["finance"])
    db.commit()

    assert _overview(db, u["management"]).totals.total == 100.0


def test_payment_on_previous_month_invoice_is_released_but_not_pending_or_total(world):
    db, u = world
    project = _project(db, "P3", client=_client(db, "C3", u["a"].id), creator=u["a"], owner=u["a"])
    november = _invoice(db, project, "INV-NOV", on=date(2026, 11, 10), amount="1000", creator=u["finance"])
    _payment(db, november, "PAY-DEC", on=date(2026, 12, 8), amount="1000", creator=u["finance"])
    db.commit()

    december = _overview(db, u["management"])
    assert (december.totals.total, december.totals.released, december.totals.pending) == (0.0, 1000.0, 0.0)

    # November's invoice was still fully outstanding at November month-end.
    previous = business_overview(db, actor=u["management"], role="management", month="2026-11")
    assert (previous.totals.total, previous.totals.released, previous.totals.pending) == (1000.0, 0.0, 1000.0)


def test_pending_is_month_end_balance_and_respects_approved_write_off(world):
    db, u = world
    project = _project(db, "P4", client=_client(db, "C4", u["a"].id), creator=u["a"], owner=u["a"])
    invoice = _invoice(db, project, "INV-WO", on=date(2026, 11, 3), amount="1000", creator=u["finance"])
    _payment(db, invoice, "PAY-A", on=date(2026, 11, 20), amount="300", creator=u["finance"])
    _payment(db, invoice, "PAY-LATER", on=date(2026, 12, 2), amount="100", creator=u["finance"])
    db.add(ProjectInvoiceBadDebt(
        project_id=project.id, invoice_id=invoice.id, status="APPROVED", proposed_amount=Decimal("200"),
        approved_amount=Decimal("200"), recovered_amount=Decimal("0"), reason="x", collection_attempts="y",
        proposed_by_id=u["finance"].id, reviewed_at=datetime(2026, 12, 10),
    ))
    db.commit()

    november = business_overview(db, actor=u["management"], role="management", month="2026-11")
    # Nov month-end: 1000 - 300 paid; the December write-off and payment are not yet in effect.
    assert november.totals.pending == 700.0
    assert november.totals.written_off == 0.0  # December approval is not yet in effect
    # The write-off is never reported as money received.
    assert november.totals.released == 300.0


def test_foreign_currency_without_fx_is_flagged_not_summed(world):
    db, u = world
    project = _project(db, "P5", client=_client(db, "C5", u["a"].id), creator=u["a"], owner=u["a"])
    _invoice(db, project, "INV-INR", on=date(2026, 12, 2), amount="100", creator=u["finance"])
    _invoice(db, project, "INV-USD-NOFX", on=date(2026, 12, 3), amount="50", currency="USD", creator=u["finance"])
    _invoice(db, project, "INV-USD-FX", on=date(2026, 12, 4), amount="10", currency="USD", total_inr="830", creator=u["finance"])
    db.commit()

    totals = _overview(db, u["management"]).totals
    assert totals.total == 930.0  # 100 INR + 830 INR-locked USD; the unconverted USD 50 is not invented
    assert totals.fx_missing_invoices == 1


def test_saved_and_verified_snapshots_are_preserved_and_labelled(world):
    db, u = world
    project = _project(db, "P6", client=_client(db, "C6", u["a"].id), creator=u["a"], owner=u["a"])
    _invoice(db, project, "INV-6", on=date(2026, 12, 2), amount="100", creator=u["finance"])
    db.add(BusinessRecord(
        project_id=project.id, reporting_month=MONTH, department_code="lidar", amount_total=Decimal("777"),
        amount_released=Decimal("111"), amount_pending=Decimal("666"), status="verified",
        verified_at=datetime(2026, 12, 21),
    ))
    db.commit()

    data = _overview(db, u["management"])
    row = next(r for r in data.rows if r.project_id == project.id)
    assert row.figure_source == "verified"
    assert (row.amount_total, row.amount_released, row.amount_pending) == (777.0, 111.0, 666.0)
    assert row.billing.total == 100.0  # live figure still visible beside the verified snapshot
    assert row.department_code == "lidar"  # saved department snapshot is not overwritten
    assert data.totals.verified_rows == 1


def test_bd_executive_attribution_is_deterministic_and_unique(world):
    db, u = world
    # 1) direct owner who is not a BD01-BD05 test account
    direct = _project(db, "P-DIRECT", client=_client(db, "CD", u["x"].id), creator=u["x"], owner=u["x"])
    # 2) approved handoff: manager created the project for employee A
    handoff_client = _client(db, "CH", u["a"].id)
    handoff_project = _project(db, "P-HANDOFF", client=handoff_client, creator=u["manager"], owner=u["manager"])
    handoff = BdClientHandoff(
        employee_user_id=u["a"].id, company_name="H", contact_person="H", status="approved",
        registered_client_id=handoff_client.id,
    )
    db.add(handoff)
    db.flush()
    db.add(BdEmployeeProjectLink(
        project_id=handoff_project.id, request_id=handoff.id, employee_user_id=u["a"].id, manager_user_id=u["manager"].id,
    ))
    # 3) Management-assigned project owned by employee B
    mgmt_client = _client(db, "CM", u["management"].id, source="management")
    mgmt_project = _project(db, "P-MGMT", client=mgmt_client, creator=u["management"], owner=u["b"])
    intake = ManagementClientIntake(
        client_code="MC1", client_name="Mgmt Client", contact_person_name="X", source_person_name="X",
        created_by_id=u["management"].id, assigned_bd_user_id=u["b"].id, is_active=True,
    )
    db.add(intake)
    db.flush()
    db.add(ManagementProjectLink(
        project_id=mgmt_project.id, management_client_id=intake.id, finance_client_id=mgmt_client.id,
        source_person_name="X", created_by_id=u["management"].id, bd_managed=True,
    ))
    # 4) Finance-owned project with no BD mapping -> Unassigned BD
    orphan = _project(db, "P-ORPHAN", client=_client(db, "CO", u["finance"].id), creator=u["finance"], owner=u["finance"])
    for project in (direct, handoff_project, mgmt_project, orphan):
        _invoice(db, project, f"INV-{project.project_code}", on=date(2026, 12, 6), amount="100", creator=u["finance"])
    db.commit()

    data = _overview(db, u["management"])
    by_name = {item.label: item for item in data.by_bd_executive}
    assert by_name["BD Extra Not Test Account"].project_count == 1
    assert by_name["BD Alpha"].project_count == 1   # handoff credits the employee, not the manager
    assert by_name["BD Bravo"].project_count == 1   # management-assigned
    assert by_name["Unassigned BD"].key == UNASSIGNED_BD_KEY and by_name["Unassigned BD"].project_count == 1
    assert "BD Manager" not in by_name
    # Each project is credited exactly once and every panel reconciles with the KPI total.
    assert sum(item.project_count for item in data.by_bd_executive) == 4
    for panel in (data.by_bd_executive, data.by_department, data.by_client):
        assert round(sum(item.total for item in panel), 2) == data.totals.total == 400.0
    assert all(row.bd_attribution_verified is False for row in data.rows)


def test_closed_project_keeps_history_and_unmapped_department_is_not_ortho(world):
    db, u = world
    project = _project(db, "P-CLOSED", client=_client(db, "CC", u["a"].id), creator=u["a"], owner=u["a"], department="civil")
    project.is_active = False
    _invoice(db, project, "INV-CLOSED", on=date(2026, 12, 9), amount="250", creator=u["finance"])
    # A project with no workflow at all has no persisted department.
    bare = FinanceProject(project_code="P-BARE", project_name="Bare", client_name="Bare", project_source_team="bd_team", is_active=True)
    db.add(bare)
    db.flush()
    _invoice(db, bare, "INV-BARE", on=date(2026, 12, 9), amount="50", creator=u["finance"])
    db.commit()

    data = _overview(db, u["management"])
    departments = {item.label: item.total for item in data.by_department}
    assert departments["Civil"] == 250.0
    assert departments["Unassigned"] == 50.0
    # Registered departments are listed even with no activity, but nothing is mis-credited to Ortho.
    assert departments["Ortho"] == 0.0


def test_employee_overview_is_limited_to_authorized_projects(world):
    db, u = world
    mine = _project(db, "P-MINE", client=_client(db, "CMINE", u["a"].id), creator=u["a"], owner=u["a"])
    theirs = _project(db, "P-THEIRS", client=_client(db, "CTHEIRS", u["b"].id), creator=u["b"], owner=u["b"])
    for project in (mine, theirs):
        _invoice(db, project, f"INV-{project.project_code}", on=date(2026, 12, 6), amount="100", creator=u["finance"])
    db.commit()

    data = business_employee_overview(db, month=MONTH, project_ids={mine.id})
    assert [row.project_code for row in data.rows] == ["P-MINE"]
    assert data.totals.total == 100.0
    assert [item.label for item in data.by_bd_executive] == ["BD Alpha"]


def test_panels_list_every_department_have_no_cap_and_reconcile_counts(world):
    from app.core.departments import department_options

    db, u = world
    owner = u['a']
    # 10 clients / projects (more than the old top-8 cap), all in one department.
    for index in range(10):
        project = _project(db, f'P-CAP{index}', client=_client(db, f'CAP{index}', owner.id), creator=owner, owner=owner, department='civil')
        _invoice(db, project, f'INV-CAP{index}', on=date(2026, 12, 3), amount=str(100 + index), creator=u['finance'])
    db.commit()

    data = _overview(db, u['management'])

    assert data.totals.project_count == 10
    registered = {option['code'] for option in department_options()}
    assert registered <= {item.key for item in data.by_department}
    zero = [item for item in data.by_department if item.key != 'civil']
    assert zero and all(item.total == 0 and item.project_count == 0 for item in zero)
    assert len(data.by_client) == 10  # no top-8 restriction
    for panel in (data.by_department, data.by_bd_executive, data.by_client):
        assert sum(item.project_count for item in panel) == data.totals.project_count == 10
        assert round(sum(item.total for item in panel), 2) == data.totals.total


def test_written_off_bad_debt_is_shown_separately_so_total_reconciles(world):
    db, u = world
    project = _project(db, "P-WO2", client=_client(db, "C-WO2", u["a"].id), creator=u["a"], owner=u["a"])
    invoice = _invoice(db, project, "INV-WO2", on=date(2026, 12, 3), amount="1000", creator=u["finance"])
    _payment(db, invoice, "PAY-WO2", on=date(2026, 12, 5), amount="300", creator=u["finance"])
    db.add(ProjectInvoiceBadDebt(
        project_id=project.id, invoice_id=invoice.id, status="APPROVED", proposed_amount=Decimal("700"),
        approved_amount=Decimal("700"), recovered_amount=Decimal("0"), reason="x", collection_attempts="y",
        proposed_by_id=u["finance"].id, reviewed_at=datetime(2026, 12, 10),
    ))
    db.commit()

    december = business_overview(db, actor=u["management"], role="management", month="2026-12")
    totals = december.totals
    assert (totals.total, totals.released, totals.pending, totals.written_off) == (1000.0, 300.0, 0.0, 700.0)
    assert totals.released + totals.pending + totals.written_off == totals.total
