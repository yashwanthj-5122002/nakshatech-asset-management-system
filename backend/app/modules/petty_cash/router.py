"""Petty cash API. Finance releases approved funds and oversees; an Admin spends from their own accounts.

New funding is raised as a request and released only after both management approvals
(see request_service); there is no direct allocation route.
"""
from __future__ import annotations

from datetime import date
from typing import Literal
from urllib.parse import quote
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, Response, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.dependencies import CurrentAuth, get_current_auth
from app.core.database import get_db
from app.modules.employee_portal.service import get_user_branches
from app.modules.finance.attachments import FINANCE_ATTACHMENT_MAX_BYTES, FinanceAttachmentValidationError, validate_finance_attachment_bytes

from . import request_service, service
from .models import PettyCashBill, PettyCashRequest, PettyCashRequestAttachment
from .request_service import ADMIN, FINANCE, MANAGEMENT, require_role

router = APIRouter(prefix="/petty-cash", tags=["petty-cash"])
MAX_BILLS = 5


class ReversalInput(BaseModel):
    request_id: UUID
    reason: str = Field(max_length=2000)


class DecisionInput(BaseModel):
    action: Literal["approve", "reject"]
    remarks: str | None = Field(default=None, max_length=2000)


class ReleaseInput(BaseModel):
    release_key: UUID
    # A string keeps the exact decimal the user typed; JSON numbers would pass through floating point.
    amount: str = Field(max_length=20)
    payment_mode: Literal["cash", "bank_transfer", "upi"]
    payment_date: date
    reference: str | None = Field(default=None, max_length=120)
    remarks: str | None = Field(default=None, max_length=2000)


@router.get("/recipients")
def recipients(db: Session = Depends(get_db), auth: CurrentAuth = Depends(get_current_auth)):
    require_role(auth, FINANCE, ADMIN)
    return [{
        "id": user.id, "name": user.full_name, "email": user.email,
        "branches": [{"id": branch.id, "name": branch.name} for branch in get_user_branches(db, user)],
    } for user in service.eligible_recipients(db)]


@router.get("/summary")
def summary(db: Session = Depends(get_db), auth: CurrentAuth = Depends(get_current_auth)):
    """Finance sees every account; an Admin sees only their own."""
    require_role(auth, FINANCE, ADMIN)
    result = service.account_summaries(db, None if auth.effective_role == FINANCE else auth.user.id)
    return {**result, "categories": [{"value": value, "label": label} for value, label in service.CATEGORIES.items()]}


@router.get("/transactions")
def transactions(
    section: Literal["allocations", "expenses"],
    account_id: int | None = None,
    search: str | None = Query(default=None, max_length=120),
    month: str | None = Query(default=None, pattern=r"^[1-9]\d{3}-(0[1-9]|1[0-2])$"),
    on_date: date | None = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=10, ge=1, le=100),
    db: Session = Depends(get_db),
    auth: CurrentAuth = Depends(get_current_auth),
):
    require_role(auth, FINANCE, ADMIN)
    return service.list_transactions(db, auth, section=section, account_id=account_id, search=search, month=month, on_date=on_date,
                                     page=page, page_size=page_size)


@router.post("/requests")
def create_request(
    request: Request,
    submission_key: UUID = Form(...),
    recipient_id: int = Form(...),
    branch_id: int = Form(...),
    amount: str = Form(..., max_length=20),
    purpose: str = Form(..., max_length=500),
    remarks: str | None = Form(default=None, max_length=2000),
    request_date: date = Form(...),
    file: UploadFile | None = File(default=None),
    db: Session = Depends(get_db),
    auth: CurrentAuth = Depends(get_current_auth),
):
    require_role(auth, ADMIN)
    attachment = None
    if file is not None and file.filename:
        try:
            attachment = validate_finance_attachment_bytes(
                filename=file.filename, declared_mime_type=file.content_type,
                data=file.file.read(FINANCE_ATTACHMENT_MAX_BYTES + 1),
            )
        except FinanceAttachmentValidationError as exc:
            raise HTTPException(exc.status_code, str(exc)) from exc
    item = request_service.submit(
        db, request, auth, submission_key=str(submission_key), recipient_id=recipient_id, branch_id=branch_id,
        amount=amount, purpose=purpose, remarks=remarks, request_date=request_date, attachment=attachment)
    return request_service.request_payload(item, auth)


@router.get("/requests")
def list_requests(
    status: str | None = Query(default=None, max_length=24),
    search: str | None = Query(default=None, max_length=120),
    month: str | None = Query(default=None, pattern=r"^[1-9]\d{3}-(0[1-9]|1[0-2])$"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=10, ge=1, le=100),
    db: Session = Depends(get_db),
    auth: CurrentAuth = Depends(get_current_auth),
):
    request_service.require_viewer(auth)
    return request_service.list_requests(db, auth, status=status, search=search, month=month, page=page, page_size=page_size)


