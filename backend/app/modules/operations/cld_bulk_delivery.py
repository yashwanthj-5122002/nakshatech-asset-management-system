"""Additional CLD-import Team Lead bulk Ready for Delivery workflow.

One source-scoped click delegates to the EXISTING single-package delivery
readiness operation. The router owns the transaction; no package is committed
until all requested packages have succeeded. No actual delivery occurs here.
"""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.entities import User
from app.modules.operations import production_items
from app.modules.finance.models import FinanceProject
from app.modules.operations.lifecycle_models import ProjectReworkCycle
from app.modules.operations.models import OrthoProjectMember, OrthoWorkPackage, WorkPackageItem


def _require_bulk_team_lead(
    db: Session, *, actor: User, role: str, project_id: int,
    rework_cycle_id: int | None,
) -> None:
    """Bulk delivery belongs to the active project/cycle Team Lead, not the PM."""
    if role != production_items.EMPLOYEE_ROLE or not actor.is_active:
        raise PermissionError("Only the assigned Team Lead can perform bulk delivery")
    project = db.get(FinanceProject, project_id)
    if project is None:
        raise PermissionError("Only the assigned Team Lead can perform bulk delivery")
    if project.master_profile is not None and project.master_profile.project_manager_id == actor.id:
        raise PermissionError("Project Managers cannot perform bulk delivery")
    member = db.scalar(select(OrthoProjectMember.id).where(
        OrthoProjectMember.project_id == project_id,
        OrthoProjectMember.user_id == actor.id,
        OrthoProjectMember.member_role == "team_leader",
        OrthoProjectMember.is_active.is_(True),
    ).limit(1))
    if member is None:
        raise PermissionError("Only the assigned Team Lead can perform bulk delivery")
    if rework_cycle_id is not None:
        cycle = db.get(ProjectReworkCycle, rework_cycle_id)
        if cycle is None or cycle.project_id != project_id or cycle.team_leader_user_id != actor.id:
            raise PermissionError("Only the Team Lead assigned to this rework cycle can perform bulk delivery")


def _scope_packages(db: Session, project_id: int, rework_cycle_id: int | None) -> list[OrthoWorkPackage]:
    """Fresh CLD packages by default; ONE client-feedback rework cycle when given."""
    if rework_cycle_id is not None:
        return list(db.scalars(select(OrthoWorkPackage).where(
            OrthoWorkPackage.project_id == project_id,
            OrthoWorkPackage.rework_cycle_id == rework_cycle_id,
        ).order_by(OrthoWorkPackage.id).with_for_update()).all())
    packages = list(db.scalars(select(OrthoWorkPackage).where(
        OrthoWorkPackage.project_id == project_id,
        OrthoWorkPackage.lot_batch == "CLD_IMPORT",
        OrthoWorkPackage.rework_cycle_id.is_(None),
    ).order_by(OrthoWorkPackage.id).with_for_update()).all())
    return [p for p in packages if p.package_code.startswith("CENTRELINE_M_")]


def _is_eligible(db: Session, package: OrthoWorkPackage, item: WorkPackageItem) -> bool:
    if package.ready_for_delivery_at is not None or package.delivered_at is not None:
        return False
    if item.status == production_items.ITEM_STATUS_DELIVERED:
        return False
    return production_items.delivery_readiness(db, package)["ready"]


def mark_cld_group_ready(
    db: Session, *, actor: User, role: str, project_id: int, item_ids: list[int],
    rework_cycle_id: int | None = None,
) -> dict:
    """Mark ALL currently eligible files for one import source ready, atomically.

    Each CLD import file is a separate package. Server-side scope is based on
    authoritative project, package, source and Team Lead authorization, not a
    client-supplied package list or trusted UI count.
    """
    _require_bulk_team_lead(db, actor=actor, role=role, project_id=project_id, rework_cycle_id=rework_cycle_id)
    if not item_ids or len(item_ids) > 512 or len(set(item_ids)) != len(item_ids):
        raise ValueError("Select between 1 and 512 distinct CLD files")

    packages = _scope_packages(db, project_id, rework_cycle_id)
    if not packages:
        raise ValueError("No CLD import assignments exist in this project")

    by_package = {p.id: p for p in packages}
    rows = list(db.scalars(select(WorkPackageItem).where(
        WorkPackageItem.project_id == project_id,
        WorkPackageItem.work_package_id.in_(sorted(by_package)),
        WorkPackageItem.is_active.is_(True),
    ).order_by(WorkPackageItem.id).with_for_update()).all())
    by_id = {item.id: item for item in rows}
    selected = [by_id.get(item_id) for item_id in item_ids]
    if any(item is None for item in selected):
        raise PermissionError("One or more files are outside the CLD project assignment")

    source = selected[0].import_source
    if rework_cycle_id is None:
        if not source or any(item.import_source != source for item in selected):
            raise ValueError("Bulk confirmation requires files from one identified CLD import source")
        same_source = [item for item in rows if item.import_source == source]
    else:  # a rework cycle is its own block; scope is the cycle, not an import source
        same_source = list(rows)
    candidate_by_package: dict[int, list[WorkPackageItem]] = {}
    for item in same_source:
        package = by_package[item.work_package_id]
        ctx = production_items.actor_context(db, package, actor, role)
        if ctx["read_only_role"] or ctx["is_pm"] or not ctx["is_tl"]:
            continue
        if _is_eligible(db, package, item):
            candidate_by_package.setdefault(package.id, []).append(item)

    eligible_ids = {item.id for group in candidate_by_package.values() for item in group}
    if set(item_ids) != eligible_ids:
        raise ValueError(
            "The eligible file list changed or contains unauthorized/unready files. "
            "Refresh the TL page and retry."
        )
    if not candidate_by_package:
        raise ValueError("No QA-passed files are waiting for Ready for Delivery confirmation")

    confirmed_packages = []
    for package_id in sorted(candidate_by_package):
        # Reuse all original stage checks, timestamps and
        # PM notifications; any exception rolls back every package in router.
        result = production_items.mark_ready_for_delivery(
            db, actor=actor, role=role, work_package_id=package_id
        )
        if not result["confirmed"]:
            raise ValueError("Delivery readiness was not saved for a selected file")
        confirmed_packages.append(package_id)
    db.flush()
    return {
        "count": len(eligible_ids),
        "item_ids": sorted(eligible_ids),
        "package_ids": confirmed_packages,
        "source": source,
    }


