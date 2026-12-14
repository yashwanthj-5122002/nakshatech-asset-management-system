"""Business projection lifecycle, access control and confirmed-project linkage.

This module reuses the existing ERP masters (clients, users, departments, BD
opportunities, finance projects) and writes only ``prj_*`` projection rows.
"""

from __future__ import annotations

import json
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Iterable

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, selectinload

from app.core.departments import (
    department_label,
    normalize_department_code,
    normalize_department_code_or_default,
)
from app.core.roles import (
    ADMIN_ROLE,
    BD_EMPLOYEE_ROLE,
    BD_ROLE,
    FINANCE_ROLE,
    MANAGEMENT_ROLE,
    SOFTWARE_TEAM_ROLE,
)
from app.models.entities import User, utc_now
from app.modules.finance.models import FinanceClient, FinanceProject, FinanceProjectMasterProfile
from app.modules.projections import exchange_rates
from app.modules.notifications.service import create_global_notification
from app.modules.operations.models import BDOpportunity
from app.modules.projections.calculations import (
    BD_STAGE_MAP,
    COST_COMPONENT_FIELDS,
    DEFAULT_NOTIFICATION_SETTINGS,
    DEFAULT_RISK_THRESHOLDS,
    DEFAULT_STAGE_PROBABILITIES,
    PIPELINE_STATUSES,
    REVIEW_STATUSES,
    STAGE_CODES,
    STAGE_LABELS,
    WORKFLOW_TRANSITIONS,
    clamp_probability,
    cost_breakdown,
    execution_cost,
    financial_summary,
    money,
    percent,
    to_decimal,
)
from app.modules.projections.models import (
    BusinessProjection,
    ProjectForecastVersion,
    ProjectionBillingMilestone,
    ProjectionConfig,
    ProjectionManpowerRequirement,
    ProjectionRevision,
)

PROJECTION_VIEW_ROLES = {
    BD_ROLE,
    BD_EMPLOYEE_ROLE,
    MANAGEMENT_ROLE,
    ADMIN_ROLE,
    SOFTWARE_TEAM_ROLE,
    FINANCE_ROLE,
    "ortho",
    "lidar",
    "survey",
    "mobile_mapping",
    "laser_scanning",
    "civil",
}
FINANCIAL_VIEW_ROLES = {
    BD_ROLE,
    MANAGEMENT_ROLE,
    ADMIN_ROLE,
    SOFTWARE_TEAM_ROLE,
    FINANCE_ROLE,
}
REGISTER_ROLES = {BD_ROLE, BD_EMPLOYEE_ROLE, MANAGEMENT_ROLE, ADMIN_ROLE, SOFTWARE_TEAM_ROLE}
PM_ESTIMATION_ROLES = {
    MANAGEMENT_ROLE,
    ADMIN_ROLE,
    SOFTWARE_TEAM_ROLE,
    "ortho",
    "lidar",
    "survey",
    "mobile_mapping",
    "laser_scanning",
    "civil",
}
REGISTER_ROLES |= PM_ESTIMATION_ROLES
BD_ROLES = {BD_ROLE, BD_EMPLOYEE_ROLE}
ASSIGN_PM_ROLES = {BD_ROLE, MANAGEMENT_ROLE, ADMIN_ROLE, SOFTWARE_TEAM_ROLE}
TECHNICAL_FIELDS = {"expected_start_date", "expected_end_date", "expected_delivery_date",
                    "estimated_execution_cost", *COST_COMPONENT_FIELDS, "manpower"}
QUOTATION_STAGES = {"proposal_preparation", "quotation_submitted", "negotiation",
                    "awaiting_work_order", "confirmed"}
FINANCE_ESTIMATION_ROLES = {FINANCE_ROLE, MANAGEMENT_ROLE, ADMIN_ROLE, SOFTWARE_TEAM_ROLE}
REVIEW_ROLES = {BD_ROLE, MANAGEMENT_ROLE, ADMIN_ROLE, SOFTWARE_TEAM_ROLE}
EXPORT_ROLES = {
    BD_ROLE,
    MANAGEMENT_ROLE,
    ADMIN_ROLE,
    SOFTWARE_TEAM_ROLE,
    FINANCE_ROLE,
    "ortho",
    "lidar",
    "survey",
    "mobile_mapping",
    "laser_scanning",
    "civil",
}
CONFIG_ROLES = {MANAGEMENT_ROLE, ADMIN_ROLE, SOFTWARE_TEAM_ROLE}
PIPELINE_ACTIVE = set(PIPELINE_STATUSES)

MONEY_FIELDS = (
    "expected_value",
    "estimated_execution_cost",
    *COST_COMPONENT_FIELDS,
    "winning_probability",
)
BUSINESS_EDITABLE_FIELDS = (
    "name",
    "expected_project_name",
    "client_id",
    "client_name",
    "is_existing_client",
    "client_organization",
    "country",
    "project_location",
    "department_code",
    "project_category",
    "service_type",
    "description",
    "scope_of_work",
    "opportunity_source",
    "bd_employee_id",
    "bd_manager_id",
    "project_manager_id",
    "bd_opportunity_id",
    "project_type",
    "stage",
    "expected_work_order_date",
    "expected_start_date",
    "expected_end_date",
    "expected_delivery_date",
    "expected_value",
    "currency",
    "estimated_execution_cost",
    *COST_COMPONENT_FIELDS,
    "winning_probability",
)


class ProjectionError(ValueError):
    """Invalid projection input or transition."""


class ProjectionConflict(ProjectionError):
    """Duplicate or conflicting projection data."""


# ---------------------------------------------------------------------------
# Access control (enforced by every endpoint, never by the UI alone)
# ---------------------------------------------------------------------------

def normalize_role(role: str | None) -> str:
    return (role or "").strip().lower()


def can_view_module(role: str | None) -> bool:
    return normalize_role(role) in PROJECTION_VIEW_ROLES


