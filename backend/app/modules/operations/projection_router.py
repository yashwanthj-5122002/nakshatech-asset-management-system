"""Project Projections & Productivity Reporting endpoints.

Mounted through ``operations.router`` so the paths are
``/api/operations/projections/...``. Every endpoint enforces role-based access
server-side (never frontend button visibility alone):

* Project Managers of the project — create/revise projections, correct working
  hours, monitor actual hours, download fully delivered reports.
* Management / Admin — view projections & productivity, download delivered
  reports.
* Employees & Team Leads — read-only projection for their assigned projects.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import Response
from sqlalchemy.orm import Session

from app.api.dependencies import CurrentAuth, get_current_auth
from app.core.department_access import ensure_project_department_access
from app.core.roles import ADMIN_ROLE, MANAGEMENT_ROLE, role_is_allowed
from app.models.entities import User
from app.modules.employee_portal.service import record_audit
from app.modules.finance.models import FinanceProject
from app.modules.operations import projection_service as svc
from app.modules.operations.projection_models import (
    CORRECTION_SOURCE_ITEM,
    CORRECTION_SOURCE_SESSION,
)
from app.modules.operations.projection_reporting import build_project_report_workbook
from app.modules.operations.schemas import ProjectProjectionInput, WorkingHourCorrectionInput
from app.core.database import get_db

router = APIRouter(prefix="/projections", tags=["Project Projections & Productivity"])


def _role(auth: CurrentAuth) -> str:
    return (auth.effective_role or "").strip().lower()


def _audit(request: Request, db: Session, auth: CurrentAuth, event: str, target_id: int, details: dict) -> None:
    record_audit(
        db,
        event_type=event,
        request=request,
        user=auth.user,
        module="operations",
        target_type="finance_project",
        target_id=str(target_id),
        details=details,
    )


def _ensure_project(db: Session, project_id: int) -> FinanceProject:
    project = db.get(FinanceProject, project_id)
    if project is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")
    return project


def _guard_view(db: Session, auth: CurrentAuth, project_id: int) -> None:
    _ensure_project(db, project_id)
    ensure_project_department_access(db, auth.user, _role(auth), project_id)
    if not svc.can_view_projection(db, auth.user, _role(auth), project_id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You can only view projections for projects you are assigned to",
        )


def _guard_manage(db: Session, auth: CurrentAuth, project_id: int) -> None:
    _ensure_project(db, project_id)
    ensure_project_department_access(db, auth.user, _role(auth), project_id)
    if not svc.can_manage_projection(db, auth.user, _role(auth), project_id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only the assigned Project Manager can change projections for this project",
        )


def _guard_review_hours(db: Session, auth: CurrentAuth, project_id: int) -> None:
    _ensure_project(db, project_id)
    ensure_project_department_access(db, auth.user, _role(auth), project_id)
    if not svc.can_review_hours(db, auth.user, _role(auth), project_id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only the assigned Project Manager, Management or Admin can review working hours",
        )


@router.post("/projects/{project_id}")
def save_or_revise_projection(
    project_id: int,
    payload: ProjectProjectionInput,
    request: Request,
    db: Session = Depends(get_db),
    auth: CurrentAuth = Depends(get_current_auth),
):
    """Create the original projection or record a new revision (append-only)."""
    _guard_manage(db, auth, project_id)
    try:
        result = svc.save_projection(
            db, actor=auth.user, project_id=project_id, payload=payload, source="revision_api"
        )
        _audit(
            request, db, auth,
            "WORKFLOW_PM_PROJECTION_SAVED" if result["created"] else "WORKFLOW_PM_PROJECTION_UNCHANGED",
            project_id,
            {"version": result["version"], "mode": payload.estimation_mode,
             "created": result["created"]},
        )
        db.commit()
    except HTTPException:
        db.rollback()
        raise
    except PermissionError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
    return {
        "project_id": project_id,
        "created": result["created"],
        "version": result["version"],
        "projection": svc.projection_payload(result["projection"]),
    }


@router.get("/projects/{project_id}")
def get_projection(
    project_id: int,
    db: Session = Depends(get_db),
    auth: CurrentAuth = Depends(get_current_auth),
):
    """Read-only projection (original, latest, full revision history)."""
    _guard_view(db, auth, project_id)
    summary = svc.projection_summary(db, project_id)
    summary["can_edit"] = svc.can_manage_projection(db, auth.user, _role(auth), project_id)
    summary["delivery"] = svc.delivery_state(db, project_id)
    summary["can_download_report"] = bool(
        svc.can_download_report(db, auth.user, _role(auth), project_id)
        and summary["delivery"]["fully_delivered"]
    )
    return summary


@router.get("/projects/{project_id}/monitoring")
def projection_monitoring(
    project_id: int,
    db: Session = Depends(get_db),
    auth: CurrentAuth = Depends(get_current_auth),
):
    """Live manager monitoring: projections vs actual/reportable hours."""
    _guard_review_hours(db, auth, project_id)
    return svc.monitoring_payload(db, project_id, actor=auth.user, role=_role(auth))


@router.post("/projects/{project_id}/corrections")
def create_working_hour_correction(
    project_id: int,
    payload: WorkingHourCorrectionInput,
    request: Request,
    db: Session = Depends(get_db),
    auth: CurrentAuth = Depends(get_current_auth),
):
    """Append a working-hour correction; original records are never modified."""
    _guard_manage(db, auth, project_id)
    if payload.source not in {CORRECTION_SOURCE_ITEM, CORRECTION_SOURCE_SESSION}:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Unknown work record source")
    try:
        correction = svc.apply_correction(db, actor=auth.user, project_id=project_id, payload=payload)
        _audit(request, db, auth, "WORKFLOW_PM_WORKING_HOUR_CORRECTED", project_id, {
            "source": payload.source,
            "record_id": payload.record_id,
            "corrected_hours": payload.corrected_hours,
            "remarks": payload.remarks,
        })
        db.commit()
    except HTTPException:
        db.rollback()
        raise
    except PermissionError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
    return {
        "project_id": project_id,
        "correction_id": int(correction.id),
        "corrected_hours": round(correction.corrected_duration_seconds / 3600.0, 4),
    }


@router.get("/projects/{project_id}/corrections")
def list_working_hour_corrections(
    project_id: int,
    db: Session = Depends(get_db),
    auth: CurrentAuth = Depends(get_current_auth),
):
    """Append-only correction history for the project."""
    _guard_review_hours(db, auth, project_id)
    return {"project_id": project_id, "corrections": svc.correction_history(db, project_id)}


@router.get("/projects/{project_id}/report.xlsx")
def download_project_report(
    project_id: int,
    db: Session = Depends(get_db),
    auth: CurrentAuth = Depends(get_current_auth),
):
    """Single-sheet productivity report. Backend-enforced: only after FULL delivery."""
    _ensure_project(db, project_id)
    ensure_project_department_access(db, auth.user, _role(auth), project_id)
    if not svc.can_download_report(db, auth.user, _role(auth), project_id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only the assigned Project Manager, Management or Admin can download this report",
        )
    delivery = svc.delivery_state(db, project_id)
    if not delivery["fully_delivered"]:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "The final project report is available only after full project delivery is "
                "confirmed by the existing delivery workflow"
                + (" (partial delivery detected)" if delivery["partial"] else "")
            ),
        )
    try:
        content, filename = build_project_report_workbook(db, project_id)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
