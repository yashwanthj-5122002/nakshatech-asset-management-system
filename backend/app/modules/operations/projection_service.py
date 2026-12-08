"""Project Projections & Productivity Reporting — business logic.

Reuses the existing project, team, file and timed-session records. Nothing here
re-registers projects, allocates employees, tracks attendance or starts a new
timer: projections are estimates on top of the existing workflow and reportable
hours are derived from the existing ``WorkPackageItemActivity`` /
``OrthoWorkSession`` timestamps plus any authorised correction rows.

Key rules implemented here (see docs/PROJECT_PROJECTIONS_IMPLEMENTATION.md):

* Multi-day hours are the SUM of valid session durations — never a continuous
  difference between the first start and the final completion timestamp.
* Rework hours roll up into Production; Rework is not a report role.
* Team Lead hours are excluded from reportable productivity (but kept in total
  actual effort and never deleted).
* File reassignment: only the FINAL assignee's hours count for that file+role.
* An employee selected in several roles is counted once in capacity.
* Missing scheduling inputs produce ``expected_completion_date = None`` with a
  reason — completion dates are never fabricated.
"""

from __future__ import annotations

import json
import math
from collections import defaultdict
from datetime import date, datetime, timedelta
from typing import Any, Iterable

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.departments import TECHNICAL_PM_ROLES
from app.core.roles import ADMIN_ROLE, MANAGEMENT_ROLE, role_is_allowed
from app.models.entities import User, utc_now
from app.modules.finance.models import FinanceProject
from app.modules.hrms.models import HRHoliday, HRLeavePolicy, LeaveRequest
from app.modules.hrms.policy import active_policy
from app.modules.operations.models import (
    OrthoProjectMember,
    OrthoProjectProfile,
    OrthoWorkPackage,
    OrthoWorkSession,
    ProjectWorkflow,
    WorkPackageItem,
    WorkPackageItemActivity,
)
from app.modules.operations.projection_models import (
    CORRECTION_SOURCE_ITEM,
    CORRECTION_SOURCE_SESSION,
    PROJECTION_MODE_ROLE_WISE,
    PROJECTION_MODE_TOTAL,
    ProjectProjection,
    WorkingHourCorrection,
)
from app.modules.operations.schemas import ProjectProjectionInput, WorkingHourCorrectionInput

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

REPORT_ROLES: tuple[str, ...] = ("production", "qc", "qa")
STAGE_TO_ROLE: dict[str, str] = {
    "production": "production",
    "qc": "qc",
    "qa": "qa",
    "delivery": "delivery",
    "rework": "production",
}
SESSION_TYPE_TO_ROLE: dict[str, str] = {
    "production": "production",
    "qc": "qc",
    "qa": "qa",
    "rework": "production",
    "delivery": "delivery",
}
MAX_RECORD_SECONDS = 30 * 24 * 3600          # a single valid record cannot exceed 30 days
MAX_CORRECTABLE_HOURS = 24 * 30              # corrections capped at 720 h
FORECAST_HORIZON_DAYS = 365 * 3              # refuse to fabricate beyond a 3-year horizon
DEFAULT_WEEKDAYS: set[int] = {0, 1, 2, 3, 4}
NOT_PROVIDED = "Not Provided"


class ProjectionAccessError(PermissionError):
    """Raised when the caller may not perform the projection action."""


# ---------------------------------------------------------------------------
# Access control
# ---------------------------------------------------------------------------

def is_project_pm(db: Session, actor: User, project_id: int) -> bool:
    project = db.get(FinanceProject, project_id)
    if project is None:
        return False
    profile = project.master_profile
    return bool(profile is not None and profile.project_manager_id == actor.id)


def can_manage_projection(db: Session, actor: User, role: str, project_id: int) -> bool:
    """Project Managers only (same rule as team selection / work allocation)."""
    return (role or "").strip().lower() in TECHNICAL_PM_ROLES and is_project_pm(db, actor, project_id)


def _is_privileged(role: str) -> bool:
    return role_is_allowed(role or "", {ADMIN_ROLE, MANAGEMENT_ROLE})


def is_project_participant(db: Session, actor: User, project_id: int) -> bool:
    """Active team member (Team Lead / Production / QC / QA) or package assignee."""
    member = db.scalar(select(OrthoProjectMember.id).where(
        OrthoProjectMember.project_id == project_id,
        OrthoProjectMember.user_id == actor.id,
        OrthoProjectMember.is_active.is_(True),
    ).limit(1))
    if member is not None:
        return True
    assigned = db.scalar(select(OrthoWorkPackage.id).where(
        OrthoWorkPackage.project_id == project_id,
        OrthoWorkPackage.team_leader_user_id == actor.id,
    ).limit(1))
    if assigned is not None:
        return True
    return db.scalar(select(WorkPackageItem.id).where(
        WorkPackageItem.project_id == project_id,
        (WorkPackageItem.production_user_id == actor.id)
        | (WorkPackageItem.qc_user_id == actor.id)
        | (WorkPackageItem.qa_user_id == actor.id),
    ).limit(1)) is not None


def can_view_projection(db: Session, actor: User, role: str, project_id: int) -> bool:
    if can_manage_projection(db, actor, role, project_id) or _is_privileged(role):
        return True
    return is_project_participant(db, actor, project_id)


def can_review_hours(db: Session, actor: User, role: str, project_id: int) -> bool:
    """Correction + monitoring of actual hours: PM of the project (or admin/management)."""
    if _is_privileged(role):
        return True
    return can_manage_projection(db, actor, role, project_id)


