"""Petty cash funding requests: Admin asks, Vinod and Chethan each approve, Finance releases.

Every new rupee of petty cash must pass through this workflow. Submitting a request
never moves money; only releasing a fully approved request records the allocation,
and that allocation is written through the same ledger path as every other entry.
"""
from __future__ import annotations

from datetime import date

from fastapi import HTTPException, Request
from sqlalchemy import case, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload, selectinload

from app.api.dependencies import CurrentAuth
from app.core.management_access import MANAGEMENT_ACCOUNTS, MANAGEMENT_EMAILS
from app.models.entities import User, utc_now
from app.modules.employee_portal.service import get_user_branches, record_audit
from app.modules.finance.attachments import ValidatedFinanceAttachment
from app.modules.notifications.service import (
    create_global_notification, resolve_recipient_users, resolve_notifications,
)

from .models import (
    REQUEST_APPROVED, REQUEST_PARTIAL, REQUEST_PENDING, REQUEST_REJECTED, REQUEST_RELEASED, REQUEST_STATUSES,
    PettyCashRequest, PettyCashRequestApproval, PettyCashRequestAttachment, PettyCashTransaction,
)
from .service import (
    ADMIN, FINANCE, PAYMENT_MODES, check_date, clean, fingerprint, money, month_range, parse_amount,
    record_allocation, require_role,
)

MANAGEMENT = "management"
APPROVER_EMAILS: dict[str, str] = {"vinod": "vinod@nakshatech.com", "chethan": "chethan@nakshatech.com"}
OPEN_STATES = (REQUEST_PENDING, REQUEST_PARTIAL)
MANAGERS_PATH = "/management/approvals?section=petty-cash"
FINANCE_PATH = "/finance/claims?tab=petty-cash"
ADMIN_PATH = "/admin/petty-cash"


def _assert_approver_configuration() -> None:
    missing = [address for address in APPROVER_EMAILS.values() if address not in MANAGEMENT_EMAILS]
    if missing:
        raise RuntimeError("Petty cash approver configuration is ambiguous — these addresses are not authorized "
                           "management accounts: " + ", ".join(missing))


def _approver_name(address: str) -> str:
    return next((account.display_name for account in MANAGEMENT_ACCOUNTS
                 if account.email.lower() == address.lower()), address)


def approver_key(actor: User) -> str:
    """Resolve the authenticated user to 'vinod' / 'chethan', else refuse."""
    _assert_approver_configuration()
    email = (actor.email or "").strip().lower()
    for key, address in APPROVER_EMAILS.items():
        if email == address:
            return key
    raise PermissionError("Only the authorized management approvers (Vinod Kumar CS / Chethan Kumar KG) "
                          "can decide a petty cash request")


def approver_users(db: Session) -> dict[str, User]:
    """The approver accounts by key. Tolerant lookup: never blocks an ongoing workflow."""
    users = list(db.scalars(select(User).where(func.lower(User.email).in_(list(APPROVER_EMAILS.values())))).all())
    by_email = {user.email.strip().lower(): user for user in users}
    return {key: by_email[address] for key, address in APPROVER_EMAILS.items() if address in by_email}


def require_viewer(auth: CurrentAuth) -> None:
    """Requests hold financial detail: only Admin, Finance and the two approvers may see them."""
    role = auth.effective_role
    require_role(auth, ADMIN, FINANCE, MANAGEMENT)
    if role in (ADMIN, FINANCE):
        return
    if role == MANAGEMENT and (auth.user.email or "").strip().lower() in set(APPROVER_EMAILS.values()):
        return
    raise HTTPException(403, "You are not authorized to view petty cash requests")


def manager_users(db: Session) -> list[User]:
    """The two approver accounts, in approval order, refusing inactive or missing ones."""
    users = approver_users(db)
    if len(users) != len(APPROVER_EMAILS) or any(user.role != MANAGEMENT or not user.is_active or user.account_status != "active"
                                                 for user in users.values()):
        raise HTTPException(409, "Both management approver accounts must be active before a petty cash request can be submitted")
    return [users[key] for key in APPROVER_EMAILS]


