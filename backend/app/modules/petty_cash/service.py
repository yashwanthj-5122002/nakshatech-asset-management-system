"""Petty cash rules. All money is integer paise; requests and responses use decimal strings."""
from __future__ import annotations

from calendar import monthrange
from datetime import date, datetime
from decimal import Decimal
import hashlib
import json
import re
from zoneinfo import ZoneInfo

from fastapi import HTTPException, Request
from sqlalchemy import case, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, aliased, joinedload, selectinload

from app.api.dependencies import CurrentAuth
from app.models.entities import User
from app.modules.employee_portal.models import Branch
from app.modules.employee_portal.service import get_user_branches, record_audit
from app.modules.finance.attachments import ValidatedFinanceAttachment

from .models import (
    ALLOCATION, ALLOCATION_REVERSAL, EXPENSE, EXPENSE_REVERSAL,
    PettyCashAccount, PettyCashBill, PettyCashReference, PettyCashTransaction,
)

FINANCE = "finance"
ADMIN = "admin"
PAYMENT_MODES = {"cash": "Cash", "bank_transfer": "Bank Transfer", "upi": "UPI"}
CATEGORIES = {
    "office_supplies": "Office Supplies / Stationery",
    "refreshments": "Refreshments / Pantry",
    "travel": "Local Travel / Conveyance",
    "courier": "Courier / Postage",
    "maintenance": "Repairs / Maintenance",
    "housekeeping": "Housekeeping / Cleaning",
    "utilities": "Utilities / Internet",
    "printing": "Printing / Photocopying",
    "staff_welfare": "Staff Welfare",
    "other": "Other",
}
SECTIONS = {"allocations": (ALLOCATION, ALLOCATION_REVERSAL), "expenses": (EXPENSE, EXPENSE_REVERSAL)}
_AMOUNT = re.compile(r"\d{1,10}(\.\d{1,2})?")


def require_role(auth: CurrentAuth, *roles: str) -> None:
    # Exact match on purpose: Software Team's Admin equivalence must not extend to handling cash.
    if auth.effective_role not in roles:
        raise HTTPException(403, "You are not authorized to use this petty cash function")


def parse_amount(value: str) -> int:
    text = value.strip()
    if not _AMOUNT.fullmatch(text):
        raise HTTPException(422, "Enter a valid amount with no more than 2 decimal places")
    paise = int(Decimal(text) * 100)
    if paise <= 0:
        raise HTTPException(422, "Amount must be greater than zero")
    return paise


def money(paise: int) -> str:
    return f"{Decimal(paise) / 100:.2f}"


def clean(value: str | None) -> str | None:
    return (value or "").strip() or None


def check_date(value: date, label: str) -> None:
    if value > datetime.now(ZoneInfo("Asia/Kolkata")).date():
        raise HTTPException(422, f"{label} cannot be in the future")


def fingerprint(*parts: object) -> str:
    return hashlib.sha256(json.dumps([str(part) for part in parts]).encode()).hexdigest()


def find_replay(db: Session, request_id: str, request_hash: str) -> PettyCashTransaction | None:
    """Return what this submission already recorded, if anything."""
    existing = db.scalar(select(PettyCashTransaction).where(PettyCashTransaction.request_id == request_id))
    if existing and existing.request_hash != request_hash:
        raise HTTPException(409, "This submission was already used for a different transaction. Reload and try again.")
    return existing


def lock_account(db: Session, account_id: int) -> PettyCashAccount:
    return db.scalars(
        select(PettyCashAccount).where(PettyCashAccount.id == account_id)
        .with_for_update().execution_options(populate_existing=True)
    ).one()


def move_balance(db: Session, account_id: int, delta: int) -> int:
    """Change the balance in one conditional statement, so concurrent requests can never overspend."""
    changed = db.execute(
        update(PettyCashAccount)
        .where(PettyCashAccount.id == account_id, PettyCashAccount.balance_paise + delta >= 0)
        .values(balance_paise=PettyCashAccount.balance_paise + delta)
        .execution_options(synchronize_session=False)
    ).rowcount
    balance = db.scalar(select(PettyCashAccount.balance_paise).where(PettyCashAccount.id == account_id))
    if not changed:
        raise HTTPException(409, f"Insufficient petty cash. Available balance is ₹{money(balance)}.")
    return balance


