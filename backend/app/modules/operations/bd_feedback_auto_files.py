"""BD client negative-feedback only: create independent rework files automatically.

Do not use for fresh project allocation or internal QC/QA rework. This helper
never touches the original delivered files, and intentionally performs no
commit so the caller owns the transaction/rollback.
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation, ROUND_DOWN

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.entities import User
from app.modules.operations import production_items
from app.modules.operations.lifecycle_models import ProjectReworkCycle
from app.modules.operations.lifecycle_service import is_client_feedback_rework, is_approved_change_request_execution
from app.modules.operations.models import OrthoWorkPackage, WorkPackageItem


def initialize_bd_feedback_rework_files(
    db: Session, *, actor: User, package: OrthoWorkPackage
) -> list[WorkPackageItem]:
    """Create the missing files for one authorized BD feedback rework package.

    Idempotence: if *any* item already exists (including inactive items), leave
    the package entirely unchanged. Never backfill already-started legacy work.
    Source items are copied as NEW records, with clean stage/activity history.
    The requested package quantity determines the total planned quantity.
    """
    if package.rework_cycle_id is None:
        raise ValueError("Not a BD client-feedback rework package")
    cycle = db.get(ProjectReworkCycle, package.rework_cycle_id)
    if cycle is None or not is_client_feedback_rework(cycle):
        raise ValueError("Only BD client negative-feedback rework can initialize files automatically")
    if actor.id != cycle.team_leader_user_id or actor.id != package.team_leader_user_id:
        raise PermissionError("Only the confirmed BD rework Team Lead may initialize rework files")

    existing = db.scalar(select(WorkPackageItem.id).where(
        WorkPackageItem.work_package_id == package.id
    ).limit(1))
    if existing is not None:
        return []

    if cycle.status != "REWORK_PRODUCTION" or cycle.closed_at is not None:
        raise ValueError("Cannot initialize rework files outside active Rework Production")
    if (package.current_stage or "not_started") != "not_started" or package.daily_updates or package.reviews:
        raise ValueError("Existing legacy rework activity must not be converted or reset")

    source = db.get(OrthoWorkPackage, package.rework_of_package_id) if package.rework_of_package_id else None
    if source is None or source.project_id != package.project_id or source.rework_cycle_id is not None:
        raise ValueError("The BD rework package must link to a valid original package in the same project")
    source_files = list(db.scalars(select(WorkPackageItem).where(
        WorkPackageItem.work_package_id == source.id,
        WorkPackageItem.is_active.is_(True),
    ).order_by(WorkPackageItem.sequence_no.asc(), WorkPackageItem.id.asc())).all())
    if not source_files:
        raise ValueError(
            f"Original package {source.package_code} has no active file records. "
            "Automatic initialization stopped; no file numbers or quantities were invented."
        )
    try:
        target = Decimal(str(package.area))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValueError("Rework package has no valid planned quantity") from exc
    if not target.is_finite() or target <= 0:
        raise ValueError("Rework planned quantity must be finite and positive")
    unit = (package.area_unit or "").strip()
    if not unit:
        raise ValueError("Rework package must have a planned unit")

    if len(source_files) == 1:
        quantities = [target]
    else:
        # Preserve relative proportions without silently duplicating the full
        # package quantity on every file. All source quantities must be known.
        source_units = {(row.planned_unit or "").strip().lower() for row in source_files}
        if len(source_units) != 1 or "" in source_units:
            raise ValueError("Cannot distribute rework quantity across original files with mixed/unknown units")
        source_qtys = []
        for row in source_files:
            try:
                q = Decimal(str(row.planned_quantity))
            except (InvalidOperation, TypeError, ValueError) as exc:
                raise ValueError(f"Original file {row.item_number} has no valid planned quantity") from exc
            if not q.is_finite() or q <= 0:
                raise ValueError(f"Original file {row.item_number} has an invalid planned quantity")
            source_qtys.append(q)
        total = sum(source_qtys, Decimal("0"))
        quantities = [(target * q / total).quantize(Decimal("0.000001"), rounding=ROUND_DOWN)
                      for q in source_qtys[:-1]]
        quantities.append(target - sum(quantities, Decimal("0")))
        if any(q <= 0 for q in quantities):
            raise ValueError("Rework quantity too small for positive file-level allocations")

    entries = [
        {
            "item_number": row.item_number,
            "item_name": row.item_name,
            "sequence_no": row.sequence_no,
            "planned_quantity": qty,
            "planned_unit": unit,
            "production_user_id": package.production_user_id,
            "qc_user_id": package.qc_user_id,
            "qa_user_id": package.qa_user_id,
        }
        for row, qty in zip(source_files, quantities)
    ]
    # Production/QC/QA item creation, user/team permissions and clean initial
    # statuses are the SAME implementation as for fresh-project items.
    return production_items.add_items(
        db, actor=actor, role="employee", work_package_id=package.id, entries=entries
    )



def initialize_approved_change_request_file(
    db: Session, *, actor: User, package: OrthoWorkPackage
) -> list[WorkPackageItem]:
    """Initialize one new file-tracked work unit from the existing TL allocation.

    Additional scope can be new work with no original source package. Use only
    its explicit allocated Code, Area, quantity, unit and role assignments.
    Do not copy historical correction files or manufacture extra file counts.
    Existing items (including inactive ones) and started legacy work stay intact.
    The caller owns the transaction; allocation and initialization are atomic.
    """
    cycle = db.get(ProjectReworkCycle, package.rework_cycle_id) if package.rework_cycle_id else None
    if not is_approved_change_request_execution(cycle) or cycle.project_id != package.project_id:
        raise ValueError("Not an approved additional-scope work package")
    if actor.id != cycle.team_leader_user_id or actor.id != package.team_leader_user_id:
        raise PermissionError("Only the confirmed Team Lead may initialize additional-scope files")

    existing = db.scalar(select(WorkPackageItem.id).where(
        WorkPackageItem.work_package_id == package.id
    ).limit(1))
    if existing is not None:
        return []
    if cycle.status != "REWORK_PRODUCTION" or cycle.closed_at is not None:
        raise ValueError("Cannot initialize additional-scope files outside active Rework Production")
    if (package.current_stage or "not_started") != "not_started" or package.daily_updates or package.reviews:
        raise ValueError("Existing legacy additional-scope activity must not be converted or reset")

    try:
        quantity = Decimal(str(package.area))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValueError("Additional-scope package has no valid planned quantity") from exc
    unit = (package.area_unit or "").strip()
    if not quantity.is_finite() or quantity <= 0 or not unit:
        raise ValueError("Additional-scope allocation requires a positive quantity and unit")
    if not all((package.production_user_id, package.qc_user_id, package.qa_user_id)):
        raise ValueError("Additional-scope allocation requires Production, QC and QA assignees")
    return production_items.add_items(
        db, actor=actor, role="employee", work_package_id=package.id, entries=[{
            "item_number": package.package_code,
            "item_name": package.package_name,
            "sequence_no": 1,
            "planned_quantity": quantity,
            "planned_unit": unit,
            "production_user_id": package.production_user_id,
            "qc_user_id": package.qc_user_id,
            "qa_user_id": package.qa_user_id,
        }]
    )
