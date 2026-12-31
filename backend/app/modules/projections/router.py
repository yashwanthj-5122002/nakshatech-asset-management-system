"""Projections API.

Every endpoint enforces role-based access on the server. Frontend button
visibility is never the only protection: list, detail, aggregate, export and
mutation endpoints all check the caller's role and project scope.
"""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import Response
from sqlalchemy import case, func, or_, select
from sqlalchemy.orm import Session

from app.api.dependencies import CurrentAuth, get_current_auth
from app.core.database import get_db
from app.models.entities import User
from app.modules.employee_portal.service import record_audit
from app.modules.finance.models import FinanceClient, FinanceProject
from app.modules.operations.models import BDOpportunity
from app.modules.projections import analytics, reporting, exchange_rates
from app.modules.projections import service as core
from app.modules.projections.models import BusinessProjection
from app.modules.projections.schemas import (
    BusinessProjectionCreate,
    BusinessProjectionUpdate,
    ConfigUpdateRequest,
    DashboardFilters,
    LinkProjectRequest,
    ManpowerRequirementInput,
    MilestoneInput,
    ProjectForecastInput,
    WorkflowActionRequest,
)

router = APIRouter(prefix="/projections", tags=["Projections"])


def _role(auth: CurrentAuth) -> str:
    return core.normalize_role(auth.effective_role)


def _require_module(role: str) -> None:
    if not core.can_view_module(role):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Projections are not available for your role",
        )


def _require_financial(role: str) -> None:
    if not core.can_view_financials(role):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You are not authorized to view company financial projections",
        )


def _filters(
    horizon: str = Query(default="6m", pattern="^(3m|6m|12m|fy|custom)$"),
    start_date: date | None = None,
    end_date: date | None = None,
    department_code: str | None = None,
    client_id: int | None = None,
    project_manager_id: int | None = None,
    project_type: str | None = None,
    stage: str | None = None,
    project_status: str | None = None,
    scenario: str = Query(default="confirmed", pattern="^(confirmed|weighted|all)$"),
) -> DashboardFilters:
    return DashboardFilters(
        horizon=horizon, start_date=start_date, end_date=end_date,
        department_code=department_code, client_id=client_id,
        project_manager_id=project_manager_id, project_type=project_type,
        stage=stage, project_status=project_status, scenario=scenario,
    )


def _audit(request: Request, db: Session, auth: CurrentAuth, event: str, target_id: int,
           details: dict) -> None:
    try:
        record_audit(
            db, event_type=event, request=request, user=auth.user, module="projections",
            target_type="business_projection", target_id=str(target_id), details=details,
        )
    except Exception:  # auditing must not break a valid business change
        db.rollback()


def _failure(db: Session, exc: Exception) -> HTTPException:
    db.rollback()
    if isinstance(exc, PermissionError):
        return HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc))
    if isinstance(exc, LookupError):
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    if isinstance(exc, core.ProjectionConflict):
        return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    if isinstance(exc, ValueError):
        return HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc))
    return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Request could not be completed")


def _get_projection(db: Session, projection_id: int) -> BusinessProjection:
    row = db.get(BusinessProjection, projection_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Business projection not found")
    return row


def _detail_payload(db: Session, actor: User, role: str, row: BusinessProjection) -> dict:
    if not core.can_view_projection(db, actor, role, row):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You are not authorized to view this business projection",
        )
    payload = core.projection_payload(db, row, financial=analytics._payload_financial(role))
    payload["can_edit"] = core.can_edit_projection(actor, role, row)
    payload["can_review"] = role in core.REVIEW_ROLES
    payload["revisions"] = core.business_revisions(db, row.id)
    return payload


# ---------------------------------------------------------------------------
# Metadata, configuration and dashboard
# ---------------------------------------------------------------------------

@router.get("/meta")
def meta(db: Session = Depends(get_db), auth: CurrentAuth = Depends(get_current_auth)):
    try:
        return analytics.module_meta(db, user=auth.user, role=_role(auth))
    except Exception as exc:
        raise _failure(db, exc) from exc


@router.get("/config")
def get_config(db: Session = Depends(get_db), auth: CurrentAuth = Depends(get_current_auth)):
    _require_module(_role(auth))
    return core.get_config(db)


