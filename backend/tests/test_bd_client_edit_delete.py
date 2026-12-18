"""Creator-based BD client Edit / Delete coverage for BD Employee and BD Manager.

Ownership is decided on the server from the persisted creator id
(``client.created_by_id == actor.id``) plus ``source_team == "bd_team"`` and
``is_active is True``. These tests drive the real HTTP endpoints with an
overridden auth dependency, so frontend state can never be the thing being
verified:

* the creator may edit and delete their own BD client,
* management-assigned clients, other BD employees' clients and team members'
  clients are rejected with 403 even when the id is known,
* the Client ID / code only changes while the client has zero dependencies and
  duplicate codes are rejected,
* delete is refused with HTTP 409 and the exact dependency message when any
  dependent record exists - the client is never silently deactivated,
* ``can_edit`` / ``can_delete`` / ``can_edit_client_code`` are calculated by
  the server and returned in batched (non N+1) list responses.
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal

from sqlalchemy import event, func, select

from app.core.database import SessionLocal, engine
from app.modules.bd_employee.handoff_models import BdClientHandoff
from app.modules.bd_employee.models import BdEmployeeProspect, BdEmployeeProspectClientLink
from app.modules.finance.advance import ClientAdvanceTransaction
from app.modules.finance.client_access import (
    CLIENT_CODE_LOCKED_MESSAGE,
    DEPENDENCY_BLOCKED_MESSAGE,
    NOT_OWNER_MESSAGE,
    bd_client_permissions,
    client_ids_with_dependencies,
)
from app.modules.finance.models import FinanceClient, FinanceClientMasterProfile, FinanceProject
from app.modules.notifications.models import GlobalNotification
from test_commercial_workflow_alignment_v8_1 import AuthAs, detached, make_user

EMPLOYEE_API = "/api/bd-employee/direct"
MANAGER_API = "/api/operations/workflow/bd"


def registration_payload(code: str, **overrides) -> dict:
    body = {
        "client_code": code,
        "client_name": f"Client {code}",
        "contact_person_name": "Client Contact",
        "contact_person_phone": "9000000001",
        "client_email": "client@example.com",
        "organization_email": "org@example.com",
        "contact_person_email": "contact@example.com",
        "primary_phone": "9000000002",
        "address": "Survey Street 1",
        "country": "India",
        "gst_number": "22AAAAA0000A1Z5",
        "description": "Original brief",
    }
    body.update(overrides)
    return body


def minimal_payload(code: str, **overrides) -> dict:
    """Only the required schema fields plus whatever the caller wants to change."""
    body = {
        "client_code": code,
        "client_name": f"Client {code}",
        "contact_person_name": "Client Contact",
    }
    body.update(overrides)
    return body


def register_client(api, base: str, code: str, **overrides) -> dict:
    response = api.post(f"{base}/clients", json=registration_payload(code, **overrides))
    assert response.status_code == 201, response.text
    return response.json()


def client_flags(rows: list[dict], client_id: int) -> dict:
    for row in rows:
        if row.get("id") == client_id:
            return {
                "can_edit": row.get("can_edit"),
                "can_delete": row.get("can_delete"),
                "can_edit_client_code": row.get("can_edit_client_code"),
            }
    raise AssertionError(f"client {client_id} missing from response")


def add_project_dependency(db, client: FinanceClient, owner, code: str) -> None:
    db.add(FinanceProject(
        project_code=code, project_name="Dependency Project", client_id=client.id,
        client_name=client.client_name, is_active=True, created_by_id=owner.id,
    ))
    db.flush()


def add_handoff_dependency(db, client: FinanceClient, owner) -> None:
    db.add(BdClientHandoff(
        employee_user_id=owner.id, company_name=client.client_name,
        contact_person="Client Contact", status="approved",
        registered_client_id=client.id,
    ))
    db.flush()


def add_prospect_link_dependency(db, client: FinanceClient, owner) -> None:
    prospect = BdEmployeeProspect(
        owner_user_id=owner.id, company_name=client.client_name,
        source="referral", status="new",
    )
    db.add(prospect)
    db.flush()
    db.add(BdEmployeeProspectClientLink(
        prospect_id=prospect.id, client_id=client.id, owner_user_id=owner.id,
    ))
    db.flush()


# --------------------------------------------------------------------------- #
# BD Employee
# --------------------------------------------------------------------------- #
def test_bd_employee_edits_only_their_own_client_and_only_fields_sent():
    with SessionLocal() as db:
        employee = make_user(db, "bd.employee.edit@nakshatech.com", "bd_employee")
        db.commit()
        employee = detached(db, employee)

    with AuthAs(employee) as api:
        created = register_client(api, EMPLOYEE_API, "EMP-EDIT-1")
        client_id = created["id"]

        # Server-calculated flags for the creator.
        dashboard = api.get(f"{EMPLOYEE_API}/dashboard").json()
        assert client_flags(dashboard["clients"], client_id) == {
            "can_edit": True, "can_delete": True, "can_edit_client_code": True,
        }
        listed = api.get(f"{EMPLOYEE_API}/clients/list").json()["items"]
        assert client_flags(listed, client_id) == {
            "can_edit": True, "can_delete": True, "can_edit_client_code": True,
        }

        # Only the fields actually sent are written; primary_phone and
        # description are omitted on purpose and must survive the edit.
        payload = registration_payload(
            "EMP-EDIT-1", client_name="Renamed Client", client_email="renamed@example.com",
            organization_email="org-new@example.com", contact_person_email="contact-new@example.com",
            contact_person_phone="9111111111", address="Renamed Street 2",
            country="Germany", gst_number="29AAAAA0000A1Z5",
        )
        payload.pop("primary_phone")
        payload.pop("description")
        edited = api.put(f"{EMPLOYEE_API}/clients/{client_id}", json=payload)
        assert edited.status_code == 200, edited.text
        body = edited.json()
        assert body["can_edit"] is True and body["can_edit_client_code"] is True
        assert body["client_name"] == "Renamed Client"
        assert body["organization_email"] == "org-new@example.com"
        assert body["contact_person_email"] == "contact-new@example.com"

        # The three emails are independent: a payload that only carries the
        # client email leaves organisation / contact person emails and every
        # other omitted field untouched.
        only_client_email = minimal_payload(
            "EMP-EDIT-1", client_name="Renamed Client", client_email="only-client@example.com",
        )
        second = api.put(f"{EMPLOYEE_API}/clients/{client_id}", json=only_client_email)
        assert second.status_code == 200, second.text
        assert second.json()["client_email"] == "only-client@example.com"
        assert second.json()["organization_email"] == "org-new@example.com"
        assert second.json()["contact_person_email"] == "contact-new@example.com"

    with SessionLocal() as db:
        row = db.get(FinanceClient, client_id)
        assert row.client_name == "Renamed Client"
        assert row.primary_phone == "9000000002"      # untouched, never cleared
        assert row.description == "Original brief"    # untouched, never cleared
        assert row.contact_person_phone == "9111111111"
        assert row.address == "Renamed Street 2"
        assert row.country == "Germany"
        assert row.gst_number == "29AAAAA0000A1Z5"
        # Ownership, source team and registration provenance are immutable.
        assert row.created_by_id == employee.id
        assert row.source_team == "bd_team"
        assert row.is_active is True
        profile = row.master_profile
        assert profile.organization_email == "org-new@example.com"
        assert profile.contact_person_email == "contact-new@example.com"
        assert profile.bd_name == employee.full_name


def test_bd_employee_client_code_change_rules():
    with SessionLocal() as db:
        employee = make_user(db, "bd.employee.code@nakshatech.com", "bd_employee")
        other_code_client = FinanceClient(
            client_code="EMP-DUPLICATE", client_name="Taken Code",
            contact_person_name="Contact", contact_person_phone="9000000000", source_person_name="Not specified", source_team="bd_team", is_active=True,
            created_by_id=employee.id,
        )
        db.add(other_code_client)
        db.commit()
        employee = detached(db, employee)

    with AuthAs(employee) as api:
        created = register_client(api, EMPLOYEE_API, "EMP-CODE-1")
        client_id = created["id"]

        # Free client: the code may be renamed.
        renamed = api.put(f"{EMPLOYEE_API}/clients/{client_id}", json=registration_payload("EMP-CODE-NEW"))
        assert renamed.status_code == 200, renamed.text
        assert renamed.json()["client_code"] == "EMP-CODE-NEW"

        # Duplicate code is rejected with the existing message.
        duplicate = api.put(f"{EMPLOYEE_API}/clients/{client_id}", json=registration_payload("emp-duplicate"))
        assert duplicate.status_code == 409, duplicate.text
        assert duplicate.json()["detail"] == "Client Code EMP-DUPLICATE already exists"

    with SessionLocal() as db:
        client = db.get(FinanceClient, client_id)
        add_project_dependency(db, client, employee, "EMP-CODE-PROJ")
        db.commit()

    with AuthAs(employee) as api:
        dashboard = api.get(f"{EMPLOYEE_API}/dashboard").json()
        assert client_flags(dashboard["clients"], client_id) == {
            "can_edit": True, "can_delete": False, "can_edit_client_code": False,
        }
        locked = api.put(f"{EMPLOYEE_API}/clients/{client_id}", json=registration_payload("EMP-CODE-LOCKED"))
        assert locked.status_code == 409, locked.text
        assert locked.json()["detail"] == CLIENT_CODE_LOCKED_MESSAGE
        # Detail edits stay available for the creator even when the code is locked.
        detail_edit = api.put(f"{EMPLOYEE_API}/clients/{client_id}", json=registration_payload(
            "EMP-CODE-NEW", client_name="Still Editable",
        ))
        assert detail_edit.status_code == 200, detail_edit.text

    with SessionLocal() as db:
        row = db.get(FinanceClient, client_id)
        assert row.client_code == "EMP-CODE-NEW"
        assert row.client_name == "Still Editable"


def test_bd_employee_delete_is_dependency_gated_and_never_deactivates():
    with SessionLocal() as db:
        employee = make_user(db, "bd.employee.delete@nakshatech.com", "bd_employee")
        db.commit()
        employee = detached(db, employee)

    # Clean client: real delete, master profile removed with it.
    with AuthAs(employee) as api:
        clean = register_client(api, EMPLOYEE_API, "EMP-DEL-1")
        response = api.delete(f"{EMPLOYEE_API}/clients/{clean['id']}")
        assert response.status_code == 200, response.text
        assert response.json()["success"] is True
    with SessionLocal() as db:
        assert db.get(FinanceClient, clean["id"]) is None
        assert db.scalar(
            select(func.count()).select_from(FinanceClientMasterProfile).where(
                FinanceClientMasterProfile.client_id == clean["id"])) == 0

    # Every dependency blocks the delete with the exact message.
    for kind in ("project", "handoff", "prospect_link", "advance"):
        with SessionLocal() as db:
            client = FinanceClient(
                client_code=f"EMP-DEP-{kind}", client_name=f"Dependency {kind}",
                contact_person_name="Contact", contact_person_phone="9000000000", source_person_name="Not specified", source_team="bd_team", is_active=True,
                created_by_id=employee.id,
            )
            db.add(client)
            db.flush()
            if kind == "project":
                add_project_dependency(db, client, employee, f"PROJ-{kind}")
            elif kind == "handoff":
                add_handoff_dependency(db, client, employee)
            elif kind == "prospect_link":
                add_prospect_link_dependency(db, client, employee)
            else:
                project = FinanceProject(
                    project_code=f"ADV-{kind}", project_name="Advance Project",
                    client_id=client.id, client_name=client.client_name,
                    is_active=True, created_by_id=employee.id,
                )
                db.add(project)
                db.flush()
                db.add(ClientAdvanceTransaction(
                    project_id=project.id, client_id=client.id, amount=Decimal("10000"),
                    currency="INR", payment_date=date(2026, 1, 1),
                ))
            db.commit()
            client_id = client.id

        with AuthAs(employee) as api:
            blocked = api.delete(f"{EMPLOYEE_API}/clients/{client_id}")
            assert blocked.status_code == 409, blocked.text
            assert blocked.json()["detail"] == DEPENDENCY_BLOCKED_MESSAGE
            dashboard = api.get(f"{EMPLOYEE_API}/dashboard").json()
            assert client_flags(dashboard["clients"], client_id)["can_delete"] is False

        with SessionLocal() as db:
            row = db.get(FinanceClient, client_id)
            # Never silently deactivated and never removed behind our back.
            assert row is not None and row.is_active is True


def test_bd_employee_cannot_mutate_somebody_elses_or_management_client():
    with SessionLocal() as db:
        employee = make_user(db, "bd.employee.owner@nakshatech.com", "bd_employee")
        colleague = make_user(db, "bd.employee.colleague@nakshatech.com", "bd_employee")
        colleague_client = FinanceClient(
            client_code="EMP-OTHER-1", client_name="Colleague Client",
            contact_person_name="Contact", contact_person_phone="9000000000", source_person_name="Not specified", source_team="bd_team", is_active=True,
            created_by_id=colleague.id,
        )
        # Source-team gate: even a client whose creator id matches the caller is
        # immutable when it belongs to the Management source.
        management_client = FinanceClient(
            client_code="EMP-MGMT-1", client_name="Management Sourced Client",
            contact_person_name="Contact", contact_person_phone="9000000000", source_person_name="Not specified", source_team="management", is_active=True,
            created_by_id=employee.id,
        )
        inactive_client = FinanceClient(
            client_code="EMP-OFF-1", client_name="Inactive Client",
            contact_person_name="Contact", contact_person_phone="9000000000", source_person_name="Not specified", source_team="bd_team", is_active=False,
            created_by_id=employee.id,
        )
        db.add_all([colleague_client, management_client, inactive_client])
        db.flush()
        ids = {
            "colleague": colleague_client.id,
            "management": management_client.id,
            "inactive": inactive_client.id,
        }
        flags = bd_client_permissions(db, actor=employee, clients=[
            colleague_client, management_client, inactive_client,
        ])
        for client_id in ids.values():
            assert flags[client_id] == {
                "can_edit": False, "can_delete": False, "can_edit_client_code": False,
            }
        assert client_ids_with_dependencies(db, []) == set()
        db.commit()
        employee, colleague = detached(db, employee), detached(db, colleague)

    with AuthAs(employee) as api:
        payload = registration_payload("EMP-OTHER-1")
        for client_id in ids.values():
            edit = api.put(f"{EMPLOYEE_API}/clients/{client_id}", json=payload)
            assert edit.status_code == 403, edit.text
            assert edit.json()["detail"] == NOT_OWNER_MESSAGE
            remove = api.delete(f"{EMPLOYEE_API}/clients/{client_id}")
            assert remove.status_code == 403, remove.text
            assert remove.json()["detail"] == NOT_OWNER_MESSAGE
        # Unknown ids stay hidden behind 404 rather than leaking existence.
        assert api.put(f"{EMPLOYEE_API}/clients/999999", json=payload).status_code == 404
        assert api.delete(f"{EMPLOYEE_API}/clients/999999").status_code == 404
        # Visibility alone never grants mutation rights either.
        listed = api.get(f"{EMPLOYEE_API}/clients/list").json()["items"]
        assert listed == []

    with SessionLocal() as db:
        for client_id in ids.values():
            assert db.get(FinanceClient, client_id) is not None
        assert db.get(FinanceClient, ids["colleague"]).client_name == "Colleague Client"
        assert db.get(FinanceClient, ids["management"]).client_name == "Management Sourced Client"
        assert db.get(FinanceClient, ids["inactive"]).is_active is False
        assert db.get(FinanceClient, ids["colleague"]).created_by_id == colleague.id


def test_bd_employee_sees_handoff_client_but_cannot_edit_it():
    """Historical approved handoffs stay visible and stay read-only."""
    with SessionLocal() as db:
        manager = make_user(db, "bd.manager.handoff@nakshatech.com", "bd")
        employee = make_user(db, "bd.employee.handoff@nakshatech.com", "bd_employee")
        client = FinanceClient(
            client_code="EMP-HANDOFF-1", client_name="Handoff Client",
            contact_person_name="Contact", contact_person_phone="9000000000", source_person_name="Not specified", source_team="bd_team", is_active=True,
            created_by_id=manager.id,
        )
        db.add(client)
        db.flush()
        add_handoff_dependency(db, client, employee)
        client_id = client.id
        db.commit()
        employee, manager = detached(db, employee), detached(db, manager)

    with AuthAs(employee) as api:
        dashboard = api.get(f"{EMPLOYEE_API}/dashboard").json()
        assert client_flags(dashboard["clients"], client_id) == {
            "can_edit": False, "can_delete": False, "can_edit_client_code": False,
        }
        edit = api.put(f"{EMPLOYEE_API}/clients/{client_id}", json=registration_payload("EMP-HANDOFF-1"))
        assert edit.status_code == 403, edit.text
        assert edit.json()["detail"] == NOT_OWNER_MESSAGE

    with SessionLocal() as db:
        assert db.get(FinanceClient, client_id).created_by_id == manager.id


# --------------------------------------------------------------------------- #
# BD Manager
# --------------------------------------------------------------------------- #
def test_bd_manager_edits_and_deletes_only_their_own_client():
    with SessionLocal() as db:
        manager = make_user(db, "bd.manager.edit@nakshatech.com", "bd")
        db.commit()
        manager = detached(db, manager)

    with AuthAs(manager) as api:
        created = register_client(api, MANAGER_API, "MGR-EDIT-1")
        client_id = created["id"]
        dashboard = api.get(f"{MANAGER_API}/dashboard").json()
        assert client_flags(dashboard["clients"], client_id) == {
            "can_edit": True, "can_delete": True, "can_edit_client_code": True,
        }
        edited = api.put(f"{MANAGER_API}/clients/{client_id}", json=registration_payload(
            "MGR-EDIT-1", client_name="Manager Renamed",
        ))
        assert edited.status_code == 200, edited.text
        assert edited.json()["client_name"] == "Manager Renamed"
        assert edited.json()["can_edit"] is True

        removed = api.delete(f"{MANAGER_API}/clients/{client_id}")
        assert removed.status_code == 200, removed.text
        assert removed.json()["success"] is True

    with SessionLocal() as db:
        assert db.get(FinanceClient, client_id) is None


def test_bd_manager_supervision_of_team_members_grants_no_edit_rights():
    with SessionLocal() as db:
        manager = make_user(db, "bd.manager.team@nakshatech.com", "bd")
        employee = make_user(db, "bd.employee.team@nakshatech.com", "bd_employee")
        client = FinanceClient(
            client_code="MGR-TEAM-1", client_name="Team Member Client",
            contact_person_name="Contact", contact_person_phone="9000000000", source_person_name="Not specified", source_team="bd_team", is_active=True,
            created_by_id=employee.id,
        )
        db.add(client)
        db.flush()
        # Supervision only: the manager sees the row but owns nothing.
        assert bd_client_permissions(db, actor=manager, clients=[client])[client.id] == {
            "can_edit": False, "can_delete": False, "can_edit_client_code": False,
        }
        client_id = client.id
        db.commit()
        manager, employee = detached(db, manager), detached(db, employee)

    with AuthAs(manager) as api:
        dashboard = api.get(f"{MANAGER_API}/dashboard").json()
        # The team member's client is visible and permanently read-only.
        assert client_flags(dashboard["clients"], client_id) == {
            "can_edit": False, "can_delete": False, "can_edit_client_code": False,
        }
        payload = registration_payload("MGR-TEAM-1", client_name="Hijacked")
        edit = api.put(f"{MANAGER_API}/clients/{client_id}", json=payload)
        assert edit.status_code == 403, edit.text
        assert edit.json()["detail"] == NOT_OWNER_MESSAGE
        remove = api.delete(f"{MANAGER_API}/clients/{client_id}")
        assert remove.status_code == 403, remove.text
        assert remove.json()["detail"] == NOT_OWNER_MESSAGE

    with SessionLocal() as db:
        row = db.get(FinanceClient, client_id)
        assert row.client_name == "Team Member Client"
        assert row.created_by_id == employee.id
        assert row.is_active is True


def test_bd_manager_cannot_touch_other_bd_or_management_clients():
    with SessionLocal() as db:
        manager = make_user(db, "bd.manager.foreign@nakshatech.com", "bd")
        other_manager = make_user(db, "bd.manager.other@nakshatech.com", "bd")
        foreign = FinanceClient(
            client_code="MGR-FOREIGN-1", client_name="Foreign Client",
            contact_person_name="Contact", contact_person_phone="9000000000", source_person_name="Not specified", source_team="bd_team", is_active=True,
            created_by_id=other_manager.id,
        )
        management = FinanceClient(
            client_code="MGR-MGMT-1", client_name="Management Client",
            contact_person_name="Contact", contact_person_phone="9000000000", source_person_name="Not specified", source_team="management", is_active=True,
            created_by_id=other_manager.id,
        )
        db.add_all([foreign, management])
        db.flush()
        ids = [foreign.id, management.id]
        db.commit()
        manager = detached(db, manager)

    with AuthAs(manager) as api:
        dashboard = api.get(f"{MANAGER_API}/dashboard").json()
        # Management clients are not part of the BD client register at all.
        assert client_flags(dashboard["clients"], ids[0]) == {
            "can_edit": False, "can_delete": False, "can_edit_client_code": False,
        }
        assert all(row["id"] != ids[1] for row in dashboard["clients"])
        for client_id in ids:
            payload = registration_payload("MGR-FOREIGN-1")
            assert api.put(f"{MANAGER_API}/clients/{client_id}", json=payload).status_code == 403
            assert api.delete(f"{MANAGER_API}/clients/{client_id}").status_code == 403

    with SessionLocal() as db:
        for client_id in ids:
            assert db.get(FinanceClient, client_id) is not None


# --------------------------------------------------------------------------- #
# Cross-cutting: roles, immutability, batching
# --------------------------------------------------------------------------- #
def test_non_bd_roles_cannot_call_the_bd_client_mutations():
    with SessionLocal() as db:
        employee = make_user(db, "bd.employee.roles@nakshatech.com", "bd_employee")
        manager = make_user(db, "bd.manager.roles@nakshatech.com", "bd")
        finance = make_user(db, "finance.roles@nakshatech.com", "finance")
        client = FinanceClient(
            client_code="ROLE-1", client_name="Role Client",
            contact_person_name="Contact", contact_person_phone="9000000000", source_person_name="Not specified", source_team="bd_team", is_active=True,
            created_by_id=employee.id,
        )
        db.add(client)
        db.flush()
        client_id = client.id
        db.commit()
        employee, manager, finance = detached(db, employee), detached(db, manager), detached(db, finance)

    payload = registration_payload("ROLE-1")
    with AuthAs(finance) as api:
        assert api.put(f"{EMPLOYEE_API}/clients/{client_id}", json=payload).status_code == 403
        assert api.delete(f"{EMPLOYEE_API}/clients/{client_id}").status_code == 403
        assert api.put(f"{MANAGER_API}/clients/{client_id}", json=payload).status_code == 403
        assert api.delete(f"{MANAGER_API}/clients/{client_id}").status_code == 403
    # A BD Employee cannot use the BD Manager endpoints and vice versa.
    with AuthAs(employee) as api:
        assert api.put(f"{MANAGER_API}/clients/{client_id}", json=payload).status_code == 403
        assert api.delete(f"{MANAGER_API}/clients/{client_id}").status_code == 403
    with AuthAs(manager) as api:
        assert api.put(f"{EMPLOYEE_API}/clients/{client_id}", json=payload).status_code == 403
        assert api.delete(f"{EMPLOYEE_API}/clients/{client_id}").status_code == 403

    with SessionLocal() as db:
        assert db.get(FinanceClient, client_id).client_name == "Role Client"


def test_edit_and_delete_never_rewrite_history_or_resend_requests():
    with SessionLocal() as db:
        employee = make_user(db, "bd.employee.history@nakshatech.com", "bd_employee")
        db.commit()
        employee = detached(db, employee)

    with AuthAs(employee) as api:
        created = register_client(api, EMPLOYEE_API, "EMP-HIST-1")
        client_id = created["id"]
        with SessionLocal() as db:
            client = db.get(FinanceClient, client_id)
            add_project_dependency(db, client, employee, "HIST-PROJ")
            project_id = db.scalar(select(FinanceProject.id).where(
                FinanceProject.client_id == client_id))
            registered_at = client.created_at
            db.commit()
        notifications_before = None
        with SessionLocal() as db:
            notifications_before = db.scalar(select(func.count(GlobalNotification.id)))

        edited = api.put(f"{EMPLOYEE_API}/clients/{client_id}", json=registration_payload(
            "EMP-HIST-1", client_name="History Safe",
        ))
        assert edited.status_code == 200, edited.text

        # Deleting is refused, so no project, feedback or notification is touched.
        blocked = api.delete(f"{EMPLOYEE_API}/clients/{client_id}")
        assert blocked.status_code == 409
        assert blocked.json()["detail"] == DEPENDENCY_BLOCKED_MESSAGE

    with SessionLocal() as db:
        client = db.get(FinanceClient, client_id)
        project = db.get(FinanceProject, project_id)
        assert client.created_at == registered_at
        assert client.created_by_id == employee.id
        assert client.client_name == "History Safe"
        # Project rows are historical snapshots: never rewritten by a client edit.
        assert project.client_name == "Client EMP-HIST-1"
        assert project.created_by_id == employee.id
        assert db.scalar(select(func.count(GlobalNotification.id))) == notifications_before


def test_permission_flags_are_batched_instead_of_n_plus_one():
    with SessionLocal() as db:
        employee = make_user(db, "bd.employee.batch@nakshatech.com", "bd_employee")
        for index in range(6):
            db.add(FinanceClient(
                client_code=f"BATCH-{index}", client_name=f"Batch Client {index}",
                contact_person_name="Contact", contact_person_phone="9000000000", source_person_name="Not specified", source_team="bd_team", is_active=True,
                created_by_id=employee.id,
            ))
        db.commit()
        employee = detached(db, employee)

    statements: list[str] = []

    def _record(conn, cursor, statement, parameters, context, executemany):  # noqa: ARG001
        statements.append(statement)

    with AuthAs(employee) as api:
        statements.clear()
        event.listen(engine, "before_cursor_execute", _record)
        try:
            listed = api.get(f"{EMPLOYEE_API}/clients/list").json()["items"]
        finally:
            event.remove(engine, "before_cursor_execute", _record)

    assert len(listed) == 6
    assert all(row["can_edit"] is True for row in listed)
    client_reads = [
        statement for statement in statements
        if "finance_clients" in statement and statement.lstrip().upper().startswith("SELECT")
    ]
    # One batched read (plus at most the hidden-id lookup) regardless of how
    # many clients are returned - never one query per client.
    assert len(client_reads) <= 3, client_reads
