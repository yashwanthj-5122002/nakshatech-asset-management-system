from sqlalchemy import inspect, select, text
from app.core.database import SessionLocal
from app.api.dependencies import CurrentAuth
from app.models.entities import User
from app.modules.team_projects.permissions import access_for
from app.modules.team_projects.models import Grant
from app.modules.team_projects.migrate import TABLES
from app.modules.operations.models import ProjectWorkflow, ProjectWorkstream, OrthoProjectProfile, OrthoWorkPackage, WorkPackageItem, WorkPackageItemActivity, OrthoWorkSession
from app.modules.operations.lifecycle_models import ProjectReworkCycle
from app.core.management_access import MANAGEMENT_ACCOUNTS, HR_ACCOUNTS, SOFTWARE_TEAM_ACCOUNTS
with SessionLocal() as db:
    db.execute(text('SET TRANSACTION READ ONLY'))
    schema = inspect(db.connection())
    check = TABLES+[m.__table__ for m in (ProjectWorkflow, ProjectWorkstream, OrthoProjectProfile, OrthoWorkPackage, WorkPackageItem, WorkPackageItemActivity, OrthoWorkSession, ProjectReworkCycle)]
    for table in check:
        live={c['name'] for c in schema.get_columns(table.name)} if schema.has_table(table.name) else set()
        print('schema',table.name,'missing', sorted(set(table.c.keys())-live))
    special={a.email for a in (*MANAGEMENT_ACCOUNTS,*HR_ACCOUNTS,*SOFTWARE_TEAM_ACCOUNTS)}
    grants=select(Grant.user_id).where(Grant.revoked_at.is_(None))
    for u in db.scalars(select(User).where((User.email.in_(special)) | (User.id.in_(grants))).order_by(User.role,User.email)).all():
        a=access_for(db,CurrentAuth(u,{'role':u.role},None))
        label=u.email.split('@')[0] if u.email in special else u.role
        print('effective',label,'active',u.is_active and u.account_status=='active','oversight',a.oversight,'departments',a.departments)
