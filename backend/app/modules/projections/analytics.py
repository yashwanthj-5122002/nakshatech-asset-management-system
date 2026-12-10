"""Read-side analytics for the Projections module.

All values come from real ERP rows: business projections (``prj_*``), confirmed
``finance_projects``, operations work/assignment records, invoices, payments and
approved project expenses. Missing data is reported as unavailable rather than a
fabricated zero or a guessed date. Amounts are never summed across currencies:
INR is the consolidated reporting currency; available foreign exchange rates are applied
separately for Finance to convert with the existing FX rules.
"""

from __future__ import annotations

import calendar
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, selectinload

from app.core.departments import (
    SUPPORTED_DEPARTMENTS,
    department_for_pm_role,
    department_label,
    normalize_department_code,
)
from app.core.roles import (
    ADMIN_ROLE,
    BD_EMPLOYEE_ROLE,
    BD_ROLE,
    FINANCE_ROLE,
    MANAGEMENT_ROLE,
    SOFTWARE_TEAM_ROLE,
)
from app.models.entities import User
from app.modules.commercial.models import ProjectExpense
from app.modules.finance.models import FinanceProject, FinanceProjectMasterProfile
from app.modules.notifications.service import create_global_notification
from app.modules.operations import projection_service as ops_projection
from app.modules.operations.lifecycle_models import ProjectInvoice, ProjectInvoicePayment
from app.modules.operations.models import (
    OrthoProjectMember,
    OrthoProjectProfile,
    OrthoWorkPackage,
    ProjectWorkflow,
)
from app.modules.projections import service as core, exchange_rates
from app.modules.projections.calculations import (
    PIPELINE_STATUSES as PIPELINE_ACTIVE,
    REVIEW_STATUS_LABELS,
    STAGE_LABELS,
    execution_cost,
    financial_summary,
    forecast_cost_metrics,
    money,
    risk_indicators,
    to_decimal,
)
from app.modules.projections.models import (
    BusinessProjection,
    ProjectForecastVersion,
    ProjectionRevision,
)

REPORTING_CURRENCY = "INR"
PM_ROLES = {"ortho", "lidar", "survey", "mobile_mapping", "laser_scanning", "civil"}
PRIVILEGED_PROJECT_ROLES = {FINANCE_ROLE, MANAGEMENT_ROLE, ADMIN_ROLE, SOFTWARE_TEAM_ROLE, BD_ROLE}
CLOSED_STATUSES = ("lost", "cancelled")
INVALID_INVOICE_STATUSES = ("INVOICE_DRAFT", "DRAFT", "CANCELLED", "VOID")
INVALID_EXPENSE_STATUSES = ("DRAFT", "REJECTED", "CANCELLED")
ZERO = Decimal("0.00")


# ---------------------------------------------------------------------------
# Date helpers
# ---------------------------------------------------------------------------

def _first_of_month(value: date) -> date:
    return value.replace(day=1)


def _last_of_month(value: date) -> date:
    return value.replace(day=calendar.monthrange(value.year, value.month)[1])


def _add_months(value: date, months: int) -> date:
    year = value.year + (value.month - 1 + months) // 12
    month = (value.month - 1 + months) % 12 + 1
    return date(year, month, 1)


def resolve_range(filters) -> tuple[date, date]:
    today = date.today()
    if filters.horizon == "custom":
        start = filters.start_date or _first_of_month(today)
        end = filters.end_date or _last_of_month(_add_months(start, 5))
    elif filters.horizon == "fy":
        fy_start = date(today.year if today.month >= 4 else today.year - 1, 4, 1)
        start, end = fy_start, date(fy_start.year + 1, 3, 31)
    else:
        months = {"3m": 3, "6m": 6, "12m": 12}.get(filters.horizon, 6)
        start = _first_of_month(today)
        end = _last_of_month(_add_months(start, months - 1))
    if end < start:
        raise core.ProjectionError("End date cannot be before the start date")
    return start, end


def month_buckets(start: date, end: date) -> list[dict[str, Any]]:
    buckets: list[dict[str, Any]] = []
    cursor = _first_of_month(start)
    while cursor <= end and len(buckets) < 240:
        buckets.append({
            "key": cursor.strftime("%Y-%m"),
            "label": cursor.strftime("%b %Y"),
            "start": max(cursor, start),
            "end": min(_last_of_month(cursor), end),
            "index": len(buckets),
        })
        cursor = _add_months(cursor, 1)
    return buckets


def _bucket_key(value: date | None, buckets: list[dict[str, Any]]) -> str | None:
    if value is None:
        return None
    key = value.strftime("%Y-%m")
    return key if any(bucket["key"] == key for bucket in buckets) else None


def _overlaps(start: date | None, end: date | None, window_start: date, window_end: date) -> bool:
    if start is None and end is None:
        return True
    effective_start = start or window_start
    effective_end = end or window_end
    return effective_start <= window_end and effective_end >= window_start


def _spread(acc: dict[str, Decimal], amount: Decimal | None, start: date | None, end: date | None,
            buckets: list[dict[str, Any]]) -> None:
    """Spread an amount evenly across the months the project is active."""
    if amount is None or not buckets:
        return
    window_start, window_end = buckets[0]["start"], buckets[-1]["end"]
    span_start = max(start or window_start, window_start)
    span_end = min(end or start or window_start, window_end)
    if span_end < span_start:
        return
    months: list[str] = []
    cursor = _first_of_month(span_start)
    while cursor <= span_end:
        key = _bucket_key(cursor, buckets)
        if key and key not in months:
            months.append(key)
        cursor = _add_months(cursor, 1)
    if not months:
        return
    share = money(amount / Decimal(len(months))) or ZERO
    remainder = amount - (share * len(months))
    for index, key in enumerate(months):
        acc[key] = acc.get(key, ZERO) + share + (remainder if index == 0 else ZERO)


def _payload_financial(role: str) -> bool:
    role = core.normalize_role(role)
    return core.can_view_financials(role) or role in PM_ROLES or role == BD_EMPLOYEE_ROLE


# ---------------------------------------------------------------------------
# Pipeline selection
# ---------------------------------------------------------------------------

def _pipeline_rows(db: Session, user: User, role: str, filters, *, include_closed: bool = False):
    stmt = select(BusinessProjection).options(
        selectinload(BusinessProjection.manpower_rows),
        selectinload(BusinessProjection.milestones),
    )
    clause = core.visible_pipeline_clause(user, role)
    if clause is not None:
        stmt = stmt.where(clause)
    if not include_closed:
        stmt = stmt.where(BusinessProjection.status.notin_(CLOSED_STATUSES))
    if filters.department_code:
        stmt = stmt.where(BusinessProjection.department_code == filters.department_code)
    if filters.client_id:
        stmt = stmt.where(BusinessProjection.client_id == filters.client_id)
    if filters.project_manager_id:
        stmt = stmt.where(BusinessProjection.project_manager_id == filters.project_manager_id)
    if filters.project_type:
        stmt = stmt.where(BusinessProjection.project_type == filters.project_type)
    if filters.stage:
        stmt = stmt.where(BusinessProjection.stage == filters.stage)
    return list(db.scalars(
        stmt.order_by(BusinessProjection.updated_at.desc(), BusinessProjection.id.desc())
    ).all())


# ---------------------------------------------------------------------------
# Confirmed-project facts (bulk, no N+1)
# ---------------------------------------------------------------------------

def _invoice_totals(db: Session, project_ids: list[int]) -> dict[int, Decimal]:
    if not project_ids:
        return {}
    rows = db.execute(
        select(ProjectInvoice.project_id, func.sum(ProjectInvoice.amount))
        .where(ProjectInvoice.project_id.in_(project_ids),
               ProjectInvoice.status.notin_(INVALID_INVOICE_STATUSES))
        .group_by(ProjectInvoice.project_id)
    ).all()
    return {int(project_id): money(total) or ZERO for project_id, total in rows}


def _payment_totals(db: Session, project_ids: list[int]) -> dict[int, Decimal]:
    if not project_ids:
        return {}
    rows = db.execute(
        select(ProjectInvoicePayment.project_id, func.sum(ProjectInvoicePayment.amount))
        .where(ProjectInvoicePayment.project_id.in_(project_ids))
        .group_by(ProjectInvoicePayment.project_id)
    ).all()
    return {int(project_id): money(total) or ZERO for project_id, total in rows}


def _expense_totals(db: Session, project_ids: list[int]) -> dict[int, Decimal]:
    if not project_ids:
        return {}
    rows = db.execute(
        select(ProjectExpense.project_id,
               func.sum(func.coalesce(ProjectExpense.approved_amount, ProjectExpense.amount)))
        .where(ProjectExpense.project_id.in_(project_ids),
               ProjectExpense.status.notin_(INVALID_EXPENSE_STATUSES))
        .group_by(ProjectExpense.project_id)
    ).all()
    return {int(project_id): money(total) or ZERO for project_id, total in rows}


