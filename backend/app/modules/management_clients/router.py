from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.dependencies import CurrentAuth, get_current_auth
from app.core.database import get_db
from app.modules.employee_portal.service import record_audit
from app.models.entities import User, utc_now
from app.modules.finance.models import FinanceClient, FinanceProject
from app.modules.finance.visibility import hidden_project_ids
from app.modules.management_projects.models import ManagementProjectLink
from app.modules.management_projects.router import (
    _legacy_stage_counts, _management_assignment_options, _management_financial_summary,
    _management_tracking, _management_tracking_detail, _project_packages, _project_payload, _tracking_rollup,
)
from app.modules.operations.models import ProjectWorkflow, WorkPackageItemActivity
from app.modules.operations.schemas import WorkflowDepartmentChange, WorkflowProjectCreate
from app.modules.commercial.service import commercial_summary
from app.modules.operations.workflow_service import (
    change_project_department_before_work, create_bd_project, department_change_allowed, project_manager_options,
)
from app.core.departments import SUPPORTED_DEPARTMENTS, department_label
from app.modules.operations.lifecycle_models import ProjectInvoice
from app.modules.operations.lifecycle_service import (
    APPROVAL_PENDING, FEEDBACK_NOT_SENT, READY_FOR_BILLING, INVOICE_DRAFT,
    MANAGEMENT_SOURCE_APPROVED_EVENT, MANAGEMENT_SOURCE_REVOKED_EVENT, _transition, management_source_approval_event,
)
from app.modules.operations.production_items import build_item_rows, file_aggregates_for_packages
from app.modules.operations.models import WorkPackageItem
from app.modules.management_clients.models import ManagementClientIntake, ManagementAdditionalProjectRequest
from app.modules.management_clients.schemas import ManagementClientInput, ManagementClientResponse
from app.modules.notifications.service import create_global_notification, resolve_notifications

router = APIRouter(prefix="/management/client-register", tags=["Management Client Register"])

# The two authoritative management logins. This is enforced server-side, not only in the sidebar.
MANAGEMENT_EMAILS = frozenset({"vinod@nakshatech.com", "chethan@nakshatech.com"})


def _management_only(auth: CurrentAuth) -> None:
    role = str(auth.effective_role or "").strip().lower()
    email = str(auth.user.email or "").strip().lower()
    if role != "management" or email not in MANAGEMENT_EMAILS:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Management client register access denied")


def _check_code(db: Session, client_code: str, exclude_id: int | None = None) -> None:
    existing = db.scalar(select(ManagementClientIntake.id).where(ManagementClientIntake.client_code == client_code))
    if existing is not None and existing != exclude_id:
        raise HTTPException(status_code=409, detail="Client ID is already registered in Management")
    # Avoid an identifier collision when Finance later converts this intake into the Client Master.
    finance_existing = db.scalar(select(FinanceClient).where(FinanceClient.client_code == client_code))
    # Finance creates a linked management-sourced FinanceClient on the first project.
    # That linked copy must not block normal edits to the ORIGINAL management intake.
    same_intake = db.get(ManagementClientIntake, exclude_id) if exclude_id is not None else None
    if finance_existing is not None and not (
        same_intake is not None and same_intake.client_code == client_code
        and finance_existing.source_team == "management"
    ):
        raise HTTPException(status_code=409, detail="Client ID already exists in the Finance Client Master")


def _values(payload: ManagementClientInput) -> dict:
    return payload.model_dump()


@router.get("", response_model=list[ManagementClientResponse])
def list_management_clients(
    db: Session = Depends(get_db), auth: CurrentAuth = Depends(get_current_auth),
):
    _management_only(auth)
    rows = db.scalars(
        select(ManagementClientIntake).order_by(
            ManagementClientIntake.created_at.desc(), ManagementClientIntake.id.desc()
        )
    ).all()
    owner_ids = {row.assigned_bd_user_id for row in rows if row.assigned_bd_user_id is not None}
    owners = dict(db.execute(select(User.id, User.full_name).where(User.id.in_(owner_ids))).all())
    return [ManagementClientResponse.model_validate(row).model_copy(update={
        "can_request_project": row.is_active and row.assigned_bd_user_id is None,
        "assigned_bd_name": owners.get(row.assigned_bd_user_id),
    }) for row in rows]



def _eligible_bd_users():
    return select(User).where(
        User.role.in_(("bd", "bd_employee")), User.is_active.is_(True),
        User.account_status == "active",
    )


@router.get("/bd-assignees")
def list_bd_assignees(db: Session = Depends(get_db), auth: CurrentAuth = Depends(get_current_auth)):
    _management_only(auth)
    return [{"id": user.id, "name": user.full_name, "role": user.role}
            for user in db.scalars(_eligible_bd_users().order_by(User.full_name, User.id))]