def find_submission(db: Session, submission_key: str, submission_hash: str) -> PettyCashRequest | None:
    existing = db.scalar(select(PettyCashRequest).where(PettyCashRequest.submission_key == submission_key))
    if existing and existing.submission_hash != submission_hash:
        raise HTTPException(409, "This submission was already used for a different request. Reload and try again.")
    return existing


def decisions_by_approver(row: PettyCashRequest) -> dict[str, PettyCashRequestApproval]:
    return {approval.approver_key: approval for approval in row.approvals}


def has_both_approvals(row: PettyCashRequest) -> bool:
    decisions = decisions_by_approver(row)
    return all(
        key in decisions and decisions[key].decision == "approved"
        and decisions[key].approver_email.strip().lower() == address
        for key, address in APPROVER_EMAILS.items()
    )


def _participants(db: Session, row: PettyCashRequest) -> list[int]:
    """Every user who may hold a workflow notification for this request."""
    ids = {row.requested_by_id, row.recipient_id}
    ids.update(user.id for user in approver_users(db).values())
    ids.update(user.id for user in resolve_recipient_users(db, recipient_roles=[FINANCE]))
    return sorted(ids)


def _notify(db: Session, *, event_type: str, title: str, message: str, target_url: str,
            recipient_user_ids: list[int], dedupe_key: str, requires_action: bool) -> None:
    # No active Finance account must not roll back a valid workflow event.
    if not recipient_user_ids:
        return
    create_global_notification(
        db, event_type=event_type, category="approval", title=title, message=message,
        target_url=target_url, recipient_user_ids=recipient_user_ids, dedupe_key=dedupe_key,
        severity="warning" if requires_action else "info", requires_action=requires_action,
    )


def _request_line(row: PettyCashRequest) -> str:
    return f"{row.request_number} · ₹{money(row.amount_paise)} · {row.branch.name} · {row.purpose}"


def submit(db: Session, request: Request, auth: CurrentAuth, *, submission_key: str, recipient_id: int, branch_id: int,
           amount: str, purpose: str, remarks: str | None, request_date: date,
           attachment: ValidatedFinanceAttachment | None = None) -> PettyCashRequest:
    """Record a new funding request. Nothing is added to any balance here."""
    require_role(auth, ADMIN)
    paise = parse_amount(amount)
    purpose, remarks = purpose.strip(), clean(remarks)
    if len(purpose) < 5:
        raise HTTPException(422, "Enter a purpose of at least 5 characters")
    check_date(request_date, "Request date")
    recipient = db.get(User, recipient_id)
    if not recipient or recipient.role != ADMIN or not recipient.is_active or recipient.account_status != "active":
        raise HTTPException(422, "Select an active Admin as the recipient")
    if branch_id not in {branch.id for branch in get_user_branches(db, recipient)}:
        raise HTTPException(422, "The recipient is not authorized for this branch")
    attachment_hash = getattr(attachment, "content_sha256", None)
    submission_hash = fingerprint("petty_cash_request", auth.user.id, recipient_id, branch_id, paise,
                                  purpose, remarks, request_date, attachment_hash)
    if existing := find_submission(db, submission_key, submission_hash):
        return existing
    managers = manager_users(db)
    row = PettyCashRequest(
        submission_key=submission_key, submission_hash=submission_hash, requested_by_id=auth.user.id,
        recipient_id=recipient_id, branch_id=branch_id, amount_paise=paise, purpose=purpose,
        remarks=remarks, request_date=request_date, status=REQUEST_PENDING)
    if attachment is not None:
        row.attachments.append(PettyCashRequestAttachment(
            filename=attachment.original_filename, mime_type=attachment.mime_type, file_size=attachment.file_size,
            sha256=attachment.content_sha256, content=attachment.data))
    db.add(row)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        existing = find_submission(db, submission_key, submission_hash)
        if existing is None:
            raise HTTPException(409, "This request could not be recorded. Reload and try again.")
        return existing
    row.request_number = f"PCR-{row.created_at.year}-{row.id:05d}"
    record_audit(
        db, event_type="PETTY_CASH_REQUEST_SUBMITTED", request=request, user=auth.user, branch_id=branch_id,
        module="petty_cash", target_type="petty_cash_request", target_id=row.id,
        details={"request_number": row.request_number, "amount": money(row.amount_paise),
                 "recipient_id": recipient_id, "purpose": row.purpose})
    _notify(db, event_type="petty_cash_request.submitted",
            title=f"Petty cash request {row.request_number} needs your approval",
            message=f"{auth.user.full_name} requested petty cash: {_request_line(row)}. "
                    "Both management approvals are required before Finance can release the funds.",
            target_url=MANAGERS_PATH, recipient_user_ids=[user.id for user in managers], requires_action=True,
            dedupe_key=f"petty-cash:request:{row.id}:submitted")
    _notify(db, event_type="petty_cash_request.submitted",
            title=f"Petty cash request {row.request_number} submitted",
            message=f"{auth.user.full_name} submitted a petty cash request: {_request_line(row)}. "
                    "Funds can be released only after both management approvals.",
            target_url=FINANCE_PATH, recipient_user_ids=[user.id for user in resolve_recipient_users(db, recipient_roles=[FINANCE])],
            requires_action=False, dedupe_key=f"petty-cash:request:{row.id}:submitted_finance")
    db.commit()
    return row


