"""Petty cash funding requests: dual management approval before Finance can release.

Covers the full checklist: submission, independent approvals in any order, blocked
early release, authorization, duplicate protection, manipulation resistance, the
retired direct-allocation bypass, notifications, reversals and identity integrity.
"""
from datetime import date, timedelta
import uuid

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.core.database import SessionLocal
from app.main import app
from app.models.entities import User
from app.modules.notifications.models import GlobalNotification
from app.modules.petty_cash.models import (
    PettyCashAccount, PettyCashRequest, PettyCashRequestApproval, PettyCashTransaction,
)
from app.modules.employee_portal.models import Branch, UserBranchAccess
from auth_helpers import issue_test_session

TODAY = date.today().isoformat()
VINOD, CHETHAN = "vinod@nakshatech.com", "chethan@nakshatech.com"


@pytest.fixture
def api():
    with SessionLocal() as db:
        ho = Branch(code="HO", name="Head Office")
        db.add(ho)
        users = {key: User(email=email, full_name=name, role=role, password_hash="x", branch="Head Office")
                 for key, email, name, role in [
                     ("finance", "finance@pc.test", "Finance Team", "finance"),
                     ("admin", "admin@pc.test", "Admin", "admin"),
                     ("other", "other@pc.test", "Other Admin", "admin"),
                     ("software", "software@pc.test", "Software Team", "software_team"),
                     ("vinod", VINOD, "Vinod Kumar CS", "management"),
                     ("chethan", CHETHAN, "Chethan Kumar KG", "management"),
                     ("outsider", "outsider@pc.test", "Other Manager", "management"),
                     ("employee", "employee@pc.test", "Employee", "employee")]}
        db.add_all(users.values())
        db.flush()
        db.add(UserBranchAccess(user_id=users["admin"].id, branch_id=ho.id))
        tokens = {key: issue_test_session(db, user) for key, user in users.items()}
        ids = {key: user.id for key, user in users.items()} | {"ho": ho.id}
        db.commit()

    class Api:
        client = TestClient(app)

        def call(self, who, method, path, **kwargs):
            return self.client.request(method, f"/api/petty-cash{path}", headers={"Authorization": f"Bearer {tokens[who]}"}, **kwargs)

        def submit(self, who="admin", key=None, file=None, **changes):
            body = {"submission_key": key or str(uuid.uuid4()), "recipient_id": ids["admin"], "branch_id": ids["ho"],
                    "amount": "2500.00", "purpose": "Office float for January", "remarks": "Monthly float",
                    "request_date": TODAY} | changes
            files = {"file": file} if file else None
            return self.call(who, "POST", "/requests", data=body, files=files)

        def decide(self, who, request_id, action="approve", remarks=None):
            return self.call(who, "POST", f"/requests/{request_id}/decision", json={"action": action, "remarks": remarks})

        def release(self, request_id, who="finance", key=None, **changes):
            body = {"release_key": key or str(uuid.uuid4()), "amount": "2500.00", "payment_mode": "bank_transfer",
                    "payment_date": TODAY, "reference": "NEFT-1", "remarks": "Transferred"} | changes
            return self.call(who, "POST", f"/requests/{request_id}/release", json=body)

        def open_request(self, amount="2500.00", **changes):
            created = self.submit(amount=amount, **changes).json()
            return created["id"]

        def approve_both(self, request_id):
            assert self.decide("vinod", request_id).status_code == 200
            assert self.decide("chethan", request_id).status_code == 200

        def balance(self, who="admin"):
            return self.call(who, "GET", "/summary").json()["available_balance"]

    result = Api()
    result.ids = ids
    return result


def notification_rows(event_type=None):
    with SessionLocal() as db:
        query = select(GlobalNotification)
        if event_type:
            query = query.where(GlobalNotification.event_type == event_type)
        return [(row.recipient_user_id, row.event_type, row.dedupe_key) for row in db.scalars(query)]