class ManagementClientRegistrationInput(ManagementClientInput):
    assigned_bd_user_id: int = Field(gt=0)


@router.post("", response_model=ManagementClientResponse, status_code=status.HTTP_201_CREATED)
def create_management_client(
    payload: ManagementClientRegistrationInput, request: Request,
    db: Session = Depends(get_db), auth: CurrentAuth = Depends(get_current_auth),
):
    _management_only(auth)
    _check_code(db, payload.client_code)
    assignee = db.scalar(_eligible_bd_users().where(User.id == payload.assigned_bd_user_id))
    if assignee is None:
        raise HTTPException(status_code=422, detail="Select an active BD Employee or BD Manager")
    row = ManagementClientIntake(
        **payload.model_dump(), source_person_name=auth.user.full_name,
        created_by_id=auth.user.id, updated_by_id=auth.user.id, is_active=True,
    )
    try:
        db.add(row)
        db.flush()
        record_audit(
            db, event_type="MANAGEMENT_CLIENT_REGISTERED", request=request, user=auth.user,
            module="management", target_type="management_client_intake", target_id=str(row.id),
            details={"client_code": row.client_code, "assigned_bd_user_id": assignee.id},
        )
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="Client registration conflicts with an existing record") from exc
    return ManagementClientResponse.model_validate(row).model_copy(update={"assigned_bd_name": assignee.full_name})


def _assigned_bd(auth: CurrentAuth = Depends(get_current_auth)) -> User:
    if auth.user.role not in {"bd", "bd_employee"} or auth.effective_role != auth.user.role or not auth.user.is_active:
        raise HTTPException(status_code=403, detail="Active BD account required")
    return auth.user


def _assigned_project_links(db: Session, actor: User):
    return select(ManagementProjectLink).join(
        ProjectWorkflow, ProjectWorkflow.project_id == ManagementProjectLink.project_id,
    ).join(
        ManagementClientIntake, ManagementClientIntake.id == ManagementProjectLink.management_client_id,
    ).where(
        ManagementClientIntake.assigned_bd_user_id == actor.id,
        ManagementProjectLink.bd_managed.is_(True),
        ProjectWorkflow.bd_owner_user_id == actor.id,
        ManagementProjectLink.project_id.not_in(hidden_project_ids(db)),
    )


@router.get("/assigned/assignment-options")
def assigned_management_options(db: Session = Depends(get_db), actor: User = Depends(_assigned_bd)):
    return _management_assignment_options(db)


@router.get("/assigned/summary")
def assigned_management_summary(db: Session = Depends(get_db), actor: User = Depends(_assigned_bd)):
    ids = list(db.scalars(_assigned_project_links(db, actor).with_only_columns(ManagementProjectLink.project_id)))
    return _management_financial_summary(db, ids)


@router.get("/assigned/tracking")
def assigned_management_tracking(db: Session = Depends(get_db), actor: User = Depends(_assigned_bd)):
    ids = list(db.scalars(_assigned_project_links(db, actor).with_only_columns(ManagementProjectLink.project_id)))
    return _management_tracking(db, ids)


@router.get("/assigned/{project_id}/tracking")
def assigned_management_tracking_detail(
    project_id: int, db: Session = Depends(get_db), actor: User = Depends(_assigned_bd),
):
    if db.scalar(_assigned_project_links(db, actor).where(ManagementProjectLink.project_id == project_id)) is None:
        raise HTTPException(status_code=404, detail="Assigned Management project not found")
    return _management_tracking_detail(db, project_id)


@router.get("/assigned/pending-count")
def assigned_management_pending_count(db: Session = Depends(get_db), actor: User = Depends(_assigned_bd)):
    # Count clients, not projects or unread notification messages. A saved project
    # (including a draft or pilot) satisfies the initial client assignment.
    has_project = select(ManagementProjectLink.project_id).where(
        ManagementProjectLink.management_client_id == ManagementClientIntake.id,
    ).exists()
    count = db.scalar(select(func.count(ManagementClientIntake.id)).where(
        ManagementClientIntake.assigned_bd_user_id == actor.id,
        ManagementClientIntake.is_active.is_(True),
        ~has_project,
    ))
    return {"count": int(count or 0)}


