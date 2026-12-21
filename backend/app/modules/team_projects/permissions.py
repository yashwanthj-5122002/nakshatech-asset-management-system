import os
from dataclasses import dataclass
from fastapi import Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.api.dependencies import CurrentAuth, get_current_auth
from app.core.database import get_db
from app.core.management_access import MANAGEMENT_ACCOUNTS, HR_ACCOUNTS, SOFTWARE_TEAM_ACCOUNTS
from app.modules.employee_portal.employee_master import authenticated_department_code, employee_master_for_user
from app.core.departments import department_for_pm_role
from .models import Grant

@dataclass
class Access:
    user_id: int
    departments: dict[str, str]
    oversight: bool = False
    bd_monitor: bool = False

    @property
    def all_departments(self):
        return self.oversight or self.bd_monitor

    def can_monitor(self, department):
        return self.bd_monitor or self.can_read(department)

    def can_read(self, department):
        return self.oversight or department in self.departments
    def require_write(self, department, manager=False):
        if self.departments.get(department) not in ({'manager'} if manager else {'manager','leader'}):
            raise HTTPException(403, 'Department permission denied')


def access_for(db: Session, auth: CurrentAuth) -> Access:
    user = auth.user
    if not user.is_active or user.account_status != 'active':
        return Access(user.id, {})
    role, email = user.role, user.email.strip().lower()
    # Never inherit legacy software/admin elevation or a token-claimed role.
    if auth.effective_role != role:
        return Access(user.id, {})
    if role == 'management' and email in {a.email for a in MANAGEMENT_ACCOUNTS}:
        return Access(user.id, {}, True)
    if role == 'hr' and email in {a.email for a in HR_ACCOUNTS}:
        return Access(user.id, {}, True)
    grants = db.scalars(select(Grant).where(Grant.user_id == user.id, Grant.revoked_at.is_(None))).all()
    if role == 'software_team':
        if email not in {a.email for a in SOFTWARE_TEAM_ACCOUNTS}:
            return Access(user.id, {})

        oversight = any(
            g.permission == 'oversight' and g.department_code == '*'
            for g in grants
        )

        manager = any(
            g.permission == 'manager' and g.department_code == 'software_team'
            for g in grants
        )

        return Access(
            user.id,
            {'software_team': 'manager'} if manager else {},
            oversight
        )
    master = employee_master_for_user(db, user)
    if master is not None and master.employment_status != 'active':
        return Access(user.id, {})
    dept = authenticated_department_code(db, user) or department_for_pm_role(role)
    permissions = {g.permission for g in grants if g.department_code == dept}
    if not dept or not permissions & {'manager', 'leader'}:
        return Access(user.id, {})
    grant = 'manager' if 'manager' in permissions else 'leader'
    # A summary reader is not an oversight user. Do not expand can_read or require_write.
    return Access(user.id, {dept: grant},
                  bd_monitor=(role == 'bd' and dept == 'bd' and grant == 'manager'))


def enabled():
    return os.getenv('TEAM_PROJECTS_ENABLED', 'false').strip().lower() in {'1','true','yes','on'}


def module_access(db: Session = Depends(get_db), auth: CurrentAuth = Depends(get_current_auth)) -> Access:
    if not enabled():
        raise HTTPException(404, 'Team Projects is disabled')
    access = access_for(db, auth)
    if not access.oversight and not access.departments:
        raise HTTPException(403, 'Team Projects access not granted')
    return access
