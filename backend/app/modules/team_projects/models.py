from datetime import date, datetime
from decimal import Decimal
from sqlalchemy import CheckConstraint, Date, DateTime, ForeignKey, Index, Integer, Numeric, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column
from app.core.database import Base
from app.models.entities import utc_now


class Grant(Base):
    __tablename__ = 'team_module_permissions'
    __table_args__ = (UniqueConstraint('user_id', 'department_code', 'permission'), CheckConstraint("permission IN ('manager','leader','oversight')"))
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey('users.id', ondelete='RESTRICT'), index=True)
    department_code: Mapped[str] = mapped_column(String(80))
    permission: Mapped[str] = mapped_column(String(16))
    granted_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime)


class Project(Base):
    __tablename__ = 'team_projects'
    __table_args__ = (CheckConstraint("(kind='internal' AND existing_project_id IS NULL AND internal_code IS NOT NULL AND name IS NOT NULL) OR (kind='client' AND existing_project_id IS NOT NULL AND internal_code IS NULL AND name IS NULL)"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(12))
    internal_code: Mapped[str | None] = mapped_column(String(80), unique=True)
    name: Mapped[str | None] = mapped_column(String(255))
    existing_project_id: Mapped[int | None] = mapped_column(ForeignKey('finance_projects.id', ondelete='RESTRICT'), unique=True)
    owner_department_code: Mapped[str] = mapped_column(String(80))
    created_by: Mapped[int] = mapped_column(ForeignKey('users.id', ondelete='RESTRICT'))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)


Index("uq_team_internal_name", func.lower(Project.name), unique=True)


class Contribution(Base):
    __tablename__ = 'team_project_departments'
    __table_args__ = (UniqueConstraint('project_id','department_code'), CheckConstraint('progress >= 0 AND progress <= 100'), CheckConstraint('due_date >= start_date'), CheckConstraint("status IN ('active','on_hold','completed','cancelled')"))
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey('team_projects.id', ondelete='RESTRICT'), index=True)
    department_code: Mapped[str] = mapped_column(String(80), index=True)
    scope: Mapped[str] = mapped_column(Text)
    priority: Mapped[str] = mapped_column(String(12), default='medium')
    start_date: Mapped[date] = mapped_column(Date)
    due_date: Mapped[date] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(16), default='active')
    progress: Mapped[Decimal] = mapped_column(Numeric(5,2), default=Decimal(0))
    completed_on: Mapped[date | None] = mapped_column(Date)
    final_summary: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[int] = mapped_column(ForeignKey('users.id', ondelete='RESTRICT'))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    version: Mapped[int] = mapped_column(Integer, default=1)


class Assignment(Base):
    __tablename__ = 'team_project_members'
    __table_args__ = (CheckConstraint('end_date >= start_date'), CheckConstraint('allocation > 0 AND allocation <= 100'), UniqueConstraint('contribution_id','employee_id','start_date'))
    id: Mapped[int] = mapped_column(primary_key=True)
    contribution_id: Mapped[int] = mapped_column(ForeignKey('team_project_departments.id', ondelete='RESTRICT'), index=True)
    employee_id: Mapped[int] = mapped_column(ForeignKey('employee_master.id', ondelete='RESTRICT'), index=True)
    responsibility: Mapped[str] = mapped_column(Text)
    start_date: Mapped[date] = mapped_column(Date)
    end_date: Mapped[date] = mapped_column(Date)
    allocation: Mapped[Decimal] = mapped_column(Numeric(5,2))
    created_by: Mapped[int] = mapped_column(ForeignKey('users.id', ondelete='RESTRICT'))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)


class DailyUpdate(Base):
    __tablename__ = 'team_daily_updates'
    __table_args__ = (UniqueConstraint('contribution_id','work_date','revision'),)
    id: Mapped[int] = mapped_column(primary_key=True)
    contribution_id: Mapped[int] = mapped_column(ForeignKey('team_project_departments.id', ondelete='RESTRICT'), index=True)
    work_date: Mapped[date] = mapped_column(Date, index=True)
    revision: Mapped[int] = mapped_column(Integer)
    work_completed: Mapped[str] = mapped_column(Text)
    blockers: Mapped[str] = mapped_column(Text, default='')
    next_plan: Mapped[str] = mapped_column(Text, default='')
    reason: Mapped[str] = mapped_column(Text, default='')
    submitted_by: Mapped[int] = mapped_column(ForeignKey('users.id', ondelete='RESTRICT'))
    submitted_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)


class Effort(Base):
    __tablename__ = 'team_effort_entries'
    __table_args__ = (UniqueConstraint('contribution_id','employee_id','work_date','revision'), CheckConstraint('minutes >= 0 AND minutes <= 1440'))
    id: Mapped[int] = mapped_column(primary_key=True)
    contribution_id: Mapped[int] = mapped_column(ForeignKey('team_project_departments.id', ondelete='RESTRICT'), index=True)
    employee_id: Mapped[int] = mapped_column(ForeignKey('employee_master.id', ondelete='RESTRICT'), index=True)
    work_date: Mapped[date] = mapped_column(Date, index=True)
    minutes: Mapped[int] = mapped_column(Integer)
    revision: Mapped[int] = mapped_column(Integer)
    description: Mapped[str] = mapped_column(Text)
    reason: Mapped[str] = mapped_column(Text, default='')
    entered_by: Mapped[int] = mapped_column(ForeignKey('users.id', ondelete='RESTRICT'))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)


class Audit(Base):
    __tablename__ = 'team_project_audit_logs'
    id: Mapped[int] = mapped_column(primary_key=True)
    contribution_id: Mapped[int] = mapped_column(ForeignKey('team_project_departments.id', ondelete='RESTRICT'), index=True)
    actor_id: Mapped[int] = mapped_column(ForeignKey('users.id', ondelete='RESTRICT'))
    action: Mapped[str] = mapped_column(String(50))
    details: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)


class InternalTask(Base):
    """Equal-weight internal work tasks; no changes to employee or ERP work tables."""
    __tablename__ = 'team_internal_tasks'
    __table_args__ = (CheckConstraint("status IN ('pending','in_progress','rework','completed','cancelled')"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    contribution_id: Mapped[int] = mapped_column(ForeignKey('team_project_departments.id', ondelete='RESTRICT'), index=True)
    employee_id: Mapped[int] = mapped_column(ForeignKey('employee_master.id', ondelete='RESTRICT'), index=True)
    title: Mapped[str] = mapped_column(String(255))
    due_date: Mapped[date] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(16), default='pending')
    rework_reason: Mapped[str | None] = mapped_column(Text)
    rework_count: Mapped[int] = mapped_column(Integer, default=0)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime)
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_by: Mapped[int] = mapped_column(ForeignKey('users.id', ondelete='RESTRICT'))
    updated_by: Mapped[int] = mapped_column(ForeignKey('users.id', ondelete='RESTRICT'))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)
