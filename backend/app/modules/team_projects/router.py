from datetime import date, timedelta
from decimal import Decimal
from io import BytesIO
import json
from uuid import uuid4
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from app.core.database import get_db
from app.modules.finance.models import FinanceProject
from app.modules.employee_portal.models import EmployeeMaster
from app.modules.employee_portal.employee_master import department_label
from app.core.departments import SUPPORTED_DEPARTMENTS
from .models import Project, Contribution, Assignment, DailyUpdate, Effort, Audit, InternalTask
from app.models.entities import utc_now
from . import automatic as auto
from .schemas import TaskCreate, TaskEdit, TaskRework, OwnTaskStatus
from app.api.dependencies import CurrentAuth, get_current_auth
from .permissions import enabled as module_enabled
from .permissions import Access, module_access
from .schemas import Scope, NewProject, ClientLink, Edit, Progress, Transition, Member, Daily, Hours, Release
from .analytics import today, days, metrics, effort_rows, latest

router = APIRouter(prefix='/team-projects',tags=['Team Projects'])

def commit(db):
    try: db.commit()
    except IntegrityError:
        db.rollback(); raise HTTPException(409,'Conflicting or duplicate record. Reload and try again.')

def audit(db,c,a,action,details):
    db.add(Audit(contribution_id=c.id,actor_id=a.user_id,action=action,details=json.dumps(details,default=str)))

def identity(db,p):
    if p.kind=='client':
        f=db.get(FinanceProject,p.existing_project_id)
        return dict(id=p.id,kind=p.kind,code=f.project_code,name=f.project_name)
    return dict(id=p.id,kind=p.kind,code=p.internal_code,name=p.name)

def fields(row):
    return {col.name:getattr(row,col.name) for col in row.__table__.columns}

def get_c(db,a,cid,write=False,manager=False,lock=False):
    q=select(Contribution).where(Contribution.id==cid)
    if lock: q=q.with_for_update()
    c=db.scalar(q)
    if c is None or not a.can_read(c.department_code): raise HTTPException(404,'Contribution not found')
    if write: a.require_write(c.department_code,manager)
    return c

def editable(c):
    if c.status not in ({'active','on_hold','completed'} if auto.enabled() else {'active','on_hold'}): raise HTTPException(409,'Contribution is closed')

def version(c,v):
    if c.version != v: raise HTTPException(409,'Record changed; reload first')
    c.version += 1

def add_contribution(db,a,p,data):
    a.require_write(data.department)
    if db.scalar(select(Contribution.id).where(Contribution.project_id==p.id,Contribution.department_code==data.department)):
        raise HTTPException(409,'Department already participates in this project')
    c=Contribution(project_id=p.id,department_code=data.department,scope=data.scope,priority=data.priority,start_date=data.start_date,due_date=data.due_date,created_by=a.user_id)
    db.add(c)
    try: db.flush()
    except IntegrityError: db.rollback(); raise HTTPException(409,'Duplicate contribution')
    audit(db,c,a,'created',{'project_id':p.id}); commit(db)
    return fields(c)

@router.get('/access')
def access(db: Session = Depends(get_db), a: Access = Depends(module_access)):
    # A directory is not an access grant. Oversight sees even departments with no projects.
    if a.all_departments:
        codes = set(SUPPORTED_DEPARTMENTS) | {'software_team', 'drone', 'bd'} | set(a.departments)

        codes.update(db.scalars(
            select(EmployeeMaster.department_code).where(
                EmployeeMaster.employment_status == 'active'
            ).distinct()
        ).all())

        codes.update(db.scalars(
            select(Contribution.department_code).distinct()
        ).all())
    else:
        codes=set(a.departments)
    labels={'software_team':'Software Development','drone':'Drone','ortho':'Ortho'}
    catalog=[dict(code=code,label=labels.get(code,department_label(code))) for code in sorted(c for c in codes if c and c!='*')]
    return dict(oversight=a.oversight,all_departments=a.all_departments,departments=a.departments,department_catalog=sorted(catalog,key=lambda d:d['label'].casefold()),auto_progress=auto.enabled())

