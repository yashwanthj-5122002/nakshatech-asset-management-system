
"""Additive BD AI project workspace models.

These tables extend the existing BD AI module without touching the legacy
``bd_ai_submissions`` workflow tables. Every relationship uses RESTRICT or
SET NULL so historical submission rows are never deleted by workspace
lifecycle actions.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.models.entities import utc_now


class BDAIWorkspace(Base):
    """One persistent AI conversation workspace per client requirement."""

    __tablename__ = "bd_ai_workspaces"

    __table_args__ = (
        Index(
            "ix_bd_ai_workspaces_owner_updated",
            "owner_user_id",
            "updated_at",
        ),
        Index(
            "ix_bd_ai_workspaces_submission",
            "submission_id",
        ),
        CheckConstraint(
            "current_version >= 0",
            name="ck_bd_ai_workspace_current_version",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)

    title: Mapped[str] = mapped_column(String(255), nullable=False)

    client_name: Mapped[str] = mapped_column(String(160), nullable=False)

    project_reference: Mapped[str] = mapped_column(
        String(160), nullable=False
    )

    department_code: Mapped[str | None] = mapped_column(
        String(60), nullable=True
    )

    requirements_text: Mapped[str] = mapped_column(Text, nullable=False)

    client_id: Mapped[int | None] = mapped_column(
        ForeignKey("finance_clients.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )

    project_id: Mapped[int | None] = mapped_column(
        ForeignKey("finance_projects.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )

    owner_user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )

    submission_id: Mapped[int | None] = mapped_column(
        ForeignKey("bd_ai_submissions.id", ondelete="SET NULL"),
        nullable=True,
    )

    ai_consent: Mapped[bool] = mapped_column(
        Boolean, default=False, nullable=False
    )

    current_version: Mapped[int] = mapped_column(
        Integer, default=0, nullable=False
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utc_now, nullable=False, index=True
    )

    updated_at: Mapped[datetime] = mapped_column(
        DateTime,
        default=utc_now,
        onupdate=utc_now,
        nullable=False,
        index=True,
    )


class BDAIWorkspaceParticipant(Base):
    """Authorised viewers/editors of one workspace (owner or shared employee)."""

    __tablename__ = "bd_ai_workspace_participants"

    __table_args__ = (
        UniqueConstraint(
            "workspace_id",
            "user_id",
            name="uq_bd_ai_workspace_participant",
        ),
        CheckConstraint(
            "role IN ('owner', 'participant')",
            name="ck_bd_ai_workspace_participant_role",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)

    workspace_id: Mapped[int] = mapped_column(
        ForeignKey("bd_ai_workspaces.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )

    role: Mapped[str] = mapped_column(
        String(16), default="participant", nullable=False
    )

    shared_by_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utc_now, nullable=False
    )


class BDAIRecommendationVersion(Base):
    """Immutable recommendation snapshot. Original AI output is never overwritten."""

    __tablename__ = "bd_ai_recommendation_versions"

    __table_args__ = (
        UniqueConstraint(
            "workspace_id",
            "version_number",
            name="uq_bd_ai_workspace_recommendation_version",
        ),
        CheckConstraint(
            "version_number >= 1",
            name="ck_bd_ai_recommendation_version_number",
        ),
        CheckConstraint(
            "source IN ('ai', 'employee')",
            name="ck_bd_ai_recommendation_source",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)

    workspace_id: Mapped[int] = mapped_column(
        ForeignKey("bd_ai_workspaces.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    version_number: Mapped[int] = mapped_column(
        Integer, nullable=False
    )

    source: Mapped[str] = mapped_column(String(16), nullable=False)

    analysis: Mapped[dict] = mapped_column(JSON, nullable=False)

    remarks: Mapped[str | None] = mapped_column(Text, nullable=True)

    parent_version_id: Mapped[int | None] = mapped_column(
        ForeignKey(
            "bd_ai_recommendation_versions.id",
            ondelete="SET NULL",
        ),
        nullable=True,
    )

    created_by_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utc_now, nullable=False, index=True
    )


class BDAIMessage(Base):
    """Conversation history for one workspace (user, AI and system entries)."""

    __tablename__ = "bd_ai_messages"

    __table_args__ = (
        Index(
            "ix_bd_ai_messages_workspace_order",
            "workspace_id",
            "id",
        ),
        CheckConstraint(
            "sender_type IN ('employee', 'manager', 'ai', 'system')",
            name="ck_bd_ai_message_sender_type",
        ),
        CheckConstraint(
            "kind IN ('message', 'analysis', 'remark', 'share', "
            "'submission', 'decision')",
            name="ck_bd_ai_message_kind",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)

    workspace_id: Mapped[int] = mapped_column(
        ForeignKey("bd_ai_workspaces.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    sender_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )

    sender_type: Mapped[str] = mapped_column(String(16), nullable=False)

    kind: Mapped[str] = mapped_column(
        String(24), default="message", nullable=False
    )

    content: Mapped[str] = mapped_column(Text, nullable=False)

    recommendation_version_id: Mapped[int | None] = mapped_column(
        ForeignKey(
            "bd_ai_recommendation_versions.id",
            ondelete="SET NULL",
        ),
        nullable=True,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utc_now, nullable=False
    )


class BDAIDocument(Base):
    """Uploaded supporting document reference for one workspace."""

    __tablename__ = "bd_ai_documents"

    __table_args__ = (
        CheckConstraint(
            "status IN ('processing', 'processed', 'needs_ocr', 'failed')",
            name="ck_bd_ai_document_status",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)

    workspace_id: Mapped[int] = mapped_column(
        ForeignKey("bd_ai_workspaces.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    filename: Mapped[str] = mapped_column(String(255), nullable=False)

    storage_key: Mapped[str] = mapped_column(
        String(512), unique=True, nullable=False
    )

    mime_type: Mapped[str | None] = mapped_column(
        String(100), nullable=True
    )

    file_size: Mapped[int] = mapped_column(Integer, nullable=False)

    uploaded_by_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )

    status: Mapped[str] = mapped_column(
        String(24), default="processing", nullable=False
    )

    error: Mapped[str | None] = mapped_column(Text, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utc_now, nullable=False
    )

    updated_at: Mapped[datetime] = mapped_column(
        DateTime,
        default=utc_now,
        onupdate=utc_now,
        nullable=False,
    )


class BDAIDocumentExtraction(Base):
    """Extracted text/structure for one uploaded document."""

    __tablename__ = "bd_ai_document_extractions"

    __table_args__ = (
        CheckConstraint(
            "status IN ('processed', 'needs_ocr', 'failed')",
            name="ck_bd_ai_extraction_status",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)

    document_id: Mapped[int] = mapped_column(
        ForeignKey("bd_ai_documents.id", ondelete="CASCADE"),
        unique=True,
        nullable=False,
    )

    status: Mapped[str] = mapped_column(String(24), nullable=False)

    extracted_text: Mapped[str | None] = mapped_column(
        Text, nullable=True
    )

    structure: Mapped[dict | None] = mapped_column(
        JSON, nullable=True
    )

    warnings: Mapped[list | None] = mapped_column(JSON, nullable=True)

    char_count: Mapped[int] = mapped_column(
        Integer, default=0, nullable=False
    )

    error: Mapped[str | None] = mapped_column(Text, nullable=True)

    extracted_at: Mapped[datetime] = mapped_column(
        DateTime, default=utc_now, nullable=False
    )


class DepartmentCapability(Base):
    """Authoritative technical capability record for one department master entry.

    Rows are created only through the authorised administration endpoints.
    Absence of a row means the department's capability is unverified; no
    capability data is seeded or invented by the application.
    """

    __tablename__ = "bd_department_capabilities"

    __table_args__ = (
        UniqueConstraint(
            "department_code",
            name="uq_bd_department_capability_code",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)

    department_code: Mapped[str] = mapped_column(
        String(60), nullable=False
    )

    services: Mapped[list] = mapped_column(
        JSON, default=list, nullable=False
    )
    technical_expertise: Mapped[list] = mapped_column(
        JSON, default=list, nullable=False
    )
    supported_input_data: Mapped[list] = mapped_column(
        JSON, default=list, nullable=False
    )
    supported_output_formats: Mapped[list] = mapped_column(
        JSON, default=list, nullable=False
    )
    software_capabilities: Mapped[list] = mapped_column(
        JSON, default=list, nullable=False
    )
    equipment_capabilities: Mapped[list] = mapped_column(
        JSON, default=list, nullable=False
    )
    processing_capabilities: Mapped[list] = mapped_column(
        JSON, default=list, nullable=False
    )
    deliverables: Mapped[list] = mapped_column(
        JSON, default=list, nullable=False
    )
    technical_limitations: Mapped[list] = mapped_column(
        JSON, default=list, nullable=False
    )
    dependencies: Mapped[list] = mapped_column(
        JSON, default=list, nullable=False
    )

    is_active: Mapped[bool] = mapped_column(
        Boolean, default=True, nullable=False, index=True
    )

    created_by_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )

    updated_by_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utc_now, nullable=False
    )

    updated_at: Mapped[datetime] = mapped_column(
        DateTime,
        default=utc_now,
        onupdate=utc_now,
        nullable=False,
    )
