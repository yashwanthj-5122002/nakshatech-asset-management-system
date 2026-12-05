"""Create only Team Projects tables and manage explicit account grants locally."""
import argparse
from sqlalchemy import inspect, select, func
from app.core.database import Base, engine, SessionLocal
from app.models.entities import User, utc_now
from app.modules.finance.models import FinanceProject
from app.modules.employee_portal.models import EmployeeMaster
from app.modules.employee_portal.employee_master import authenticated_department_code
from app.core.departments import department_for_pm_role
from app.core.management_access import SOFTWARE_TEAM_ACCOUNTS
from .models import Grant, Project, Contribution, Assignment, DailyUpdate, Effort, Audit, InternalTask

TABLES = [x.__table__ for x in (Grant, Project, Contribution, Assignment, DailyUpdate, Effort, Audit, InternalTask)]

def main():
    parser=argparse.ArgumentParser()
    cmds=parser.add_subparsers(dest='action',required=True)
    cmds.add_parser('check'); cmds.add_parser('apply'); cmds.add_parser('list-candidates')
    for verb in ('grant','revoke'):
        cmd=cmds.add_parser(verb); cmd.add_argument('--email',required=True); cmd.add_argument('--permission',choices=['manager','leader','oversight'],required=True)
    args=parser.parse_args()
    if args.action in ('check','apply'):
        existing=set(inspect(engine).get_table_names())
        print('Missing:',[t.name for t in TABLES if t.name not in existing])
        if args.action=='apply':
            Base.metadata.create_all(engine,tables=TABLES,checkfirst=True)
            print('Created or verified Team Projects tables only.')
        return
    with SessionLocal() as db:
        if args.action=='list-candidates':
            for u in db.scalars(select(User).where(User.is_active.is_(True),User.account_status=='active').order_by(User.email)).all():
                dept=authenticated_department_code(db,u) or department_for_pm_role(u.role)
                if dept or u.role=='software_team': print(u.id,u.email,u.role,dept or '-',u.designation or '-')
            return
        u=db.scalar(select(User).where(func.lower(User.email)==args.email.lower()))
        if not u: raise SystemExit('Account not found; no user created')
        if args.permission=='oversight':
            if u.role!='software_team' or u.email.lower() not in {x.email for x in SOFTWARE_TEAM_ACCOUNTS}: raise SystemExit('Oversight grant restricted to configured Software Team account')
            dept='*'
        else:
            if u.role == 'software_team':
                if u.email.strip().lower() not in {x.email for x in SOFTWARE_TEAM_ACCOUNTS} or args.permission != 'manager':
                    raise SystemExit('Software editing restricted to authorized Software Team manager')
                dept='software_team'
            else:
                if u.role in {'management','hr','admin'}: raise SystemExit('This account cannot receive department editing rights')
                dept=authenticated_department_code(db,u) or department_for_pm_role(u.role)
                if not dept: raise SystemExit('No authoritative department assignment')
        if args.action=='grant' and (not u.is_active or u.account_status!='active'): raise SystemExit('Account is not active')
        rows=db.scalars(select(Grant).where(Grant.user_id==u.id,Grant.permission==args.permission)).all()
        if args.action=='revoke':
            for g in rows: g.revoked_at=utc_now()
        else:
            for g in rows:
                if g.department_code!=dept: g.revoked_at=utc_now()
            matching=next((g for g in rows if g.department_code==dept),None)
            if matching: matching.revoked_at=None
            else: db.add(Grant(user_id=u.id,department_code=dept,permission=args.permission))
        db.commit(); print(args.action,'completed for user ID',u.id,'department',dept)

if __name__=='__main__': main()
