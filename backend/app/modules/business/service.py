from __future__ import annotations

import calendar
import json
from datetime import date, datetime, timedelta
from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy import func, inspect, or_, select
from sqlalchemy.orm import Session, selectinload

from app.core.roles import (
    ADMIN_ROLE,
    BD_ROLE,
    FINANCE_ROLE,
    MANAGEMENT_ROLE,
    role_is_allowed,
)
from app.core.departments import department_options, normalize_department_code
from app.lib.reporting_month import normalize_reporting_month
from app.models.entities import User, utc_now
from app.modules.business.models import BusinessRecord, BusinessRecordHistory
from app.modules.business.schemas import (
    BusinessBillingSuggestion,
    BusinessBreakdownRow,
    BusinessHistoryEntry,
    BusinessMonthPoint,
    BusinessOverview,
    BusinessRecordRow,
    BusinessRecordUpsertRequest,
    BusinessTotals,
)
from app.modules.bd_employee import models as _bd_employee_models  # noqa: F401  (registers prospect table for handoff FKs)
from app.modules.bd_employee.handoff_models import BdClientHandoff, BdEmployeeProjectLink
from app.modules.finance.models import FinanceClient, FinanceProject, FinanceProjectMasterProfile
from app.modules.finance.sales_revenue_service import (
    _decimal,
    _invoice_total,
    _invoice_total_inr,
    _payment_inr,
)
from app.modules.finance.visibility import exclude_hidden_projects
from app.modules.management_clients.models import ManagementClientIntake
from app.modules.management_projects.models import ManagementProjectLink
from app.modules.operations.lifecycle_models import ProjectInvoice, ProjectInvoiceBadDebt, ProjectInvoicePayment
from app.modules.operations.lifecycle_service import approved_bad_debt_remaining
from app.modules.operations.models import ProjectWorkflow, ProjectWorkstream
from app.modules.operations.service import TECHNICAL_DEPARTMENT_LABELS, TECHNICAL_ROLE_DEPARTMENT_MAP

ENTER_ROLES = {FINANCE_ROLE, ADMIN_ROLE}
TOTALS_ROLES = {FINANCE_ROLE, BD_ROLE, MANAGEMENT_ROLE, ADMIN_ROLE}
DEFAULT_DEPARTMENT = "ortho"
# A project with no persisted department assignment is reported as Unassigned, never guessed as Ortho.
UNASSIGNED_DEPARTMENT = "unassigned"
UNASSIGNED_BD_KEY = "unassigned_bd"
UNASSIGNED_BD_LABEL = "Unassigned BD"
# Invoices that are not yet (or no longer) business: same exclusions Finance reporting applies.
INELIGIBLE_INVOICE_STATUSES = ("INVOICE_DRAFT", "INVOICE_CANCELLED")
BD_EXECUTIVE_ROLES = ("bd_employee", "bd")
_MONEY = Decimal("0.01")
TRACKED_AMOUNT_FIELDS = ("amount_total", "amount_released", "amount_pending")
HISTORY_MONTHS = 12


def _month_label(month: str) -> str:
    try:
        return datetime.strptime(month, "%Y-%m").strftime("%b %Y")
    except ValueError:
        return month


def _month_bounds(month: str) -> tuple[date, date]:
    year, month_number = (int(part) for part in month.split("-"))
    last_day = calendar.monthrange(year, month_number)[1]
    return date(year, month_number, 1), date(year, month_number, last_day)


def _department_label(code: str | None) -> str:
    if not code or code == UNASSIGNED_DEPARTMENT:
        return "Unassigned"
    return TECHNICAL_DEPARTMENT_LABELS.get(code, code.replace("_", " ").title())


def _is_project_manager(db: Session, user_id: int) -> bool:
    workstream = db.scalar(
        select(ProjectWorkstream.id).where(
            ProjectWorkstream.project_manager_user_id == user_id,
            ProjectWorkstream.is_active.is_(True),
        ).limit(1)
    )
    if workstream is not None:
        return True
    profile = db.scalar(
        select(FinanceProjectMasterProfile.project_id).where(
            FinanceProjectMasterProfile.project_manager_id == user_id
        ).limit(1)
    )
    return profile is not None


def _available_months(db: Session, project_ids: set[int] | None = None) -> list[str]:
    """Months with a saved record OR live billing activity (invoices / payments)."""
    statement = select(BusinessRecord.reporting_month).distinct()
    if project_ids is not None:
        statement = statement.where(BusinessRecord.project_id.in_(project_ids))
    months = set(db.scalars(statement))
    invoice_dates = select(ProjectInvoice.invoice_date).where(
        func.upper(func.coalesce(ProjectInvoice.status, "")).not_in(INELIGIBLE_INVOICE_STATUSES)
    ).distinct()
    payment_dates = select(ProjectInvoicePayment.payment_date).distinct()
    if project_ids is not None:
        invoice_dates = invoice_dates.where(ProjectInvoice.project_id.in_(project_ids))
        payment_dates = payment_dates.where(ProjectInvoicePayment.project_id.in_(project_ids))
    for value in list(db.scalars(invoice_dates)) + list(db.scalars(payment_dates)):
        if value is not None:
            months.add(value.strftime("%Y-%m"))
    return sorted(months, reverse=True)