def test_admin_submits_and_finance_sees_the_request_immediately(api):
    created = api.submit(file=("note.pdf", b"%PDF-1.4 note", "application/pdf")).json()
    assert created["status"] == "pending_approval"
    assert created["request_number"].startswith(f"PCR-{date.today().year}-")
    assert created["amount"] == "2500.00" and created["purpose"] == "Office float for January"
    assert created["requested_by_name"] == "Admin" and created["recipient_name"] == "Admin"
    assert [item["decision"] for item in created["approvals"]] == [None, None]
    assert created["attachment"]["filename"] == "note.pdf"
    # Submitting a request must not increase the petty cash balance.
    assert api.balance() == "0.00"

    seen = api.call("finance", "GET", "/requests").json()
    assert [item["id"] for item in seen["items"]] == [created["id"]]
    assert seen["items"][0]["approvals"][0]["approver_name"] == "Vinod Kumar CS"

    with SessionLocal() as db:
        assert db.scalar(select(func.count(PettyCashRequest.id))) == 1
        assert db.scalar(select(func.count(PettyCashTransaction.id))) == 0

    content = api.call("finance", "GET", f"/requests/attachments/{created['attachment']['id']}/content")
    assert content.content == b"%PDF-1.4 note"
    assert api.call("employee", "GET", f"/requests/attachments/{created['attachment']['id']}/content").status_code == 403


@pytest.mark.parametrize("first", ["vinod", "chethan"])
def test_either_manager_approves_first_but_both_are_required(api, first):
    second = "chethan" if first == "vinod" else "vinod"
    request_id = api.open_request()

    assert api.decide(first, request_id).status_code == 200
    partial = api.call("admin", "GET", f"/requests/{request_id}").json()
    assert partial["status"] == "partially_approved"
    decisions = {item["approver_key"]: item["decision"] for item in partial["approvals"]}
    assert decisions == {"vinod": "approved" if first == "vinod" else None,
                         "chethan": "approved" if first == "chethan" else None}
    # One approval must never be enough for Finance.
    refused = api.release(request_id)
    assert refused.status_code == 409 and "Both management approvals" in refused.json()["detail"]
    assert api.balance() == "0.00"

    assert api.decide(second, request_id).status_code == 200
    full = api.call("admin", "GET", f"/requests/{request_id}").json()
    assert full["status"] == "approved" and all(item["decision"] == "approved" for item in full["approvals"])

    released = api.release(request_id, key=str(uuid.uuid4()))
    assert released.status_code == 200
    payload = released.json()
    assert payload["status"] == "released"
    assert payload["release"]["amount"] == "2500.00"
    assert payload["release"]["payment_mode"] == "Bank Transfer"
    assert payload["release"]["reference"] == "NEFT-1"
    assert payload["release"]["transaction_code"].startswith("PC-ALC-")
    assert payload["release"]["released_by_name"] == "Finance Team"
    assert api.balance() == "2500.00"

    with SessionLocal() as db:
        account = db.scalars(select(PettyCashAccount)).one()
        assert account.balance_paise == 250000
        row = db.get(PettyCashRequest, request_id)
        assert row.status == "released" and row.released_amount_paise == 250000
        assert row.released_transaction_id is not None


def test_unauthorized_users_cannot_approve_or_release(api):
    request_id = api.open_request()
    for who in ("admin", "finance", "software", "outsider", "employee"):
        assert api.decide(who, request_id).status_code == 403, who
    for who in ("admin", "software", "outsider", "employee"):
        assert api.release(request_id, who=who).status_code == 403, who
    # A management session for an unauthorized account can never decide.
    assert api.decide("outsider", request_id, action="reject", remarks="No").status_code == 403
    assert api.call("employee", "GET", "/requests").status_code == 403
    assert api.call("outsider", "GET", "/requests").status_code == 403
    assert api.balance() == "0.00"


def test_duplicate_approvals_are_prevented(api):
    request_id = api.open_request()
    assert api.decide("vinod", request_id).status_code == 200
    again = api.decide("vinod", request_id)
    assert again.status_code == 409 and "already decided" in again.json()["detail"]
    switched = api.decide("vinod", request_id, action="reject", remarks="Changed my mind")
    assert switched.status_code == 409
    with SessionLocal() as db:
        assert db.scalar(select(func.count(PettyCashRequestApproval.id))) == 1
        # The database itself refuses a second decision from the same approver.
        row = db.get(PettyCashRequest, request_id)
        db.add(PettyCashRequestApproval(request_id=row.id, approver_key="vinod", approver_user_id=api.ids["vinod"],
                                        approver_email=VINOD, decision="approved"))
        with pytest.raises(IntegrityError):
            db.flush()
        db.rollback()


def test_duplicate_releases_are_prevented_and_replays_are_idempotent(api):
    request_id = api.open_request()
    api.approve_both(request_id)
    key = str(uuid.uuid4())
    first = api.release(request_id, key=key)
    assert first.status_code == 200
    # A network retry of the same release returns the same record and records nothing new.
    replay = api.release(request_id, key=key)
    assert replay.status_code == 200
    assert replay.json()["release"]["transaction_code"] == first.json()["release"]["transaction_code"]
    assert api.release(request_id, key=key, remarks="Different payment details").status_code == 409
    # A different release submission must never pay again.
    second = api.release(request_id, key=str(uuid.uuid4()))
    assert second.status_code == 409 and "already been released" in second.json()["detail"]
    assert api.balance() == "2500.00"
    with SessionLocal() as db:
        assert db.scalar(select(func.count(PettyCashTransaction.id))) == 1