def can_view_financials(role: str | None) -> bool:
    return normalize_role(role) in FINANCIAL_VIEW_ROLES


def can_register(role: str | None) -> bool:
    return normalize_role(role) in REGISTER_ROLES


def can_export(role: str | None) -> bool:
    return normalize_role(role) in EXPORT_ROLES


def can_configure(role: str | None) -> bool:
    return normalize_role(role) in CONFIG_ROLES


def _is_privileged(role: str) -> bool:
    return role in {MANAGEMENT_ROLE, ADMIN_ROLE, SOFTWARE_TEAM_ROLE}


def visible_pipeline_clause(user: User, role: str):
    """SQL filter so one role never reads another employee's unauthorized rows."""
    role = normalize_role(role)
    if role in {MANAGEMENT_ROLE, ADMIN_ROLE, SOFTWARE_TEAM_ROLE, FINANCE_ROLE, BD_ROLE}:
        return None
    if role == BD_EMPLOYEE_ROLE:
        return None
    if role in PM_ESTIMATION_ROLES:
        return or_(
            BusinessProjection.project_manager_id == user.id,
            (BusinessProjection.project_manager_id.is_(None) & (BusinessProjection.created_by_id == user.id)),
            BusinessProjection.linked_project_id.in_(select(FinanceProjectMasterProfile.project_id).where(FinanceProjectMasterProfile.project_manager_id == user.id)),
        )
    return BusinessProjection.id.is_(None)


def can_view_projection(db: Session, user: User, role: str, row: BusinessProjection) -> bool:
    role = normalize_role(role)
    if role in {MANAGEMENT_ROLE, ADMIN_ROLE, SOFTWARE_TEAM_ROLE, FINANCE_ROLE, BD_ROLE}:
        return True
    if role == BD_EMPLOYEE_ROLE:
        return True
    if role in PM_ESTIMATION_ROLES:
        if (row.project_manager_id == user.id or (row.project_manager_id is None and row.created_by_id == user.id)):
            return True
        if row.linked_project_id:
            project = db.get(FinanceProject, row.linked_project_id)
            profile = project.master_profile if project is not None else None
            return bool(profile is not None and profile.project_manager_id == user.id)
    return False


def can_edit_projection(user: User, role: str, row: BusinessProjection) -> bool:
    role = normalize_role(role)
    if row.status in {"confirmed", "lost", "cancelled"}:
        return False
    if role in {MANAGEMENT_ROLE, ADMIN_ROLE, SOFTWARE_TEAM_ROLE}:
        return True
    if role in {BD_ROLE, BD_EMPLOYEE_ROLE}:
        return True
    if role in PM_ESTIMATION_ROLES:
        return (row.project_manager_id == user.id or (row.project_manager_id is None and row.created_by_id == user.id))
    if role == FINANCE_ROLE:
        return True
    return False


def can_review_projection(user: User, role: str, row: BusinessProjection, action: str) -> bool:
    role = normalize_role(role)
    if role in {ADMIN_ROLE, SOFTWARE_TEAM_ROLE}:
        return True
    if action == "bd_review_approve":
        return role in {BD_ROLE, MANAGEMENT_ROLE}
    if action in {"management_approve", "request_correction", "place_on_hold"}:
        return role in {MANAGEMENT_ROLE, BD_ROLE if action != "management_approve" else ""}
    if action in {"pm_estimation_complete", "start_pm_estimation"}:
        if role == MANAGEMENT_ROLE:
            return True
        return role in PM_ESTIMATION_ROLES and (row.project_manager_id == user.id or (row.project_manager_id is None and row.created_by_id == user.id))
    if action == "finance_estimation_complete":
        return role in FINANCE_ESTIMATION_ROLES
    if action in {"submit", "mark_lost", "mark_cancelled"}:
        return role in REGISTER_ROLES and can_edit_projection(user, role, row)
    return role in REVIEW_ROLES


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

def _config_row(db: Session, key: str) -> ProjectionConfig | None:
    return db.scalar(select(ProjectionConfig).where(ProjectionConfig.key == key))


def _config_value(db: Session, key: str, default: dict) -> dict:
    row = _config_row(db, key)
    if row is None or not row.value_json:
        return dict(default)
    try:
        parsed = json.loads(row.value_json)
    except (TypeError, ValueError):
        return dict(default)
    return {**default, **(parsed if isinstance(parsed, dict) else {})}


def get_config(db: Session) -> dict[str, Any]:
    probabilities = {
        key: float(value)
        for key, value in _config_value(db, "stage_probabilities", DEFAULT_STAGE_PROBABILITIES).items()
        if key in STAGE_CODES or key == "pilot_successful"
    }
    return {
        "stage_probabilities": probabilities,
        "risk_thresholds": _config_value(db, "risk_thresholds", DEFAULT_RISK_THRESHOLDS),
        "notification_settings": _config_value(
            db, "notification_settings", DEFAULT_NOTIFICATION_SETTINGS
        ),
    }


def save_config(db: Session, *, actor: User, payload) -> dict[str, Any]:
    updates: list[tuple[str, dict]] = []
    if payload.stage_probabilities is not None:
        updates.append(("stage_probabilities", payload.stage_probabilities))
    if payload.risk_thresholds is not None:
        updates.append(("risk_thresholds", payload.risk_thresholds))
    if payload.notification_settings is not None:
        updates.append(("notification_settings", payload.notification_settings))
    for key, value in updates:
        row = _config_row(db, key)
        if row is None:
            row = ProjectionConfig(key=key, value_json=json.dumps(value), updated_by_id=actor.id)
            db.add(row)
        else:
            row.value_json = json.dumps(value)
            row.updated_by_id = actor.id
            row.updated_at = utc_now()
    db.flush()
    return get_config(db)