def _quantize(value: Decimal) -> Decimal:
    return value.quantize(_MONEY)


def _eligible_status_clause():
    return func.upper(func.coalesce(ProjectInvoice.status, "")).not_in(INELIGIBLE_INVOICE_STATUSES)


def _billing_activity_project_ids(db: Session, *, month: str, project_ids: set[int] | None = None) -> set[int]:
    """Projects with an eligible invoice dated, or a payment received, in the month.

    Includes closed / inactive projects so historical business never disappears.
    """
    start, end = _month_bounds(month)
    invoices = select(ProjectInvoice.project_id).where(
        ProjectInvoice.invoice_date >= start, ProjectInvoice.invoice_date <= end, _eligible_status_clause(),
    )
    payments = select(ProjectInvoicePayment.project_id).join(
        ProjectInvoice, ProjectInvoice.id == ProjectInvoicePayment.invoice_id
    ).where(
        ProjectInvoicePayment.payment_date >= start, ProjectInvoicePayment.payment_date <= end, _eligible_status_clause(),
    )
    if project_ids is not None:
        invoices = invoices.where(ProjectInvoice.project_id.in_(project_ids))
        payments = payments.where(ProjectInvoicePayment.project_id.in_(project_ids))
    return {int(value) for value in db.scalars(invoices.distinct())} | {int(value) for value in db.scalars(payments.distinct())}


def _advance_applied_original_asof(db: Session, invoices: dict[int, ProjectInvoice], as_of: date) -> dict[int, Decimal]:
    """Client-advance applied to each invoice by month-end, in the invoice's own currency.

    Reads the existing client-advance ledger (never a duplicate payment row), same as Finance.
    """
    if not invoices or not inspect(db.get_bind()).has_table("client_advance_transactions"):
        return {}
    from app.modules.finance.advance import ClientAdvanceTransaction

    rows = db.execute(
        select(ClientAdvanceTransaction.adjusted_invoice_id, func.sum(ClientAdvanceTransaction.adjusted_amount_inr))
        .where(
            ClientAdvanceTransaction.adjusted_invoice_id.in_(list(invoices)),
            ClientAdvanceTransaction.is_reversed.is_(False),
            or_(ClientAdvanceTransaction.adjusted_at.is_(None),
                ClientAdvanceTransaction.adjusted_at < datetime.combine(as_of + timedelta(days=1), datetime.min.time())),
        ).group_by(ClientAdvanceTransaction.adjusted_invoice_id)
    ).all()
    result: dict[int, Decimal] = {}
    for invoice_id, applied_inr in rows:
        invoice = invoices.get(int(invoice_id))
        total = _invoice_total(invoice) if invoice is not None else Decimal("0")
        total_inr = _invoice_total_inr(invoice) if invoice is not None else Decimal("0")
        if invoice is not None and total > 0 and total_inr > 0:
            result[int(invoice_id)] = _quantize(_decimal(applied_inr) * total / total_inr)
    return result


