"""Petty cash ledger: balances, access, duplicates, corrections and concurrent spending.

Funding always runs through the dual-approval workflow (request -> Vinod + Chethan
approve -> Finance release); these tests exercise the ledger behaviour on top of it.
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
import os
import uuid

from fastapi import HTTPException
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.orm import sessionmaker

from app.api.dependencies import CurrentAuth
from app.core.database import Base, SessionLocal
from app.main import app
from app.models.entities import User
from app.modules.employee_portal.models import AuditEvent, Branch, UserBranchAccess
from app.modules.finance.models import ExpenseClaim
from app.modules.payables.models import Payable
from app.modules.petty_cash import request_service, service
from app.modules.petty_cash.models import PettyCashAccount, PettyCashTransaction
from auth_helpers import issue_test_session

TODAY = date.today().isoformat()
VINOD, CHETHAN = "vinod@nakshatech.com", "chethan@nakshatech.com"


def pdf(marker="bill"):
    return ("files", (f"{marker}.pdf", b"%PDF-1.4 " + marker.encode(), "application/pdf"))


@pytest.fixture
def api():
    with SessionLocal() as db:
        ho, blr = Branch(code="HO", name="Head Office"), Branch(code="BLR", name="Bengaluru")
        db.add_all([ho, blr])
        users = {key: User(email=email, full_name=key, role=role, password_hash="x", branch="Head Office")
                 for key, email, role in [("finance", "finance@pc.test", "finance"), ("admin", "admin@pc.test", "admin"),
                                          ("other", "other@pc.test", "admin"), ("software", "software@pc.test", "software_team"),
                                          ("vinod", VINOD, "management"), ("chethan", CHETHAN, "management"),
                                          ("outsider", "outsider@pc.test", "management"), ("employee", "employee@pc.test", "employee")]}
        db.add_all(users.values())
        db.flush()
        db.add(UserBranchAccess(user_id=users["admin"].id, branch_id=blr.id))
        tokens = {key: issue_test_session(db, user) for key, user in users.items()}
        ids = {key: user.id for key, user in users.items()} | {"ho": ho.id, "blr": blr.id}
        db.commit()

    class Api:
        client = TestClient(app)

        def call(self, who, method, path, **kwargs):
            return self.client.request(method, f"/api/petty-cash{path}", headers={"Authorization": f"Bearer {tokens[who]}"}, **kwargs)

        def request_funds(self, who="admin", key=None, **changes):
            body = {"submission_key": key or str(uuid.uuid4()), "recipient_id": ids["admin"], "branch_id": ids["ho"],
                    "amount": "1000.00", "purpose": "Office float", "remarks": "", "request_date": TODAY} | changes
            return self.call(who, "POST", "/requests", data=body)

        def decide(self, who, request_id, action="approve", remarks=None):
            return self.call(who, "POST", f"/requests/{request_id}/decision", json={"action": action, "remarks": remarks})

        def release(self, request_id, who="finance", key=None, **changes):
            body = {"release_key": key or str(uuid.uuid4()), "amount": "1000.00", "payment_mode": "cash",
                    "payment_date": TODAY, "reference": None, "remarks": None} | changes
            return self.call(who, "POST", f"/requests/{request_id}/release", json=body)

        def fund(self, amount="1000.00", recipient_id=None, branch_id=None, allocation_date=TODAY,
                 payment_mode="cash", reference=None, remarks=None, key=None, approve=None):
            """Full workflow up to the ledger entry; returns that allocation's transaction payload."""
            created = self.request_funds(
                key=key, recipient_id=recipient_id or ids["admin"], branch_id=branch_id or ids["ho"],
                amount=amount, request_date=allocation_date).json()
            for who in (approve or ("vinod", "chethan")):
                # A replayed submission is already decided; that must not fail the replay.
                assert self.decide(who, created["id"]).status_code in (200, 409)
            released = self.release(created["id"], key=key, amount=amount, payment_mode=payment_mode,
                                    reference=reference, remarks=remarks, payment_date=allocation_date)
            assert released.status_code == 200
            code = released.json()["release"]["transaction_code"]
            return next(item for item in self.call("finance", "GET", "/transactions?section=allocations&page_size=100").json()["items"]
                        if item["code"] == code)

        def spend(self, account_id, who="admin", files=None, **changes):
            data = {"request_id": str(uuid.uuid4()), "account_id": account_id, "title": "Tea", "category": "refreshments",
                    "expense_date": TODAY, "amount": "100.10", "description": "Client visit"} | changes
            return self.call(who, "POST", "/expenses", data=data, files=files if files is not None else [pdf(uuid.uuid4().hex)])

        def reverse(self, who, transaction_id, **changes):
            return self.call(who, "POST", f"/transactions/{transaction_id}/reverse",
                             json={"request_id": str(uuid.uuid4()), "reason": "Entered wrongly"} | changes)

        def summary(self, who="finance"):
            return self.call(who, "GET", "/summary").json()

    result = Api()
    result.ids = ids
    return result


