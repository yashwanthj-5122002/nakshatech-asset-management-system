"""Pydantic request models for the Projections module."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

ProjectType = Literal["regular", "free_pilot", "paid_pilot"]
MilestoneKind = Literal["invoice", "payment"]
Scenario = Literal["confirmed", "weighted", "all"]
Horizon = Literal["3m", "6m", "12m", "fy", "custom"]


class ManpowerRequirementInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    department_code: str = Field(min_length=1, max_length=30)
    role_title: str | None = Field(default=None, max_length=120)
    employee_count: int = Field(default=0, ge=0, le=10000)
    required_hours: Decimal | None = Field(default=None, ge=0)
    allocation_percent: Decimal | None = Field(default=None, ge=0, le=100)
    start_date: date | None = None
    end_date: date | None = None
    estimated_cost: Decimal | None = Field(default=None, ge=0)
    notes: str | None = Field(default=None, max_length=2000)

    @model_validator(mode="after")
    def validate_dates(self):
        if self.start_date and self.end_date and self.end_date < self.start_date:
            raise ValueError("Manpower end date cannot be before its start date")
        return self


class MilestoneInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: MilestoneKind = "invoice"
    sequence: int = Field(default=1, ge=1, le=100)
    label: str | None = Field(default=None, max_length=160)
    expected_amount: Decimal | None = Field(default=None, ge=0)
    expected_date: date | None = None
    payment_terms_days: int | None = Field(default=None, ge=0, le=3650)
    notes: str | None = Field(default=None, max_length=2000)


class BusinessProjectionBase(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=2, max_length=255)
    expected_project_name: str | None = Field(default=None, max_length=255)
    client_id: int | None = Field(default=None, ge=1)
    client_name: str | None = Field(default=None, max_length=255)
    is_existing_client: bool = False
    client_organization: str | None = Field(default=None, max_length=255)
    country: str | None = Field(default=None, max_length=100)
    project_location: str | None = Field(default=None, max_length=255)
    department_code: str | None = Field(default=None, max_length=30)
    project_category: str | None = Field(default=None, max_length=120)
    service_type: str | None = Field(default=None, max_length=120)
    description: str | None = Field(default=None, max_length=20000)
    scope_of_work: str | None = Field(default=None, max_length=20000)
    opportunity_source: str | None = Field(default=None, max_length=120)

    bd_employee_id: int | None = Field(default=None, ge=1)
    bd_manager_id: int | None = Field(default=None, ge=1)
    project_manager_id: int | None = Field(default=None, ge=1)
    bd_opportunity_id: int | None = Field(default=None, ge=1)

    project_type: ProjectType = "regular"
    stage: str = "new_opportunity"

    expected_work_order_date: date | None = None
    expected_start_date: date | None = None
    expected_end_date: date | None = None
    expected_delivery_date: date | None = None

    expected_value: Decimal | None = Field(default=None, ge=0)
    currency: str = Field(default="INR", min_length=2, max_length=8)
    estimated_execution_cost: Decimal | None = Field(default=None, ge=0)
    manpower_cost: Decimal | None = Field(default=None, ge=0)
    survey_cost: Decimal | None = Field(default=None, ge=0)
    equipment_cost: Decimal | None = Field(default=None, ge=0)
    software_cost: Decimal | None = Field(default=None, ge=0)
    travel_logistics_cost: Decimal | None = Field(default=None, ge=0)
    subcontracting_cost: Decimal | None = Field(default=None, ge=0)
    other_cost: Decimal | None = Field(default=None, ge=0)

    winning_probability: Decimal | None = Field(default=None, ge=0, le=100)

    manpower: list[ManpowerRequirementInput] = Field(default_factory=list, max_length=200)
    milestones: list[MilestoneInput] = Field(default_factory=list, max_length=200)

    @field_validator("currency")
    @classmethod
    def normalize_currency(cls, value: str) -> str:
        return (value or "INR").strip().upper()

    @field_validator("project_type")
    @classmethod
    def validate_project_type(cls, value: str) -> str:
        if value not in {"regular", "free_pilot", "paid_pilot"}:
            raise ValueError("Unsupported project type")
        return value

    @model_validator(mode="after")
    def validate_schedule(self):
        if self.expected_start_date and self.expected_end_date:
            if self.expected_end_date < self.expected_start_date:
                raise ValueError("Expected end date cannot be before the expected start date")
        if self.expected_start_date and self.expected_delivery_date:
            if self.expected_delivery_date < self.expected_start_date:
                raise ValueError("Expected delivery date cannot be before the expected start date")
        if self.expected_work_order_date and self.expected_end_date:
            if self.expected_work_order_date > self.expected_end_date:
                raise ValueError("Expected work order date cannot be after the expected end date")
        return self


class BusinessProjectionCreate(BusinessProjectionBase):
    stage: str = "new_opportunity"


class BusinessProjectionUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=2, max_length=255)
    expected_project_name: str | None = Field(default=None, max_length=255)
    client_id: int | None = Field(default=None, ge=1)
    client_name: str | None = Field(default=None, max_length=255)
    is_existing_client: bool | None = None
    client_organization: str | None = Field(default=None, max_length=255)
    country: str | None = Field(default=None, max_length=100)
    project_location: str | None = Field(default=None, max_length=255)
    department_code: str | None = Field(default=None, max_length=30)
    project_category: str | None = Field(default=None, max_length=120)
    service_type: str | None = Field(default=None, max_length=120)
    description: str | None = Field(default=None, max_length=20000)
    scope_of_work: str | None = Field(default=None, max_length=20000)
    opportunity_source: str | None = Field(default=None, max_length=120)
    bd_employee_id: int | None = Field(default=None, ge=1)
    bd_manager_id: int | None = Field(default=None, ge=1)
    project_manager_id: int | None = Field(default=None, ge=1)
    bd_opportunity_id: int | None = Field(default=None, ge=1)
    project_type: ProjectType | None = None
    stage: str | None = None
    expected_work_order_date: date | None = None
    expected_start_date: date | None = None
    expected_end_date: date | None = None
    expected_delivery_date: date | None = None
    expected_value: Decimal | None = Field(default=None, ge=0)
    currency: str | None = Field(default=None, min_length=2, max_length=8)
    estimated_execution_cost: Decimal | None = Field(default=None, ge=0)
    manpower_cost: Decimal | None = Field(default=None, ge=0)
    survey_cost: Decimal | None = Field(default=None, ge=0)
    equipment_cost: Decimal | None = Field(default=None, ge=0)
    software_cost: Decimal | None = Field(default=None, ge=0)
    travel_logistics_cost: Decimal | None = Field(default=None, ge=0)
    subcontracting_cost: Decimal | None = Field(default=None, ge=0)
    other_cost: Decimal | None = Field(default=None, ge=0)
    winning_probability: Decimal | None = Field(default=None, ge=0, le=100)
    revision_reason: str | None = Field(default=None, max_length=2000)

    @field_validator("currency")
    @classmethod
    def normalize_currency(cls, value: str | None) -> str | None:
        return (value or "").strip().upper() or None


class WorkflowActionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Literal[
        "submit",
        "start_pm_estimation",
        "pm_estimation_complete",
        "finance_estimation_complete",
        "bd_review_approve",
        "management_approve",
        "request_correction",
        "place_on_hold",
        "mark_lost",
        "mark_cancelled",
    ]
    comments: str | None = Field(default=None, max_length=5000)


class LinkProjectRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project_id: int = Field(ge=1)
    comments: str | None = Field(default=None, max_length=5000)


class ProjectForecastInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    planned_duration_days: int | None = Field(default=None, ge=0, le=100000)
    planned_production_hours: Decimal | None = Field(default=None, ge=0)
    planned_qc_hours: Decimal | None = Field(default=None, ge=0)
    planned_qa_hours: Decimal | None = Field(default=None, ge=0)
    planned_rework_hours: Decimal | None = Field(default=None, ge=0)
    planned_delivery_date: date | None = None
    planned_manpower_count: int | None = Field(default=None, ge=0, le=100000)
    planned_quantity: Decimal | None = Field(default=None, ge=0)
    planned_execution_cost: Decimal | None = Field(default=None, ge=0)
    planned_revenue: Decimal | None = Field(default=None, ge=0)
    currency: str = Field(default="INR", min_length=2, max_length=8)
    revision_reason: str | None = Field(default=None, max_length=2000)

    @field_validator("currency")
    @classmethod
    def normalize_currency(cls, value: str) -> str:
        return (value or "INR").strip().upper()


class ConfigUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    stage_probabilities: dict[str, float] | None = None
    risk_thresholds: dict[str, float] | None = None
    notification_settings: dict[str, bool] | None = None

    @field_validator("stage_probabilities")
    @classmethod
    def validate_probabilities(cls, value: dict[str, float] | None):
        for key, raw in (value or {}).items():
            if not (0 <= float(raw) <= 100):
                raise ValueError(f"Probability for stage '{key}' must be between 0 and 100")
        return value


class DashboardFilters(BaseModel):
    """Query filters shared by the dashboard, aggregates and reports."""

    model_config = ConfigDict(extra="forbid")

    horizon: Horizon = "6m"
    start_date: date | None = None
    end_date: date | None = None
    department_code: str | None = None
    client_id: int | None = None
    project_manager_id: int | None = None
    project_type: str | None = None
    stage: str | None = None
    project_status: str | None = None
    scenario: Scenario = "confirmed"