@router.get("/requests/{request_id}")
def get_request(request_id: int, db: Session = Depends(get_db), auth: CurrentAuth = Depends(get_current_auth)):
    request_service.require_viewer(auth)
    row = _visible_request(db, auth, request_id)
    return request_service.request_payload(row, auth)


@router.post("/requests/{request_id}/decision")
def decide_request(request_id: int, payload: DecisionInput, request: Request, db: Session = Depends(get_db),
                   auth: CurrentAuth = Depends(get_current_auth)):
    require_role(auth, MANAGEMENT)
    try:
        item = request_service.decide(db, request, auth, request_id=request_id, action=payload.action,
                                      remarks=payload.remarks)
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    return request_service.request_payload(item, auth)


@router.post("/requests/{request_id}/release")
def release_request(request_id: int, payload: ReleaseInput, request: Request, db: Session = Depends(get_db),
                    auth: CurrentAuth = Depends(get_current_auth)):
    require_role(auth, FINANCE)
    item = request_service.release(
        db, request, auth, request_id=request_id, release_key=str(payload.release_key), amount=payload.amount,
        payment_mode=payload.payment_mode, payment_date=payload.payment_date, reference=payload.reference,
        remarks=payload.remarks)
    return request_service.request_payload(item, auth)


@router.get("/requests/attachments/{attachment_id}/content")
def request_attachment_content(attachment_id: int, db: Session = Depends(get_db),
                               auth: CurrentAuth = Depends(get_current_auth)):
    request_service.require_viewer(auth)
    attachment = db.get(PettyCashRequestAttachment, attachment_id)
    if attachment is None:
        raise HTTPException(404, "Attachment not found")
    _visible_request(db, auth, attachment.request_id)
    return Response(attachment.content, media_type=attachment.mime_type, headers={
        "Content-Disposition": f"inline; filename*=UTF-8''{quote(attachment.filename, safe='')}",
        "Cache-Control": "private, no-store, max-age=0", "X-Content-Type-Options": "nosniff"})


def _visible_request(db: Session, auth: CurrentAuth, request_id: int) -> PettyCashRequest:
    row = db.scalar(select(PettyCashRequest).where(PettyCashRequest.id == request_id))
    if row is None or (auth.effective_role == ADMIN and auth.user.id not in {row.requested_by_id, row.recipient_id}):
        raise HTTPException(404, "Petty cash request not found")
    return row


@router.post("/expenses")
def create_expense(
    request: Request,
    request_id: UUID = Form(...),
    account_id: int = Form(...),
    title: str = Form(..., max_length=160),
    category: str = Form(..., max_length=40),
    expense_date: date = Form(...),
    amount: str = Form(..., max_length=20),
    description: str = Form(..., max_length=2000),
    files: list[UploadFile] = File(...),
    db: Session = Depends(get_db),
    auth: CurrentAuth = Depends(get_current_auth),
):
    require_role(auth, ADMIN)
    if len(files) > MAX_BILLS:
        raise HTTPException(422, f"Attach up to {MAX_BILLS} bills")
    try:
        bills = [validate_finance_attachment_bytes(
            filename=upload.filename, declared_mime_type=upload.content_type, data=upload.file.read(FINANCE_ATTACHMENT_MAX_BYTES + 1),
        ) for upload in files]
    except FinanceAttachmentValidationError as exc:
        raise HTTPException(exc.status_code, str(exc)) from exc
    item = service.record_expense(
        db, request, auth, request_id=str(request_id), account_id=account_id, title=title, category=category,
        expense_date=expense_date, amount=amount, description=description, bills=bills)
    return service.transaction_payload(item, auth)


@router.post("/transactions/{transaction_id}/reverse")
def reverse_transaction(transaction_id: int, payload: ReversalInput, request: Request, db: Session = Depends(get_db),
                        auth: CurrentAuth = Depends(get_current_auth)):
    require_role(auth, FINANCE, ADMIN)
    item = service.reverse(db, request, auth, transaction_id, request_id=str(payload.request_id), reason=payload.reason)
    return service.transaction_payload(item, auth)


@router.get("/bills/{bill_id}/content")
def bill_content(bill_id: int, db: Session = Depends(get_db), auth: CurrentAuth = Depends(get_current_auth)):
    require_role(auth, FINANCE, ADMIN)
    bill = db.get(PettyCashBill, bill_id)
    if bill is None or (auth.effective_role == ADMIN and bill.transaction.account.recipient_id != auth.user.id):
        raise HTTPException(404, "Bill not found")
    return Response(bill.content, media_type=bill.mime_type, headers={
        "Content-Disposition": f"inline; filename*=UTF-8''{quote(bill.filename, safe='')}",
        "Cache-Control": "private, no-store, max-age=0", "X-Content-Type-Options": "nosniff"})