def figures(summary):
    return summary["total_allocated"], summary["total_expenses"], summary["available_balance"]


def test_allocation_expense_and_replenishment_balances_are_exact(api):
    first = api.fund(amount="1000.10")
    for _ in range(3):
        assert api.spend(first["account_id"], amount="0.10").status_code == 200
    assert figures(api.summary()) == ("1000.10", "0.30", "999.80")
    assert api.fund(amount="0.20")["balance_after"] == "1000.00"
    assert figures(api.summary("admin")) == ("1000.30", "0.30", "1000.00")

    expense = api.spend(first["account_id"], files=[pdf("receipt")], title="Courier").json()
    listed = api.call("finance", "GET", "/transactions?section=expenses&search=courier").json()
    assert [item["id"] for item in listed["items"]] == [expense["id"]]
    content = api.call("finance", "GET", f"/bills/{expense['bills'][0]['id']}/content")
    assert content.content == b"%PDF-1.4 receipt" and content.headers["content-type"] == "application/pdf"


def test_accounts_are_separate_per_recipient_and_branch(api):
    ho = api.fund()["account_id"]
    blr = api.fund(branch_id=api.ids["blr"], amount="50")["account_id"]
    other = api.fund(recipient_id=api.ids["other"], amount="70")["account_id"]
    assert len({ho, blr, other}) == 3
    assert api.spend(blr, amount="50.01").status_code == 409
    assert api.spend(blr, amount="50").status_code == 200
    assert {row["id"]: row["available_balance"] for row in api.summary()["accounts"]} == {ho: "1000.00", blr: "0.00", other: "70.00"}
    assert [row["id"] for row in api.summary("other")["accounts"]] == [other]
    refused = api.request_funds(recipient_id=api.ids["other"], branch_id=api.ids["blr"])
    assert refused.status_code == 422  # The recipient is not authorized for this branch.
    assert api.request_funds(recipient_id=api.ids["employee"]).status_code == 422


def test_only_the_right_roles_touch_funds_and_admins_see_only_their_own_cash(api):
    for who in ("finance", "software", "outsider", "employee"):
        assert api.request_funds(who=who).status_code == 403, who
    for who in ("software", "outsider", "employee"):
        assert api.call(who, "GET", "/summary").status_code == 403, who
        assert api.call(who, "GET", "/transactions?section=expenses").status_code == 403, who
        assert api.call(who, "GET", "/recipients").status_code == 403, who
    account = api.fund()["account_id"]
    expense = api.spend(account).json()
    assert api.spend(account, "finance").status_code == 403
    assert api.spend(account, "other").status_code == 404
    assert api.reverse("other", expense["id"]).status_code == 404
    assert api.call("other", "GET", f"/bills/{expense['bills'][0]['id']}/content").status_code == 404
    assert api.call("other", "GET", f"/transactions?section=expenses&account_id={account}").json()["total"] == 0


@pytest.mark.parametrize("changes", [
    {"amount": "0"}, {"amount": "-5"}, {"amount": "1.001"}, {"amount": "1e3"}, {"amount": "NaN"}, {"title": "  "},
    {"category": "unknown"}, {"expense_date": (date.today() + timedelta(days=2)).isoformat()},
])
def test_invalid_expenses_change_nothing(api, changes):
    account = api.fund()["account_id"]
    assert api.spend(account, **changes).status_code == 422
    assert figures(api.summary()) == ("1000.00", "0.00", "1000.00")


def test_expense_needs_a_real_bill(api):
    account = api.fund()["account_id"]
    assert api.spend(account, files=[]).status_code == 422
    assert api.spend(account, files=[("files", ("bill.pdf", b"not a pdf", "application/pdf"))]).status_code == 415
    assert api.spend(account, files=[pdf("same"), pdf("same")]).status_code == 422
    assert api.summary()["total_expenses"] == "0.00"


def test_retries_and_duplicates_are_recorded_once(api):
    key = str(uuid.uuid4())
    first, again = api.fund(key=key), api.fund(key=key)
    assert first["id"] == again["id"]
    assert api.request_funds(key=key, amount="5").status_code == 409
    account = first["account_id"]

    # A retry must succeed even when the first attempt used up the balance.
    key = str(uuid.uuid4())
    spent = [api.spend(account, request_id=key, amount="1000", files=[pdf("x")]) for _ in range(2)]
    assert [item.status_code for item in spent] == [200, 200] and spent[0].json()["id"] == spent[1].json()["id"]
    assert figures(api.summary()) == ("1000.00", "1000.00", "0.00")

    second = api.request_funds(amount="10")
    for who in ("vinod", "chethan"):
        api.decide(who, second.json()["id"])
    assert api.release(second.json()["id"], amount="10", payment_mode="upi", reference=None).status_code == 422
    assert api.release(second.json()["id"], amount="10", payment_mode="upi", reference="UTR 123").status_code == 200
    third = api.request_funds(amount="100")
    for who in ("vinod", "chethan"):
        api.decide(who, third.json()["id"])
    assert api.release(third.json()["id"], amount="100", payment_mode="upi", reference="utr123").status_code == 409
    assert api.spend(account, amount="1000", files=[pdf("x")]).status_code == 409  # Same bill, same amount.
    assert api.summary()["available_balance"] == "10.00"


