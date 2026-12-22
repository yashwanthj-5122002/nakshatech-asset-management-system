"""Creator-based BD client Edit / Delete rules shared by BD Manager and BD Employee.

Ownership is always evaluated on the server from the authenticated user's
database id. A personally registered BD client is mutable only when all of
these hold:

    client.created_by_id == actor.id
    client.source_team == "bd_team"
    client.is_active is True

Manager supervision, legacy handoff visibility, employee name matching, email
matching and frontend state never grant mutation rights, so calling these APIs
directly with somebody else's client id is always rejected.

Dependency validation runs inside the same transaction as the mutation with the
client row locked, so a concurrent project / pilot / finance insert cannot slip
between the check and the delete. Database foreign keys are treated only as a
last line of defence - never as the permission or dependency check itself.
"""
from __future__ import annotations

from typing import Iterable, Sequence

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.dependencies import CurrentAuth
from app.models.entities import User, utc_now
from app.modules.bd_employee.handoff_models import BdClientHandoff
from app.modules.bd_employee.models import BdEmployeeProspectClientLink
from app.modules.business.models import BusinessRecord
from app.modules.finance.advance import ClientAdvanceFollowUp, ClientAdvanceTransaction
from app.modules.finance.models import FinanceClient, FinanceClientMasterProfile, FinanceProject
from app.modules.finance.schemas import FinanceClientCreateRequest
from app.modules.finance.visibility import hidden_client_ids
from app.modules.management_projects.models import ManagementProjectLink
from app.modules.operations.models import BDOpportunity
from app.modules.projections.models import BusinessProjection

BD_CLIENT_ROLES = ("bd", "bd_employee")

DEPENDENCY_BLOCKED_MESSAGE = (
    "This client cannot be deleted because it has existing projects or linked records."
)
CLIENT_CODE_LOCKED_MESSAGE = (
    "Client ID cannot be changed because this client has existing projects or linked records."
)
NOT_OWNER_MESSAGE = "Only the original client creator can modify this client"
NO_ACCESS_MESSAGE = "BD client management access required"


def require_bd_client_actor(auth: CurrentAuth, *, role: str) -> User:
    """Validate the caller's actual AND effective role for a BD client mutation.

    Both must equal the expected role so an inherited/overridden claim, a stale
    token or an admin acting through another role can never widen access.
    """
    if role not in BD_CLIENT_ROLES:
        raise HTTPException(status_code=403, detail=NO_ACCESS_MESSAGE)
    user = auth.user
    actual = str(user.role or "").strip().lower()
    effective = str(auth.effective_role or "").strip().lower()
    if actual != role or effective != role:
        raise HTTPException(status_code=403, detail=NO_ACCESS_MESSAGE)
    if not user.is_active:
        raise HTTPException(status_code=403, detail="Account inactive")
    return user


def is_bd_client_owner(client: FinanceClient, actor: User) -> bool:
    """Creator-based ownership only: no name/email matching, no supervision."""
    return bool(
        client is not None
        and client.created_by_id is not None
        and client.created_by_id == actor.id
        and client.source_team == "bd_team"
        and client.is_active is True
    )