@router.get('/directory')
def directory(q:str='',db:Session=Depends(get_db),a:Access=Depends(module_access)):
    # Minimal company-wide project directory; no client/finance data is returned.
    pattern='%'+q.replace('%','').replace('_','')+'%'
    existing=db.scalars(select(FinanceProject).where(FinanceProject.is_active.is_(True),(FinanceProject.project_code.ilike(pattern)|FinanceProject.project_name.ilike(pattern))).order_by(FinanceProject.project_name).limit(100)).all()
    internal=db.scalars(select(Project).where(Project.kind=='internal',(Project.name.ilike(pattern)|Project.internal_code.ilike(pattern))).order_by(Project.name).limit(100)).all()
    return dict(client=[dict(id=p.id,code=p.project_code,name=p.project_name) for p in existing],internal=[identity(db,p) for p in internal])

@router.get('/employees')
def employees(department:str,db:Session=Depends(get_db),a:Access=Depends(module_access)):
    if not a.can_read(department): raise HTTPException(403,'Department permission denied')
    return [dict(id=e.id,name=e.employee_name,number=e.employee_number) for e in db.scalars(select(EmployeeMaster).where(EmployeeMaster.department_code==department,EmployeeMaster.employment_status=='active').order_by(EmployeeMaster.employee_name)).all()]

@router.post('/internal')
def create_internal(data:NewProject,db:Session=Depends(get_db),a:Access=Depends(module_access)):
    a.require_write(data.department)
    if db.scalar(select(Project.id).where(Project.kind=='internal',func.lower(Project.name)==data.name.lower())): raise HTTPException(409,'Internal project name exists; use directory to join it')
    p=Project(kind='internal',name=data.name,internal_code=f'INT-{today().year}-{uuid4().hex[:10].upper()}',owner_department_code=data.department,created_by=a.user_id)
    db.add(p)
    try: db.flush()
    except IntegrityError: db.rollback(); raise HTTPException(409, "Internal project already exists")
    return add_contribution(db,a,p,data)

@router.post('/link-client')
def link_client(data:ClientLink,db:Session=Depends(get_db),a:Access=Depends(module_access)):
    a.require_write(data.department)
    if auto.enabled(): raise HTTPException(409,'Client projects are linked automatically from existing department assignments')
    f=db.scalar(select(FinanceProject).where(FinanceProject.id==data.existing_project_id,FinanceProject.is_active.is_(True)).with_for_update())
    if not f: raise HTTPException(404,'Active ERP project not found')
    p=db.scalar(select(Project).where(Project.existing_project_id==f.id))
    if not p:
        p=Project(kind='client',existing_project_id=f.id,owner_department_code=data.department,created_by=a.user_id); db.add(p); db.flush()
    return add_contribution(db,a,p,data)

@router.post('/{pid}/join')
def join(pid:int,data:Scope,db:Session=Depends(get_db),a:Access=Depends(module_access)):
    a.require_write(data.department)
    p=db.scalar(select(Project).where(Project.id==pid).with_for_update())
    if not p or p.kind!='internal': raise HTTPException(404,'Internal project not found')
    return add_contribution(db,a,p,data)

@router.post('/sync')
def sync_projects(db:Session=Depends(get_db),a:Access=Depends(module_access)):
    return auto.sync(db,a) if auto.enabled() else {'created':0,'assigned':0}

@router.get('/')
def listing(department:str|None=None,start:date|None=None,end:date|None=None,db:Session=Depends(get_db),a:Access=Depends(module_access)):
    rows, _ = _tracking(db, a, department, start, end)
    return rows


def _monitor_summary(item):
    # Explicit allowlist: no employee IDs/names, notes, scope, audit or financial data.
    row = {k: item[k] for k in ('id', 'project', 'department_code', 'start_date',
                                'due_date', 'progress', 'status', 'overdue')}
    row['summary_only'] = True
    row['metrics'] = {k: item['metrics'][k] for k in ('seconds', 'person_days')}
    row['staff_count'] = len(item['metrics']['employee_ids'])
    if 'automatic' in item:
        snap = item['automatic']
        row['breakdown'] = {k: snap[k] for k in ('mode', 'items', 'groups', 'completed_tasks') if k in snap}
    return row