def test_corrections_are_reversals_that_keep_the_original(api):
    allocation = api.fund(payment_mode="bank_transfer", reference="NEFT1")
    expense = api.spend(allocation["account_id"], amount="400", files=[pdf("y")]).json()
    assert api.reverse("finance", allocation["id"]).status_code == 409  # Part of it is already spent.
    assert api.reverse("admin", allocation["id"]).status_code == 403
    assert api.reverse("finance", expense["id"]).status_code == 403
    assert api.reverse("admin", expense["id"], reason=" x ").status_code == 422
    correction = api.reverse("admin", expense["id"]).json()
    assert correction["reverses_code"] == expense["code"] and correction["balance_after"] == "1000.00"
    assert api.reverse("admin", expense["id"]).status_code == 409
    assert api.reverse("admin", correction["id"]).status_code == 409
    assert api.spend(allocation["account_id"], amount="400", files=[pdf("y")]).status_code == 200  # Bill can be re-entered.
    history = api.call("admin", "GET", "/transactions?section=expenses").json()["items"]
    assert len(history) == 3 and history[-1]["amount"] == "400.00" and history[-1]["reversed_by_code"] == correction["code"]

    second = api.fund(payment_mode="upi", reference="U1", amount="10")
    assert api.reverse("finance", second["id"]).status_code == 200
    api.fund(payment_mode="upi", reference="U1", amount="100")  # Reference is released.
    assert figures(api.summary()) == ("1100.00", "400.00", "700.00")


def test_month_and_date_filters_cover_all_records_net_of_reversals_and_balance_carries_forward(api):
    account = api.fund(allocation_date="2026-01-31", amount="1000")["account_id"]
    for index in range(12):
        assert api.spend(account, expense_date="2026-02-28", amount="10.10", title=f"Tea {index}").status_code == 200
    assert api.spend(account, expense_date="2026-03-01", amount="5").status_code == 200
    today_expense = api.spend(account, amount="40", title="Courier").json()
    api.reverse("admin", today_expense["id"])

    def listing(query="", who="finance", section="expenses"):
        return api.call(who, "GET", f"/transactions?section={section}{query}").json()

    everything = listing()
    assert everything["period_total"] == "126.20" and everything["total"] == 15
    assert everything["months"] == [TODAY[:7], "2026-03", "2026-02"]
    february = listing("&month=2026-02&page=2")
    assert (february["total"], len(february["items"]), february["period_total"]) == (12, 2, "121.20")
    assert february["months"] == everything["months"]
    assert listing("&month=2026-02&search=tea 11")["total"] == 1
    assert listing("&on_date=2026-03-01")["period_total"] == "5.00"
    assert listing(f"&month={TODAY[:7]}")["period_total"] == "0.00"  # The expense and its reversal cancel out.
    assert listing(f"&month={TODAY[:7]}&search=courier")["period_total"] == "0.00"
    empty = listing("&month=2025-12")
    assert (empty["total"], empty["period_total"]) == (0, "0.00")
    assert listing("&month=2026-01", section="allocations")["period_total"] == "1000.00"
    assert listing(who="other")["months"] == [] and listing(who="other")["period_total"] == "0.00"
    for bad in ("2026-13", "2026-1", "0000-01"):
        assert api.call("finance", "GET", f"/transactions?section=expenses&month={bad}").status_code == 422

    # January's unspent money stays available and is topped up, never reset.
    assert figures(api.summary()) == ("1000.00", "126.20", "873.80")
    assert api.fund(amount="100")["balance_after"] == "973.80"


def test_ledger_is_append_only_audited_and_separate_from_other_finance_records(api):
    item = api.fund()
    api.spend(item["account_id"])
    with SessionLocal() as db:
        row = db.get(PettyCashTransaction, item["id"])
        row.amount_paise = 1
        with pytest.raises(RuntimeError, match="append-only"):
            db.flush()
        db.rollback()
        db.delete(db.get(PettyCashTransaction, item["id"]))
        with pytest.raises(RuntimeError, match="append-only"):
            db.flush()
        db.rollback()
        events = db.scalars(select(AuditEvent.event_type).where(AuditEvent.module == "petty_cash").order_by(AuditEvent.id)).all()
        assert "PETTY_CASH_ALLOCATION" in events and "PETTY_CASH_EXPENSE" in events
        assert "PETTY_CASH_REQUEST_SUBMITTED" in events and "PETTY_CASH_REQUEST_RELEASED" in events
        assert db.scalar(select(func.count(ExpenseClaim.id))) == db.scalar(select(func.count(Payable.id))) == 0