def _billing_suggestions(db: Session, *, project_ids: list[int], month: str) -> dict[int, BusinessBillingSuggestion]:
    """Live month figures (INR) straight from the authoritative Finance invoice / payment tables.

    Total    = eligible invoices dated inside the month (draft / cancelled excluded), INR locked value
    Released = actual client payments dated inside the month (any eligible invoice, incl. earlier months)
    Pending  = month-end outstanding balance of THOSE invoices: invoice - payments up to month-end
               - advance applied - approved write-offs (never a plain total - released)
    Nothing is written; foreign-currency items without an FX rate are counted, never guessed.
    """
    if not project_ids:
        return {}
    start, end = _month_bounds(month)

    invoices = {
        row.id: row for row in db.scalars(select(ProjectInvoice).where(
            ProjectInvoice.project_id.in_(project_ids),
            ProjectInvoice.invoice_date >= start, ProjectInvoice.invoice_date <= end,
            _eligible_status_clause(),
        )).all()
    }
    month_payments = db.execute(
        select(ProjectInvoicePayment, ProjectInvoice).join(
            ProjectInvoice, ProjectInvoice.id == ProjectInvoicePayment.invoice_id
        ).where(
            ProjectInvoicePayment.project_id.in_(project_ids),
            ProjectInvoicePayment.payment_date >= start, ProjectInvoicePayment.payment_date <= end,
            _eligible_status_clause(),
        )
    ).all()

    payments_to_month_end: dict[int, Decimal] = {}
    bad_debts: dict[int, ProjectInvoiceBadDebt] = {}
    if invoices:
        for invoice_id, paid in db.execute(
            select(ProjectInvoicePayment.invoice_id, func.coalesce(func.sum(ProjectInvoicePayment.amount), 0))
            .where(ProjectInvoicePayment.invoice_id.in_(list(invoices)), ProjectInvoicePayment.payment_date <= end)
            .group_by(ProjectInvoicePayment.invoice_id)
        ).all():
            payments_to_month_end[int(invoice_id)] = _decimal(paid)
        bad_debts = {
            row.invoice_id: row for row in db.scalars(
                select(ProjectInvoiceBadDebt).where(ProjectInvoiceBadDebt.invoice_id.in_(list(invoices)))
            ).all()
        }
    advances = _advance_applied_original_asof(db, invoices, end)

    totals: dict[int, dict] = {}

    def bucket(project_id: int) -> dict:
        return totals.setdefault(int(project_id), {
            "total": Decimal("0"), "released": Decimal("0"), "pending": Decimal("0"), "written_off": Decimal("0"),
            "invoices": 0, "payments": 0, "fx_inv": 0, "fx_pay": 0,
        })

    for invoice in invoices.values():
        row = bucket(invoice.project_id)
        original_total = _invoice_total(invoice)
        total_inr = _invoice_total_inr(invoice)
        if original_total > 0 and total_inr <= 0:
            row["fx_inv"] += 1  # foreign-currency invoice with no FX snapshot: surfaced, not invented
            continue
        row["invoices"] += 1
        row["total"] += total_inr
        # Month-end balance in the invoice's own currency, then converted at the invoice's locked rate.
        write_off = Decimal("0")
        bad_debt = bad_debts.get(invoice.id)
        if bad_debt is not None and not (bad_debt.reviewed_at is not None and bad_debt.reviewed_at.date() > end):
            write_off = approved_bad_debt_remaining(bad_debt)
        balance = max(
            original_total - payments_to_month_end.get(invoice.id, Decimal("0"))
            - advances.get(invoice.id, Decimal("0")) - write_off,
            Decimal("0"),
        )
        if original_total > 0:
            row["pending"] += _quantize(balance * total_inr / original_total)
            row["written_off"] += _quantize(write_off * total_inr / original_total)

    seen_payments: set[int] = set()
    for payment, invoice in month_payments:
        if payment.id in seen_payments:
            continue
        seen_payments.add(payment.id)
        row = bucket(payment.project_id)
        released = _payment_inr(payment, invoice)
        if _decimal(payment.amount) > 0 and released <= 0:
            row["fx_pay"] += 1
            continue
        row["payments"] += 1
        row["released"] += released

    return {
        project_id: BusinessBillingSuggestion(
            total=float(_quantize(data["total"])),
            released=float(_quantize(data["released"])),
            pending=float(_quantize(data["pending"])),
            written_off=float(_quantize(data["written_off"])),
            currency="INR",
            invoice_count=data["invoices"],
            payment_count=data["payments"],
            fx_missing_invoices=data["fx_inv"],
            fx_missing_payments=data["fx_pay"],
        )
        for project_id, data in totals.items()
    }


def _persisted_department(workflow: ProjectWorkflow | None, streams: list[ProjectWorkstream]) -> str:
    """Department from persisted assignments only; unmapped projects stay Unassigned (no double counting)."""
    code = normalize_department_code(workflow.performing_department_code) if workflow is not None else None
    if code:
        return code
    codes = {normalize_department_code(row.department_code) for row in streams} - {None}
    # A project is credited to one department; ambiguous multi-department projects are not split or guessed.
    return next(iter(codes)) if len(codes) == 1 else UNASSIGNED_DEPARTMENT