def _tracking(db, a, department, start, end):
    staff = {'all': set(), 'client': set(), 'internal': set()}
    end=end or today(); start=start or end.replace(day=1)
    if end<start or (end-start).days>3660: raise HTTPException(422,'Invalid reporting range')
    if department and not a.can_monitor(department): raise HTTPException(403,'Department permission denied')
    q=select(Contribution).where(Contribution.start_date<=end)
    if not auto.enabled(): q=q.where(Contribution.completed_on.is_(None)| (Contribution.completed_on>=start))
    if not a.all_departments: q=q.where(Contribution.department_code.in_(list(a.departments)))
    if department: q=q.where(Contribution.department_code==department)
    result=[]
    for c in db.scalars(q.order_by(Contribution.id.desc())).all():
        item=auto.project_view(db,c,fields(c)); item['project']=identity(db,db.get(Project,c.project_id))
        if auto.enabled() and item['completed_on'] and item['completed_on']<start: continue
        item['metrics']=metrics(db,c,start,end,view=item if auto.enabled() else None)
        if not auto.enabled(): item['overdue']=c.status in {'active','on_hold'} and c.due_date<today()
        for key in ('all', item['project']['kind']):
            staff[key].update(item['metrics']['employee_ids'])
        result.append(item if a.can_read(c.department_code) else _monitor_summary(item))
    return result, {k: len(v) for k, v in staff.items()}


def _pipeline(db, department, end):
    """Read-only: never manufacture a department, work package or completion value."""
    from app.modules.operations.models import ProjectWorkflow
    linked = select(Project.id).join(Contribution, Contribution.project_id == Project.id).where(
        Project.existing_project_id == FinanceProject.id).exists()
    unlinked = (select(FinanceProject.project_code, FinanceProject.project_name,
                       FinanceProject.start_date, ProjectWorkflow.performing_department_code,
                       ProjectWorkflow.status)
                .outerjoin(ProjectWorkflow, ProjectWorkflow.project_id == FinanceProject.id)
                .where(FinanceProject.is_active.is_(True), ~linked)
                .order_by(FinanceProject.id.desc()))
    if department:
        unlinked = unlinked.where(ProjectWorkflow.performing_department_code == department)
    result = []
    for code, name, begins, dept, status in db.execute(unlinked):
        state = (status or '').strip().lower()
        if state in {'cancelled', 'canceled', 'rejected', 'closed', 'completed', 'delivered', 'archived'}:
            continue
        result.append(dict(code=code, name=name, start_date=begins, department=dept,
                           stage=state.replace('_', ' ') or 'No workflow', tracked=False))
    planned = (select(FinanceProject.project_code, FinanceProject.project_name,
                      Contribution.start_date, Contribution.department_code)
               .join(Project, Project.existing_project_id == FinanceProject.id)
               .join(Contribution, Contribution.project_id == Project.id)
               .where(FinanceProject.is_active.is_(True), Contribution.start_date > end,
                      Contribution.status.in_(['active', 'on_hold']))
               .order_by(Contribution.start_date))
    if department:
        planned = planned.where(Contribution.department_code == department)
    for code, name, begins, dept in db.execute(planned):
        result.append(dict(code=code, name=name, start_date=begins, department=dept,
                           stage='Starts after reporting period', tracked=True))
    return result


@router.get('/dashboard')
def dashboard(department:str|None=None, start:date|None=None, end:date|None=None,
              db:Session=Depends(get_db), a:Access=Depends(module_access)):
    end = end or today()
    start = start or end.replace(day=1)
    rows, staff = _tracking(db, a, department, start, end)
    pipeline = _pipeline(db, department, end) if a.all_departments and start <= today() <= end else []
    return dict(access=access(db, a), rows=rows, staff=staff, pipeline=pipeline)

