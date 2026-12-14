from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from app.core.departments import SUPPORTED_DEPARTMENTS, normalize_department_code
from app.modules.commercial.schemas import ProjectCommercialInput


BDStage = Literal[
    "opportunity",
    "technical_sample",
    "client_review",
    "revision",
    "accepted",
    "finance_handoff",
    "project_linked",
    "production",
    "delivery_ready",
    "delivered",
    "closed",
]
OrthoMemberRole = Literal["project_manager", "team_leader", "production", "qc", "qa"]
ReviewDecision = Literal["approve", "reject"]
WorkAction = Literal["start", "pause", "resume", "complete"]


class WorkflowDepartmentChange(BaseModel):
    performing_department_code: str
    project_manager_id: int = Field(gt=0)
    reason: str = Field(min_length=5, max_length=1000)

    @field_validator("performing_department_code")
    @classmethod
    def validate_department(cls, value: str) -> str:
        normalized = normalize_department_code(value)
        if normalized is None:
            raise ValueError("Select a supported performing department")
        return normalized

    @field_validator("reason")
    @classmethod
    def validate_reason(cls, value: str) -> str:
        value = value.strip()
        if len(value) < 5:
            raise ValueError("Enter a reason of at least five characters")
        return value


class BDOpportunityCreate(BaseModel):
    title: str = Field(min_length=3, max_length=255)
    client_id: int | None = None
    client_name: str | None = Field(default=None, max_length=255)
    requirement: str = Field(min_length=5, max_length=10000)
    service_type: str = Field(default="ortho_lidar", min_length=2, max_length=80)
    priority: Literal["low", "medium", "high", "urgent"] = "medium"
    expected_value: Decimal | None = Field(default=None, ge=0)
    expected_start_date: date | None = None
    expected_delivery_date: date | None = None


class BDStageUpdate(BaseModel):
    stage: BDStage
    comments: str | None = Field(default=None, max_length=5000)
    technical_sample_notes: str | None = Field(default=None, max_length=5000)
    client_feedback: str | None = Field(default=None, max_length=5000)


class BDProjectLink(BaseModel):
    project_id: int | None = None
    project_code: str | None = Field(default=None, max_length=80)
    project_manager_id: int | None = Field(default=None, gt=0)
    comments: str | None = Field(default=None, max_length=5000)

    @field_validator("project_code")
    @classmethod
    def normalize_project_code(cls, value: str | None) -> str | None:
        return value.strip() if value else None


class BDProjectManagerUpdate(BaseModel):
    project_manager_id: int = Field(gt=0)
    comments: str | None = Field(default=None, max_length=5000)


class OrthoProjectActivate(BaseModel):
    project_id: int | None = None
    project_code: str | None = Field(default=None, max_length=80)
    opportunity_id: int | None = None
    total_area: Decimal | None = Field(default=None, ge=0)
    area_unit: str = Field(default="ha", min_length=1, max_length=30)
    scope_text: str | None = Field(default=None, max_length=10000)
    planned_hours: Decimal | None = Field(default=None, ge=0)
    target_value: Decimal | None = Field(default=None, ge=0)


class OrthoMemberUpsert(BaseModel):
    user_id: int | None = None
    employee_name: str | None = Field(default=None, max_length=255)
    employee_email: str | None = Field(default=None, max_length=255)
    member_role: OrthoMemberRole
    is_active: bool = True
    send_email: bool = True

    @field_validator("employee_name", "employee_email")
    @classmethod
    def normalize_identity_text(cls, value: str | None) -> str | None:
        value = (value or "").strip()
        return value or None


class OrthoTeamSetup(BaseModel):
    team_leader_user_id: int = Field(gt=0)
    production_user_id: int = Field(gt=0)
    qc_user_id: int = Field(gt=0)
    qa_user_id: int = Field(gt=0)
    apply_to_unassigned_packages: bool = True


class OrthoWorkPackageCreate(BaseModel):
    package_code: str = Field(min_length=1, max_length=120)
    package_name: str = Field(min_length=1, max_length=255)
    area: Decimal | None = Field(default=None, ge=0)
    area_unit: str = Field(default="ha", min_length=1, max_length=30)
    target_hours: Decimal | None = Field(default=None, ge=0)
    team_leader_user_id: int | None = None
    production_user_id: int | None = None
    qc_user_id: int | None = None
    qa_user_id: int | None = None

    @field_validator("package_code", "package_name", "area_unit")
    @classmethod
    def strip_text(cls, value: str) -> str:
        return value.strip()