@router.get("/assigned")
def assigned_management_clients(db: Session = Depends(get_db), actor: User = Depends(_assigned_bd)):
    clients = db.scalars(select(ManagementClientIntake).where(
        ManagementClientIntake.assigned_bd_user_id == actor.id,
    ).order_by(ManagementClientIntake.client_name)).all()
    links = db.scalars(_assigned_project_links(db, actor).order_by(
        ManagementProjectLink.created_at.desc(), ManagementProjectLink.project_id.desc(),
    )).all()
    packages = _project_packages(db, [link.project_id for link in links])
    aggregates = file_aggregates_for_packages(db, [package.id for rows in packages.values() for package in rows])
    projects = []
    counts: dict[int, int] = {}
    for link in links:
        summary = _tracking_rollup(packages[link.project_id], aggregates)
        project = _project_payload(db, link)
        projects.append({**project, "client_id": link.management_client_id, "tracking": summary})
        counts[link.management_client_id] = counts.get(link.management_client_id, 0) + 1
    from app.modules.operations.client_dashboard_financials import attach_client_dashboard_financials
    attach_client_dashboard_financials(db, projects)
    return {"clients": [{
        **ManagementClientResponse.model_validate(client).model_dump(),
        "assigned_bd_name": actor.full_name, "bd_name": actor.full_name,
        "created_by_name": client.source_person_name,
        "updated_by_name": (updater.full_name if (updater := db.get(User, client.updated_by_id)) else None)
        if client.updated_by_id is not None else None,
        "project_count": counts.get(client.id, 0),
    } for client in clients], "projects": projects}


class AssignedManagementProjectCreate(WorkflowProjectCreate):
    project_type: Literal["regular", "free_pilot", "paid_pilot"]


@router.post("/assigned/projects", status_code=status.HTTP_201_CREATED)
def create_assigned_management_project(
    payload: AssignedManagementProjectCreate, request: Request,
    db: Session = Depends(get_db), actor: User = Depends(_assigned_bd),
):
    intake = db.scalar(select(ManagementClientIntake).where(
        ManagementClientIntake.id == payload.client_id, ManagementClientIntake.is_active.is_(True),
        ManagementClientIntake.assigned_bd_user_id == actor.id,
    ).with_for_update())
    if intake is None:
        raise HTTPException(status_code=404, detail="Assigned Management client not found")
    try:
        project, workflow = create_bd_project(db, actor=actor, payload=payload, management_intake=intake,
                                              management_project_type=payload.project_type)
        record_audit(db, event_type="MANAGEMENT_PROJECT_CREATED_BY_BD", request=request, user=actor,
                     module="management", target_type="finance_project", target_id=str(project.id),
                     details={"management_client_id": intake.id, "registered_by_id": intake.created_by_id})
        db.commit()
    except (ValueError, PermissionError, IntegrityError) as exc:
        db.rollback()
        if isinstance(exc, IntegrityError):
            raise HTTPException(status_code=409, detail="Project ID or client record already exists") from exc
        raise HTTPException(status_code=403 if isinstance(exc, PermissionError) else 422, detail=str(exc)) from exc
    return {"project_id": project.id, "project_code": project.project_code, "workflow_status": workflow.status,
            "commercial": commercial_summary(db, project_id=project.id)}


@router.put("/{client_id}", response_model=ManagementClientResponse)
def update_management_client(
    client_id: int, payload: ManagementClientInput, request: Request,
    db: Session = Depends(get_db), auth: CurrentAuth = Depends(get_current_auth),
):
    _management_only(auth)
    row = db.get(ManagementClientIntake, client_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Management client not found")
    _check_code(db, payload.client_code, exclude_id=row.id)
    linked_finance_client = db.scalar(select(FinanceClient).where(FinanceClient.client_code == row.client_code))
    if linked_finance_client is not None and linked_finance_client.source_team == "management":
        if payload.client_code != row.client_code:
            raise HTTPException(status_code=409, detail="Client ID cannot change after Finance has created a management project")
        # Keep the linked Finance invoice/client snapshot fields in sync without changing
        # the original management source, BD ownership or historical invoice records.
        linked_finance_client.client_name = payload.client_name
        linked_finance_client.client_email = payload.client_email
        linked_finance_client.contact_person_name = payload.contact_person_name
        linked_finance_client.contact_person_phone = payload.contact_person_phone or "Not provided"
        linked_finance_client.address = payload.address
        linked_finance_client.country = payload.country
        linked_finance_client.gst_number = payload.gst_number
        linked_finance_client.description = payload.work_description
        linked_finance_client.updated_by_id = auth.user.id
        if linked_finance_client.master_profile is not None:
            linked_finance_client.master_profile.organization_email = payload.organization_email
            linked_finance_client.master_profile.contact_person_email = payload.contact_person_email
            linked_finance_client.master_profile.task = payload.work_description
            linked_finance_client.master_profile.updated_by_id = auth.user.id
    for field, value in _values(payload).items():
        setattr(row, field, value)
    row.updated_by_id = auth.user.id
    try:
        record_audit(
            db, event_type="MANAGEMENT_CLIENT_UPDATED", request=request, user=auth.user,
            module="management", target_type="management_client_intake", target_id=str(row.id),
            details={"client_code": row.client_code, "source_person_name": row.source_person_name},
        )
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="Client ID already exists") from exc
    except Exception:
        db.rollback()
        raise
    db.refresh(row)
    return row