def can_download_report(db: Session, actor: User, role: str, project_id: int) -> bool:
    if _is_privileged(role):
        return True
    return can_manage_projection(db, actor, role, project_id)


# ---------------------------------------------------------------------------
# Project basics
# ---------------------------------------------------------------------------

def _workflow(db: Session, project_id: int) -> ProjectWorkflow | None:
    return db.get(ProjectWorkflow, project_id)


def project_start_date(db: Session, project_id: int) -> date | None:
    project = db.get(FinanceProject, project_id)
    if project is not None and project.start_date is not None:
        return project.start_date
    workflow = _workflow(db, project_id)
    if workflow is not None:
        for stamp in (workflow.team_assigned_at, workflow.pm_assigned_at, workflow.approved_at):
            if stamp is not None:
                return stamp.date()
    return None


def team_snapshot(db: Session, project_id: int, override: dict[str, set[int]] | None = None) -> dict[str, Any]:
    """Capacity snapshot; ``override`` supplies the just-submitted team during Save & Notify."""
    roles: dict[str, set[int]] = {}
    if override is not None:
        roles = {k: set(v) for k, v in override.items()}
    else:
        rows = db.scalars(select(OrthoProjectMember).where(
            OrthoProjectMember.project_id == project_id,
            OrthoProjectMember.is_active.is_(True),
        )).all()
        for row in rows:
            roles.setdefault(row.member_role, set()).add(row.user_id)
    production = sorted(roles.get("production", set()))
    qc = sorted(roles.get("qc", set()))
    qa = sorted(roles.get("qa", set()))
    team_leader = sorted(roles.get("team_leader", set()))
    # An employee selected for two roles is ONE person for capacity purposes.
    unique_employees = sorted(set(production) | set(qc) | set(qa) | set(team_leader))
    return {
        "team_leader_user_ids": team_leader,
        "production_user_ids": production,
        "qc_user_ids": qc,
        "qa_user_ids": qa,
        "production_count": len(production),
        "qc_count": len(qc),
        "qa_count": len(qa),
        "unique_employee_count": len(set(production) | set(qc) | set(qa)),
        "unique_employee_ids": sorted(set(production) | set(qc) | set(qa)),
    }


# ---------------------------------------------------------------------------
# HR working calendar (weekdays + verified holidays + approved leave)
# ---------------------------------------------------------------------------

def _working_weekdays(db: Session, start: date) -> set[int]:
    policy: HRLeavePolicy | None = active_policy(db, start.year)
    raw = (getattr(policy, "working_weekdays", None) or "") if policy else ""
    try:
        parsed = {int(part) for part in str(raw).split(",") if part.strip() != ""}
    except (TypeError, ValueError):
        parsed = set()
    return parsed or set(DEFAULT_WEEKDAYS)


def _holiday_dates(db: Session, start: date, end: date) -> set[date]:
    rows = db.scalars(select(HRHoliday.holiday_date).where(
        HRHoliday.hr_verified.is_(True),
        HRHoliday.holiday_date >= start,
        HRHoliday.holiday_date <= end,
    )).all()
    return {row for row in rows}


def _approved_leaves(db: Session, user_ids: Iterable[int], start: date, end: date) -> dict[date, dict[int, float]]:
    """date -> {user_id: fraction of the day unavailable} for APPROVED leave only."""
    ids = list(user_ids)
    if not ids or end < start:
        return {}
    rows = db.scalars(select(LeaveRequest).where(
        LeaveRequest.user_id.in_(ids),
        LeaveRequest.status == "approved",
        LeaveRequest.from_date <= end,
        LeaveRequest.to_date >= start,
    )).all()
    out: dict[date, dict[int, float]] = defaultdict(dict)
    for row in rows:
        fraction = 0.5 if row.duration == "half_day" else 1.0
        day = max(row.from_date, start)
        while day <= min(row.to_date, end):
            current = out[day].get(row.user_id, 0.0)
            out[day][row.user_id] = max(current, fraction)
            day += timedelta(days=1)
    return out


class _Calendar:
    """Working-day + per-employee availability over a bounded horizon."""

    def __init__(self, db: Session, start: date, horizon_days: int, user_ids: Iterable[int]):
        self.start = start
        self.end = start + timedelta(days=horizon_days)
        self.weekdays = _working_weekdays(db, start)
        self.holidays = _holiday_dates(db, start, self.end)
        self.leaves = _approved_leaves(db, user_ids, start, self.end)

    def is_working_day(self, day: date) -> bool:
        return day.weekday() in self.weekdays and day not in self.holidays

    def available_fraction(self, day: date, user_id: int) -> float:
        if not self.is_working_day(day):
            return 0.0
        return 1.0 - self.leaves.get(day, {}).get(user_id, 0.0)

    def role_hours(self, day: date, member_ids: list[int], daily_hours: float) -> float:
        return sum(self.available_fraction(day, uid) for uid in member_ids) * daily_hours

    def unique_hours(self, day: date, member_ids: list[int], daily_hours: float) -> float:
        # member_ids must already be de-duplicated across roles.
        return self.role_hours(day, member_ids, daily_hours)


# ---------------------------------------------------------------------------
# Forecast (expected completion date)
# ---------------------------------------------------------------------------

def _work_units(db: Session, project_id: int) -> list[dict[str, Any]]:
    """Existing project files (Excel / Area-Code items); legacy areas act as one unit each."""
    items = db.scalars(select(WorkPackageItem).where(
        WorkPackageItem.project_id == project_id,
        WorkPackageItem.is_active.is_(True),
    ).order_by(WorkPackageItem.id.asc())).all()
    if items:
        return [{"key": f"item:{item.id}", "label": item.item_name or item.item_number} for item in items]
    packages = db.scalars(select(OrthoWorkPackage).where(
        OrthoWorkPackage.project_id == project_id,
    ).order_by(OrthoWorkPackage.id.asc())).all()
    return [{"key": f"pkg:{pkg.id}", "label": pkg.package_code} for pkg in packages]


