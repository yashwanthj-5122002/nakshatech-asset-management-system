"""Additive SQLAlchemy models for the Projections module.

New tables only (prefix ``prj_``). No existing table is altered here; the
reversible migration in ``backend/migrations/20261209_projections_module.sql``
uses the same definitions for PostgreSQL deployments.

Revision rule: approved baselines are immutable. Every later change appends a
new ``ProjectForecastVersion`` / ``ProjectionRevision`` row instead of updating
the original values.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.models.entities import utc_now

MONEY = Numeric(18, 2)
PERCENT = Numeric(5, 2)


class BusinessProjection(Base):
    """Upcoming project / business opportunity projection before a work order."""

    __tablename__ = "prj_business_projections"
    __table_args__ = (
        UniqueConstraint("opportunity_code", name="uq_prj_business_projection_code"),
        UniqueConstraint("bd_opportunity_id", name="uq_prj_business_projection_bd_link"),
        UniqueConstraint("linked_project_id", name="uq_prj_business_projection_project_link"),
        Index("ix_prj_business_projection_pipeline", "status", "stage"),
        Index("ix_prj_business_projection_dates", "expected_start_date", "expected_end_date"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    opportunity_code: Mapped[str] = mapped_column(String(40), index=True)
    name: Mapped[str] = mapped_column(String(255), index=True)
    expected_project_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    client_id: Mapped[int | None] = mapped_column(
        ForeignKey("finance_clients.id", ondelete="SET NULL"), nullable=True, index=True
    )
    client_name: Mapped[str | None] = mapped_column(String(255), nullable=True, index=True)
    is_existing_client: Mapped[bool] = mapped_column(Boolean, default=False)
    client_organization: Mapped[str | None] = mapped_column(String(255), nullable=True)
    country: Mapped[str | None] = mapped_column(String(100), nullable=True, index=True)
    project_location: Mapped[str | None] = mapped_column(String(255), nullable=True)
    department_code: Mapped[str | None] = mapped_column(String(30), nullable=True, index=True)
    project_category: Mapped[str | None] = mapped_column(String(120), nullable=True)
    service_type: Mapped[str | None] = mapped_column(String(120), nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    scope_of_work: Mapped[str | None] = mapped_column(Text, nullable=True)
    opportunity_source: Mapped[str | None] = mapped_column(String(120), nullable=True)

    bd_employee_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    bd_manager_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    project_manager_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    # Link to an existing BD opportunity record instead of duplicating its client data.
    bd_opportunity_id: Mapped[int | None] = mapped_column(
        ForeignKey("ops_v701_bd_opportunities.id", ondelete="SET NULL"), nullable=True, index=True
    )

    project_type: Mapped[str] = mapped_column(String(20), default="regular", index=True)
    # Regular projects, free pilots and paid pilots. A pilot never converts
    # automatically: a new regular project is linked through the existing workflow.
    stage: Mapped[str] = mapped_column(String(40), default="new_opportunity", index=True)
    status: Mapped[str] = mapped_column(String(30), default="draft", index=True)

    expected_work_order_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    expected_start_date: Mapped[date | None] = mapped_column(Date, nullable=True, index=True)
    expected_end_date: Mapped[date | None] = mapped_column(Date, nullable=True, index=True)
    expected_delivery_date: Mapped[date | None] = mapped_column(Date, nullable=True, index=True)

    expected_value: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    currency: Mapped[str] = mapped_column(String(8), default="INR")
    origin_role: Mapped[str | None] = mapped_column(String(30), nullable=True)
    fx_rate_to_inr: Mapped[Decimal | None] = mapped_column(Numeric(28, 12), nullable=True)
    fx_updated_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    fx_locked: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    pm_estimation_completed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # Explicit total wins over the component sum to prevent double counting.
    estimated_execution_cost: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    manpower_cost: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    survey_cost: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    equipment_cost: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    software_cost: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    travel_logistics_cost: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    subcontracting_cost: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    other_cost: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)

    winning_probability: Mapped[Decimal | None] = mapped_column(PERCENT, nullable=True)
    probability_overridden: Mapped[bool] = mapped_column(Boolean, default=False)
    probability_updated_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    revision_number: Mapped[int] = mapped_column(Integer, default=1)
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    reviewed_by_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    approved_by_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    approved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)
    review_comments: Mapped[str | None] = mapped_column(Text, nullable=True)

    linked_project_id: Mapped[int | None] = mapped_column(
        ForeignKey("finance_projects.id", ondelete="SET NULL"), nullable=True, index=True
    )
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)

    created_by_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    updated_by_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, onupdate=utc_now, index=True)

    manpower_rows: Mapped[list["ProjectionManpowerRequirement"]] = relationship(
        back_populates="projection", cascade="all, delete-orphan", order_by="ProjectionManpowerRequirement.id"
    )
    milestones: Mapped[list["ProjectionBillingMilestone"]] = relationship(
        back_populates="projection", cascade="all, delete-orphan", order_by="ProjectionBillingMilestone.sequence"
    )


class ProjectionManpowerRequirement(Base):
    __tablename__ = "prj_manpower_requirements"
    __table_args__ = (Index("ix_prj_manpower_projection_department", "projection_id", "department_code"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    projection_id: Mapped[int] = mapped_column(
        ForeignKey("prj_business_projections.id", ondelete="CASCADE"), index=True
    )
    department_code: Mapped[str] = mapped_column(String(30), index=True)
    role_title: Mapped[str | None] = mapped_column(String(120), nullable=True)
    employee_count: Mapped[int] = mapped_column(Integer, default=0)
    required_hours: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    allocation_percent: Mapped[Decimal | None] = mapped_column(PERCENT, nullable=True)
    start_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    end_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    estimated_cost: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    projection: Mapped[BusinessProjection] = relationship(back_populates="manpower_rows")


class ProjectionBillingMilestone(Base):
    """Expected invoice/payment milestone. Never an actual invoice or payment."""

    __tablename__ = "prj_billing_milestones"
    __table_args__ = (Index("ix_prj_milestone_projection_kind", "projection_id", "kind"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    projection_id: Mapped[int] = mapped_column(
        ForeignKey("prj_business_projections.id", ondelete="CASCADE"), index=True
    )
    kind: Mapped[str] = mapped_column(String(20), default="invoice", index=True)
    sequence: Mapped[int] = mapped_column(Integer, default=1)
    label: Mapped[str | None] = mapped_column(String(160), nullable=True)
    expected_amount: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    expected_date: Mapped[date | None] = mapped_column(Date, nullable=True, index=True)
    payment_terms_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    projection: Mapped[BusinessProjection] = relationship(back_populates="milestones")


class ProjectionRevision(Base):
    """Append-only audit trail of projection changes, reviews and status moves."""

    __tablename__ = "prj_projection_revisions"
    __table_args__ = (
        Index("ix_prj_revision_entity", "entity_type", "entity_id", "revision_number"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    entity_type: Mapped[str] = mapped_column(String(20), index=True)  # business | project
    entity_id: Mapped[int] = mapped_column(Integer, index=True)
    revision_number: Mapped[int] = mapped_column(Integer, default=1)
    action: Mapped[str] = mapped_column(String(60), index=True)
    from_status: Mapped[str | None] = mapped_column(String(30), nullable=True)
    to_status: Mapped[str | None] = mapped_column(String(30), nullable=True)
    comments: Mapped[str | None] = mapped_column(Text, nullable=True)
    changes_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    snapshot_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    actor_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    actor_role: Mapped[str | None] = mapped_column(String(30), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, index=True)


class ProjectForecastVersion(Base):
    """Confirmed-project execution projection. Version 1 is the immutable baseline."""

    __tablename__ = "prj_project_forecasts"
    __table_args__ = (
        UniqueConstraint("project_id", "version", name="uq_prj_project_forecast_version"),
        Index("ix_prj_project_forecast_project_version", "project_id", "version"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column(
        ForeignKey("finance_projects.id", ondelete="CASCADE"), index=True
    )
    version: Mapped[int] = mapped_column(Integer, default=1)
    is_baseline: Mapped[bool] = mapped_column(Boolean, default=False)

    planned_duration_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    planned_production_hours: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    planned_qc_hours: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    planned_qa_hours: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    planned_rework_hours: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    planned_delivery_date: Mapped[date | None] = mapped_column(Date, nullable=True, index=True)
    planned_manpower_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    planned_quantity: Mapped[Decimal | None] = mapped_column(Numeric(18, 3), nullable=True)
    planned_execution_cost: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    planned_revenue: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    planned_profit: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    planned_profit_margin: Mapped[Decimal | None] = mapped_column(PERCENT, nullable=True)
    currency: Mapped[str] = mapped_column(String(8), default="INR")

    revision_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, index=True)


class ProjectionConfig(Base):
    """Configurable stage probabilities, risk thresholds and alert settings."""

    __tablename__ = "prj_projection_config"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    key: Mapped[str] = mapped_column(String(80), unique=True, index=True)
    value_json: Mapped[str] = mapped_column(Text)
    updated_by_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)