@router.put("/config")
def update_config(payload: ConfigUpdateRequest, db: Session = Depends(get_db),
                  auth: CurrentAuth = Depends(get_current_auth)):
    if not core.can_configure(_role(auth)):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                            detail="Only Management or Admin can change projection configuration")
    try:
        result = core.save_config(db, actor=auth.user, payload=payload)
        db.commit()
        return result
    except Exception as exc:
        raise _failure(db, exc) from exc


@router.get("/dashboard")
def dashboard(filters: DashboardFilters = Depends(_filters),
              db: Session = Depends(get_db), auth: CurrentAuth = Depends(get_current_auth)):
    _require_module(_role(auth))
    try:
        return analytics.dashboard(db, user=auth.user, role=_role(auth), filters=filters)
    except Exception as exc:
        raise _failure(db, exc) from exc


@router.get("/financial")
def financial(filters: DashboardFilters = Depends(_filters),
              db: Session = Depends(get_db), auth: CurrentAuth = Depends(get_current_auth)):
    _require_financial(_role(auth))
    try:
        return analytics.financial_forecast(db, user=auth.user, role=_role(auth), filters=filters)
    except Exception as exc:
        raise _failure(db, exc) from exc


@router.get("/payments")
def payments(filters: DashboardFilters = Depends(_filters),
             db: Session = Depends(get_db), auth: CurrentAuth = Depends(get_current_auth)):
    _require_financial(_role(auth))
    try:
        return analytics.payment_forecast(db, user=auth.user, role=_role(auth), filters=filters)
    except Exception as exc:
        raise _failure(db, exc) from exc


@router.get("/manpower")
def manpower(
    scenario: str = Query(default="confirmed", pattern="^(confirmed|weighted|all)$"),
    months: int = Query(default=12, ge=1, le=24),
    department_code: str | None = None,
    db: Session = Depends(get_db),
    auth: CurrentAuth = Depends(get_current_auth),
):
    _require_module(_role(auth))
    try:
        return analytics.manpower_forecast(
            db, scenario=scenario, months=months, department_code=department_code
        )
    except Exception as exc:
        raise _failure(db, exc) from exc


@router.get("/history")
def history(
    period: str = Query(default="recent", pattern="^(recent|this_month|last_month|this_quarter|this_fy|custom)$"),
    include_lost: bool = True,
    filters: DashboardFilters = Depends(_filters),
    db: Session = Depends(get_db),
    auth: CurrentAuth = Depends(get_current_auth),
):
    _require_module(_role(auth))
    try:
        return analytics.history(db, user=auth.user, role=_role(auth), filters=filters,
                                 period=period, include_lost=include_lost)
    except Exception as exc:
        raise _failure(db, exc) from exc


@router.post("/alerts/run")
def run_alerts(request: Request, db: Session = Depends(get_db),
               auth: CurrentAuth = Depends(get_current_auth)):
    try:
        result = analytics.run_alerts(db, actor=auth.user, role=_role(auth))
        db.commit()
        return result
    except Exception as exc:
        raise _failure(db, exc) from exc


# ---------------------------------------------------------------------------
# Options (reuse existing masters; no duplicate client or BD rows)
# ---------------------------------------------------------------------------

@router.get("/exchange-rate")
def current_exchange_rate(currency: str = Query(pattern="^[A-Z]{3}$"),
                          auth: CurrentAuth = Depends(get_current_auth)):
    _require_module(_role(auth))
    rate, updated, stale = exchange_rates.quote(currency)
    return {"currency": currency, "rate": core._number(rate), "updated_at": core._iso(updated), "stale": stale}


def _previous_clients(user: User, role: str):
    """Unlinked client history, subject to the same visibility rules as pipeline rows."""
    stmt = select(BusinessProjection).where(
        BusinessProjection.client_id.is_(None),
        func.trim(BusinessProjection.client_name) != "",
    )
    scope = core.visible_pipeline_clause(user, role)
    return stmt.where(scope) if scope is not None else stmt


def _history_items(rows):
    return [{"id": row.id, "name": row.name, "stage": row.stage,
             "expected_value": core._number(row.expected_value), "currency": row.currency,
             "project_location": row.project_location}
            for row in rows]