def compute_forecast(
    db: Session,
    *,
    project_id: int,
    mode: str,
    production_hours: float | None,
    qc_hours: float | None,
    qa_hours: float | None,
    total_hours: float,
    daily_hours: float,
    capacity: dict[str, Any],
    start: date | None,
) -> dict[str, Any]:
    """Approximate expected completion date. Never fabricates a date.

    Returns dict with ``expected_completion_date``, ``working_days``,
    ``basis`` ('file_simulation' | 'capacity_approximation'), ``notes`` (list)
    and ``available`` (bool).
    """
    result: dict[str, Any] = {
        "expected_completion_date": None,
        "working_days": None,
        "basis": None,
        "notes": [],
        "available": False,
    }
    start = start or date.today()
    production_ids = list(capacity.get("production_user_ids") or [])
    qc_ids = list(capacity.get("qc_user_ids") or [])
    qa_ids = list(capacity.get("qa_user_ids") or [])
    unique_ids = list(capacity.get("unique_employee_ids") or [])

    if daily_hours <= 0:
        result["notes"].append("Available daily working hours per employee are missing.")
        return result
    if not unique_ids:
        result["notes"].append("No Production / QC / QA employees are selected for this project.")
        return result

    calendar = _Calendar(db, start, FORECAST_HORIZON_DAYS, unique_ids)

    if mode == PROJECTION_MODE_TOTAL:
        # Clearly identified approximate capacity-based calculation: without
        # stage-wise workload proportions the total is spread over the whole
        # de-duplicated team capacity (one employee in two roles counts once).
        daily_capacity = len(unique_ids) * daily_hours
        if daily_capacity <= 0:
            result["notes"].append("Team capacity could not be determined.")
            return result
        working_days = max(1, math.ceil(float(total_hours) / daily_capacity))
        result.update(
            basis="capacity_approximation",
            notes=[
                "Approximate capacity-based estimate: stage-wise workload proportions "
                "are not available for this project, so the total hours are spread "
                "across the selected team's daily capacity."
            ],
        )
        day, counted = start, 0
        while counted < working_days and (day - start).days <= FORECAST_HORIZON_DAYS:
            if calendar.is_working_day(day):
                counted += 1
                if counted == working_days:
                    break
            day += timedelta(days=1)
        if (day - start).days > FORECAST_HORIZON_DAYS:
            result["notes"].append("Forecast exceeds the supported horizon; no date estimated.")
            return result
        result.update(expected_completion_date=day, working_days=working_days, available=True)
        return result

    # Role-wise: distribute estimated hours across the existing project files and
    # simulate Production -> QC -> QA dependencies per file with parallel files.
    units = _work_units(db, project_id)
    if not units:
        result["notes"].append(
            "No project files or Area / Code allocations exist yet; a role-wise "
            "schedule cannot be estimated."
        )
        return result
    p_hours = float(production_hours or 0.0)
    q_hours = float(qc_hours or 0.0)
    a_hours = float(qa_hours or 0.0)
    if p_hours <= 0 and q_hours <= 0 and a_hours <= 0:
        result["notes"].append("No role-wise hours were provided.")
        return result

    count = len(units)
    state = [
        {"stage": 0, "remaining": p_hours / count, "p": p_hours / count, "q": q_hours / count, "a": a_hours / count}
        for _ in range(count)
    ]
    role_members = [production_ids, qc_ids, qa_ids]
    day = start
    working_days_used = 0
    guard = 0
    while guard <= FORECAST_HORIZON_DAYS:
        guard += 1
        if not calendar.is_working_day(day):
            day += timedelta(days=1)
            continue
        working_days_used += 1
        # De-duplicated budget: an employee in two roles cannot contribute twice.
        budget = calendar.unique_hours(day, unique_ids, daily_hours)
        for stage_idx in (0, 1, 2):
            if budget <= 0:
                break
            members = role_members[stage_idx]
            if not members:
                continue
            capacity_left = min(calendar.role_hours(day, members, daily_hours), budget)
            if capacity_left <= 0:
                continue
            for unit in state:
                if capacity_left <= 0:
                    break
                if unit["stage"] != stage_idx:
                    continue
                take = min(unit["remaining"], capacity_left)
                unit["remaining"] -= take
                capacity_left -= take
                budget -= take
            # Advance files whose current stage is finished (parallel across files).
            for unit in state:
                if unit["stage"] == stage_idx and unit["remaining"] <= 1e-9:
                    unit["stage"] = stage_idx + 1
                    if unit["stage"] < 3:
                        unit["remaining"] = unit["p"] if unit["stage"] == 1 else unit["q"]
        if all(unit["stage"] >= 3 for unit in state):
            result.update(
                expected_completion_date=day,
                working_days=working_days_used,
                basis="file_simulation",
                available=True,
                notes=[
                    "File-wise simulation: estimated hours are distributed across "
                    "existing project files and scheduled Production → QC → QA with "
                    "parallel file processing. Approximate estimate, not a delivery deadline."
                ],
            )
            return result
        day += timedelta(days=1)

    result["notes"].append("Forecast exceeds the supported horizon; no date estimated.")
    return result


# ---------------------------------------------------------------------------
# Projection persistence (append-only versions)
# ---------------------------------------------------------------------------