def test_rejected_requests_are_terminal_and_never_releasable(api):
    request_id = api.open_request()
    assert api.decide("vinod", request_id, action="reject").status_code == 422  # A reason is required.
    assert api.decide("vinod", request_id, action="reject", remarks="Budget not approved").status_code == 200
    payload = api.call("admin", "GET", f"/requests/{request_id}").json()
    assert payload["status"] == "rejected"
    assert payload["rejection"]["reason"] == "Budget not approved"
    assert payload["rejection"]["by_name"] == "Vinod Kumar CS"
    # Rejection ends the request: the other manager and Finance can do nothing more.
    assert api.decide("chethan", request_id).status_code == 409
    assert api.release(request_id).status_code == 409
    assert api.balance() == "0.00"

    # A rejection after one approval also ends the request.
    other = api.open_request()
    assert api.decide("chethan", other).status_code == 200
    assert api.decide("vinod", other, action="reject", remarks="Wrong branch").status_code == 200
    assert api.call("admin", "GET", f"/requests/{other}").json()["status"] == "rejected"
    assert api.release(other).status_code == 409
    assert api.balance() == "0.00"


def test_amount_recipient_and_branch_cannot_be_manipulated(api):
    request_id = api.open_request(amount="2500.00")
    api.approve_both(request_id)
    for wrong in ("2400.00", "2600.00"):
        refused = api.release(request_id, amount=wrong)
        assert refused.status_code == 422 and "must match the approved amount" in refused.json()["detail"]
    assert api.release(request_id, amount="0.00").status_code == 422
    assert api.balance() == "0.00"
    # There is no edit route: a revised financial request must be a fresh request.
    for method in ("PATCH", "PUT"):
        assert api.call("finance", method, f"/requests/{request_id}",
                        json={"amount": "1", "recipient_id": 1, "branch_id": 1}).status_code in (404, 405)
    payload = api.call("admin", "GET", f"/requests/{request_id}").json()
    assert payload["amount"] == "2500.00" and payload["recipient_id"] == api.ids["admin"]
    assert payload["branch_id"] == api.ids["ho"]
    # A fresh request for a revised amount goes through full approval again.
    fresh = api.submit(amount="3000.00").json()
    assert fresh["status"] == "pending_approval" and fresh["amount"] == "3000.00"
    assert fresh["id"] != request_id


def test_direct_allocation_bypass_is_retired(api):
    # The legacy direct-allocation routes are gone: nothing can fund without approval.
    assert api.call("finance", "POST", "/allocations", json={
        "request_id": str(uuid.uuid4()), "recipient_id": api.ids["admin"], "branch_id": api.ids["ho"],
        "amount": "999", "allocation_date": TODAY, "payment_mode": "cash"}).status_code in (404, 405)
    assert api.call("finance", "GET", "/allocations/monthly-status", params={
        "request_id": str(uuid.uuid4()), "recipient_id": api.ids["admin"], "branch_id": api.ids["ho"],
        "allocation_date": TODAY, "amount": "1"}).status_code in (404, 405)
    assert api.balance() == "0.00"
    # A pending request cannot be turned into funds by any direct call.
    request_id = api.open_request()
    assert api.release(request_id).status_code == 409
    assert api.balance() == "0.00"


def test_submissions_are_validated_and_idempotent(api):
    assert api.submit(amount="1.001").status_code == 422
    assert api.submit(amount="0").status_code == 422
    assert api.submit(amount="NaN").status_code == 422
    assert api.submit(purpose="  ").status_code == 422
    assert api.submit(request_date=(date.today() + timedelta(days=1)).isoformat()).status_code == 422
    assert api.submit(branch_id=api.ids["ho"] + 999).status_code == 422
    assert api.submit(recipient_id=api.ids["employee"]).status_code == 422
    assert api.submit(file=("bad.pdf", b"not a pdf", "application/pdf")).status_code == 415
    assert api.call("admin", "GET", "/requests").json()["total"] == 0

    key = str(uuid.uuid4())
    first = api.submit(key=key).json()
    replay = api.submit(key=key).json()
    assert replay["id"] == first["id"]
    assert api.submit(key=key, amount="5.00").status_code == 409
    assert api.call("admin", "GET", "/requests").json()["total"] == 1