@router.get("/options/clients")
def client_options(search: str | None = None, limit: int = Query(default=50, ge=1, le=200),
                   include_history: bool = False,
                   db: Session = Depends(get_db), auth: CurrentAuth = Depends(get_current_auth)):
    role = _role(auth)
    if not core.can_register(role):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                            detail="You are not authorized to register opportunities")
    term = (search or "").strip().lower()
    master_name = func.lower(func.trim(FinanceClient.client_name))
    stmt = select(FinanceClient).where(FinanceClient.is_active.is_(True))
    if term:
        stmt = stmt.where(or_(
            master_name.contains(term, autoescape=True),
            func.lower(FinanceClient.client_code).contains(term, autoescape=True),
        )).order_by(case((master_name == term, 0), else_=1))
    rows = db.scalars(stmt.order_by(FinanceClient.client_name.asc()).limit(limit)).all()
    items = [{"id": row.id, "client_code": row.client_code, "client_name": row.client_name,
              "country": row.country, "source": "master"} for row in rows]
    if include_history and term:
        history_name = func.lower(func.trim(BusinessProjection.client_name))
        # Do not present an unlinked snapshot as a second client if an active
        # Client Master record already exists for that exact normalized name.
        master_exists = select(FinanceClient.id).where(
            FinanceClient.is_active.is_(True), master_name == history_name
        ).correlate(BusinessProjection).exists()
        latest_ids = _previous_clients(auth.user, role).where(
            history_name.contains(term, autoescape=True), ~master_exists
        ).with_only_columns(func.max(BusinessProjection.id)).group_by(history_name)
        history = db.scalars(select(BusinessProjection).where(
            BusinessProjection.id.in_(latest_ids)
        ).order_by(case((history_name == term, 0), else_=1), BusinessProjection.id.desc()).limit(limit)).all()
        items.extend({"id": row.id, "client_code": "", "client_name": row.client_name,
                      "country": row.country, "source": "projection"} for row in history)
        items.sort(key=lambda item: (
            item["client_name"].strip().lower() != term, item["source"] != "master",
            item["client_name"].lower()))
    return {"items": items[:limit]}


@router.get("/options/previous-clients/{projection_id}")
def previous_client_autofill(projection_id: int, db: Session = Depends(get_db),
                             auth: CurrentAuth = Depends(get_current_auth)):
    role = _role(auth)
    if not core.can_register(role):
        raise HTTPException(status_code=403, detail="Client lookup not available for your role")
    stmt = _previous_clients(auth.user, role)
    row = db.scalar(stmt.where(BusinessProjection.id == projection_id))
    if row is None:
        raise HTTPException(status_code=404, detail="Previous client not found")
    history = db.scalars(stmt.where(
        func.lower(func.trim(BusinessProjection.client_name)) == row.client_name.strip().lower()
    ).order_by(BusinessProjection.id.desc()).limit(50)).all()
    latest = history[0]
    projects = db.scalars(select(FinanceProject).where(
        FinanceProject.id.in_([p.linked_project_id for p in history if p.linked_project_id])
    ).order_by(FinanceProject.id.desc())).all()
    return {
        "id": latest.id, "source": "projection", "client_code": "",
        "client_name": latest.client_name,
        "client_organization": next((p.client_organization for p in history if p.client_organization),
                                    latest.client_name),
        "country": next((p.country for p in history if p.country), None),
        "source_person_name": None,
        "projects": [{"id": p.id, "project_code": p.project_code, "project_name": p.project_name}
                     for p in projects],
        "opportunities": _history_items(history),
    }


@router.get("/options/clients/{client_id}")
def client_autofill(client_id: int, db: Session = Depends(get_db),
                    auth: CurrentAuth = Depends(get_current_auth)):
    if not core.can_register(_role(auth)):
        raise HTTPException(status_code=403, detail="Client lookup not available for your role")
    client = db.get(FinanceClient, client_id)
    if client is None or not client.is_active:
        raise HTTPException(status_code=404, detail="Client not found")
    projects = db.scalars(select(FinanceProject).where(
        FinanceProject.client_id == client_id).order_by(FinanceProject.id.desc()).limit(50)).all()
    projections = analytics._pipeline_rows(db, auth.user, _role(auth), DashboardFilters(client_id=client_id),
                                          include_closed=True)
    # Recover pre-registration history for an unambiguous Client Master name.
    same_name = func.lower(func.trim(FinanceClient.client_name)) == client.client_name.strip().lower()
    if db.scalar(select(func.count()).select_from(FinanceClient).where(
        FinanceClient.is_active.is_(True), same_name
    )) == 1:
        previous = db.scalars(_previous_clients(auth.user, _role(auth)).where(
            func.lower(func.trim(BusinessProjection.client_name)) == client.client_name.strip().lower()
        ).order_by(BusinessProjection.id.desc()).limit(50)).all()
        projections = sorted([*projections, *previous], key=lambda row: row.id, reverse=True)
    return {
        "id": client.id, "source": "master", "client_code": client.client_code, "client_name": client.client_name,
        "client_organization": client.client_name,
        "country": client.country, "source_person_name": client.source_person_name,
        "contact_person_name": client.contact_person_name if _role(auth) in {core.MANAGEMENT_ROLE, core.ADMIN_ROLE} else None,
        "contact_person_phone": client.contact_person_phone if _role(auth) in {core.MANAGEMENT_ROLE, core.ADMIN_ROLE} else None,
        "client_email": client.client_email if _role(auth) in {core.MANAGEMENT_ROLE, core.ADMIN_ROLE} else None,
        "projects": [{"id": project.id, "project_code": project.project_code,
                      "project_name": project.project_name} for project in projects],
        "opportunities": _history_items(projections[:50]),
    }