def _approval_flags(
    db: Session, *, link: ManagementProjectLink, workflow_status: str,
    summary: dict, viewer_user_id: int,
) -> dict:
    intake = db.get(ManagementClientIntake, link.management_client_id)
    workflow = db.get(ProjectWorkflow, link.project_id)
    approved = management_source_approval_event(db, link.project_id) is not None
    invoice_issued = db.scalar(select(ProjectInvoice.id).where(
        ProjectInvoice.project_id == link.project_id,
        ProjectInvoice.status != INVOICE_DRAFT,
    ).limit(1)) is not None
    fully_delivered = (
        summary["work_units"] > 0 and summary["rework_count"] == 0
        and all(summary["stages"][stage]["completed"] == summary["work_units"]
                for stage in ("production", "qc", "qa", "delivery"))
    )
    return {
        "source_approved": approved,
        "can_change_department": bool(
            not link.bd_managed and intake is not None and intake.created_by_id == viewer_user_id
            and workflow is not None and department_change_allowed(db, workflow)
        ),
        "can_revoke": bool(
            not link.bd_managed and intake is not None and intake.created_by_id == viewer_user_id
            and workflow is not None and workflow.status in {READY_FOR_BILLING, INVOICE_DRAFT}
            and approved and not invoice_issued
        ),
        "can_approve": bool(
            not link.bd_managed and intake is not None and intake.created_by_id == viewer_user_id
            and workflow is not None and workflow.operational_completed_at is not None
            and workflow_status in {APPROVAL_PENDING, FEEDBACK_NOT_SENT, READY_FOR_BILLING, INVOICE_DRAFT}
            and fully_delivered and not approved and not invoice_issued
        ),
    }


@router.get("/department-change-options")
def management_department_change_options(
    db: Session = Depends(get_db), auth: CurrentAuth = Depends(get_current_auth),
):
    _management_only(auth)
    return {
        "departments": [{"code": code, "label": department_label(code)} for code in SUPPORTED_DEPARTMENTS],
        "project_managers_by_department": {
            code: project_manager_options(db, department_code=code) for code in SUPPORTED_DEPARTMENTS
        },
    }


@router.post("/projects/{project_id}/change-department")
def management_change_project_department(
    project_id: int, payload: WorkflowDepartmentChange, request: Request,
    db: Session = Depends(get_db), auth: CurrentAuth = Depends(get_current_auth),
):
    _management_only(auth)
    link = db.get(ManagementProjectLink, project_id)
    if link is None:
        raise HTTPException(status_code=404, detail="Management project not found")
    if link.bd_managed:
        raise HTTPException(status_code=403, detail="This project is managed by its assigned BD owner and Finance")
    intake = db.get(ManagementClientIntake, link.management_client_id)
    if intake is None or intake.created_by_id != auth.user.id:
        raise HTTPException(status_code=403, detail="Only the original Management source can change the department")
    try:
        result = change_project_department_before_work(
            db, actor=auth.user, project_id=project_id,
            payload=payload, source="management",
        )
        record_audit(
            db, event_type="MANAGEMENT_PROJECT_DEPARTMENT_CHANGED", request=request,
            user=auth.user, module="management", target_type="finance_project",
            target_id=str(project_id), details=result,
        )
        db.commit()
        return result
    except PermissionError as exc:
        db.rollback()
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except Exception:
        db.rollback()
        raise