class OrthoWorkPackageAssignments(BaseModel):
    team_leader_user_id: int | None = None
    production_user_id: int | None = None
    qc_user_id: int | None = None
    qa_user_id: int | None = None




class OrthoDailyUpdateRequest(BaseModel):
    update_date: date | None = None
    achieved_area: Decimal | None = Field(default=None, ge=0)
    progress_percent: Decimal | None = Field(default=None, ge=0, le=100)
    hours_spent: Decimal | None = Field(default=None, ge=0)
    status: Literal["on_track", "at_risk", "blocked", "completed"] = "on_track"
    blockers: str | None = Field(default=None, max_length=5000)
    remarks: str | None = Field(default=None, max_length=5000)


class OrthoWorkActionRequest(BaseModel):
    action: WorkAction


class OrthoReviewRequest(BaseModel):
    decision: ReviewDecision
    comments: str | None = Field(default=None, max_length=5000)


class OrthoDeliveryRequest(BaseModel):
    remarks: str | None = Field(default=None, max_length=5000)


# V8 authoritative BD -> Finance -> Ortho workflow schemas.
class WorkflowProjectCreate(BaseModel):
    project_type: Literal["regular", "free_pilot", "paid_pilot"] = "regular"
    client_id: int = Field(gt=0)
    project_code: str = Field(min_length=2, max_length=80)
    project_name: str = Field(min_length=2, max_length=255)
    start_date: date
    end_date: date
    scope_text: str = Field(min_length=2, max_length=10000)
    quantity: Decimal | None = Field(default=None, ge=0)
    quantity_unit: str = Field(default="unit", min_length=1, max_length=30)
    priority: Literal["low", "medium", "high", "urgent"] = "medium"
    # Which technical department performs this project. Drives PM role, project-team department
    # matching and dashboard routing across the one shared operational workflow. Defaults to Ortho
    # (the proven template department) for legacy callers that do not yet send it.
    performing_department_code: str = Field(default="ortho", min_length=2, max_length=30)
    commercial_value: Decimal | None = Field(default=None, ge=0)
    currency: str = Field(default="INR", min_length=2, max_length=12)
    po_wo_number: str | None = Field(default=None, max_length=160)
    attachment_references: list[str] = Field(default_factory=list, max_length=20)
    description: str | None = Field(default=None, max_length=5000)
    # Initial Commercial & Billing Details (Revision 1). Saved in the SAME transaction as the project, so a
    # project can never be created while its Revision 1 silently fails. Omitted only by legacy clients.
    commercial: ProjectCommercialInput | None = None

    @field_validator("project_code", mode="before")
    @classmethod
    def normalize_workflow_project_code(cls, value):
        if not isinstance(value, str):
            return value
        value = value.strip().upper()
        allowed = set("ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_/. " )
        if not value or any(char not in allowed for char in value):
            raise ValueError("Project ID may contain letters, numbers, spaces, hyphen, underscore, slash or dot")
        return value

    @field_validator("project_name", "scope_text", "quantity_unit", "currency", "po_wo_number", "description", mode="before")
    @classmethod
    def strip_workflow_project_text(cls, value):
        if isinstance(value, str):
            value = value.strip()
            return value or None
        return value

    @field_validator("performing_department_code", mode="before")
    @classmethod
    def normalize_workflow_performing_department(cls, value):
        code = normalize_department_code(value if isinstance(value, str) else None)
        if code is None:
            raise ValueError(f"Performing Department must be one of: {', '.join(SUPPORTED_DEPARTMENTS)}")
        return code

    @model_validator(mode="after")
    def validate_dates(self):
        if self.end_date < self.start_date:
            raise ValueError("Project end date cannot be earlier than project start date")
        return self

    @field_validator("attachment_references")
    @classmethod
    def normalize_attachment_references(cls, value):
        cleaned = [str(item).strip() for item in (value or []) if str(item).strip()]
        if any(len(item) > 1000 for item in cleaned):
            raise ValueError("Each attachment reference must be 1000 characters or fewer")
        return list(dict.fromkeys(cleaned))


class WorkflowFinanceReview(BaseModel):
    decision: Literal["approve", "return"]
    feedback: str | None = Field(default=None, max_length=5000)

    @field_validator("feedback", mode="before")
    @classmethod
    def strip_feedback(cls, value):
        if isinstance(value, str):
            value = value.strip()
            return value or None
        return value

    @model_validator(mode="after")
    def require_return_feedback(self):
        if self.decision == "return" and not self.feedback:
            raise ValueError("Finance feedback is mandatory when returning a project")
        return self