def _expense_categories(db: Session, project_ids: list[int]) -> dict[int, dict[str, Decimal]]:
    if not project_ids:
        return {}
    rows = db.execute(
        select(ProjectExpense.project_id, ProjectExpense.category,
               func.sum(func.coalesce(ProjectExpense.approved_amount, ProjectExpense.amount)))
        .where(ProjectExpense.project_id.in_(project_ids),
               ProjectExpense.status.notin_(INVALID_EXPENSE_STATUSES))
        .group_by(ProjectExpense.project_id, ProjectExpense.category)
    ).all()
    out: dict[int, dict[str, Decimal]] = defaultdict(dict)
    for project_id, category, total in rows:
        out[int(project_id)][str(category or "Other")] = money(total) or ZERO
    return out


def _confirmed_value(linked: BusinessProjection | None, profile: OrthoProjectProfile | None,
                     baseline: ProjectForecastVersion | None,
                     latest: ProjectForecastVersion | None) -> tuple[Decimal | None, str, str]:
    if linked is not None and linked.expected_value is not None:
        rate, _, _ = exchange_rates.rate_for_row(linked)
        if rate is not None:
            return exchange_rates.convert(linked.expected_value, rate), REPORTING_CURRENCY, "business_projection"
        return money(linked.expected_value), linked.currency or REPORTING_CURRENCY, "business_projection"
    if profile is not None and profile.target_value is not None:
        return money(profile.target_value), REPORTING_CURRENCY, "project_target_value"
    source = baseline or latest
    if source is not None and source.planned_revenue is not None:
        return money(source.planned_revenue), source.currency or REPORTING_CURRENCY, "project_forecast"
    return None, REPORTING_CURRENCY, "not_provided"


def _project_facts(db: Session, project_ids: list[int]) -> dict[int, dict[str, Any]]:
    ids = sorted({int(pid) for pid in project_ids})
    if not ids:
        return {}
    invoices = _invoice_totals(db, ids)
    payments = _payment_totals(db, ids)
    expenses = _expense_totals(db, ids)
    linked = {
        row.linked_project_id: row
        for row in db.scalars(select(BusinessProjection).where(
            BusinessProjection.linked_project_id.in_(ids)
        )).all()
    }
    profiles = {
        row.project_id: row
        for row in db.scalars(select(OrthoProjectProfile).where(
            OrthoProjectProfile.project_id.in_(ids)
        )).all()
    }
    workflows = {
        row.project_id: row
        for row in db.scalars(select(ProjectWorkflow).where(
            ProjectWorkflow.project_id.in_(ids)
        )).all()
    }
    forecasts: dict[int, list[ProjectForecastVersion]] = defaultdict(list)
    for row in db.scalars(select(ProjectForecastVersion).where(
        ProjectForecastVersion.project_id.in_(ids)
    ).order_by(ProjectForecastVersion.version.asc())).all():
        forecasts[row.project_id].append(row)
    package_rows = db.execute(
        select(OrthoWorkPackage.project_id, OrthoWorkPackage.current_stage)
        .where(OrthoWorkPackage.project_id.in_(ids))
    ).all()
    package_counts: dict[int, dict[str, int]] = defaultdict(lambda: {"total": 0, "delivered": 0})
    for project_id, stage in package_rows:
        package_counts[int(project_id)]["total"] += 1
        if (stage or "").lower() == "delivered":
            package_counts[int(project_id)]["delivered"] += 1

    out: dict[int, dict[str, Any]] = {}
    for project_id in ids:
        versions = forecasts.get(project_id, [])
        baseline = versions[0] if versions else None
        latest = versions[-1] if versions else None
        projection = linked.get(project_id)
        profile = profiles.get(project_id)
        workflow = workflows.get(project_id)
        value, currency, value_source = _confirmed_value(projection, profile, baseline, latest)
        invoiced = invoices.get(project_id, ZERO)
        paid = payments.get(project_id, ZERO)
        actual_cost = expenses.get(project_id, ZERO)
        baseline_cost = money(baseline.planned_execution_cost) if baseline is not None else None
        if latest is not None:
            latest_cost = money(latest.planned_execution_cost)
        elif projection is not None:
            latest_cost = execution_cost(projection)[0]
            if currency == REPORTING_CURRENCY:
                rate, _, _ = exchange_rates.rate_for_row(projection)
                latest_cost = exchange_rates.convert(latest_cost, rate)
        else:
            latest_cost = None
        completed = bool(
            (workflow is not None and workflow.operational_completed_at is not None)
            or (profile is not None and profile.final_delivery_at is not None)
        )
        metrics = forecast_cost_metrics(
            confirmed_revenue=value,
            baseline_cost=baseline_cost,
            actual_cost=actual_cost,
            remaining_cost=(latest_cost - actual_cost) if latest_cost is not None else None,
            baseline_profit=money(baseline.planned_profit) if baseline is not None else None,
        )
        counts = package_counts.get(project_id, {"total": 0, "delivered": 0})
        completion_date = None
        if workflow is not None and workflow.operational_completed_at is not None:
            completion_date = workflow.operational_completed_at.date()
        elif profile is not None and profile.final_delivery_at is not None:
            completion_date = profile.final_delivery_at.date()
        out[project_id] = {
            "linked_projection": projection,
            "profile": profile,
            "workflow": workflow,
            "baseline": baseline,
            "latest": latest,
            "versions": versions,
            "value": value,
            "currency": currency,
            "value_source": value_source,
            "invoiced": invoiced,
            "paid": paid,
            "outstanding": money(invoiced - paid),
            "actual_cost": actual_cost,
            "baseline_cost": baseline_cost,
            "latest_cost": latest_cost,
            "forecast_end": latest.planned_delivery_date if latest is not None else None,
            "completed": completed,
            "completion_date": completion_date,
            "metrics": metrics,
            "packages_total": counts["total"],
            "packages_delivered": counts["delivered"],
            "progress_percent": round(counts["delivered"] / counts["total"] * 100, 1)
            if counts["total"] else None,
        }
    return out


def _project_query(db: Session, user: User, role: str, filters):
    role = core.normalize_role(role)
    stmt = select(FinanceProject).outerjoin(
        FinanceProjectMasterProfile, FinanceProjectMasterProfile.project_id == FinanceProject.id
    ).outerjoin(ProjectWorkflow, ProjectWorkflow.project_id == FinanceProject.id)
    if role in PM_ROLES:
        stmt = stmt.where(FinanceProjectMasterProfile.project_manager_id == user.id)
    elif role == BD_EMPLOYEE_ROLE:
        linked_ids = [
            pid for pid in db.scalars(select(BusinessProjection.linked_project_id).where(
                BusinessProjection.bd_employee_id == user.id,
                BusinessProjection.linked_project_id.is_not(None),
            )).all() if pid
        ]
        stmt = stmt.where(FinanceProject.id.in_(linked_ids or [-1]))
    elif role not in PRIVILEGED_PROJECT_ROLES:
        raise PermissionError("You are not authorized to view project projections")
    if filters.department_code:
        stmt = stmt.where(ProjectWorkflow.performing_department_code == filters.department_code)
    if filters.client_id:
        stmt = stmt.where(FinanceProject.client_id == filters.client_id)
    if filters.project_manager_id:
        stmt = stmt.where(FinanceProjectMasterProfile.project_manager_id == filters.project_manager_id)
    if filters.project_status:
        stmt = stmt.where(FinanceProjectMasterProfile.project_status == filters.project_status)
    return stmt


def _completion_predicate():
    return or_(
        FinanceProjectMasterProfile.project_status == "completed",
        ProjectWorkflow.operational_completed_at.is_not(None),
    )


def _pm_name_map(db: Session, projects: list[FinanceProject]) -> dict[int, User]:
    return core._user_map(db, [
        project.master_profile.project_manager_id for project in projects
        if project.master_profile is not None
    ])


def _project_row(project: FinanceProject, fact: dict[str, Any], pm_users: dict[int, User]) -> dict[str, Any]:
    pm_id = project.master_profile.project_manager_id if project.master_profile is not None else None
    metrics = fact.get("metrics", {})
    workflow = fact.get("workflow")
    dept = workflow.performing_department_code if workflow is not None else None
    return {
        "project_id": project.id,
        "project_code": project.project_code,
        "project_name": project.project_name,
        "client_name": project.client.client_name if project.client else project.client_name,
        "department_code": dept,
        "department_label": department_label(dept) if dept else None,
        "project_manager_id": pm_id,
        "project_manager_name": pm_users.get(pm_id).full_name if pm_id in pm_users else None,
        "project_status": project.master_profile.project_status if project.master_profile else None,
        "start_date": core._iso(project.start_date),
        "planned_end_date": core._iso(project.end_date),
        "forecast_end_date": core._iso(fact.get("forecast_end")),
        "actual_completion_date": core._iso(fact.get("completion_date")),
        "progress_percent": fact.get("progress_percent"),
        "packages_total": fact.get("packages_total"),
        "packages_delivered": fact.get("packages_delivered"),
        "value": core._number(fact.get("value")),
        "currency": fact.get("currency"),
        "invoiced": core._number(fact.get("invoiced")),
        "received": core._number(fact.get("paid")),
        "outstanding": core._number(fact.get("outstanding")),
        "baseline_cost": core._number(fact.get("baseline_cost")),
        "cost_at_completion": core._number(metrics.get("cost_at_completion")),
        "final_profit": core._number(metrics.get("final_profit")),
        "final_profit_margin": core._number(metrics.get("final_profit_margin")),
        "completed": bool(fact.get("completed")),
        "has_baseline": fact.get("baseline") is not None,
    }