@router.get("/options/bd-opportunities")
def bd_opportunity_options(search: str | None = None, limit: int = Query(default=50, ge=1, le=200),
                           db: Session = Depends(get_db),
                           auth: CurrentAuth = Depends(get_current_auth)):
    role = _role(auth)
    if not core.can_register(role):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                            detail="You are not authorized to link BD opportunities")
    stmt = select(BDOpportunity).outerjoin(
        BusinessProjection, BusinessProjection.bd_opportunity_id == BDOpportunity.id
    ).where(
        BDOpportunity.linked_project_id.is_(None),
        BusinessProjection.id.is_(None),
    )
    if role == core.BD_EMPLOYEE_ROLE or (role in core.PM_ESTIMATION_ROLES and not core._is_privileged(role)):
        stmt = stmt.where(BDOpportunity.owner_user_id == auth.user.id)
    if search:
        stmt = stmt.where(or_(
            BDOpportunity.opportunity_code.ilike(f"%{search}%"),
            BDOpportunity.title.ilike(f"%{search}%"),
        ))
    rows = db.scalars(stmt.order_by(BDOpportunity.created_at.desc()).limit(limit)).all()
    return {"items": [
        {"id": row.id, "opportunity_code": row.opportunity_code, "title": row.title,
         "client_name": row.client_name_snapshot, "stage": row.stage,
         "expected_value": float(row.expected_value) if row.expected_value is not None else None}
        for row in rows
    ]}


@router.get("/options/projects")
def project_options(search: str | None = None, limit: int = Query(default=50, ge=1, le=200),
                    db: Session = Depends(get_db), auth: CurrentAuth = Depends(get_current_auth)):
    role = _role(auth)
    if role not in {core.BD_ROLE, core.MANAGEMENT_ROLE, core.ADMIN_ROLE, core.SOFTWARE_TEAM_ROLE,
                    core.FINANCE_ROLE}:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                            detail="You are not authorized to link projects")
    stmt = select(FinanceProject).outerjoin(
        BusinessProjection, BusinessProjection.linked_project_id == FinanceProject.id
    ).where(BusinessProjection.id.is_(None))
    if search:
        stmt = stmt.where(or_(
            FinanceProject.project_code.ilike(f"%{search}%"),
            FinanceProject.project_name.ilike(f"%{search}%"),
        ))
    rows = db.scalars(stmt.order_by(FinanceProject.id.desc()).limit(limit)).all()
    return {"items": [
        {"id": row.id, "project_code": row.project_code, "project_name": row.project_name}
        for row in rows
    ]}


# ---------------------------------------------------------------------------
# Business projections
# ---------------------------------------------------------------------------

