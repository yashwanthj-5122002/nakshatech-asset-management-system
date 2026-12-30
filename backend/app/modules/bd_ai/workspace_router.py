
"""Interactive BD AI workspace endpoints.

Object-level access rules:

* ``bd_employee`` users see only workspaces they own or that were shared
  with them by the BD Manager.
* The ``bd`` manager reviews every BD workspace (matching the existing
  submission review model) but only BD Employees can submit.
* No endpoint in this module notifies or consults operational department
  PMs; departmental collaboration starts only after the existing manager
  approval through the authorised OPI project workflow.
"""

from __future__ import annotations

import hashlib
import json
import re

from fastapi import (
    APIRouter,
    Depends,
    File,
    HTTPException,
    Query,
    Request,
    UploadFile,
)
from pydantic import ValidationError
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from app.api.dependencies import CurrentAuth, get_current_auth
from app.core.database import get_db
from app.core.departments import department_options, normalize_department_code
from app.core.roles import is_admin_equivalent
from app.models.entities import User, utc_now
from app.modules.bd_ai.extraction import (
    DocumentValidationError,
    extract_document,
    validate_document_bytes,
)
from app.modules.bd_ai.guardrails import (
    BLOCKED_PATTERNS,
    MAX_PAYLOAD_BYTES,
    SCOPE_ERROR,
    enforce_bd_ai_rate_limit,
    normalize_text,
)
from app.modules.bd_ai.submission_models import BDAISubmission
from app.modules.bd_ai.submission_router import (
    ResubmissionInput,
    SubmissionInput,
    _employee,
    _manager,
    create_submission,
    resubmit_submission,
)
from app.modules.bd_ai.storage import (
    WorkspaceStorageError,
    delete_workspace_document_object,
    store_workspace_document,
    stream_workspace_document,
)
from app.modules.bd_ai.workspace_models import (
    BDAIDocument,
    BDAIDocumentExtraction,
    BDAIMessage,
    BDAIRecommendationVersion,
    BDAIWorkspace,
    BDAIWorkspaceParticipant,
    DepartmentCapability,
)
from app.modules.bd_ai.workspace_schemas import (
    CAPABILITY_LIST_FIELDS,
    BDAIWorkspaceAnalysis,
    ChatRequest,
    ConversationCreate,
    DepartmentCapabilityInput,
    RecommendationUpdateRequest,
    WorkspaceAnalyseRequest,
    WorkspaceCreate,
    WorkspaceMessageRequest,
    WorkspaceShareRequest,
    WorkspaceSubmitRequest,
    WorkspaceUpdate,
)
from app.modules.bd_ai.workspace_service import (
    build_prompt_data,
    department_catalog,
    generate_workspace_analysis,
    resolve_department_code,
    sanitize_analysis,
    to_submission_analysis,
    to_submission_context,
)
from app.modules.employee_portal.service import record_audit
from app.modules.notifications.service import create_global_notification


router = APIRouter(tags=["BD AI Workspaces"])


# --------------------------------------------------
# Authorization
# --------------------------------------------------

def _authorized_user(
    auth: CurrentAuth = Depends(get_current_auth),
) -> User:
    user = auth.user

    if (
        not user.is_active
        or user.account_status != "active"
        or auth.effective_role != str(user.role or "").strip().lower()
        or user.role not in {"bd", "bd_employee"}
    ):
        raise HTTPException(
            403,
            "BD AI workspace access denied",
        )

    return user


def _admin_user(
    auth: CurrentAuth = Depends(get_current_auth),
) -> User:
    user = auth.user

    if (
        not user.is_active
        or user.account_status != "active"
        or auth.effective_role != str(user.role or "").strip().lower()
        or not is_admin_equivalent(auth.effective_role)
    ):
        raise HTTPException(403, "Administration access required")

    return user


def _workspace(
    db: Session,
    workspace_id: int,
    user: User,
    *,
    write: bool = False,
) -> BDAIWorkspace:
    """Load a workspace with object-level access enforcement."""

    workspace = db.get(BDAIWorkspace, workspace_id)

    if workspace is None:
        raise HTTPException(404, "Workspace not found")

    if user.role == "bd":
        return workspace

    if user.role == "bd_employee":
        if workspace.owner_user_id == user.id:
            return workspace

        participant = db.scalar(
            select(BDAIWorkspaceParticipant.id).where(
                BDAIWorkspaceParticipant.workspace_id == workspace.id,
                BDAIWorkspaceParticipant.user_id == user.id,
            )
        )

        if participant is not None:
            return workspace

    # Unknown/foreign workspaces are indistinguishable from missing ones.
    raise HTTPException(404, "Workspace not found")


def _owner_only(
    db: Session,
    workspace_id: int,
    user: User,
) -> BDAIWorkspace:
    workspace = _workspace(db, workspace_id, user, write=True)

    if workspace.owner_user_id != user.id:
        raise HTTPException(
            403,
            "Only the workspace owner can perform this action",
        )

    return workspace


def _validate_links(
    db: Session,
    user: User,
    *,
    client_id: int | None,
    project_id: int | None,
) -> None:
    """Apply the existing BD client / project ownership restrictions.

    BD Employees may only link their own BD clients and projects (the
    same rules as the BD Employee direct client workflow). The BD Manager
    may link any existing record, as before.
    """

    from app.modules.finance.models import FinanceClient, FinanceProject

    if user.role == "bd_employee":
        from app.modules.bd_employee.direct_router import (
            _owned_client,
            _owned_project,
        )

        if client_id is not None:
            _owned_client(db, user, client_id)
        if project_id is not None:
            _owned_project(db, user, project_id)
        return

    if client_id is not None and db.get(FinanceClient, client_id) is None:
        raise HTTPException(404, "Client not found")

    if project_id is not None and db.get(FinanceProject, project_id) is None:
        raise HTTPException(404, "Project not found")


def _validate_text(values: list[str], *, size_context: dict) -> None:
    """Apply the existing BD AI scope guardrails to workspace input."""

    for value in values:
        normalized = normalize_text(value)
        for pattern in BLOCKED_PATTERNS:
            if re.search(pattern, normalized):
                raise HTTPException(422, SCOPE_ERROR)

    payload_size = len(
        json.dumps(size_context, ensure_ascii=False).encode("utf-8")
    )

    if payload_size > MAX_PAYLOAD_BYTES:
        raise HTTPException(413, "BD AI request is too large.")


def _sender_type(user: User) -> str:
    return "manager" if user.role == "bd" else "employee"


def _message_ref(message: BDAIMessage, sender_name: str = "") -> dict:
    return {
        "id": message.id,
        "workspace_id": message.workspace_id,
        "sender_type": message.sender_type,
        "sender_name": sender_name,
        "kind": message.kind,
        "content": message.content,
        "recommendation_version_id": message.recommendation_version_id,
        "created_at": message.created_at,
    }