@router.get('/contributions/{cid}')
def detail(cid:int,db:Session=Depends(get_db),a:Access=Depends(module_access)):
    c=get_c(db,a,cid); p=db.get(Project,c.project_id)
    end=max(today(),c.start_date)
    view=auto.project_view(db,c,fields(c))
    tasks=[fields(t)|{'employee_name':db.get(EmployeeMaster,t.employee_id).employee_name} for t in db.scalars(select(InternalTask).where(InternalTask.contribution_id==cid).order_by(InternalTask.id)).all()] if auto.enabled() and p.kind=='internal' else []
    return dict(contribution=view,tasks=tasks,project=identity(db,p),members=[fields(m)|{'employee_name':db.get(EmployeeMaster,m.employee_id).employee_name} for m in db.scalars(select(Assignment).where(Assignment.contribution_id==cid)).all()],updates=[fields(r) for r in db.scalars(select(DailyUpdate).where(DailyUpdate.contribution_id==cid).order_by(DailyUpdate.work_date.desc(),DailyUpdate.revision.desc())).all()],effort=effort_rows(db,c,c.start_date,end),manual_history=[fields(r) for r in db.scalars(select(Effort).where(Effort.contribution_id==cid)).all()],history=[fields(r) for r in db.scalars(select(Audit).where(Audit.contribution_id==cid).order_by(Audit.id.desc())).all()])

@router.patch('/contributions/{cid}')
def edit(cid:int,data:Edit,db:Session=Depends(get_db),a:Access=Depends(module_access)):
    c=get_c(db,a,cid,True,lock=True); editable(c); version(c,data.version)
    if data.department!=c.department_code: raise HTTPException(403,'Department cannot change')
    if data.start_date!=c.start_date: raise HTTPException(409,'Start date is fixed after creation')
    before=fields(c); c.scope=data.scope; c.priority=data.priority; c.due_date=data.due_date
    audit(db,c,a,'edited',{'before':before,'after':fields(c)}); commit(db); return fields(c)

@router.patch('/contributions/{cid}/progress')
def progress(cid:int,data:Progress,db:Session=Depends(get_db),a:Access=Depends(module_access)):
    c=get_c(db,a,cid,True,True,True); editable(c)
    if auto.enabled(): raise HTTPException(409,'Progress is calculated automatically from ERP quantities or internal tasks')
    version(c,data.version)
    if data.progress<c.progress and not data.reason: raise HTTPException(422,'Reason required for reduction')
    audit(db,c,a,'progress',{'from':c.progress,'to':data.progress,'reason':data.reason}); c.progress=data.progress; commit(db); return fields(c)

@router.post('/contributions/{cid}/transition')
def transition(cid:int,data:Transition,db:Session=Depends(get_db),a:Access=Depends(module_access)):
    c=get_c(db,a,cid,True,True,True); version(c,data.version); old=c.status
    if auto.enabled():
        if data.action in {'complete','reopen'}: raise HTTPException(409,'Automatic completion follows work quantities or tasks; no manual completion override')
        if data.action=='hold' and old in {'active','completed'}: c.status='on_hold'
        elif data.action=='resume' and old=='on_hold': c.status='active'
        elif data.action=='cancel' and old!='cancelled': c.status='cancelled'
        else: raise HTTPException(409,'Invalid status transition')
        audit(db,c,a,data.action,{'from':old,'to':c.status,'reason':data.reason});commit(db);return auto.project_view(db,c,fields(c))
    if data.action=='complete' and old in {'active','on_hold'} and c.progress==100 and c.start_date<=today():
        c.status='completed'; c.completed_on=today(); c.final_summary=data.reason
    elif data.action=='reopen' and old=='completed': c.status='active'; c.completed_on=None; c.final_summary=None
    elif data.action=='hold' and old=='active': c.status='on_hold'
    elif data.action=='resume' and old=='on_hold': c.status='active'
    elif data.action=='cancel' and old in {'active','on_hold'}: c.status='cancelled'
    else: raise HTTPException(409,'Invalid status transition; completion requires 100% progress')
    audit(db,c,a,data.action,{'from':old,'to':c.status,'reason':data.reason,'progress':c.progress}); commit(db); return fields(c)