# One authenticated Team Lead operation for *final* delivery of a CLD import source.
# Reuses the original per-work-package mark_delivered() for identical checks,
# delivery activities, timestamps, notifications and rework-cycle synchronization.
def mark_cld_group_delivered(
    db: Session, *, actor: User, role: str, project_id: int,
    item_ids: list[int], remarks: str | None = None, rework_cycle_id: int | None = None,
) -> dict:
    """Deliver exactly the eligible ready-confirmed, undelivered files in one source.

    The router commits once, after every package has been processed. Invalid,
    stale, cross-project, mixed-source and unauthorized selections change nothing.
    """
    _require_bulk_team_lead(db, actor=actor, role=role, project_id=project_id, rework_cycle_id=rework_cycle_id)
    if not item_ids or len(item_ids) > 512 or len(set(item_ids)) != len(item_ids):
        raise ValueError("Select between 1 and 512 distinct CLD files")

    packages = _scope_packages(db, project_id, rework_cycle_id)
    if not packages:
        raise ValueError("No CLD import assignments exist in this project")
    by_package = {p.id: p for p in packages}
    rows = list(db.scalars(select(WorkPackageItem).where(
        WorkPackageItem.project_id == project_id,
        WorkPackageItem.work_package_id.in_(sorted(by_package)),
        WorkPackageItem.is_active.is_(True),
    ).order_by(WorkPackageItem.id).with_for_update()).all())
    by_id = {item.id: item for item in rows}
    selected = [by_id.get(item_id) for item_id in item_ids]
    if any(item is None for item in selected):
        raise PermissionError("One or more files are outside the CLD project assignment")
    if any(by_package[item.work_package_id].team_leader_user_id != actor.id for item in selected):
        raise PermissionError("Only the Team Lead assigned to each package can perform bulk final delivery")
    source = selected[0].import_source
    if rework_cycle_id is None:
        if not source or any(item.import_source != source for item in selected):
            raise ValueError("Bulk delivery requires files from one identified CLD import source")
        source_items = [item for item in rows if item.import_source == source]
    else:  # a rework cycle is its own block; scope is the cycle, not an import source
        source_items = list(rows)
    # mark_delivered operates on the entire package; never include a package
    # containing active files from a different imported source.
    source_package_ids = {item.work_package_id for item in source_items}
    if rework_cycle_id is None and any(item.import_source != source for item in rows
                                       if item.work_package_id in source_package_ids):
        raise ValueError("A CLD package contains files from different import sources")
    items_by_package: dict[int, list[WorkPackageItem]] = {}
    for item in source_items:
        items_by_package.setdefault(item.work_package_id, []).append(item)
    latest = production_items.latest_activities_by_item(db, list(items_by_package))
    candidates: dict[int, list[WorkPackageItem]] = {}
    for package_id, group in items_by_package.items():
        package = by_package[package_id]
        ctx = production_items.actor_context(db, package, actor, role)
        # Match the existing final-delivery permission, not merely project-wide TL membership.
        if ctx["read_only_role"] or ctx["is_pm"] or package.team_leader_user_id != actor.id:
            continue
        if package.ready_for_delivery_at is None or package.delivered_at is not None or package.current_stage == "delivered":
            continue
        readiness = production_items.delivery_readiness(db, package, items=group, latest=latest)
        if not readiness["ready"]:
            continue
        pending = [item for item in group if (
            item.status != production_items.ITEM_STATUS_DELIVERED
            and (latest.get(item.id, {}).get("delivery") is None
                 or latest[item.id]["delivery"].status != "delivered")
        )]
        if pending:
            candidates[package_id] = pending

    eligible_ids = {item.id for group in candidates.values() for item in group}
    if not eligible_ids:
        raise ValueError("No ready-confirmed files are waiting for final delivery")
    if set(item_ids) != eligible_ids:
        raise ValueError(
            "The eligible delivery list changed or contains unauthorized/unready files. "
            "Refresh the Team Lead page and retry."
        )

    from app.modules.operations.schemas import WorkflowDeliveryRequest
    from app.modules.operations.workflow_service import mark_delivered
    delivered_packages = []
    for package_id in sorted(candidates):
        if rework_cycle_id is not None:
            # Client-feedback rework is file-level: package-level mark_delivered is
            # intentionally blocked for it. Use the same per-file delivery as the
            # single-file route; the router then syncs the rework cycle.
            for item in candidates[package_id]:
                production_items.deliver_item(
                    db, actor=actor, role=role, work_package_item_id=item.id,
                    remarks=(remarks or "").strip() or None, reference=None,
                )
            delivered_packages.append(package_id)
            continue
        result = mark_delivered(
            db, actor=actor, work_package_id=package_id,
            payload=WorkflowDeliveryRequest(remarks=remarks),
        )
        if result.current_stage != "delivered" or result.delivered_at is None:
            raise ValueError("Final delivery was not recorded for a selected package")
        delivered_packages.append(package_id)
    db.flush()
    return {
        "count": len(eligible_ids),
        "item_ids": sorted(eligible_ids),
        "package_ids": delivered_packages,
        "source": source,
    }
