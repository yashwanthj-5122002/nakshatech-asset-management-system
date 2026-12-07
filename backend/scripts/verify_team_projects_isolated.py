"""Isolated SQLite integration checks. Never connects to an ERP database."""
import os
import sys
import tempfile
from pathlib import Path
from datetime import datetime, timedelta, time, timezone
from decimal import Decimal
from io import BytesIO

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
with tempfile.TemporaryDirectory(prefix='team-projects-test-') as tmp:
    os.environ['DATABASE_URL']='sqlite+pysqlite:///'+str(Path(tmp)/'test.sqlite3')
    os.environ['TEAM_PROJECTS_ENABLED']='true'
    os.environ['TEAM_PROJECTS_AUTO_PROGRESS']='false'
    os.environ['ENVIRONMENT']='development'
    os.environ['APP_ENV']='development'
    from fastapi import FastAPI, Depends, Header
    from fastapi.testclient import TestClient
    from sqlalchemy import select, func
    from sqlalchemy.orm import Session
    from openpyxl import load_workbook
    from app.core.database import Base, engine, get_db, SessionLocal
    from app.api.dependencies import CurrentAuth, get_current_auth
    from app.models.entities import User
    from app.modules.finance.models import FinanceClient, FinanceProject
    from app.modules.employee_portal.models import EmployeeMaster
    from app.modules.hrms.models import HRLeavePolicy, HRHoliday
    from app.modules.operations.models import OrthoWorkSession, OrthoWorkPackage, OrthoProjectProfile, WorkPackageItemActivity, WorkPackageItem
    from app.modules.operations import lifecycle_models
    from app.modules.team_projects.router import router
    from app.modules.team_projects.migrate import TABLES
    from app.modules.team_projects.models import Grant, Project, Contribution, DailyUpdate
    from app.modules.team_projects.analytics import today, IST
    master_tables=[x.__table__ for x in [User,FinanceClient,FinanceProject,EmployeeMaster,HRLeavePolicy,HRHoliday,OrthoProjectProfile,OrthoWorkPackage,WorkPackageItem,WorkPackageItemActivity,OrthoWorkSession]]
    Base.metadata.create_all(engine,tables=master_tables+TABLES)
    ids={}; emps={}; now=today(); start=now-timedelta(days=5); due=now+timedelta(days=15)
    with SessionLocal() as db:
        for key,email,role,dept in [('manager','manager@example.test','employee','LiDAR'),('leader','leader@example.test','employee','LiDAR'),('other','other@example.test','employee','Civil'),('ordinary','ordinary@example.test','employee','LiDAR'),('software','software.team@nakshatech.com','software_team','Software Development'),('software2','other-software@example.test','software_team','Software Development'),('management','vinod@nakshatech.com','management','Management'),('hr','hr@nakshatech.com','hr','HR')]:
            u=User(email=email,full_name=key,password_hash='test-only',role=role,department=dept,is_active=True,account_status='active');db.add(u);db.flush();ids[key]=u.id
            if key in ('manager','leader','other','ordinary'):
                d='civil' if key=='other' else 'lidar'; m=EmployeeMaster(access_card_no=key,access_card_no_normalized=key,employee_number=key,employee_number_normalized=key,employee_name=key,phone='000',phone_normalized='000',department_raw=dept,department_code=d,designation_raw='Test',email=email,email_normalized=email,employment_status='active',linked_user_id=u.id,source_batch_id='test');db.add(m);db.flush();emps[key]=m.id
            if key in ('manager','leader','other','software'):
                db.add(Grant(user_id=u.id,department_code='*' if key=='software' else ('civil' if key=='other' else 'lidar'),permission='oversight' if key=='software' else ('leader' if key=='leader' else 'manager')))
        f=FinanceProject(project_code='EXISTING-1',project_name='Existing client project',is_active=True);db.add(f);db.flush(); fid=f.id;db.commit()
    app=FastAPI();app.include_router(router)
    # Substitute only authentication with known test accounts. Real DB dependencies,
    # request validation, module permissions and endpoint logic remain active.
    def test_auth(x_test_user:str=Header(),db:Session=Depends(get_db)):
        u=db.get(User,ids[x_test_user]);return CurrentAuth(u,{'role':u.role},None)
    app.dependency_overrides[get_current_auth]=test_auth
    client=TestClient(app); checks=0
    def req(method,path,user='manager',payload=None,status=200):
        global checks
        r=client.request(method,'/team-projects'+path,headers={'X-Test-User':user},json=payload)
        assert r.status_code==status,(method,path,user,r.status_code,r.text[:500]);checks+=1
        return r
    common={'department':'lidar','scope':'Project development','start_date':str(start),'due_date':str(due),'priority':'medium'}
    req('GET','/access','ordinary',status=403);req('GET','/access','software2',status=403)
    for user in ('manager','leader','other','management','hr','software'):req('GET','/access',user)
    # Catalog must include departments without projects, but cannot broaden write access.
    for user in ('management','hr','software'):
        a=req('GET','/access',user).json()
        assert a['oversight'] and not a['departments']
        assert {'software_team','drone','lidar','ortho','civil','bd'} <= {d['code'] for d in a['department_catalog']}
    a=req('GET','/access','manager').json()
    assert {d['code'] for d in a['department_catalog']}=={'lidar'}
    a=req('GET','/access','other').json()
    assert {d['code'] for d in a['department_catalog']}=={'civil'}
    os.environ['TEAM_PROJECTS_ENABLED']='false';req('GET','/access',status=404);os.environ['TEAM_PROJECTS_ENABLED']='true'
    os.environ['TEAM_PROJECTS_AUTO_PROGRESS']='false'
    c=req('POST','/internal','leader',{**common,'name':'Internal test'}).json();cid=c['id'];pid=c['project_id']
    for user in ('software','hr','management'):
        req('POST','/internal',user,{**common,'name':'Forbidden oversight creation'},403)
    req('POST','/internal',payload={**common,'name':'internal TEST'},status=409)
    req('POST',f'/{pid}/join','other',{**common,'department':'civil'});req('POST',f'/{pid}/join','other',{**common,'department':'civil'},status=409)
    req('GET',f'/contributions/{cid}','other',status=404);req('PATCH',f'/contributions/{cid}/progress','leader',{'progress':50,'version':1},403)
    req('PATCH',f'/contributions/{cid}/progress','management',{'progress':50,'version':1},403)
    req('PATCH',f'/contributions/{cid}/progress',payload={'progress':50,'version':1});req('PATCH',f'/contributions/{cid}/progress',payload={'progress':25,'version':2},status=422)
    req('POST',f'/contributions/{cid}/transition',payload={'action':'complete','reason':'Too early','version':2},status=409)
    member={'employee_id':emps['ordinary'],'responsibility':'Testing','start_date':str(start),'end_date':str(due),'allocation':60}
    mid=req('POST',f'/contributions/{cid}/members','leader',member).json()['id'];req('POST',f'/contributions/{cid}/members','leader',{**member,'employee_id':emps['other']},422)
    c2=req('POST','/link-client',payload={**common,'existing_project_id':fid}).json();cid2=c2['id'];req('POST','/link-client','other',{**common,'department':'civil','existing_project_id':fid});req('POST','/link-client',payload={**common,'existing_project_id':fid},status=409)
    req('POST',f'/contributions/{cid2}/members',payload={**member,'allocation':50},status=409);req('POST',f'/contributions/{cid2}/members',payload={**member,'allocation':40})
    daily={'work_date':str(now),'work_completed':'Test work','previous_revision':0}
    req('POST',f'/contributions/{cid}/daily','leader',daily);req('POST',f'/contributions/{cid}/daily','leader',daily,409);req('POST',f'/contributions/{cid}/daily','leader',{**daily,'previous_revision':1},422);req('POST',f'/contributions/{cid}/daily','leader',{**daily,'previous_revision':1,'reason':'Correction','work_completed':'Revised work'})
    req('POST',f'/contributions/{cid}/effort','leader',{'employee_id':emps['ordinary'],'work_date':str(now),'minutes':120,'description':'Manual effort'})
    # Two overlapping time records (package + file) are counted only once.
    with SessionLocal() as db:
        p=OrthoProjectProfile(project_id=fid,created_by_id=ids['manager']);db.add(p);db.flush()
        pack=OrthoWorkPackage(project_id=fid,package_code='P1',package_name='Package',created_by_id=ids['manager']);db.add(pack);db.flush()
        item=WorkPackageItem(work_package_id=pack.id,project_id=fid,item_number='I1',item_name='Item',created_by_id=ids['manager']);db.add(item);db.flush()
        t=datetime.combine(now,time(9),IST).astimezone(timezone.utc).replace(tzinfo=None)
        db.add(OrthoWorkSession(work_package_id=pack.id,user_id=ids['ordinary'],session_type='production',started_at=t,ended_at=t+timedelta(hours=1),duration_seconds=3600))
        db.add(WorkPackageItemActivity(project_id=fid,work_package_id=pack.id,work_package_item_id=item.id,stage='production',employee_user_id=ids['ordinary'],started_at=t,ended_at=t+timedelta(hours=1),duration_seconds=3600,status='completed'));db.commit()
    row=req('GET',f'/contributions/{cid2}').json();assert sum(x['seconds'] for x in row['effort'])==3600,row['effort']
    req('POST',f'/contributions/{cid2}/effort',payload={'employee_id':emps['ordinary'],'work_date':str(now),'minutes':60,'description':'Duplicate'},status=409)
    data=req('GET',f'/?start={start}&end={due}','management').json();assert len(data)==4 and len({r['project']['id'] for r in data})==2;assert sum(r['metrics']['seconds'] for r in data)==10800
    assert len(req('GET',f'/?start={start}&end={due}','leader').json())==2
    req('POST',f'/contributions/{cid}/members/{mid}/release','leader',{'end_date':str(now-timedelta(days=1)),'reason':'Test'},422);req('POST',f'/contributions/{cid}/members/{mid}/release','leader',{'end_date':str(now),'reason':'Allocation finished'});req('PATCH',f'/contributions/{cid}/progress',payload={'progress':100,'version':2});req('POST',f'/contributions/{cid}/transition',payload={'action':'complete','reason':'Work finished','version':3});req('POST',f'/contributions/{cid}/daily','leader',daily,409)
    x=req('GET',f'/contributions/{cid}/report/xlsx','software');assert load_workbook(BytesIO(x.content)).sheetnames==['Summary','Team','Daily updates','Actual effort'];p=req('GET',f'/contributions/{cid}/report/pdf','management');assert p.content.startswith(b'%PDF')
    req('GET',f'/contributions/{cid}/report/pdf','other',status=404)
    req('POST',f'/contributions/{cid}/transition','leader',{'action':'reopen','reason':'Review','version':4},403);req('POST',f'/contributions/{cid}/transition',payload={'action':'reopen','reason':'Review','version':4})
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(FinanceProject))==1
        assert db.scalar(select(func.count()).select_from(Project))==2
        assert db.scalar(select(func.count()).select_from(DailyUpdate))==2
        assert db.get(FinanceProject,fid).is_active
        assert db.scalar(select(Contribution).where(Contribution.project_id==pid,Contribution.department_code=='civil')).status=='active'
    print(f'PASS: {checks} HTTP checks plus database, deduplication, scope, export and interval assertions.')
    engine.dispose()
