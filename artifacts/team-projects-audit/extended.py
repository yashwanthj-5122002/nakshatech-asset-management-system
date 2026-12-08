import json
from datetime import timedelta
from pathlib import Path
from sqlalchemy import select
import server
from app.modules.operations.models import ProjectWorkstream, WorkPackageItem
from app.modules.team_projects.analytics import today
from app.modules.employee_portal.models import EmployeeMaster
from fastapi.testclient import TestClient


results=[]
out=Path(__file__).with_name('extended-results.json')
def check(n,e,a):
    row=dict(name=n,expected=e,actual=a,status='PASS' if e==a else 'FAIL')
    results.append(row)
    out.write_text(json.dumps(results,indent=2),encoding='utf-8')
    print(row,flush=True)
def call(role, path, method='GET', data=None, status=200):
    response=client.request(method,'/api/team-projects'+path,headers={'Authorization':'Bearer '+f['actors'][role]['token']},json=data)
    assert response.status_code==status,(role,path,response.status_code,response.text)
    return response.json()
def change_source(edit):
    with server.fixture.SessionLocal() as db:
        item=db.get(WorkPackageItem,f['items']['F3'])
        edit(item)
        db.commit()
with TestClient(server.fixture.app) as client:
    f=server.seed()
    call('pm','/sync','POST',{})
    row=call('pm','/')[0]
    p='/contributions/'+str(row['id'])
    def observed():
        return call('vinod',p)['contribution']
    # Inject legacy source-data omissions only. No simulated stage completion.
    change_source(lambda i:setattr(i,'planned_quantity',None))
    check('Missing quantity withholds progress',None,observed()['progress'])
    from decimal import Decimal
    change_source(lambda i:setattr(i,'planned_quantity',Decimal('20.125')))
    check('Exact decimal input in base metres',100125.0,float(observed()['automatic']['groups'][0]['total']))
    change_source(lambda i:[setattr(i,k,None) for k in ('production_user_id','qc_user_id','qa_user_id')])
    unassigned=observed()['automatic']
    check('Valid unassigned planned scope remains in denominator',100125.0,float(unassigned['groups'][0]['total']))
    check('Unassigned scope not attributed to employees',[80000.0]*3,[float(e['total']) for e in unassigned['employees']])
    with server.fixture.SessionLocal() as db:
        uid=f['actors']['civil_manager']['user']['id']
        db.add(ProjectWorkstream(project_id=f['project'],department_code='civil',project_manager_user_id=uid,is_active=True,created_by_id=uid,updated_by_id=uid))
        bd=f['actors']['bd_leader']['user']
        db.add(EmployeeMaster(access_card_no='bd-audit',access_card_no_normalized='bd-audit',employee_number='bd-audit',employee_number_normalized='bd-audit',employee_name='BD Audit employee',phone='000',phone_normalized='000',department_raw='Business Development',department_code='bd',designation_raw='Test',email=bd['email'],email_normalized=bd['email'],employment_status='active',linked_user_id=bd['id'],source_batch_id='test'))
        db.commit()
    check('Second departmental workstream discovered',1,call('vinod','/sync','POST',{})['created'])
    linked=[r for r in call('vinod','/') if r['project']['name']=='TEST_AUTO_ABC']
    check('Workstream keeps single master project',1,len({r['project']['id'] for r in linked}))
    check('No false secondary progress',None,next(r for r in linked if r['department_code']=='civil')['progress'])
    check('Regular employee API denied module access',{'detail':'Team Projects access not granted'},call('prod','/access',status=403))
    common=dict(department='bd',scope='Testing',name='TEST_BD_PROJECT',start_date=str(today()-timedelta(days=10)),due_date=str(today()-timedelta(days=2)),priority='medium')
    internal=call('bd_manager','/internal','POST',common)
    bp='/contributions/'+str(internal['id'])
    def bdview():
        return call('hr',bp)['contribution']
    check('Overdue project flagged',[True,'active'],[bdview()['overdue'],bdview()['status']])
    hold=call('bd_manager',bp+'/transition','POST',dict(action='hold',reason='Audit',version=internal['version']))
    check('On-hold overdue project flagged',[True,'on_hold'],[bdview()['overdue'],bdview()['status']])
    future=str(today()+timedelta(days=7))
    updated=call('bd_manager',bp,'PATCH',dict(department='bd',scope='Audit extension',start_date=common['start_date'],due_date=future,priority='medium',version=hold['version']))
    check('Deadline extension clears overdue for oversight',[False,future],[bdview()['overdue'],bdview()['due_date']])
    employee=call('bd_manager','/employees?department=bd')[0]['id']
    task=call('bd_manager',bp+'/tasks','POST',dict(title='BD audit task',employee_id=employee,due_date=future))
    check('BD assigned task starts at 0%',0,bdview()['progress'])
    call('bd_leader','/my-tasks/'+str(task['id']),'PATCH',dict(version=task['version'],status='completed'))
    check('BD assignee completion rises to 100%',[100,'completed',False],[bdview()['progress'],bdview()['status'],bdview()['overdue']])
server.fixture.engine.dispose()
server.fixture.temporary.cleanup()