def _bd_executives(
    db: Session,
    projects: list[FinanceProject],
    workflows: dict[int, ProjectWorkflow],
) -> dict[int, dict]:
    """Resolve at most ONE responsible BD Executive per project from persisted ownership links.

    Reuses the deterministic priority of the BD Manager My-Team report, generalised to every BD
    account (no BD01-BD05 test list):
      0 Management-assigned project (bd_managed link, active intake, workflow owner matches)
      1 Approved BD handoff project link
      2 Direct creator who is also the workflow BD owner (BD employee)
      3 BD Manager project on a BD employee's own registered client
      4 Workflow BD owner who holds a BD role (e.g. a BD Manager's own project)
    Ties break by the lowest user id so a project is never credited twice. Projects with no valid
    mapping are absent from the result (reported as Unassigned BD). This is CURRENT ownership - it
    is never presented as a verified historical snapshot.
    """
    project_ids = [project.id for project in projects]
    if not project_ids:
        return {}
    by_id = {project.id: project for project in projects}
    candidates: dict[int, list[tuple[int, int, str]]] = {}

    def add(project_id: int, rank: int, user_id: int | None, basis: str) -> None:
        if user_id is not None:
            candidates.setdefault(project_id, []).append((rank, int(user_id), basis))

    for link, intake in db.execute(
        select(ManagementProjectLink, ManagementClientIntake).join(
            ManagementClientIntake, ManagementClientIntake.id == ManagementProjectLink.management_client_id
        ).where(
            ManagementProjectLink.project_id.in_(project_ids),
            ManagementProjectLink.bd_managed.is_(True),
            ManagementClientIntake.assigned_bd_user_id.is_not(None),
            ManagementClientIntake.is_active.is_(True),
        )
    ).all():
        workflow = workflows.get(link.project_id)
        if workflow is not None and workflow.bd_owner_user_id == intake.assigned_bd_user_id:
            add(link.project_id, 0, intake.assigned_bd_user_id, "management_assigned")

    links = db.scalars(select(BdEmployeeProjectLink).where(BdEmployeeProjectLink.project_id.in_(project_ids))).all()
    handoffs = {
        row.id: row for row in db.scalars(select(BdClientHandoff).where(
            BdClientHandoff.id.in_([link.request_id for link in links])
        )).all()
    } if links else {}
    for link in links:
        handoff = handoffs.get(link.request_id)
        project = by_id.get(link.project_id)
        if (handoff is not None and project is not None and handoff.status == "approved"
                and handoff.employee_user_id == link.employee_user_id
                and handoff.registered_client_id == project.client_id):
            add(link.project_id, 1, link.employee_user_id, "approved_handoff")

    client_ids = {project.client_id for project in projects if project.client_id is not None}
    clients = {
        row.id: row for row in db.scalars(select(FinanceClient).where(FinanceClient.id.in_(client_ids))).all()
    } if client_ids else {}
    user_ids = {
        value for value in (
            [workflows[pid].bd_owner_user_id for pid in workflows]
            + [project.created_by_id for project in projects]
            + [client.created_by_id for client in clients.values()]
            + [candidate[1] for rows in candidates.values() for candidate in rows]
        ) if value is not None
    }
    users = {
        user.id: user for user in db.scalars(select(User).where(User.id.in_(user_ids))).all()
    } if user_ids else {}

    def role_of(user_id: int | None) -> str:
        user = users.get(user_id) if user_id is not None else None
        return (user.role or "").strip().lower() if user is not None else ""

    for project in projects:
        workflow = workflows.get(project.id)
        if workflow is None:
            continue
        owner = workflow.bd_owner_user_id
        client = clients.get(project.client_id) if project.client_id is not None else None
        if owner is not None and project.created_by_id == owner and role_of(owner) == "bd_employee":
            add(project.id, 2, owner, "direct_owner")
        if (owner is not None and project.created_by_id == owner and role_of(owner) == "bd"
                and client is not None and client.created_by_id is not None
                and role_of(client.created_by_id) == "bd_employee"):
            add(project.id, 3, client.created_by_id, "client_owner")
        if owner is not None and role_of(owner) in BD_EXECUTIVE_ROLES:
            add(project.id, 4, owner, "workflow_bd_owner")

    result: dict[int, dict] = {}
    for project_id, options in candidates.items():
        rank, user_id, basis = min(options)  # lowest rank, then lowest user id
        user = users.get(user_id)
        result[project_id] = {
            "bd_executive_user_id": user_id,
            "bd_executive_name": user.full_name if user is not None else None,
            "bd_executive_basis": basis,
        }
    return result