def _document_ref(
    document: BDAIDocument,
    extraction: BDAIDocumentExtraction | None = None,
) -> dict:
    return {
        "id": document.id,
        "workspace_id": document.workspace_id,
        "filename": document.filename,
        "mime_type": document.mime_type,
        "file_size": document.file_size,
        "status": document.status,
        "error": document.error,
        "created_at": document.created_at,
        "extraction": (
            {
                "status": extraction.status,
                "char_count": extraction.char_count,
                "structure": extraction.structure,
                "warnings": extraction.warnings,
                "error": extraction.error,
                "extracted_at": extraction.extracted_at,
            }
            if extraction is not None
            else None
        ),
    }


def _version_ref(version: BDAIRecommendationVersion, author: str = "") -> dict:
    return {
        "id": version.id,
        "version_number": version.version_number,
        "source": version.source,
        "remarks": version.remarks,
        "created_by": author,
        "created_by_id": version.created_by_id,
        "created_at": version.created_at,
    }


def _audit(
    db: Session,
    request: Request,
    user: User,
    *,
    action: str,
    workspace_id: int,
    result: str = "success",
    details: dict | None = None,
) -> None:
    record_audit(
        db,
        request=request,
        user=user,
        event_type="bd_ai_workspace",
        result=result,
        module="bd_ai",
        target_type="workspace",
        target_id=str(workspace_id),
        details={"action": action, **(details or {})},
    )


# --------------------------------------------------
# Department master and capability administration
# --------------------------------------------------

@router.get("/departments")
def list_departments(
    db: Session = Depends(get_db),
    user: User = Depends(_authorized_user),
) -> dict:
    """Active department master with verified capability records."""

    return {"departments": department_catalog(db)}


@router.get("/departments/{department_code}/capability")
def get_department_capability(
    department_code: str,
    db: Session = Depends(get_db),
    user: User = Depends(_admin_user),
) -> dict:
    canonical = resolve_department_code(department_code)

    if canonical is None:
        raise HTTPException(404, "Department not found in the master")

    row = db.scalar(
        select(DepartmentCapability).where(
            DepartmentCapability.department_code == canonical
        )
    )

    label = next(
        (
            option["label"]
            for option in department_options()
            if option["code"] == canonical
        ),
        canonical,
    )

    if row is None:
        return {
            "department_code": canonical,
            "label": label,
            "exists": False,
            "capability": None,
        }

    return {
        "department_code": canonical,
        "label": label,
        "exists": True,
        "capability": {
            **{field: list(getattr(row, field) or []) for field in CAPABILITY_LIST_FIELDS},
            "is_active": row.is_active,
            "updated_at": row.updated_at,
        },
    }


@router.put("/departments/{department_code}/capability")
def upsert_department_capability(
    department_code: str,
    payload: DepartmentCapabilityInput,
    db: Session = Depends(get_db),
    user: User = Depends(_admin_user),
) -> dict:
    canonical = resolve_department_code(department_code)

    if canonical is None:
        raise HTTPException(404, "Department not found in the master")

    cleaned: dict[str, list[str]] = {}

    for field_name in CAPABILITY_LIST_FIELDS:
        values = payload.clean_items(getattr(payload, field_name))

        if field_name == "dependencies":
            unknown = [
                value
                for value in values
                if resolve_department_code(value) is None
            ]
            if unknown:
                raise HTTPException(
                    422,
                    "Unknown department in dependencies: "
                    + ", ".join(unknown[:5]),
                )
            values = [
                resolve_department_code(value) or value
                for value in values
            ]

        cleaned[field_name] = values

    row = db.scalar(
        select(DepartmentCapability).where(
            DepartmentCapability.department_code == canonical
        )
    )

    if row is None:
        row = DepartmentCapability(
            department_code=canonical,
            created_by_id=user.id,
        )
        db.add(row)

    for field_name, values in cleaned.items():
        setattr(row, field_name, values)

    row.is_active = bool(payload.is_active)
    row.updated_by_id = user.id
    row.updated_at = utc_now()

    db.commit()

    return {
        "department_code": canonical,
        "exists": True,
        "capability": {
            **cleaned,
            "is_active": row.is_active,
        },
    }


# --------------------------------------------------
# Workspace lifecycle
# --------------------------------------------------

def _workspace_summary(
    workspace: BDAIWorkspace,
    *,
    owner_name: str = "",
    submission_status: str | None = None,
    message_count: int = 0,
) -> dict:
    return {
        "id": workspace.id,
        "title": workspace.title,
        "client_name": workspace.client_name,
        "project_reference": workspace.project_reference,
        "department_code": workspace.department_code,
        "owner_user_id": workspace.owner_user_id,
        "owner_name": owner_name,
        "project_id": workspace.project_id,
        "client_id": workspace.client_id,
        "current_version": workspace.current_version,
        "submission_id": workspace.submission_id,
        "submission_status": submission_status,
        "message_count": message_count,
        "created_at": workspace.created_at,
        "updated_at": workspace.updated_at,
    }


