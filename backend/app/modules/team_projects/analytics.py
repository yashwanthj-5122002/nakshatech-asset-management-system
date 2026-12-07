from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo
from sqlalchemy import select
from app.modules.hrms.models import HRHoliday, HRLeavePolicy
from .models import Assignment, DailyUpdate, Effort

IST = ZoneInfo('Asia/Kolkata')

def today():
    return datetime.now(IST).date()

def days(start, end):
    for i in range(max(0, (end-start).days+1)):
        yield start + timedelta(days=i)

def working_dates(db, start, end):
    if end < start: return set()
    policies = db.scalars(select(HRLeavePolicy).where(HRLeavePolicy.year <= end.year).order_by(HRLeavePolicy.year)).all()
    holidays = set(db.scalars(select(HRHoliday.holiday_date).where(HRHoliday.region == 'Karnataka', HRHoliday.holiday_date.between(start,end))).all())
    out = set()
    for day in days(start,end):
        p = next((p for p in reversed(policies) if p.year <= day.year), None)
        weekdays = set(int(v) for v in p.working_weekdays.split(',')) if p else {0,1,2,3,4}
        if day.weekday() in weekdays and day not in holidays: out.add(day)
    return out

def latest(rows, key):
    found = {}
    for r in rows:
        k = key(r)
        if k not in found or r.revision > found[k].revision: found[k] = r
    return list(found.values())

def effort_rows(db, c, start, end):
    from app.modules.employee_portal.models import EmployeeMaster
    from app.modules.operations.models import WorkPackageItemActivity, OrthoWorkSession, OrthoWorkPackage
    from .models import Project
    assignments = db.scalars(select(Assignment).where(Assignment.contribution_id == c.id, Assignment.start_date <= end, Assignment.end_date >= start)).all()
    manual = latest(db.scalars(select(Effort).where(Effort.contribution_id == c.id, Effort.work_date.between(start,end))).all(), lambda r: (r.employee_id,r.work_date))
    rows = {(r.employee_id,r.work_date): dict(employee_id=r.employee_id, work_date=r.work_date.isoformat(), seconds=r.minutes*60, source='manual', description=r.description) for r in manual}
    project = db.get(Project,c.project_id)
    if project.kind != 'client': return list(rows.values())
    from . import automatic as auto
    if auto.enabled():
        if auto.owner_department(db,project.existing_project_id)!=c.department_code: return list(rows.values())
        # Read real ERP assignments rather than requiring duplicate team assignment.
        packages=auto.packages_for(db,c); items=auto.item_rows(db,packages)
        sources=[obj for p in packages for obj in ([i for i in items.get(p.id,[]) if i.is_active] if items.get(p.id) else [p])]
        users={getattr(obj,stage+'_user_id',None) for obj in sources for stage in ('production','qc','qa')} - {None}
        masters=db.scalars(select(EmployeeMaster).where(EmployeeMaster.linked_user_id.in_(users),EmployeeMaster.department_code==c.department_code)).all() if users else []
    else:
        if not assignments: return list(rows.values())
        masters = db.scalars(select(EmployeeMaster).where(EmployeeMaster.id.in_({a.employee_id for a in assignments}))).all()
    uid = {m.linked_user_id:m.id for m in masters if m.linked_user_id is not None}
    if not uid: return list(rows.values())
    def utc_boundary(day):
        return datetime.combine(day, datetime.min.time(), IST).astimezone(timezone.utc).replace(tzinfo=None)
    lo, hi = utc_boundary(start), utc_boundary(end+timedelta(days=1))
    a = db.execute(select(WorkPackageItemActivity.employee_user_id, WorkPackageItemActivity.started_at, WorkPackageItemActivity.ended_at).where(WorkPackageItemActivity.project_id == project.existing_project_id, WorkPackageItemActivity.employee_user_id.in_(uid), WorkPackageItemActivity.stage.in_(['production','qc','qa']), WorkPackageItemActivity.started_at < hi, WorkPackageItemActivity.ended_at > lo)).all()
    b = db.execute(select(OrthoWorkSession.user_id, OrthoWorkSession.started_at, OrthoWorkSession.ended_at).join(OrthoWorkPackage, OrthoWorkPackage.id == OrthoWorkSession.work_package_id).where(OrthoWorkPackage.project_id == project.existing_project_id, OrthoWorkSession.user_id.in_(uid), OrthoWorkSession.session_type.in_(['production','qc','qa']), OrthoWorkSession.started_at < hi, OrthoWorkSession.ended_at > lo)).all()
    intervals = defaultdict(list)
    for user_id, begin, finish in [*a,*b]:
        if not begin or not finish or finish <= begin: continue
        employee = uid[user_id]
        begin, finish = max(begin,lo), min(finish,hi)
        day = begin.replace(tzinfo=timezone.utc).astimezone(IST).date()
        while begin < finish:
            stop = min(finish, utc_boundary(day+timedelta(days=1)))
            if auto.enabled() or any(m.employee_id == employee and m.start_date <= day <= m.end_date for m in assignments):
                intervals[(employee,day)].append((begin,stop))
            begin, day = stop, day+timedelta(days=1)
    for key, spans in intervals.items():
        merged = []
        for begin, finish in sorted(spans):
            if merged and begin <= merged[-1][1]: merged[-1] = (merged[-1][0],max(merged[-1][1],finish))
            else: merged.append((begin,finish))
        seconds = int(sum((b-a).total_seconds() for a,b in merged))
        # Existing timed work takes precedence over manual effort for this employee/project/day.
        rows[key] = dict(employee_id=key[0],work_date=key[1].isoformat(),seconds=seconds,source='ERP timed work',description='Merged production/QC/QA intervals')
    return sorted(rows.values(),key=lambda r:(r['work_date'],r['employee_id']))

def metrics(db,c,start,end,view=None):
    finish = min(end,(view.get('completed_on') if view is not None else c.completed_on) or end)
    start = max(start,c.start_date)
    if finish < start:
        return dict(seconds=0,person_days=0,expected_updates=0,submitted_updates=0,employee_ids=[])
    work = working_dates(db,start,finish)
    members = db.scalars(select(Assignment).where(Assignment.contribution_id==c.id,Assignment.start_date<=finish,Assignment.end_date>=start)).all()
    allocation = sum((m.allocation/Decimal(100)*sum(m.start_date<=d<=m.end_date for d in work) for m in members),Decimal(0))
    expected = {d for d in work if d < today() or d == today()} if c.status != 'cancelled' else set()
    updates = set(db.scalars(select(DailyUpdate.work_date).where(DailyUpdate.contribution_id==c.id,DailyUpdate.work_date.between(start,finish))).all())
    ids={m.employee_id for m in members}
    if view is not None:
        snap=view['automatic']
        if snap['mode']=='quantity': ids.update(e['employee_id'] for e in snap['employees'])
        else:
            from .models import InternalTask
            ids.update(db.scalars(select(InternalTask.employee_id).where(InternalTask.contribution_id==c.id,InternalTask.status!='cancelled')).all())
    return dict(seconds=sum(r['seconds'] for r in effort_rows(db,c,start,finish)),person_days=float(allocation),expected_updates=len(expected),submitted_updates=len(expected & updates),employee_ids=sorted(ids))
