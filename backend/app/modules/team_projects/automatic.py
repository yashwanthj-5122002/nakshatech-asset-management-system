"""Read-only projection of ERP production; writes only Team Projects discovery records.
No workflow transitions, quantity changes, or employee reassignment are performed.
"""
from collections import defaultdict
from datetime import date
from decimal import Decimal, ROUND_DOWN
import os
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from app.core.departments import SUPPORTED_DEPARTMENTS, department_for_pm_role
from app.models.entities import User
from app.modules.finance.models import FinanceProject
from app.modules.employee_portal.models import EmployeeMaster
from app.modules.operations.models import (ProjectWorkflow, ProjectWorkstream, OrthoProjectProfile, OrthoWorkPackage, WorkPackageItem, WorkPackageItemActivity)
from app.modules.operations.lifecycle_models import ProjectReworkCycle
from app.modules.operations.uom import normalize_quantity
from .models import Project, Contribution, Audit, InternalTask
from .analytics import today

TRACKABLE = set(SUPPORTED_DEPARTMENTS) | {'software_team'}
NO_DEADLINE = date.max  # storage compatibility only; never shown as an actual deadline
WEIGHTS = (Decimal(70), Decimal(20), Decimal(10))
FILE_LEVEL = {'not_started':0,'in_progress':0,'production_completed':1,'qc_passed':2,'qa_passed':3,'delivered':3,'qc_rejected':0,'qa_rejected':0}
PACKAGE_LEVEL = {'not_started':0,'production':0,'production_rework':0,'qc':1,'qa':2,'delivery_ready':3,'delivered':3}
ASSIGNED = {'pm_assigned','team_assigned','in_progress','finance_closure_pending','closed','delivered','submitted_to_client','client_accepted','client_feedback_pending','client_feedback_received','invoice_raised','payment_received','billing_pending'}

def enabled():
    return os.getenv('TEAM_PROJECTS_AUTO_PROGRESS','false').strip().lower() in {'1','true','yes','on'}

def pct(n,d):
    if not d: return None
    # Never round 99.999... to 100: 100 is reserved for genuinely finished work.
    return float((Decimal(n)*100/Decimal(d)).quantize(Decimal('.01'),rounding=ROUND_DOWN))

def assigned_workflow(w):
    status=(w.status or "").strip().lower()
    return bool(w.pm_assigned_at or w.team_assigned_at or status in ASSIGNED or status.startswith("rework_"))

def owner_department(db,pid):
    wf=db.get(ProjectWorkflow,pid)
    if wf and wf.performing_department_code in TRACKABLE:
        return wf.performing_department_code if assigned_workflow(wf) else None
    # Legacy package schema has no department foreign key. Only use the profile's
    # explicit PM role when no modern workflow exists.
    profile=db.get(OrthoProjectProfile,pid)
    pm=db.get(User,profile.project_manager_user_id) if profile and profile.project_manager_user_id else None
    return department_for_pm_role(pm.role) if pm else None

def candidates(db,access):
    """Authoritative technical PM assignment or active workstream, never travel assignments."""
    out={}
    for w in db.scalars(select(ProjectWorkflow).join(FinanceProject,FinanceProject.id==ProjectWorkflow.project_id).where(FinanceProject.is_active.is_(True))).all():
        status=(w.status or '').strip().lower()
        if w.performing_department_code in TRACKABLE and assigned_workflow(w):
            if access.can_monitor(w.performing_department_code): out[(w.project_id,w.performing_department_code)]=(w.pm_assigned_at or w.team_assigned_at or w.created_at,w.scope_text,w.priority)
    for w in db.scalars(select(ProjectWorkstream).join(FinanceProject,FinanceProject.id==ProjectWorkstream.project_id).where(ProjectWorkstream.is_active.is_(True),FinanceProject.is_active.is_(True))).all():
        if w.department_code in TRACKABLE and access.can_monitor(w.department_code): out.setdefault((w.project_id,w.department_code),(w.created_at,w.notes,'medium'))
    for p in db.scalars(select(OrthoProjectProfile).join(FinanceProject,FinanceProject.id==OrthoProjectProfile.project_id).where(FinanceProject.is_active.is_(True),OrthoProjectProfile.project_manager_user_id.is_not(None))).all():
        if db.get(ProjectWorkflow,p.project_id): continue
        d=owner_department(db,p.project_id)
        if d and access.can_monitor(d): out.setdefault((p.project_id,d),(p.created_at,p.scope_text,'medium'))
    return out