@router.post('/contributions/{cid}/members')
def assign(cid:int,data:Member,db:Session=Depends(get_db),a:Access=Depends(module_access)):
    c=get_c(db,a,cid,True,lock=True); editable(c)
    if auto.enabled() and db.get(Project,c.project_id).kind=='client': raise HTTPException(409,'Client project assignments are read from Project Operations')
    e=db.scalar(select(EmployeeMaster).where(EmployeeMaster.id==data.employee_id).with_for_update())
    if not e or e.department_code!=c.department_code or e.employment_status!='active': raise HTTPException(422,'Employee must belong to your department')
    if data.start_date<c.start_date or (data.end_date-data.start_date).days>3660: raise HTTPException(422,'Invalid assignment range')
    overlapping=db.execute(select(Assignment,Contribution).join(Contribution,Contribution.id==Assignment.contribution_id).where(Assignment.employee_id==e.id,Assignment.start_date<=data.end_date,Assignment.end_date>=data.start_date)).all()
    for d in days(data.start_date,data.end_date):
        active=[(m,k) for m,k in overlapping if m.start_date<=d<=m.end_date and (k.completed_on is None or d<=k.completed_on)]
        if any(k.project_id==c.project_id for m,k in active): raise HTTPException(409,'Employee already assigned to this project during these dates')
        if sum((m.allocation for m,k in active if k.status!='cancelled'),Decimal(0))+data.allocation>100: raise HTTPException(409,'Employee allocation exceeds 100%')
    m=Assignment(contribution_id=cid,created_by=a.user_id,**data.model_dump()); db.add(m); audit(db,c,a,'assigned',data.model_dump()); commit(db); return fields(m)

@router.post('/contributions/{cid}/members/{mid}/release')
def release(cid:int,mid:int,data:Release,db:Session=Depends(get_db),a:Access=Depends(module_access)):
    c=get_c(db,a,cid,True,lock=True); editable(c)
    m=db.scalar(select(Assignment).where(Assignment.id==mid,Assignment.contribution_id==cid).with_for_update())
    if not m: raise HTTPException(404,'Assignment not found')
    db.scalar(select(EmployeeMaster).where(EmployeeMaster.id==m.employee_id).with_for_update())
    if data.end_date<m.start_date or data.end_date<today() or data.end_date>=m.end_date: raise HTTPException(422,'New end date must be today or later and before the old end date')
    old=m.end_date; m.end_date=data.end_date
    audit(db,c,a,'assignment_released',{'assignment_id':m.id,'old_end':old,'new_end':m.end_date,'reason':data.reason});commit(db);return fields(m)

@router.post('/contributions/{cid}/daily')
def daily(cid:int,data:Daily,db:Session=Depends(get_db),a:Access=Depends(module_access)):
    c=get_c(db,a,cid,True,lock=True); editable(c)
    if not c.start_date<=data.work_date<=today(): raise HTTPException(422,'Invalid work date')
    rev=db.scalar(select(func.max(DailyUpdate.revision)).where(DailyUpdate.contribution_id==cid,DailyUpdate.work_date==data.work_date)) or 0
    if rev!=data.previous_revision: raise HTTPException(409,'Update already exists or was revised; reload')
    if rev and not data.reason: raise HTTPException(422,'Correction reason is required')
    row=DailyUpdate(contribution_id=cid,revision=rev+1,submitted_by=a.user_id,**data.model_dump(exclude={'previous_revision'})); db.add(row); audit(db,c,a,'daily_update',{'date':data.work_date,'revision':rev+1}); commit(db); return fields(row)