def client_ids_with_dependencies(db: Session, client_ids: Iterable[int]) -> set[int]:
    """Subset of ``client_ids`` that still has dependent business records.

    Checked explicitly (never delegated to database ON DELETE rules) so a
    ``SET NULL`` or ``CASCADE`` foreign key can never disconnect or remove
    historical records behind the user's back. Projects are the root of the
    operational/financial chain (pilots, invoices, billing, payments, feedback,
    management links, BD project links), and every module that references a
    client directly is queried here too.
    """
    ids = {int(value) for value in client_ids if value is not None}
    if not ids:
        return set()
    blocked: set[int] = set()

    def collect(statement) -> None:
        blocked.update(int(value) for value in db.scalars(statement).all() if value is not None)

    # Root dependency: any project (regular, free pilot, paid pilot) for the client.
    collect(select(FinanceProject.client_id).where(FinanceProject.client_id.in_(ids)).distinct())
    # Direct client references across the remaining modules.
    collect(select(ManagementProjectLink.finance_client_id).where(
        ManagementProjectLink.finance_client_id.in_(ids)).distinct())
    collect(select(BdClientHandoff.registered_client_id).where(
        BdClientHandoff.registered_client_id.in_(ids)).distinct())
    collect(select(BdEmployeeProspectClientLink.client_id).where(
        BdEmployeeProspectClientLink.client_id.in_(ids)).distinct())
    collect(select(BusinessRecord.client_id).where(BusinessRecord.client_id.in_(ids)).distinct())
    collect(select(BusinessProjection.client_id).where(BusinessProjection.client_id.in_(ids)).distinct())
    collect(select(BDOpportunity.client_id).where(BDOpportunity.client_id.in_(ids)).distinct())
    collect(select(ClientAdvanceTransaction.client_id).where(
        ClientAdvanceTransaction.client_id.in_(ids)).distinct())
    collect(select(ClientAdvanceFollowUp.client_id).where(
        ClientAdvanceFollowUp.client_id.in_(ids)).distinct())
    return blocked & ids


def bd_client_permissions(
    db: Session, *, actor: User, clients: Sequence[FinanceClient],
) -> dict[int, dict[str, bool]]:
    """Server-calculated ``can_edit`` / ``can_delete`` / ``can_edit_client_code``.

    Batched with one query per dependency table, never one query per client.
    ``can_delete`` and ``can_edit_client_code`` share the same dependency gate:
    a client with projects or linked records keeps its code and cannot be
    deleted, while plain detail edits stay available to the creator.
    """
    clients = list(clients)
    flags: dict[int, dict[str, bool]] = {
        client.id: {"can_edit": False, "can_delete": False, "can_edit_client_code": False}
        for client in clients
    }
    owned = [client for client in clients if is_bd_client_owner(client, actor)]
    if not owned:
        return flags
    blocked = client_ids_with_dependencies(db, [client.id for client in owned])
    for client in owned:
        clean = client.id not in blocked
        flags[client.id] = {
            "can_edit": True,
            "can_delete": clean,
            "can_edit_client_code": clean,
        }
    return flags


def attach_client_permission_flags(
    rows: list[dict], flags: dict[int, dict[str, bool]],
) -> list[dict]:
    """Merge permission flags into already-built client payload dictionaries."""
    for row in rows:
        row_flags = flags.get(row.get("id"))
        if row_flags:
            row.update(row_flags)
    return rows


def client_response_with_flags(db: Session, *, actor: User, client: FinanceClient) -> dict:
    """Single-client payload plus its freshly calculated permission flags."""
    from app.modules.finance.service import client_payload

    payload = client_payload(client)
    payload.update(bd_client_permissions(db, actor=actor, clients=[client]).get(client.id, {}))
    return payload


def owned_bd_client(db: Session, *, actor: User, client_id: int, lock: bool = False) -> FinanceClient:
    """Resolve a client the caller personally registered, or raise.

    Hidden clients stay invisible (404) and clients owned by anybody else,
    including Management and other BD users, are rejected with 403 even when
    the request is made outside the frontend.
    """
    query = select(FinanceClient).where(FinanceClient.id == client_id)
    if lock:
        query = query.with_for_update()
    client = db.scalar(query)
    if client is None or client.id in hidden_client_ids(db):
        raise HTTPException(status_code=404, detail="Client not found")
    if not is_bd_client_owner(client, actor):
        raise HTTPException(status_code=403, detail=NOT_OWNER_MESSAGE)
    return client


def _record_change(changes: dict[str, dict], name: str, before, after) -> None:
    if before != after:
        changes[name] = {"before": before, "after": after}