def _project_attribution(db: Session, projects: list[FinanceProject]) -> dict[int, dict]:
    """Resolve each project's PM, department and BD Executive once, avoiding per-project queries."""
    project_ids = [project.id for project in projects]
    if not project_ids:
        return {}

    workstreams = list(db.scalars(
        select(ProjectWorkstream).where(
            ProjectWorkstream.project_id.in_(project_ids),
            ProjectWorkstream.is_active.is_(True),
        ).order_by(ProjectWorkstream.department_code, ProjectWorkstream.sequence_order)
    ).all())
    workflows = {
        row.project_id: row for row in db.scalars(
            select(ProjectWorkflow).where(ProjectWorkflow.project_id.in_(project_ids))
        ).all()
    }
    streams_by_project: dict[int, list[ProjectWorkstream]] = {}
    workstream_map: dict[int, ProjectWorkstream] = {}
    for row in workstreams:
        streams_by_project.setdefault(row.project_id, []).append(row)
        if row.project_manager_user_id is None:
            continue
        current = workstream_map.get(row.project_id)
        # Prefer the Ortho workstream, otherwise the earliest sequence with a PM set.
        if current is None or (row.department_code == DEFAULT_DEPARTMENT and current.department_code != DEFAULT_DEPARTMENT):
            workstream_map[row.project_id] = row

    user_ids: set[int] = set()
    for project in projects:
        profile = project.master_profile
        if profile is not None and profile.project_manager_id is not None:
            user_ids.add(profile.project_manager_id)
    for row in workstream_map.values():
        if row.project_manager_user_id is not None:
            user_ids.add(row.project_manager_user_id)
    users = {user.id: user for user in db.scalars(select(User).where(User.id.in_(user_ids))).all()} if user_ids else {}
    executives = _bd_executives(db, projects, workflows)

    attribution: dict[int, dict] = {}
    for project in projects:
        profile = project.master_profile
        pm_id: int | None = None
        if profile is not None and profile.project_manager_id is not None:
            pm_id = profile.project_manager_id
        elif project.id in workstream_map:
            pm_id = workstream_map[project.id].project_manager_user_id
        manager = users.get(pm_id) if pm_id is not None else None
        attribution[project.id] = {
            "project_manager_user_id": pm_id,
            "project_manager_name": manager.full_name if manager else None,
            "department_code": _persisted_department(workflows.get(project.id), streams_by_project.get(project.id, [])),
            **executives.get(project.id, {}),
        }
    return attribution


def _project_rows(
    db: Session,
    *,
    month: str,
    only_pm_user_id: int | None = None,
    allowed_project_ids: set[int] | None = None,
) -> list[BusinessRecordRow]:
    record_statement = select(BusinessRecord).where(BusinessRecord.reporting_month == month)
    if allowed_project_ids is not None:
        record_statement = record_statement.where(BusinessRecord.project_id.in_(allowed_project_ids))
    records = {record.project_id: record for record in db.scalars(record_statement).all()}

    # Always include active projects for entry, plus any project that already has a recorded
    # month OR live billing activity in it, so historic business never disappears when a
    # project is closed.
    billing_ids = _billing_activity_project_ids(db, month=month, project_ids=allowed_project_ids)
    statement = (
        select(FinanceProject)
        .options(selectinload(FinanceProject.master_profile), selectinload(FinanceProject.client))
        .order_by(FinanceProject.project_code, FinanceProject.id)
    )
    conditions = [FinanceProject.is_active.is_(True)]
    if records:
        conditions.append(FinanceProject.id.in_(list(records)))
    if billing_ids:
        conditions.append(FinanceProject.id.in_(list(billing_ids)))
    statement = statement.where(or_(*conditions))
    if allowed_project_ids is not None:
        statement = statement.where(FinanceProject.id.in_(allowed_project_ids))
    statement = exclude_hidden_projects(db, statement)
    projects = list(db.scalars(statement).all())

    attribution = _project_attribution(db, projects)
    suggestions = _billing_suggestions(db, project_ids=[project.id for project in projects], month=month)

    rows: list[BusinessRecordRow] = []
    for project in projects:
        info = attribution.get(project.id, {})
        record = records.get(project.id)
        pm_id = info.get("project_manager_user_id")
        if only_pm_user_id is not None:
            if pm_id != only_pm_user_id and (record is None or record.project_manager_user_id != only_pm_user_id):
                continue
        rows.append(_row_payload(
            project,
            info,
            record,
            suggestions.get(project.id, BusinessBillingSuggestion()),
        ))
    return rows


def _row_payload(
    project: FinanceProject,
    info: dict,
    record: BusinessRecord | None,
    billing: BusinessBillingSuggestion,
) -> BusinessRecordRow:
    client = project.client
    department_code = record.department_code if record is not None else info.get("department_code", UNASSIGNED_DEPARTMENT)
    # A saved / verified snapshot is preserved exactly; otherwise show the live Finance billing figures.
    if record is not None:
        source = "verified" if record.status == "verified" else "saved"
        total, released, pending = float(record.amount_total), float(record.amount_released), float(record.amount_pending)
        currency = record.currency
    else:
        source = "live"
        total, released, pending = billing.total, billing.released, billing.pending
        currency = "INR"
    return BusinessRecordRow(
        record_id=record.id if record is not None else None,
        project_id=project.id,
        project_code=project.project_code,
        project_name=project.project_name,
        client_id=(record.client_id if record is not None and record.client_id is not None else (client.id if client else None)),
        client_code=client.client_code if client else None,
        client_name=client.client_name if client else project.client_name,
        project_manager_user_id=(record.project_manager_user_id if record is not None and record.project_manager_user_id is not None else info.get("project_manager_user_id")),
        project_manager_name=(record.project_manager_name if record is not None and record.project_manager_name else info.get("project_manager_name")),
        bd_executive_user_id=info.get("bd_executive_user_id"),
        bd_executive_name=info.get("bd_executive_name"),
        bd_executive_basis=info.get("bd_executive_basis"),
        bd_attribution_verified=False,
        department_code=department_code,
        department_label=_department_label(department_code),
        figure_source=source,
        amount_total=total,
        amount_released=released,
        amount_pending=pending,
        currency=currency,
        notes=record.notes if record is not None else None,
        status=record.status if record is not None else "submitted",
        verified_at=record.verified_at if record is not None else None,
        updated_at=record.updated_at if record is not None else None,
        billing=billing,
    )


