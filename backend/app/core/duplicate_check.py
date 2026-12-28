"""Cross-table duplicate protection for newly created prospects and clients.

One rule set for every creator (BD employee, BD manager, Management, Finance):

* Same contact e-mail anywhere (prospect, client, Management client) -> blocked.
* Same company name anywhere -> 409 "Duplicate company: ..." that the user may
  explicitly override by resubmitting with ``confirm_company_duplicate=True``.

Only *new* records are checked, so existing legacy duplicates never block edits.
"""
from __future__ import annotations

import re
from typing import Iterable

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session


def company_key(value: str | None) -> str:
    value = re.sub(r"[^\w\s]", "", (value or "").lower())
    value = re.sub(r"\bprivate\s+limited\b|\bpvt\s+ltd\b", "pvt ltd", value)
    return " ".join(value.split())


def email_key(value: str | None) -> str:
    return (value or "").strip().lower()


def enforce_new_record_rules(
    db: Session,
    *,
    company_name: str,
    emails: Iterable[str | None],
    confirmed: bool = False,
    check_prospects: bool = True,
    check_clients: bool = True,
) -> None:
    from app.modules.bd_employee.models import BdEmployeeProspect
    from app.modules.finance.models import FinanceClient, FinanceClientMasterProfile
    from app.modules.finance.visibility import hidden_client_ids
    from app.modules.management_clients.models import ManagementClientIntake

    wanted = {key for key in (email_key(e) for e in emails) if key}
    name_key = company_key(company_name)

    # (kind, company_name, emails) for every existing record that could conflict.
    existing: list[tuple[str, str, set[str]]] = []
    if check_prospects:
        for name, mail in db.execute(select(BdEmployeeProspect.company_name, BdEmployeeProspect.contact_email)):
            existing.append(("prospect", name, {email_key(mail)}))
    if check_clients:
        hidden = hidden_client_ids(db)
        for cid, name, mail, contact_mail in db.execute(
            select(FinanceClient.id, FinanceClient.client_name, FinanceClient.client_email,
                   FinanceClientMasterProfile.contact_person_email)
            .outerjoin(FinanceClientMasterProfile, FinanceClientMasterProfile.client_id == FinanceClient.id)
        ):
            if cid in hidden:
                continue
            existing.append(("client", name, {email_key(mail), email_key(contact_mail)}))
        for name, mail, contact_mail in db.execute(
            select(ManagementClientIntake.client_name, ManagementClientIntake.client_email,
                   ManagementClientIntake.contact_person_email)
        ):
            existing.append(("Management client", name, {email_key(mail), email_key(contact_mail)}))

    for kind, _name, mails in existing:
        clash = wanted & mails
        if clash:
            raise HTTPException(
                409,
                f"Duplicate email: {sorted(clash)[0]} is already registered on an existing {kind}. "
                "The same contact email cannot be used again.",
            )
    if not confirmed and name_key:
        for kind, name, _mails in existing:
            if company_key(name) == name_key:
                raise HTTPException(
                    409,
                    f"Duplicate company: {name} is already registered as a {kind}. "
                    "Continue only if this is a different company or branch.",
                )
