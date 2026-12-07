import json
import sys
from datetime import timedelta
from pathlib import Path
from sqlalchemy import select
import server
from app.modules.operations.models import WorkPackageItem
from app.modules.team_projects.analytics import today
from fastapi.testclient import TestClient

mode=sys.argv[1] if len(sys.argv)>1 else 'mixed'
out=Path(__file__).with_name(f'client-correction-{mode}.json')
results=[]
def check(name,expected,actual):
    results.append(dict(name=name,expected=expected,actual=actual,status='PASS' if expected==actual else 'FAIL'))
    out.write_text(json.dumps(results,indent=2),encoding='utf-8')
    print(name,actual,flush=True)

try:
    with TestClient(server.fixture.app) as client:
        f=server.seed(mode)
        op='/operations/workflow/ortho'
        lc='/operations/lifecycle'
        t='/team-projects'
        pid=f['project']
        def call(who,path,data=None,status=200):
            r=client.request('POST' if data is not None else 'GET','/api'+path,json=data,headers={'Authorization':'Bearer '+f['actors'][who]['token']})
            if r.status_code!=status:
                raise RuntimeError(f'{who} {path} expected HTTP {status}: {r.status_code} {r.text}')
            return r.json()
        def stages(item,q,u):
            for who,stage,state in [('prod','production','completed'),('qc','qc','passed'),('qa','qa','passed')]:
                a=call(who,f'{op}/items/{item}/activity/start',{'stage':stage},201)
                kwargs=dict(quantity_completed=q,unit=u,finalize=True) if stage=='production' else {}
                call(who,f'{op}/activities/{a["activity_id"]}/stop',dict(status=state,**kwargs))
        call('pm',t+'/sync',{})
        contribution=call('pm',t+'/')[0]['id']
        def current():
            return call('vinod',f'{t}/contributions/{contribution}')['contribution']
        for key,q,u in [('F1','50','km'),('F2','30','km') if mode=='same' else ('F2','30000','m'),('F3','20','km')]:
            stages(f['items'][key],q,u)
        with server.fixture.SessionLocal() as db:
            package=db.get(WorkPackageItem,f['items']['F3']).work_package_id
            packages={db.get(WorkPackageItem,i).work_package_id for i in f['items'].values()}
        for package_id in sorted(packages):
            call('tl',f'{op}/work-packages/{package_id}/ready-for-delivery',{})
            call('tl',f'{op}/work-packages/{package_id}/deliver',{'remarks':'Isolated audit delivery'})
        call('pm',f'{op}/projects/{pid}/complete',{'completion_date':str(today()),'final_delivery_reference':'Isolated audit'})
        check('Original delivery still displays complete',100,current()['progress'])
        feedback=call('bd',f'{lc}/projects/{pid}/feedback-responses/manual',{'response_type':'correction','comments':'Audit: correct F3 boundary','correction_description':'Audit correction for file F3'},201)
        cycle=call('bd',f'{lc}/feedback-responses/{feedback["id"]}/classification',{'classification':'correction','remarks':'Confirmed one file'})
        check('BD correction creates actual rework cycle','REWORK_OPEN',cycle['status'])
        check('Open unresolved correction prevents false 100%',None,current()['progress'])
        rid=cycle['id']
        call('pm',f'{op}/rework-cycles/{rid}/team',{'mode':'reuse'})
        payload={'rework_of_package_id':package,'quantity':'20','quantity_unit':'km','target_date':str(today()+timedelta(days=2)),'instructions':'Correct F3 boundary',**{stage+'_user_id':f['actors'][who]['user']['id'] for stage,who in [('production','prod'),('qc','qc'),('qa','qa')]}}
        try:
            p=call('tl',f'{op}/rework-cycles/{rid}/work-packages',payload,201)
            check('Allocate requested correction package',201,201)
        except RuntimeError as exc:
            check('Allocate requested correction package',201,str(exc))
            sys.exit(0)
        with server.fixture.SessionLocal() as db:
            generated=db.scalars(select(WorkPackageItem).where(WorkPackageItem.work_package_id==p['id'])).all()
            selected=[(r.id,r.item_number,float(r.planned_quantity),r.planned_unit) for r in generated]
        if not selected:
            new=call('tl',f'{op}/work-packages/{p["id"]}/bd-feedback-files',{'files':[{'source_item_id':f['items']['F3'],'planned_quantity':'20','planned_unit':'km'}]},201)
            selected=[(new['file_ids'][0],'F3',20,'km')]
        check('Correction scope contains only the requested file',['F3'],[r[1] for r in selected])
        corrected=current()
        check('20 km correction removes only affected credit',80,corrected['progress'])
        check('Correction keeps original 100 km denominator',100000,float(corrected['automatic']['groups'][0]['total']) if corrected['automatic']['groups'] else None)
        for item,_,q,u in selected:
            stages(item,str(q),u)
        check('Completed correction restores 100%',100,current()['progress'])
finally:
    server.fixture.engine.dispose()
    server.fixture.temporary.cleanup()