def _is_inr(row: BusinessRecordRow) -> bool:
    return (row.currency or "INR").strip().upper() == "INR"


def _counted_rows(rows: list[BusinessRecordRow]) -> list[BusinessRecordRow]:
    """The single basis for KPI totals, project counts and every analytics panel."""
    return [
        row for row in rows
        if _is_inr(row) and (row.amount_total or row.amount_released or row.amount_pending)
    ]


def _totals(rows: list[BusinessRecordRow]) -> BusinessTotals:
    # Only INR rows are added together; saved snapshots in another currency are counted, not summed.
    inr_rows = [row for row in rows if _is_inr(row)]
    return BusinessTotals(
        project_count=len(_counted_rows(rows)),
        total=sum(row.amount_total for row in inr_rows),
        released=sum(row.amount_released for row in inr_rows),
        pending=sum(row.amount_pending for row in inr_rows),
        # Write-offs exist only in live billing figures; a saved snapshot keeps exactly what Finance entered.
        written_off=sum(row.billing.written_off for row in inr_rows if row.figure_source == "live"),
        currency="INR",
        live_rows=sum(1 for row in inr_rows if row.figure_source == "live"),
        saved_rows=sum(1 for row in inr_rows if row.figure_source == "saved"),
        verified_rows=sum(1 for row in inr_rows if row.figure_source == "verified"),
        excluded_non_inr_rows=len(rows) - len(inr_rows),
        fx_missing_invoices=sum(row.billing.fx_missing_invoices for row in rows),
        fx_missing_payments=sum(row.billing.fx_missing_payments for row in rows),
    )


def _breakdown(rows: list[BusinessRecordRow], dimension: str) -> list[BusinessBreakdownRow]:
    # Same basis as the totals (INR rows with business), so every panel reconciles with the KPI cards.
    counted = _counted_rows(rows)
    buckets: dict[str, BusinessBreakdownRow] = {}
    for row in counted:
        if dimension == "department":
            key, label = row.department_code or UNASSIGNED_DEPARTMENT, row.department_label
        elif dimension == "project_manager":
            key = str(row.project_manager_user_id) if row.project_manager_user_id is not None else "unassigned"
            label = row.project_manager_name or "Unassigned"
        elif dimension == "bd_executive":
            key = str(row.bd_executive_user_id) if row.bd_executive_user_id is not None else UNASSIGNED_BD_KEY
            label = row.bd_executive_name or UNASSIGNED_BD_LABEL
        else:
            key = str(row.client_id) if row.client_id is not None else "unknown"
            label = row.client_name or "Unknown client"
        bucket = buckets.get(key)
        if bucket is None:
            bucket = BusinessBreakdownRow(key=key, label=label)
            buckets[key] = bucket
        bucket.total += row.amount_total
        bucket.released += row.amount_released
        bucket.pending += row.amount_pending
        bucket.project_count += 1
    if dimension == "department":
        # Every registered department is listed, including those with no activity this month.
        for option in department_options():
            buckets.setdefault(option["code"], BusinessBreakdownRow(key=option["code"], label=option["label"]))
    return sorted(buckets.values(), key=lambda item: (item.total, item.label), reverse=True)


def _my_monthly_history(db: Session, user_id: int) -> list[BusinessMonthPoint]:
    records = list(db.scalars(
        select(BusinessRecord).where(BusinessRecord.project_manager_user_id == user_id)
    ).all())
    buckets: dict[str, BusinessMonthPoint] = {}
    for record in records:
        point = buckets.get(record.reporting_month)
        if point is None:
            point = BusinessMonthPoint(month=record.reporting_month, label=_month_label(record.reporting_month))
            buckets[record.reporting_month] = point
        point.total += float(record.amount_total)
        point.released += float(record.amount_released)
        point.pending += float(record.amount_pending)
    ordered = sorted(buckets.values(), key=lambda item: item.month)
    return ordered[-HISTORY_MONTHS:]