def test_concurrent_requests_cannot_overspend_or_duplicate_on_postgresql():
    url = os.getenv("TEST_POSTGRES_URL")
    if not url:
        pytest.skip("TEST_POSTGRES_URL is required for real concurrency verification")
    schema = f"petty_cash_{uuid.uuid4().hex}"
    owner = create_engine(url)
    with owner.begin() as connection:
        connection.execute(text(f'CREATE SCHEMA "{schema}"'))
    engine = create_engine(url, connect_args={"options": f"-csearch_path={schema}"}, pool_size=12)
    Session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    try:
        Base.metadata.create_all(engine)
        with Session() as db:
            branch = Branch(code="HO", name="Head Office")
            people = [User(email=email, full_name=role, role="management" if role in ("vinod", "chethan") else role,
                           password_hash="x", branch="Head Office")
                      for role, email in [("finance", "finance@pc.test"), ("admin", "admin@pc.test"),
                                          ("vinod", VINOD), ("chethan", CHETHAN)]]
            db.add_all([branch, *people])
            db.commit()
            branch_id, ids = branch.id, {user.full_name: user.id for user in people}

        def run(user_id, operation, **values):
            with Session() as db:
                user = db.get(User, user_id)
                try:
                    return operation(db, None, CurrentAuth(user=user, claims={"role": user.role}, session=None), **values).id
                except HTTPException as exc:
                    return exc.status_code * -1

        def together(count, call):
            with ThreadPoolExecutor(count) as pool:
                return list(pool.map(call, range(count)))

        # Concurrent releases of one approved request: exactly one records the funds.
        funding = run(ids["admin"], request_service.submit, submission_key=str(uuid.uuid4()), recipient_id=ids["admin"],
                      branch_id=branch_id, amount="1000", purpose="Float", remarks=None, request_date=date.today())
        decisions = together(2, lambda index: run(ids[("vinod", "chethan")[index]], request_service.decide,
                                                  request_id=funding, action="approve", remarks=None))
        assert all(result > 0 for result in decisions)
        results = together(10, lambda _: run(ids["finance"], request_service.release, request_id=funding,
                                             release_key=str(uuid.uuid4()), amount="1000", payment_mode="cash",
                                             payment_date=date.today(), reference=None, remarks=None))
        assert sum(result > 0 for result in results) == 1 and results.count(-409) == 9

        # The same release submission replayed records once.
        same = str(uuid.uuid4())
        second = run(ids["admin"], request_service.submit, submission_key=str(uuid.uuid4()), recipient_id=ids["admin"],
                     branch_id=branch_id, amount="500", purpose="Float", remarks=None, request_date=date.today())
        for approver in ("vinod", "chethan"):
            assert run(ids[approver], request_service.decide, request_id=second, action="approve", remarks=None) > 0
        replays = together(10, lambda _: run(ids["finance"], request_service.release, request_id=second,
                                             release_key=same, amount="500", payment_mode="cash",
                                             payment_date=date.today(), reference=None, remarks=None))
        assert len(set(replays)) == 1

        with Session() as db:
            account = db.scalars(select(PettyCashAccount)).one()
            assert account.balance_paise == 150000

        def expense(key, index):
            bill = service.ValidatedFinanceAttachment(f"{index}.pdf", "application/pdf", ".pdf", f"%PDF-{index}".encode())
            return run(ids["admin"], service.record_expense, request_id=key, account_id=account.id, title="Tea",
                       category="other", expense_date=date.today(), amount="500", description="d", bills=[bill])

        results = together(10, lambda index: expense(str(uuid.uuid4()), index))
        assert sum(result > 0 for result in results) == 3 and results.count(-409) == 7
        target = max(results)
        reversals = together(6, lambda _: run(ids["admin"], service.reverse, transaction_id=target,
                                              request_id=str(uuid.uuid4()), reason="Mistake"))
        assert sum(result > 0 for result in reversals) == 1
        same = str(uuid.uuid4())
        assert len(set(together(10, lambda _: expense(same, 99)))) == 1
        with Session() as db:
            summary = service.account_summaries(db)
            assert (summary["total_allocated"], summary["total_expenses"], summary["available_balance"]) == ("1500.00", "1500.00", "0.00")
    finally:
        engine.dispose()
        with owner.begin() as connection:
            connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        owner.dispose()
