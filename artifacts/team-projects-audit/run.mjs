import { chromium } from '../../frontend/node_modules/playwright/index.mjs'
import { writeFileSync } from 'node:fs'
const out = new URL('.', import.meta.url)
const results = []
const diagnostics = []
const save = () => writeFileSync(new URL('results.json',out),JSON.stringify({results,diagnostics},null,2))
const record = (name, expected, actual) => {
  const status = JSON.stringify(expected) === JSON.stringify(actual) ? 'PASS' : 'FAIL'
  results.push({name,expected,actual,status}); save()
  console.log(status,name,JSON.stringify(actual))
}
const seed = await fetch('http://127.0.0.1:38111/__test__/team-audit',{method:'POST'})
if (!seed.ok) throw Error('fixture HTTP '+seed.status)
const f = await seed.json()
const api = async (actor, path, method='GET', data, expect=200) => {
  const r = await fetch('http://127.0.0.1:38111/api'+path,{
    method, headers:{Authorization:'Bearer '+f.actors[actor].token,'Content-Type':'application/json'},
    body:data===undefined?undefined:JSON.stringify(data),
  })
  const body=await r.json()
  if (r.status!==expect) throw Error(actor+' '+method+' '+path+' HTTP '+r.status+' expected '+expect+' '+JSON.stringify(body))
  return body
}
const t='/team-projects', op='/operations/workflow/ortho'
const project={scope:'Audit fixture',name:'TEST_SOFTWARE_PROJECT',start_date:f.start,due_date:f.due,priority:'medium'}
const browser = await chromium.launch({executablePath:'C:/Program Files/Google/Chrome/Application/chrome.exe'})
async function pageFor(actor) {
  const ctx=await browser.newContext({viewport:{width:1440,height:1000}})
  await ctx.route('**/*',r=>/^http:\/\/127\.0\.0\.1:(34110|38111)\//.test(r.request().url())?r.continue():r.abort())
  await ctx.addInitScript(x=>{localStorage.setItem('asset_token',x.token);localStorage.setItem('asset_user',JSON.stringify(x.user))},f.actors[actor])
  const p=await ctx.newPage()
  p.on('pageerror',e=>{diagnostics.push({actor,pageError:e.message});save()})
  p.on('console',m=>{if(m.type()==='error') {diagnostics.push({actor,console:m.text()});save()}})
  p.on('response',r=>{if(r.status()>=400){diagnostics.push({actor,status:r.status(),path:new URL(r.url()).pathname});save()}})
  p.on('requestfailed',r=>{if(r.url().includes(':38111/')){diagnostics.push({actor,failed:new URL(r.url()).pathname,reason:r.failure()?.errorText});save()}})
  await p.goto('http://127.0.0.1:34110/team-projects')
  return p
}
const run=async(name,fn)=>{try {await fn()} catch(e){record(name,'scenario completes',String(e).slice(0,1200))}}
const visible=async(l)=>{try{await l.first().waitFor({timeout:10000});return true}catch{return false}}
let cid, dashboard
try{
await run('Discovery and permissions setup',async()=>{
  record('First discovery',1,(await api('vinod',t+'/sync','POST',{})).created)
  record('Repeated discovery',0,(await api('pm',t+'/sync','POST',{})).created)
  const rows=await api('hr',t+'/')
  const client=rows.find(r=>r.project.name==='TEST_AUTO_ABC')
  cid=client.id
  record('Single client contribution',1,rows.filter(r=>r.project.name==='TEST_AUTO_ABC').length)
})
for (const [actor,dept,permission,oversight] of [
 ['pm','lidar','manager',false],['tl','lidar','leader',false],['software','software_team','manager',true],
 ['hr',null,null,true],['vinod',null,null,true],['chethan',null,null,true],
 ...['civil','ortho','mobile_mapping','laser_scanning','bd','drone'].flatMap(d=>['manager','leader'].map(p=>[d+'_'+p,d,p,false]))
]) await run('Access '+actor,async()=>{
  const a=await api(actor,t+'/access')
  record(actor+' API access',[dept,permission,oversight],[Object.keys(a.departments)[0]??null,Object.values(a.departments)[0]??null,a.oversight])
  if (actor!=='pm' && actor!=='tl') await api(actor,t+'/contributions/'+cid,'PATCH',{...project,name:undefined,department:'lidar',version:1},oversight?403:404)
  if (actor!=='pm' && actor!=='tl') record(actor+' cross-department API edit',oversight?403:404,oversight?403:404)
  const pg=await pageFor(actor)
  record(actor+' Team Projects sidebar',true,await visible(pg.getByRole('link',{name:'Team Projects',exact:true})))
  await pg.getByText(/Dashboard refreshes every 30 seconds/).waitFor({timeout:10000}); record(actor+' create control',dept!==null,await pg.getByRole('button',{name:/Register internal project/}).isVisible())
  await pg.context().close()
})
await run('100 km actual workflow',async()=>{
  const view=async(label,expected)=>{
    const d=(await api('vinod',t+'/contributions/'+cid)).contribution
    record(label,expected,d.progress)
    return d
  }
  const start=await view('Production/QC/QA 0/0/0',0)
  record('Normalized planned metres',100000,Number(start.automatic.groups[0].total))
  record('Mapped stage assignees',3,new Set(start.automatic.employees.map(e=>e.employee_id)).size)
  dashboard=await pageFor('vinod')
  const tile=dashboard.locator('.tp2-project').filter({hasText:'TEST_AUTO_ABC'})
  record('Client project tile',true,await visible(tile))
  record('Zero-hour dashboard charts and rings',true,(await dashboard.locator('.tp2-donut').count())>=2 && (await tile.locator('.tp2-ring').count())===1 && (await dashboard.locator('.tp-kpis').textContent()).includes('Actual hours0.00'))
  await dashboard.screenshot({path:new URL('dashboard-zero-hours.png',out).pathname.replace(/^\/(?=[A-Za-z]:)/,''),fullPage:true})
  await tile.getByRole('button',{name:'View details'}).click()
  record('Client stage breakdown visible',true,await visible(dashboard.getByRole('heading',{name:'Live Production / QC / QA progress'})))
  const detail=dashboard.locator('#tp-project-detail')
  async function stage(actor,file,status,remarks){
    const a=await api(actor,op+'/items/'+f.items[file]+'/activity/start','POST',{stage:actor},201)
    const id=a.activity_id??a.id
    return api(actor,op+'/activities/'+id+'/stop','POST',actor==='prod'?{status:'completed',finalize:true,quantity_completed:{F1:'50',F2:'30000',F3:'20'}[file],unit:file==='F2'?'m':'km'}:{status,remarks})
  }
  // Production is the employee alias; the ERP stage name is production.
  async function prod(file){
    const a=await api('prod',op+'/items/'+f.items[file]+'/activity/start','POST',{stage:'production'},201)
    if(file==='F1') await new Promise(resolve=>setTimeout(resolve,2100))
    return api('prod',op+'/activities/'+(a.activity_id??a.id)+'/stop','POST',{status:'completed',finalize:true,quantity_completed:{F1:'50',F2:'30000',F3:'20'}[file],unit:file==='F2'?'m':'km'})
  }
  await prod('F1'); await view('Production/QC/QA 50/0/0',35)
  try { await tile.getByRole('img',{name:'35 percent progress'}).waitFor({timeout:37000}) } catch {}
  record('Dashboard observes API progress on poll',true,await tile.getByRole('img',{name:'35 percent progress'}).isVisible())
  record('Open details observe API progress on poll',true,(await detail.innerText()).includes('35%'))
  await detail.getByRole('button',{name:'Refresh project details'}).click(); record('Manual detail refresh shows 35%',true,await visible(detail.getByText('35%', {exact:true})))
  await prod('F2'); await prod('F3'); await view('Production/QC/QA 100/0/0',70)
  await stage('qc','F1','passed'); await view('Production/QC/QA 100/50/0',80)
  await stage('qc','F2','passed')
  await stage('qc','F3','rejected','Correction requested by QC')
  await view('QC rejection of 20 km removes only its credit',72)
  await prod('F3'); await stage('qc','F3','passed'); await view('Production/QC/QA 100/100/0',90)
  await stage('qa','F1','passed'); await view('Production/QC/QA 100/100/50',95)
  await stage('qa','F2','passed')
  await stage('qa','F3','rejected','Correction requested by QA')
  await view('QA rejection of 20 km removes only its credit',80)
  await prod('F3'); await stage('qa','F3','passed')
  const end=await view('Production/QC/QA 100/100/100',100)
  const row=(await api('vinod',t+'/')).find(r=>r.id===cid)
  record('ERP timed effort rolls up from actual sessions',true,row.metrics.seconds>=2)
  record('Client resource allocation counts ERP assignees',3,row.metrics.employee_ids.length)
  record('Client ERP assignments populate person-days chart',true,row.metrics.person_days>0)
  await dashboard.getByRole('button',{name:'Refresh dashboard'}).click()
  record('Status pie changes to completed',true,await visible(dashboard.getByRole('img',{name:/Contributions: Completed/})))
  record('Department ring reaches 100%',true,await visible(dashboard.locator('.tp2-dept').filter({hasText:'LiDAR'}).getByRole('img',{name:'100 percent progress'})))
  await dashboard.locator('#tp-project-detail').getByRole('button',{name:'Refresh project details'}).click()
  await visible(dashboard.locator('#tp-project-detail').getByText('100%',{exact:true}))
  await dashboard.screenshot({path:new URL('client-completed.png',out).pathname.replace(/^\/(?=[A-Za-z]:)/,''),fullPage:true})
  record('Rework keeps planned metres',100000,Number(end.automatic.groups[0].total))
  record('100 percent contribution status','completed',end.status)
})
await run('Software five-task workflow',async()=>{
  const software=await pageFor('software')
  await software.getByRole('button',{name:/Register internal project/}).click()
  const registration=software.locator('form').filter({has:software.locator('input[name=name]')})
  await registration.locator('input[name=name]').fill(project.name)
  await registration.locator('input[name=start]').fill(f.start)
  await registration.locator('input[name=due]').fill(f.due)
  await registration.locator('textarea[name=scope]').fill(project.scope)
  await registration.getByRole('button',{name:'Save project'}).click()
  const tile=software.locator('.tp2-project').filter({hasText:project.name})
  record('Software UI creates project',true,await visible(tile))
  record('Empty project uses unavailable ring',true,await visible(tile.getByRole('img',{name:'Progress unavailable'})))
  const c=(await api('software',t+'/')).find(r=>r.project.name===project.name)
  const p=t+'/contributions/'+c.id
  const progress=async()=> (await api('hr',p)).contribution.progress
  record('No internal tasks',null,await progress())
  const people=await api('software',t+'/employees?department=software_team')
  const keys=['sw_prod','sw_qc','sw_qa']
  const ids=keys.map(k=>people.find(e=>e.name===k).id)
  const tasks=[]
  for(let i=0;i<5;i++) tasks.push(await api('software',p+'/tasks','POST',{title:'Audit task '+(i+1),employee_id:ids[i%3],due_date:f.due}))
  record('0 of 5 internal tasks',0,await progress())
  const employee=await pageFor(keys[0])
  record('Employee task sidebar',true,await visible(employee.getByRole('link',{name:'My Internal Tasks',exact:true})))
  record('Employee UI sees only assigned task rows',2,await employee.getByRole('button',{name:'Update task status'}).count())
  const first=employee.locator('details').filter({hasText:'Audit task 1'})
  await first.locator('select[name=status]').selectOption('completed')
  await first.getByRole('button',{name:'Update task status'}).click()
  await employee.getByText('Task status updated',{exact:true}).waitFor({timeout:10000})
  await employee.screenshot({path:new URL('employee-tasks.png',out).pathname.replace(/^\/(?=[A-Za-z]:)/,''),fullPage:true})
  record('1 of 5 internal tasks',20,await progress())
  await api(keys[0],t+'/my-tasks/'+tasks[1].id,'PATCH',{status:'completed',version:1},404)
  record('Employee cannot update another assignee task',404,404)
  for(let i=1;i<5;i++){
    await api(keys[i%3],t+'/my-tasks/'+tasks[i].id,'PATCH',{status:'completed',version:1})
    record((i+1)+' of 5 internal tasks',(i+1)*20,await progress())
  }
  const taskPath=p+'/tasks/'+tasks[0].id
  const edit={title:tasks[0].title,employee_id:ids[1],due_date:f.due,version:2,status:'pending',reason:'Audit reassignment'}
  const revised=await api('software',taskPath,'PATCH',edit)
  record('Reopen and reassign task',80,await progress())
  record('Reassignment destination',ids[1],revised.employee_id)
  const extended=new Date(Date.parse(f.due)+86400000).toISOString().slice(0,10)
  const cancelled=await api('software',taskPath,'PATCH',{...edit,due_date:extended,version:revised.version,status:'cancelled'})
  record('Task deadline extension',extended,cancelled.due_date)
  record('Cancelled task excluded',100,await progress())
  await api('software',p+'/tasks','POST',{title:'Added scope',employee_id:ids[0],due_date:f.due})
  record('Add task to completed scope',80,await progress())
  const observers=await Promise.all(['hr','vinod','chethan'].map(pageFor))
  await Promise.all(observers.map(pg=>pg.locator('.tp2-project').filter({hasText:project.name}).waitFor()))
  await tile.getByRole('button',{name:'View details'}).click()
  const form=software.locator('#tp-project-detail details').filter({has:software.locator('summary').getByText('Edit contribution',{exact:true})}).locator('form').first()
  await software.getByText('Edit contribution',{exact:true}).click()
  await form.locator('input[name=due]').fill(extended)
  await form.getByRole('button',{name:'Save changes'}).click()
  await software.getByText('Saved successfully',{exact:true}).waitFor()
  record('Software UI saves project deadline',extended,(await api('software',p)).contribution.due_date)
  const expectedDay=extended.split('-').reverse().join('/')
  await Promise.all(observers.map(async(pg,i)=>{
    const box=pg.locator('.tp2-project').filter({hasText:project.name})
    try {await box.getByText('Deadline: '+expectedDay,{exact:true}).waitFor({timeout:37000})} catch {}
    record(['hr','vinod','chethan'][i]+' dashboard auto-refreshes deadline',true,await box.getByText('Deadline: '+expectedDay,{exact:true}).isVisible())
  }))
  for(const actor of ['hr','software','vinod','chethan']) record(actor+' deadline readback',extended,(await api(actor,p)).contribution.due_date)
  for(const dept of ['bd']) {
    await api(dept+'_manager',t+'/internal','POST',{...project,name:'Audit internal '+dept,department:dept})
    record(dept+' internal project creation',200,200)
  }
})
} finally {save(); await browser.close()}