@router.post('/contributions/{cid}/effort')
def effort(cid:int,data:Hours,db:Session=Depends(get_db),a:Access=Depends(module_access)):
    c=get_c(db,a,cid,True,lock=True); editable(c)
    if auto.enabled() and db.get(Project,c.project_id).kind=='client': raise HTTPException(409,'Client project time is read from existing ERP activity records')
    if not c.start_date<=data.work_date<=today(): raise HTTPException(422,'Invalid work date')
    e=db.scalar(select(EmployeeMaster).where(EmployeeMaster.id==data.employee_id).with_for_update())
    if not e or not db.scalar(select(Assignment.id).where(Assignment.contribution_id==cid,Assignment.employee_id==e.id,Assignment.start_date<=data.work_date,Assignment.end_date>=data.work_date)): raise HTTPException(422,'Employee not assigned for work date')
    rev=db.scalar(select(func.max(Effort.revision)).where(Effort.contribution_id==cid,Effort.employee_id==e.id,Effort.work_date==data.work_date)) or 0
    if rev!=data.previous_revision or (rev and not data.reason): raise HTTPException(409,'Reload and provide correction reason')
    if any(r['employee_id']==e.id and r['source']!='manual' for r in effort_rows(db,c,data.work_date,data.work_date)): raise HTTPException(409,'Existing ERP time already covers this employee/project/day')
    other=latest(db.scalars(select(Effort).where(Effort.employee_id==e.id,Effort.work_date==data.work_date,Effort.contribution_id!=cid)).all(),lambda r:r.contribution_id)
    if sum(r.minutes for r in other)+data.minutes>1440: raise HTTPException(422,'Total manual time exceeds 24 hours')
    row=Effort(contribution_id=cid,revision=rev+1,entered_by=a.user_id,**data.model_dump(exclude={'previous_revision'})); db.add(row); audit(db,c,a,'effort',{'date':data.work_date,'employee':e.id,'revision':rev+1}); commit(db); return fields(row)

def task_contribution(db,a,cid):
    c=get_c(db,a,cid,True,lock=True);editable(c)
    if not auto.enabled() or db.get(Project,c.project_id).kind!='internal': raise HTTPException(409,'Tasks are for internal projects only')
    return c

def task_employee(db,c,data):
    e=db.get(EmployeeMaster,data.employee_id)
    if not e or e.department_code!=c.department_code or e.employment_status!='active': raise HTTPException(422,'Task employee must be active and belong to this department')
    if data.due_date<c.start_date: raise HTTPException(422,'Task deadline precedes project start')
    return e

@router.post('/contributions/{cid}/tasks')
def add_task(cid:int,data:TaskCreate,db:Session=Depends(get_db),a:Access=Depends(module_access)):
    c=task_contribution(db,a,cid);task_employee(db,c,data)
    t=InternalTask(contribution_id=cid,created_by=a.user_id,updated_by=a.user_id,**data.model_dump())
    db.add(t);db.flush();audit(db,c,a,'task_created',fields(t));commit(db);return fields(t)

@router.patch('/contributions/{cid}/tasks/{tid}')
def edit_task(cid:int,tid:int,data:TaskEdit,db:Session=Depends(get_db),a:Access=Depends(module_access)):
    c=task_contribution(db,a,cid);t=db.scalar(select(InternalTask).where(InternalTask.contribution_id==cid,InternalTask.id==tid).with_for_update())
    if not t: raise HTTPException(404,'Task not found')
    if t.version!=data.version: raise HTTPException(409,'Task changed; reload first')
    task_employee(db,c,data)
    if ((t.status=='completed' and data.status!='completed') or data.status in {'cancelled','rework'} or t.status=='cancelled' or t.employee_id!=data.employee_id) and not data.reason:
        raise HTTPException(422,'Reason required for rework, reopen, cancellation or reassignment')
    before=fields(t);old=t.status
    for k,v in data.model_dump(exclude={'version','reason'}).items():setattr(t,k,v)
    if t.status=='rework':
        t.rework_reason=data.reason
        if old!='rework': t.rework_count=(t.rework_count or 0)+1
    if t.status=='completed' and old!='completed':t.completed_at=utc_now()
    elif t.status!='completed':t.completed_at=None
    t.version+=1;t.updated_by=a.user_id;t.updated_at=utc_now();audit(db,c,a,'task_edited',{'before':before,'after':fields(t),'reason':data.reason});commit(db);return fields(t)