def decide(db: Session, request: Request, auth: CurrentAuth, *, request_id: int, action: str,
           remarks: str | None) -> PettyCashRequest:
    """Record one management decision. A rejection ends the request; both approvals open the release."""
    require_role(auth, MANAGEMENT)
    key = approver_key(auth.user)
    if action not in ("approve", "reject"):
        raise HTTPException(422, "Select approve or reject")
    remarks = clean(remarks)
    if action == "reject" and not remarks:
        raise HTTPException(422, "A rejection reason is required")
    row = db.scalars(
        select(PettyCashRequest).where(PettyCashRequest.id == request_id)
        .with_for_update().execution_options(populate_existing=True)).one_or_none()
    if row is None:
        raise HTTPException(404, "Petty cash request not found")
    if row.status not in OPEN_STATES:
        raise HTTPException(409, f"This request is already {row.status.replace('_', ' ')} and can no longer be decided")
    email = auth.user.email.strip().lower()
    if db.scalar(select(PettyCashRequestApproval.id).where(
            PettyCashRequestApproval.request_id == row.id, PettyCashRequestApproval.approver_email == email)):
        raise HTTPException(409, "You have already decided on this request")
    approval = PettyCashRequestApproval(
        request_id=row.id, approver_key=key, approver_user_id=auth.user.id, approver_email=email,
        decision="approved" if action == "approve" else "rejected", remarks=remarks)
    row.approvals.append(approval)
    try:
        db.flush()
    except IntegrityError:
        raise HTTPException(409, "You have already decided on this request") from None
    decisions = decisions_by_approver(row)
    if any(item.decision == "rejected" for item in decisions.values()):
        row.status = REQUEST_REJECTED
        row.rejected_by_id = auth.user.id
        row.rejected_at = utc_now()
        row.rejection_reason = remarks
    elif has_both_approvals(row):
        row.status = REQUEST_APPROVED
    else:
        row.status = REQUEST_PARTIAL
    record_audit(
        db, event_type="PETTY_CASH_REQUEST_DECIDED", request=request, user=auth.user, branch_id=row.branch_id,
        module="petty_cash", target_type="petty_cash_request", target_id=row.id,
        details={"request_number": row.request_number, "action": action, "status": row.status, "remarks": remarks})
    _decide_notifications(db, row, auth, action=action)
    db.commit()
    return row