def get_or_create_account(db: Session, recipient_id: int, branch_id: int) -> PettyCashAccount:
    query = select(PettyCashAccount).where(
        PettyCashAccount.recipient_id == recipient_id, PettyCashAccount.branch_id == branch_id)
    account = db.scalar(query)
    if account is None:
        try:
            with db.begin_nested():
                account = PettyCashAccount(recipient_id=recipient_id, branch_id=branch_id, balance_paise=0)
                db.add(account)
                db.flush()
        except IntegrityError:  # Another request opened the same account first.
            account = db.scalars(query).one()
    return account


def finish(db: Session, request: Request, auth: CurrentAuth, item: PettyCashTransaction, branch_id: int) -> PettyCashTransaction:
    """Audit and commit. If the same submission won a race, return its record instead."""
    record_audit(
        db, event_type=f"PETTY_CASH_{item.kind.upper()}", request=request, user=auth.user, branch_id=branch_id,
        module="petty_cash", target_type="petty_cash_transaction", target_id=item.id,
        details={"code": item.code, "account_id": item.account_id, "amount": money(item.amount_paise),
                 "balance_after": money(item.balance_after_paise), "reverses_id": item.reverses_id},
    )
    db.commit()
    return item


def recover_conflict(db: Session, request_id: str, request_hash: str, message: str) -> PettyCashTransaction:
    db.rollback()
    existing = find_replay(db, request_id, request_hash)
    if existing is None:
        raise HTTPException(409, message)
    return existing


def eligible_recipients(db: Session) -> list[User]:
    return list(db.scalars(
        select(User).where(User.role == ADMIN, User.is_active.is_(True)).order_by(User.full_name, User.id)).all())


def month_range(year: int, month: int) -> tuple[date, date]:
    return date(year, month, 1), date(year, month, monthrange(year, month)[1])


def month_allocated(db: Session, recipient_id: int, branch_id: int, on: date, request_id: str) -> int:
    """Effective allocations dated in the same month. Reversed ones, and this same submission, do not count."""
    reversal = aliased(PettyCashTransaction)
    return int(db.scalar(
        select(func.coalesce(func.sum(PettyCashTransaction.amount_paise), 0))
        .join(PettyCashAccount, PettyCashAccount.id == PettyCashTransaction.account_id)
        .outerjoin(reversal, reversal.reverses_id == PettyCashTransaction.id)
        .where(PettyCashAccount.recipient_id == recipient_id, PettyCashAccount.branch_id == branch_id,
               PettyCashTransaction.kind == ALLOCATION, PettyCashTransaction.transaction_date.between(*month_range(on.year, on.month)),
               PettyCashTransaction.request_id != request_id, reversal.id.is_(None))))


def monthly_status(db: Session, *, request_id: str, recipient_id: int, branch_id: int, allocation_date: date, amount: str) -> dict:
    proposed, previous = parse_amount(amount), month_allocated(db, recipient_id, branch_id, allocation_date, request_id)
    return {"month": f"{allocation_date:%Y-%m}", "previous_allocated": money(previous), "proposed_amount": money(proposed),
            "resulting_total": money(previous + proposed), "requires_confirmation": previous > 0}