@router.post('/contributions/{cid}/tasks/{tid}/rework')
def rework_task(cid:int,tid:int,data:TaskRework,db:Session=Depends(get_db),a:Access=Depends(module_access)):
    c=task_contribution(db,a,cid);t=db.scalar(select(InternalTask).where(InternalTask.contribution_id==cid,InternalTask.id==tid).with_for_update())
    if not t: raise HTTPException(404,'Task not found')
    if t.version!=data.version: raise HTTPException(409,'Task changed; reload first')
    if t.status=='cancelled': raise HTTPException(422,'Cancelled tasks cannot be sent for rework')
    old=t.status
    old_employee_id=t.employee_id
    if data.employee_id is not None and data.employee_id!=t.employee_id:
        e=db.get(EmployeeMaster,data.employee_id)
        if not e or e.department_code!=c.department_code or e.employment_status!='active':
            raise HTTPException(422,'Task employee must be active and belong to this department')
        t.employee_id=data.employee_id
    t.status='rework'
    t.completed_at=None
    t.rework_reason=data.reason
    t.rework_count=(t.rework_count or 0)+1
    t.version+=1;t.updated_by=a.user_id;t.updated_at=utc_now()
    audit(db,c,a,'task_rework',{'task_id':t.id,'title':t.title,'from':old,'from_employee_id':old_employee_id,'to_employee_id':t.employee_id,'rework_count':t.rework_count,'reason':data.reason})
    commit(db);return fields(t)

def own_task_employee(db,auth):
    if not module_enabled() or not auto.enabled(): raise HTTPException(404,'Internal task tracking is disabled')
    u=auth.user
    if u.role!='employee' or auth.effective_role!=u.role or not u.is_active or u.account_status!='active': raise HTTPException(403,'Employee access required')
    e=db.scalar(select(EmployeeMaster).where(EmployeeMaster.linked_user_id==u.id,EmployeeMaster.employment_status=='active'))
    if not e: raise HTTPException(403,'Active linked Employee Master record required')
    return e

@router.get('/my-tasks')
def my_tasks(db:Session=Depends(get_db),auth:CurrentAuth=Depends(get_current_auth)):
    e=own_task_employee(db,auth)
    rows=db.execute(select(InternalTask,Contribution,Project).join(Contribution,Contribution.id==InternalTask.contribution_id).join(Project,Project.id==Contribution.project_id).where(InternalTask.employee_id==e.id,InternalTask.status!='cancelled',Contribution.department_code==e.department_code,Contribution.status!='cancelled',Project.kind=='internal').order_by(InternalTask.due_date,InternalTask.id)).all()
    return [dict(id=t.id,title=t.title,due_date=t.due_date,status=t.status,version=t.version,rework_reason=t.rework_reason,rework_count=t.rework_count or 0,project_name=p.name,project_code=p.internal_code) for t,c,p in rows]

@router.patch('/my-tasks/{tid}')
def own_task_update(tid:int,data:OwnTaskStatus,db:Session=Depends(get_db),auth:CurrentAuth=Depends(get_current_auth)):
    e=own_task_employee(db,auth)
    cid=db.scalar(select(InternalTask.contribution_id).where(InternalTask.id==tid,InternalTask.employee_id==e.id))
    c=db.scalar(select(Contribution).where(Contribution.id==cid,Contribution.department_code==e.department_code).with_for_update()) if cid is not None else None
    if not c or c.status=='cancelled' or db.get(Project,c.project_id).kind!='internal':raise HTTPException(404,'Assigned task not found')
    t=db.scalar(select(InternalTask).where(InternalTask.id==tid,InternalTask.contribution_id==cid,InternalTask.employee_id==e.id,InternalTask.status!='cancelled').with_for_update())
    if not t:raise HTTPException(404,'Assigned task not found')
    if t.version!=data.version:raise HTTPException(409,'Task changed; reload first')
    if t.status=='completed' and data.status!='completed' and not data.reason:raise HTTPException(422,'Reason required to reopen a completed task')
    old=t.status;t.status=data.status;t.version+=1;t.updated_at=utc_now();t.updated_by=auth.user.id
    if t.status=='completed' and old!='completed':t.completed_at=utc_now()
    elif t.status!='completed':t.completed_at=None
    audit(db,c,Access(auth.user.id,{}),'employee_task_status',{'task_id':tid,'from':old,'to':t.status,'reason':data.reason});commit(db)
    return {'id':t.id,'status':t.status,'version':t.version}