def _decide_notifications(db: Session, row: PettyCashRequest, auth: CurrentAuth, *, action: str) -> None:
    participants = _participants(db, row)
    admin_ids = sorted({row.requested_by_id, row.recipient_id})
    finance_ids = [user.id for user in resolve_recipient_users(db, recipient_roles=[FINANCE])]
    if row.status == REQUEST_REJECTED:
        resolve_notifications(db, recipient_user_ids=participants, dedupe_key_prefix=f"petty-cash:request:{row.id}:",
                              resolved_by_id=auth.user.id, resolution_note="Request rejected")
        _notify(db, event_type="petty_cash_request.rejected",
                title=f"Petty cash request {row.request_number} rejected",
                message=f"{auth.user.full_name} rejected {_request_line(row)}. Reason: {row.rejection_reason}",
                target_url=ADMIN_PATH, recipient_user_ids=admin_ids, requires_action=False,
                dedupe_key=f"petty-cash:request:{row.id}:rejected")
        _notify(db, event_type="petty_cash_request.rejected",
                title=f"Petty cash request {row.request_number} rejected",
                message=f"{auth.user.full_name} rejected {_request_line(row)}. Reason: {row.rejection_reason}",
                target_url=FINANCE_PATH, recipient_user_ids=finance_ids, requires_action=False,
                dedupe_key=f"petty-cash:request:{row.id}:rejected_finance")
        return
    if row.status == REQUEST_APPROVED:
        approver_names = " and ".join(_approver_name(address) for address in APPROVER_EMAILS.values())
        resolve_notifications(db, recipient_user_ids=participants, dedupe_key_prefix=f"petty-cash:request:{row.id}:",
                              resolved_by_id=auth.user.id, resolution_note="Both approvals complete")
        _notify(db, event_type="petty_cash_request.ready_to_release",
                title=f"Petty cash request {row.request_number} fully approved",
                message=f"{approver_names} approved {_request_line(row)}. "
                        "Finance can now release the funds.",
                target_url=FINANCE_PATH, recipient_user_ids=finance_ids, requires_action=True,
                dedupe_key=f"petty-cash:request:{row.id}:ready_to_release")
        _notify(db, event_type="petty_cash_request.approved",
                title=f"Petty cash request {row.request_number} fully approved",
                message=f"{approver_names} approved {_request_line(row)}. Awaiting release by Finance.",
                target_url=ADMIN_PATH, recipient_user_ids=admin_ids, requires_action=False,
                dedupe_key=f"petty-cash:request:{row.id}:approved_admin")
        return
    # Replace the original management action with a single reminder for
    # the remaining approver; the person who voted has no pending action.
    resolve_notifications(db, recipient_user_ids=[user.id for user in approver_users(db).values()],
                          dedupe_key=f"petty-cash:request:{row.id}:submitted",
                          resolved_by_id=auth.user.id, resolution_note="First approval recorded")
    remaining = [user for user in approver_users(db).values()
                 if user.email.strip().lower() != auth.user.email.strip().lower()]
    _notify(db, event_type="petty_cash_request.needs_your_approval",
            title=f"Petty cash request {row.request_number} awaits your approval",
            message=f"{auth.user.full_name} approved {_request_line(row)}. "
                    "Your independent approval is required before Finance can release the funds.",
            target_url=MANAGERS_PATH, recipient_user_ids=[user.id for user in remaining], requires_action=True,
            dedupe_key=f"petty-cash:request:{row.id}:needs_your_approval")
    _notify(db, event_type="petty_cash_request.part_approved",
            title=f"Petty cash request {row.request_number} partially approved",
            message=f"{auth.user.full_name} approved {_request_line(row)}. One more management approval is required.",
            target_url=FINANCE_PATH, recipient_user_ids=finance_ids, requires_action=False,
            dedupe_key=f"petty-cash:request:{row.id}:part_approved")
    _notify(db, event_type="petty_cash_request.part_approved",
            title=f"Petty cash request {row.request_number} partially approved",
            message=f"{auth.user.full_name} approved {_request_line(row)}. One more management approval is required.",
            target_url=ADMIN_PATH, recipient_user_ids=admin_ids, requires_action=False,
            dedupe_key=f"petty-cash:request:{row.id}:part_approved_admin")


