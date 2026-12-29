"""Petty cash API. Finance allocates and oversees; an Admin spends from their own accounts."""
from __future__ import annotations

from datetime import date
from typing import Literal
from urllib.parse import quote
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, Response, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.dependencies import CurrentAuth, get_current_auth
from app.core.database import get_db
from app.modules.employee_portal.service import get_user_branches
from app.modules.finance.attachments import FINANCE_ATTACHMENT_MAX_BYTES, FinanceAttachmentValidationError, validate_finance_attachment_bytes

from . import service
from .models import PettyCashBill
from .service import ADMIN, FINANCE, require_role

router = APIRouter(prefix="/petty-cash", tags=["petty-cash"])
MAX_BILLS = 5


class AllocationInput(BaseModel):
    request_id: UUID
    recipient_id: int
    branch_id: int
    # A string keeps the exact decimal the user typed; JSON numbers would pass through floating point.
    amount: str = Field(max_length=20)
    allocation_date: date
    payment_mode: Literal["cash", "bank_transfer", "upi"]
    reference: str | None = Field(default=None, max_length=120)
    remarks: str | None = Field(default=None, max_length=2000)
    # The month's existing total that Finance saw and agreed to add to; required when there is one.
    confirmed_month_allocated: str | None = Field(default=None, max_length=20)


class ReversalInput(BaseModel):
    request_id: UUID
    reason: str = Field(max_length=2000)


@router.get("/recipients")
def recipients(db: Session = Depends(get_db), auth: CurrentAuth = Depends(get_current_auth)):
    require_role(auth, FINANCE)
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


@router.get("/allocations/monthly-status")
def allocation_monthly_status(
    request_id: UUID, recipient_id: int, branch_id: int, allocation_date: date, amount: str = Query(max_length=20),
    db: Session = Depends(get_db), auth: CurrentAuth = Depends(get_current_auth),
):
    """What has already been allocated for the month, so Finance can confirm an additional allocation."""
    require_role(auth, FINANCE)
    return service.monthly_status(db, request_id=str(request_id), recipient_id=recipient_id, branch_id=branch_id,
                                  allocation_date=allocation_date, amount=amount)


@router.post("/allocations")
def create_allocation(payload: AllocationInput, request: Request, db: Session = Depends(get_db), auth: CurrentAuth = Depends(get_current_auth)):
    require_role(auth, FINANCE)
    values = payload.model_dump() | {"request_id": str(payload.request_id)}
    return service.transaction_payload(service.allocate(db, request, auth, **values), auth)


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