@router.get('/contributions/{cid}/report/{fmt}')
def report(cid:int,fmt:str,db:Session=Depends(get_db),a:Access=Depends(module_access)):
    c=get_c(db,a,cid)
    payload=detail(cid,db,a); view=payload['contribution']; completed=view['completed_on']
    if view['status']!='completed' or completed is None: raise HTTPException(409,'Completion report is available only for completed contributions with a completion date')
    p=payload['project']; m=metrics(db,c,c.start_date,completed,view=view if auto.enabled() else None)
    summary=[['Project',p['name']],['Code',p['code']],['Department',c.department_code],['Start',str(c.start_date)],['Deadline',str(view['due_date']) or 'Not set'],['Completed',str(completed)],['Progress',str(view['progress'])+'%'],['Actual hours',m['seconds']/3600],['Allocated person-days',m['person_days']],['Final summary',c.final_summary]]
    updates=latest([type('Record',(),r)() for r in payload['updates']],lambda r:r.work_date)
    sections=[('Summary',['Field','Value'],summary),('Team',['Employee','Responsibility','Start','End','Allocation %'],[[r['employee_name'],r['responsibility'],str(r['start_date']),str(r['end_date']),float(r['allocation'])] for r in payload['members']]),('Daily updates',['Date','Revision','Work completed','Blockers','Next plan'],[[str(r.work_date),r.revision,r.work_completed,r.blockers,r.next_plan] for r in updates]),('Actual effort',['Employee ID','Date','Hours','Source'],[[r['employee_id'],r['work_date'],r['seconds']/3600,r['source']] for r in payload['effort'] if r['work_date']<=completed.isoformat()])]
    if auto.enabled():
        snap=view['automatic']; sections.append(('Calculation',['Mode','Units or tasks','Note'],[[snap['mode'],snap['items'],snap['note']]]))
        if snap['groups']:sections.append(('Quantities',['Unit','Planned','Production','QC','QA','Progress %'],[[g['unit'],g['total'],g['production'],g['qc'],g['qa'],g['progress']] for g in snap['groups']]))
        if snap['employees']:sections.append(('ERP assignments',['Employee','Stage','Unit','Planned','Completed'],[[e['name'],e['stage'],e['unit'],e['total'],e['done']] for e in snap['employees']]))
        if payload['tasks']:sections.append(('Tasks',['Task','Employee','Deadline','Status'],[[t['title'],t['employee_name'],str(t['due_date']),t['status']] for t in payload['tasks']]))
    out=BytesIO()
    if fmt=='xlsx':
        from openpyxl import Workbook
        from openpyxl.styles import Font, PatternFill, Alignment
        wb=Workbook(); wb.remove(wb.active)
        for name,header,rows in sections:
            s=wb.create_sheet(name); s.append(header)
            for row in rows: s.append([("'"+v if isinstance(v,str) and v[:1] in ('=','+','-','@') else v) for v in row])
            for cell in s[1]: cell.font=Font(bold=True,color='FFFFFF'); cell.fill=PatternFill('solid',fgColor='174B82')
            for column in s.columns: s.column_dimensions[column[0].column_letter].width=30
            for row in s.iter_rows(min_row=2):
                for cell in row: cell.alignment=Alignment(wrap_text=True,vertical='top')
            s.freeze_panes='A2'
        wb.save(out); media='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    elif fmt=='pdf':
        from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer
        from reportlab.lib.styles import getSampleStyleSheet
        from reportlab.lib.pagesizes import A4
        from xml.sax.saxutils import escape
        styles=getSampleStyleSheet(); story=[Paragraph('NakshaTech | Project Completion Report',styles['Title'])]
        for name,header,rows in sections:
            story.extend([Spacer(1,10),Paragraph(name,styles['Heading2'])])
            for row in rows: story.append(Paragraph(' | '.join(escape(str(v or '')) for v in row),styles['BodyText'])); story.append(Spacer(1,4))
        SimpleDocTemplate(out,pagesize=A4).build(story); media='application/pdf'
    else: raise HTTPException(404,'Unsupported report format')
    out.seek(0); return StreamingResponse(out,media_type=media,headers={'Content-Disposition':f'attachment; filename="team-contribution-{cid}.{fmt}"'})