def business_overview(db: Session, *, actor: User, role: str, month: str | None) -> BusinessOverview:
    normalized_month = normalize_reporting_month(month)
    effective = (role or "").strip().lower()
    can_enter = role_is_allowed(effective, ENTER_ROLES)

    if role_is_allowed(effective, TOTALS_ROLES):
        if role_is_allowed(effective, ENTER_ROLES):
            viewer = "finance"
        elif effective == MANAGEMENT_ROLE:
            viewer = "management"
        else:
            viewer = "bd"
        rows = _project_rows(db, month=normalized_month)
        return BusinessOverview(
            month=normalized_month,
            viewer=viewer,
            can_enter=can_enter,
            totals=_totals(rows),
            by_department=_breakdown(rows, "department"),
            by_project_manager=_breakdown(rows, "project_manager"),
            by_bd_executive=_breakdown(rows, "bd_executive"),
            by_client=_breakdown(rows, "client"),
            rows=rows,
            months=_available_months(db),
        )

    if _is_project_manager(db, actor.id):
        rows = _project_rows(db, month=normalized_month, only_pm_user_id=actor.id)
        return BusinessOverview(
            month=normalized_month,
            viewer="project_manager",
            can_enter=False,
            totals=_totals(rows),
            rows=rows,
            months=_available_months(db),
            my_monthly_history=_my_monthly_history(db, actor.id),
        )

    return BusinessOverview(month=normalized_month, viewer="unavailable", can_enter=False)


def business_employee_overview(db: Session, *, month: str | None, project_ids: set[int]) -> BusinessOverview:
    """Read-only manager-equivalent report, restricted to server-resolved BD employee project IDs."""
    normalized_month = normalize_reporting_month(month)
    rows = _project_rows(db, month=normalized_month, allowed_project_ids=project_ids)
    return BusinessOverview(
        month=normalized_month,
        viewer="bd",
        can_enter=False,
        totals=_totals(rows),
        by_department=_breakdown(rows, "department"),
        by_project_manager=_breakdown(rows, "project_manager"),
        by_bd_executive=_breakdown(rows, "bd_executive"),
        by_client=_breakdown(rows, "client"),
        rows=rows,
        months=_available_months(db, project_ids=project_ids),
    )


def business_employee_history(db: Session, *, record_id: int, actor: User, project_ids: set[int]) -> list[BusinessHistoryEntry]:
    """Reuse the existing history renderer only after enforcing employee ownership."""
    record = db.get(BusinessRecord, record_id)
    if record is None or record.project_id not in project_ids:
        raise HTTPException(status_code=404, detail="Business record not found")
    return record_history(db, record_id=record_id, actor=actor, role=BD_ROLE)


def _write_history(
    db: Session,
    *,
    record: BusinessRecord,
    action: str,
    actor: User,
    role: str,
    changes: dict | None,
) -> None:
    db.add(BusinessRecordHistory(
        record_id=record.id,
        reporting_month=record.reporting_month,
        project_id=record.project_id,
        client_id=record.client_id,
        project_manager_user_id=record.project_manager_user_id,
        action=action,
        actor_user_id=actor.id,
        actor_name=actor.full_name,
        actor_role=(role or "").strip().lower() or None,
        changes=json.dumps(changes, ensure_ascii=True, separators=(",", ":")) if changes else None,
    ))


def _amount_value(value: float) -> Decimal:
    return Decimal(str(round(float(value), 2)))