@router.get("/workspaces")
def list_workspaces(
    search: str = Query(default="", max_length=200),
    limit: int = Query(default=30, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    user: User = Depends(_authorized_user),
) -> dict:
    stmt = select(BDAIWorkspace, User.full_name, BDAISubmission.status)

    if user.role == "bd_employee":
        stmt = stmt.outerjoin(
            BDAIWorkspaceParticipant,
            and_(
                BDAIWorkspaceParticipant.workspace_id
                == BDAIWorkspace.id,
                BDAIWorkspaceParticipant.user_id == user.id,
            ),
        ).where(
            or_(
                BDAIWorkspace.owner_user_id == user.id,
                BDAIWorkspaceParticipant.user_id == user.id,
            )
        )

    stmt = stmt.outerjoin(User, User.id == BDAIWorkspace.owner_user_id)
    stmt = stmt.outerjoin(
        BDAISubmission,
        BDAISubmission.id == BDAIWorkspace.submission_id,
    )

    term = search.strip()
    if term:
        pattern = f"%{term}%"
        stmt = stmt.where(
            or_(
                BDAIWorkspace.title.ilike(pattern),
                BDAIWorkspace.client_name.ilike(pattern),
                BDAIWorkspace.project_reference.ilike(pattern),
            )
        )

    count_stmt = select(func.count()).select_from(
        stmt.order_by(None).subquery()
    )
    total = int(db.scalar(count_stmt) or 0)

    rows = db.execute(
        stmt.order_by(BDAIWorkspace.updated_at.desc())
        .limit(limit)
        .offset(offset)
    ).all()

    items = []
    for workspace, owner_name, submission_status in rows:
        message_count = int(
            db.scalar(
                select(func.count())
                .select_from(BDAIMessage)
                .where(BDAIMessage.workspace_id == workspace.id)
            )
            or 0
        )
        items.append(
            _workspace_summary(
                workspace,
                owner_name=owner_name or "",
                submission_status=submission_status,
                message_count=message_count,
            )
        )

    return {
        "items": items,
        "total": total,
        "offset": offset,
        "has_more": offset + len(items) < total,
    }


@router.post("/workspaces", status_code=201)
def create_workspace(
    payload: WorkspaceCreate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(_authorized_user),
) -> dict:
    if not payload.ai_consent:
        raise HTTPException(
            422,
            "Confirm that this information may be processed by the "
            "AI provider.",
        )

    department_code = None
    if payload.department_code.strip():
        department_code = resolve_department_code(payload.department_code)
        if department_code is None:
            raise HTTPException(
                422,
                "Select a valid technical department.",
            )

    project_id = payload.project_id
    client_id = payload.client_id
    _validate_links(db, user, client_id=client_id, project_id=project_id)

    _validate_text(
        [payload.requirements],
        size_context=payload.model_dump(mode="json"),
    )

    workspace = BDAIWorkspace(
        title=payload.title.strip(),
        client_name=payload.client_name.strip(),
        project_reference=payload.project_reference.strip(),
        department_code=department_code,
        requirements_text=payload.requirements.strip(),
        project_id=project_id,
        client_id=client_id,
        owner_user_id=user.id,
        ai_consent=True,
        current_version=0,
    )
    db.add(workspace)
    db.flush()

    db.add(
        BDAIWorkspaceParticipant(
            workspace_id=workspace.id,
            user_id=user.id,
            role="owner",
        )
    )

    db.add(
        BDAIMessage(
            workspace_id=workspace.id,
            sender_user_id=user.id,
            sender_type=_sender_type(user),
            kind="message",
            content=(
                "Client requirements recorded:\n"
                f"{workspace.requirements_text}"
            ),
        )
    )

    _audit(
        db,
        request,
        user,
        action="create",
        workspace_id=workspace.id,
    )
    db.commit()

    return _workspace_summary(workspace, owner_name=user.full_name)


@router.get("/workspaces/eligible-employees")
def list_eligible_employees(
    db: Session = Depends(get_db),
    user: User = Depends(_manager),
) -> dict:
    """Active BD Employee accounts a manager may share workspaces with."""

    employees = db.scalars(
        select(User)
        .where(
            User.role == "bd_employee",
            User.is_active.is_(True),
            User.account_status == "active",
        )
        .order_by(User.full_name, User.id)
    ).all()

    return {
        "items": [
            {
                "id": employee.id,
                "full_name": employee.full_name,
                "email": employee.email,
                "employee_code": employee.employee_id,
            }
            for employee in employees
        ]
    }


DRAFT_TITLE = "New conversation"


@router.post("/workspaces/conversations", status_code=201)
def create_conversation(
    payload: ConversationCreate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(_authorized_user),
) -> dict:
    """Start a draft conversation without any project details.

    Client, project and requirement details are collected during the
    conversation and only required when a formal brief is submitted.
    AI processing consent is still mandatory.
    """

    if not payload.ai_consent:
        raise HTTPException(
            422,
            "Confirm that this information may be processed by the "
            "AI provider.",
        )

    workspace = BDAIWorkspace(
        title=payload.title.strip() or DRAFT_TITLE,
        client_name="",
        project_reference="",
        department_code=None,
        requirements_text="",
        owner_user_id=user.id,
        ai_consent=True,
        current_version=0,
    )
    db.add(workspace)
    db.flush()

    db.add(
        BDAIWorkspaceParticipant(
            workspace_id=workspace.id,
            user_id=user.id,
            role="owner",
        )
    )

    _audit(
        db,
        request,
        user,
        action="create_conversation",
        workspace_id=workspace.id,
    )
    db.commit()

    return _workspace_summary(workspace, owner_name=user.full_name)


@router.get("/workspaces/link-options")
def link_options(
    db: Session = Depends(get_db),
    user: User = Depends(_authorized_user),
) -> dict:
    """Clients and projects this user may link a conversation to."""

    from app.modules.finance.models import FinanceClient, FinanceProject
    from app.modules.finance.visibility import (
        hidden_client_ids,
        hidden_project_ids,
    )

    limit = 300

    if user.role == "bd_employee":
        from app.modules.bd_employee.direct_router import (
            _own_client_ids,
            _owned_project,
        )

        client_ids = _own_client_ids(db, user)
        clients = db.scalars(
            select(FinanceClient)
            .where(
                FinanceClient.id.in_(client_ids),
                FinanceClient.is_active.is_(True),
            )
            .order_by(FinanceClient.client_name)
            .limit(limit)
        ).all()

        projects = []
        for project in db.scalars(
            select(FinanceProject)
            .where(FinanceProject.client_id.in_(client_ids))
            .order_by(FinanceProject.project_name)
            .limit(limit)
        ).all():
            try:
                _owned_project(db, user, project.id)
            except HTTPException:
                continue
            projects.append(project)
    else:
        hidden_clients = hidden_client_ids(db)
        hidden_projects = hidden_project_ids(db)
        clients = [
            client
            for client in db.scalars(
                select(FinanceClient)
                .where(
                    FinanceClient.source_team == "bd_team",
                    FinanceClient.is_active.is_(True),
                )
                .order_by(FinanceClient.client_name)
                .limit(limit)
            ).all()
            if client.id not in hidden_clients
        ]
        projects = [
            project
            for project in db.scalars(
                select(FinanceProject)
                .where(FinanceProject.project_source_team == "bd_team")
                .order_by(FinanceProject.project_name)
                .limit(limit)
            ).all()
            if project.id not in hidden_projects
        ]

    return {
        "clients": [
            {
                "id": client.id,
                "code": client.client_code,
                "name": client.client_name,
            }
            for client in clients
        ],
        "projects": [
            {
                "id": project.id,
                "code": project.project_code,
                "name": project.project_name,
                "client_id": project.client_id,
                "client_name": project.client_name or "",
            }
            for project in projects
        ],
    }


@router.get("/workspaces/{workspace_id}")
def workspace_detail(
    workspace_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(_authorized_user),
) -> dict:
    workspace = _workspace(db, workspace_id, user)

    owner = db.get(User, workspace.owner_user_id)

    participant_rows = db.execute(
        select(BDAIWorkspaceParticipant, User).join(
            User,
            User.id == BDAIWorkspaceParticipant.user_id,
        ).where(
            BDAIWorkspaceParticipant.workspace_id == workspace.id
        )
    ).all()

    participants = [
        {
            "user_id": member.id,
            "full_name": member.full_name,
            "email": member.email,
            "role": role,
            "shared_by_id": participant.shared_by_id,
            "created_at": participant.created_at,
        }
        for participant, member in participant_rows
        for role in [participant.role]
    ]

    message_rows = db.execute(
        select(BDAIMessage, User.full_name)
        .outerjoin(User, User.id == BDAIMessage.sender_user_id)
        .where(BDAIMessage.workspace_id == workspace.id)
        .order_by(BDAIMessage.id)
    ).all()

    messages = [
        _message_ref(message, name or "")
        for message, name in message_rows
    ]

    document_rows = db.execute(
        select(BDAIDocument, BDAIDocumentExtraction)
        .outerjoin(
            BDAIDocumentExtraction,
            BDAIDocumentExtraction.document_id == BDAIDocument.id,
        )
        .where(BDAIDocument.workspace_id == workspace.id)
        .order_by(BDAIDocument.id)
    ).all()

    documents = [
        _document_ref(document, extraction)
        for document, extraction in document_rows
    ]

    version_rows = db.execute(
        select(BDAIRecommendationVersion, User.full_name)
        .outerjoin(
            User,
            User.id == BDAIRecommendationVersion.created_by_id,
        )
        .where(
            BDAIRecommendationVersion.workspace_id == workspace.id
        )
        .order_by(BDAIRecommendationVersion.version_number)
    ).all()

    versions = [
        _version_ref(version, name or "")
        for version, name in version_rows
    ]

    current_version = next(
        (
            version
            for version, _ in reversed(version_rows)
            if version.version_number == workspace.current_version
        ),
        None,
    )

    original_ai_version = next(
        (
            version
            for version, _ in version_rows
            if version.source == "ai"
        ),
        None,
    )

    submission = None
    if workspace.submission_id is not None:
        row = db.get(BDAISubmission, workspace.submission_id)
        if row is not None:
            submission = {
                "id": row.id,
                "reference": f"BDAI-{row.id:06d}",
                "status": row.status,
                "revision_number": row.current_revision,
                "employee_user_id": row.employee_user_id,
                "manager_user_id": row.manager_user_id,
                "updated_at": row.updated_at,
            }

    return {
        "workspace": _workspace_summary(
            workspace,
            owner_name=owner.full_name if owner else "",
            submission_status=(
                submission["status"] if submission else None
            ),
            message_count=len(messages),
        ),
        "requirements_text": workspace.requirements_text,
        "ai_consent": workspace.ai_consent,
        "participants": participants,
        "messages": messages,
        "documents": documents,
        "versions": versions,
        "current_version": workspace.current_version,
        "current_source": (
            current_version.source if current_version else None
        ),
        "current_analysis": (
            current_version.analysis if current_version else None
        ),
        "original_ai_analysis": (
            original_ai_version.analysis
            if original_ai_version
            else None
        ),
        "submission": submission,
        "can_modify": (
            user.role == "bd_employee"
            and (
                workspace.owner_user_id == user.id
                or any(
                    item["user_id"] == user.id
                    and item["role"] == "participant"
                    for item in participants
                )
            )
        ),
        "is_owner": workspace.owner_user_id == user.id,
    }


@router.patch("/workspaces/{workspace_id}")
def update_workspace(
    workspace_id: int,
    payload: WorkspaceUpdate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(_authorized_user),
) -> dict:
    workspace = _owner_only(db, workspace_id, user)

    data = payload.model_dump(exclude_unset=True)

    if "requirements" in data and data["requirements"] is not None:
        if workspace.submission_id is not None:
            submission = db.get(BDAISubmission, workspace.submission_id)
            if submission is not None and submission.status in {
                "pending_review",
                "approved",
            }:
                raise HTTPException(
                    409,
                    "The submitted brief cannot be changed while it "
                    "is under review or approved.",
                )

    if "department_code" in data:
        raw = (data["department_code"] or "").strip()
        if raw:
            canonical = resolve_department_code(raw)
            if canonical is None:
                raise HTTPException(
                    422,
                    "Select a valid technical department.",
                )
            data["department_code"] = canonical
        else:
            data["department_code"] = None

    _validate_links(
        db,
        user,
        client_id=data.get("client_id"),
        project_id=data.get("project_id"),
    )

    for field_name in (
        "title",
        "client_name",
        "project_reference",
        "requirements",
    ):
        if field_name in data and data[field_name] is not None:
            data[field_name] = data[field_name].strip()

    if "requirements" in data and data["requirements"] is not None:
        if len(data["requirements"]) < 20:
            raise HTTPException(
                422,
                "Provide detailed client requirements.",
            )
        _validate_text(
            [data["requirements"]],
            size_context={"requirements": data["requirements"]},
        )

    # The API field "requirements" is stored in "requirements_text".
    if "requirements" in data:
        data["requirements_text"] = data.pop("requirements")

    for field_name, value in data.items():
        if value is None and field_name in {
            "department_code",
            "project_id",
            "client_id",
        }:
            setattr(workspace, field_name, None)
        elif value is not None:
            setattr(workspace, field_name, value)

    _audit(
        db,
        request,
        user,
        action="update",
        workspace_id=workspace.id,
        details={"fields": sorted(data)},
    )
    db.commit()

    return _workspace_summary(workspace, owner_name=user.full_name)


# --------------------------------------------------
# Conversation
# --------------------------------------------------

@router.post("/workspaces/{workspace_id}/messages")
def post_message(
    workspace_id: int,
    payload: WorkspaceMessageRequest,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(_authorized_user),
) -> dict:
    workspace = _workspace(db, workspace_id, user, write=True)

    _validate_text(
        [payload.content],
        size_context={"content": payload.content},
    )

    message = BDAIMessage(
        workspace_id=workspace.id,
        sender_user_id=user.id,
        sender_type=_sender_type(user),
        kind="remark" if user.role == "bd" else "message",
        content=payload.content.strip(),
    )
    db.add(message)
    db.flush()

    # Notify the other side of the conversation (never department PMs).
    recipient_ids: list[int] = []

    if user.role == "bd":
        participant_rows = db.scalars(
            select(BDAIWorkspaceParticipant.user_id).where(
                BDAIWorkspaceParticipant.workspace_id == workspace.id
            )
        ).all()
        recipient_ids = [
            int(recipient)
            for recipient in participant_rows
            if int(recipient) != user.id
        ]
    else:
        manager_ids = db.scalars(
            select(User.id).where(
                User.role == "bd",
                User.is_active.is_(True),
                User.account_status == "active",
            )
        ).all()
        recipient_ids = [
            int(manager)
            for manager in manager_ids
            if int(manager) != user.id
        ]

    if recipient_ids:
        create_global_notification(
            db,
            event_type="bd_ai.workspace_message",
            category="system",
            title="BD AI Workspace Message",
            message=(
                f"{user.full_name} commented on workspace "
                f"'{workspace.title}'."
            ),
            target_url="/bd-ai",
            recipient_user_ids=recipient_ids,
            dedupe_key=f"bd-ai:ws:{workspace.id}:msg:{message.id}",
            severity="info",
            requires_action=True,
            metadata={"workspace_id": workspace.id},
        )

    workspace.updated_at = utc_now()

    _audit(
        db,
        request,
        user,
        action="message",
        workspace_id=workspace.id,
    )
    db.commit()

    return _message_ref(message, user.full_name)


# --------------------------------------------------
# AI analysis
# --------------------------------------------------

def _latest_version(
    db: Session,
    workspace_id: int,
) -> BDAIRecommendationVersion | None:
    return db.scalar(
        select(BDAIRecommendationVersion)
        .where(
            BDAIRecommendationVersion.workspace_id == workspace_id
        )
        .order_by(BDAIRecommendationVersion.version_number.desc())
        .limit(1)
    )


@router.post("/workspaces/{workspace_id}/analyse")
async def analyse_workspace(
    workspace_id: int,
    payload: WorkspaceAnalyseRequest,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(_authorized_user),
) -> dict:
    workspace = _workspace(db, workspace_id, user, write=True)

    if not workspace.ai_consent:
        raise HTTPException(
            422,
            "AI processing consent is required for this workspace.",
        )

    message = payload.message.strip()

    _validate_text(
        [workspace.requirements_text, message],
        size_context={
            "requirements": workspace.requirements_text,
            "message": message,
        },
    )

    if (
        len((workspace.requirements_text or "").strip()) < 20
        and not message
        and not _has_project_content(db, workspace.id)
    ):
        raise HTTPException(
            422,
            "Provide detailed client requirements.",
        )

    enforce_bd_ai_rate_limit(user)

    catalog = department_catalog(db)

    messages = list(
        db.scalars(
            select(BDAIMessage)
            .where(BDAIMessage.workspace_id == workspace.id)
            .order_by(BDAIMessage.id)
        ).all()
    )

    document_rows = db.execute(
        select(BDAIDocument, BDAIDocumentExtraction)
        .join(
            BDAIDocumentExtraction,
            BDAIDocumentExtraction.document_id == BDAIDocument.id,
        )
        .where(BDAIDocument.workspace_id == workspace.id)
        .order_by(BDAIDocument.id)
    ).all()

    extractions = [
        {
            "filename": document.filename,
            "status": extraction.status,
            "text": extraction.extracted_text or "",
        }
        for document, extraction in document_rows
        if extraction.status in {"processed", "needs_ocr"}
        and (extraction.extracted_text or "").strip()
    ]

    previous_version = _latest_version(db, workspace.id)
    previous_analysis = (
        previous_version.analysis if previous_version else None
    )

    task = (
        "Update the previous analysis using the conversation, any new "
        "message and the uploaded documents. Preserve confirmed facts, "
        "remove resolved clarification questions and keep unanswered "
        "ones."
        if previous_analysis
        else (
            "Generate the initial analysis for this client requirement "
            "with department recommendations from the catalog."
        )
    )

    prompt_data = build_prompt_data(
        workspace=workspace,
        messages=messages,
        extractions=extractions,
        previous_analysis=previous_analysis,
        user_message=message,
        catalog=catalog,
        task=task,
    )

    fingerprint = hashlib.sha256(
        json.dumps(
            {
                "requirements": workspace.requirements_text,
                "message": message,
                "version": workspace.current_version,
            },
            ensure_ascii=False,
            sort_keys=True,
        ).encode("utf-8")
    ).hexdigest()

    try:
        analysis = await generate_workspace_analysis(prompt_data)
    except HTTPException as exc:
        _audit(
            db,
            request,
            user,
            action="analyse",
            workspace_id=workspace.id,
            result="failed",
            details={
                "input_sha256": fingerprint,
                "error_status": exc.status_code,
            },
        )
        db.commit()
        raise

    analysis = sanitize_analysis(analysis, catalog)

    user_message_row = None
    if message:
        user_message_row = BDAIMessage(
            workspace_id=workspace.id,
            sender_user_id=user.id,
            sender_type=_sender_type(user),
            kind="message",
            content=message,
        )
        db.add(user_message_row)

    workspace.current_version += 1

    version = BDAIRecommendationVersion(
        workspace_id=workspace.id,
        version_number=workspace.current_version,
        source="ai",
        analysis=analysis.model_dump(mode="json"),
        parent_version_id=(
            previous_version.id if previous_version else None
        ),
        created_by_id=user.id,
    )
    db.add(version)
    db.flush()

    ai_message = BDAIMessage(
        workspace_id=workspace.id,
        sender_user_id=None,
        sender_type="ai",
        kind="analysis",
        content=(
            analysis.conversation_reply
            or "The analysis has been generated."
        ),
        recommendation_version_id=version.id,
    )
    db.add(ai_message)
    db.flush()

    workspace.updated_at = utc_now()

    _audit(
        db,
        request,
        user,
        action="analyse",
        workspace_id=workspace.id,
        details={
            "input_sha256": fingerprint,
            "version": workspace.current_version,
        },
    )
    db.commit()

    return {
        "analysis": analysis.model_dump(mode="json"),
        "version": workspace.current_version,
        "user_message": (
            _message_ref(user_message_row, user.full_name)
            if user_message_row is not None
            else None
        ),
        "ai_message": _message_ref(ai_message),
    }


# --------------------------------------------------
# Conversational assistant (ChatGPT-style turn)
# --------------------------------------------------

CHAT_TASK = (
    "Reply to new_message_from_bd as a conversational assistant in "
    "conversation_reply, using the whole conversation and the uploaded "
    "documents. If the conversation or documents contain project "
    "information, update the structured analysis fields (starting from "
    "previous_analysis, preserving confirmed facts and removing answered "
    "questions). If there is no project information yet, keep the "
    "structured fields empty or unchanged."
)

DOCUMENT_ONLY_MESSAGE = (
    "(The user attached documents without a message. Analyse the "
    "uploaded documents and summarise what they require.)"
)


def _has_project_content(db: Session, workspace_id: int) -> bool:
    """True when users have written messages or uploaded documents."""

    has_message = db.scalar(
        select(BDAIMessage.id)
        .where(
            BDAIMessage.workspace_id == workspace_id,
            BDAIMessage.sender_type.in_(("employee", "manager")),
        )
        .limit(1)
    )
    if has_message is not None:
        return True

    return db.scalar(
        select(BDAIDocument.id)
        .where(BDAIDocument.workspace_id == workspace_id)
        .limit(1)
    ) is not None


def _comparable(analysis: dict | None) -> dict | None:
    if analysis is None:
        return None
    return {
        key: value
        for key, value in analysis.items()
        if key != "conversation_reply"
    }


def _has_substance(analysis: dict) -> bool:
    return any(
        (value.strip() if isinstance(value, str) else value)
        for value in analysis.values()
        if not isinstance(value, bool)
    )


MIN_TITLE_CHARS = 15


def _title_from(message: str, filenames: list[str]) -> str:
    text = " ".join(message.split())
    # Greetings ("Hello") are not useful titles; wait for real content.
    if len(text) < MIN_TITLE_CHARS:
        text = filenames[0] if filenames else ""
    if not text:
        return DRAFT_TITLE
    return text[:60] + ("…" if len(text) > 60 else "")


@router.post("/workspaces/{workspace_id}/chat")
async def chat_workspace(
    workspace_id: int,
    payload: ChatRequest,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(_authorized_user),
) -> dict:
    workspace = _workspace(db, workspace_id, user, write=True)

    if not workspace.ai_consent:
        raise HTTPException(
            422,
            "AI processing consent is required for this workspace.",
        )

    message = payload.message.strip()

    document_rows = db.execute(
        select(BDAIDocument, BDAIDocumentExtraction)
        .outerjoin(
            BDAIDocumentExtraction,
            BDAIDocumentExtraction.document_id == BDAIDocument.id,
        )
        .where(BDAIDocument.workspace_id == workspace.id)
        .order_by(BDAIDocument.id)
    ).all()

    if not message and not document_rows:
        raise HTTPException(
            422,
            "Type a message or attach a document.",
        )

    _validate_text([message], size_context={"message": message})

    enforce_bd_ai_rate_limit(user)

    catalog = department_catalog(db)

    messages = list(
        db.scalars(
            select(BDAIMessage)
            .where(BDAIMessage.workspace_id == workspace.id)
            .order_by(BDAIMessage.id)
        ).all()
    )

    extractions = [
        {
            "filename": document.filename,
            "status": extraction.status,
            "text": extraction.extracted_text or "",
        }
        for document, extraction in document_rows
        if extraction is not None
        and extraction.status in {"processed", "needs_ocr"}
        and (extraction.extracted_text or "").strip()
    ]

    previous_version = _latest_version(db, workspace.id)
    previous_analysis = (
        previous_version.analysis if previous_version else None
    )

    prompt_data = build_prompt_data(
        workspace=workspace,
        messages=messages,
        extractions=extractions,
        previous_analysis=previous_analysis,
        user_message=message or DOCUMENT_ONLY_MESSAGE,
        catalog=catalog,
        task=CHAT_TASK,
    )

    fingerprint = hashlib.sha256(
        json.dumps(
            {"message": message, "version": workspace.current_version},
            ensure_ascii=False,
            sort_keys=True,
        ).encode("utf-8")
    ).hexdigest()

    try:
        analysis = await generate_workspace_analysis(prompt_data)
    except HTTPException as exc:
        _audit(
            db,
            request,
            user,
            action="chat",
            workspace_id=workspace.id,
            result="failed",
            details={
                "input_sha256": fingerprint,
                "error_status": exc.status_code,
            },
        )
        db.commit()
        raise

    # Judge "is there project content?" on the AI's own output: the
    # sanitizer adds standard notes (e.g. "no department identified")
    # that must not turn a greeting into a recommendation version.
    raw_has_content = _has_substance(
        _comparable(analysis.model_dump(mode="json")) or {}
    )

    analysis = sanitize_analysis(analysis, catalog)

    user_message_row = None
    if message:
        user_message_row = BDAIMessage(
            workspace_id=workspace.id,
            sender_user_id=user.id,
            sender_type=_sender_type(user),
            kind="message",
            content=message,
        )
        db.add(user_message_row)

    if workspace.title == DRAFT_TITLE:
        workspace.title = _title_from(
            message,
            [document.filename for document, _ in document_rows],
        )

    new_analysis = analysis.model_dump(mode="json")
    comparable = _comparable(new_analysis) or {}
    analysis_updated = (
        raw_has_content
        and comparable != _comparable(previous_analysis)
    )

    version = None
    if analysis_updated:
        workspace.current_version += 1
        version = BDAIRecommendationVersion(
            workspace_id=workspace.id,
            version_number=workspace.current_version,
            source="ai",
            analysis=new_analysis,
            parent_version_id=(
                previous_version.id if previous_version else None
            ),
            created_by_id=user.id,
        )
        db.add(version)
        db.flush()

    ai_message = BDAIMessage(
        workspace_id=workspace.id,
        sender_user_id=None,
        sender_type="ai",
        kind="analysis" if version is not None else "message",
        content=(
            analysis.conversation_reply
            or "I have reviewed the information."
        ),
        recommendation_version_id=version.id if version else None,
    )
    db.add(ai_message)
    db.flush()

    workspace.updated_at = utc_now()

    _audit(
        db,
        request,
        user,
        action="chat",
        workspace_id=workspace.id,
        details={
            "input_sha256": fingerprint,
            "analysis_updated": analysis_updated,
            "version": workspace.current_version,
        },
    )
    db.commit()

    return {
        "reply": _message_ref(ai_message),
        "user_message": (
            _message_ref(user_message_row, user.full_name)
            if user_message_row is not None
            else None
        ),
        "analysis_updated": analysis_updated,
        "version": workspace.current_version,
        "title": workspace.title,
    }


# --------------------------------------------------
# Employee recommendation modification
# --------------------------------------------------

def _validate_employee_departments(analysis: BDAIWorkspaceAnalysis) -> None:
    """Reject invented department identifiers submitted by users."""

    candidates = [analysis.primary_department_code]
    candidates.extend(analysis.supporting_department_codes)
    candidates.extend(analysis.execution_sequence)
    candidates.extend(
        item.department_code
        for item in analysis.department_responsibilities
    )
    for item in analysis.interdepartmental_dependencies:
        candidates.extend(item.department_codes)
    candidates.extend(
        item.department_code
        for item in analysis.capability_assessments
        if item.department_code
    )

    unknown: list[str] = []
    for value in candidates:
        value = (value or "").strip()
        if not value:
            continue
        if resolve_department_code(value) is None and value not in unknown:
            unknown.append(value)

    if unknown:
        raise HTTPException(
            422,
            "Unknown department in the recommendation: "
            + ", ".join(unknown[:5]),
        )


@router.post("/workspaces/{workspace_id}/recommendation")
def update_recommendation(
    workspace_id: int,
    payload: RecommendationUpdateRequest,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(_employee),
) -> dict:
    workspace = _workspace(db, workspace_id, user, write=True)

    if workspace.owner_user_id != user.id and not db.scalar(
        select(BDAIWorkspaceParticipant.id).where(
            BDAIWorkspaceParticipant.workspace_id == workspace.id,
            BDAIWorkspaceParticipant.user_id == user.id,
        )
    ):
        raise HTTPException(404, "Workspace not found")

    if payload.expected_version != workspace.current_version:
        raise HTTPException(
            409,
            "The recommendation was changed by another user. "
            "Reload the workspace and try again.",
        )

    _validate_employee_departments(payload.analysis)

    previous_version = _latest_version(db, workspace.id)

    workspace.current_version += 1

    version = BDAIRecommendationVersion(
        workspace_id=workspace.id,
        version_number=workspace.current_version,
        source="employee",
        analysis=payload.analysis.model_dump(mode="json"),
        remarks=payload.remarks.strip() or None,
        parent_version_id=(
            previous_version.id if previous_version else None
        ),
        created_by_id=user.id,
    )
    db.add(version)
    db.flush()

    if payload.remarks.strip():
        db.add(
            BDAIMessage(
                workspace_id=workspace.id,
                sender_user_id=user.id,
                sender_type="employee",
                kind="remark",
                content=(
                    "Recommendation updated: "
                    f"{payload.remarks.strip()}"
                ),
                recommendation_version_id=version.id,
            )
        )

    workspace.updated_at = utc_now()

    _audit(
        db,
        request,
        user,
        action="recommendation_update",
        workspace_id=workspace.id,
        details={
            "version": workspace.current_version,
            "remarks": bool(payload.remarks.strip()),
        },
    )
    db.commit()

    return {
        "version": workspace.current_version,
        "recommendation": _version_ref(version, user.full_name),
        "analysis": version.analysis,
    }


# --------------------------------------------------
# Manager sharing
# --------------------------------------------------

@router.post("/workspaces/{workspace_id}/share")
def share_workspace(
    workspace_id: int,
    payload: WorkspaceShareRequest,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(_manager),
) -> dict:
    workspace = _workspace(db, workspace_id, user, write=True)

    requested_ids = []
    for user_id in payload.user_ids:
        if user_id not in requested_ids:
            requested_ids.append(user_id)

    invalid: list[int] = []
    employees: list[User] = []

    for user_id in requested_ids:
        member = db.get(User, user_id)

        if (
            member is None
            or member.role != "bd_employee"
            or not member.is_active
            or member.account_status != "active"
        ):
            invalid.append(user_id)
            continue

        employees.append(member)

    if invalid:
        raise HTTPException(
            422,
            "Invalid recipient(s): active BD Employee accounts only. "
            f"Rejected ids: {', '.join(str(i) for i in invalid[:10])}",
        )

    shared: list[dict] = []
    newly_shared: list[User] = []

    for employee in employees:
        existing = db.scalar(
            select(BDAIWorkspaceParticipant).where(
                BDAIWorkspaceParticipant.workspace_id == workspace.id,
                BDAIWorkspaceParticipant.user_id == employee.id,
            )
        )

        if existing is not None:
            shared.append(
                {
                    "user_id": employee.id,
                    "full_name": employee.full_name,
                    "already_shared": True,
                }
            )
            continue

        db.add(
            BDAIWorkspaceParticipant(
                workspace_id=workspace.id,
                user_id=employee.id,
                role="participant",
                shared_by_id=user.id,
            )
        )
        newly_shared.append(employee)
        shared.append(
            {
                "user_id": employee.id,
                "full_name": employee.full_name,
                "already_shared": False,
            }
        )

    remarks = payload.remarks.strip()
    clarification = payload.clarification.strip()

    recipients = ", ".join(member.full_name for member in newly_shared)

    parts: list[str] = []

    if newly_shared:
        parts.append(f"Shared with {recipients}.")

    if remarks:
        parts.append(f"Remarks: {remarks}")

    if clarification:
        parts.append(f"Clarification required: {clarification}")

    if parts:
        db.add(
            BDAIMessage(
                workspace_id=workspace.id,
                sender_user_id=user.id,
                sender_type="manager",
                kind="share" if newly_shared else "remark",
                content="\n".join(parts),
            )
        )
        db.flush()

    if newly_shared:
        create_global_notification(
            db,
            event_type="bd_ai.workspace_shared",
            category="system",
            title="BD AI Workspace Shared",
            message=(
                f"{user.full_name} shared the AI analysis for "
                f"'{workspace.title}' with you."
            ),
            target_url="/bd-ai",
            recipient_user_ids=[
                member.id for member in newly_shared
            ],
            dedupe_key=(
                f"bd-ai:ws:{workspace.id}:share:"
                f"{workspace.current_version}:"
                f"{','.join(str(m.id) for m in newly_shared)}"
            ),
            severity="info",
            requires_action=True,
            metadata={"workspace_id": workspace.id},
        )

    if parts:
        workspace.updated_at = utc_now()

    _audit(
        db,
        request,
        user,
        action="share",
        workspace_id=workspace.id,
        details={
            "recipients": requested_ids,
            "new_recipients": [m.id for m in newly_shared],
        },
    )
    db.commit()

    return {
        "shared": shared,
        "participants": [
            {
                "user_id": member.id,
                "full_name": member.full_name,
            }
            for member in newly_shared
        ],
        "remarks": remarks,
        "clarification": clarification,
    }


# --------------------------------------------------
# Documents
# --------------------------------------------------

MAX_UPLOAD_READ_BYTES = 15 * 1024 * 1024 + 1024


@router.post("/workspaces/{workspace_id}/documents", status_code=201)
async def upload_document(
    workspace_id: int,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    user: User = Depends(_authorized_user),
) -> dict:
    workspace = _workspace(db, workspace_id, user, write=True)

    data = await file.read(MAX_UPLOAD_READ_BYTES)
    filename = file.filename or "document"

    try:
        validate_document_bytes(filename, data)
    except DocumentValidationError as exc:
        raise HTTPException(422, exc.message)

    extraction = extract_document(filename, data)

    try:
        storage_key = store_workspace_document(
            workspace.id,
            filename=filename,
            data=data,
            mime_type=extraction.mime_type,
        )
    except WorkspaceStorageError as exc:
        raise HTTPException(503, str(exc))

    document = BDAIDocument(
        workspace_id=workspace.id,
        filename=filename[:255],
        storage_key=storage_key,
        mime_type=extraction.mime_type or None,
        file_size=len(data),
        uploaded_by_id=user.id,
        status=extraction.status,
        error=extraction.error,
    )
    db.add(document)
    db.flush()

    extraction_row = BDAIDocumentExtraction(
        document_id=document.id,
        status=extraction.status,
        extracted_text=extraction.text or None,
        structure=extraction.structure,
        warnings=extraction.warnings,
        char_count=len(extraction.text),
        error=extraction.error,
    )
    db.add(extraction_row)
    db.flush()

    workspace.updated_at = utc_now()

    db.add(
        BDAIMessage(
            workspace_id=workspace.id,
            sender_user_id=user.id,
            sender_type=_sender_type(user),
            kind="message",
            content=f"Uploaded document: {filename}",
        )
    )

    db.commit()

    return _document_ref(document, extraction_row)


@router.get("/workspaces/{workspace_id}/documents/{document_id}")
def document_detail(
    workspace_id: int,
    document_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(_authorized_user),
) -> dict:
    workspace = _workspace(db, workspace_id, user)

    document = db.scalar(
        select(BDAIDocument).where(
            BDAIDocument.id == document_id,
            BDAIDocument.workspace_id == workspace.id,
        )
    )

    if document is None:
        raise HTTPException(404, "Document not found")

    extraction = db.scalar(
        select(BDAIDocumentExtraction).where(
            BDAIDocumentExtraction.document_id == document.id
        )
    )

    reference = _document_ref(document, extraction)

    if extraction is not None:
        reference["extraction"]["text"] = (
            extraction.extracted_text or ""
        )[:50000]

    return reference


@router.get("/workspaces/{workspace_id}/documents/{document_id}/content")
def document_content(
    workspace_id: int,
    document_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(_authorized_user),
):
    from fastapi.responses import StreamingResponse

    workspace = _workspace(db, workspace_id, user)

    document = db.scalar(
        select(BDAIDocument).where(
            BDAIDocument.id == document_id,
            BDAIDocument.workspace_id == workspace.id,
        )
    )

    if document is None:
        raise HTTPException(404, "Document not found")

    try:
        iterator = stream_workspace_document(document.storage_key)
    except FileNotFoundError:
        raise HTTPException(404, "Document content is no longer stored")
    except WorkspaceStorageError as exc:
        raise HTTPException(503, str(exc))

    return StreamingResponse(
        iterator(),
        media_type=document.mime_type or "application/octet-stream",
        headers={
            "Content-Disposition": (
                f'attachment; filename="{document.filename}"'
            ),
        },
    )


@router.delete("/workspaces/{workspace_id}/documents/{document_id}")
def delete_document(
    workspace_id: int,
    document_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(_authorized_user),
) -> dict:
    workspace = _workspace(db, workspace_id, user, write=True)

    document = db.scalar(
        select(BDAIDocument).where(
            BDAIDocument.id == document_id,
            BDAIDocument.workspace_id == workspace.id,
        )
    )

    if document is None:
        raise HTTPException(404, "Document not found")

    if (
        user.role != "bd"
        and document.uploaded_by_id != user.id
        and workspace.owner_user_id != user.id
    ):
        raise HTTPException(
            403,
            "Only the owner or the uploader can remove this document",
        )

    storage_key = document.storage_key

    db.delete(document)
    workspace.updated_at = utc_now()

    _audit(
        db,
        request,
        user,
        action="document_delete",
        workspace_id=workspace.id,
        details={"document_id": document_id},
    )
    db.commit()

    delete_workspace_document_object(storage_key)

    return {"deleted": True, "document_id": document_id}


# --------------------------------------------------
# Submission to the existing manager approval workflow
# --------------------------------------------------

@router.post("/workspaces/{workspace_id}/submit", status_code=201)
def submit_workspace(
    workspace_id: int,
    payload: WorkspaceSubmitRequest,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(_employee),
) -> dict:
    workspace = _workspace(db, workspace_id, user, write=True)

    if workspace.owner_user_id != user.id:
        raise HTTPException(
            403,
            "Only the workspace owner can submit to the BD Manager",
        )

    if not payload.human_verified:
        raise HTTPException(
            422,
            "Human verification is required before submission.",
        )

    version = _latest_version(db, workspace.id)

    if version is None:
        raise HTTPException(
            409,
            "Generate an AI analysis before submitting.",
        )

    analysis = BDAIWorkspaceAnalysis.model_validate(version.analysis)

    if any(
        question.strip()
        for question in analysis.clarification_questions
    ):
        raise HTTPException(
            422,
            "Answer the pending clarification questions before "
            "submitting.",
        )

    if not payload.pending_acknowledged and any(
        item.strip() for item in analysis.missing_information
    ):
        raise HTTPException(
            422,
            "Acknowledge the remaining unconfirmed information.",
        )

    missing_details = [
        label
        for label, value in (
            ("client name", workspace.client_name),
            ("project reference", workspace.project_reference),
        )
        if not (value or "").strip()
    ]
    if len((workspace.requirements_text or "").strip()) < 20:
        missing_details.append("client requirement summary (20+ characters)")

    if missing_details:
        raise HTTPException(
            422,
            "Add the project details before submitting: "
            + ", ".join(missing_details)
            + ".",
        )

    context = to_submission_context(workspace, analysis)

    if not context.department.strip():
        raise HTTPException(
            422,
            "Select a department before submitting.",
        )

    try:
        submission_payload = SubmissionInput(
            context=context,
            analysis=to_submission_analysis(analysis),
            answers=[],
            human_verified=True,
            pending_acknowledged=bool(payload.pending_acknowledged),
            revision_note=payload.revision_note.strip(),
        )
    except ValidationError as exc:
        raise HTTPException(
            422,
            exc.errors()[0].get("msg", "Submission is incomplete."),
        )

    if workspace.submission_id is None:
        result = create_submission(submission_payload, db, user)
        workspace.submission_id = result["id"]
        action = "submitted"
    else:
        submission = db.get(BDAISubmission, workspace.submission_id)

        if submission is None:
            raise HTTPException(
                409,
                "The linked submission no longer exists.",
            )

        if submission.status == "approved":
            raise HTTPException(
                409,
                "This workspace has already been approved.",
            )

        if submission.status == "pending_review":
            raise HTTPException(
                409,
                "This workspace is already awaiting manager review.",
            )

        resubmission_payload = ResubmissionInput(
            **submission_payload.model_dump(),
            expected_revision=submission.current_revision,
        )

        result = resubmit_submission(
            workspace.submission_id,
            resubmission_payload,
            db,
            user,
        )
        action = "resubmitted"

    db.add(
        BDAIMessage(
            workspace_id=workspace.id,
            sender_user_id=user.id,
            sender_type="employee",
            kind="submission",
            content=(
                f"Technical brief {action} to the BD Manager "
                f"({result.get('reference', '')})."
            ),
        )
    )

    workspace.updated_at = utc_now()

    _audit(
        db,
        request,
        user,
        action="submit",
        workspace_id=workspace.id,
        details={
            "submission_id": result.get("id"),
            "workflow_action": action,
        },
    )
    db.commit()

    return {
        **result,
        "workspace": _workspace_summary(
            workspace, owner_name=user.full_name
        ),
        "workflow_action": action,
    }