class WorkflowPMAssignment(BaseModel):
    project_manager_id: int = Field(gt=0)


class ProjectProjectionInput(BaseModel):
    """Optional manager projection captured with Save & Notify Team (or a later revision)."""

    estimation_mode: Literal["total", "role_wise"]
    estimated_total_hours: float | None = Field(default=None, gt=0, le=1_000_000)
    production_hours: float | None = Field(default=None, ge=0, le=1_000_000)
    qc_hours: float | None = Field(default=None, ge=0, le=1_000_000)
    qa_hours: float | None = Field(default=None, ge=0, le=1_000_000)
    daily_working_hours: float = Field(gt=0, le=24)
    revision_reason: str | None = Field(default=None, max_length=1000)

    @field_validator("revision_reason", mode="before")
    @classmethod
    def strip_projection_reason(cls, value):
        if isinstance(value, str):
            value = value.strip()
            return value or None
        return value

    @model_validator(mode="after")
    def require_mode_hours(self):
        if self.estimation_mode == "total":
            if not self.estimated_total_hours or self.estimated_total_hours <= 0:
                raise ValueError("Total-hours projection requires estimated total project hours greater than zero")
        else:
            total = (self.production_hours or 0) + (self.qc_hours or 0) + (self.qa_hours or 0)
            if total <= 0:
                raise ValueError("Role-wise projection requires at least one role hours value greater than zero")
        return self


class WorkingHourCorrectionInput(BaseModel):
    """Authorised correction of one recorded working-hour record (append-only)."""

    source: Literal["item_activity", "work_session"]
    record_id: int = Field(gt=0)
    corrected_hours: float = Field(gt=0)
    remarks: str = Field(min_length=3, max_length=1000)

    @field_validator("remarks")
    @classmethod
    def strip_correction_remarks(cls, value: str) -> str:
        cleaned = (value or "").strip()
        if len(cleaned) < 3:
            raise ValueError("Correction remarks are required")
        return cleaned


class WorkflowTeamSetup(BaseModel):
    team_leader_user_id: int = Field(gt=0)
    production_user_ids: list[int] = Field(min_length=1, max_length=500)
    qc_user_ids: list[int] = Field(min_length=1, max_length=500)
    qa_user_ids: list[int] = Field(min_length=1, max_length=500)
    # Optional Project Projections section; team assignment works normally when omitted.
    projection: ProjectProjectionInput | None = None

    @field_validator("production_user_ids", "qc_user_ids", "qa_user_ids")
    @classmethod
    def unique_workflow_team_ids(cls, value):
        return list(dict.fromkeys(value or []))


class WorkflowReworkTeamConfirm(BaseModel):
    """Project Manager confirms the team for an open rework cycle: reuse the current team or adjust it."""

    mode: Literal["reuse", "adjust"]
    team_leader_user_id: int | None = Field(default=None, gt=0)
    production_user_ids: list[int] = Field(default_factory=list, max_length=500)
    qc_user_ids: list[int] = Field(default_factory=list, max_length=500)
    qa_user_ids: list[int] = Field(default_factory=list, max_length=500)
    remarks: str | None = Field(default=None, max_length=2000)

    @field_validator("production_user_ids", "qc_user_ids", "qa_user_ids")
    @classmethod
    def unique_rework_team_ids(cls, value):
        return list(dict.fromkeys(value))


class WorkflowWorkAllocation(BaseModel):
    package_code: str = Field(min_length=1, max_length=120)
    area_name: str = Field(min_length=1, max_length=255)
    quantity: Decimal = Field(gt=0)
    quantity_unit: str = Field(default="unit", min_length=1, max_length=30)
    target_date: date
    instructions: str = Field(min_length=1, max_length=5000)
    production_user_id: int = Field(gt=0)
    qc_user_id: int = Field(gt=0)
    qa_user_id: int = Field(gt=0)

    @field_validator("package_code", "area_name", "quantity_unit", "instructions", mode="before")
    @classmethod
    def strip_work_allocation_text(cls, value):
        return value.strip() if isinstance(value, str) else value