def suggested_probability(db: Session, stage: str | None) -> float:
    probabilities = get_config(db)["stage_probabilities"]
    return float(probabilities.get(stage or "", DEFAULT_STAGE_PROBABILITIES.get(stage or "", 0)))


# ---------------------------------------------------------------------------
# Serialization
# ---------------------------------------------------------------------------

def _user_map(db: Session, ids: Iterable[int | None]) -> dict[int, User]:
    wanted = {int(value) for value in ids if value}
    if not wanted:
        return {}
    return {row.id: row for row in db.scalars(select(User).where(User.id.in_(wanted))).all()}


def _number(value) -> float | None:
    parsed = to_decimal(value)
    return None if parsed is None else float(parsed)


def _iso(value) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.isoformat()
    return value.isoformat() if hasattr(value, "isoformat") else str(value)


def manpower_payload(row: ProjectionManpowerRequirement) -> dict[str, Any]:
    return {
        "id": row.id,
        "department_code": row.department_code,
        "department_label": department_label(row.department_code),
        "role_title": row.role_title,
        "employee_count": int(row.employee_count or 0),
        "required_hours": _number(row.required_hours),
        "allocation_percent": _number(row.allocation_percent),
        "start_date": _iso(row.start_date),
        "end_date": _iso(row.end_date),
        "estimated_cost": _number(row.estimated_cost),
        "notes": row.notes,
    }


def milestone_payload(row: ProjectionBillingMilestone) -> dict[str, Any]:
    return {
        "id": row.id,
        "kind": row.kind,
        "sequence": int(row.sequence or 1),
        "label": row.label,
        "expected_amount": _number(row.expected_amount),
        "expected_date": _iso(row.expected_date),
        "payment_terms_days": row.payment_terms_days,
        "notes": row.notes,
    }


def projection_payload(
    db: Session,
    row: BusinessProjection,
    *,
    financial: bool,
    users: dict[int, User] | None = None,
) -> dict[str, Any]:
    users = users if users is not None else _user_map(
        db,
        [row.bd_employee_id, row.bd_manager_id, row.project_manager_id, row.created_by_id, row.approved_by_id],
    )
    cost_value, cost_source = execution_cost(row)
    summary = financial_summary(
        expected_value=row.expected_value,
        execution_cost_value=cost_value,
        winning_probability=row.winning_probability,
    )
    fx_rate, fx_timestamp, fx_stale = exchange_rates.rate_for_row(row)
    recommended = suggested_probability(db, row.stage)
    payload: dict[str, Any] = {
        "id": row.id,
        "opportunity_code": row.opportunity_code,
        "name": row.name,
        "expected_project_name": row.expected_project_name,
        "client_id": row.client_id,
        "client_name": row.client_name,
        "is_existing_client": bool(row.is_existing_client),
        "client_organization": row.client_organization,
        "country": row.country,
        "project_location": row.project_location,
        "department_code": row.department_code,
        "department_label": department_label(row.department_code) if row.department_code else None,
        "project_category": row.project_category,
        "service_type": row.service_type,
        "description": row.description,
        "scope_of_work": row.scope_of_work,
        "opportunity_source": row.opportunity_source,
        "bd_employee_id": row.bd_employee_id,
        "bd_employee_name": users.get(row.bd_employee_id).full_name if row.bd_employee_id in users else None,
        "bd_manager_id": row.bd_manager_id,
        "bd_manager_name": users.get(row.bd_manager_id).full_name if row.bd_manager_id in users else None,
        "project_manager_id": row.project_manager_id,
        "project_manager_name": users.get(row.project_manager_id).full_name if row.project_manager_id in users else None,
        "bd_opportunity_id": row.bd_opportunity_id,
        "project_type": row.project_type,
        "stage": row.stage,
        "stage_label": STAGE_LABELS.get(row.stage, row.stage),
        "status": row.status,
        "expected_work_order_date": _iso(row.expected_work_order_date),
        "expected_start_date": _iso(row.expected_start_date),
        "expected_end_date": _iso(row.expected_end_date),
        "expected_delivery_date": _iso(row.expected_delivery_date),
        "estimated_duration_days": (
            (row.expected_end_date - row.expected_start_date).days
            if row.expected_start_date and row.expected_end_date
            else None
        ),
        "currency": row.currency or "INR",
        "probability_overridden": bool(row.probability_overridden),
        "suggested_probability": recommended,
        "revision_number": int(row.revision_number or 1),
        "submitted_at": _iso(row.submitted_at),
        "approved_at": _iso(row.approved_at),
        "approved_by_name": users.get(row.approved_by_id).full_name if row.approved_by_id in users else None,
        "review_comments": row.review_comments,
        "linked_project_id": row.linked_project_id,
        "confirmed_at": _iso(row.confirmed_at),
        "created_by_id": row.created_by_id,
        "origin_role": row.origin_role,
        "created_by_name": users.get(row.created_by_id).full_name if row.created_by_id in users else None,
        "pm_estimation_completed_at": _iso(row.pm_estimation_completed_at),
        "fx_rate_to_inr": _number(fx_rate) if financial else None,
        "fx_updated_at": _iso(fx_timestamp),
        "fx_locked": bool(row.fx_locked),
        "fx_stale": fx_stale,
        "expected_value_inr": _number(exchange_rates.convert(row.expected_value, fx_rate)) if financial else None,
        "created_at": _iso(row.created_at),
        "updated_at": _iso(row.updated_at),
        "manpower": [manpower_payload(item) for item in row.manpower_rows],
        "milestones": [milestone_payload(item) for item in row.milestones],
        "required_manpower_total": sum(int(item.employee_count or 0) for item in row.manpower_rows),
    }
    if financial:
        payload.update({
            "expected_value": _number(row.expected_value),
            "estimated_execution_cost": _number(row.estimated_execution_cost),
            "execution_cost_total": _number(cost_value),
            "cost_source": cost_source,
            "cost_breakdown": {
                field: _number(getattr(row, field)) for field in COST_COMPONENT_FIELDS
            },
            "winning_probability": _number(row.winning_probability),
            "expected_profit": _number(summary["expected_profit"]),
            "expected_profit_margin": _number(summary["expected_profit_margin"]),
            "weighted_revenue": _number(summary["weighted_revenue"]),
            "weighted_profit": _number(summary["weighted_profit"]),
            "cost_available": bool(summary["cost_available"]),
            "value_available": bool(summary["value_available"]),
        })
    else:
        for field in MONEY_FIELDS:
            payload[field] = None
        payload.update({
            "execution_cost_total": None,
            "cost_source": None,
            "cost_breakdown": {},
            "expected_profit": None,
            "expected_profit_margin": None,
            "weighted_revenue": None,
            "weighted_profit": None,
            "cost_available": False,
            "value_available": False,
            "financial_access": False,
        })
    payload["financial_access"] = financial
    payload["financial_hidden"] = not financial
    return payload