def test_release_is_validated_and_requests_are_visible_to_the_right_people(api):
    request_id = api.open_request()
    api.approve_both(request_id)
    assert api.release(request_id, payment_mode="upi", reference=None).status_code == 422
    assert api.release(request_id, payment_mode="bitcoin").status_code == 422
    assert api.release(request_id, payment_date=(date.today() + timedelta(days=1)).isoformat()).status_code == 422
    assert api.release(request_id).status_code == 200
    assert api.balance() == "2500.00"

    assert api.call("admin", "GET", "/requests").json()["total"] == 1
    assert api.call("finance", "GET", "/requests").json()["total"] == 1
    assert api.call("vinod", "GET", "/requests").json()["total"] == 1
    assert api.call("chethan", "GET", "/requests").json()["total"] == 1
    assert api.call("outsider", "GET", f"/requests/{request_id}").status_code == 403
    assert api.call("other", "GET", f"/requests/{request_id}").status_code == 404  # Another Admin sees nothing.
    listed = api.call("admin", "GET", "/requests?status=released&search=float").json()
    assert listed["total"] == 1
    assert api.call("admin", "GET", "/requests?status=nonsense").status_code == 422


def test_notifications_reach_only_the_intended_users(api):
    request_id = api.open_request()
    finance_id = api.ids["finance"]
    submitted = notification_rows("petty_cash_request.submitted")
    assert {(row[0]) for row in submitted} == {api.ids["vinod"], api.ids["chethan"], finance_id}

    api.decide("vinod", request_id)
    needs = notification_rows("petty_cash_request.needs_your_approval")
    assert [row[0] for row in needs] == [api.ids["chethan"]]
    with SessionLocal() as db:
        original = db.scalars(select(GlobalNotification).where(
            GlobalNotification.recipient_user_id == api.ids["vinod"],
            GlobalNotification.event_type == "petty_cash_request.submitted")).one()
        assert original.resolved_at is not None
    partial = notification_rows("petty_cash_request.part_approved")
    assert {row[0] for row in partial} == {api.ids["admin"], finance_id}

    api.decide("chethan", request_id)
    ready = notification_rows("petty_cash_request.ready_to_release")
    assert [row[0] for row in ready] == [finance_id]
    assert [row[0] for row in notification_rows("petty_cash_request.approved")] == [api.ids["admin"]]

    api.release(request_id)
    released = notification_rows("petty_cash_request.released")
    assert [row[0] for row in released] == [api.ids["admin"]]

    # Nobody outside the workflow received anything, and replays never duplicate.
    for who in ("software", "outsider", "employee", "other"):
        assert notification_rows() and all(row[0] != api.ids[who] for row in notification_rows())
    before = len(notification_rows())
    api.submit(key=str(uuid.uuid4()))
    assert len(notification_rows()) > before  # A new request is a new event.
    replay_key = str(uuid.uuid4())
    api.submit(key=replay_key)
    count = len(notification_rows())
    api.submit(key=replay_key)
    assert len(notification_rows()) == count


def test_existing_history_bills_and_reversals_stay_functional(api):
    # Establish history through the workflow, spend, and correct by reversal.
    first = api.open_request(amount="1000.00")
    api.approve_both(first)
    released = api.release(first, amount="1000.00").json()
    transaction_id = int(released["release"]["transaction_code"].rsplit("-", 1)[1])
    account_id = api.call("admin", "GET", "/summary").json()["accounts"][0]["id"]
    expense = api.call("admin", "POST", "/expenses", data={
        "request_id": str(uuid.uuid4()), "account_id": account_id, "title": "Tea", "category": "refreshments",
        "expense_date": TODAY, "amount": "400", "description": "Staff tea"},
        files=[("files", ("tea.pdf", b"%PDF-1.4 tea", "application/pdf"))]).json()
    assert api.balance() == "600.00"

    # A released allocation can only be corrected while the funds are unspent.
    blocked = api.call("finance", "POST", f"/transactions/{transaction_id}/reverse",
                       json={"request_id": str(uuid.uuid4()), "reason": "Wrong account credited"})
    assert blocked.status_code == 409  # Part of it is already spent.

    # Expense reversals restore only what was spent.
    expense_reversal = api.call("admin", "POST", f"/transactions/{expense['id']}/reverse",
                                json={"request_id": str(uuid.uuid4()), "reason": "Entered twice"})
    assert expense_reversal.status_code == 200 and api.balance() == "1000.00"

    # Correcting the release allocation stays possible and is not an approval bypass.
    correction = api.call("finance", "POST", f"/transactions/{transaction_id}/reverse",
                          json={"request_id": str(uuid.uuid4()), "reason": "Wrong account credited"})
    assert correction.status_code == 200 and api.balance() == "0.00"
    # The released request stays terminal: no second release, no balance resurrection.
    assert api.release(first, key=str(uuid.uuid4())).status_code == 409
    assert api.balance() == "0.00"

    # The original records survive intact and old bills remain readable.
    bill = api.call("admin", "GET", f"/bills/{expense['bills'][0]['id']}/content")
    assert bill.content == b"%PDF-1.4 tea"
    allocations = api.call("finance", "GET", "/transactions?section=allocations").json()["items"]
    assert len(allocations) == 2  # The allocation and its reversal.
    assert allocations[1]["reversed_by_code"] == allocations[0]["code"]