def release(db: Session, request: Request, auth: CurrentAuth, *, request_id: int, release_key: str, amount: str,
            payment_mode: str, payment_date: date, reference: str | None, remarks: str | None) -> PettyCashRequest:
    """Pay out a fully approved request: ledger entry, request status and release record commit together."""
    require_role(auth, FINANCE)
    paise = parse_amount(amount)
    reference, remarks = clean(reference), clean(remarks)
    check_date(payment_date, "Payment date")
    if payment_mode not in PAYMENT_MODES:
        raise HTTPException(422, "Select Cash, Bank Transfer or UPI")
    if payment_mode != "cash" and not reference:
        raise HTTPException(422, "Transaction reference is required for Bank Transfer and UPI")
    row = db.scalars(
        select(PettyCashRequest).where(PettyCashRequest.id == request_id)
        .with_for_update().execution_options(populate_existing=True)).one_or_none()
    if row is None:
        raise HTTPException(404, "Petty cash request not found")
    if row.status == REQUEST_RELEASED:
        if row.release_key == release_key:
            if (row.released_by_id != auth.user.id or row.released_amount_paise != paise
                    or row.payment_mode != payment_mode or row.payment_date != payment_date
                    or row.release_reference != reference or row.release_remarks != remarks):
                raise HTTPException(409, "This release key was already used with different payment details")
            return row
        raise HTTPException(409, "Funds for this request have already been released")
    if row.status == REQUEST_REJECTED:
        raise HTTPException(409, "This request was rejected and cannot be released")
    if row.status != REQUEST_APPROVED:
        raise HTTPException(409, "Both management approvals are required before funds can be released")
    if not has_both_approvals(row):
        raise HTTPException(409, "Both Vinod Kumar CS and Chethan Kumar KG must approve this request")
    if paise != row.amount_paise:
        raise HTTPException(422, f"The released amount must match the approved amount of ₹{money(row.amount_paise)}")
    notes = f"Released against petty cash request {row.request_number} · {row.purpose}"
    if remarks:
        notes = f"{notes} · {remarks}"
    item = record_allocation(
        db, request, auth, request_id=release_key, recipient_id=row.recipient_id, branch_id=row.branch_id,
        amount=money(row.amount_paise), allocation_date=payment_date, payment_mode=payment_mode,
        reference=reference, remarks=notes, commit=False)
    row.status = REQUEST_RELEASED
    row.released_by_id = auth.user.id
    row.released_at = utc_now()
    row.released_amount_paise = item.amount_paise
    row.payment_mode = payment_mode
    row.payment_date = payment_date
    row.release_reference = reference
    row.release_remarks = remarks
    row.released_transaction_id = item.id
    row.release_key = release_key
    record_audit(
        db, event_type="PETTY_CASH_REQUEST_RELEASED", request=request, user=auth.user, branch_id=row.branch_id,
        module="petty_cash", target_type="petty_cash_request", target_id=row.id,
        details={"request_number": row.request_number, "amount": money(item.amount_paise),
                 "transaction_code": item.code, "payment_mode": payment_mode, "reference": reference})
    participants = _participants(db, row)
    resolve_notifications(db, recipient_user_ids=participants, dedupe_key_prefix=f"petty-cash:request:{row.id}:",
                          resolved_by_id=auth.user.id, resolution_note="Funds released")
    recipients = sorted({row.requested_by_id, row.recipient_id})
    _notify(db, event_type="petty_cash_request.released",
            title=f"Petty cash funds released for {row.request_number}",
            message=f"{auth.user.full_name} released ₹{money(item.amount_paise)} for {_request_line(row)}. "
                    f"Payment recorded as {item.code}.",
            target_url=ADMIN_PATH, recipient_user_ids=recipients, requires_action=False,
            dedupe_key=f"petty-cash:request:{row.id}:released")
    db.commit()
    return row