@router.get("/opportunities")
def list_opportunities(
    filters: DashboardFilters = Depends(_filters),
    include_closed: bool = False,
    search: str | None = None,
    page: int = Query(default=1, ge=1),
    size: int = Query(default=25, ge=1, le=200),
    db: Session = Depends(get_db),
    auth: CurrentAuth = Depends(get_current_auth),
):
    _require_module(_role(auth))
    try:
        rows = analytics._pipeline_rows(db, auth.user, _role(auth), filters,
                                        include_closed=include_closed)
        if search:
            needle = search.strip().lower()
            rows = [row for row in rows if needle in " ".join(filter(None, [
                row.opportunity_code, row.name, row.client_name, row.client_organization,
            ])).lower()]
        total = len(rows)
        start = (page - 1) * size
        items = [
            core.projection_payload(db, row, financial=analytics._payload_financial(_role(auth)))
            for row in rows[start:start + size]
        ]
        return {"items": items, "total": total, "page": page, "size": size,
                "pages": max(1, (total + size - 1) // size)}
    except Exception as exc:
        raise _failure(db, exc) from exc


@router.post("/opportunities", status_code=status.HTTP_201_CREATED)
def create_opportunity(payload: BusinessProjectionCreate, request: Request,
                       db: Session = Depends(get_db), auth: CurrentAuth = Depends(get_current_auth)):
    _require_module(_role(auth))
    try:
        row = core.create_business_projection(db, actor=auth.user, role=_role(auth), payload=payload)
        _audit(request, db, auth, "PROJECTION_OPPORTUNITY_CREATED", row.id,
               {"opportunity_code": row.opportunity_code})
        db.commit()
        return _detail_payload(db, auth.user, _role(auth), row)
    except Exception as exc:
        raise _failure(db, exc) from exc


@router.get("/opportunities/{projection_id}")
def get_opportunity(projection_id: int, db: Session = Depends(get_db),
                    auth: CurrentAuth = Depends(get_current_auth)):
    _require_module(_role(auth))
    try:
        return _detail_payload(db, auth.user, _role(auth), _get_projection(db, projection_id))
    except HTTPException:
        raise
    except Exception as exc:
        raise _failure(db, exc) from exc


@router.patch("/opportunities/{projection_id}")
def update_opportunity(projection_id: int, payload: BusinessProjectionUpdate, request: Request,
                       db: Session = Depends(get_db), auth: CurrentAuth = Depends(get_current_auth)):
    _require_module(_role(auth))
    try:
        row = _get_projection(db, projection_id)
        core.update_business_projection(db, actor=auth.user, role=_role(auth), row=row, payload=payload)
        _audit(request, db, auth, "PROJECTION_OPPORTUNITY_UPDATED", row.id,
               {"revision": row.revision_number})
        db.commit()
        return _detail_payload(db, auth.user, _role(auth), row)
    except HTTPException:
        raise
    except Exception as exc:
        raise _failure(db, exc) from exc


@router.put("/opportunities/{projection_id}/manpower")
def replace_manpower(projection_id: int, items: list[ManpowerRequirementInput], request: Request,
                     db: Session = Depends(get_db), auth: CurrentAuth = Depends(get_current_auth)):
    _require_module(_role(auth))
    try:
        row = _get_projection(db, projection_id)
        core.replace_manpower(db, actor=auth.user, role=_role(auth), row=row, items=items)
        _audit(request, db, auth, "PROJECTION_MANPOWER_UPDATED", row.id, {"rows": len(items)})
        db.commit()
        return _detail_payload(db, auth.user, _role(auth), row)
    except HTTPException:
        raise
    except Exception as exc:
        raise _failure(db, exc) from exc


@router.put("/opportunities/{projection_id}/milestones")
def replace_milestones(projection_id: int, items: list[MilestoneInput], request: Request,
                       db: Session = Depends(get_db), auth: CurrentAuth = Depends(get_current_auth)):
    _require_module(_role(auth))
    try:
        row = _get_projection(db, projection_id)
        core.replace_milestones(db, actor=auth.user, role=_role(auth), row=row, items=items)
        _audit(request, db, auth, "PROJECTION_MILESTONES_UPDATED", row.id, {"rows": len(items)})
        db.commit()
        return _detail_payload(db, auth.user, _role(auth), row)
    except HTTPException:
        raise
    except Exception as exc:
        raise _failure(db, exc) from exc


@router.post("/opportunities/{projection_id}/workflow")
def workflow(projection_id: int, payload: WorkflowActionRequest, request: Request,
             db: Session = Depends(get_db), auth: CurrentAuth = Depends(get_current_auth)):
    _require_module(_role(auth))
    try:
        row = _get_projection(db, projection_id)
        core.apply_workflow_action(
            db, actor=auth.user, role=_role(auth), row=row,
            action=payload.action, comments=payload.comments,
        )
        _audit(request, db, auth, f"PROJECTION_{payload.action.upper()}", row.id,
               {"status": row.status})
        db.commit()
        return _detail_payload(db, auth.user, _role(auth), row)
    except HTTPException:
        raise
    except Exception as exc:
        raise _failure(db, exc) from exc


@router.post("/opportunities/{projection_id}/link-project")
def link_project(projection_id: int, payload: LinkProjectRequest, request: Request,
                 db: Session = Depends(get_db), auth: CurrentAuth = Depends(get_current_auth)):
    _require_module(_role(auth))
    try:
        row = _get_projection(db, projection_id)
        core.link_confirmed_project(
            db, actor=auth.user, role=_role(auth), row=row,
            project_id=payload.project_id, comments=payload.comments,
        )
        _audit(request, db, auth, "PROJECTION_PROJECT_LINKED", row.id,
               {"project_id": payload.project_id})
        db.commit()
        return _detail_payload(db, auth.user, _role(auth), row)
    except HTTPException:
        raise
    except Exception as exc:
        raise _failure(db, exc) from exc


@router.get("/opportunities/{projection_id}/revisions")
def opportunity_revisions(projection_id: int, db: Session = Depends(get_db),
                          auth: CurrentAuth = Depends(get_current_auth)):
    _require_module(_role(auth))
    row = _get_projection(db, projection_id)
    if not core.can_view_projection(db, auth.user, _role(auth), row):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                            detail="You are not authorized to view this projection history")
    return {"items": core.business_revisions(db, row.id)}


# ---------------------------------------------------------------------------
# Confirmed project projections
# ---------------------------------------------------------------------------

@router.get("/projects")
def projects(
    filters: DashboardFilters = Depends(_filters),
    include_completed: bool = False,
    page: int = Query(default=1, ge=1),
    size: int = Query(default=25, ge=1, le=200),
    db: Session = Depends(get_db),
    auth: CurrentAuth = Depends(get_current_auth),
):
    _require_module(_role(auth))
    try:
        return analytics.list_projects(
            db, user=auth.user, role=_role(auth), filters=filters,
            include_completed=include_completed, page=page, size=size,
        )
    except Exception as exc:
        raise _failure(db, exc) from exc


@router.get("/projects/{project_id}")
def project_detail(project_id: int, db: Session = Depends(get_db),
                   auth: CurrentAuth = Depends(get_current_auth)):
    _require_module(_role(auth))
    try:
        return analytics.project_detail(db, user=auth.user, role=_role(auth), project_id=project_id)
    except Exception as exc:
        raise _failure(db, exc) from exc


@router.put("/projects/{project_id}/forecast")
def save_forecast(project_id: int, payload: ProjectForecastInput, request: Request,
                  db: Session = Depends(get_db), auth: CurrentAuth = Depends(get_current_auth)):
    _require_module(_role(auth))
    try:
        row, created = core.save_project_forecast(
            db, actor=auth.user, role=_role(auth), project_id=project_id, payload=payload
        )
        _audit(request, db, auth, "PROJECTION_FORECAST_SAVED", project_id,
               {"version": row.version, "created": created})
        db.commit()
        return {"created": created, "version": row.version,
                "forecast": core.forecast_payload(row)}
    except Exception as exc:
        raise _failure(db, exc) from exc


# ---------------------------------------------------------------------------
# Reports and exports
# ---------------------------------------------------------------------------

@router.get("/reports/{report_key}")
def download_report(
    report_key: str,
    export_format: str = Query(default="xlsx", alias="format", pattern="^(xlsx|pdf)$"),
    filters: DashboardFilters = Depends(_filters),
    project_id: int | None = None,
    db: Session = Depends(get_db),
    auth: CurrentAuth = Depends(get_current_auth),
):
    role = _role(auth)
    _require_module(role)
    if not core.can_export(role):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                            detail="You are not authorized to download projection reports")
    if report_key in reporting.FINANCIAL_REPORTS:
        _require_financial(role)
    if report_key in {"project", "comparison", "completed"} and role in analytics.PM_ROLES:
        if project_id is None and report_key == "comparison":
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                                detail="Project is required for this report")
    try:
        builder = reporting.build_excel if export_format == "xlsx" else reporting.build_pdf
        content, filename = builder(
            db, user=auth.user, role=role, report_key=report_key,
            filters=filters, project_id=project_id,
        )
        media = (
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            if export_format == "xlsx" else "application/pdf"
        )
        return Response(
            content=content,
            media_type=media,
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail="Report could not be generated") from exc