def _projection_values(payload: ProjectProjectionInput) -> tuple[float, float | None, float | None, float | None, float]:
    if payload.estimation_mode == PROJECTION_MODE_TOTAL:
        total = float(payload.estimated_total_hours or 0.0)
        return total, None, None, None, total
    p = float(payload.production_hours or 0.0)
    q = float(payload.qc_hours or 0.0)
    a = float(payload.qa_hours or 0.0)
    return p + q + a, p, q, a, p + q + a


def latest_projection(db: Session, project_id: int) -> ProjectProjection | None:
    return db.scalars(select(ProjectProjection).where(
        ProjectProjection.project_id == project_id,
    ).order_by(ProjectProjection.version.desc()).limit(1)).first()


def original_projection(db: Session, project_id: int) -> ProjectProjection | None:
    return db.scalars(select(ProjectProjection).where(
        ProjectProjection.project_id == project_id,
    ).order_by(ProjectProjection.version.asc()).limit(1)).first()


def projection_history(db: Session, project_id: int) -> list[ProjectProjection]:
    return list(db.scalars(select(ProjectProjection).where(
        ProjectProjection.project_id == project_id,
    ).order_by(ProjectProjection.version.asc())).all())


def _same_projection(row: ProjectProjection, payload: ProjectProjectionInput, daily_hours: float) -> bool:
    total, p, q, a, _ = _projection_values(payload)
    if row.estimation_mode != payload.estimation_mode:
        return False
    if abs(float(row.daily_working_hours) - daily_hours) > 1e-9:
        return False
    if abs(float(row.estimated_total_hours) - total) > 1e-9:
        return False
    if payload.estimation_mode == PROJECTION_MODE_ROLE_WISE:
        for actual, expected in ((row.production_hours, p), (row.qc_hours, q), (row.qa_hours, a)):
            if actual is None or abs(float(actual) - expected) > 1e-9:
                return False
    return True


def save_projection(
    db: Session,
    *,
    actor: User,
    project_id: int,
    payload: ProjectProjectionInput,
    team_override: dict[str, set[int]] | None = None,
    source: str = "team_setup",
) -> dict[str, Any]:
    """Create the original projection (v1) or a new revision.

    Repeated Save & Notify Team requests with unchanged values never create a
    duplicate projection row. All writes are flush-only: the caller owns the
    transaction so team assignment + projection persist atomically.
    """
    previous = latest_projection(db, project_id)
    if previous is not None and _same_projection(previous, payload, float(payload.daily_working_hours)):
        return {"created": False, "version": int(previous.version), "projection": previous}

    capacity = team_snapshot(db, project_id, override=team_override)
    total, p, q, a, _ = _projection_values(payload)
    forecast = compute_forecast(
        db,
        project_id=project_id,
        mode=payload.estimation_mode,
        production_hours=p,
        qc_hours=q,
        qa_hours=a,
        total_hours=total,
        daily_hours=float(payload.daily_working_hours),
        capacity=capacity,
        start=project_start_date(db, project_id),
    )
    now = utc_now()
    row = ProjectProjection(
        project_id=project_id,
        version=(int(previous.version) + 1) if previous is not None else 1,
        is_original=previous is None,
        estimation_mode=payload.estimation_mode,
        estimated_total_hours=total,
        production_hours=p,
        qc_hours=q,
        qa_hours=a,
        daily_working_hours=float(payload.daily_working_hours),
        team_capacity_json=json.dumps(capacity, default=str),
        expected_completion_date=forecast["expected_completion_date"],
        approximate_working_days=forecast["working_days"],
        forecast_basis=forecast["basis"],
        forecast_notes="; ".join(forecast["notes"]) or None,
        previous_estimated_hours=float(previous.estimated_total_hours) if previous is not None else None,
        previous_expected_completion_date=previous.expected_completion_date if previous is not None else None,
        revision_reason=(payload.revision_reason or None) if previous is not None else None,
        source=source,
        created_by_id=actor.id,
        modified_by_id=actor.id if previous is not None else None,
        modified_at=now if previous is not None else None,
    )
    db.add(row)
    db.flush()
    return {"created": True, "version": int(row.version), "projection": row}


def projection_payload(row: ProjectProjection | None) -> dict[str, Any] | None:
    if row is None:
        return None
    capacity = {}
    try:
        capacity = json.loads(row.team_capacity_json) if row.team_capacity_json else {}
    except (TypeError, ValueError):
        capacity = {}
    return {
        "version": int(row.version),
        "is_original": bool(row.is_original),
        "estimation_mode": row.estimation_mode,
        "estimated_total_hours": float(row.estimated_total_hours),
        "production_hours": float(row.production_hours) if row.production_hours is not None else None,
        "qc_hours": float(row.qc_hours) if row.qc_hours is not None else None,
        "qa_hours": float(row.qa_hours) if row.qa_hours is not None else None,
        "daily_working_hours": float(row.daily_working_hours),
        "team_capacity": capacity,
        "expected_completion_date": row.expected_completion_date.isoformat() if row.expected_completion_date else None,
        "approximate_working_days": row.approximate_working_days,
        "forecast_basis": row.forecast_basis,
        "forecast_notes": row.forecast_notes,
        "previous_estimated_hours": float(row.previous_estimated_hours) if row.previous_estimated_hours is not None else None,
        "previous_expected_completion_date": (
            row.previous_expected_completion_date.isoformat() if row.previous_expected_completion_date else None
        ),
        "revision_reason": row.revision_reason,
        "source": row.source,
        "created_by_id": int(row.created_by_id),
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "modified_by_id": int(row.modified_by_id) if row.modified_by_id is not None else None,
        "modified_at": row.modified_at.isoformat() if row.modified_at else None,
    }