# ---------------------------------------------------------------------------
# Revisions
# ---------------------------------------------------------------------------

def _snapshot(row: BusinessProjection) -> dict[str, Any]:
    data: dict[str, Any] = {}
    for field in BUSINESS_EDITABLE_FIELDS:
        value = getattr(row, field, None)
        data[field] = value.isoformat() if isinstance(value, (date, datetime)) else (
            str(value) if isinstance(value, Decimal) else value
        )
    data["status"] = row.status
    data["manpower"] = [
        {
            "department_code": item.department_code,
            "role_title": item.role_title,
            "employee_count": int(item.employee_count or 0),
            "required_hours": _number(item.required_hours),
            "allocation_percent": _number(item.allocation_percent),
            "start_date": _iso(item.start_date),
            "end_date": _iso(item.end_date),
            "estimated_cost": _number(item.estimated_cost),
            "notes": item.notes,
        }
        for item in row.manpower_rows
    ]
    data["milestones"] = [milestone_payload(item) for item in row.milestones]
    return data


def _changed_fields(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    changes: dict[str, Any] = {}
    for key, value in after.items():
        if before.get(key) != value:
            changes[key] = {"from": before.get(key), "to": value}
    return changes


def record_revision(
    db: Session,
    *,
    row: BusinessProjection,
    actor: User,
    role: str,
    action: str,
    from_status: str | None = None,
    comments: str | None = None,
    changes: dict[str, Any] | None = None,
) -> ProjectionRevision:
    revision = ProjectionRevision(
        entity_type="business",
        entity_id=row.id,
        revision_number=int(row.revision_number or 1),
        action=action,
        from_status=from_status or row.status,
        to_status=row.status,
        comments=comments,
        changes_json=json.dumps(changes, default=str) if changes else None,
        snapshot_json=json.dumps(_snapshot(row), default=str),
        actor_id=actor.id,
        actor_role=normalize_role(role),
    )
    db.add(revision)
    db.flush()
    return revision


def revision_payload(row: ProjectionRevision, users: dict[int, User] | None = None) -> dict[str, Any]:
    users = users or {}
    def _load(value: str | None):
        if not value:
            return None
        try:
            return json.loads(value)
        except (TypeError, ValueError):
            return None
    return {
        "id": row.id,
        "entity_type": row.entity_type,
        "entity_id": row.entity_id,
        "revision_number": int(row.revision_number or 1),
        "action": row.action,
        "from_status": row.from_status,
        "to_status": row.to_status,
        "comments": row.comments,
        "changes": _load(row.changes_json),
        "snapshot": _load(row.snapshot_json),
        "actor_id": row.actor_id,
        "actor_name": users.get(row.actor_id).full_name if row.actor_id in users else None,
        "actor_role": row.actor_role,
        "created_at": _iso(row.created_at),
    }


def business_revisions(db: Session, projection_id: int) -> list[dict[str, Any]]:
    rows = list(db.scalars(select(ProjectionRevision).where(
        ProjectionRevision.entity_type == "business",
        ProjectionRevision.entity_id == projection_id,
    ).order_by(ProjectionRevision.id.asc())).all())
    users = _user_map(db, [row.actor_id for row in rows])
    return [revision_payload(row, users) for row in rows]


# ---------------------------------------------------------------------------
# Business projection CRUD
# ---------------------------------------------------------------------------

def next_opportunity_code(db: Session) -> str:
    year = date.today().year
    prefix = f"PRJ-OPP-{year}-"
    used = {
        code for code in db.scalars(
            select(BusinessProjection.opportunity_code).where(
                BusinessProjection.opportunity_code.like(f"{prefix}%")
            )
        ).all()
    }
    sequence = len(used) + 1
    while f"{prefix}{sequence:04d}" in used:
        sequence += 1
    return f"{prefix}{sequence:04d}"


def _validate_department(value: str | None) -> str | None:
    if value in (None, ""):
        return None
    normalized = normalize_department_code(value)
    if normalized is None:
        raise ProjectionError(f"Unknown department '{value}'")
    return normalized


def _apply_manpower(db: Session, row: BusinessProjection, items) -> None:
    row.manpower_rows.clear()
    db.flush()
    for item in items:
        row.manpower_rows.append(ProjectionManpowerRequirement(
            department_code=_validate_department(item.department_code) or normalize_department_code_or_default(None),
            role_title=item.role_title,
            employee_count=int(item.employee_count or 0),
            required_hours=to_decimal(item.required_hours),
            allocation_percent=percent(item.allocation_percent),
            start_date=item.start_date,
            end_date=item.end_date,
            estimated_cost=money(item.estimated_cost),
            notes=item.notes,
        ))


def _apply_milestones(db: Session, row: BusinessProjection, items) -> None:
    row.milestones.clear()
    db.flush()
    for index, item in enumerate(sorted(items, key=lambda entry: (entry.kind, entry.sequence)), start=1):
        row.milestones.append(ProjectionBillingMilestone(
            kind=item.kind,
            sequence=item.sequence or index,
            label=item.label,
            expected_amount=money(item.expected_amount),
            expected_date=item.expected_date,
            payment_terms_days=item.payment_terms_days,
            notes=item.notes,
        ))


def _validate_mutation_fields(role: str, fields: dict) -> None:
    role = normalize_role(role)
    if role not in PM_ESTIMATION_ROLES and any(key in fields for key in TECHNICAL_FIELDS):
        raise PermissionError("Only PM or Management may edit technical estimates")
    if role not in ASSIGN_PM_ROLES and {"bd_employee_id", "bd_manager_id"}.intersection(fields):
        raise PermissionError("Only BD Manager or Management may set BD ownership")
    if "project_manager_id" in fields and role not in ASSIGN_PM_ROLES:
        raise PermissionError("Only BD Manager or Management may assign Project Managers")


def _validate_assignment(db: Session, value: int | None) -> None:
    if value is not None:
        manager = db.get(User, value)
        if manager is None or not manager.is_active or normalize_role(manager.role) not in PM_ESTIMATION_ROLES:
            raise ProjectionError("Select an active Project Manager")


def _sync_client(db: Session, row: BusinessProjection, *, actor: User, role: str) -> None:
    if row.client_id:
        client = db.get(FinanceClient, row.client_id)
        if client is None or not client.is_active:
            raise ProjectionError("Selected client was not found or is inactive")
        row.client_name = client.client_name
        row.is_existing_client = True
        row.country = client.country or row.country
        if not row.client_organization:
            row.client_organization = client.client_name
    else:
        row.is_existing_client = False
        if row.client_name:
            matches = db.scalars(select(FinanceClient.id).where(
                FinanceClient.is_active.is_(True),
                func.lower(func.trim(FinanceClient.client_name)) == row.client_name.strip().lower()
            ).limit(2)).all()
            if matches:
                raise ProjectionConflict("Existing Client Master match: select Auto Fill instead")
            # A prior visible, manually entered opportunity is also an existing
            # client. Do not create or invent a Client Master foreign key.
            previous = select(BusinessProjection.id).where(
                BusinessProjection.client_id.is_(None),
                func.lower(func.trim(BusinessProjection.client_name)) == row.client_name.strip().lower(),
            )
            if row.id is not None:
                previous = previous.where(BusinessProjection.id != row.id)
            scope = visible_pipeline_clause(actor, role)
            if scope is not None:
                previous = previous.where(scope)
            row.is_existing_client = db.scalar(previous.limit(1)) is not None


def _validate_quotation(row: BusinessProjection) -> None:
    if row.stage == "confirmed":
        raise ProjectionError("Confirm the opportunity by linking the confirmed project")
    if row.stage in QUOTATION_STAGES and not row.pm_estimation_completed_at:
        raise ProjectionError("Complete PM estimation before preparing a quotation")


def create_business_projection(db: Session, *, actor: User, role: str, payload) -> BusinessProjection:
    if not can_register(role):
        raise PermissionError("You are not authorized to register business opportunities")
    provided = payload.model_dump(exclude_unset=True)
    # Empty legacy form values do not constitute an attempted assignment or estimate.
    _validate_mutation_fields(role, {key: value for key, value in provided.items() if value is not None and value != []})
    _validate_assignment(db, payload.project_manager_id)
    if payload.stage not in STAGE_CODES:
        raise ProjectionError("Unsupported opportunity stage")
    if payload.bd_opportunity_id:
        source = db.get(BDOpportunity, payload.bd_opportunity_id)
        if source is None:
            raise ProjectionError("Selected BD opportunity was not found")
        if (normalize_role(role) == BD_EMPLOYEE_ROLE or (normalize_role(role) in PM_ESTIMATION_ROLES and not _is_privileged(normalize_role(role)))) and source.owner_user_id != actor.id:
            raise PermissionError("You cannot link another employee's BD opportunity")
        existing = db.scalar(select(BusinessProjection.id).where(
            BusinessProjection.bd_opportunity_id == payload.bd_opportunity_id
        ))
        if existing is not None:
            raise ProjectionConflict("This BD opportunity is already linked to a business projection")
    row = BusinessProjection(
        opportunity_code=next_opportunity_code(db),
        status="draft",
        created_by_id=actor.id,
        updated_by_id=actor.id,
        bd_employee_id=payload.bd_employee_id or (actor.id if normalize_role(role) == BD_EMPLOYEE_ROLE else None),
        bd_opportunity_id=payload.bd_opportunity_id,
    )
    for field in BUSINESS_EDITABLE_FIELDS:
        if field in {"bd_opportunity_id"}:
            continue
        value = getattr(payload, field)
        if field == "department_code":
            value = _validate_department(value)
        if field in {"expected_value", *COST_COMPONENT_FIELDS, "estimated_execution_cost"}:
            value = money(value)
        if field == "winning_probability":
            value = clamp_probability(value)
        setattr(row, field, value)
    if normalize_role(role) in BD_ROLES:
        for key in TECHNICAL_FIELDS - {"manpower"}:
            setattr(row, key, None)
    row.origin_role = normalize_role(role)
    if normalize_role(role) in PM_ESTIMATION_ROLES and not _is_privileged(normalize_role(role)):
        row.opportunity_source = row.opportunity_source or "PM"
    row.bd_employee_id = payload.bd_employee_id or (actor.id if normalize_role(role) == BD_EMPLOYEE_ROLE else None)
    _link_bd_defaults(db, row, include_technical=normalize_role(role) in PM_ESTIMATION_ROLES)
    _sync_client(db, row, actor=actor, role=role)
    _validate_quotation(row)
    exchange_rates.save_rate(row)
    if row.winning_probability is None:
        row.winning_probability = Decimal(str(suggested_probability(db, row.stage)))
    db.add(row)
    db.flush()
    _apply_manpower(db, row, payload.manpower)
    _apply_milestones(db, row, payload.milestones)
    db.flush()
    record_revision(
        db, row=row, actor=actor, role=role, action="created", from_status=None,
        changes={"created": {"from": None, "to": row.opportunity_code}},
    )
    return row


def _link_bd_defaults(db: Session, row: BusinessProjection, *, include_technical: bool = True) -> None:
    """Reuse an existing BD opportunity/client instead of duplicating its data."""
    if not row.bd_opportunity_id:
        return
    opportunity = db.get(BDOpportunity, row.bd_opportunity_id)
    if opportunity is None:
        raise ProjectionError("Selected BD opportunity was not found")
    row.client_id = row.client_id or opportunity.client_id
    row.client_name = row.client_name or opportunity.client_name_snapshot
    row.is_existing_client = bool(row.client_id)
    row.service_type = row.service_type or opportunity.service_type
    row.description = row.description or opportunity.requirement
    row.expected_value = money(row.expected_value if row.expected_value is not None else opportunity.expected_value)
    if include_technical:
        row.expected_start_date = row.expected_start_date or opportunity.expected_start_date
        row.expected_end_date = row.expected_end_date or opportunity.expected_delivery_date
        row.expected_delivery_date = row.expected_delivery_date or opportunity.expected_delivery_date
    row.bd_employee_id = row.bd_employee_id or opportunity.owner_user_id
    mapped_stage = BD_STAGE_MAP.get((opportunity.stage or "").strip().lower())
    if mapped_stage and mapped_stage not in QUOTATION_STAGES and row.stage == "new_opportunity":
        row.stage = mapped_stage


def update_business_projection(
    db: Session,
    *,
    actor: User,
    role: str,
    row: BusinessProjection,
    payload,
) -> BusinessProjection:
    if not can_edit_projection(actor, role, row):
        raise PermissionError("You are not authorized to change this business projection")
    before = _snapshot(row)
    provided = payload.model_dump(exclude_unset=True)
    revision_reason = provided.pop("revision_reason", None)
    _validate_mutation_fields(role, provided)
    if "project_manager_id" in provided:
        _validate_assignment(db, provided["project_manager_id"])
    if "bd_opportunity_id" in provided and provided["bd_opportunity_id"] != row.bd_opportunity_id:
        raise ProjectionError("The original linked BD opportunity cannot be changed after registration")
    currency_changed = "currency" in provided and provided["currency"] != row.currency
    if currency_changed:
        if provided["currency"] is None:
            raise ProjectionError("Currency is required")
        if any(getattr(row, field) is not None for field in ("estimated_execution_cost", *COST_COMPONENT_FIELDS)) or row.milestones:
            raise ProjectionError("Currency cannot change while costs or billing milestones exist; clear them first to prevent reinterpreting amounts")
    if "stage" in provided and provided["stage"] not in STAGE_CODES:
        raise ProjectionError("Unsupported opportunity stage")
    for field, value in provided.items():
        if field == "department_code":
            value = _validate_department(value)
        if field in {"expected_value", "estimated_execution_cost", *COST_COMPONENT_FIELDS}:
            value = money(value)
        if field == "winning_probability":
            new_probability = clamp_probability(value)
            if new_probability is not None and to_decimal(row.winning_probability) != new_probability:
                row.probability_overridden = True
                row.probability_updated_at = utc_now()
            value = new_probability
        setattr(row, field, value)
    if {"client_id", "client_name", "is_existing_client"} & provided.keys():
        _sync_client(db, row, actor=actor, role=role)
    if TECHNICAL_FIELDS & provided.keys() and row.pm_estimation_completed_at:
        row.pm_estimation_completed_at = None
        row.status = "pm_estimation"
    if "stage" in provided and provided["stage"] != before.get("stage"):
        _validate_quotation(row)
    if {"expected_value", "currency"} & provided.keys():
        if currency_changed:
            row.fx_rate_to_inr = None
            row.fx_updated_at = None
        exchange_rates.save_rate(row)
    if row.expected_start_date and row.expected_end_date and row.expected_end_date < row.expected_start_date:
        raise ProjectionError("Expected end date cannot be before the expected start date")
    if row.expected_start_date and row.expected_delivery_date and row.expected_delivery_date < row.expected_start_date:
        raise ProjectionError("Expected delivery date cannot be before the expected start date")
    if payload.winning_probability is None and "stage" in provided:
        if not row.probability_overridden:
            row.winning_probability = Decimal(str(suggested_probability(db, row.stage)))
    row.updated_by_id = actor.id
    row.updated_at = utc_now()
    after = _snapshot(row)
    changes = _changed_fields(before, after)
    if not changes:
        return row
    row.revision_number = int(row.revision_number or 1) + 1
    db.flush()
    record_revision(
        db, row=row, actor=actor, role=role, action="updated",
        comments=revision_reason, changes=changes,
    )
    return row


def replace_manpower(db: Session, *, actor: User, role: str, row: BusinessProjection, items) -> None:
    if normalize_role(role) not in PM_ESTIMATION_ROLES or not can_edit_projection(actor, role, row):
        raise PermissionError("Only PM or Management may change manpower estimates")
    before = _snapshot(row)
    if row.pm_estimation_completed_at:
        row.pm_estimation_completed_at = None
        row.status = "pm_estimation"
    _apply_manpower(db, row, items)
    row.updated_by_id = actor.id
    row.updated_at = utc_now()
    row.revision_number = int(row.revision_number or 1) + 1
    db.flush()
    record_revision(
        db, row=row, actor=actor, role=role, action="manpower_updated",
        changes=_changed_fields(before, _snapshot(row)),
    )


def replace_milestones(db: Session, *, actor: User, role: str, row: BusinessProjection, items) -> None:
    if not can_edit_projection(actor, role, row):
        raise PermissionError("You are not authorized to change billing milestones")
    before = _snapshot(row)
    _apply_milestones(db, row, items)
    row.updated_by_id = actor.id
    row.updated_at = utc_now()
    row.revision_number = int(row.revision_number or 1) + 1
    db.flush()
    record_revision(
        db, row=row, actor=actor, role=role, action="milestones_updated",
        changes=_changed_fields(before, _snapshot(row)),
    )


# ---------------------------------------------------------------------------
# Review workflow
# ---------------------------------------------------------------------------

def apply_workflow_action(
    db: Session,
    *,
    actor: User,
    role: str,
    row: BusinessProjection,
    action: str,
    comments: str | None = None,
) -> BusinessProjection:
    if action not in WORKFLOW_TRANSITIONS:
        raise ProjectionError("Unsupported workflow action")
    allowed_from, target = WORKFLOW_TRANSITIONS[action]
    if row.status == "confirmed":
        raise ProjectionError("A confirmed projection cannot be changed")
    if row.status not in allowed_from:
        raise ProjectionError(
            f"Action '{action}' is not valid while the projection is '{row.status}'"
        )
    if not can_review_projection(actor, role, row, action):
        raise PermissionError("You are not authorized to perform this review action")
    if action == "pm_estimation_complete":
        if not (row.expected_start_date and row.expected_end_date and row.expected_delivery_date):
            raise ProjectionError("Enter start, end and delivery dates before completing PM estimation")
        if execution_cost(row)[0] is None:
            raise ProjectionError("Enter an execution cost before completing PM estimation")
        if row.manpower_cost and row.manpower_cost > 0 and not row.manpower_rows:
            raise ProjectionError("Enter manpower requirements for the estimated manpower cost")
        row.pm_estimation_completed_at = utc_now()
    previous = row.status
    row.status = target
    row.reviewed_by_id = actor.id
    row.updated_by_id = actor.id
    row.updated_at = utc_now()
    if comments:
        row.review_comments = comments
    if action == "submit":
        row.submitted_at = utc_now()
    if action == "management_approve":
        row.approved_by_id = actor.id
        row.approved_at = utc_now()
    if action in {"mark_lost", "mark_cancelled"}:
        row.winning_probability = Decimal("0.00")
    row.revision_number = int(row.revision_number or 1) + 1
    db.flush()
    record_revision(
        db, row=row, actor=actor, role=role, action=action,
        from_status=previous, comments=comments,
    )
    _notify_workflow(db, row=row, actor=actor, action=action, comments=comments)
    return row


def _notify_workflow(db: Session, *, row: BusinessProjection, actor: User, action: str, comments: str | None) -> None:
    settings = get_config(db)["notification_settings"]
    title = f"Business projection {row.opportunity_code}"
    message = f"{row.name} ({STAGE_LABELS.get(row.stage, row.stage)}) — action: {action}."
    if comments:
        message += f" Comments: {comments}"
    recipients: dict[str, Any] = {}
    if action == "submit" and settings.get("submitted", True):
        recipients = {"title": f"{title} submitted for review", "roles": [BD_ROLE, MANAGEMENT_ROLE],
                      "event": "projection.submitted", "dedupe": f"prj-submit-{row.id}-{row.revision_number}"}
    elif action == "request_correction" and settings.get("correction_requested", True):
        targets = [row.created_by_id, row.bd_employee_id, row.project_manager_id]
        recipients = {"title": f"{title} needs correction", "users": [i for i in targets if i],
                      "event": "projection.correction_requested",
                      "dedupe": f"prj-correction-{row.id}-{row.revision_number}", "action_required": True}
    elif action == "management_approve" and settings.get("approved", True):
        recipients = {"title": f"{title} approved", "users": [i for i in (row.created_by_id, row.bd_employee_id, row.project_manager_id) if i],
                      "event": "projection.approved", "dedupe": f"prj-approved-{row.id}-{row.revision_number}"}
    if not recipients:
        return
    try:
        create_global_notification(
            db,
            event_type=recipients["event"],
            title=recipients["title"],
            message=message,
            category="approval" if recipients.get("action_required") else "system",
            target_url=f"/projections?opportunity={row.id}",
            recipient_user_ids=recipients.get("users"),
            recipient_roles=recipients.get("roles"),
            dedupe_key=recipients["dedupe"],
            requires_action=bool(recipients.get("action_required")),
        )
    except Exception:  # notifications must never break the business action
        db.rollback()


# ---------------------------------------------------------------------------
# Confirmed project linkage (transactional, idempotent)
# ---------------------------------------------------------------------------

def link_confirmed_project(
    db: Session,
    *,
    actor: User,
    role: str,
    row: BusinessProjection,
    project_id: int,
    comments: str | None = None,
) -> BusinessProjection:
    if normalize_role(role) not in {
        BD_ROLE, MANAGEMENT_ROLE, ADMIN_ROLE, SOFTWARE_TEAM_ROLE, FINANCE_ROLE
    }:
        raise PermissionError("You are not authorized to link a confirmed project")
    project = db.get(FinanceProject, project_id)
    if project is None:
        raise ProjectionError("Selected project was not found")
    if row.linked_project_id is not None:
        if int(row.linked_project_id) == int(project_id):
            return row  # idempotent: a repeated work-order confirmation changes nothing
        raise ProjectionConflict("This projection is already linked to a different project")
    duplicate = db.scalar(select(BusinessProjection.id).where(
        BusinessProjection.linked_project_id == project_id,
        BusinessProjection.id != row.id,
    ))
    if duplicate is not None:
        raise ProjectionConflict("Another business projection is already linked to this project")
    if row.status in {"lost", "cancelled"}:
        raise ProjectionError("A lost or cancelled opportunity cannot be linked to a project")
    previous = row.status
    exchange_rates.save_rate(row, lock=True)
    row.linked_project_id = project.id
    row.status = "confirmed"
    row.stage = "confirmed"
    row.confirmed_at = utc_now()
    row.reviewed_by_id = actor.id
    row.updated_by_id = actor.id
    row.updated_at = utc_now()
    row.winning_probability = Decimal("100.00")
    row.revision_number = int(row.revision_number or 1) + 1
    db.flush()
    record_revision(
        db, row=row, actor=actor, role=role, action="linked_project",
        from_status=previous, comments=comments,
        changes={"linked_project_id": {"from": None, "to": project.id}},
    )
    # Preserve the existing BD record and mark it confirmed; never duplicate it.
    if row.bd_opportunity_id:
        opportunity = db.get(BDOpportunity, row.bd_opportunity_id)
        if opportunity is not None and opportunity.linked_project_id is None:
            opportunity.linked_project_id = project.id
            opportunity.linked_at = utc_now()
            opportunity.stage = "project_linked"
            db.flush()
    return row


# ---------------------------------------------------------------------------
# Confirmed-project execution forecast
# ---------------------------------------------------------------------------

def forecast_versions(db: Session, project_id: int) -> list[ProjectForecastVersion]:
    return list(db.scalars(select(ProjectForecastVersion).where(
        ProjectForecastVersion.project_id == project_id
    ).order_by(ProjectForecastVersion.version.asc())).all())


def baseline_forecast(db: Session, project_id: int) -> ProjectForecastVersion | None:
    return db.scalars(select(ProjectForecastVersion).where(
        ProjectForecastVersion.project_id == project_id
    ).order_by(ProjectForecastVersion.version.asc()).limit(1)).first()


def latest_forecast(db: Session, project_id: int) -> ProjectForecastVersion | None:
    return db.scalars(select(ProjectForecastVersion).where(
        ProjectForecastVersion.project_id == project_id
    ).order_by(ProjectForecastVersion.version.desc()).limit(1)).first()


def forecast_payload(row: ProjectForecastVersion | None) -> dict[str, Any] | None:
    if row is None:
        return None
    return {
        "id": row.id,
        "project_id": row.project_id,
        "version": int(row.version or 1),
        "is_baseline": bool(row.is_baseline),
        "planned_duration_days": row.planned_duration_days,
        "planned_production_hours": _number(row.planned_production_hours),
        "planned_qc_hours": _number(row.planned_qc_hours),
        "planned_qa_hours": _number(row.planned_qa_hours),
        "planned_rework_hours": _number(row.planned_rework_hours),
        "planned_delivery_date": _iso(row.planned_delivery_date),
        "planned_manpower_count": row.planned_manpower_count,
        "planned_quantity": _number(row.planned_quantity),
        "planned_execution_cost": _number(row.planned_execution_cost),
        "planned_revenue": _number(row.planned_revenue),
        "planned_profit": _number(row.planned_profit),
        "planned_profit_margin": _number(row.planned_profit_margin),
        "currency": row.currency,
        "revision_reason": row.revision_reason,
        "created_by_id": row.created_by_id,
        "created_at": _iso(row.created_at),
    }


def save_project_forecast(
    db: Session,
    *,
    actor: User,
    role: str,
    project_id: int,
    payload,
) -> tuple[ProjectForecastVersion, bool]:
    """Create the original baseline or append the next immutable revision."""
    project = db.get(FinanceProject, project_id)
    if project is None:
        raise ProjectionError("Project not found")
    normalized = normalize_role(role)
    profile = project.master_profile
    is_pm = profile is not None and profile.project_manager_id == actor.id
    if normalized not in {MANAGEMENT_ROLE, ADMIN_ROLE, SOFTWARE_TEAM_ROLE, FINANCE_ROLE} and not is_pm:
        raise PermissionError("Only the assigned Project Manager can change this project forecast")
    revenue = money(payload.planned_revenue)
    cost = money(payload.planned_execution_cost)
    profit = None
    margin = None
    if revenue is not None and cost is not None:
        profit = money(revenue - cost)
        if revenue != 0:
            margin = percent(profit / revenue * Decimal("100"))
    previous = latest_forecast(db, project_id)
    values = {
        "planned_duration_days": payload.planned_duration_days,
        "planned_production_hours": to_decimal(payload.planned_production_hours),
        "planned_qc_hours": to_decimal(payload.planned_qc_hours),
        "planned_qa_hours": to_decimal(payload.planned_qa_hours),
        "planned_rework_hours": to_decimal(payload.planned_rework_hours),
        "planned_delivery_date": payload.planned_delivery_date,
        "planned_manpower_count": payload.planned_manpower_count,
        "planned_quantity": to_decimal(payload.planned_quantity),
        "planned_execution_cost": cost,
        "planned_revenue": revenue,
        "planned_profit": profit,
        "planned_profit_margin": margin,
        "currency": payload.currency,
    }
    if previous is not None:
        unchanged = all(
            (to_decimal(getattr(previous, key)) if isinstance(getattr(previous, key), (int, Decimal)) else getattr(previous, key))
            == (to_decimal(value) if isinstance(value, (int, Decimal)) else value)
            for key, value in values.items()
        )
        if unchanged:
            return previous, False
    row = ProjectForecastVersion(
        project_id=project_id,
        version=(int(previous.version) + 1) if previous is not None else 1,
        is_baseline=previous is None,
        revision_reason=payload.revision_reason if previous is not None else None,
        created_by_id=actor.id,
        **values,
    )
    db.add(row)
    db.flush()
    db.add(ProjectionRevision(
        entity_type="project",
        entity_id=project_id,
        revision_number=row.version,
        action="baseline_created" if row.is_baseline else "forecast_revised",
        from_status=None,
        to_status=None,
        comments=payload.revision_reason,
        snapshot_json=json.dumps(forecast_payload(row), default=str),
        actor_id=actor.id,
        actor_role=normalized,
    ))
    db.flush()
    return row, True
