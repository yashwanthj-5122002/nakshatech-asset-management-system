"""Isolated integration tests. Never connect to the live ERP database."""
import os, sys, tempfile
from pathlib import Path
from datetime import timedelta
from decimal import Decimal
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
with tempfile.TemporaryDirectory(prefix='team-auto-test-') as tmp:
    os.environ.update(DATABASE_URL='sqlite+pysqlite:///'+str(Path(tmp)/'test.sqlite3'),TEAM_PROJECTS_ENABLED='true',TEAM_PROJECTS_AUTO_PROGRESS='true',ENVIRONMENT='development',APP_ENV='development')
    from fastapi import FastAPI, Depends, Header
    from fastapi.testclient import TestClient
    from sqlalchemy import select, func
    from app.core.database import Base, engine, SessionLocal, get_db
    from app.api.dependencies import CurrentAuth, get_current_auth
    from app.models.entities import User, utc_now
    from app.modules.finance.models import FinanceClient, FinanceProject
    from app.modules.employee_portal.models import EmployeeMaster
    from app.modules.hrms.models import HRHoliday, HRLeavePolicy
    from app.modules.operations.models import ProjectWorkflow, ProjectWorkstream, OrthoProjectProfile, OrthoWorkPackage, WorkPackageItem, WorkPackageItemActivity, OrthoWorkSession
    from app.modules.operations.lifecycle_models import ProjectReworkCycle, ProjectFeedbackResponse, ProjectFeedbackRequest
    from app.modules.team_projects.models import Project, Contribution, Grant, InternalTask
    from app.modules.team_projects.migrate import TABLES
    from app.modules.team_projects.router import router
    from app.modules.team_projects.automatic import stage_group, source_units
    from app.modules.team_projects.analytics import today
    from types import SimpleNamespace as S
    Base.metadata.create_all(engine,tables=[x.__table__ for x in [User,FinanceClient,FinanceProject,EmployeeMaster,HRHoliday,HRLeavePolicy,ProjectWorkflow,ProjectWorkstream,OrthoProjectProfile,OrthoWorkPackage,WorkPackageItem,WorkPackageItemActivity,OrthoWorkSession,ProjectFeedbackRequest,ProjectFeedbackResponse,ProjectReworkCycle]]+TABLES)
    ids={}; emps={}; now=today(); start=now-timedelta(days=2); due=now+timedelta(days=15)
    with SessionLocal() as db:
        for key,email,role,dept in [('lidar','lidar@nakshatech.com','lidar','lidar'),('civil','civil@nakshatech.com','civil','civil'),('emp','emp@example.test','employee','lidar'),('software','software.team@nakshatech.com','software_team','software_team'),('swemp','swemp@example.test','employee','software_team'),('management','vinod@nakshatech.com','management','management'),('hr','hr@nakshatech.com','hr','hr'),('badsoftware','fake-software@example.test','software_team','software_team')]:
            u=User(email=email,full_name=key,password_hash='test',role=role,department=dept,is_active=True,account_status='active');db.add(u);db.flush();ids[key]=u.id
            if key in ('emp','swemp','civil'):
                m=EmployeeMaster(access_card_no=key,access_card_no_normalized=key,employee_number=key,employee_number_normalized=key,employee_name=key,phone='000',phone_normalized='000',department_raw=dept,department_code=dept,designation_raw='Test',email=email,email_normalized=email,employment_status='active',linked_user_id=u.id,source_batch_id='test');db.add(m);db.flush();emps[key]=m.id
            if key in ('lidar','civil','software','badsoftware'):
                db.add(Grant(user_id=u.id,department_code=dept,permission='manager'))
            if key in ('software','badsoftware'):db.add(Grant(user_id=u.id,department_code='*',permission='oversight'))
        f=FinanceProject(project_code='AUTO-ABC',project_name='ABC',is_active=True,start_date=start,end_date=due);db.add(f);db.flush();fid=f.id
        db.add(ProjectWorkflow(project_id=fid,bd_owner_user_id=ids['lidar'],status='in_progress',performing_department_code='lidar',pm_assigned_at=utc_now(),created_by_id=ids['lidar'],updated_by_id=ids['lidar']))
        db.add(OrthoProjectProfile(project_id=fid,project_manager_user_id=ids['lidar'],created_by_id=ids['lidar']));db.flush()
        p=OrthoWorkPackage(project_id=fid,package_code='ABC',package_name='Area',area=Decimal('10'),area_unit='km',created_by_id=ids['lidar']);db.add(p);db.flush();pkgid=p.id
        # Deliberately unequal work sizes and compatible but different UOM: 2 km + 3000 m.
        for no,q,u in [('F1','2','km'),('F2','3000','m')]:
            db.add(WorkPackageItem(project_id=fid,work_package_id=pkgid,item_number=no,planned_quantity=Decimal(q),planned_unit=u,production_user_id=ids['emp'],qc_user_id=ids['emp'],qa_user_id=ids['emp'],status='not_started',created_by_id=ids['lidar']))
        db.add(ProjectWorkstream(project_id=fid,department_code='civil',project_manager_user_id=ids['civil'],is_active=True,created_by_id=ids['civil'],updated_by_id=ids['civil']))
        draft=FinanceProject(project_code='DRAFT',project_name='Unassigned draft',is_active=True);db.add(draft);db.flush();db.add(ProjectWorkflow(project_id=draft.id,bd_owner_user_id=ids['lidar'],status='draft',performing_department_code='lidar',created_by_id=ids['lidar'],updated_by_id=ids['lidar']))
        db.commit()
    app=FastAPI();app.include_router(router)
    def auth(x_test_user:str=Header(),db=Depends(get_db)):
        u=db.get(User,ids[x_test_user]);return CurrentAuth(u,{'role':u.role},None)
    app.dependency_overrides[get_current_auth]=auth;client=TestClient(app);checks=0
    def req(method,path,user='lidar',payload=None,status=200):
        global checks
        r=client.request(method,'/team-projects'+path,headers={'X-Test-User':user},json=payload)
        assert r.status_code==status,(method,path,user,r.status_code,r.text[:1000]);checks+=1;return r
    req('GET','/access','emp',status=403);req('GET','/access','badsoftware',status=403)
    assert req('GET','/access','software').json()['departments']=={'software_team':'manager'}
    assert req('POST','/sync','management').json()['created']==2
    assert req('POST','/sync','lidar').json()['created']==0
    assert req('POST','/sync','hr').json()['created']==0
    allrows=req('GET','/','software').json();assert len(allrows)==2 and len({r['project']['id'] for r in allrows})==1
    cid=next(r['id'] for r in allrows if r['department_code']=='lidar');other=next(r for r in allrows if r['department_code']=='civil');assert other['progress'] is None
    assert len(req('GET','/','lidar').json())==1
    req('GET',f'/contributions/{cid}','civil',status=404)
    req('PATCH',f'/contributions/{cid}/progress','lidar',{'progress':100,'version':1},409)
    def change(first,second,unit2=None):
        with SessionLocal() as db:
            fs=db.scalars(select(WorkPackageItem).where(WorkPackageItem.work_package_id==pkgid).order_by(WorkPackageItem.id)).all();fs[0].status=first;fs[1].status=second
            if unit2:fs[1].planned_unit=unit2
            db.commit()
    def view(expected,user='management'):
        data=req('GET',f'/contributions/{cid}',user).json()['contribution'];assert data['progress']==expected,(expected,data);return data
    view(0);change('production_completed','not_started');view(28)
    change('production_completed','production_completed');view(70)
    change('qc_passed','qc_passed');view(90)
    change('qa_passed','qc_passed');view(94)
    change('qa_passed','qa_passed');assert view(100)['status']=='completed'
    assert req('GET',f'/contributions/{cid}/report/xlsx','hr').content[:2]==b'PK'
    assert req('GET',f'/contributions/{cid}/report/pdf','management').content.startswith(b'%PDF')
    change('qa_rejected','qa_passed');assert view(60)['status']=='active'
    change('production_completed','qa_passed');view(88)
    change('qc_passed','qa_passed');view(96)
    change('qc_passed','qa_passed','sq.m');assert len(view(None)['automatic']['groups'])==2
    change('qc_passed','qa_passed','m');view(96)
    req('PATCH',f'/contributions/{cid}','software',{'department':'lidar','scope':'not mine','start_date':str(start),'due_date':str(due),'priority':'medium','version':1},403)
    updated=req('PATCH',f'/contributions/{cid}','lidar',{'department':'lidar','scope':'new scope','start_date':str(start),'due_date':str(due+timedelta(days=1)),'priority':'medium','version':1}).json();assert updated['due_date']==str(due+timedelta(days=1))
    assert len(view(96)['automatic']['employees'])==3
    common={'department':'software_team','scope':'Internal','start_date':str(start),'due_date':str(due),'priority':'medium','name':'Software task project'}
    internal=req('POST','/internal','software',common).json();ic=internal['id']
    def iv(expected):
        d=req('GET',f'/contributions/{ic}','hr').json()['contribution'];assert d['progress']==expected,(expected,d);return d
    iv(None);task={'title':'Implement feature','employee_id':emps['swemp'],'due_date':str(due)}
    req('POST',f'/contributions/{ic}/tasks','software',{**task,'employee_id':emps['emp']},422)
    req('POST',f'/contributions/{ic}/tasks','hr',task,403)
    t=req('POST',f'/contributions/{ic}/tasks','software',task).json();req('POST',f'/contributions/{ic}/tasks','software',{**task,'title':'Verify feature'});iv(0)
    assert len(req('GET','/my-tasks','swemp').json())==2
    assert req('GET','/my-tasks','emp').json()==[]
    req('PATCH',f'/my-tasks/{t["id"]}','emp',{'version':1,'status':'completed'},404)
    req('GET','/my-tasks','hr',status=403)
    req('PATCH',f'/my-tasks/{t["id"]}','swemp',{'version':1,'status':'completed'});iv(50)
    req('PATCH',f'/contributions/{ic}/tasks/{t["id"]}','software',{**task,'version':2,'status':'pending'},422)
    req('PATCH',f'/contributions/{ic}/tasks/{t["id"]}','software',{**task,'version':2,'status':'pending','reason':'Regression'});iv(0)
    ts=req('GET',f'/contributions/{ic}','software').json()['tasks']
    for t in ts:req('PATCH',f'/contributions/{ic}/tasks/{t["id"]}','software',{'title':t['title'],'employee_id':t['employee_id'],'due_date':t['due_date'],'version':t['version'],'status':'completed'})
    assert iv(100)['status']=='completed'
    req('POST',f'/contributions/{ic}/tasks','software',{**task,'title':'New scope'});assert iv(66.66)['status']=='active'
    # Real separate client-correction package: identical physical item numbers and quantities
    # replace only the source items; original planned quantities never double.
    change('qa_passed','qa_passed');view(100)
    with SessionLocal() as db:
        feedback=ProjectFeedbackResponse(project_id=fid,response_type='negative',source='bd_manual');db.add(feedback);db.flush()
        cy=ProjectReworkCycle(project_id=fid,cycle_number=1,source_feedback_response_id=feedback.id,status='REWORK_OPEN',correction_scope='Correct original scope',opened_by_id=ids['lidar']);db.add(cy);db.flush();cycleid=cy.id;db.commit()
    view(None)
    with SessionLocal() as db:
        cy=db.get(ProjectReworkCycle,cycleid);cy.status='REWORK_PRODUCTION'
        pack=OrthoWorkPackage(project_id=fid,package_code='ABC',package_name='Correction',area=Decimal(5),area_unit='km',rework_cycle_id=cycleid,rework_of_package_id=pkgid,created_by_id=ids['lidar']);db.add(pack);db.flush();correctionid=pack.id
        for no,q,u in [('F1','2','km'),('F2','3000','m')]:db.add(WorkPackageItem(project_id=fid,work_package_id=pack.id,item_number=no,planned_quantity=Decimal(q),planned_unit=u,production_user_id=ids['emp'],qc_user_id=ids['emp'],qa_user_id=ids['emp'],status='not_started',created_by_id=ids['lidar']))
        db.commit()
    result=view(0);assert result['automatic']['groups'][0]['total']=='5000.000' and result['automatic']['items']==2
    with SessionLocal() as db:
        rows=db.scalars(select(WorkPackageItem).where(WorkPackageItem.work_package_id==correctionid)).all()
        for row in rows:row.status='qa_passed'
        db.commit()
    view(100)
    with SessionLocal() as db:
        row=db.scalar(select(WorkPackageItem).where(WorkPackageItem.work_package_id==correctionid).limit(1));row.planned_quantity+=Decimal(1);db.commit()
    view(None)
    # Explicit no-data/mixed units and no rounded-up 100%.
    assert stage_group([('a',Decimal('9999999'),'m',3,None),('b',Decimal('1'),'m',2,None)])[0]==99.99
    assert stage_group([('a',Decimal('1'),'km',3,None),('b',Decimal('1'),'sq.m',3,None)])[0]==100
    assert stage_group([('a',None,'km',3,None)])[0] is None
    with SessionLocal() as db:
        assert db.get(ProjectWorkflow,fid).status=='in_progress'
        assert db.get(FinanceProject,fid).end_date==due
        assert db.scalar(select(func.count(Project.id)).where(Project.existing_project_id==fid))==1
        assert db.scalar(select(func.count(WorkPackageItem.id)))==4
        assert db.get(Contribution,cid).progress==0 # no automatic overwrite of legacy/manual value
    client.close()
    engine.dispose()
    print(f'PASS: {checks} automatic HTTP checks plus quantity, rework, task, mixed-unit, scope, report and legacy-data assertions.')