def allocate(db: Session, request: Request, auth: CurrentAuth, *, request_id: str, recipient_id: int, branch_id: int,
             amount: str, allocation_date: date, payment_mode: str, reference: str | None, remarks: str | None,
             confirmed_month_allocated: str | None = None) -> PettyCashTransaction:
    paise = parse_amount(amount)
    reference, remarks = clean(reference), clean(remarks)
    request_hash = fingerprint(ALLOCATION, auth.user.id, recipient_id, branch_id, paise, allocation_date, payment_mode, reference, remarks)
    if existing := find_replay(db, request_id, request_hash):
        return existing
    check_date(allocation_date, "Allocation date")
    if payment_mode not in PAYMENT_MODES:
        raise HTTPException(422, "Select Cash, Bank Transfer or UPI")
    if payment_mode != "cash" and not reference:
        raise HTTPException(422, "Transaction reference is required for Bank Transfer and UPI")
    recipient = db.get(User, recipient_id)
    if not recipient or recipient.role != ADMIN or not recipient.is_active:
        raise HTTPException(422, "Select an active Admin as the recipient")
    if branch_id not in {branch.id for branch in get_user_branches(db, recipient)}:
        raise HTTPException(422, "The recipient is not authorized for this branch")
    try:
        account = lock_account(db, get_or_create_account(db, recipient_id, branch_id).id)
        if existing := find_replay(db, request_id, request_hash):
            db.rollback()
            return existing
        # Finance must have confirmed the month's current total. Checked under the account lock, so an
        # allocation recorded by someone else in the meantime needs a fresh confirmation.
        previous = month_allocated(db, recipient_id, branch_id, allocation_date, request_id)
        if previous and confirmed_month_allocated != money(previous):
            raise HTTPException(409, f"Funds already allocated for {allocation_date:%B %Y}: ₹{money(previous)}. Confirm the additional allocation to continue.")
        item = PettyCashTransaction(
            account_id=account.id, kind=ALLOCATION, amount_paise=paise, balance_after_paise=move_balance(db, account.id, paise),
            transaction_date=allocation_date, request_id=request_id, request_hash=request_hash, payment_mode=payment_mode,
            reference=reference, notes=remarks, created_by_id=auth.user.id)
        db.add(item)
        db.flush()
        if reference:
            key = f"{payment_mode}:{''.join(reference.split()).upper()}"
            db.add(PettyCashReference(reference_key=key, transaction_id=item.id))
            db.flush()
        return finish(db, request, auth, item, branch_id)
    except IntegrityError:
        return recover_conflict(db, request_id, request_hash, "An allocation with this transaction reference is already recorded")


def record_expense(db: Session, request: Request, auth: CurrentAuth, *, request_id: str, account_id: int, title: str, category: str,
                   expense_date: date, amount: str, description: str, bills: list[ValidatedFinanceAttachment]) -> PettyCashTransaction:
    account = db.get(PettyCashAccount, account_id)
    if account is None or account.recipient_id != auth.user.id:
        raise HTTPException(404, "Petty cash account not found")
    branch_id = account.branch_id
    paise = parse_amount(amount)
    title, description = title.strip(), description.strip()
    hashes = [bill.content_sha256 for bill in bills]
    request_hash = fingerprint(EXPENSE, auth.user.id, account_id, title, category, expense_date, paise, description, *hashes)
    if existing := find_replay(db, request_id, request_hash):
        return existing
    if not title or not description:
        raise HTTPException(422, "Enter the expense title and description")
    if category not in CATEGORIES:
        raise HTTPException(422, "Select a valid expense category")
    check_date(expense_date, "Expense date")
    if len(set(hashes)) != len(hashes):
        raise HTTPException(422, "The same bill is attached more than once")
    try:
        lock_account(db, account_id)
        if existing := find_replay(db, request_id, request_hash):
            db.rollback()
            return existing
        reversal = aliased(PettyCashTransaction)
        duplicate = db.scalar(
            select(PettyCashTransaction)
            .join(PettyCashBill, PettyCashBill.transaction_id == PettyCashTransaction.id)
            .outerjoin(reversal, reversal.reverses_id == PettyCashTransaction.id)
            .where(PettyCashBill.sha256.in_(hashes), PettyCashTransaction.amount_paise == paise, reversal.id.is_(None)).limit(1))
        if duplicate:
            raise HTTPException(409, "This bill is already recorded for the same amount. Check the expense history before adding it again.")
        item = PettyCashTransaction(
            account_id=account_id, kind=EXPENSE, amount_paise=paise, balance_after_paise=move_balance(db, account_id, -paise),
            transaction_date=expense_date, request_id=request_id, request_hash=request_hash, title=title, category=category,
            notes=description, created_by_id=auth.user.id,
            bills=[PettyCashBill(filename=bill.original_filename, mime_type=bill.mime_type, file_size=bill.file_size,
                                 sha256=bill.content_sha256, content=bill.data) for bill in bills])
        db.add(item)
        db.flush()
        return finish(db, request, auth, item, branch_id)
    except IntegrityError:
        return recover_conflict(db, request_id, request_hash, "This expense could not be recorded. Reload and try again.")


