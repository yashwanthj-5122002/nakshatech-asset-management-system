"""Project Projections & Productivity Reporting — additive, append-only models.

Two new tables only; no existing project, employee, attendance, allocation or
delivery record is changed:

* ``ops_project_projection_versions`` — every manager projection (original and
  revisions) is stored as a new immutable version row. Version 1 is the original
  and is never overwritten or deleted.
* ``ops_working_hour_corrections`` — append-only corrections of recorded working
  hours. The original activity/session rows are never modified; reports use the
  latest correction per record.

Both models are plain SQLAlchemy tables (no relationships into the legacy
models) so they can be created/rolled back independently.
"""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import Boolean, Date, DateTime, Float, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.models.entities import utc_now

PROJECTION_MODE_TOTAL = "total"
PROJECTION_MODE_ROLE_WISE = "role_wise"

CORRECTION_SOURCE_ITEM = "item_activity"
CORRECTION_SOURCE_SESSION = "work_session"


class ProjectProjection(Base):
    """One immutable projection version for one project (append-only)."""

    __tablename__ = "ops_project_projection_versions"
    __table_args__ = (
        UniqueConstraint("project_id", "version", name="uq_ops_project_projection_version"),
        Index("ix_ops_project_projection_project_version", "project_id", "version"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column(
        ForeignKey("finance_projects.id", ondelete="CASCADE"), index=True
    )
    version: Mapped[int] = mapped_column(Integer, default=1)
    is_original: Mapped[bool] = mapped_column(Boolean, default=False)

    estimation_mode: Mapped[str] = mapped_column(String(20))
    # Total-hours mode value; for role-wise mode this is production+qc+qa.
    estimated_total_hours: Mapped[float] = mapped_column(Float)
    production_hours: Mapped[float | None] = mapped_column(Float, nullable=True)
    qc_hours: Mapped[float | None] = mapped_column(Float, nullable=True)
    qa_hours: Mapped[float | None] = mapped_column(Float, nullable=True)

    # Manager-entered available working hours per employee per day.
    daily_working_hours: Mapped[float] = mapped_column(Float)

    # JSON snapshot of the selected team capacity used for the forecast.
    team_capacity_json: Mapped[str | None] = mapped_column(Text, nullable=True)

    expected_completion_date: Mapped[date | None] = mapped_column(Date, nullable=True, index=True)
    approximate_working_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    forecast_basis: Mapped[str | None] = mapped_column(String(40), nullable=True)
    forecast_notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Revision linkage: previous values are preserved on the new row.
    previous_estimated_hours: Mapped[float | None] = mapped_column(Float, nullable=True)
    previous_expected_completion_date: Mapped[date | None] = mapped_column(Date, nullable=True)

    revision_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    source: Mapped[str | None] = mapped_column(String(40), nullable=True)  # team_setup | revision_api

    created_by_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, index=True)
    modified_by_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    modified_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class WorkingHourCorrection(Base):
    """Append-only correction of one recorded work-session duration."""

    __tablename__ = "ops_working_hour_corrections"
    __table_args__ = (
        Index("ix_ops_working_hour_corrections_record", "source", "record_id"),
        Index("ix_ops_working_hour_corrections_project", "project_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column(
        ForeignKey("finance_projects.id", ondelete="CASCADE"), index=True
    )
    work_package_id: Mapped[int | None] = mapped_column(
        ForeignKey("ops_v701_ortho_work_packages.id", ondelete="SET NULL"), nullable=True, index=True
    )
    work_package_item_id: Mapped[int | None] = mapped_column(
        ForeignKey("work_package_items.id", ondelete="SET NULL"), nullable=True, index=True
    )

    # Which recorded row is being corrected (never modified in place).
    source: Mapped[str] = mapped_column(String(30))  # item_activity | work_session
    record_id: Mapped[int] = mapped_column(Integer, index=True)

    employee_user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), index=True)
    employee_role: Mapped[str] = mapped_column(String(30))  # production | qc | qa | rework | delivery

    original_started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    original_ended_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    original_duration_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)

    corrected_duration_seconds: Mapped[int] = mapped_column(Integer)

    corrected_by_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), index=True)
    corrected_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, index=True)
    remarks: Mapped[str] = mapped_column(Text)
