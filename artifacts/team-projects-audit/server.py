import importlib.util
from pathlib import Path
from datetime import timedelta
import os
import sys
root = Path(__file__).resolve().parents[2]
os.environ.update(TEAM_PROJECTS_ENABLED='true', TEAM_PROJECTS_AUTO_PROGRESS='true')
spec = importlib.util.spec_from_file_location('browser_fixture', root/'backend/tests/browser_server.py')
fixture = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixture)
from app.modules.team_projects.models import Grant
from app.modules.team_projects.analytics import today
from app.modules.employee_portal.models import EmployeeMaster
from test_production_file_tracking_v8_2 import make_user
from app.models.entities import User

def account(db,email,role,department):
    u=db.query(User).filter_by(email=email).first()
    if u is None:
        return make_user(db,email,role,department)
    u.role,u.department,u.is_active,u.account_status=role,department,True,'active'
    return u

@fixture.app.post('/__test__/team-audit')
def seed(mode: str = 'mixed'):
    with fixture.SessionLocal() as db:
        ctx = fixture.setup_project(db, 'TEST_AUTO_ABC')
        ctx['project'].project_name = 'TEST_AUTO_ABC'
        ctx['project'].start_date = today() - timedelta(days=2)
        ctx['project'].end_date = today() + timedelta(days=5)
        rows = [['LOT','CODE','AREA',n,q,u,''] for n,q,u in [('F1',50,'km'),('F2',30000,'m'),('F3',20,'km')]]
        if mode=='same':
            rows[1][4:6]=[30,'km']
        if mode=='split':
            rows[2][1:3]=['CODE3','AREA3']
        fixture.import_master(db, ctx, fixture.xlsx_bytes(fixture.MASTER_HEADERS,rows))
        items = fixture.items_of(db,ctx)
        for pkg in fixture.packages_of(db,ctx):
            fixture.assign_all(db,ctx,pkg,[i.id for i in items if i.work_package_id==pkg.id])
        people = dict(ctx['team'], pm=ctx['pm'], bd=ctx['bd'])
        people['software'] = account(db,'software.team@nakshatech.com','software_team','software_team')
        people['hr'] = account(db,'hr@nakshatech.com','hr','hr')
        for n in ('vinod','chethan'):
            people[n] = account(db,f'{n}@nakshatech.com','management','management')
        dept_roles = [('civil','civil'),('ortho','Orthophoto'),('mobile_mapping','mobile_mapping'),('laser_scanning','laser_scanning'),('bd','Business Development'),('drone','drone')]
        for code,dept in dept_roles:
            for perm in ('manager','leader'):
                key=f'{code}_{perm}'
                people[key]=make_user(db,f'{key}@example.test',('drone' if code=='drone' else 'employee'),dept)
                db.add(Grant(user_id=people[key].id,department_code=code,permission=perm))
        for n in ('prod','qc','qa'):
            user=people[n]
            existing=db.query(EmployeeMaster).filter_by(linked_user_id=user.id).first()
            if not existing:
                db.add(EmployeeMaster(access_card_no=n,access_card_no_normalized=n,employee_number=n,employee_number_normalized=n,employee_name=n,phone='000',phone_normalized='000',department_raw='LiDAR',department_code='lidar',designation_raw='Test',email=user.email,email_normalized=user.email,employment_status='active',linked_user_id=user.id,source_batch_id='test'))
            k='sw_'+n
            people[k]=make_user(db,f'{k}@example.test','employee','software_team')
            user=people[k]
            db.add(EmployeeMaster(access_card_no=k,access_card_no_normalized=k,employee_number=k,employee_number_normalized=k,employee_name=k,phone='000',phone_normalized='000',department_raw='Software Development',department_code='software_team',designation_raw='Test',email=user.email,email_normalized=user.email,employment_status='active',linked_user_id=user.id,source_batch_id='test'))
        for k,d,p in [('software','*','oversight'),('software','software_team','manager'),('pm','lidar','manager'),('tl','lidar','leader')]:
            db.add(Grant(user_id=people[k].id,department_code=d,permission=p))
        db.flush()
        result = dict(project=ctx['project'].id, items={i.item_number:i.id for i in items}, start=str(ctx['project'].start_date), due=str(ctx['project'].end_date), actors={
            k:dict(token=fixture.create_access_token(u.email,u.role), user=dict(id=u.id,email=u.email,role=u.role,full_name=u.full_name,department=u.department))
            for k,u in people.items()})
        db.commit()
        return result

if __name__ == '__main__':
    import uvicorn
    try:
        uvicorn.run(fixture.app,host='127.0.0.1',port=38111)
    finally:
        fixture.engine.dispose()
        fixture.temporary.cleanup()