def upsert_business_record(
    db: Session,
    *,
    actor: User,
    role: str,
    payload: BusinessRecordUpsertRequest,
) -> BusinessRecord:
    if not role_is_allowed((role or "").strip().lower(), ENTER_ROLES):
        raise HTTPException(status_code=403, detail="Only Finance can record monthly business figures")

    month = normalize_reporting_month(payload.reporting_month)
    project = db.get(FinanceProject, payload.project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")

    attribution = _project_attribution(db, [project]).get(project.id, {})
    requested_department = (payload.department_code or "").strip().lower()
    department_code = requested_department or attribution.get("department_code") or UNASSIGNED_DEPARTMENT

    record = db.scalar(
        select(BusinessRecord).where(
            BusinessRecord.project_id == project.id,
            BusinessRecord.reporting_month == month,
        )
    )

    if record is None:
        record = BusinessRecord(
            project_id=project.id,
            reporting_month=month,
            client_id=project.client_id,
            project_manager_user_id=attribution.get("project_manager_user_id"),
            project_manager_name=attribution.get("project_manager_name"),
            department_code=department_code,
            currency=payload.currency,
            notes=payload.notes,
            entered_by_id=actor.id,
            status="submitted",
        )
        db.add(record)
        db.flush()
        changes: dict = {}
        for field in TRACKED_AMOUNT_FIELDS:
            value = _amount_value(getattr(payload, field))
            setattr(record, field, value)
            if value != Decimal("0.00"):
                changes[field] = {"from": None, "to": str(value)}
        if payload.notes:
            changes["notes"] = {"from": None, "to": payload.notes}
        if payload.currency != "INR":
            changes["currency"] = {"from": "INR", "to": payload.currency}
        _write_history(db, record=record, action="created", actor=actor, role=role, changes=changes or None)
    else:
        if record.client_id is None:
            record.client_id = project.client_id
        if record.project_manager_user_id is None:
            record.project_manager_user_id = attribution.get("project_manager_user_id")
            record.project_manager_name = attribution.get("project_manager_name")
        if requested_department:
            record.department_code = requested_department
        changes = {}
        for field in TRACKED_AMOUNT_FIELDS:
            previous = getattr(record, field)
            value = _amount_value(getattr(payload, field))
            if previous != value:
                changes[field] = {"from": str(previous), "to": str(value)}
                setattr(record, field, value)
        if (record.notes or None) != (payload.notes or None):
            changes["notes"] = {"from": record.notes, "to": payload.notes}
            record.notes = payload.notes
        if record.currency != payload.currency:
            changes["currency"] = {"from": record.currency, "to": payload.currency}
            record.currency = payload.currency
        record.entered_by_id = actor.id
        if changes and record.status == "verified":
            # An edit invalidates a previous verification until it is re-verified.
            record.status = "submitted"
            record.verified_by_id = None
            record.verified_at = None
            changes["status"] = {"from": "verified", "to": "submitted"}
        if changes:
            _write_history(db, record=record, action="updated", actor=actor, role=role, changes=changes)

    db.commit()
    db.refresh(record)
    return record


def set_month_verified(
    db: Session,
    *,
    actor: User,
    role: str,
    month: str,
    verified: bool,
) -> int:
    if not role_is_allowed((role or "").strip().lower(), {ADMIN_ROLE, MANAGEMENT_ROLE}):
        raise HTTPException(status_code=403, detail="Only Management or Admin can verify a business month")

    normalized_month = normalize_reporting_month(month)
    records = list(db.scalars(select(BusinessRecord).where(BusinessRecord.reporting_month == normalized_month)).all())

    for record in records:
        if verified:
            if record.status != "verified":
                record.status = "verified"
                record.verified_by_id = actor.id
                record.verified_at = utc_now()
                _write_history(db, record=record, action="verified", actor=actor, role=role,
                               changes={"status": {"from": "submitted", "to": "verified"}})
        else:
            if record.status != "submitted":
                record.status = "submitted"
                record.verified_by_id = None
                record.verified_at = None
                _write_history(db, record=record, action="updated", actor=actor, role=role,
                               changes={"status": {"from": "verified", "to": "submitted"}})
    if records:
        db.commit()
    return len(records)


def record_row(db: Session, record: BusinessRecord) -> BusinessRecordRow:
    project = db.get(FinanceProject, record.project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    attribution = _project_attribution(db, [project]).get(project.id, {})
    billing = _billing_suggestions(db, project_ids=[project.id], month=record.reporting_month).get(
        project.id, BusinessBillingSuggestion()
    )
    return _row_payload(project, attribution, record, billing)


def record_history(db: Session, *, record_id: int, actor: User, role: str) -> list[BusinessHistoryEntry]:
    record = db.get(BusinessRecord, record_id)
    if record is None:
        raise HTTPException(status_code=404, detail="Business record not found")
    project = db.scalar(exclude_hidden_projects(
        db, select(FinanceProject).where(FinanceProject.id == record.project_id),
    ))
    if project is None:
        raise HTTPException(status_code=404, detail="Business record not found")
    if not role_is_allowed((role or "").strip().lower(), TOTALS_ROLES):
        attribution = _project_attribution(db, [project]).get(project.id, {})
        own_record = actor.id in {
            record.project_manager_user_id, attribution.get("project_manager_user_id"),
        }
        if not _is_project_manager(db, actor.id) or not own_record:
            raise HTTPException(status_code=403, detail="Business history is restricted to authorized viewers and the assigned Project Manager")
    entries = list(db.scalars(
        select(BusinessRecordHistory)
        .where(BusinessRecordHistory.record_id == record_id)
        .order_by(BusinessRecordHistory.id.desc())
    ).all())
    return [
        BusinessHistoryEntry(
            id=entry.id,
            action=entry.action,
            actor_name=entry.actor_name,
            actor_role=entry.actor_role,
            reporting_month=entry.reporting_month,
            changes=json.loads(entry.changes) if entry.changes else None,
            created_at=entry.created_at,
        )
        for entry in entries
    ]