# ---------------------------------------------------------------------------
# Actual working hours (existing sessions + corrections)
# ---------------------------------------------------------------------------

def _latest_corrections(db: Session, project_id: int) -> dict[tuple[str, int], WorkingHourCorrection]:
    rows = db.scalars(select(WorkingHourCorrection).where(
        WorkingHourCorrection.project_id == project_id,
    ).order_by(WorkingHourCorrection.id.asc())).all()
    latest: dict[tuple[str, int], WorkingHourCorrection] = {}
    for row in rows:  # ascending id => last write wins
        latest[(row.source, int(row.record_id))] = row
    return latest


def _valid_duration(started: datetime | None, ended: datetime | None, raw_seconds: int | None) -> tuple[int | None, str | None]:
    """Validate one recorded session. Returns (seconds, error_reason)."""
    if started is None or ended is None:
        return None, "missing_timestamps"
    if ended <= started:
        return None, "invalid_timestamps"
    seconds = int(raw_seconds) if raw_seconds else int((ended - started).total_seconds())
    if seconds <= 0:
        return None, "non_positive_duration"
    if seconds > MAX_RECORD_SECONDS:
        return None, "duration_out_of_range"
    return seconds, None


def _final_assignee(item: WorkPackageItem | None, package: OrthoWorkPackage, role: str) -> int | None:
    """Final assigned employee for this file + role (reassignment-safe)."""
    field = f"{role}_user_id"
    if item is not None:
        value = getattr(item, field, None)
        if value is not None:
            return int(value)
    return int(getattr(package, field)) if getattr(package, field) is not None else None


def collect_work_records(db: Session, project_id: int) -> dict[str, Any]:
    """All recorded work with effective (corrected) durations and reportability flags."""
    packages = {p.id: p for p in db.scalars(select(OrthoWorkPackage).where(
        OrthoWorkPackage.project_id == project_id)).all()}
    items = {i.id: i for i in db.scalars(select(WorkPackageItem).where(
        WorkPackageItem.project_id == project_id)).all()}
    corrections = _latest_corrections(db, project_id)

    team_lead_ids: set[int] = set(db.scalars(select(OrthoProjectMember.user_id).where(
        OrthoProjectMember.project_id == project_id,
        OrthoProjectMember.member_role == "team_leader",
        OrthoProjectMember.is_active.is_(True),
    )).all())
    team_lead_ids.update(
        int(pkg.team_leader_user_id) for pkg in packages.values() if pkg.team_leader_user_id is not None
    )

    records: list[dict[str, Any]] = []

    def _append(
        *,
        source: str,
        record_id: int,
        package: OrthoWorkPackage,
        item: WorkPackageItem | None,
        employee_id: int,
        raw_role: str,
        started: datetime | None,
        ended: datetime | None,
        raw_seconds: int | None,
        attempt_type: str | None = None,
    ) -> None:
        role_group = STAGE_TO_ROLE.get(raw_role, raw_role)
        # Rework is reported inside Production; it is never a separate role.
        is_rework = raw_role == "rework" or attempt_type == "REWORK"
        report_role = "production" if raw_role == "rework" else role_group
        correction = corrections.get((source, record_id))
        seconds: int | None
        error: str | None
        if correction is not None:
            seconds = int(correction.corrected_duration_seconds)
            error = None if 0 < seconds <= MAX_RECORD_SECONDS else "correction_out_of_range"
        else:
            seconds, error = _valid_duration(started, ended, raw_seconds)
        file_key = f"item:{item.id}" if item is not None else f"pkg:{package.id}"
        filename = None
        if item is not None:
            filename = item.item_name or item.item_number
        if not filename:
            filename = package.package_code
            if package.package_name and package.package_name != package.package_code:
                filename = f"{package.package_code} · {package.package_name}"
        active_file = item is None or bool(item.is_active)
        final = _final_assignee(item, package, report_role) if report_role in REPORT_ROLES else None
        reportable = bool(
            error is None
            and report_role in REPORT_ROLES
            and active_file
            and employee_id not in team_lead_ids
            and final is not None
            and employee_id == final
        )
        records.append({
            "source": source,
            "record_id": record_id,
            "file_key": file_key,
            "filename": filename,
            "package_id": package.id,
            "item_id": item.id if item is not None else None,
            "employee_user_id": employee_id,
            "raw_role": raw_role,
            "role": report_role,
            "is_rework": is_rework,
            "started_at": started,
            "ended_at": ended,
            "original_seconds": int(raw_seconds) if raw_seconds is not None else None,
            "corrected_seconds": int(correction.corrected_duration_seconds) if correction is not None else None,
            "effective_seconds": seconds if error is None else None,
            "valid": error is None,
            "error": error,
            "active_file": active_file,
            "is_team_lead": employee_id in team_lead_ids,
            "final_assignee_id": final,
            "corrected_by_id": int(correction.corrected_by_id) if correction is not None else None,
            "corrected_at": correction.corrected_at if correction is not None else None,
        })

    activities = db.scalars(select(WorkPackageItemActivity).where(
        WorkPackageItemActivity.project_id == project_id,
    ).order_by(WorkPackageItemActivity.id.asc())).all()
    for act in activities:
        package = packages.get(act.work_package_id)
        if package is None:
            continue
        _append(
            source=CORRECTION_SOURCE_ITEM,
            record_id=int(act.id),
            package=package,
            item=items.get(act.work_package_item_id),
            employee_id=int(act.employee_user_id),
            raw_role=(act.stage or "production"),
            started=act.started_at,
            ended=act.ended_at,
            raw_seconds=act.duration_seconds,
            attempt_type=act.attempt_type,
        )

    session_rows = db.scalars(select(OrthoWorkSession).join(
        OrthoWorkPackage, OrthoWorkPackage.id == OrthoWorkSession.work_package_id,
    ).where(OrthoWorkPackage.project_id == project_id).order_by(OrthoWorkSession.id.asc())).all()
    for sess in session_rows:
        package = packages.get(sess.work_package_id)
        if package is None:
            continue
        _append(
            source=CORRECTION_SOURCE_SESSION,
            record_id=int(sess.id),
            package=package,
            item=None,
            employee_id=int(sess.user_id),
            raw_role=(sess.session_type or "production"),
            started=sess.started_at,
            ended=sess.ended_at,
            raw_seconds=sess.duration_seconds,
        )

    return {"records": records, "packages": packages, "items": items, "team_lead_ids": team_lead_ids}