@router.post("/projects/{project_id}/approve")
def approve_management_project(
    project_id: int, request: Request,
    db: Session = Depends(get_db), auth: CurrentAuth = Depends(get_current_auth),
):
    """Only the original source may approve a fully delivered Management project."""
    _management_only(auth)
    link = db.get(ManagementProjectLink, project_id)
    if link is None:
        raise HTTPException(status_code=404, detail="Management project not found")
    if link.bd_managed:
        raise HTTPException(status_code=403, detail="This project is managed by its assigned BD owner and Finance")
    intake = db.get(ManagementClientIntake, link.management_client_id)
    if intake is None or intake.created_by_id != auth.user.id:
        raise HTTPException(status_code=403, detail="Only the original Management source may approve this project")
    try:
        workflow = db.scalar(select(ProjectWorkflow).where(
            ProjectWorkflow.project_id == project_id,
        ).with_for_update())
        if workflow is None:
            raise HTTPException(status_code=404, detail="Project workflow not found")
        if workflow.status not in {APPROVAL_PENDING, FEEDBACK_NOT_SENT, READY_FOR_BILLING, INVOICE_DRAFT}:
            raise HTTPException(status_code=409, detail="Project is not awaiting Management approval")
        if workflow.operational_completed_at is None:
            raise HTTPException(status_code=409, detail="Project has not completed operational delivery")
        if management_source_approval_event(db, project_id) is not None:
            raise HTTPException(status_code=409, detail="This project is already approved")
        if db.scalar(select(ProjectInvoice.id).where(
            ProjectInvoice.project_id == project_id, ProjectInvoice.status != INVOICE_DRAFT,
        ).limit(1)) is not None:
            raise HTTPException(status_code=409, detail="Invoice already raised; billing approval is locked")
        packages = _project_packages(db, [project_id]).get(project_id, [])
        aggregates = file_aggregates_for_packages(db, [package.id for package in packages])
        summary = _tracking_rollup(packages, aggregates)
        if not _approval_flags(db, link=link, workflow_status=APPROVAL_PENDING,
                               summary=summary, viewer_user_id=auth.user.id)["can_approve"]:
            raise HTTPException(status_code=409, detail="Production, QC, QA and Delivery must all be completed")
        draft_exists = db.scalar(select(ProjectInvoice.id).where(
            ProjectInvoice.project_id == project_id, ProjectInvoice.status == INVOICE_DRAFT,
        ).limit(1)) is not None
        approved_status = INVOICE_DRAFT if draft_exists else READY_FOR_BILLING
        _transition(
            db, workflow=workflow, actor=auth.user, status=approved_status,
            event_type=MANAGEMENT_SOURCE_APPROVED_EVENT,
            title="Original Management source approved project for billing",
            comments=f"Approved by {auth.user.full_name} after Production, QC, QA and Delivery.",
        )
        record_audit(
            db, event_type="MANAGEMENT_PROJECT_SOURCE_APPROVED", request=request, user=auth.user,
            module="management", target_type="finance_project", target_id=str(project_id),
            details={"project_code": db.get(FinanceProject, project_id).project_code,
                     "management_client_id": link.management_client_id,
                     "approved_by_user_id": auth.user.id},
        )
        # Resolve ONLY this original source's notification in the same transaction.
        resolve_notifications(
            db, recipient_user_ids=[auth.user.id],
            event_type="lifecycle.management_approval_requested",
            dedupe_key=f"lifecycle:management-approval:{project_id}",
            resolved_by_id=auth.user.id,
            resolution_note="Original Management source approved",
        )
        db.commit()
        return {"project_id": project_id, "workflow_status": approved_status,
                "approved_by_user_id": auth.user.id}
    except HTTPException:
        db.rollback()
        raise
    except Exception:
        db.rollback()
        raise


@router.post("/projects/{project_id}/revoke-approval")
def revoke_management_project_approval(
    project_id: int, request: Request,
    db: Session = Depends(get_db), auth: CurrentAuth = Depends(get_current_auth),
):
    """Withdraw original-source billing approval, unless an invoice was already raised."""
    _management_only(auth)
    link = db.get(ManagementProjectLink, project_id)
    if link is None:
        raise HTTPException(status_code=404, detail="Management project not found")
    if link.bd_managed:
        raise HTTPException(status_code=403, detail="This project is managed by its assigned BD owner and Finance")
    intake = db.get(ManagementClientIntake, link.management_client_id)
    if intake is None or intake.created_by_id != auth.user.id:
        raise HTTPException(status_code=403, detail="Only the original Management source may revoke approval")
    try:
        workflow = db.scalar(select(ProjectWorkflow).where(
            ProjectWorkflow.project_id == project_id,
        ).with_for_update())
        if workflow is None:
            raise HTTPException(status_code=404, detail="Project workflow not found")
        if workflow.status not in {READY_FOR_BILLING, INVOICE_DRAFT}:
            raise HTTPException(status_code=409, detail="Billing approval cannot be revoked at this stage")
        if management_source_approval_event(db, project_id) is None:
            raise HTTPException(status_code=409, detail="Management billing approval is not active")
        if db.scalar(select(ProjectInvoice.id).where(
            ProjectInvoice.project_id == project_id, ProjectInvoice.status != INVOICE_DRAFT,
        ).limit(1)) is not None:
            raise HTTPException(status_code=409, detail="Invoice already raised; approval is locked")
        draft_exists = db.scalar(select(ProjectInvoice.id).where(
            ProjectInvoice.project_id == project_id, ProjectInvoice.status == INVOICE_DRAFT,
        ).limit(1)) is not None
        next_status = INVOICE_DRAFT if draft_exists else APPROVAL_PENDING
        _transition(
            db, workflow=workflow, actor=auth.user, status=next_status,
            event_type=MANAGEMENT_SOURCE_REVOKED_EVENT,
            title="Original Management source revoked approval for billing",
            comments=f"Billing approval revoked by {auth.user.full_name}; Finance may not raise an invoice.",
        )
        record_audit(
            db, event_type="MANAGEMENT_PROJECT_SOURCE_APPROVAL_REVOKED", request=request, user=auth.user,
            module="management", target_type="finance_project", target_id=str(project_id),
            details={"project_code": db.get(FinanceProject, project_id).project_code,
                     "management_client_id": link.management_client_id,
                     "revoked_by_user_id": auth.user.id},
        )
        db.commit()
        return {"project_id": project_id, "workflow_status": next_status, "source_approved": False}
    except HTTPException:
        db.rollback()
        raise
    except Exception:
        db.rollback()
        raise

