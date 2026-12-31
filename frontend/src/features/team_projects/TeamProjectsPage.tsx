import { useEffect, useState, useRef, type FormEvent } from 'react'
import { NavLink } from 'react-router-dom'
import { FolderKanban } from 'lucide-react'
import { apiFetch, downloadFile } from '../../lib/api'
import './teamProjects.css'
import { AutomaticProgress, InternalTasks, MyInternalTasks, type OwnTask, type Task } from './AutomaticProgress'
import { DepartmentDashboard } from './DepartmentDashboard'
import { formatDate, statusLabel, type DashboardRow, departmentLabel, type Department, type Project, type Contribution } from './dashboardMath'

type Access = { all_departments: boolean; oversight: boolean; departments: Record<string, 'manager' | 'leader'>; department_catalog: Department[]; auto_progress?: boolean }
type Employee = { id: number; name: string; number: string }
type Member = { id: number; employee_id: number; employee_name: string; responsibility: string; start_date: string; end_date: string; allocation: number | string }
type Daily = { id: number; work_date: string; revision: number; work_completed: string; blockers: string; next_plan: string; reason: string }
type Manual = { employee_id: number; work_date: string; revision: number; minutes: number }
type Detail = { tasks?: Task[]; contribution: Contribution; project: Project; members: Member[]; updates: Daily[]; effort: {employee_id:number;work_date:string;seconds:number;source:string}[]; manual_history: Manual[]; history: {id:number;action:string;details:string;created_at:string}[] }
type Directory = { client: Project[]; internal: Project[] }
type PipelineRow = {code:string;name:string;department:string|null;start_date:string|null;stage:string;tracked:boolean}
type Dashboard = {access:Access;rows:DashboardRow[];pipeline:PipelineRow[];staff:Record<string,number>}
const base = '/team-projects'
const isoToday = () => new Intl.DateTimeFormat('en-CA',{timeZone:'Asia/Kolkata',year:'numeric',month:'2-digit',day:'2-digit'}).format(new Date())
const message = (e: unknown) => e instanceof Error ? e.message : String(e)
const body = (method: string, data: unknown) => ({method,body:JSON.stringify(data)})
const get = (f:FormData,k:string) => String(f.get(k)||'')

// Server-authorized navigation, not role-name guessing. Fail closed if disabled.
export function TeamProjectsNav({ userId, onNavigate }: {userId: number; onNavigate: () => void}) {
  const [allowed,setAllowed] = useState<'projects'|'tasks'|null>(null)
  useEffect(()=>{let active=true;setAllowed(null);apiFetch<Access>(`${base}/access`).then(()=>{if(active)setAllowed('projects')}).catch(()=>apiFetch<OwnTask[]>(`${base}/my-tasks`).then(tasks=>{if(active&&tasks.length)setAllowed('tasks')}).catch(()=>{if(active)setAllowed(null)}));return()=>{active=false}},[userId])
  return allowed ? <NavLink to="/team-projects" onClick={onNavigate}><FolderKanban size={18}/><span>{allowed==='projects'?'Team Projects':'My Internal Tasks'}</span></NavLink> : null
}

