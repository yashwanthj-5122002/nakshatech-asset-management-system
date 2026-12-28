"""Strict BD employee prospect endpoints and owned official-project read access.

No management-origin data, cross-employee records, or manager-only mutations are exposed.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select, func, text
from sqlalchemy.exc import IntegrityError
import re
from sqlalchemy.orm import Session

from app.api.dependencies import CurrentAuth, get_current_auth
from app.core.database import get_db
from app.modules.bd_employee.models import BdEmployeeContactActivity, BdEmployeeProspect

router = APIRouter(prefix="/bd-employee", tags=["BD Employee Workspace"])

LeadSource = Literal["linkedin", "google", "email", "phone", "referral", "website", "other"]
LeadStatus = Literal["new", "contacted", "no_response", "replied", "interested", "not_interested", "enquiry", "won", "other"]
ContactChannel = Literal["linkedin", "email", "phone", "whatsapp", "meeting", "other"]
ContactOutcome = Literal["no_response", "replied", "interested", "not_interested", "callback", "enquiry", "won", "other"]


class ProspectInput(BaseModel):
    confirm_company_duplicate: bool = False
    company_name: str = Field(min_length=2, max_length=255)
    contact_person: str | None = Field(default=None, max_length=255)
    contact_email: str | None = Field(default=None, max_length=255)
    contact_phone: str | None = Field(default=None, max_length=80)
    source: LeadSource = "other"
    source_other: str | None = Field(default=None, max_length=100)
    service_interest: str | None = Field(default=None, max_length=255)
    notes: str | None = Field(default=None, max_length=4000)
    next_followup_date: date | None = None

    @field_validator("next_followup_date")
    @classmethod
    def _followup_not_past(cls, value: date | None) -> date | None:
        # One day of slack so users in timezones ahead of the server are not rejected.
        if value is not None and value < datetime.now(timezone.utc).date() - timedelta(days=1):
            raise ValueError("Follow-up date cannot be in the past")
        return value

    @field_validator("contact_phone")
    @classmethod
    def _phone_ten_digits(cls, value: str | None) -> str | None:
        value = (value or "").strip()
        if value and not (value.isascii() and value.isdigit() and len(value) == 10):
            raise ValueError("Phone number must be exactly 10 digits")
        return value or None


class ProspectUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirm_company_duplicate: bool = False

    company_name: str | None = Field(default=None, min_length=2, max_length=255)
    contact_person: str | None = Field(default=None, max_length=255)
    contact_email: str | None = Field(default=None, max_length=255)
    contact_phone: str | None = Field(default=None, max_length=80)
    source: LeadSource | None = None
    source_other: str | None = Field(default=None, max_length=100)
    service_interest: str | None = Field(default=None, max_length=255)
    notes: str | None = Field(default=None, max_length=4000)
    next_followup_date: date | None = None
    status: LeadStatus | None = None


class ActivityInput(BaseModel):
    channel: ContactChannel
    outcome: ContactOutcome
    custom_response: str | None = Field(default=None, max_length=100)
    remarks: str | None = Field(default=None, max_length=4000)
    next_followup_date: date | None = None

    @field_validator("next_followup_date")
    @classmethod
    def _followup_not_past(cls, value: date | None) -> date | None:
        if value is not None and value < datetime.now(timezone.utc).date() - timedelta(days=1):
            raise ValueError("Follow-up date cannot be in the past")
        return value


def _employee(auth: CurrentAuth = Depends(get_current_auth)) -> int:
    # Use the persisted user role, not only the claim. This also prevents access
    # after changing the account role without waiting for old tokens to expire.
    if auth.user.role != "bd_employee" or auth.effective_role != "bd_employee":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="BD Employee access required")
    return auth.user.id


def _own(db: Session, owner_id: int, prospect_id: int, *, lock: bool = False) -> BdEmployeeProspect:
    stmt = select(BdEmployeeProspect).where(
        BdEmployeeProspect.id == prospect_id,
        BdEmployeeProspect.owner_user_id == owner_id,
    )
    prospect = db.scalar(stmt.with_for_update() if lock else stmt)
    if not prospect:
        raise HTTPException(status_code=404, detail="Prospect not found")
    return prospect


def _clean_source_other(source: str | None, text: str | None) -> str | None:
    """Lead source "Other" requires a typed description; any other source clears it."""
    if source != "other":
        return None
    cleaned = (text or "").strip()
    if not cleaned:
        raise HTTPException(422, "Describe the lead source when Other is selected.")
    return cleaned


def _as_prospect(row: BdEmployeeProspect) -> dict:
    return {
        "id": row.id, "company_name": row.company_name,
        "contact_person": row.contact_person, "contact_email": row.contact_email,
        "contact_phone": row.contact_phone, "source": row.source, "source_other": row.source_other,
        "service_interest": row.service_interest, "status": row.status,
        "custom_response": row.custom_response,
        "notes": row.notes, "next_followup_date": row.next_followup_date,
        "created_at": row.created_at, "updated_at": row.updated_at,
    }


@router.get("/dashboard")
def dashboard(db: Session = Depends(get_db), owner_id: int = Depends(_employee)) -> dict:
    rows = db.scalars(select(BdEmployeeProspect).where(
        BdEmployeeProspect.owner_user_id == owner_id,
    )).all()
    today = datetime.now(ZoneInfo("Asia/Kolkata")).date()
    day_start = datetime.combine(today, datetime.min.time()).replace(tzinfo=ZoneInfo("Asia/Kolkata"))
    utc_start = day_start.astimezone(timezone.utc).replace(tzinfo=None)
    utc_end = (day_start + timedelta(days=1)).astimezone(timezone.utc).replace(tzinfo=None)
    closed = {"not_interested", "won"}
    due = [row for row in rows if row.next_followup_date and row.next_followup_date <= today and row.status not in closed]
    recent = db.scalars(select(BdEmployeeContactActivity).where(
        BdEmployeeContactActivity.owner_user_id == owner_id,
        BdEmployeeContactActivity.contacted_at >= utc_start,
        BdEmployeeContactActivity.contacted_at < utc_end,
    )).all()
    return {
        "prospects": len(rows),
        "contacted": sum(p.status != "new" for p in rows),
        "responded": sum(p.status in {"replied", "interested", "enquiry", "won"} for p in rows),
        "open_enquiries": sum(p.status == "enquiry" for p in rows),
        "followups_due": len(due),
        "activities_today": len(recent),
        "upcoming_followups": [_as_prospect(p) for p in sorted(
            (r for r in rows if r.next_followup_date and r.status not in closed),
            key=lambda r: (r.next_followup_date, r.id),
        )[:15]],
    }


@router.get("/projects")
def own_official_projects(
    db: Session = Depends(get_db),
    owner_id: int = Depends(_employee),
) -> dict:
    """Official projects explicitly linked to this employee after BD Manager creation.

    The project must be BD-origin and owned by a BD Manager in the existing
    workflow. A user-supplied employee/project id cannot widen authorization.
    """
    from app.modules.bd_employee.handoff_models import BdClientHandoff, BdEmployeeProjectLink
    from app.modules.finance.models import FinanceClient, FinanceProject
    from app.modules.finance.visibility import exclude_hidden_projects
    from app.modules.operations.models import ProjectWorkflow
    from app.modules.operations.workflow_service import _full_project_payload, _project_query

    query = (
        _project_query()
        .join(BdEmployeeProjectLink, BdEmployeeProjectLink.project_id == FinanceProject.id)
        .join(BdClientHandoff, BdClientHandoff.id == BdEmployeeProjectLink.request_id)
        .join(ProjectWorkflow, ProjectWorkflow.project_id == FinanceProject.id)
        .join(FinanceClient, FinanceClient.id == FinanceProject.client_id)
        .where(
            BdEmployeeProjectLink.employee_user_id == owner_id,
            BdClientHandoff.employee_user_id == owner_id,
            BdClientHandoff.registered_client_id == FinanceProject.client_id,
            BdClientHandoff.status == "approved",
            FinanceProject.created_by_id == BdEmployeeProjectLink.manager_user_id,
            ProjectWorkflow.bd_owner_user_id == BdEmployeeProjectLink.manager_user_id,
            FinanceProject.project_source_team == "bd_team",
            FinanceClient.source_team == "bd_team",
        )
    )
    query = exclude_hidden_projects(db, query)
    projects = db.scalars(
        query.order_by(FinanceProject.updated_at.desc(), FinanceProject.id.desc())
    ).unique().all()
    workflows = {
        workflow.project_id: workflow
        for workflow in db.scalars(
            select(ProjectWorkflow).where(ProjectWorkflow.project_id.in_([p.id for p in projects]))
        ).all()
    } if projects else {}
    return {"projects": [_full_project_payload(db, p, workflows[p.id]) for p in projects]}


@router.get("/prospects")
def prospects(
    search: str = Query(default="", max_length=120),
    db: Session = Depends(get_db),
    owner_id: int = Depends(_employee),
) -> dict:
    stmt = select(BdEmployeeProspect).where(BdEmployeeProspect.owner_user_id == owner_id)
    if search.strip():
        needle = f"%{search.strip()}%"
        stmt = stmt.where(BdEmployeeProspect.company_name.ilike(needle))
    rows = db.scalars(stmt.order_by(BdEmployeeProspect.created_at.desc(), BdEmployeeProspect.id.desc()).limit(500)).all()
    from app.modules.bd_employee.models import BdEmployeeProspectClientLink
    from app.modules.bd_employee.direct_router import _own_client_ids
    from app.models.entities import User
    allowed = _own_client_ids(db, db.get(User, owner_id))
    links = {item.prospect_id: item for item in db.scalars(select(BdEmployeeProspectClientLink).where(
        BdEmployeeProspectClientLink.owner_user_id == owner_id,
        BdEmployeeProspectClientLink.prospect_id.in_([p.id for p in rows]),
    )).all()} if rows else {}
    return {"items": [{**_as_prospect(p), "is_converted": p.id in links,
        "converted_client_id": links[p.id].client_id if p.id in links and links[p.id].client_id in allowed else None,
    } for p in rows]}


def _lock_prospect_registration(db: Session) -> None:
    # Serialize prospect writes, including when legacy duplicate emails prevent
    # installation of the unique index. Acquire before reading or locking rows.
    if db.get_bind().dialect.name == "postgresql":
        db.execute(text("LOCK TABLE bd_employee_prospects IN SHARE ROW EXCLUSIVE MODE"))
    elif db.get_bind().dialect.name == "sqlite":
        db.execute(text("BEGIN IMMEDIATE"))


def _email_key(value: str | None) -> str:
    return (value or "").strip().lower()


def _company_key(value: str | None) -> str:
    value = re.sub(r"[^\w\s]", "", (value or "").lower())
    value = re.sub(r"\bprivate\s+limited\b|\bpvt\s+ltd\b", "pvt ltd", value)
    return " ".join(value.split())


def _validate_prospect_contact(db: Session, email: str | None, company: str,
                               confirmed: bool, current: BdEmployeeProspect | None = None) -> None:
    key = _email_key(email)
    if not key and (current is None or _email_key(current.contact_email)):
        raise HTTPException(422, "Contact Email is required.")
    if key and not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", key):
        raise HTTPException(422, "Enter a valid Contact Email.")
    stmt = select(BdEmployeeProspect.id, BdEmployeeProspect.company_name)
    if current is not None:
        stmt = stmt.where(BdEmployeeProspect.id != current.id)
    if key and (current is None or key != _email_key(current.contact_email)):
        if db.execute(stmt.where(func.lower(func.trim(BdEmployeeProspect.contact_email)) == key)).first():
            raise HTTPException(409, "Duplicate email: this contact email is already registered. Contact your BD Manager.")
    if not confirmed and (current is None or _company_key(company) != _company_key(current.company_name)):
        if any(_company_key(row.company_name) == _company_key(company) for row in db.execute(stmt)):
            raise HTTPException(409, "Duplicate company: this company is already registered. Continue only if this is a different contact.")
    # Also compare against registered clients (BD, BD Manager, Management and Finance).
    email_changed = bool(key) and (current is None or key != _email_key(current.contact_email))
    name_changed = current is None or _company_key(company) != _company_key(current.company_name)
    if email_changed or name_changed:
        from app.core.duplicate_check import enforce_new_record_rules
        enforce_new_record_rules(
            db, company_name=company if name_changed else "", emails=[key] if email_changed else [],
            confirmed=confirmed, check_prospects=False,
        )


def _commit_prospect(db: Session) -> None:
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        if "uq_bd_prospect_normalized_email" in str(exc.orig):
            raise HTTPException(409, "Duplicate email: this contact email is already registered. Contact your BD Manager.") from exc
        raise


@router.post("/prospects", status_code=201)
def create_prospect(
    payload: ProspectInput,
    db: Session = Depends(get_db),
    owner_id: int = Depends(_employee),
) -> dict:
    _lock_prospect_registration(db)
    _validate_prospect_contact(db, payload.contact_email, payload.company_name, payload.confirm_company_duplicate)
    values = payload.model_dump(exclude={"confirm_company_duplicate"})
    values["contact_email"] = _email_key(payload.contact_email)
    values["source_other"] = _clean_source_other(payload.source, payload.source_other)
    record = BdEmployeeProspect(owner_user_id=owner_id, **values)
    db.add(record)
    _commit_prospect(db)
    db.refresh(record)
    return _as_prospect(record)


@router.delete("/prospects/{prospect_id}")
def delete_prospect(
    prospect_id: int, db: Session = Depends(get_db), owner_id: int = Depends(_employee),
) -> dict:
    """Permanently delete the employee's own prospect and its contact history.

    Prospects that already became (or were handed off as) an official client are kept.
    """
    from app.modules.bd_employee.handoff_models import BdClientHandoff
    _lock_prospect_registration(db)
    record = _own(db, owner_id, prospect_id, lock=True)
    if db.get(BdEmployeeProspectClientLink, record.id) is not None:
        raise HTTPException(409, "This prospect is already converted to a client and cannot be deleted")
    if db.scalar(select(BdClientHandoff.id).where(BdClientHandoff.prospect_id == record.id).limit(1)) is not None:
        raise HTTPException(409, "This prospect has a client registration request and cannot be deleted")
    for activity in db.scalars(select(BdEmployeeContactActivity).where(
            BdEmployeeContactActivity.prospect_id == record.id)).all():
        db.delete(activity)
    db.delete(record)
    _commit_prospect(db)
    return {"deleted": True, "id": prospect_id}


@router.patch("/prospects/{prospect_id}")
def update_prospect(
    prospect_id: int, payload: ProspectUpdate,
    db: Session = Depends(get_db), owner_id: int = Depends(_employee),
) -> dict:
    _lock_prospect_registration(db)
    record = _own(db, owner_id, prospect_id, lock=True)
    values = payload.model_dump(exclude_unset=True, exclude={"confirm_company_duplicate"})
    if "contact_email" in values or "company_name" in values:
        _validate_prospect_contact(db, values.get("contact_email", record.contact_email),
                                   values.get("company_name", record.company_name),
                                   payload.confirm_company_duplicate, record)
        if "contact_email" in values:
            values["contact_email"] = _email_key(values["contact_email"]) or None
    if "status" in values:
        if values["status"] is None:
            raise HTTPException(422, "Status cannot be empty.")
        if values["status"] == "other" and (record.status != "other" or not record.custom_response):
            raise HTTPException(422, "Log a custom contact response to select Other.")
        if values["status"] != "other":
            record.custom_response = None
    if "source" in values or "source_other" in values:
        values["source_other"] = _clean_source_other(
            values.get("source", record.source), values.get("source_other", record.source_other))
    for name, value in values.items():
        setattr(record, name, value)
    _commit_prospect(db)
    db.refresh(record)
    return _as_prospect(record)


@router.get("/prospects/{prospect_id}/activities")
def contact_history(
    prospect_id: int, db: Session = Depends(get_db), owner_id: int = Depends(_employee),
) -> dict:
    _own(db, owner_id, prospect_id)
    events = db.scalars(select(BdEmployeeContactActivity).where(
        BdEmployeeContactActivity.prospect_id == prospect_id,
        BdEmployeeContactActivity.owner_user_id == owner_id,
    ).order_by(BdEmployeeContactActivity.contacted_at.desc(), BdEmployeeContactActivity.id.desc())).all()
    return {"items": [{
        "id": event.id, "channel": event.channel, "outcome": event.outcome,
        "custom_response": event.custom_response,
        "remarks": event.remarks, "contacted_at": event.contacted_at,
    } for event in events]}


@router.post("/prospects/{prospect_id}/activities", status_code=201)
def log_contact(
    prospect_id: int, payload: ActivityInput,
    db: Session = Depends(get_db), owner_id: int = Depends(_employee),
) -> dict:
    record = _own(db, owner_id, prospect_id, lock=True)
    custom_response = (payload.custom_response or "").strip()
    if payload.outcome == "other" and not custom_response:
        raise HTTPException(422, "Enter a custom response.")
    if payload.outcome != "other" and custom_response:
        raise HTTPException(422, "Custom response is only allowed for Other.")
    state_map = {
        "no_response": "no_response", "replied": "replied", "interested": "interested",
        "not_interested": "not_interested", "callback": "contacted",
        "enquiry": "enquiry", "won": "won", "other": "other",
    }
    event = BdEmployeeContactActivity(
        prospect_id=record.id, owner_user_id=owner_id,
        channel=payload.channel, outcome=payload.outcome,
        remarks=payload.remarks,
        custom_response=custom_response if payload.outcome == "other" else None,
    )
    db.add(event)
    record.status = state_map[payload.outcome]
    record.custom_response = event.custom_response
    if "next_followup_date" in payload.model_fields_set:
        record.next_followup_date = payload.next_followup_date
    db.commit()
    db.refresh(event)
    return {"id": event.id, "status": record.status, "custom_response": record.custom_response, "contacted_at": event.contacted_at}


# Read-only employee activity report. The identity and source of all records are
# resolved from the authenticated account; the browser cannot select a user ID.
@router.get("/activity-report")
def employee_activity_report(
    start_date: date = Query(..., alias="from"),
    end_date: date = Query(..., alias="to"),
    db: Session = Depends(get_db),
    owner_id: int = Depends(_employee),
) -> dict:
    if end_date < start_date or (end_date - start_date).days > 3660:
        raise HTTPException(422, "Invalid date range (maximum ten years)")
    india = ZoneInfo("Asia/Kolkata")
    start_utc = datetime.combine(start_date, datetime.min.time(), tzinfo=india).astimezone(timezone.utc).replace(tzinfo=None)
    end_utc = datetime.combine(end_date + timedelta(days=1), datetime.min.time(), tzinfo=india).astimezone(timezone.utc).replace(tzinfo=None)

    # Fetch every prospect belonging to this employee, not the 500-record
    # limit of the generic prospect selector. Never silently truncate totals.
    prospects = db.scalars(select(BdEmployeeProspect).where(
        BdEmployeeProspect.owner_user_id == owner_id,
    ).order_by(BdEmployeeProspect.id).limit(10001)).all()
    if len(prospects) > 10000:
        raise HTTPException(422, "More than 10,000 prospects: use a paginated report")

    # One scoped query replaces one browser request per prospect. The joined
    # ownership checks also protect against inconsistent legacy activity rows.
    rows = db.execute(
        select(BdEmployeeContactActivity, BdEmployeeProspect)
        .join(BdEmployeeProspect, BdEmployeeProspect.id == BdEmployeeContactActivity.prospect_id)
        .where(
            BdEmployeeContactActivity.owner_user_id == owner_id,
            BdEmployeeProspect.owner_user_id == owner_id,
            BdEmployeeContactActivity.contacted_at >= start_utc,
            BdEmployeeContactActivity.contacted_at < end_utc,
        )
        .order_by(BdEmployeeContactActivity.contacted_at.desc(), BdEmployeeContactActivity.id.desc())
        .limit(25001)
    ).all()
    if len(rows) > 25000:
        raise HTTPException(422, "More than 25,000 activities: choose a shorter date range")

    return {
        "prospects": [_as_prospect(p) for p in prospects],
        "activities": [
            {
                "id": activity.id,
                "prospect_id": prospect.id,
                "company_name": prospect.company_name,
                "service_interest": prospect.service_interest,
                "channel": activity.channel,
                "outcome": activity.outcome,
                "custom_response": activity.custom_response,
                "remarks": activity.remarks,
                "contacted_at": activity.contacted_at,
            }
            for activity, prospect in rows
        ],
    }


# The handoff endpoints live under this existing authenticated BD employee router.
from app.modules.bd_employee.direct_router import router as bd_direct_router
router.include_router(bd_direct_router)

# Prospect -> official BD client conversion. A separate, single-row link per
# prospect is stored so retries never create a second FinanceClient.
from app.modules.bd_employee.models import BdEmployeeProspectClientLink
from app.modules.finance.models import FinanceClient
from app.modules.finance.schemas import FinanceClientCreateRequest
from app.models.entities import User
from sqlalchemy import func, text
from sqlalchemy.exc import IntegrityError

class ProspectConversionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: Literal["new"] = "new"
    client: FinanceClientCreateRequest | None = None


def _linked_client(db: Session, prospect_id: int) -> BdEmployeeProspectClientLink | None:
    return db.get(BdEmployeeProspectClientLink, prospect_id)


@router.get("/prospects/{prospect_id}/conversion-options")
def prospect_conversion_options(
    prospect_id: int,
    db: Session = Depends(get_db),
    owner_id: int = Depends(_employee),
) -> dict:
    prospect = _own(db, owner_id, prospect_id)
    from app.modules.bd_employee.direct_router import _own_client_ids
    allowed = _own_client_ids(db, db.get(User, owner_id))
    clients = db.scalars(select(FinanceClient).where(
        FinanceClient.id.in_(allowed), FinanceClient.source_team == "bd_team",
        FinanceClient.is_active.is_(True),
    ).order_by(FinanceClient.client_name.asc(), FinanceClient.id.asc())).all()
    link = _linked_client(db, prospect.id)
    from app.core.departments import SUPPORTED_DEPARTMENTS, department_label
    return {
        "departments": [{"code": code, "label": department_label(code)} for code in SUPPORTED_DEPARTMENTS],
        "converted": link is not None,
        "converted_client_id": link.client_id if link and link.client_id in allowed else None,
        "clients": [
            {"id": c.id, "client_code": c.client_code, "client_name": c.client_name}
            for c in clients
        ],
    }


@router.post("/prospects/{prospect_id}/convert")
def convert_prospect_to_client(
    prospect_id: int,
    payload: ProspectConversionInput,
    request: Request,
    db: Session = Depends(get_db),
    auth: CurrentAuth = Depends(get_current_auth),
) -> dict:
    if auth.user.role != "bd_employee" or auth.effective_role != "bd_employee" or not auth.user.is_active:
        raise HTTPException(403, "Active BD Employee access required")
    employee = auth.user
    prospect = _own(db, employee.id, prospect_id, lock=True)
    if prospect.status != "won":
        raise HTTPException(409, "Only a prospect with status Won can be converted to a client")
    from app.modules.bd_employee.direct_router import _own_client_ids
    from app.modules.operations.workflow_service import create_bd_client
    from app.modules.employee_portal.service import record_audit

    allowed = _own_client_ids(db, employee)
    linked = _linked_client(db, prospect.id)
    if linked is not None:
        if linked.client_id not in allowed:
            raise HTTPException(403, "This linked client is no longer accessible")
        client = db.get(FinanceClient, linked.client_id)
        return {"client_id": client.id, "client_code": client.client_code,
                "client_name": client.client_name, "already_converted": True}

    def norm(value: str | None) -> str:
        return " ".join((value or "").split()).casefold()

    try:
        if payload.client is None:
            raise HTTPException(422, "Complete the client registration form")
        submitted = payload.client
        if norm(submitted.client_name) != norm(prospect.company_name):
            raise HTTPException(409, "The company name must match the prospect. Edit the prospect first if needed")
        # All-origin duplicate protection, without exposing another team's
        # client details. The client code is independently unique in Finance.
        # Serialize same-company conversions on PostgreSQL to prevent
        # concurrent prospects from creating duplicate official clients.
        if db.bind is not None and db.bind.dialect.name == "postgresql":
            db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:name, 0))"),
                       {"name": norm(submitted.client_name)})
        # Same e-mail on any client -> blocked; same company name -> user may confirm.
        # (The employee's own prospect is skipped: it legitimately shares name and e-mail.)
        from app.core.duplicate_check import enforce_new_record_rules
        enforce_new_record_rules(
            db, company_name=submitted.client_name,
            emails=[submitted.client_email, submitted.contact_person_email],
            confirmed=submitted.confirm_company_duplicate, check_prospects=False,
        )
        fixed = submitted.model_copy(update={
            "source_team": "bd_team", "source_person_name": employee.full_name,
            "bd_name": employee.full_name, "is_active": True,
        })
        client = create_bd_client(db, actor=employee, payload=fixed)

        db.add(BdEmployeeProspectClientLink(
            prospect_id=prospect.id, client_id=client.id, owner_user_id=employee.id,
        ))
        db.flush()
        record_audit(
            db, event_type="BD_PROSPECT_CONVERTED_TO_CLIENT", request=request,
            user=employee, module="bd_employee", target_type="finance_client",
            target_id=client.id,
            details={"prospect_id": prospect.id, "mode": payload.mode, "client_code": client.client_code},
        )
        db.commit()
        return {"client_id": client.id, "client_code": client.client_code,
                "client_name": client.client_name, "already_converted": False}
    except HTTPException:
        db.rollback()
        raise
    except ValueError as exc:
        db.rollback()
        raise HTTPException(409, str(exc)) from exc
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "Client conversion already exists or client ID is taken. Refresh and check before trying again") from exc
    except Exception:
        db.rollback()
        raise