def can_reverse(auth: CurrentAuth, item: PettyCashTransaction) -> bool:
    """Finance corrects allocations; an Admin corrects expenses on their own account."""
    if item.kind == ALLOCATION:
        return auth.effective_role == FINANCE
    return item.kind == EXPENSE and auth.effective_role == ADMIN and item.account.recipient_id == auth.user.id


def reverse(db: Session, request: Request, auth: CurrentAuth, transaction_id: int, *, request_id: str, reason: str) -> PettyCashTransaction:
    original = db.get(PettyCashTransaction, transaction_id)
    if original is None or (auth.effective_role == ADMIN and original.account.recipient_id != auth.user.id):
        raise HTTPException(404, "Petty cash transaction not found")
    if original.reverses_id is not None:
        raise HTTPException(409, "A reversal cannot itself be reversed. Record a new transaction instead.")
    if not can_reverse(auth, original):
        raise HTTPException(403, "You are not authorized to reverse this transaction")
    reason = reason.strip()
    if len(reason) < 5:
        raise HTTPException(422, "Give a reason of at least 5 characters")
    branch_id, account_id = original.account.branch_id, original.account_id
    request_hash = fingerprint("reversal", auth.user.id, transaction_id, reason)
    already = "This transaction has already been reversed"
    try:
        lock_account(db, account_id)
        if existing := find_replay(db, request_id, request_hash):
            db.rollback()
            return existing
        if db.scalar(select(PettyCashTransaction.id).where(PettyCashTransaction.reverses_id == transaction_id)):
            raise HTTPException(409, already)
        allocation = original.kind == ALLOCATION
        delta = -original.amount_paise if allocation else original.amount_paise
        item = PettyCashTransaction(
            account_id=account_id, kind=ALLOCATION_REVERSAL if allocation else EXPENSE_REVERSAL,
            amount_paise=original.amount_paise, balance_after_paise=move_balance(db, account_id, delta),
            transaction_date=datetime.now(ZoneInfo("Asia/Kolkata")).date(), request_id=request_id, request_hash=request_hash,
            reverses_id=transaction_id, notes=reason, created_by_id=auth.user.id)
        db.add(item)
        reference = db.scalar(select(PettyCashReference).where(PettyCashReference.transaction_id == transaction_id))
        if reference:
            db.delete(reference)
        db.flush()
        return finish(db, request, auth, item, branch_id)
    except IntegrityError:
        return recover_conflict(db, request_id, request_hash, already)


def account_summaries(db: Session, recipient_id: int | None = None) -> dict:
    def net(plus: str, minus: str):
        return func.coalesce(func.sum(case(
            (PettyCashTransaction.kind == plus, PettyCashTransaction.amount_paise),
            (PettyCashTransaction.kind == minus, -PettyCashTransaction.amount_paise), else_=0)), 0)

    query = (
        select(PettyCashAccount.id, PettyCashAccount.recipient_id, User.full_name, PettyCashAccount.branch_id, Branch.name,
               PettyCashAccount.balance_paise, net(ALLOCATION, ALLOCATION_REVERSAL), net(EXPENSE, EXPENSE_REVERSAL))
        .join(User, User.id == PettyCashAccount.recipient_id).join(Branch, Branch.id == PettyCashAccount.branch_id)
        .outerjoin(PettyCashTransaction, PettyCashTransaction.account_id == PettyCashAccount.id)
        .group_by(PettyCashAccount.id, User.full_name, Branch.name).order_by(User.full_name, Branch.name))
    if recipient_id is not None:
        query = query.where(PettyCashAccount.recipient_id == recipient_id)
    rows = db.execute(query).all()
    return {
        "total_allocated": money(sum(int(row[6]) for row in rows)),
        "total_expenses": money(sum(int(row[7]) for row in rows)),
        "available_balance": money(sum(row[5] for row in rows)),
        "accounts": [{
            "id": row[0], "recipient_id": row[1], "recipient_name": row[2], "branch_id": row[3], "branch_name": row[4],
            "available_balance": money(row[5]), "total_allocated": money(int(row[6])), "total_expenses": money(int(row[7])),
        } for row in rows],
    }