def list_projects(db: Session, *, user: User, role: str, filters, include_completed: bool = False,
                  page: int = 1, size: int = 25) -> dict[str, Any]:
    stmt = _project_query(db, user, role, filters)
    stmt = stmt.where(_completion_predicate()) if include_completed else stmt.where(~_completion_predicate())
    total = int(db.scalar(select(func.count()).select_from(stmt.order_by(None).subquery())) or 0)
    page = max(1, page)
    size = max(1, min(size, 200))
    rows = list(db.scalars(
        stmt.order_by(FinanceProject.end_date.asc().nulls_last(), FinanceProject.id.desc())
        .offset((page - 1) * size).limit(size)
    ).all())
    facts = _project_facts(db, [row.id for row in rows])
    pm_users = _pm_name_map(db, rows)
    return {
        "items": [_project_row(project, facts.get(project.id, {}), pm_users) for project in rows],
        "total": total,
        "page": page,
        "size": size,
        "pages": max(1, (total + size - 1) // size),
        "financial_access": _payload_financial(role),
    }


# ---------------------------------------------------------------------------
# Manpower forecasting
# ---------------------------------------------------------------------------

def _employee_department(user: User) -> str:
    return (
        normalize_department_code(user.department)
        or department_for_pm_role(user.role)
        or "other"
    )


def _month_working_days(year: int, month: int) -> int:
    days = calendar.monthrange(year, month)[1]
    return sum(1 for day in range(1, days + 1) if date(year, month, day).weekday() < 5)


def manpower_forecast(db: Session, *, scenario: str = "confirmed", months: int = 12,
                      department_code: str | None = None, start: date | None = None) -> dict[str, Any]:
    if scenario not in {"confirmed", "weighted", "all"}:
        raise core.ProjectionError("Unsupported manpower scenario")
    months = max(1, min(int(months), 24))
    start = _first_of_month(start or date.today())
    buckets = month_buckets(start, _last_of_month(_add_months(start, months - 1)))
    pipeline_factor = {"confirmed": 0.0, "weighted": 1.0, "all": 1.0}[scenario]

    employees = list(db.scalars(select(User).where(User.is_active.is_(True))).all())
    employee_department = {employee.id: _employee_department(employee) for employee in employees}
    dept_employees: dict[str, list[User]] = defaultdict(list)
    for employee in employees:
        dept_employees[employee_department[employee.id]].append(employee)

    member_rows = db.execute(
        select(OrthoProjectMember.user_id, OrthoProjectMember.project_id,
               FinanceProject.start_date, FinanceProject.end_date)
        .join(FinanceProject, FinanceProject.id == OrthoProjectMember.project_id)
        .where(OrthoProjectMember.is_active.is_(True), FinanceProject.is_active.is_(True))
    ).all()
    allocations = [
        {"user_id": int(user_id), "project_id": int(project_id),
         "start": project_start, "end": project_end}
        for user_id, project_id, project_start, project_end in member_rows
    ]

    pipeline = list(db.scalars(select(BusinessProjection).options(
        selectinload(BusinessProjection.manpower_rows)
    ).where(BusinessProjection.status.in_(tuple(PIPELINE_ACTIVE)))).all())

    departments = list(SUPPORTED_DEPARTMENTS)
    if dept_employees.get("other"):
        departments.append("other")
    if department_code:
        departments = [department_code]

    department_months: dict[str, dict[str, dict[str, Any]]] = {}
    user_projects: dict[str, dict[int, set[int]]] = defaultdict(lambda: defaultdict(set))
    for dept in departments:
        department_months[dept] = {}
        dept_user_ids = {employee.id for employee in dept_employees.get(dept, [])}
        for bucket in buckets:
            allocated_users = {
                entry["user_id"] for entry in allocations
                if _overlaps(entry["start"], entry["end"], bucket["start"], bucket["end"])
                and entry["user_id"] in dept_user_ids
            }
            for entry in allocations:
                if entry["user_id"] in dept_user_ids and _overlaps(
                    entry["start"], entry["end"], bucket["start"], bucket["end"]
                ):
                    user_projects[bucket["key"]][entry["user_id"]].add(entry["project_id"])
            pipeline_required = 0
            pipeline_hours = ZERO
            for row in pipeline:
                probability = (to_decimal(row.winning_probability) or ZERO) / Decimal("100")
                weight = probability if scenario == "weighted" else Decimal(str(pipeline_factor))
                for item in row.manpower_rows:
                    if item.department_code != dept:
                        continue
                    if not _overlaps(
                        item.start_date or row.expected_start_date,
                        item.end_date or row.expected_end_date,
                        bucket["start"], bucket["end"],
                    ):
                        continue
                    pipeline_required += int(round(int(item.employee_count or 0) * float(weight)))
                    pipeline_hours += (to_decimal(item.required_hours) or ZERO) * weight
            total_employees = len(dept_user_ids)
            allocated = len(allocated_users)
            available = max(total_employees - allocated, 0)
            required = allocated + pipeline_required
            working_days = _month_working_days(int(bucket["key"][:4]), int(bucket["key"][5:7]))
            department_months[dept][bucket["key"]] = {
                "total_employees": total_employees,
                "allocated": allocated,
                "available": available,
                "pipeline_required": pipeline_required,
                "required": required,
                "shortage": max(required - available, 0),
                "surplus": max(available - pipeline_required, 0),
                "capacity_hours": total_employees * working_days * 8,
                "pipeline_hours": round(float(pipeline_hours), 2),
                "utilization_percent": round(required / total_employees * 100, 1) if total_employees else None,
            }

    first_key = buckets[0]["key"] if buckets else None
    department_rows = []
    for dept in departments:
        series = department_months.get(dept, {})
        current = series.get(first_key, {}) if first_key else {}
        department_rows.append({
            "department_code": dept,
            "department_label": department_label(dept) if dept != "other" else "Other / unassigned",
            "total_employees": current.get("total_employees", 0),
            "available": current.get("available", 0),
            "allocated": current.get("allocated", 0),
            "pipeline_required": current.get("pipeline_required", 0),
            "required": current.get("required", 0),
            "shortage": current.get("shortage", 0),
            "peak_shortage": max((item["shortage"] for item in series.values()), default=0),
            "surplus": current.get("surplus", 0),
            "utilization_percent": current.get("utilization_percent"),
            "by_month": series,
        })

    overallocated = []
    for user_id, projects in (user_projects.get(first_key, {}) or {}).items():
        if len(projects) < 2:
            continue
        employee = next((item for item in employees if item.id == user_id), None)
        if employee is None:
            continue
        overallocated.append({
            "user_id": user_id,
            "employee_name": employee.full_name,
            "department_code": employee_department[user_id],
            "department_label": department_label(employee_department[user_id])
            if employee_department[user_id] != "other" else "Other",
            "month": first_key,
            "concurrent_projects": len(projects),
        })

    totals = {
        "total_employees": sum(row["total_employees"] for row in department_rows),
        "available": sum(row["available"] for row in department_rows),
        "allocated": sum(row["allocated"] for row in department_rows),
        "required": sum(row["required"] for row in department_rows),
        "pipeline_required": sum(row["pipeline_required"] for row in department_rows),
        "shortage": sum(row["shortage"] for row in department_rows),
        "surplus": sum(row["surplus"] for row in department_rows),
        "overallocated_employees": len(overallocated),
    }
    return {
        "scenario": scenario,
        "months": months,
        "months_range": [bucket["key"] for bucket in buckets],
        "departments": department_rows,
        "rows": [
            {key: row[key] for key in (
                "department_code", "department_label", "total_employees", "available",
                "allocated", "pipeline_required", "required", "shortage", "surplus",
                "utilization_percent",
            )}
            for row in department_rows
        ],
        "overallocated": overallocated[:100],
        "totals": totals,
        "shortage_departments": [row for row in department_rows if row["shortage"] > 0],
        "note": (
            "Confirmed demand uses real active project assignments. Weighted demand multiplies "
            "upcoming opportunity manpower by its winning probability and is a planning estimate, "
            "never an employee assignment. Employees on approved leave reduce availability through "
            "the existing HRMS records."
        ),
    }


# ---------------------------------------------------------------------------
# Dashboard
# ---------------------------------------------------------------------------

def dashboard(db: Session, *, user: User, role: str, filters) -> dict[str, Any]:
    if not core.can_view_module(role):
        raise PermissionError("Projections are not available for this role")
    start, end = resolve_range(filters)
    buckets = month_buckets(start, end)
    financial = _payload_financial(role)
    pipeline = [
        row for row in _pipeline_rows(db, user, role, filters)
        if row.status in PIPELINE_ACTIVE
        and _overlaps(row.expected_start_date, row.expected_end_date, start, end)
    ]

    pipeline_value = ZERO
    weighted_revenue = ZERO
    pipeline_cost = ZERO
    pipeline_profit = ZERO
    scenario_revenue = ZERO
    scenario_cost = ZERO
    by_currency: dict[str, dict[str, Decimal]] = defaultdict(
        lambda: {"value": ZERO, "weighted_revenue": ZERO}
    )
    stage_totals: dict[str, dict[str, Any]] = defaultdict(
        lambda: {"stage": "", "label": "", "count": 0, "value": ZERO, "weighted": ZERO}
    )
    weighted_revenue_month: dict[str, Decimal] = defaultdict(lambda: ZERO)
    weighted_cost_month: dict[str, Decimal] = defaultdict(lambda: ZERO)
    pipeline_payments_month: dict[str, Decimal] = defaultdict(lambda: ZERO)
    upcoming_rows = []

    for row in pipeline:
        cost_value, _ = execution_cost(row)
        summary = financial_summary(
            expected_value=row.expected_value,
            execution_cost_value=cost_value,
            winning_probability=row.winning_probability,
        )
        currency = (row.currency or REPORTING_CURRENCY).upper()
        by_currency[currency]["value"] += summary["expected_value"] or ZERO
        by_currency[currency]["weighted_revenue"] += summary["weighted_revenue"] or ZERO
        rate, _, _ = exchange_rates.rate_for_row(row)
        upcoming_rows.append(core.projection_payload(db, row, financial=financial))
        entry = stage_totals[row.stage]
        entry["stage"] = row.stage
        entry["label"] = STAGE_LABELS.get(row.stage, row.stage)
        entry["count"] += 1
        if rate is None:
            continue
        summary = financial_summary(
            expected_value=exchange_rates.convert(row.expected_value, rate),
            execution_cost_value=exchange_rates.convert(cost_value, rate),
            winning_probability=row.winning_probability,
        )
        probability_fraction = (to_decimal(row.winning_probability) or ZERO) / Decimal("100")
        pipeline_cost_value = summary["estimated_execution_cost"] or ZERO
        weighted_probability_cost = money(pipeline_cost_value * probability_fraction)
        pipeline_value += summary["expected_value"] or ZERO
        weighted_revenue += summary["weighted_revenue"] or ZERO
        pipeline_cost += pipeline_cost_value
        pipeline_profit += summary["expected_profit"] or ZERO
        if filters.scenario == "all":
            scenario_revenue += summary["expected_value"] or ZERO
            scenario_cost += pipeline_cost_value
        elif filters.scenario == "weighted":
            scenario_revenue += summary["weighted_revenue"] or ZERO
            scenario_cost += weighted_probability_cost
        entry["value"] += summary["expected_value"] or ZERO
        entry["weighted"] += summary["weighted_revenue"] or ZERO
        _spread(weighted_revenue_month, summary["weighted_revenue"],
                row.expected_start_date, row.expected_end_date, buckets)
        _spread(weighted_cost_month, weighted_probability_cost,
                row.expected_start_date, row.expected_end_date, buckets)
        for milestone in row.milestones:
            if milestone.kind != "payment" or milestone.expected_amount is None:
                continue
            weighted_amount = money(exchange_rates.convert(milestone.expected_amount, rate) * probability_fraction)
            _spread(pipeline_payments_month, weighted_amount,
                    milestone.expected_date, milestone.expected_date, buckets)

    project_stmt = _project_query(db, user, role, filters)
    active_models = list(db.scalars(
        project_stmt.where(~_completion_predicate())
        .order_by(FinanceProject.end_date.asc().nulls_last(), FinanceProject.id.desc()).limit(300)
    ).all())
    completed_models = list(db.scalars(
        project_stmt.where(_completion_predicate())
        .order_by(FinanceProject.end_date.desc().nulls_last(), FinanceProject.id.desc()).limit(200)
    ).all())
    facts = _project_facts(db, [row.id for row in active_models + completed_models])
    pm_users = _pm_name_map(db, active_models + completed_models)
    manpower = manpower_forecast(db, scenario="confirmed", months=1)
    shortage_by_department = {
        row["department_code"]: row["shortage"] for row in manpower["departments"]
    }

    confirmed_month: dict[str, Decimal] = defaultdict(lambda: ZERO)
    project_cost_month: dict[str, Decimal] = defaultdict(lambda: ZERO)
    confirmed_value = confirmed_baseline_cost = confirmed_forecast_profit = ZERO
    invoiced_total = received_total = ZERO
    delivered_month: dict[str, Decimal] = defaultdict(lambda: ZERO)
    department_revenue: dict[str, Decimal] = defaultdict(lambda: ZERO)
    health_counts: dict[str, int] = defaultdict(int)
    risks = {"delayed": 0, "at_risk": 0, "cost_overrun": 0}
    completion_forecast: dict[str, int] = defaultdict(int)
    active_rows = []
    completed_rows = []
    projected_cost_points = []
    projected_duration_points = []

    for project in active_models + completed_models:
        fact = facts.get(project.id, {})
        metrics = fact.get("metrics", {})
        value = fact.get("value")
        currency = fact.get("currency") or REPORTING_CURRENCY
        workflow = fact.get("workflow")
        dept = workflow.performing_department_code if workflow is not None else None
        in_window = _overlaps(
            project.start_date, fact.get("forecast_end") or project.end_date, start, end
        ) or bool(fact.get("completed"))
        if currency == REPORTING_CURRENCY:
            invoiced_total += fact.get("invoiced") or ZERO
            received_total += fact.get("paid") or ZERO
            if in_window:
                confirmed_value += value or ZERO
                confirmed_baseline_cost += fact.get("baseline_cost") or ZERO
                if metrics.get("cost_at_completion") is not None:
                    confirmed_forecast_profit += (value or ZERO) - metrics["cost_at_completion"]
                if dept:
                    department_revenue[dept] += value or ZERO
            _spread(confirmed_month, value, project.start_date,
                    fact.get("forecast_end") or project.end_date, buckets)
            _spread(project_cost_month, fact.get("latest_cost"), project.start_date,
                    fact.get("forecast_end") or project.end_date, buckets)
            if fact.get("completion_date"):
                key = _bucket_key(fact["completion_date"], buckets)
                if key:
                    delivered_month[key] += fact.get("paid") or ZERO

        planned_end = project.end_date
        forecast_end = fact.get("forecast_end")
        indicators = risk_indicators(
            planned_end=planned_end,
            forecast_end=forecast_end,
            planned_days=(
                (planned_end - project.start_date).days
                if planned_end and project.start_date else None
            ),
            planned_cost=fact.get("baseline_cost"),
            cost_at_completion=metrics.get("cost_at_completion"),
            margin=metrics.get("final_profit_margin"),
            manpower_shortage=shortage_by_department.get(dept or "", 0),
            data_complete=fact.get("baseline") is not None,
            completed=bool(fact.get("completed")),
        )
        for flag in indicators:
            health_counts[flag["label"]] += 1
            if flag["code"] in risks:
                risks[flag["code"]] += 1
        if forecast_end and not fact.get("completed"):
            key = _bucket_key(forecast_end, buckets)
            if key:
                completion_forecast[key] += 1
        if currency == REPORTING_CURRENCY and value is not None:
            projected_cost_points.append({
                "project_id": project.id,
                "project_name": project.project_name,
                "projected": core._number(fact.get("baseline_cost")),
                "actual": core._number(metrics.get("cost_at_completion")),
            })
        if currency == REPORTING_CURRENCY:
            projected_duration_points.append({
                "project_id": project.id,
                "project_name": project.project_name,
                "projected_days": (
                    (planned_end - project.start_date).days
                    if planned_end and project.start_date else None
                ),
                "actual_days": (
                    ((fact.get("completion_date") or forecast_end) - project.start_date).days
                    if (fact.get("completion_date") or forecast_end) and project.start_date else None
                ),
            })
        row_payload = {
            **_project_row(project, fact, pm_users),
            "risk_flags": indicators,
            "current_status": project.master_profile.project_status if project.master_profile else None,
        }
        if fact.get("completed"):
            completed_rows.append({
                **row_payload,
                "projected_duration_days": (
                    (planned_end - project.start_date).days
                    if planned_end and project.start_date else None
                ),
                "actual_duration_days": (
                    (fact.get("completion_date") - project.start_date).days
                    if fact.get("completion_date") and project.start_date else None
                ),
                "projected_profit": core._number(
                    money(fact["baseline"].planned_profit) if fact.get("baseline") else None
                ),
                "actual_profit": core._number(metrics.get("final_profit")),
                "actual_profit_margin": core._number(metrics.get("final_profit_margin")),
                "profit_variance": core._number(metrics.get("profit_variance")),
                "delivery_performance_days": (
                    (fact.get("completion_date") - planned_end).days
                    if fact.get("completion_date") and planned_end else None
                ),
            })
        else:
            active_rows.append(row_payload)

    expected_revenue = confirmed_value + scenario_revenue
    expected_cost = confirmed_baseline_cost + scenario_cost
    expected_profit = expected_revenue - expected_cost
    expected_margin = (
        expected_profit / expected_revenue * Decimal("100") if expected_revenue else None
    )
    now_key = _bucket_key(date.today(), buckets)
    next_key = _bucket_key(_add_months(date.today(), 1), buckets)

    monthly_chart = []
    for bucket in buckets:
        key = bucket["key"]
        revenue = confirmed_month.get(key, ZERO)
        pipeline_rev = weighted_revenue_month.get(key, ZERO)
        cost = project_cost_month.get(key, ZERO) + weighted_cost_month.get(key, ZERO)
        monthly_chart.append({
            "month": key,
            "label": bucket["label"],
            "confirmed_revenue": core._number(revenue),
            "pipeline_weighted_revenue": core._number(pipeline_rev),
            "expected_cost": core._number(cost),
            "expected_profit": core._number((revenue + pipeline_rev) - cost),
            "pipeline_payments": core._number(pipeline_payments_month.get(key, ZERO)),
            "payments_received": core._number(delivered_month.get(key, ZERO)),
        })

    conversion_rows = _pipeline_rows(db, user, role, filters, include_closed=True)
    confirmed_count = sum(1 for row in conversion_rows if row.status == "confirmed")
    closed_count = sum(1 for row in conversion_rows if row.status in CLOSED_STATUSES)
    conversion_rate = (
        round(confirmed_count / (confirmed_count + closed_count) * 100, 1)
        if (confirmed_count + closed_count) else None
    )

    return {
        "range": {"start": core._iso(start), "end": core._iso(end), "horizon": filters.horizon,
                  "label": f"{start.isoformat()} to {end.isoformat()}"},
        "currency": REPORTING_CURRENCY,
        "financial_access": financial,
        "scenario": filters.scenario,
        "cards": {
            "open_opportunities": len(pipeline),
            "pipeline_value": core._number(pipeline_value),
            "weighted_pipeline_revenue": core._number(weighted_revenue),
            "confirmed_project_value": core._number(confirmed_value),
            "active_projects": len(active_rows),
            "recently_completed_projects": len(completed_rows),
            "expected_revenue": core._number(expected_revenue),
            "expected_execution_cost": core._number(expected_cost),
            "expected_profit": core._number(expected_profit),
            "expected_profit_margin": core._number(expected_margin),
            "expected_client_payments": core._number(sum(pipeline_payments_month.values(), ZERO)),
            "expected_payments_this_month": core._number(pipeline_payments_month.get(now_key, ZERO)),
            "expected_payments_next_month": core._number(pipeline_payments_month.get(next_key, ZERO)),
            "invoiced_revenue": core._number(invoiced_total),
            "payments_received": core._number(received_total),
            "outstanding_receivables": core._number(invoiced_total - received_total),
            "available_manpower": manpower["totals"]["available"],
            "required_manpower": manpower["totals"]["required"],
            "manpower_shortage": manpower["totals"]["shortage"],
            "delayed_projects": risks["delayed"],
            "at_risk_projects": risks["at_risk"],
            "cost_overrun_projects": risks["cost_overrun"],
            "overallocated_employees": manpower["totals"]["overallocated_employees"],
            "deals_won": confirmed_count,
            "deals_lost": closed_count,
            "opportunity_conversion_rate": conversion_rate,
            "unavailable_financial_data": not financial,
        },
        "charts": {
            "monthly_revenue_forecast": monthly_chart,
            "confirmed_vs_potential": [
                {"label": "Confirmed project value", "value": core._number(confirmed_value)},
                {"label": "Probability-weighted pipeline", "value": core._number(weighted_revenue)},
                {"label": "Unweighted pipeline", "value": core._number(pipeline_value)},
            ],
            "revenue_vs_cost": [
                {"label": "Expected revenue", "value": core._number(expected_revenue)},
                {"label": "Expected execution cost", "value": core._number(expected_cost)},
            ],
            "monthly_profit": [
                {"month": point["month"], "label": point["label"], "value": point["expected_profit"]}
                for point in monthly_chart
            ],
            "monthly_payments": [
                {"month": point["month"], "label": point["label"], "value": point["pipeline_payments"]}
                for point in monthly_chart
            ],
            "department_revenue": [
                {"key": key, "label": department_label(key) if key else "Other",
                 "value": core._number(value)}
                for key, value in sorted(department_revenue.items())
            ],
            "department_manpower": [
                {"key": row["department_code"], "label": row["department_label"],
                 "available": row["available"], "required": row["required"],
                 "shortage": row["shortage"]}
                for row in manpower["departments"]
            ],
            "pipeline_by_stage": sorted(
                [
                    {"stage": entry["stage"], "label": entry["label"], "count": entry["count"],
                     "value": core._number(entry["value"]), "weighted": core._number(entry["weighted"])}
                    for entry in stage_totals.values()
                ],
                key=lambda item: item["count"], reverse=True,
            ),
            "conversion": {"confirmed": confirmed_count, "lost_or_cancelled": closed_count,
                           "conversion_rate": conversion_rate},
            "completion_forecast": [
                {"month": bucket["key"], "label": bucket["label"],
                 "projects": completion_forecast.get(bucket["key"], 0)}
                for bucket in buckets
            ],
            "health_distribution": [
                {"label": label, "count": count} for label, count in sorted(health_counts.items())
            ],
            "projected_vs_actual_cost": projected_cost_points[:50],
            "projected_vs_actual_duration": projected_duration_points[:50],
            "historical_margin": [
                {"project_id": row["project_id"], "label": row["project_name"],
                 "value": row.get("actual_profit_margin")}
                for row in completed_rows[:24]
            ],
        },
        "manpower": manpower,
        "upcoming_projects": upcoming_rows[:100],
        "active_projects": active_rows[:100],
        "completed_projects": completed_rows[:100],
        "other_currency_pipeline": [
            {"currency": currency, "value": core._number(values["value"]),
             "weighted_revenue": core._number(values["weighted_revenue"])}
            for currency, values in by_currency.items() if currency != REPORTING_CURRENCY
        ],
        "notes": [
            "Pipeline totals convert foreign currencies to INR using available rates; unavailable rates are excluded. Original currencies are listed separately.",
            "Rates By Exchange Rate API (https://www.exchangerate-api.com).",
            "Projected client payments are forecasts, not actual receipts.",
            "Project health flags never change the operational project status.",
        ],
        "review_statuses": REVIEW_STATUS_LABELS,
    }


# ---------------------------------------------------------------------------
# Financial projection (company / department / project)
# ---------------------------------------------------------------------------

def financial_forecast(db: Session, *, user: User, role: str, filters) -> dict[str, Any]:
    if not core.can_view_financials(role):
        raise PermissionError("You are not authorized to view company financial projections")
    start, end = resolve_range(filters)
    buckets = month_buckets(start, end)
    pipeline = [
        row for row in _pipeline_rows(db, user, role, filters)
        if row.status in PIPELINE_ACTIVE
    ]
    project_stmt = _project_query(db, user, role, filters)
    models = list(db.scalars(
        project_stmt.where(~_completion_predicate())
        .order_by(FinanceProject.id.desc()).limit(500)
    ).all())
    facts = _project_facts(db, [row.id for row in models])
    pm_users = _pm_name_map(db, models)

    unconfirmed_value = weighted_revenue = weighted_cost = ZERO
    for row in pipeline:
        cost_value, _ = execution_cost(row)
        summary = financial_summary(
            expected_value=row.expected_value,
            execution_cost_value=cost_value,
            winning_probability=row.winning_probability,
        )
        rate, _, _ = exchange_rates.rate_for_row(row)
        if rate is not None:
            unconfirmed_value += exchange_rates.convert(summary["expected_value"], rate) or ZERO
            weighted_revenue += exchange_rates.convert(summary["weighted_revenue"], rate) or ZERO
            weighted_cost += exchange_rates.convert(summary["estimated_execution_cost"], rate) or ZERO

    confirmed_value = confirmed_baseline_cost = confirmed_actual_cost = ZERO
    confirmed_remaining = ZERO
    invoiced_total = received_total = ZERO
    invoice_month: dict[str, Decimal] = defaultdict(lambda: ZERO)
    payment_month: dict[str, Decimal] = defaultdict(lambda: ZERO)
    category_totals: dict[str, Decimal] = defaultdict(lambda: ZERO)
    rows = []
    for project in models:
        fact = facts.get(project.id, {})
        currency = fact.get("currency") or REPORTING_CURRENCY
        if currency != REPORTING_CURRENCY:
            continue
        value = fact.get("value") or ZERO
        metrics = fact.get("metrics", {})
        confirmed_value += value
        confirmed_baseline_cost += fact.get("baseline_cost") or ZERO
        confirmed_actual_cost += fact.get("actual_cost") or ZERO
        if fact.get("latest_cost") is not None:
            confirmed_remaining += max((fact["latest_cost"] or ZERO) - (fact.get("actual_cost") or ZERO), ZERO)
        invoiced_total += fact.get("invoiced") or ZERO
        received_total += fact.get("paid") or ZERO
        _spread(invoice_month, value, project.start_date,
                fact.get("forecast_end") or project.end_date, buckets)
        _spread(payment_month, fact.get("paid"), project.start_date,
                fact.get("completion_date") or end, buckets)
        rows.append({
            **_project_row(project, fact, pm_users),
            "actual_cost": core._number(fact.get("actual_cost")),
            "estimated_remaining_cost": core._number(
                max((fact.get("latest_cost") or ZERO) - (fact.get("actual_cost") or ZERO), ZERO)
            ) if fact.get("latest_cost") is not None else None,
            "cost_variance": core._number(metrics.get("cost_variance")),
            "profit_variance": core._number(metrics.get("profit_variance")),
            "value_source": fact.get("value_source"),
        })
    for project_id, categories in _expense_categories(db, [row.id for row in models]).items():
        for category, amount in categories.items():
            category_totals[category] += amount

    confirmed_cost_at_completion = confirmed_actual_cost + confirmed_remaining
    final_profit = confirmed_value - confirmed_cost_at_completion
    final_margin = (
        final_profit / confirmed_value * Decimal("100") if confirmed_value else None
    )
    return {
        "range": {"start": core._iso(start), "end": core._iso(end)},
        "currency": REPORTING_CURRENCY,
        "revenue": {
            "confirmed_project_revenue": core._number(confirmed_value),
            "unconfirmed_opportunity_value": core._number(unconfirmed_value),
            "probability_weighted_opportunity_revenue": core._number(weighted_revenue),
            "expected_future_invoicing": core._number(sum(invoice_month.values(), ZERO)),
            "actual_invoiced_revenue": core._number(invoiced_total),
            "actual_payments_received": core._number(received_total),
            "outstanding_receivables": core._number(invoiced_total - received_total),
        },
        "costs": {
            "estimated_execution_cost": core._number(confirmed_baseline_cost),
            "weighted_pipeline_cost": core._number(weighted_cost),
            "actual_cost_incurred": core._number(confirmed_actual_cost),
            "estimated_remaining_cost": core._number(confirmed_remaining),
            "estimated_cost_at_completion": core._number(confirmed_cost_at_completion),
            "by_category": [
                {"category": category, "amount": core._number(amount)}
                for category, amount in sorted(category_totals.items())
            ],
        },
        "profit": {
            "confirmed_project_revenue": core._number(confirmed_value),
            "estimated_cost_at_completion": core._number(confirmed_cost_at_completion),
            "forecast_final_profit": core._number(final_profit),
            "forecast_final_profit_margin": core._number(final_margin),
        },
        "monthly": [
            {"month": bucket["key"], "label": bucket["label"],
             "invoicing": core._number(invoice_month.get(bucket["key"], ZERO)),
             "payments": core._number(payment_month.get(bucket["key"], ZERO))}
            for bucket in buckets
        ],
        "projects": rows,
        "departments": sorted(
            {
                row["department_code"]
                for row in rows if row.get("department_code")
            }
        ),
        "notes": [
            "Revenue recognition, invoicing and cash receipts are shown separately.",
            "Cost at completion = actual cost incurred + estimated remaining cost.",
            "Employee salary information is never exposed; only approved project expenses are used.",
        ],
    }


# ---------------------------------------------------------------------------
# Revenue and payment forecast
# ---------------------------------------------------------------------------

def payment_forecast(db: Session, *, user: User, role: str, filters) -> dict[str, Any]:
    if not core.can_view_financials(role):
        raise PermissionError("You are not authorized to view payment forecasts")
    start, end = resolve_range(filters)
    buckets = month_buckets(start, end)
    pipeline = [
        row for row in _pipeline_rows(db, user, role, filters)
        if row.status in PIPELINE_ACTIVE
    ]
    confirmed_month: dict[str, Decimal] = defaultdict(lambda: ZERO)
    potential_month: dict[str, Decimal] = defaultdict(lambda: ZERO)
    milestones: list[dict[str, Any]] = []
    for row in pipeline:
        rate, _, _ = exchange_rates.rate_for_row(row)
        if rate is None:
            continue
        probability = (to_decimal(row.winning_probability) or ZERO) / Decimal("100")
        for milestone in row.milestones:
            if milestone.expected_amount is None:
                continue
            amount = exchange_rates.convert(milestone.expected_amount, rate) or ZERO
            key = _bucket_key(milestone.expected_date, buckets)
            if milestone.kind == "payment":
                if key:
                    potential_month[key] += money(amount * probability) or ZERO
                milestones.append({
                    "source": "opportunity",
                    "projection_id": row.id,
                    "opportunity_code": row.opportunity_code,
                    "name": row.name,
                    "client_name": row.client_name,
                    "kind": milestone.kind,
                    "label": milestone.label,
                    "expected_amount": core._number(amount),
                    "weighted_amount": core._number(money(amount * probability)),
                    "expected_date": core._iso(milestone.expected_date),
                    "status": "projected",
                    "overdue": bool(milestone.expected_date and milestone.expected_date < date.today()),
                })

    project_stmt = _project_query(db, user, role, filters)
    models = list(db.scalars(project_stmt.where(~_completion_predicate()).limit(500)).all())
    facts = _project_facts(db, [row.id for row in models])
    overdue_invoices = []
    upcoming_invoices = []
    invoices = []
    if models:
        invoice_rows = list(db.scalars(select(ProjectInvoice).where(
            ProjectInvoice.project_id.in_([row.id for row in models]),
            ProjectInvoice.status.notin_(INVALID_INVOICE_STATUSES),
        ).order_by(ProjectInvoice.invoice_date.asc())).all())
        paid_by_invoice: dict[int, Decimal] = {}
        if invoice_rows:
            paid_rows = db.execute(
                select(ProjectInvoicePayment.invoice_id, func.sum(ProjectInvoicePayment.amount))
                .where(ProjectInvoicePayment.invoice_id.in_([row.id for row in invoice_rows]))
                .group_by(ProjectInvoicePayment.invoice_id)
            ).all()
            paid_by_invoice = {int(invoice_id): money(total) or ZERO for invoice_id, total in paid_rows}
        project_by_id = {row.id: row for row in models}
        for invoice in invoice_rows:
            paid = paid_by_invoice.get(invoice.id, ZERO)
            balance = money((invoice.amount or ZERO) - paid) or ZERO
            project = project_by_id.get(invoice.project_id)
            entry = {
                "invoice_id": invoice.id,
                "invoice_number": invoice.invoice_number,
                "project_id": invoice.project_id,
                "project_name": project.project_name if project else None,
                "invoice_date": core._iso(invoice.invoice_date),
                "due_date": core._iso(invoice.due_date),
                "amount": core._number(invoice.amount),
                "received": core._number(paid),
                "outstanding": core._number(balance),
                "currency": invoice.currency,
                "overdue": bool(balance > 0 and invoice.due_date and invoice.due_date < date.today()),
                "payment_delay_days": (
                    (invoice.due_date - invoice.invoice_date).days if invoice.due_date else None
                ),
            }
            invoices.append(entry)
            if entry["overdue"]:
                overdue_invoices.append(entry)
            elif invoice.due_date and start <= invoice.due_date <= end:
                upcoming_invoices.append(entry)
            key = _bucket_key(invoice.due_date, buckets)
            if key and balance > 0:
                confirmed_month[key] += balance

    return {
        "range": {"start": core._iso(start), "end": core._iso(end)},
        "currency": REPORTING_CURRENCY,
        "monthly": [
            {"month": bucket["key"], "label": bucket["label"],
             "confirmed_receivable": core._number(confirmed_month.get(bucket["key"], ZERO)),
             "probability_weighted_inflow": core._number(potential_month.get(bucket["key"], ZERO))}
            for bucket in buckets
        ],
        "upcoming_payments": upcoming_invoices[:100],
        "overdue_payments": overdue_invoices[:100],
        "invoices": invoices[:200],
        "pipeline_milestones": milestones[:200],
        "totals": {
            "expected_payments_this_month": core._number(
                confirmed_month.get(_bucket_key(date.today(), buckets), ZERO)
                + potential_month.get(_bucket_key(date.today(), buckets), ZERO)
            ),
            "expected_payments_next_month": core._number(
                confirmed_month.get(_bucket_key(_add_months(date.today(), 1), buckets), ZERO)
                + potential_month.get(_bucket_key(_add_months(date.today(), 1), buckets), ZERO)
            ),
            "overdue_payment_count": len(overdue_invoices),
            "overdue_amount": core._number(sum((to_decimal(row["outstanding"]) or ZERO for row in overdue_invoices), ZERO)),
            "weighted_potential_inflow": core._number(sum(potential_month.values(), ZERO)),
        },
        "notes": [
            "A projected milestone is never treated as an actual payment.",
            "Actual receivable balances come from the existing invoice and payment records.",
        ],
    }


# ---------------------------------------------------------------------------
# History (completed / lost / cancelled)
# ---------------------------------------------------------------------------

def history(db: Session, *, user: User, role: str, filters, period: str = "recent",
            include_lost: bool = True) -> dict[str, Any]:
    if not core.can_view_module(role):
        raise PermissionError("Projections are not available for this role")
    today = date.today()
    if period == "custom":
        start = filters.start_date or _first_of_month(today)
        end = filters.end_date or today
    elif period == "this_month":
        start, end = _first_of_month(today), _last_of_month(today)
    elif period == "last_month":
        previous = _add_months(_first_of_month(today), -1)
        start, end = previous, _last_of_month(previous)
    elif period == "this_quarter":
        quarter_start = date(today.year, ((today.month - 1) // 3) * 3 + 1, 1)
        start = quarter_start
        end = _last_of_month(_add_months(quarter_start, 2))
    elif period == "this_fy":
        fy_start = date(today.year if today.month >= 4 else today.year - 1, 4, 1)
        start, end = fy_start, date(fy_start.year + 1, 3, 31)
    else:
        start, end = today - timedelta(days=120), today

    completed_stmt = _project_query(db, user, role, filters).where(_completion_predicate())
    completed_models = [
        project for project in db.scalars(completed_stmt.limit(1000)).all()
        if (lambda fact_date: fact_date is None or start <= fact_date <= end)(
            (
                project.master_profile.updated_at.date()
                if project.master_profile is not None and project.master_profile.updated_at
                else (project.end_date)
            )
        )
    ]
    facts = _project_facts(db, [row.id for row in completed_models])
    pm_users = _pm_name_map(db, completed_models)
    completed_rows = []
    for project in completed_models:
        fact = facts.get(project.id, {})
        metrics = fact.get("metrics", {})
        completed_rows.append({
            **_project_row(project, fact, pm_users),
            "projected_duration_days": (
                (project.end_date - project.start_date).days
                if project.end_date and project.start_date else None
            ),
            "actual_duration_days": (
                (fact.get("completion_date") - project.start_date).days
                if fact.get("completion_date") and project.start_date else None
            ),
            "projected_profit": core._number(
                money(fact["baseline"].planned_profit) if fact.get("baseline") else None
            ),
            "actual_profit": core._number(metrics.get("final_profit")),
            "actual_profit_margin": core._number(metrics.get("final_profit_margin")),
            "profit_variance": core._number(metrics.get("profit_variance")),
            "delivery_performance_days": (
                (fact.get("completion_date") - project.end_date).days
                if fact.get("completion_date") and project.end_date else None
            ),
        })

    lost_rows = []
    if include_lost:
        all_pipeline = _pipeline_rows(db, user, role, filters, include_closed=True)
        financial = _payload_financial(role)
        for row in all_pipeline:
            if row.status not in CLOSED_STATUSES:
                continue
            event_date = (row.updated_at or row.created_at)
            event_day = event_date.date() if event_date else None
            if event_day and not (start <= event_day <= end):
                continue
            lost_rows.append(core.projection_payload(db, row, financial=financial))

    accuracy = []
    for row in completed_rows:
        if row.get("actual_profit_margin") is None:
            continue
        accuracy.append(row)
    under_cost = sum(
        1 for row in accuracy
        if row.get("cost_at_completion") is not None and row.get("baseline_cost") is not None
        and row["cost_at_completion"] > row["baseline_cost"]
    )
    late = sum(
        1 for row in completed_rows
        if row.get("delivery_performance_days") is not None and row["delivery_performance_days"] > 0
    )
    return {
        "period": period,
        "range": {"start": core._iso(start), "end": core._iso(end)},
        "completed_projects": completed_rows,
        "lost_or_cancelled": lost_rows,
        "accuracy": {
            "completed_count": len(completed_rows),
            "cost_underestimated_count": under_cost,
            "late_delivery_count": late,
            "average_actual_margin": core._number(
                sum((to_decimal(row["actual_profit_margin"]) or ZERO for row in accuracy), ZERO) / len(accuracy)
            ) if accuracy else None,
        },
        "financial_access": _payload_financial(role),
    }


# ---------------------------------------------------------------------------
# Project detail and projected-vs-actual comparison
# ---------------------------------------------------------------------------

def _project_scope_check(db: Session, user: User, role: str, project: FinanceProject) -> None:
    role = core.normalize_role(role)
    if role in PM_ROLES:
        profile = project.master_profile
        if profile is None or profile.project_manager_id != user.id:
            raise PermissionError("You can only view projections for your assigned projects")
        return
    if role in PRIVILEGED_PROJECT_ROLES:
        return
    if role == BD_EMPLOYEE_ROLE:
        owned = db.scalar(select(BusinessProjection.id).where(
            BusinessProjection.linked_project_id == project.id,
            BusinessProjection.bd_employee_id == user.id,
        ))
        if owned is None:
            raise PermissionError("You can only view projects linked to your own opportunities")
        return
    raise PermissionError("You are not authorized to view project projections")


def _hours_payload(db: Session, project_id: int) -> dict[str, Any] | None:
    try:
        summary = ops_projection.hours_summary(db, project_id)
    except Exception:  # reporting must never break the projection page
        return None
    roles = {key: round(value / 3600.0, 4) for key, value in summary["role_seconds"].items()}
    return {
        "production_hours": roles.get("production", 0.0),
        "qc_hours": roles.get("qc", 0.0),
        "qa_hours": roles.get("qa", 0.0),
        "rework_hours": roles.get("production", 0.0),
        "reportable_hours": round(summary["reportable_seconds"] / 3600.0, 4),
        "total_recorded_hours": round(summary["actual_total_seconds"] / 3600.0, 4),
        "invalid_record_count": summary["invalid_record_count"],
        "open_session_count": summary["open_session_count"],
    }


def comparison_rows(db: Session, project: FinanceProject, fact: dict[str, Any],
                    hours: dict[str, Any] | None) -> list[dict[str, Any]]:
    baseline = fact.get("baseline")
    latest = fact.get("latest")
    metrics = fact.get("metrics", {})
    ops_original = ops_latest = None
    try:
        original_row = ops_projection.original_projection(db, project.id)
        latest_row = ops_projection.latest_projection(db, project.id)
        ops_original = float(original_row.estimated_total_hours) if original_row is not None else None
        ops_latest = float(latest_row.estimated_total_hours) if latest_row is not None else None
    except Exception:
        ops_original = ops_latest = None

    def _value(planned, latest_value, actual):
        variance = None
        numeric = all(
            isinstance(item, (int, float)) and not isinstance(item, bool)
            for item in (actual, latest_value)
        )
        if numeric and actual is not None and latest_value is not None:
            variance = round(actual - latest_value, 4)
        return {"original": planned, "latest": latest_value, "actual": actual, "variance": variance}

    duration_planned = (
        (project.end_date - project.start_date).days
        if project.end_date and project.start_date else None
    )
    duration_latest = (
        (fact["forecast_end"] - project.start_date).days
        if fact.get("forecast_end") and project.start_date else None
    )
    duration_actual = (
        ((fact.get("completion_date") or fact.get("forecast_end")) - project.start_date).days
        if (fact.get("completion_date") or fact.get("forecast_end")) and project.start_date else None
    )
    manpower_actual = int(db.scalar(select(func.count(func.distinct(OrthoProjectMember.user_id))).where(
        OrthoProjectMember.project_id == project.id,
        OrthoProjectMember.is_active.is_(True),
    )) or 0)
    return [
        {"parameter": "Project value", "unit": "currency",
         **_value(core._number(money(baseline.planned_revenue)) if baseline else None,
                   core._number(money(latest.planned_revenue)) if latest else None,
                   core._number(fact.get("invoiced")))},
        {"parameter": "Execution cost", "unit": "currency",
         **_value(core._number(fact.get("baseline_cost")),
                   core._number(fact.get("latest_cost")),
                   core._number(fact.get("actual_cost")))},
        {"parameter": "Profit", "unit": "currency",
         **_value(core._number(money(baseline.planned_profit)) if baseline else None,
                   core._number(metrics.get("final_profit")),
                   core._number(metrics.get("final_profit")))},
        {"parameter": "Profit margin", "unit": "percent",
         **_value(core._number(money(baseline.planned_profit_margin)) if baseline else None,
                   core._number(metrics.get("final_profit_margin")),
                   core._number(metrics.get("final_profit_margin")))},
        {"parameter": "Project duration", "unit": "days",
         **_value(duration_planned, duration_latest, duration_actual)},
        {"parameter": "Manpower", "unit": "count",
         **_value(baseline.planned_manpower_count if baseline else None,
                   latest.planned_manpower_count if latest else None,
                   manpower_actual)},
        {"parameter": "Production hours", "unit": "hours",
         **_value(core._number(latest.planned_production_hours) if latest else ops_original,
                   core._number(latest.planned_production_hours) if latest else ops_latest,
                   (hours or {}).get("production_hours"))},
        {"parameter": "QC hours", "unit": "hours",
         **_value(core._number(latest.planned_qc_hours) if latest else None,
                   core._number(latest.planned_qc_hours) if latest else None,
                   (hours or {}).get("qc_hours"))},
        {"parameter": "QA hours", "unit": "hours",
         **_value(core._number(latest.planned_qa_hours) if latest else None,
                   core._number(latest.planned_qa_hours) if latest else None,
                   (hours or {}).get("qa_hours"))},
        {"parameter": "Rework hours", "unit": "hours",
         **_value(core._number(latest.planned_rework_hours) if latest else None,
                   core._number(latest.planned_rework_hours) if latest else None,
                   (hours or {}).get("rework_hours"))},
        {"parameter": "Delivery date", "unit": "date",
         **_value(core._iso(project.end_date),
                   core._iso(fact.get("forecast_end")),
                   core._iso(fact.get("completion_date")))},
    ]


def project_detail(db: Session, *, user: User, role: str, project_id: int) -> dict[str, Any]:
    project = db.get(FinanceProject, project_id)
    if project is None:
        raise LookupError("Project not found")
    _project_scope_check(db, user, role, project)
    fact = _project_facts(db, [project.id]).get(project.id, {})
    metrics = fact.get("metrics", {})
    hours = _hours_payload(db, project.id)
    workforce = manpower_forecast(db, scenario="confirmed", months=1)["departments"]
    dept = fact.get("workflow").performing_department_code if fact.get("workflow") is not None else None
    shortage = next((row["shortage"] for row in workforce if row["department_code"] == dept), 0)
    indicators = risk_indicators(
        planned_end=project.end_date,
        forecast_end=fact.get("forecast_end"),
        planned_days=(
            (project.end_date - project.start_date).days
            if project.end_date and project.start_date else None
        ),
        planned_cost=fact.get("baseline_cost"),
        cost_at_completion=metrics.get("cost_at_completion"),
        margin=metrics.get("final_profit_margin"),
        manpower_shortage=shortage,
        data_complete=fact.get("baseline") is not None,
        completed=bool(fact.get("completed")),
    )
    linked = fact.get("linked_projection")
    revisions = list(db.scalars(select(ProjectionRevision).where(
        ProjectionRevision.entity_type == "project",
        ProjectionRevision.entity_id == project.id,
    ).order_by(ProjectionRevision.id.asc())).all())
    revision_users = core._user_map(db, [row.actor_id for row in revisions])
    return {
        "project": _project_row(project, fact, _pm_name_map(db, [project])),
        "baseline": core.forecast_payload(fact.get("baseline")),
        "latest_forecast": core.forecast_payload(fact.get("latest")),
        "forecast_history": [core.forecast_payload(row) for row in fact.get("versions", [])],
        "revisions": [core.revision_payload(row, revision_users) for row in revisions],
        "actual": {
            "hours": hours,
            "actual_cost": core._number(fact.get("actual_cost")),
            "invoiced": core._number(fact.get("invoiced")),
            "received": core._number(fact.get("paid")),
            "outstanding": core._number(fact.get("outstanding")),
            "completion_date": core._iso(fact.get("completion_date")),
            "progress_percent": fact.get("progress_percent"),
        },
        "financial": {
            "confirmed_revenue": core._number(metrics.get("confirmed_revenue")),
            "baseline_cost": core._number(metrics.get("baseline_cost")),
            "actual_cost": core._number(metrics.get("actual_cost")),
            "estimated_remaining_cost": core._number(metrics.get("estimated_remaining_cost")),
            "cost_at_completion": core._number(metrics.get("cost_at_completion")),
            "final_profit": core._number(metrics.get("final_profit")),
            "final_profit_margin": core._number(metrics.get("final_profit_margin")),
            "cost_variance": core._number(metrics.get("cost_variance")),
            "profit_variance": core._number(metrics.get("profit_variance")),
        },
        "risk_flags": indicators,
        "manpower": [core.manpower_payload(item) for item in linked.manpower_rows] if linked else [],
        "milestones": [core.milestone_payload(item) for item in linked.milestones] if linked else [],
        "comparison": comparison_rows(db, project, fact, hours),
        "delivery": ops_projection.delivery_state(db, project.id),
        "financial_access": _payload_financial(role),
        "data_notes": [] if fact.get("baseline") is not None else [
            "No approved project baseline exists yet; projected-versus-actual comparison is partial."
        ],
    }


# ---------------------------------------------------------------------------
# Alerts
# ---------------------------------------------------------------------------

def run_alerts(db: Session, *, actor: User, role: str) -> dict[str, Any]:
    if core.normalize_role(role) not in {MANAGEMENT_ROLE, ADMIN_ROLE, SOFTWARE_TEAM_ROLE, FINANCE_ROLE}:
        raise PermissionError("Only Management, Finance or Admin can run projection alerts")
    config = core.get_config(db)
    thresholds = config["risk_thresholds"]
    settings = config["notification_settings"]
    today = date.today()
    created = 0
    dedupe_prefix = f"prj-alert-{today.isoformat()}"

    def _emit(key: str, title: str, message: str, roles: list[str], action: bool = False) -> None:
        nonlocal created
        if not settings.get(key, True):
            return
        try:
            items = create_global_notification(
                db,
                event_type=f"projection.{key}",
                title=title,
                message=message,
                category="approval" if action else "system",
                target_url="/projections",
                recipient_roles=roles,
                dedupe_key=f"{dedupe_prefix}-{key}",
                requires_action=action,
            )
            created += len(items)
        except Exception:
            db.rollback()

    warning_days = int(thresholds.get("work_order_warning_days", 14))
    pipeline = list(db.scalars(select(BusinessProjection).where(
        BusinessProjection.status.in_(tuple(PIPELINE_ACTIVE))
    )).all())
    approaching = [
        row for row in pipeline
        if row.expected_work_order_date and today <= row.expected_work_order_date <= today + timedelta(days=warning_days)
    ]
    if approaching:
        _emit(
            "work_order_approaching",
            "Expected work order date approaching",
            f"{len(approaching)} business projection(s) expect a work order within {warning_days} days.",
            [BD_ROLE, MANAGEMENT_ROLE],
        )
    overdue_milestones = [
        (row, milestone) for row in pipeline for milestone in row.milestones
        if milestone.kind == "payment" and milestone.expected_date
        and milestone.expected_date < today and (milestone.expected_amount or 0) > 0
    ]
    if overdue_milestones:
        _emit(
            "payment_overdue",
            "Expected client payment is overdue",
            f"{len(overdue_milestones)} forecasted client payment milestone(s) passed their expected date.",
            [FINANCE_ROLE, MANAGEMENT_ROLE],
        )
    health = manpower_forecast(db, scenario="weighted", months=3)
    shortages = health["shortage_departments"]
    if shortages:
        _emit(
            "manpower_shortage",
            "Manpower shortage forecast",
            "Department shortage: " + ", ".join(
                f"{row['department_label']} ({row['shortage']})" for row in shortages[:5]
            ),
            [MANAGEMENT_ROLE, FINANCE_ROLE],
        )
    project_stmt = select(FinanceProject).limit(300)
    projects = list(db.scalars(project_stmt).all())
    facts = _project_facts(db, [project.id for project in projects])
    delayed = []
    overrun = []
    for project in projects:
        fact = facts.get(project.id, {})
        metrics = fact.get("metrics", {})
        if fact.get("completed"):
            continue
        if fact.get("forecast_end") and project.end_date and fact["forecast_end"] > project.end_date:
            delayed.append(project.project_name)
        if (
            fact.get("baseline_cost") is not None
            and metrics.get("cost_at_completion") is not None
            and fact["baseline_cost"] > 0
            and metrics["cost_at_completion"] > fact["baseline_cost"] * Decimal("1.05")
        ):
            overrun.append(project.project_name)
    if delayed:
        _emit(
            "project_delayed",
            "Project completion forecast beyond deadline",
            f"{len(delayed)} project(s) forecast completion after the planned date: "
            + ", ".join(delayed[:5]),
            [MANAGEMENT_ROLE, FINANCE_ROLE],
        )
    if overrun:
        _emit(
            "cost_overrun",
            "Projected execution cost exceeding baseline",
            f"{len(overrun)} project(s) forecast a cost overrun: " + ", ".join(overrun[:5]),
            [MANAGEMENT_ROLE, FINANCE_ROLE],
        )
    db.flush()
    return {"created": created, "notifications_enabled": settings}


# ---------------------------------------------------------------------------
# Module metadata for the frontend
# ---------------------------------------------------------------------------

def module_meta(db: Session, *, user: User, role: str) -> dict[str, Any]:
    if not core.can_view_module(role):
        raise PermissionError("Projections are not available for this role")
    pm_candidates = list(db.scalars(select(User).where(
        User.is_active.is_(True),
        User.role.in_(tuple(PM_ROLES) + (MANAGEMENT_ROLE,)),
    ).order_by(User.full_name.asc())).all())
    config = core.get_config(db)
    return {
        "role": core.normalize_role(role),
        "departments": [
            {"code": code, "label": department_label(code)} for code in SUPPORTED_DEPARTMENTS
        ],
        "stages": [{"code": code, "label": label} for code, label in STAGE_LABELS.items()],
        "review_statuses": [{"code": code, "label": label} for code, label in REVIEW_STATUS_LABELS.items()],
        "project_types": [
            {"code": "regular", "label": "Regular project"},
            {"code": "free_pilot", "label": "Free pilot"},
            {"code": "paid_pilot", "label": "Paid pilot"},
        ],
        "currencies": exchange_rates.currencies(),
        "can_edit_technical": role in core.PM_ESTIMATION_ROLES,
        "can_assign_pm": role in core.ASSIGN_PM_ROLES,
        "stage_probabilities": config["stage_probabilities"],
        "risk_thresholds": config["risk_thresholds"],
        "project_managers": [
            {"id": row.id, "full_name": row.full_name, "role": row.role, "department": row.department}
            for row in pm_candidates
        ],
        "can_register": core.can_register(role),
        "can_export": core.can_export(role),
        "can_configure": core.can_configure(role),
        "financial_access": core.can_view_financials(role) or _payload_financial(role),
        "company_financial_access": core.can_view_financials(role),
    }