def _historical_rework_counts(db: Session, package_ids: list[int]) -> dict[int, int]:
    """Count distinct active files ever rejected during QC or QA."""
    if not package_ids:
        return {}

    rows = db.execute(
        select(
            WorkPackageItem.work_package_id,
            func.count(func.distinct(WorkPackageItem.id)),
        )
        .join(
            WorkPackageItemActivity,
            WorkPackageItemActivity.work_package_item_id == WorkPackageItem.id,
        )
        .where(
            WorkPackageItem.work_package_id.in_(package_ids),
            WorkPackageItem.is_active.is_(True),
            WorkPackageItemActivity.stage.in_(("qc", "qa")),
            WorkPackageItemActivity.status.in_(("rejected", "rework")),
        )
        .group_by(WorkPackageItem.work_package_id)
    ).all()

    return {package_id: int(count) for package_id, count in rows}


def _display_rework_count(packages, aggregates, historical_rework):
    """Historical file rework plus existing pending legacy-area rework."""
    count = 0
    for package in packages:
        agg = aggregates.get(package.id, {})
        if int(agg.get("files_expected") or 0) > 0:
            count += historical_rework.get(package.id, 0)
        elif int(agg.get("files_total") or 0) == 0:
            if (package.current_stage or "").lower() == "production_rework":
                count += 1
    return count


# Management tracking and project-specific source approval share the same records.
@router.get("/project-tracking")
def management_client_project_tracking(
    db: Session = Depends(get_db), auth: CurrentAuth = Depends(get_current_auth),
):
    _management_only(auth)
    links = db.scalars(select(ManagementProjectLink).order_by(
        ManagementProjectLink.created_at.desc(), ManagementProjectLink.project_id.desc(),
    )).all()
    project_ids = [link.project_id for link in links]
    packages_by_project = _project_packages(db, project_ids)
    all_packages = [package for packages in packages_by_project.values() for package in packages]
    aggregates = file_aggregates_for_packages(db, [package.id for package in all_packages])
    historical_rework = _historical_rework_counts(
        db, [package.id for package in all_packages]
    )
    last_activities = {}
    if project_ids:
        last_activities = dict(db.execute(select(
            WorkPackageItemActivity.project_id, func.max(WorkPackageItemActivity.updated_at),
        ).where(WorkPackageItemActivity.project_id.in_(project_ids)).group_by(
            WorkPackageItemActivity.project_id,
        )).all())

    projects = []
    by_client = {}
    for link in links:
        project = _project_payload(db, link)
        summary = _tracking_rollup(
            packages_by_project[link.project_id], aggregates,
            last_activities.get(link.project_id),
        )
        display_summary = {
            **summary,
            "rework_count": _display_rework_count(
                packages_by_project[link.project_id], aggregates, historical_rework,
            ),
        }
        projects.append({**project, "tracking": display_summary, **_approval_flags(
            db, link=link, workflow_status=project["workflow_status"],
            summary=summary, viewer_user_id=auth.user.id,
        )})
        by_client.setdefault(link.management_client_id, []).append(summary)

    clients = {}
    for client_id, summaries in by_client.items():
        work_units = sum(item["work_units"] for item in summaries)
        stage_completed = sum(
            item["stages"][stage]["completed"]
            for item in summaries for stage in ("production", "qc", "qa", "delivery")
        )
        clients[str(client_id)] = {
            "project_count": len(summaries),
            "active_projects": sum(
                item["work_units"] == 0 or
                item["stages"]["delivery"]["completed"] < item["work_units"]
                for item in summaries
            ),
            "completed_projects": sum(
                item["work_units"] > 0 and
                item["stages"]["delivery"]["completed"] == item["work_units"]
                for item in summaries
            ),
            "overall_percent": round(100 * stage_completed / (4 * work_units), 1)
            if work_units else 0.0,
            "work_units": work_units,
        }
    return {"as_of": utc_now().isoformat(), "projects": projects, "clients": clients}


