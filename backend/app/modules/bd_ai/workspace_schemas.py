
"""Pydantic schemas for the interactive BD AI workspace.

``BDAIWorkspaceAnalysis`` is the structured AI output consumed by the
workspace workflow. The legacy ``BDAIAnalysis`` contract in ``schemas.py``
is untouched and remains the submission payload format.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool


# --------------------------------------------------
# Structured AI analysis
# --------------------------------------------------

class ConfirmedRequirementItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(default="", max_length=4000)
    # "Tender PDF, page 12", "Client email", "" when no source is known.
    source: str = Field(default="", max_length=400)


class DepartmentResponsibilityItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    department_code: str = Field(default="", max_length=60)
    responsibilities: list[str] = Field(default_factory=list)
    required_inputs: list[str] = Field(default_factory=list)
    expected_outputs: list[str] = Field(default_factory=list)


class DepartmentDependencyItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    department_codes: list[str] = Field(default_factory=list)
    description: str = Field(default="", max_length=4000)


CapabilityStatus = Literal[
    "available_internally",
    "partially_available",
    "capability_not_verified",
    "potential_external_requirement",
]


class CapabilityAssessmentItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    requirement: str = Field(default="", max_length=4000)
    department_code: str = Field(default="", max_length=60)
    status: CapabilityStatus = "capability_not_verified"
    explanation: str = Field(default="", max_length=4000)
    outsourcing_category: str = Field(default="", max_length=200)
    verification_required: str = Field(default="", max_length=4000)


class OutsourcingItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    service: str = Field(default="", max_length=4000)
    reason: str = Field(default="", max_length=4000)
    category: str = Field(default="", max_length=200)
    verification_needed: str = Field(default="", max_length=4000)


class DocumentReferenceItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    document: str = Field(default="", max_length=400)
    # "page 12", "Sheet 'BOQ' cell D14", "Section 3.2"
    location: str = Field(default="", max_length=400)
    information: str = Field(default="", max_length=4000)


class BDAIWorkspaceAnalysis(BaseModel):
    """Full structured workspace analysis returned by the AI provider."""

    model_config = ConfigDict(extra="forbid")

    # Natural-language reply to the BD user for the conversation panel.
    conversation_reply: str = Field(default="", max_length=8000)

    project_summary: str = Field(default="", max_length=10000)
    project_objective: str = Field(default="", max_length=10000)
    scope_of_work: str = Field(default="", max_length=10000)

    technical_specifications: list[str] = Field(default_factory=list)
    confirmed_requirements: list[ConfirmedRequirementItem] = (
        Field(default_factory=list)
    )
    missing_information: list[str] = Field(default_factory=list)
    clarification_questions: list[str] = Field(default_factory=list)

    # Department recommendation (validated against the department master).
    primary_department_code: str = Field(default="", max_length=60)
    supporting_department_codes: list[str] = Field(default_factory=list)
    department_responsibilities: list[DepartmentResponsibilityItem] = (
        Field(default_factory=list)
    )
    execution_sequence: list[str] = Field(default_factory=list)
    interdepartmental_dependencies: list[DepartmentDependencyItem] = (
        Field(default_factory=list)
    )
    parallel_activities: list[str] = Field(default_factory=list)

    technical_methodology: list[str] = Field(default_factory=list)
    software_recommendations: list[str] = Field(default_factory=list)
    equipment_recommendations: list[str] = Field(default_factory=list)
    required_input_data: list[str] = Field(default_factory=list)
    expected_deliverables: list[str] = Field(default_factory=list)
    quality_control_requirements: list[str] = Field(default_factory=list)
    acceptance_criteria: list[str] = Field(default_factory=list)
    project_constraints: list[str] = Field(default_factory=list)
    potential_risks: list[str] = Field(default_factory=list)

    capability_assessments: list[CapabilityAssessmentItem] = (
        Field(default_factory=list)
    )
    potential_outsourcing: list[OutsourcingItem] = (
        Field(default_factory=list)
    )

    assumptions: list[str] = Field(default_factory=list)
    document_references: list[DocumentReferenceItem] = (
        Field(default_factory=list)
    )


# --------------------------------------------------
# Workspace request schemas
# --------------------------------------------------

class WorkspaceCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=255)
    client_name: str = Field(min_length=1, max_length=160)
    project_reference: str = Field(min_length=1, max_length=160)
    requirements: str = Field(min_length=20, max_length=10000)
    department_code: str = Field(default="", max_length=60)
    project_id: int | None = None
    client_id: int | None = None
    ai_consent: StrictBool = False


class WorkspaceUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(default=None, min_length=1, max_length=255)
    client_name: str | None = Field(
        default=None, min_length=1, max_length=160
    )
    project_reference: str | None = Field(
        default=None, min_length=1, max_length=160
    )
    requirements: str | None = Field(
        default=None, min_length=20, max_length=10000
    )
    department_code: str | None = Field(
        default=None, max_length=60
    )
    # Link the conversation to an existing client / project later.
    # Ownership is validated on the backend.
    client_id: int | None = None
    project_id: int | None = None


class ConversationCreate(BaseModel):
    """Start a draft conversation: no project details are required."""

    model_config = ConfigDict(extra="forbid")

    title: str = Field(default="", max_length=255)
    ai_consent: StrictBool = False


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # May be empty for a document-only turn.
    message: str = Field(default="", max_length=4000)


class WorkspaceAnalyseRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Optional new information, correction, answer or follow-up question.
    message: str = Field(default="", max_length=4000)


class WorkspaceMessageRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    content: str = Field(min_length=1, max_length=4000)


class RecommendationUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(ge=0)
    analysis: BDAIWorkspaceAnalysis
    remarks: str = Field(default="", max_length=2000)


class WorkspaceShareRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_ids: list[int] = Field(min_length=1, max_length=10)
    remarks: str = Field(default="", max_length=2000)
    # Optional clarification question the employees must answer in the
    # workspace conversation before submitting to the manager.
    clarification: str = Field(default="", max_length=2000)


class WorkspaceSubmitRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    human_verified: StrictBool = False
    pending_acknowledged: StrictBool = False
    revision_note: str = Field(default="", max_length=2000)


# --------------------------------------------------
# Department capability administration
# --------------------------------------------------

CAPABILITY_LIST_FIELDS = (
    "services",
    "technical_expertise",
    "supported_input_data",
    "supported_output_formats",
    "software_capabilities",
    "equipment_capabilities",
    "processing_capabilities",
    "deliverables",
    "technical_limitations",
    "dependencies",
)


class DepartmentCapabilityInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    services: list[str] = Field(default_factory=list, max_length=100)
    technical_expertise: list[str] = Field(
        default_factory=list, max_length=100
    )
    supported_input_data: list[str] = Field(
        default_factory=list, max_length=100
    )
    supported_output_formats: list[str] = Field(
        default_factory=list, max_length=100
    )
    software_capabilities: list[str] = Field(
        default_factory=list, max_length=100
    )
    equipment_capabilities: list[str] = Field(
        default_factory=list, max_length=100
    )
    processing_capabilities: list[str] = Field(
        default_factory=list, max_length=100
    )
    deliverables: list[str] = Field(default_factory=list, max_length=100)
    technical_limitations: list[str] = Field(
        default_factory=list, max_length=100
    )
    dependencies: list[str] = Field(default_factory=list, max_length=100)
    is_active: bool = True

    @staticmethod
    def clean_items(values: list[str]) -> list[str]:
        seen: list[str] = []
        for value in values:
            cleaned = " ".join(str(value).split()).strip()
            if cleaned and cleaned not in seen:
                seen.append(cleaned[:400])
        return seen
