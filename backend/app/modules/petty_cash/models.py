"""Petty cash tables. Additive, with no links to any other finance ledger.

``PettyCashTransaction`` is append-only: a mistake is corrected by a reversal row that
points at the original, never by changing or deleting it. Amounts are whole paise.
"""
from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import BigInteger, CheckConstraint, Date, DateTime, ForeignKey, Integer, LargeBinary, String, Text, UniqueConstraint, event
from sqlalchemy.orm import Mapped, deferred, mapped_column, relationship

from app.core.database import Base
from app.models.entities import User, utc_now
from app.modules.employee_portal.models import Branch

ALLOCATION = "allocation"
ALLOCATION_REVERSAL = "allocation_reversal"
EXPENSE = "expense"
EXPENSE_REVERSAL = "expense_reversal"
CODE_PREFIX = {ALLOCATION: "PC-ALC", ALLOCATION_REVERSAL: "PC-ALR", EXPENSE: "PC-EXP", EXPENSE_REVERSAL: "PC-EXR"}


class PettyCashAccount(Base):
    """One account per recipient and branch. ``balance_paise`` always equals its ledger total."""

    __tablename__ = "petty_cash_accounts"
    __table_args__ = (
        UniqueConstraint("recipient_id", "branch_id", name="uq_petty_cash_account_recipient_branch"),
        CheckConstraint("balance_paise >= 0", name="ck_petty_cash_account_balance"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    recipient_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    branch_id: Mapped[int] = mapped_column(ForeignKey("branches.id"), index=True)
    balance_paise: Mapped[int] = mapped_column(BigInteger, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)

    recipient: Mapped[User] = relationship()
    branch: Mapped[Branch] = relationship()


class PettyCashTransaction(Base):
    __tablename__ = "petty_cash_transactions"
    __table_args__ = (CheckConstraint("amount_paise > 0", name="ck_petty_cash_transaction_amount"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("petty_cash_accounts.id"), index=True)
    kind: Mapped[str] = mapped_column(String(24), index=True)
    amount_paise: Mapped[int] = mapped_column(BigInteger)
    balance_after_paise: Mapped[int] = mapped_column(BigInteger)
    transaction_date: Mapped[date] = mapped_column(Date, index=True)
    # One id per form submission, so a double click or network retry is recorded once.
    request_id: Mapped[str] = mapped_column(String(36), unique=True)
    request_hash: Mapped[str] = mapped_column(String(64))
    # A transaction can be reversed only once.
    reverses_id: Mapped[int | None] = mapped_column(ForeignKey("petty_cash_transactions.id"), unique=True, nullable=True)
    payment_mode: Mapped[str | None] = mapped_column(String(20), nullable=True)
    reference: Mapped[str | None] = mapped_column(String(120), nullable=True)
    title: Mapped[str | None] = mapped_column(String(160), nullable=True)
    category: Mapped[str | None] = mapped_column(String(40), nullable=True)
    # Allocation remarks, expense description or reversal reason.
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)

    account: Mapped[PettyCashAccount] = relationship()
    created_by: Mapped[User] = relationship()
    reverses: Mapped[PettyCashTransaction | None] = relationship(remote_side=[id], back_populates="reversed_by")
    reversed_by: Mapped[PettyCashTransaction | None] = relationship(back_populates="reverses", uselist=False)
    bills: Mapped[list[PettyCashBill]] = relationship(back_populates="transaction", order_by="PettyCashBill.id")

    @property
    def code(self) -> str:
        return f"{CODE_PREFIX[self.kind]}-{self.created_at.year}-{self.id:05d}"


class PettyCashBill(Base):
    """Stored with the expense in one database transaction, so an expense never lacks its bill."""

    __tablename__ = "petty_cash_bills"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    transaction_id: Mapped[int] = mapped_column(ForeignKey("petty_cash_transactions.id"), index=True)
    filename: Mapped[str] = mapped_column(String(255))
    mime_type: Mapped[str] = mapped_column(String(80))
    file_size: Mapped[int] = mapped_column(Integer)
    sha256: Mapped[str] = mapped_column(String(64), index=True)
    content: Mapped[bytes] = deferred(mapped_column(LargeBinary))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)

    transaction: Mapped[PettyCashTransaction] = relationship(back_populates="bills")


class PettyCashReference(Base):
    """Payment references currently in use. Reversing an allocation releases its reference for re-entry."""

    __tablename__ = "petty_cash_references"

    reference_key: Mapped[str] = mapped_column(String(150), primary_key=True)
    transaction_id: Mapped[int] = mapped_column(ForeignKey("petty_cash_transactions.id"), unique=True)


def _refuse_change(_mapper, _connection, target) -> None:
    raise RuntimeError(f"{type(target).__name__} records are append-only; record a reversal instead")


for _model in (PettyCashTransaction, PettyCashBill):
    event.listen(_model, "before_update", _refuse_change)
    event.listen(_model, "before_delete", _refuse_change)