def transaction_payload(item: PettyCashTransaction, auth: CurrentAuth) -> dict:
    reversal = item.reversed_by
    return {
        "id": item.id, "code": item.code, "kind": item.kind, "amount": money(item.amount_paise),
        "balance_after": money(item.balance_after_paise), "transaction_date": item.transaction_date, "created_at": item.created_at,
        "account_id": item.account_id, "recipient_name": item.account.recipient.full_name, "branch_name": item.account.branch.name,
        "created_by_name": item.created_by.full_name, "payment_mode": PAYMENT_MODES.get(item.payment_mode or ""),
        "reference": item.reference, "title": item.title, "category": CATEGORIES.get(item.category or ""), "notes": item.notes,
        "reverses_code": item.reverses.code if item.reverses else None,
        "reversed_by_code": reversal.code if reversal else None,
        "can_reverse": reversal is None and can_reverse(auth, item),
        "bills": [{"id": bill.id, "filename": bill.filename, "mime_type": bill.mime_type, "file_size": bill.file_size} for bill in item.bills],
    }


def list_transactions(db: Session, auth: CurrentAuth, *, section: str, account_id: int | None, search: str | None,
                      month: str | None, on_date: date | None, page: int, page_size: int) -> dict:
    query = (select(PettyCashTransaction).join(PettyCashTransaction.account).join(PettyCashAccount.recipient)
             .where(PettyCashTransaction.kind.in_(SECTIONS[section])))
    if auth.effective_role == ADMIN:
        query = query.where(PettyCashAccount.recipient_id == auth.user.id)
    if account_id is not None:
        query = query.where(PettyCashTransaction.account_id == account_id)
    dates = db.scalars(query.with_only_columns(PettyCashTransaction.transaction_date).distinct()).all()
    months = sorted({f"{value:%Y-%m}" for value in dates}, reverse=True)
    if month:
        year, number = map(int, month.split("-"))
        query = query.where(PettyCashTransaction.transaction_date.between(*month_range(year, number)))
    if on_date:
        query = query.where(PettyCashTransaction.transaction_date == on_date)
    # Net of reversals. Taken before the search, which could match an entry but not its reversal.
    period_total = db.scalar(query.with_only_columns(func.coalesce(func.sum(case(
        (PettyCashTransaction.reverses_id.is_(None), PettyCashTransaction.amount_paise),
        else_=-PettyCashTransaction.amount_paise)), 0)))
    if text := clean(search):
        columns = (PettyCashTransaction.title, PettyCashTransaction.reference, PettyCashTransaction.notes, User.full_name)
        matching = [code for code, label in CATEGORIES.items() if text.lower() in label.lower()]
        query = query.where(or_(*(column.icontains(text, autoescape=True) for column in columns),
                                PettyCashTransaction.category.in_(matching)))
    total = db.scalar(select(func.count()).select_from(query.subquery()))
    items = db.scalars(
        query.options(
            joinedload(PettyCashTransaction.account).joinedload(PettyCashAccount.recipient),
            joinedload(PettyCashTransaction.account).joinedload(PettyCashAccount.branch),
            joinedload(PettyCashTransaction.created_by), joinedload(PettyCashTransaction.reverses),
            selectinload(PettyCashTransaction.reversed_by), selectinload(PettyCashTransaction.bills))
        .order_by(PettyCashTransaction.id.desc()).offset((page - 1) * page_size).limit(page_size)).all()
    return {"total": total, "page": page, "page_size": page_size, "months": months, "period_total": money(int(period_total)),
            "items": [transaction_payload(item, auth) for item in items]}