class WorkflowReworkAllocation(BaseModel):
    """Team Lead allocation for a rework cycle: a NEW package linked to its source (original) package.

    Code, Area, unit and the Production / QC / QA assignees are optional. When a source package is selected (or is the
    only original package of a reused team) and a field is omitted, it is carried forward from that package, so a reused
    team never re-types the original work context. Quantity, Target Date and Instructions describe the new work.
    """

    rework_of_package_id: int | None = Field(default=None, gt=0)
    package_code: str | None = Field(default=None, max_length=120)
    area_name: str | None = Field(default=None, max_length=255)
    quantity: Decimal = Field(gt=0)
    quantity_unit: str | None = Field(default=None, max_length=30)
    target_date: date
    instructions: str = Field(min_length=1, max_length=5000)
    production_user_id: int | None = Field(default=None, gt=0)
    qc_user_id: int | None = Field(default=None, gt=0)
    qa_user_id: int | None = Field(default=None, gt=0)
    correction_reason: str | None = Field(default=None, max_length=2000)

    @field_validator("package_code", "area_name", "quantity_unit", "instructions", "correction_reason", mode="before")
    @classmethod
    def strip_rework_allocation_text(cls, value):
        if isinstance(value, str):
            value = value.strip()
            return value or None
        return value


class WorkflowDailyActivity(BaseModel):
    update_date: date | None = None
    work_type: str = Field(default="Production", min_length=1, max_length=255)
    quantity_completed: Decimal = Field(ge=0)
    files_completed: int = Field(default=0, ge=0)
    hours_spent: Decimal | None = Field(default=None, ge=0)
    status: Literal["on_track", "at_risk", "blocked", "completed"] = "on_track"
    blockers: str | None = Field(default=None, max_length=5000)
    remarks: str | None = Field(default=None, max_length=5000)


class WorkflowReviewRequest(BaseModel):
    decision: Literal["approve", "reject"]
    comments: str | None = Field(default=None, max_length=5000)


class WorkflowDeliveryRequest(BaseModel):
    remarks: str | None = Field(default=None, max_length=5000)


# --- V8.1 shared production tracking (additive payloads; existing payloads untouched) -----------
class WorkflowStageUpdate(BaseModel):
    """Generic status update for an optional additional stage (Import / DXF /
    Inspection / Upload). Production / QC / QA / Delivery keep their own payloads."""

    stage: Literal["import", "dxf", "inspection", "upload"]
    status: str = Field(min_length=1, max_length=30)
    remarks: str | None = Field(default=None, max_length=5000)
    dxf_user_id: int | None = Field(default=None, gt=0)


class WorkflowPackageGeneralUpdate(BaseModel):
    """Team Lead / PM edits of non-quantity package context (Lot/Batch, Supply Date, Remarks).

    A field sent as ``null`` is left unchanged; an empty string clears the value.
    """

    lot_batch: str | None = Field(default=None, max_length=120)
    supply_date: date | None = None
    remarks: str | None = Field(default=None, max_length=5000)


class WorkflowOperationalCompletion(BaseModel):
    completion_date: date
    final_delivery_reference: str | None = Field(default=None, max_length=255)
    remarks: str | None = Field(default=None, max_length=5000)


class WorkflowFinanceClosure(BaseModel):
    remarks: str = Field(min_length=2, max_length=5000)


TechnicalDepartmentCode = Literal["ortho", "lidar", "civil", "laser_scanning", "bim", "mobile_mapping"]
ProjectWorkstreamStatus = Literal["planned", "ready", "in_progress", "blocked", "completed"]


class ProjectWorkstreamInput(BaseModel):
    department_code: TechnicalDepartmentCode
    project_manager_user_id: int = Field(gt=0)
    sequence_order: int = Field(default=1, ge=1, le=50)
    notes: str | None = Field(default=None, max_length=5000)


class ProjectWorkstreamConfig(BaseModel):
    workstreams: list[ProjectWorkstreamInput] = Field(min_length=1, max_length=6)

    @field_validator("workstreams")
    @classmethod
    def unique_departments(cls, value):
        codes = [item.department_code for item in value]
        if len(codes) != len(set(codes)):
            raise ValueError("Each technical department can appear only once in a project")
        return value


class ProjectWorkstreamStatusUpdate(BaseModel):
    status: ProjectWorkstreamStatus
    notes: str | None = Field(default=None, max_length=5000)