def hours_summary(db: Session, project_id: int) -> dict[str, Any]:
    """Total actual effort vs reportable productivity hours (never conflated)."""
    collected = collect_work_records(db, project_id)
    records = collected["records"]

    def _seconds(row: dict[str, Any]) -> int:
        return int(row["effective_seconds"] or 0)

    valid = [r for r in records if r["valid"]]
    reportable = [r for r in valid if r["role"] in REPORT_ROLES and r["active_file"]
                  and not r["is_team_lead"] and r["final_assignee_id"] == r["employee_user_id"]]

    role_seconds = {role: 0 for role in REPORT_ROLES}
    for row in reportable:
        role_seconds[row["role"]] += _seconds(row)

    excluded_team_lead = sum(
        _seconds(r) for r in valid
        if r["role"] in REPORT_ROLES and r["is_team_lead"]
    )
    excluded_reassigned = sum(
        _seconds(r) for r in valid
        if r["role"] in REPORT_ROLES and not r["is_team_lead"]
        and r["final_assignee_id"] != r["employee_user_id"]
    )
    excluded_inactive = sum(
        _seconds(r) for r in valid
        if r["role"] in REPORT_ROLES and not r["active_file"]
    )
    invalid_count = len([r for r in records if not r["valid"]])
    open_sessions = len([r for r in records if r["error"] == "missing_timestamps"])

    return {
        "records": records,
        "actual_total_seconds": sum(_seconds(r) for r in valid),
        "reportable_seconds": sum(role_seconds.values()),
        "role_seconds": role_seconds,
        "excluded_team_lead_seconds": excluded_team_lead,
        "excluded_reassigned_seconds": excluded_reassigned,
        "excluded_inactive_file_seconds": excluded_inactive,
        "invalid_record_count": invalid_count,
        "open_session_count": open_sessions,
        "record_count": len(records),
        "valid_record_count": len(valid),
    }


# ---------------------------------------------------------------------------
# File-wise / employee-wise aggregation for the report
# ---------------------------------------------------------------------------

def file_work_rows(db: Session, project_id: int) -> list[dict[str, Any]]:
    """SECTION B: one row per file × employee × role (combined valid sessions)."""
    summary = hours_summary(db, project_id)
    grouped: dict[tuple, dict[str, Any]] = {}
    for row in summary["records"]:
        if not row["valid"] or row["role"] not in REPORT_ROLES:
            continue
        if row["is_team_lead"] or not row["active_file"]:
            continue
        if row["final_assignee_id"] != row["employee_user_id"]:
            continue
        key = (row["file_key"], row["employee_user_id"], row["role"])
        entry = grouped.get(key)
        if entry is None:
            entry = {
                "file_key": row["file_key"],
                "filename": row["filename"],
                "employee_user_id": row["employee_user_id"],
                "role": row["role"],
                "started_at": row["started_at"],
                "ended_at": row["ended_at"],
                "seconds": 0,
                "session_count": 0,
                "corrected": False,
            }
            grouped[key] = entry
        entry["seconds"] += int(row["effective_seconds"] or 0)
        entry["session_count"] += 1
        entry["corrected"] = entry["corrected"] or row["corrected_seconds"] is not None
        if row["started_at"] is not None and (entry["started_at"] is None or row["started_at"] < entry["started_at"]):
            entry["started_at"] = row["started_at"]
        if row["ended_at"] is not None and (entry["ended_at"] is None or row["ended_at"] > entry["ended_at"]):
            entry["ended_at"] = row["ended_at"]

    user_ids = {entry["employee_user_id"] for entry in grouped.values()}
    users = {u.id: u for u in db.scalars(select(User).where(User.id.in_(user_ids))).all()} if user_ids else {}
    rows = []
    for entry in sorted(grouped.values(), key=lambda r: (r["filename"] or "", r["role"], r["employee_user_id"])):
        user = users.get(entry["employee_user_id"])
        rows.append({
            **entry,
            "employee_name": user.full_name if user is not None else f"User #{entry['employee_user_id']}",
            "employee_id": getattr(user, "employee_number", None) if user is not None else None,
            "hours": round(entry["seconds"] / 3600.0, 4),
        })
    return rows