def sync(db,access):
    """Idempotent system discovery. Finance row lock serializes concurrent discovery and manual links."""
    found=candidates(db,access); created=0
    # One lookup per refresh, not one lookup per already-linked project.
    linked = set(db.execute(
        select(Project.existing_project_id, Contribution.department_code)
        .join(Contribution, Contribution.project_id == Project.id)
        .where(Project.kind == 'client')
    ).all()) if found else set()
    for (pid,dept),(assigned,scope,priority) in sorted(found.items()):
        if (pid, dept) in linked: continue
        f=db.scalar(select(FinanceProject).where(FinanceProject.id==pid,FinanceProject.is_active.is_(True)).with_for_update())
        if not f: continue
        # Recheck under the same lock as the existing link-client endpoint.
        p=db.scalar(select(Project).where(Project.existing_project_id==pid))
        try:
            with db.begin_nested():
                if not p:
                    p=Project(kind='client',existing_project_id=pid,owner_department_code=dept,created_by=access.user_id);db.add(p);db.flush()
                if db.scalar(select(Contribution.id).where(Contribution.project_id==p.id,Contribution.department_code==dept)): continue
                start=f.start_date or (assigned.date() if assigned else today())
                due=f.end_date if f.end_date and f.end_date>=start else NO_DEADLINE
                c=Contribution(project_id=p.id,department_code=dept,scope=scope or 'Automatically linked from ERP project assignment.',priority=priority if priority in {'low','medium','high','critical'} else 'medium',start_date=start,due_date=due,created_by=access.user_id)
                db.add(c);db.flush()
                db.add(Audit(contribution_id=c.id,actor_id=access.user_id,action='auto_discovered',details='Automatically linked from existing ERP department assignment; no ERP master record changed.'))
            created+=1
        except IntegrityError:
            # Another request may have inserted it; fail rather than hide an unrelated DB error.
            if not db.scalar(select(Contribution.id).join(Project,Project.id==Contribution.project_id).where(Project.existing_project_id==pid,Contribution.department_code==dept)): raise
    db.commit()
    return {'created':created,'assigned':len(found)}

def packages_for(db,c):
    p=db.get(Project,c.project_id)
    if not p or p.kind!='client' or owner_department(db,p.existing_project_id)!=c.department_code: return []
    return db.scalars(select(OrthoWorkPackage).where(OrthoWorkPackage.project_id==p.existing_project_id).order_by(OrthoWorkPackage.id)).all()

def item_rows(db,packages):
    if not packages:return {}
    out=defaultdict(list)
    for i in db.scalars(select(WorkPackageItem).where(WorkPackageItem.work_package_id.in_([p.id for p in packages])).order_by(WorkPackageItem.id)).all(): out[i.work_package_id].append(i)
    return out

def source_units(p,items):
    # If a package has physical-file records, never fall back to the parent area
    # even if every file was deactivated. Parent + children would double count.
    if items:
        return [(i.item_number,i.planned_quantity,i.planned_unit,FILE_LEVEL.get(i.status),i) for i in items if i.is_active]
    return [('@package',p.area,p.area_unit,PACKAGE_LEVEL.get(p.current_stage),p)]

def normalized(q,u):
    if q is None or not u or not str(u).strip(): return None
    q=Decimal(str(q))
    if not q.is_finite() or q<=0: return None
    # ERP uom canonical base units; opaque units only combine with identical tokens.
    return normalize_quantity(q,u)