def test_admin_and_software_team_identities_stay_independent(api):
    from app.services.seed import _ensure_admin_role
    with SessionLocal() as db:
        admin = User(email="admin@nakshatech.com", full_name="Software Team", role="admin", password_hash="x", branch="Head Office")
        software = User(email="software.team@nakshatech.com", full_name="Software Team", role="software_team",
                        password_hash="x", branch="Head Office")
        db.add_all([admin, software])
        db.flush()
        for _ in range(2):  # Simulate repeated container restarts.
            _ensure_admin_role(db)
        db.commit()
        db.refresh(admin)
        db.refresh(software)
        # The corrected Admin display name survives seeding; the Software Team account is untouched.
        assert admin.full_name == "Administrator" and admin.role == "admin"
        admin.full_name = "Admin"
        _ensure_admin_role(db)
        assert admin.full_name == "Admin"
        assert software.full_name == "Software Team" and software.role == "software_team"
        assert admin.id != software.id


def test_workflow_state_machine_rejects_invalid_transitions(api):
    request_id = api.open_request()
    # Approvals only on open requests.
    api.approve_both(request_id)
    assert api.decide("vinod", request_id).status_code == 409  # Closed for decisions.
    api.release(request_id)
    for action in ("approve", "reject"):
        assert api.decide("chethan", request_id, action=action, remarks="x").status_code == 409
    payload = api.call("admin", "GET", f"/requests/{request_id}").json()
    assert payload["status"] == "released" and payload["can_approve"] is False
    assert payload["can_release"] is False


def test_finance_absence_does_not_rollback_requests_or_approvals(api):
    with SessionLocal() as db:
        finance = db.get(User, api.ids["finance"])
        finance.is_active = False
        finance.account_status = "disabled"
        db.commit()
    response = api.submit()
    assert response.status_code == 200, response.text
    request_id = response.json()["id"]
    api.approve_both(request_id)
    assert api.balance() == "0.00"
    with SessionLocal() as db:
        finance = db.get(User, api.ids["finance"])
        finance.is_active = True
        finance.account_status = "active"
        db.commit()
    assert api.call("finance", "GET", "/requests").json()["items"][0]["can_release"] is True
    assert api.release(request_id).status_code == 200


def test_changed_approver_role_cannot_use_an_old_management_session(api):
    request_id = api.open_request()
    with SessionLocal() as db:
        db.get(User, api.ids["vinod"]).role = "employee"
        db.commit()
    assert api.decide("vinod", request_id).status_code == 403
    assert api.submit().status_code == 409
    assert api.release(request_id).status_code == 409


def test_duplicate_payment_reference_does_not_change_second_request_or_balance(api):
    first = api.open_request()
    api.approve_both(first)
    key = str(uuid.uuid4())
    assert api.release(first, key=key).status_code == 200
    second = api.open_request()
    api.approve_both(second)
    assert api.release(second, key=key).status_code == 409
    assert api.release(second).status_code == 409
    assert api.balance() == "2500.00"
    payload = api.call("finance", "GET", f"/requests/{second}").json()
    assert payload["status"] == "approved" and payload["can_release"]
    assert api.release(second, reference="NEFT-2").status_code == 200
    assert api.balance() == "5000.00"


def test_management_open_filter_and_paging(api):
    old = api.open_request()
    closed = api.open_request()
    api.approve_both(closed)
    page = api.call("vinod", "GET", "/requests?page_size=1").json()
    assert page["total"] == 2 and page["items"][0]["id"] == old
    opened = api.call("vinod", "GET", "/requests?status=open").json()
    assert opened["total"] == 1 and opened["items"][0]["id"] == old