# --- V8.2 optional FILE / TILE / ITEM tracking (additive payloads; existing payloads untouched) --
class WorkflowItemEntry(BaseModel):
    item_number: str = Field(min_length=1, max_length=120)
    item_name: str | None = Field(default=None, max_length=255)
    sequence_no: int | None = Field(default=None, ge=0)
    planned_quantity: Decimal | None = Field(default=None, ge=0)
    planned_unit: str | None = Field(default=None, max_length=30)
    production_user_id: int | None = Field(default=None, gt=0)
    qc_user_id: int | None = Field(default=None, gt=0)
    qa_user_id: int | None = Field(default=None, gt=0)

    @field_validator("item_number", "item_name", "planned_unit", mode="before")
    @classmethod
    def strip_item_text(cls, value):
        return value.strip() if isinstance(value, str) else value


class WorkflowItemsCreate(BaseModel):
    items: list[WorkflowItemEntry] = Field(min_length=1, max_length=5000)


class WorkflowItemsGenerate(BaseModel):
    prefix: str = Field(default="FILE", min_length=1, max_length=40)
    start: int = Field(default=1, ge=1)
    count: int = Field(default=1, ge=1, le=5000)
    padding: int = Field(default=3, ge=1, le=10)
    extension: str | None = Field(default=None, max_length=16)


class WorkflowItemsAssign(BaseModel):
    item_ids: list[int] = Field(min_length=1, max_length=5000)
    production_user_id: int | None = Field(default=None, gt=0)
    qc_user_id: int | None = Field(default=None, gt=0)
    qa_user_id: int | None = Field(default=None, gt=0)

    @field_validator("item_ids")
    @classmethod
    def unique_item_ids(cls, value):
        return list(dict.fromkeys(value))


class WorkflowItemUpdate(BaseModel):
    """Partial update: a field absent from the payload is left unchanged; an
    explicitly ``null`` assignee clears the assignment (via model_fields_set)."""

    item_number: str | None = Field(default=None, min_length=1, max_length=120)
    item_name: str | None = Field(default=None, max_length=255)
    planned_quantity: Decimal | None = Field(default=None, ge=0)
    planned_unit: str | None = Field(default=None, max_length=30)
    production_user_id: int | None = Field(default=None, gt=0)
    qc_user_id: int | None = Field(default=None, gt=0)
    qa_user_id: int | None = Field(default=None, gt=0)
    is_active: bool | None = None


class WorkflowItemActivityStart(BaseModel):
    stage: Literal["production", "qc", "qa"]


class WorkflowItemActivityStop(BaseModel):
    """End a file stage session.

    ``finalize`` distinguishes "SAVE DAILY PROGRESS" (end this work session only —
    the physical file is NOT finished) from "COMPLETE PRODUCTION" (end the session
    AND finalize the file so QC unlocks). QC/QA always finalize their decision.
    """

    status: str | None = Field(default=None, max_length=40)
    quantity_completed: Decimal | None = Field(default=None, ge=0)
    unit: str | None = Field(default=None, max_length=30)
    files_completed: int | None = Field(default=None, ge=0)
    remarks: str | None = Field(default=None, max_length=5000)
    delay_category: str | None = Field(default=None, max_length=80)
    affected_item_id: int | None = Field(default=None, gt=0)
    delay_reason: str | None = Field(default=None, max_length=255)
    system_malfunction: bool = False
    delay_remarks: str | None = Field(default=None, max_length=5000)
    finalize: bool = True


class WorkflowItemDelivery(BaseModel):
    remarks: str | None = Field(default=None, max_length=5000)
    reference: str | None = Field(default=None, max_length=255)


class WorkflowPackageTimelineUpdate(BaseModel):
    """Team Lead / PM sets the production target + buffer for one area.

    The ORIGINAL ``target_date`` is never modified; ``production_target_date`` is
    a separate additive field and ``buffer_days`` defaults to the global setting.
    """

    production_target_date: date | None = None
    buffer_days: int | None = Field(default=None, ge=0, le=365)


# --- V8.3 Team Lead Excel-driven allocation (additive payloads) ---------------------------------
class WorkflowFileAllocation(BaseModel):
    """Allocate selected files of one area with the three required stage targets."""

    item_ids: list[int] = Field(min_length=1, max_length=5000)
    production_user_id: int = Field(gt=0)
    production_target_date: date
    qc_user_id: int = Field(gt=0)
    qc_target_date: date
    qa_user_id: int = Field(gt=0)
    qa_target_date: date
    supply_date: date | None = None
    note: str | None = Field(default=None, max_length=5000)
    # V8.4: take over an UNSTARTED file owned by another employee (no history). Default
    # off so the normal allocation can never silently steal an assigned file.
    reassign: bool = False

    @field_validator("item_ids")
    @classmethod
    def unique_allocation_item_ids(cls, value):
        return list(dict.fromkeys(value))