def stage_group(rows):
    groups={}; invalid=0; count=0; all_done=True
    for key,q,u,level,source in rows:
        count+=1; n=normalized(q,u)
        if n is None or level is None:
            invalid+=1; all_done=False; continue
        qty,kind=n
        g=groups.setdefault(kind,{'total':Decimal(0),'production':Decimal(0),'qc':Decimal(0),'qa':Decimal(0)})
        g['total']+=qty
        for step,name in enumerate(('production','qc','qa'),1):
            if level>=step: g[name]+=qty
        if level!=3: all_done=False
    output=[]
    for kind,g in sorted(groups.items()):
        weighted=sum(w*g[s] for w,s in zip(WEIGHTS,('production','qc','qa')))
        unit={'distance':'m','area':'sq.m','time':'hour'}.get(kind,kind.split(':',1)[-1])
        output.append(dict(unit=unit,**{k:format(v,'f') for k,v in g.items()},progress=pct(weighted,g['total']*100)))
    value=output[0]['progress'] if len(output)==1 and not invalid else (100.0 if count and all_done and not invalid else None)
    note=''
    if invalid: note=f'{invalid} work item(s) have missing/zero quantity, unit or unknown workflow state. Correct the ERP source records.'
    elif not count: note='No active planned work quantities yet.'
    elif len(output)>1 and value is None: note='Mixed measurement units: progress shown separately for each compatible unit group. No arbitrary combined percentage.'
    return value,output,note,count