def update_owned_bd_client(
    db: Session, *, actor: User, client: FinanceClient, payload: FinanceClientCreateRequest,
) -> dict[str, dict]:
    """Apply a creator-safe client edit and return the changed fields.

    Only client master information is touched. Creator id/name, registration
    date, source team, BD ownership, project ownership, Management assignment,
    ``is_active`` and every project/financial row are deliberately never
    rewritten. Fields the caller did not send (for example ``primary_phone``)
    keep their current value instead of being cleared by a schema default.
    """
    provided = payload.model_fields_set
    changes: dict[str, dict] = {}

    new_code = payload.client_code
    if new_code != client.client_code:
        if client_ids_with_dependencies(db, [client.id]):
            raise HTTPException(status_code=409, detail=CLIENT_CODE_LOCKED_MESSAGE)
        duplicate = db.scalar(select(FinanceClient.id).where(
            func.lower(FinanceClient.client_code) == func.lower(new_code),
            FinanceClient.id != client.id,
        ).limit(1))
        if duplicate is not None:
            raise HTTPException(status_code=409, detail=f"Client Code {new_code} already exists")
        _record_change(changes, "client_code", client.client_code, new_code)
        client.client_code = new_code

    # Only fields the caller actually sent are written. Required schema fields
    # (client_name, contact_person_name) are always present; every optional
    # field - including ones with schema defaults such as country="India" -
    # keeps its stored value when it is absent from the payload.
    client_fields: dict[str, object] = {
        "client_name": payload.client_name,
        "contact_person_name": payload.contact_person_name,
    }
    for name in ("client_email", "address", "country", "gst_number", "primary_phone", "description"):
        if name in provided:
            client_fields[name] = getattr(payload, name)
    if "contact_person_phone" in provided:
        client_fields["contact_person_phone"] = payload.contact_person_phone or "Not provided"
    for name, value in client_fields.items():
        _record_change(changes, name, getattr(client, name), value)
        setattr(client, name, value)

    profile = client.master_profile
    profile_created = profile is None
    if profile_created:
        profile = FinanceClientMasterProfile(
            client_id=client.id, created_by_id=actor.id, updated_by_id=actor.id,
        )
        client.master_profile = profile
        db.add(profile)

    profile_fields: dict[str, object] = {}
    if "organization_email" in provided:
        profile_fields["organization_email"] = payload.organization_email
    if "contact_person_email" in provided:
        profile_fields["contact_person_email"] = payload.contact_person_email
    if "task" in provided:
        profile_fields["task"] = payload.task
    # ``bd_name`` / ``source_person_name`` are creator attribution: they are
    # deliberately never writable here, even when present in the payload.
    if "vendor_code" in provided:
        profile_fields["vendor_code"] = payload.vendor_code
    if "client_type" in provided:
        profile_fields["client_type"] = payload.client_type
    for name, value in profile_fields.items():
        if not profile_created:
            _record_change(changes, name, getattr(profile, name), value)
        setattr(profile, name, value)

    profile.updated_by_id = actor.id
    profile.updated_at = utc_now()
    client.updated_by_id = actor.id
    client.updated_at = utc_now()
    db.flush()
    return changes


def delete_owned_bd_client(db: Session, *, actor: User, client_id: int) -> FinanceClient:
    """Delete a dependency-free personally registered BD client.

    The client row is locked first, dependencies are re-checked inside the same
    transaction, and the exclusively owned Client Master profile is removed
    with the client. Nothing is silently deactivated instead.
    """
    client = owned_bd_client(db, actor=actor, client_id=client_id, lock=True)
    if client_ids_with_dependencies(db, [client.id]):
        raise HTTPException(status_code=409, detail=DEPENDENCY_BLOCKED_MESSAGE)
    profile = client.master_profile
    if profile is not None:
        db.delete(profile)
    db.delete(client)
    db.flush()
    return client