def employee_productivity_rows(db: Session, project_id: int) -> list[dict[str, Any]]:
    """SECTION C: employee × role with unique files, total and average hours."""
    grouped: dict[tuple, dict[str, Any]] = {}
    for row in file_work_rows(db, project_id):
        key = (row["employee_user_id"], row["role"])
        entry = grouped.get(key)
        if entry is None:
            entry = {
                "employee_user_id": row["employee_user_id"],
                "employee_name": row["employee_name"],
                "employee_id": row["employee_id"],
                "role": row["role"],
                "files": set(),
                "seconds": 0,
            }
            grouped[key] = entry
        entry["files"].add(row["file_key"])
        entry["seconds"] += row["seconds"]
    rows = []
    for entry in sorted(grouped.values(), key=lambda r: (r["employee_name"], r["role"])):
        files = len(entry["files"])
        hours = entry["seconds"] / 3600.0
        rows.append({
            "employee_user_id": entry["employee_user_id"],
            "employee_name": entry["employee_name"],
            "employee_id": entry["employee_id"],
            "role": entry["role"],
            "unique_files": files,
            "hours": round(hours, 4),
            "average_hours_per_file": round(hours / files, 4) if files else None,
        })
    return rows


def delivered_file_count(db: Session, project_id: int) -> int:
    items = db.scalars(select(WorkPackageItem).where(
        WorkPackageItem.project_id == project_id,
        WorkPackageItem.is_active.is_(True),
    )).all()
    if items:
        return len([i for i in items if i.status == "delivered"])
    packages = db.scalars(select(OrthoWorkPackage).where(
        OrthoWorkPackage.project_id == project_id,
    )).all()
    return len([p for p in packages if p.current_stage == "delivered"])


# ---------------------------------------------------------------------------
# Delivery status (full vs partial)
# ---------------------------------------------------------------------------

def delivery_state(db: Session, project_id: int) -> dict[str, Any]:
    """Full delivery = the existing workflow's operational/final delivery AND
    every allocated work package delivered. Partial delivery never unlocks."""
    workflow = _workflow(db, project_id)
    profile = db.get(OrthoProjectProfile, project_id)
    packages = list(db.scalars(select(OrthoWorkPackage).where(
        OrthoWorkPackage.project_id == project_id)).all())
    undelivered = [p for p in packages if p.current_stage != "delivered"]
    operationally_complete = bool(
        (workflow is not None and workflow.operational_completed_at is not None)
        or (profile is not None and profile.final_delivery_at is not None)
    )
    fully_delivered = operationally_complete and not undelivered
    delivery_date = None
    if profile is not None and profile.final_delivery_at is not None:
        delivery_date = profile.final_delivery_at.date()
    elif workflow is not None and workflow.completion_date is not None:
        delivery_date = workflow.completion_date
    elif workflow is not None and workflow.operational_completed_at is not None:
        delivery_date = workflow.operational_completed_at.date()
    return {
        "operationally_complete": operationally_complete,
        "fully_delivered": fully_delivered,
        "partial": operationally_complete and bool(undelivered),
        "package_count": len(packages),
        "undelivered_package_count": len(undelivered),
        "delivery_date": delivery_date.isoformat() if delivery_date else None,
    }


# ---------------------------------------------------------------------------
# Monitoring payload (manager interface)
# ---------------------------------------------------------------------------

def monitoring_payload(db: Session, project_id: int, *, actor: User, role: str) -> dict[str, Any]:
    original = original_projection(db, project_id)
    latest = latest_projection(db, project_id)
    history = projection_history(db, project_id)
    hours = hours_summary(db, project_id)
    delivery = delivery_state(db, project_id)

    latest_hours = float(latest.estimated_total_hours) if latest is not None else None
    reportable_hours = round(hours["reportable_seconds"] / 3600.0, 4)
    actual_total_hours = round(hours["actual_total_seconds"] / 3600.0, 4)
    remaining = None
    consumption = None
    if latest_hours is not None:
        remaining = round(max(0.0, latest_hours - reportable_hours), 4)
        consumption = round((reportable_hours / latest_hours) * 100.0, 2) if latest_hours > 0 else None

    completion_percent = None
    workflow = _workflow(db, project_id)
    packages = list(db.scalars(select(OrthoWorkPackage).where(
        OrthoWorkPackage.project_id == project_id)).all())
    if packages:
        try:
            from app.modules.operations.production_items import item_dashboard_context
            from app.modules.operations.production_stages import aggregate_project_progress
            contexts = item_dashboard_context(db, packages)
            dept = workflow.performing_department_code if workflow is not None else "ortho"
            tracking = aggregate_project_progress(packages, dept, contexts)
            completion_percent = float(tracking.get("workflow_progress_percent") or 0)
        except Exception:  # pragma: no cover - monitoring must never break the page
            completion_percent = None

    projected_by_role = None
    if latest is not None and latest.estimation_mode == PROJECTION_MODE_ROLE_WISE:
        projected_by_role = {
            "production": float(latest.production_hours or 0.0),
            "qc": float(latest.qc_hours or 0.0),
            "qa": float(latest.qa_hours or 0.0),
        }
    actual_by_role = {role_key: round(v / 3600.0, 4) for role_key, v in hours["role_seconds"].items()}
    role_warning = bool(
        projected_by_role is not None
        and any(actual_by_role.get(k, 0.0) > v for k, v in projected_by_role.items() if v > 0)
    )

    return {
        "project_id": project_id,
        "has_projection": latest is not None,
        "original": projection_payload(original),
        "latest": projection_payload(latest),
        "history": [projection_payload(row) for row in history],
        "actual_total_hours": actual_total_hours,
        "reportable_hours": reportable_hours,
        "remaining_hours": remaining,
        "consumption_percent": consumption,
        "excluded_team_lead_hours": round(hours["excluded_team_lead_seconds"] / 3600.0, 4),
        "excluded_reassigned_hours": round(hours["excluded_reassigned_seconds"] / 3600.0, 4),
        "excluded_inactive_file_hours": round(hours["excluded_inactive_file_seconds"] / 3600.0, 4),
        "role_hours_actual": actual_by_role,
        "role_hours_projected": projected_by_role,
        "warning": bool(latest_hours is not None and reportable_hours > latest_hours),
        "role_warning": role_warning,
        "completion_percent": completion_percent,
        "delivery": delivery,
        "can_download_report": bool(can_download_report(db, actor, role, project_id) and delivery["fully_delivered"]),
        "can_edit": can_manage_projection(db, actor, role, project_id),
        "invalid_record_count": hours["invalid_record_count"],
        "open_session_count": hours["open_session_count"],
        "record_count": hours["record_count"],
    }


