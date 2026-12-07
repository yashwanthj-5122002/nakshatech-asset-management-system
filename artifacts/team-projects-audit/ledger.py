from pathlib import Path
import json
from collections import Counter
from xml.etree import ElementTree as ET

root=Path(__file__).resolve().parent
rows=[]
def add(suite,name,expected,actual,status):
    rows.append(dict(suite=suite,name=name,expected=expected,actual=actual,status=status))

for line in (root/'script-http.jsonl').read_text(encoding='utf-8-sig').splitlines():
    r=json.loads(line)
    add(r['suite'],f"{r['method']} {r['path']} as {r['actor']} (script line {r['line']})",f"HTTP {r['expected']}",f"HTTP {r['actual']}",r['status'])
for source in ['results','extended-results','client-correction-mixed','client-correction-same','client-correction-split']:
    data=json.loads((root/(source+'.json')).read_text(encoding='utf-8-sig'))
    for r in data['results'] if isinstance(data,dict) else data:
        add(source,r['name'],r['expected'],r['actual'],r['status'])

seen=set()
for suite in ['targeted-regression','partial-full-regression']:
    for case in ET.parse(root/(suite+'.xml')).iter('testcase'):
        name=case.attrib['classname']+'::'+case.attrib['name']
        if name in seen:
            continue
        seen.add(name)
        status='NOT TESTED' if case.find('skipped') is not None else 'FAIL' if any(case.find(x) is not None for x in ['error','failure']) else 'PASS'
        actual='All repository assertions passed' if status=='PASS' else '; '.join(x.attrib.get('message',x.tag) for x in case)
        add(suite,name,'Repository assertions for the named ERP behavior pass',actual,status)

add('build','npm run build','TypeScript and Vite complete successfully','Exit 0; 2,266 modules; Vite large-chunk advisory','PASS')
for name,expected,actual in [
 ('Production through QC, QA and delivery','Delivered file and production quantity 3','Delivered; quantity 3'),
 ('Production through QC, QA and delivery after QC rejection','Rework then delivery without double-counting','Delivered; quantity stayed 3'),
 ('Missing source plan corrected before allocation','Draft plan can be edited and warning clears','1,250 m saved; warning cleared'),
]:
    add('existing Playwright',name,expected,actual,'PASS')

for port,counts in [(3100,'4 contributions; 0 with numeric progress'),(3200,'16 contributions; 10 with numeric progress')]:
    for name,expected,actual in [
        ('Frontend and backend health','Frontend root HTTP 200, API health HTTP 200 JSON','HTTP 200 and HTTP 200 JSON'),
        ('Anonymous Team Projects access','HTTP 401','HTTP 401'),
        ('Team Projects and Automatic Progress flags','Both true','Both true'),
        ('Team Projects and source ORM column compatibility','All inspected ORM columns present','No columns missing across 16 inspected tables'),
        ('Effective configured permissions','Software write plus oversight; configured managers own department; HR and both management accounts oversight','Exactly those effective scopes through read-only access resolver'),
        ('Authenticated application listing logic in read-only transaction','Existing dashboard rows can be serialized and calculated',counts),
    ]:
        add('live '+str(port),name,expected,actual,'PASS')
add('live topology','Deployment database isolation','Separate PostgreSQL instances and volumes','Separate Compose networks, containers and named volumes','PASS')
add('live 3100','Pilot registry read','Pilot registry table available','ops_pilot_projects absent','FAIL')
add('live 3200','Pilot registry read','Registry read succeeds','Read 3 pilots','PASS')

blocked=[
 ('Live authenticated browser workflow on port 3100','Sidebar, progress, dashboard and charts render for real authorized sessions','Only read-only resolver/listing and HTTP smoke run; browser dashboard invokes write-capable sync'),
 ('Live authenticated browser workflow on port 3200','Sidebar, progress, dashboard and charts render for real authorized sessions','Only read-only resolver/listing and HTTP smoke run; browser dashboard invokes write-capable sync'),
 ('Real credential sign-in for every named deployment user','Live credentials and session gates succeed','Role tests used isolated signed fixture sessions; separate existing authentication assertions passed'),
 ('Effective active Team Lead deployment rights','Configured Team Lead grants resolve on both ports','No active leader grants present; isolated technical Team Lead fixtures did pass'),
 ('Authenticated live Drone Team Projects UI','Authorized Drone accounts see and manage their department','No active Drone grant in either deployment; isolated native Drone role denied'),
 ('Independent numeric stage progress for a secondary department','Two departments with work report distinct numeric stage progress','Secondary contribution discovered and returns unavailable; current projection has no secondary file mapping'),
 ('Equivalent five-task workflows for all other non-production departments','Each authorized department completes all Software-equivalent task cases','BD exercised 0/1 tasks and deadline lifecycle; remaining department sequences unexecuted'),
 ('Portal-based client correction link','External client can submit a correction via secure feedback link','Actual offline BD correction recording/classification exercised; external client link unexecuted'),
 ('Concurrent discovery race on isolated PostgreSQL','Simultaneous sync does not create duplicates','Sequential deduplication executed in SQLite; live PostgreSQL read-only'),
 ('Automatic refresh inside employee task list while open','Another user reassignment appears without manual refresh','Employee task status updated via own UI; cross-user employee-list polling unexecuted'),
 ('Production multi-project person-days behavior','Distribution aggregates correct allocations across projects','Single ERP allocation case failed at 0 person-days; aggregate cases unexecuted'),
 ('Pilot create, deliver, feedback and conversion','Authorized pilot lifecycle completes','Only live registry read/schema tested; no authorized isolated pilot lifecycle run'),
 ('Entire backend pytest suite','Every repository test completes','Broad run stopped after 135 passes; remaining repository tests outside the scoped verification were not run'),
]
for name,expected,actual in blocked:
    add('coverage gap',name,expected,actual,'NOT TESTED')

counts=Counter(r['status'] for r in rows)
(root/'test-ledger.json').write_text(json.dumps({'counts':counts,'executed':counts['PASS']+counts['FAIL'],'tests':rows},ensure_ascii=False,indent=2),encoding='utf-8')
with (root/'test-ledger.txt').open('w',encoding='utf-8') as report:
    print(f"Executed {counts['PASS']+counts['FAIL']} | PASS {counts['PASS']} | FAIL {counts['FAIL']} | NOT TESTED {counts['NOT TESTED']}",file=report)
    for i,r in enumerate(rows,1):
        print(f"\n{i:03}  {r['status']}  [{r['suite']}]  {r['name']}\n     Expected  {r['expected']}\n     Actual    {r['actual']}",file=report)
print(dict(counts),'regression test IDs',len(seen))