export function TeamProjectsPage() {
  const [access,setAccess]=useState<Access|null>(null), [detail,setDetail]=useState<Detail|null>(null)
  const [ownTasks,setOwnTasks]=useState<OwnTask[]|null>(null)
  const [error,setError]=useState(''), [busy,setBusy]=useState(false), [notice,setNotice]=useState('')
  const [start,setStart]=useState(()=>isoToday().slice(0,7)+'-01'),[end,setEnd]=useState(isoToday),[department,setDepartment]=useState('')
  const [directory,setDirectory]=useState<Directory>({client:[],internal:[]}),[search,setSearch]=useState(''),[kind,setKind]=useState('internal'),[employees,setEmployees]=useState<Employee[]>([])
  const [create,setCreate]=useState(false),[dailyDate,setDailyDate]=useState(isoToday),[effortDate,setEffortDate]=useState(isoToday),[effortEmployee,setEffortEmployee]=useState('')
  const [typeFilter,setTypeFilter]=useState('all')
  const [loading,setLoading]=useState(true),[loadFailed,setLoadFailed]=useState(false)
  const [releaseMember,setReleaseMember]=useState('')
  const [data,setData]=useState<Dashboard|null>(null)
  const [summaryId,setSummaryId]=useState<number|null>(null)
  const [syncError,setSyncError]=useState('')
  const [lastRefresh,setLastRefresh]=useState('')
  const request=useRef(0)
  const inFlight=useRef(false)
  const rows=data?.rows||[]
  const query=()=>`?start=${encodeURIComponent(start)}&end=${encodeURIComponent(end)}${department?'&department='+encodeURIComponent(department):''}`
  async function refresh() {
    const id=++request.current
    inFlight.current=true
    try {
      if(access?.auto_progress) await apiFetch(`${base}/sync`,body('POST',{}))
      if(id!==request.current) return
      const next=await apiFetch<Dashboard>(`${base}/dashboard${query()}`)
      if(id!==request.current) return
      setAccess(next.access)
      setData(next)
      setLoadFailed(false)
      setSyncError('')
      setLastRefresh(new Date().toLocaleTimeString())
    } catch(e) {
      if(id!==request.current) return
      setSyncError(message(e))
      setLoadFailed(true)
      setData(null)
      setDetail(null)
      setEmployees([])
      throw e
    } finally {
      if(id===request.current){inFlight.current=false;setLoading(false)}
    }
  }
  async function open(id:number) { const d=await apiFetch<Detail>(`${base}/contributions/${id}`);setDetail(d);if(access?.departments[d.contribution.department_code])setEmployees(await apiFetch<Employee[]>(`${base}/employees?department=${encodeURIComponent(d.contribution.department_code)}`));else setEmployees([]) }
  useEffect(()=>{let alive=true;apiFetch<Access>(`${base}/access`).then(a=>{if(alive)setAccess(a)}).catch(e=>apiFetch<OwnTask[]>(`${base}/my-tasks`).then(tasks=>{if(alive)setOwnTasks(tasks)}).catch(()=>{if(alive)setError(message(e))}));return()=>{alive=false}},[])
  const ready=Boolean(access)
  const autoProgress=Boolean(access?.auto_progress)
  useEffect(()=>{
    if(!ready)return
    setLoading(true)
    setSummaryId(null)
    void refresh().catch(()=>{})
    return ()=>{request.current++;inFlight.current=false}
  },[ready,autoProgress,start,end,department])
  // Refresh on tab return. Never replace a form the user may be editing.
  useEffect(()=>{
    if(!ready)return
    const tick=()=>{
      if(!document.hidden&&!busy&&!inFlight.current)void refresh().catch(()=>{})
    }
    const timer=window.setInterval(tick,10000)
    document.addEventListener('visibilitychange',tick)
    window.addEventListener('focus',tick)
    return ()=>{
      window.clearInterval(timer)
      document.removeEventListener('visibilitychange',tick)
      window.removeEventListener('focus',tick)
    }
  },[ready,autoProgress,start,end,department,busy])
  useEffect(()=>{if(detail?.contribution.id)document.getElementById('tp-project-detail')?.scrollIntoView({behavior:'smooth',block:'start'})},[detail?.contribution.id])
  useEffect(()=>{if(!create)return;let active=true;apiFetch<Directory>(`${base}/directory?q=${encodeURIComponent(search)}`).then(r=>{if(active)setDirectory(r)}).catch(e=>{if(active)setError(message(e))});return()=>{active=false}},[create,search])
  async function action(fn:()=>Promise<unknown>, text='Saved successfully') {setBusy(true);setError('');setNotice('');try{await fn();if(ownTasks!==null)setOwnTasks(await apiFetch<OwnTask[]>(`${base}/my-tasks`));else await refresh();if(detail)await open(detail.contribution.id);setNotice(text)}catch(e){setError(message(e))}finally{setBusy(false)}}
  function submit(e:FormEvent<HTMLFormElement>,fn:(f:FormData)=>Promise<unknown>,text?:string) {e.preventDefault();const data=new FormData(e.currentTarget);void action(()=>fn(data),text)}
  const visible=rows.filter(r=>(!department||r.department_code===department)&&(typeFilter==='all'||r.project.kind===typeFilter))
  const catalog:Department[]=access?.department_catalog||Object.keys(access?.departments||{}).map(code=>({code,label:departmentLabel(code,[])}))
  const allDepts=[...new Map([...catalog,...rows.map(r=>({code:r.department_code,label:departmentLabel(r.department_code,catalog)}))].map(d=>[d.code,d])).values()].sort((a,b)=>a.label.localeCompare(b.label))
  const summary=visible.find(r=>r.summary_only&&r.id===summaryId)
  const pipeline=typeFilter==='internal'?[]:data?.pipeline||[]
  useEffect(()=>{if(summaryId!==null)document.getElementById('tp-summary')?.scrollIntoView({behavior:'smooth',block:'center'})},[summaryId])
  const showDetails=(id:number)=>{setError('');
    if(visible.some(r=>r.id===id&&r.summary_only)){
      setDetail(null);setSummaryId(id)
      if(id===summaryId)document.getElementById('tp-summary')?.scrollIntoView({behavior:'smooth',block:'center'})
      return
    }
    setSummaryId(null)
    if(detail?.contribution.id===id){document.getElementById('tp-project-detail')?.scrollIntoView({behavior:'smooth',block:'start'});return}void open(id).catch(e=>setError(message(e)))}
  const c=detail?.contribution, role=c&&access?.departments[c.department_code], writable=Boolean(role&&c&&(access?.auto_progress?c.status!=='cancelled':['active','on_hold'].includes(c.status)))
  const dailyRevision=detail?.updates.filter(r=>r.work_date===dailyDate).reduce((max,r)=>Math.max(max,r.revision),0)||0
  const effortRevision=detail?.manual_history.filter(r=>r.work_date===effortDate&&r.employee_id===Number(effortEmployee)).reduce((max,r)=>Math.max(max,r.revision),0)||0
  const active=visible.filter(r=>['active','on_hold'].includes(r.status)).length
  return <div className="tp-root">
    <header className="tp-heading tp2-title"><div><h1>Team Projects & Department Performance</h1><p>{access?.all_departments?'Organization-wide department monitoring':'Register projects, manage deadlines and track daily progress.'}</p></div><div className="tp-actions">{access&&<button type="button" aria-pressed={false} disabled={busy||loading} onClick={()=>{setLoading(true);setError('');void refresh().catch(()=>{})}}>Refresh dashboard</button>}{access&&Object.keys(access.departments).length>0&&<button type="button" onClick={()=>setCreate(!create)}>{create?'Close form':access.auto_progress?'+ Register internal project':'+ Register / link project'}</button>}</div></header>
    {error&&<div role="alert" className="tp-error">{error}</div>}{notice&&<div role="status" className="tp-notice">{notice}</div>}
    {!access&&ownTasks===null&&!error&&<p>Checking permissions…</p>}
    {ownTasks!==null&&<MyInternalTasks tasks={ownTasks} busy={busy} submit={submit} refresh={()=>void apiFetch<OwnTask[]>(`${base}/my-tasks`).then(setOwnTasks).catch(e=>setError(message(e)))} save={(id,payload)=>apiFetch(`${base}/my-tasks/${id}`,body('PATCH',payload))}/>}
    {access&&<>
      <section className="tp-panel tp-formrow"><label>From<input type="date" value={start} onChange={e=>setStart(e.target.value)}/></label><label>To<input type="date" value={end} onChange={e=>setEnd(e.target.value)}/></label><label>Department<select value={department} onChange={e=>setDepartment(e.target.value)}><option value="">All Departments</option>{allDepts.map(d=><option key={d.code} value={d.code}>{d.label}</option>)}</select></label><label>Project type<select value={typeFilter} onChange={e=>setTypeFilter(e.target.value)}><option value="all">All</option><option value="internal">Internal</option><option value="client">Client</option></select></label></section>
      {create&&<section className="tp-panel"><h2>Register department project</h2><label>Project type<select value={kind} onChange={e=>setKind(e.target.value)}><option value="internal">New internal project</option><option value="join">Join existing internal project</option>{!access.auto_progress&&<option value="client">Link existing client project</option>}</select></label><label>Search existing projects<input value={search} onChange={e=>setSearch(e.target.value)} placeholder="Name or project code"/></label><form onSubmit={e=>submit(e,async f=>{const common={department:get(f,'department'),scope:get(f,'scope'),start_date:get(f,'start'),due_date:get(f,'due'),priority:get(f,'priority')};if(kind==='internal')await apiFetch(`${base}/internal`,body('POST',{...common,name:get(f,'name')}));else if(kind==='client')await apiFetch(`${base}/link-client`,body('POST',{...common,existing_project_id:Number(get(f,'id'))}));else await apiFetch(`${base}/${Number(get(f,'id'))}/join`,body('POST',common));setCreate(false)})}>
        {kind==='internal'?<label>Project name<input name="name" required maxLength={255}/></label>:<label>Existing project<select name="id" required><option value="">Select project</option>{(kind==='client'?directory.client:directory.internal).map(p=><option key={p.id} value={p.id}>{p.code} — {p.name}</option>)}</select></label>}
        <div className="tp-formrow"><label>Department<select name="department">{Object.keys(access.departments).map(d=><option key={d} value={d}>{departmentLabel(d,catalog)}</option>)}</select></label><label>Start<input name="start" type="date" defaultValue={isoToday()} required/></label><label>Deadline<input name="due" type="date" required/></label><label>Priority<select name="priority" defaultValue="medium"><option>low</option><option>medium</option><option>high</option><option>critical</option></select></label></div><label>Department scope<textarea name="scope" required/></label><button disabled={busy}>Save project</button></form></section>}
      <p className="tp2-muted tp2-filter-note">Totals include contributions overlapping the selected dates. Refreshes every 10 seconds while visible. {lastRefresh&&<>Last update: {lastRefresh}. </>}{!autoProgress&&'Automatic client linking is off.'}</p>
      {loading&&<section className="tp-panel" role="status">Loading department performance…</section>}{!loading&&loadFailed&&<section className="tp-panel">Unable to refresh projects. {syncError} Use Refresh dashboard to retry.</section>}
      <div className="tp2-dashboard" hidden={loading||loadFailed}>
      {pipeline.length>0&&<section className="tp-panel">
        <h2>Pending &amp; upcoming client projects ({pipeline.length})</h2>
        <p className="tp2-muted">Current ERP projects not yet linked to a team, or starting after the selected period. Excluded from the totals below.</p>
        <div className="tp-scroll" style={{maxHeight:260}}>
          <table><thead><tr><th>Code</th><th>Project</th><th>Department</th><th>Start</th><th>Tracking</th></tr></thead>
          <tbody>{pipeline.map(p=><tr key={JSON.stringify([p.code,p.department])}>
            <td>{p.code}</td><td>{p.name}</td>
            <td>{p.department?departmentLabel(p.department,catalog):'Not assigned'}</td>
            <td>{formatDate(p.start_date||'')}</td>
            <td>{p.tracked?p.stage:'Not linked · '+p.stage}</td>
          </tr>)}</tbody></table>
        </div>
      </section>}
      <div className="tp-kpis">{[['Unique projects',new Set(visible.map(r=>r.project.id)).size],['Open contributions',active],['Completed contributions',visible.filter(r=>r.status==='completed').length],['Overdue contributions',visible.filter(r=>r.overdue).length],['Assigned employees',data?.staff[typeFilter]??0],['Actual hours',(visible.reduce((s,r)=>s+r.metrics.seconds,0)/3600).toFixed(2)]].map(([label,v])=><div className="tp-panel" key={label}><small>{label}</small><strong>{v}</strong></div>)}</div>
      <DepartmentDashboard rows={visible} catalog={allDepts} selected={department} oversight={access.all_departments} today={isoToday()} onSelect={setDepartment} onOpen={showDetails}/>
      </div>
      {summary&&!loadFailed&&!loading&&<section className="tp-panel" id="tp-summary">
        <div className="tp-heading"><h2>{summary.project.name} · {summary.project.code}</h2>
          <button type="button" onClick={()=>setSummaryId(null)}>Close summary</button>
        </div>
        <p>{departmentLabel(summary.department_code,catalog)} · {statusLabel(summary.status)} · {summary.progress===null?'Progress unavailable':summary.progress+'%'} · Read only</p>
        <p>Start: {formatDate(summary.start_date)} · Deadline: {formatDate(summary.due_date)} · Assigned employees: {summary.staff_count}</p>
        {summary.breakdown?.mode==='tasks'&&<p>Tasks completed: {summary.breakdown.completed_tasks} / {summary.breakdown.items}</p>}
        {summary.breakdown?.groups.map(g=><p key={g.unit}>{g.unit} · Planned: {g.total} · Production: {g.production} · QC: {g.qc} · QA: {g.qa}</p>)}
      </section>}
      {detail&&c&&<section className="tp-panel tp2-detail" id="tp-project-detail" key={c.id}><div className="tp-heading"><div><h2>{detail.project.name}</h2><p>{departmentLabel(c.department_code,catalog)} · {c.status} · {c.progress===null?'Progress unavailable':`${Number(c.progress)}%`} · Deadline: {c.due_date||'Not set'}</p></div><div className="tp-actions">{c.automatic&&<button type="button" className="tp2-btn-secondary" disabled={busy} onClick={()=>void open(c.id).catch(e=>setError(message(e)))}>Refresh project details</button>}<button type="button" onClick={()=>setDetail(null)}>Close details</button></div></div><p>{c.scope}</p>{c.automatic&&<AutomaticProgress data={c.automatic}/>}
        {c.automatic?.mode==='tasks'&&<InternalTasks c={c} tasks={detail.tasks||[]} employees={employees} writable={writable} busy={busy} submit={submit} save={(id,payload)=>apiFetch(`${base}/contributions/${c.id}/tasks${id===null?'':'/'+id}`,body(id===null?'POST':'PATCH',payload))} rework={(id,payload)=>apiFetch(`${base}/contributions/${c.id}/tasks/${id}/rework`,body('POST',payload))}/>}
        {c.status==='completed'&&<div className="tp-actions"><button onClick={()=>void downloadFile(`${base}/contributions/${c.id}/report/xlsx`,'completion.xlsx').catch(e=>setError(message(e)))}>Download Excel</button><button onClick={()=>void downloadFile(`${base}/contributions/${c.id}/report/pdf`,'completion.pdf').catch(e=>setError(message(e)))}>Download PDF</button></div>}
        {writable&&<details><summary>Edit contribution</summary><form key={c.version} onSubmit={e=>submit(e,f=>apiFetch(`${base}/contributions/${c.id}`,body('PATCH',{department:c.department_code,scope:get(f,'scope'),start_date:c.start_date,due_date:get(f,'due'),priority:get(f,'priority'),version:c.version})))}><label>Scope<textarea name="scope" defaultValue={c.scope} required/></label><label>Deadline<input name="due" type="date" defaultValue={c.due_date} required/></label><label>Priority<select name="priority" defaultValue={c.priority}><option>low</option><option>medium</option><option>high</option><option>critical</option></select></label><button disabled={busy}>Save changes</button></form></details>}
        {role==='manager'&&<details open><summary>Manager controls</summary>{writable&&!c.automatic&&<form key={c.version} onSubmit={e=>submit(e,f=>apiFetch(`${base}/contributions/${c.id}/progress`,body('PATCH',{progress:get(f,'progress'),reason:get(f,'reason'),version:c.version})))}><label>Official completion %<input name="progress" type="number" min="0" max="100" step="0.01" defaultValue={Number(c.progress)} required/></label><label>Reason (required for decrease)<input name="reason"/></label><button disabled={busy}>Update completion</button></form>}{(writable||c.status==='completed')&&<form onSubmit={e=>submit(e,f=>apiFetch(`${base}/contributions/${c.id}/transition`,body('POST',{action:get(f,'action'),reason:get(f,'reason'),version:c.version})))}><label>Action<select name="action">{!c.automatic&&c.status==='completed'?<option value="reopen">Reopen</option>:<>{!c.automatic&&Number(c.progress)===100&&<option value="complete">Complete contribution</option>}{(c.stored_status||c.status)==='on_hold'?<option value="resume">Resume</option>:<option value="hold">Put on hold</option>}<option value="cancel">Cancel</option></>}</select></label><label>Reason / final summary<textarea name="reason" required/></label><button disabled={busy}>Confirm action</button></form>}</details>}
        {c.automatic?.mode!=='quantity'&&<details open><summary>Team allocation ({detail.members.length})</summary><div className="tp-scroll"><table><thead><tr><th>Employee</th><th>Responsibility</th><th>Dates</th><th>Allocation</th></tr></thead><tbody>{detail.members.map(m=><tr key={m.id}><td>{m.employee_name}</td><td>{m.responsibility}</td><td>{m.start_date} – {m.end_date}</td><td>{Number(m.allocation)}%</td></tr>)}</tbody></table></div>{writable&&<form onSubmit={e=>submit(e,f=>apiFetch(`${base}/contributions/${c.id}/members`,body('POST',{employee_id:Number(get(f,'employee')),responsibility:get(f,'responsibility'),start_date:get(f,'start'),end_date:get(f,'end'),allocation:get(f,'allocation')})))}><div className="tp-formrow"><label>Employee<select name="employee" required><option value="">Select employee</option>{employees.map(r=><option key={r.id} value={r.id}>{r.name} ({r.number})</option>)}</select></label><label>From<input name="start" type="date" defaultValue={isoToday()} required/></label><label>Until<input name="end" type="date" defaultValue={c.due_date} required/></label><label>Allocation %<input name="allocation" type="number" min="0.01" max="100" step="0.01" required/></label></div><label>Responsibility<input name="responsibility" required/></label><button disabled={busy}>Allocate employee</button></form>}{writable&&detail.members.some(m=>m.end_date>isoToday())&&<form onSubmit={e=>submit(e,f=>apiFetch(`${base}/contributions/${c.id}/members/${Number(releaseMember)}/release`,body('POST',{end_date:get(f,'end'),reason:get(f,'reason')})))}><h3>Release or shorten allocation</h3><label>Assignment<select value={releaseMember} onChange={e=>setReleaseMember(e.target.value)} required><option value="">Select assignment</option>{detail.members.filter(m=>m.end_date>isoToday()).map(m=><option key={m.id} value={m.id}>{m.employee_name} · {m.start_date} to {m.end_date}</option>)}</select></label><label>New end date<input type="date" name="end" min={isoToday()} required/></label><label>Reason<input name="reason" required/></label><button disabled={busy}>Release assignment</button></form>}</details>}
        <details open><summary>Daily progress history</summary>{writable&&<form onSubmit={e=>submit(e,f=>apiFetch(`${base}/contributions/${c.id}/daily`,body('POST',{work_date:dailyDate,work_completed:get(f,'work'),blockers:get(f,'blockers'),next_plan:get(f,'plan'),reason:get(f,'reason'),previous_revision:dailyRevision})))}><label>Reporting date<input type="date" value={dailyDate} onChange={e=>setDailyDate(e.target.value)} required/></label><label>Work completed<textarea name="work" required/></label><label>Blockers<textarea name="blockers"/></label><label>Next plan<textarea name="plan"/></label>{dailyRevision>0&&<label>Correction reason<input name="reason" required/></label>}<button disabled={busy}>{dailyRevision?'Submit revision':'Submit daily update'}</button></form>}<div className="tp-scroll"><table><thead><tr><th>Date</th><th>Revision</th><th>Work</th><th>Blockers</th><th>Next plan</th></tr></thead><tbody>{detail.updates.map(r=><tr key={r.id}><td>{r.work_date}</td><td>{r.revision}</td><td>{r.work_completed}</td><td>{r.blockers}</td><td>{r.next_plan}</td></tr>)}</tbody></table></div></details>
        <details><summary>Actual working time</summary><p>ERP timed work is read-only and takes precedence over manual entries for the same employee, project and date.</p>{writable&&c.automatic?.mode!=='quantity'&&<form onSubmit={e=>submit(e,f=>apiFetch(`${base}/contributions/${c.id}/effort`,body('POST',{employee_id:Number(effortEmployee),work_date:effortDate,minutes:Number(get(f,'minutes')),description:get(f,'description'),reason:get(f,'reason'),previous_revision:effortRevision})))}><label>Employee<select value={effortEmployee} onChange={e=>setEffortEmployee(e.target.value)} required><option value="">Select assigned employee</option>{[...new Map(detail.members.map(m=>[m.employee_id,m])).values()].map(m=><option key={m.employee_id} value={m.employee_id}>{m.employee_name}</option>)}</select></label><label>Date<input type="date" value={effortDate} onChange={e=>setEffortDate(e.target.value)} required/></label><label>Actual minutes<input name="minutes" type="number" min="0" max="1440" required/></label><label>Work description<input name="description" required/></label>{effortRevision>0&&<label>Correction reason<input name="reason" required/></label>}<button disabled={busy}>Record time</button></form>}<div className="tp-scroll"><table><thead><tr><th>Date</th><th>Employee</th><th>Hours</th><th>Source</th></tr></thead><tbody>{detail.effort.map(r=><tr key={`${r.employee_id}-${r.work_date}`}><td>{r.work_date}</td><td>{detail.members.find(m=>m.employee_id===r.employee_id)?.employee_name||r.employee_id}</td><td>{(r.seconds/3600).toFixed(2)}</td><td>{r.source}</td></tr>)}</tbody></table></div></details>
        <details><summary>Audit history</summary>{detail.history.map(r=><p key={r.id}><b>{r.action}</b> · {r.created_at}<br/><small>{r.details}</small></p>)}</details>
      </section>}
    </>}
  </div>
}