def projection_summary(db: Session, project_id: int) -> dict[str, Any]:
    """Lightweight projection-only payload (safe for read-only employee views)."""
    original = original_projection(db, project_id)
    latest = latest_projection(db, project_id)
    return {
        "project_id": project_id,
        "has_projection": latest is not None,
        "original": projection_payload(original),
        "latest": projection_payload(latest),
        "history": [projection_payload(row) for row in projection_history(db, project_id)],
    }


# ---------------------------------------------------------------------------
# Working-hour corrections (append-only)
# ---------------------------------------------------------------------------

def _find_record(db: Session, project_id: int, source: str, record_id: int):
    if source == CORRECTION_SOURCE_ITEM:
        row = db.get(WorkPackageItemActivity, record_id)
        if row is None or int(row.project_id) != int(project_id):
            return None, None, None
        package = db.get(OrthoWorkPackage, row.work_package_id)
        item = db.get(WorkPackageItem, row.work_package_item_id)
        return row, package, item
    row = db.get(OrthoWorkSession, record_id)
    if row is None:
        return None, None, None
    package = db.get(OrthoWorkPackage, row.work_package_id)
    if package is None or int(package.project_id) != int(project_id):
        return None, None, None
    return row, package, None


def apply_correction(
    db: Session,
    *,
    actor: User,
    project_id: int,
    payload: WorkingHourCorrectionInput,
) -> dict[str, Any]:
    """Authorised correction of one recorded duration. Original rows untouched."""
    row, package, item = _find_record(db, project_id, payload.source, payload.record_id)
    if row is None or package is None:
        raise ValueError("Work record not found for this project")

    if payload.source == CORRECTION_SOURCE_ITEM:
        employee_id = int(row.employee_user_id)
        original_role = row.stage or "production"
        original_started = row.started_at
        original_ended = row.ended_at
        original_seconds = row.duration_seconds
        item_id = int(row.work_package_item_id)
    else:
        employee_id = int(row.user_id)
        original_role = row.session_type or "production"
        original_started = row.started_at
        original_ended = row.ended_at
        original_seconds = row.duration_seconds
        item_id = None

    corrected_seconds = int(round(float(payload.corrected_hours) * 3600))
    if corrected_seconds <= 0:
        raise ValueError("Corrected duration must be greater than zero")
    if float(payload.corrected_hours) > MAX_CORRECTABLE_HOURS:
        raise ValueError(f"Corrected duration cannot exceed {MAX_CORRECTABLE_HOURS} hours")

    correction = WorkingHourCorrection(
        project_id=project_id,
        work_package_id=int(package.id),
        work_package_item_id=item_id,
        source=payload.source,
        record_id=int(payload.record_id),
        employee_user_id=employee_id,
        employee_role=original_role,
        original_started_at=original_started,
        original_ended_at=original_ended,
        original_duration_seconds=int(original_seconds) if original_seconds is not None else None,
        corrected_duration_seconds=corrected_seconds,
        corrected_by_id=actor.id,
        corrected_at=utc_now(),
        remarks=payload.remarks.strip(),
    )
    db.add(correction)
    db.flush()
    return correction


def correction_history(db: Session, project_id: int) -> list[dict[str, Any]]:
    rows = db.scalars(select(WorkingHourCorrection).where(
        WorkingHourCorrection.project_id == project_id,
    ).order_by(WorkingHourCorrection.id.desc())).all()
    user_ids = {r.corrected_by_id for r in rows} | {r.employee_user_id for r in rows}
    users = {u.id: u for u in db.scalars(select(User).where(User.id.in_(user_ids))).all()} if user_ids else {}
    out = []
    for row in rows:
        out.append({
            "id": int(row.id),
            "source": row.source,
            "record_id": int(row.record_id),
            "work_package_id": int(row.work_package_id) if row.work_package_id is not None else None,
            "work_package_item_id": int(row.work_package_item_id) if row.work_package_item_id is not None else None,
            "employee_user_id": int(row.employee_user_id),
            "employee_name": users.get(row.employee_user_id).full_name if row.employee_user_id in users else None,
            "employee_role": row.employee_role,
            "original_started_at": row.original_started_at.isoformat() if row.original_started_at else None,
            "original_ended_at": row.original_ended_at.isoformat() if row.original_ended_at else None,
            "original_duration_seconds": row.original_duration_seconds,
            "original_hours": round(row.original_duration_seconds / 3600.0, 4) if row.original_duration_seconds else None,
            "corrected_duration_seconds": int(row.corrected_duration_seconds),
            "corrected_hours": round(row.corrected_duration_seconds / 3600.0, 4),
            "corrected_by_id": int(row.corrected_by_id),
            "corrected_by": users.get(row.corrected_by_id).full_name if row.corrected_by_id in users else None,
            "corrected_at": row.corrected_at.isoformat() if row.corrected_at else None,
            "remarks": row.remarks,
        })
    return out