@router.get("/project-tracking/{project_id}")
def management_client_project_tracking_detail(
    project_id: int, db: Session = Depends(get_db),
    auth: CurrentAuth = Depends(get_current_auth),
):
    _management_only(auth)
    link = db.get(ManagementProjectLink, project_id)
    if link is None:
        raise HTTPException(status_code=404, detail="Management project not found")
    packages = _project_packages(db, [project_id]).get(project_id, [])
    package_ids = [package.id for package in packages]
    aggregates = file_aggregates_for_packages(db, package_ids)
    historical_rework = _historical_rework_counts(db, package_ids)
    rows = build_item_rows(db, package_ids)
    active_packages = {row["work_package_id"] for row in rows if row["is_active"]}
    package_by_id = {package.id: package for package in packages}
    file_rows = []
    for row in rows:
        package = package_by_id[row["work_package_id"]]
        file_rows.append({
            "work_package_item_id": row["work_package_item_id"],
            "package_code": package.package_code,
            "item_number": row["item_number"], "item_name": row.get("item_name"),
            "is_active": row["is_active"], "tracking_basis": "file_activity",
            "production": "rework" if row.get("production_rework_pending") else row["production_status"],
            "qc": row["qc_status"], "qa": row["qa_status"],
            "delivery": row["delivery_status"],
            "production_completed_at": row.get("production_completed_at"),
            "qc_completed_at": row.get("qc_end"),
            "qa_completed_at": row.get("qa_end"),
            "delivered_at": row.get("delivery_at"),
            "production_employee": row.get("production_employee"),
            "qc_employee": row.get("qc_employee"),
            "qa_employee": row.get("qa_employee"),
        })
    for package in packages:
        if package.id in active_packages:
            continue
        # Area-only legacy work is counted once; inactive-only files are not.
        if any(row["work_package_id"] == package.id for row in rows):
            continue
        stage = (package.current_stage or "").lower()
        legacy = _legacy_stage_counts(package)
        file_rows.append({
            "work_package_item_id": None,
            "package_code": package.package_code,
            "item_number": package.package_code,
            "item_name": package.package_name,
            "is_active": True, "tracking_basis": "legacy_area",
            "production": "rework" if stage == "production_rework" else
                ("completed" if legacy["production"] else package.production_state),
            "qc": "passed" if legacy["qc"] else package.qc_state,
            "qa": "passed" if legacy["qa"] else package.qa_state,
            "delivery": "delivered" if legacy["delivery"] else "pending",
            "production_completed_at": package.production_completed_at.isoformat()
                if package.production_completed_at else None,
            "qc_completed_at": package.qc_submitted_at.isoformat()
                if package.qc_submitted_at else None,
            "qa_completed_at": package.qa_submitted_at.isoformat()
                if package.qa_submitted_at else None,
            "delivered_at": package.delivered_at.isoformat() if package.delivered_at else None,
            "production_employee": None, "qc_employee": None, "qa_employee": None,
        })
    activity_at = db.scalar(select(func.max(WorkPackageItemActivity.updated_at)).where(
        WorkPackageItemActivity.project_id == project_id,
    ))
    project = _project_payload(db, link)
    summary = _tracking_rollup(packages, aggregates, activity_at)
    display_summary = {
        **summary,
        "rework_count": _display_rework_count(
            packages, aggregates, historical_rework,
        ),
    }
    return {
        "project_id": project_id,
        "as_of": utc_now().isoformat(),
        "project": {**project, **_approval_flags(
            db, link=link, workflow_status=project["workflow_status"],
            summary=summary, viewer_user_id=auth.user.id,
        )},
        "summary": display_summary,
        "files": file_rows,
    }


# NAKSHA_MGMT_NEW_PROJECT_REQUEST_V1 - separate from the original client intake.
class AdditionalProjectRequestInput(BaseModel):
    management_client_id: int = Field(gt=0)
    project_name: str = Field(min_length=2, max_length=255)
    scope_text: str = Field(min_length=2, max_length=5000)
    expected_start_date: str | None = Field(default=None, max_length=10)
    remarks: str | None = Field(default=None, max_length=2000)
    project_type: str = Field(default="regular", pattern="^(regular|pilot)$")
    pilot_payment_type: str | None = Field(default=None, pattern="^(free|paid)$")

    @model_validator(mode="after")
    def enforce_free_pilot(self):
        if self.project_type == "pilot":
            if self.pilot_payment_type not in (None, "free"):
                raise ValueError("Paid Pilots are not allowed")
            self.pilot_payment_type = "free"
        elif self.pilot_payment_type is not None:
            raise ValueError(
                "Regular Projects cannot have a pilot payment type"
            )
        return self