def request_payload(row: PettyCashRequest, auth: CurrentAuth) -> dict:
    by_key = decisions_by_approver(row)
    approvals = []
    for key, address in APPROVER_EMAILS.items():
        approval = by_key.get(key)
        approvals.append({
            "approver_key": key,
            "approver_name": approval.approver.full_name if approval else _approver_name(address),
            "approver_email": address,
            "decision": approval.decision if approval else None,
            "decided_at": approval.decided_at if approval else None,
            "remarks": approval.remarks if approval else None,
        })
    viewer_email = (auth.user.email or "").strip().lower()
    can_approve = (auth.effective_role == MANAGEMENT and auth.user.role == MANAGEMENT
                   and viewer_email in set(APPROVER_EMAILS.values())
                   and row.status in OPEN_STATES
                   and not any(approval.approver_email == viewer_email for approval in row.approvals))
    return {
        "id": row.id,
        "request_number": row.request_number,
        "requested_by_name": row.requested_by.full_name,
        "requested_by_id": row.requested_by_id,
        "recipient_name": row.recipient.full_name,
        "recipient_id": row.recipient_id,
        "branch_name": row.branch.name,
        "branch_id": row.branch_id,
        "amount": money(row.amount_paise),
        "purpose": row.purpose,
        "remarks": row.remarks,
        "request_date": row.request_date,
        "created_at": row.created_at,
        "status": row.status,
        "approvals": approvals,
        "rejection": ({"by_name": row.rejected_by.full_name if row.rejected_by else None,
                       "at": row.rejected_at, "reason": row.rejection_reason}
                      if row.status == REQUEST_REJECTED else None),
        "release": ({"amount": money(row.released_amount_paise or 0), "payment_mode": PAYMENT_MODES.get(row.payment_mode or ""),
                     "payment_date": row.payment_date, "reference": row.release_reference, "remarks": row.release_remarks,
                     "released_by_name": row.released_by.full_name if row.released_by else None,
                     "released_at": row.released_at,
                     "transaction_code": row.released_transaction.code if row.released_transaction else None,
                     "transaction_reversed_by_code": (row.released_transaction.reversed_by.code
                                                      if row.released_transaction and row.released_transaction.reversed_by else None)}
                    if row.status == REQUEST_RELEASED else None),
        "attachment": ({"id": row.attachments[0].id, "filename": row.attachments[0].filename,
                        "mime_type": row.attachments[0].mime_type, "file_size": row.attachments[0].file_size}
                       if row.attachments else None),
        "can_approve": can_approve,
        "can_release": (auth.effective_role == FINANCE and auth.user.role == FINANCE
                        and row.status == REQUEST_APPROVED
                        and has_both_approvals(row)),
    }


def list_requests(db: Session, auth: CurrentAuth, *, status: str | None, search: str | None, month: str | None,
                  page: int, page_size: int) -> dict:
    require_viewer(auth)
    if status is not None and status not in (*REQUEST_STATUSES, "open"):
        raise HTTPException(422, "Unknown request status")
    query = select(PettyCashRequest)
    if auth.effective_role == ADMIN:
        query = query.where(or_(PettyCashRequest.requested_by_id == auth.user.id,
                                PettyCashRequest.recipient_id == auth.user.id))
    if status == "open":
        query = query.where(PettyCashRequest.status.in_(OPEN_STATES))
    elif status:
        query = query.where(PettyCashRequest.status == status)
    if month:
        year, number = map(int, month.split("-"))
        query = query.where(PettyCashRequest.request_date.between(*month_range(year, number)))
    if text := clean(search):
        query = query.where(or_(PettyCashRequest.request_number.icontains(text, autoescape=True),
                                PettyCashRequest.purpose.icontains(text, autoescape=True),
                                PettyCashRequest.remarks.icontains(text, autoescape=True),
                                PettyCashRequest.requested_by.has(User.full_name.icontains(text, autoescape=True)),
                                PettyCashRequest.recipient.has(User.full_name.icontains(text, autoescape=True))))
    total = db.scalar(select(func.count()).select_from(query.subquery()))
    ordering = ([case((PettyCashRequest.status.in_(OPEN_STATES), 0), else_=1)]
                if auth.effective_role == MANAGEMENT else [])
    rows = db.scalars(
        query.options(
            joinedload(PettyCashRequest.requested_by), joinedload(PettyCashRequest.recipient),
            joinedload(PettyCashRequest.branch), joinedload(PettyCashRequest.rejected_by),
            joinedload(PettyCashRequest.released_by),
            joinedload(PettyCashRequest.released_transaction).joinedload(PettyCashTransaction.reversed_by),
            selectinload(PettyCashRequest.approvals).joinedload(PettyCashRequestApproval.approver),
            selectinload(PettyCashRequest.attachments))
        .order_by(*ordering, PettyCashRequest.id.desc()).offset((page - 1) * page_size).limit(page_size)).all()
    return {"total": total, "page": page, "page_size": page_size, "items": [request_payload(row, auth) for row in rows]}
