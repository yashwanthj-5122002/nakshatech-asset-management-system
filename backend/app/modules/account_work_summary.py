from __future__ import annotations

from datetime import datetime, timedelta, timezone, time, date
from zoneinfo import ZoneInfo

from sqlalchemy import select, and_, or_
from sqlalchemy.orm import Session

from app.core.departments import TECHNICAL_PM_ROLES
from app.modules.operations.models import WorkPackageItemActivity
from app.modules.operations.workflow_service import ortho_dashboard
from app.modules.operations.production_service import filter_visible_project_ids
from app.modules.operations.production_items import (
    latest_activities_by_item,
    pending_production_rework,
)
from app.modules.operations.assignment_review import _may_start


IST = ZoneInfo("Asia/Kolkata")

STAGES = {
    "production": "Production",
    "qc": "QC",
    "qa": "QA",
}


def unavailable_summary():
    return {
        "summary": {
            "assigned_tasks": None,
            "in_progress": None,
            "completed_today": None,
            "upcoming_deadlines": None,
        },
        "priorities": [],
        "priorities_available": False,
        "progress": None,
        "coverage_note": (
            "Work metrics for this role are not connected yet."
        ),
    }


def _today_bounds():
    today = datetime.now(IST).date()

    start = datetime.combine(
        today, time.min, tzinfo=IST
    ).astimezone(timezone.utc).replace(tzinfo=None)

    end = datetime.combine(
        today + timedelta(days=1),
        time.min,
        tzinfo=IST,
    ).astimezone(timezone.utc).replace(tzinfo=None)

    return today, start, end


def _actionable_status(row, latest, stage, user_id):
    if (
        not row.get("is_active")
        or row.get("status") == "delivered"
        or row.get("ready_for_delivery")
        or latest.get("delivery") is not None
    ):
        return None

    if row.get(f"{stage}_user_id") != user_id:
        return None

    current = latest.get(stage)

    if current is not None and current.ended_at is None:
        if current.employee_user_id == user_id:
            return "in_progress"
        return None

    rework = pending_production_rework(latest)
    production = latest.get("production")

    if stage == "production":
        if (
            production is not None
            and production.status == "completed"
            and rework is None
        ):
            return None

        if (
            current is not None
            and current.employee_user_id == user_id
        ):
            if current.status == "in_progress":
                return "in_progress"
            if current.status == "blocked":
                return "blocked"

        if rework is not None:
            return "rework"

        return "pending"

    # Never unlock review before Production correction.
    if rework is not None:
        return None

    if not _may_start(stage, latest):
        return None

    if current is not None and current.status in {
        "rejected", "rework"
    }:
        if (
            production is None
            or production.ended_at is None
            or current.ended_at is None
            or production.id <= current.id
            or production.ended_at <= current.ended_at
        ):
            return None

    return "pending"


def _due_date(row, stage):
    raw = row.get(f"{stage}_target_date")

    if not raw:
        return None

    try:
        return date.fromisoformat(str(raw))
    except (ValueError, TypeError):
        return None


def _priority_order(item, today):
    due = item["due_date"]
    deadline = date.fromisoformat(due) if due else None

    overdue = False

    if deadline is not None:
        grace_days = 1 if item["stage"] == "production" else 0

        overdue = today > (
            deadline + timedelta(days=grace_days)
        )

    if overdue:
        rank = 0
    elif deadline == today:
        rank = 1
    elif item["status"] in {"rework", "blocked"}:
        rank = 2
    elif deadline is not None and deadline < today:
        rank = 3
    elif (
        deadline is not None
        and deadline <= today + timedelta(days=7)
    ):
        rank = 4
    else:
        rank = 5

    return (
        rank,
        deadline or date.max,
        item["title"].casefold(),
        item["id"],
    )