def _additional_request_payload(db: Session, row: ManagementAdditionalProjectRequest) -> dict:
    client = db.get(ManagementClientIntake, row.management_client_id)
    project = db.get(FinanceProject, row.created_project_id) if row.created_project_id else None
    return {
        "id": row.id, "management_client_id": row.management_client_id,
        "client_code": client.client_code if client else "", "client_name": client.client_name if client else "",
        "source_person_name": client.source_person_name if client else "",
        "project_name": row.project_name or "", "scope_text": row.scope_text or "",
        "expected_start_date": row.expected_start_date.date().isoformat() if row.expected_start_date else None,
        "remarks": row.remarks, "status": row.status,
        "project_type": row.project_type or "regular",
        "pilot_payment_type": row.pilot_payment_type,
        "created_project_id": row.created_project_id,
        "created_project_code": project.project_code if project else None,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "completed_at": row.completed_at.isoformat() if row.completed_at else None,
    }


@router.get("/additional-project-requests")
def list_my_additional_project_requests(
    db: Session = Depends(get_db), auth: CurrentAuth = Depends(get_current_auth),
):
    _management_only(auth)
    rows = db.scalars(select(ManagementAdditionalProjectRequest).order_by(ManagementAdditionalProjectRequest.created_at.desc(),
               ManagementAdditionalProjectRequest.id.desc())).all()
    return [_additional_request_payload(db, row) for row in rows]


@router.post("/additional-project-requests", status_code=status.HTTP_201_CREATED)
def submit_additional_project_request(
    payload: AdditionalProjectRequestInput, request: Request,
    db: Session = Depends(get_db), auth: CurrentAuth = Depends(get_current_auth),
):
    _management_only(auth)
    from datetime import date, datetime
    if payload.project_type == "pilot" and payload.pilot_payment_type not in {"free", "paid"}:
        raise HTTPException(status_code=422, detail="Select Free Pilot or Paid Pilot")
    if payload.project_type == "regular" and payload.pilot_payment_type is not None:
        raise HTTPException(status_code=422, detail="Regular projects cannot have a pilot payment type")
    try:
        # Lock the client so two clicks cannot create competing pending requests.
        client = db.scalar(select(ManagementClientIntake).where(
            ManagementClientIntake.id == payload.management_client_id,
            ManagementClientIntake.assigned_bd_user_id.is_(None),
        ).with_for_update())
        if client is None or not client.is_active:
            raise HTTPException(status_code=404, detail="Active Management client not found")
        # Both authorised Management accounts may request projects.
        # The original client source retains post-delivery approval authority.
        exists = db.scalar(select(ManagementAdditionalProjectRequest.id).where(
            ManagementAdditionalProjectRequest.management_client_id == client.id,
            ManagementAdditionalProjectRequest.status == "PENDING",
        ).limit(1))
        if exists is not None:
            raise HTTPException(status_code=409, detail="This client already has a pending new-project request")
        if len(payload.project_name.strip()) < 2 or len(payload.scope_text.strip()) < 2:
            raise HTTPException(status_code=422, detail="Project name and scope must each contain at least two characters")
        date_value = None
        if payload.expected_start_date:
            try:
                date_value = datetime.combine(date.fromisoformat(payload.expected_start_date), datetime.min.time())
            except ValueError as exc:
                raise HTTPException(status_code=422, detail="Expected start date must be YYYY-MM-DD") from exc
        row = ManagementAdditionalProjectRequest(
            management_client_id=client.id, requested_by_id=auth.user.id,
            project_name=payload.project_name.strip(), scope_text=payload.scope_text.strip(),
            expected_start_date=date_value, remarks=(payload.remarks or "").strip() or None,
            project_type=payload.project_type,
            pilot_payment_type=payload.pilot_payment_type,
            status="PENDING",
        )
        db.add(row)
        db.flush()
        record_audit(db, event_type="MANAGEMENT_ADDITIONAL_PROJECT_REQUESTED", request=request,
            user=auth.user, module="management", target_type="management_additional_project_request",
            target_id=str(row.id), details={"management_client_id": client.id, "client_code": client.client_code})
        create_global_notification(db,
            event_type="management.additional_project.requested", category="approval",
            title="Existing Management client needs another project",
            message=f"{client.client_code} - {client.client_name}: {row.project_name} requested by {auth.user.full_name}.",
            target_url="/finance/projects/legacy-requests" + ("?type=pilot" if row.project_type == "pilot" else ""),
            recipient_roles=["finance"],
            dedupe_key=f"mgmt_add_project_request_{row.id}", severity="info", requires_action=True,
            metadata={"request_id": row.id, "client_id": client.id})
        db.commit()
        db.refresh(row)
        return _additional_request_payload(db, row)
    except HTTPException:
        db.rollback()
        raise
    except Exception:
        db.rollback()
        raise