def client_snapshot(db,c):
    p=db.get(Project,c.project_id)
    base={'mode':'quantity','progress':None,'groups':[],'employees':[],'items':0,'note':'','completed_on':None}
    if owner_department(db,p.existing_project_id)!=c.department_code:
        return base|{'note':'No authoritative department-to-file mapping for this contribution. Existing workflow packages are not copied into another department.'}
    f=db.get(FinanceProject,p.existing_project_id)
    if not f or not f.is_active:
        return base|{'note':'ERP project is inactive; current work is not included.'}
    packages=packages_for(db,c); items=item_rows(db,packages)
    cycles={r.id:r for r in db.scalars(select(ProjectReworkCycle).where(ProjectReworkCycle.project_id==p.existing_project_id)).all()}
    canonical={}; pending=[]; ambiguous=[]
    # Original work and approved additional scope count as planned quantity.
    # Client corrections replace matching original file states, never add a second denominator.
    for pack in packages:
        cyc=cycles.get(pack.rework_cycle_id)
        if pack.rework_cycle_id and cyc is None:
            ambiguous.append('Unknown rework cycle');continue
        if cyc and cyc.cycle_type!='APPROVED_CHANGE_REQUEST':
            pending.append((pack,cyc));continue
        for number,q,u,level,obj in source_units(pack,items.get(pack.id,[])):
            canonical[(pack.id,number)]=(number,q,u,level,obj)
    for pack,cyc in sorted(pending,key=lambda x:(x[1].cycle_number,x[0].id)):
        src=pack.rework_of_package_id
        if not src:
            ambiguous.append('Correction package missing source link');continue
        rows=source_units(pack,items.get(pack.id,[])); matches=0
        for number,q,u,level,obj in rows:
            key=(src,number); old=canonical.get(key)
            if old is None or normalized(q,u)!=normalized(old[1],old[2]):
                ambiguous.append('Correction files or quantities do not match original scope');continue
            canonical[key]=(number,old[1],old[2],level,obj);matches+=1
        if not matches: ambiguous.append('Correction package has no matching active work')
    for cyc in cycles.values():
        if str(cyc.status).lower() in {'rework_open','rework_production','rework_qc','rework_qa'} and not any(pack.rework_cycle_id==cyc.id for pack in packages):
            ambiguous.append('Active rework or change request has no allocated work yet')
    rows=list(canonical.values()); value,groups,note,count=stage_group(rows)
    # Existing physical-file assignments (not another assignment table). For each stage,
    # totals are separate by compatible UOM, and count every physical unit at most once.
    staff=defaultdict(lambda:defaultdict(lambda:[Decimal(0),Decimal(0),0,0]))
    for number,q,u,level,obj in rows:
        n=normalized(q,u)
        if n is None or level is None: continue
        qty,kind=n
        for step,stage in enumerate(('production','qc','qa'),1):
            uid=getattr(obj,stage+'_user_id',None)
            if uid:
                a=staff[uid][(stage,kind)]; a[0]+=qty;a[2]+=1
                if level>=step:a[1]+=qty;a[3]+=1
    masters={m.linked_user_id:m for m in db.scalars(select(EmployeeMaster).where(EmployeeMaster.linked_user_id.in_(list(staff)),EmployeeMaster.department_code==c.department_code)).all()} if staff else {}
    employees=[]
    for uid,stage_map in sorted(staff.items()):
        m=masters.get(uid)
        if not m: continue  # never expose another department's personnel via this contribution
        for (stage,kind),(total,done,assigned,finished) in sorted(stage_map.items()):
            employees.append(dict(employee_id=m.id,name=m.employee_name,stage=stage,unit={'distance':'m','area':'sq.m','time':'hour'}.get(kind,kind.split(':',1)[-1]),total=format(total,'f'),done=format(done,'f'),assigned=assigned,finished=finished,progress=pct(done,total)))
    if ambiguous: value=None; note='; '.join(sorted(set(ambiguous)))+'. Overall percentage withheld to avoid duplicate or incorrect quantity.'
    last=None
    if value==100:
        # Prefer actual QA approval time; old imported items may only have a last-update timestamp.
        item_ids=[obj.id for _,_,_,_,obj in rows if isinstance(obj,WorkPackageItem)]
        qa_times={}
        if item_ids:
            from sqlalchemy import func
            qa_times=dict(db.execute(select(WorkPackageItemActivity.work_package_item_id,func.max(WorkPackageItemActivity.ended_at)).where(WorkPackageItemActivity.work_package_item_id.in_(item_ids),WorkPackageItemActivity.stage=='qa',WorkPackageItemActivity.status=='passed').group_by(WorkPackageItemActivity.work_package_item_id)).all())
        dates=[]
        for _,_,_,_,obj in rows:
            stamp=(qa_times.get(obj.id) if isinstance(obj,WorkPackageItem) else obj.qa_submitted_at) or obj.updated_at
            if stamp:dates.append(stamp.date())
        last=max(dates,default=None)
    return base|dict(progress=value,groups=groups,employees=employees,items=count,note=note,completed_on=last)

def snapshot(db,c):
    p=db.get(Project,c.project_id)
    if p.kind=='client':return client_snapshot(db,c)
    tasks=db.scalars(select(InternalTask).where(InternalTask.contribution_id==c.id,InternalTask.status!='cancelled')).all()
    done=[t for t in tasks if t.status=='completed'];value=pct(len(done),len(tasks))
    return dict(mode='tasks',progress=value,groups=[],employees=[],items=len(tasks),completed_tasks=len(done),note='' if tasks else 'Add assigned tasks to calculate progress automatically.',completed_on=max((t.completed_at.date() for t in done if t.completed_at),default=None) if value==100 else None)

def project_view(db,c,raw):
    if not enabled():return raw|{'due_date':'' if c.due_date==NO_DEADLINE else c.due_date}
    s=snapshot(db,c); val=s['progress']
    # Keep the original manual values/status on disk for rollback and history. Only
    # the Team Projects display is derived; actual project delivery is unchanged.
    status='cancelled' if c.status=='cancelled' else 'completed' if val==100 else 'on_hold' if c.status=='on_hold' else 'active'
    return raw|dict(progress=val,status=status,stored_status=c.status,completed_on=s['completed_on'] if status=='completed' else None,due_date='' if c.due_date==NO_DEADLINE else c.due_date,automatic=s,overdue=status in {'active','on_hold'} and c.due_date!=NO_DEADLINE and c.due_date<today())