def build_work_summary(db: Session, *, actor, role: str):
    role = (role or "").strip().lower()

    # Other modules will receive independent role adapters.
    # Never return misleading zero counts for unsupported roles.
    if role != "employee" and role not in TECHNICAL_PM_ROLES:
        return unavailable_summary()

    today, start, end = _today_bounds()

    # Reuse EXISTING role and project visibility logic.
    # Do not query all company projects directly.
    dashboard = ortho_dashboard(
        db,
        actor=actor,
        role=role,
    )

    projects = dashboard.get("projects", [])

    visible_project_ids = {
        int(project["project_id"])
        for project in projects
    }

    candidates = {}
    package_ids = set()
    legacy_present = False

    for project in projects:
        project_id = int(project["project_id"])
        project_code = project.get("project_code")

        for package in project.get("packages", []):
            if not package.get("has_items"):
                if set(package.get("my_roles", [])) & set(STAGES):
                    legacy_present = True
                continue

            for row in package.get("items", []):
                if not row.get("is_active"):
                    continue

                own_stages = [
                    stage for stage in STAGES
                    if row.get(f"{stage}_user_id") == actor.id
                ]

                if not own_stages:
                    continue

                item_id = int(row["work_package_item_id"])
                package_ids.add(int(package["id"]))

                candidates[item_id] = {
                    "row": row,
                    "project_id": project_id,
                    "project_code": project_code,
                    "stages": own_stages,
                }

    latest_by_item = latest_activities_by_item(
        db,
        sorted(package_ids),
    )

    open_tasks = {}

    for item_id, candidate in candidates.items():
        row = candidate["row"]
        latest = latest_by_item.get(item_id, {})

        for stage in candidate["stages"]:
            status = _actionable_status(
                row, latest, stage, actor.id
            )

            if status is None:
                continue

            key = (item_id, stage)

            deadline = _due_date(row, stage)

            title = (
                f'{STAGES[stage]}: '
                f'{row.get("item_number") or "Assigned file"}'
            )

            if status == "rework":
                title = (
                    f'Production rework: '
                    f'{row.get("item_number") or "Assigned file"}'
                )

            open_tasks[key] = {
                "id": f"file:{item_id}:{stage}",
                "title": title,
                "project_code": candidate["project_code"],
                "module": STAGES[stage],
                "stage": stage,
                "due_date": deadline.isoformat() if deadline else None,
                "status": status,
                "href": f'/ortho?project={candidate["project_id"]}',
            }

    # Count actual completed responsibilities today using
    # the actor's own activity records, never the current
    # assignee's identity as a substitute for the performer.
    completed_rows = db.execute(
        select(
            WorkPackageItemActivity.work_package_item_id,
            WorkPackageItemActivity.stage,
            WorkPackageItemActivity.project_id,
        ).where(
            WorkPackageItemActivity.employee_user_id == actor.id,
            WorkPackageItemActivity.ended_at >= start,
            WorkPackageItemActivity.ended_at < end,
            or_(
                and_(
                    WorkPackageItemActivity.stage == "production",
                    WorkPackageItemActivity.status == "completed",
                ),
                and_(
                    WorkPackageItemActivity.stage.in_(["qc", "qa"]),
                    WorkPackageItemActivity.status == "passed",
                ),
            ),
        )
    ).all()

    if role == "employee":
        # Preserve personal work history following reassignment,
        # subject to the existing project visibility filter.
        history_project_ids = set(filter_visible_project_ids(
            db,
            {row.project_id for row in completed_rows},
        ))
    else:
        history_project_ids = visible_project_ids

    completed_keys = {
        (row.work_package_item_id, row.stage)
        for row in completed_rows
        if row.project_id in history_project_ids
    }

    # Reopened responsibilities belong to the open workload.
    # Do not count the same file-stage as both open and completed.
    completed_keys.difference_update(open_tasks.keys())

    priorities = sorted(
        open_tasks.values(),
        key=lambda item: _priority_order(item, today),
    )

    assigned = len(priorities)

    in_progress = sum(
        item["status"] == "in_progress"
        for item in priorities
    )

    upcoming = sum(
        item["due_date"] is not None
        and today <= date.fromisoformat(item["due_date"])
        <= today + timedelta(days=7)
        for item in priorities
    )

    completed = len(completed_keys)

    coverage_note = (
        "Showing your personally assigned Production, QC and QA files. "
        "Other responsibilities are not included yet."
    )

    if legacy_present:
        coverage_note += (
            " Legacy area-level assignments are not included."
        )

    return {
        "summary": {
            "assigned_tasks": assigned,
            "in_progress": in_progress,
            "completed_today": completed,
            "upcoming_deadlines": upcoming,
        },
        "priorities": priorities,
        "priorities_available": True,
        "progress": {
            "completed": completed,
            "in_progress": in_progress,
            "pending": assigned - in_progress,
        },
        "coverage_note": coverage_note,
    }