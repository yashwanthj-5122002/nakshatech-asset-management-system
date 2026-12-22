import { Activity, BriefcaseBusiness, Building2, CheckCircle2, Clock3, FileText, RefreshCw, RefreshCcw, RotateCcw, Shield, WalletCards, Workflow } from 'lucide-react'
import { useEffect, useMemo, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { DashboardHeader } from '../../../components/DashboardHeader'
import { StatCard } from '../../../components/StatCard'
import { useDashboardGreeting } from '../../../hooks/useDashboardGreeting'
import { apiFetch } from '../../../lib/api'
import '../operations.css'

type EventRow = { id:number; event_type:string; actor_name?:string|null; created_at:string; comments?:string|null }
type ProjectRow = {
  id:number; project_code:string; project_name:string; client_code?:string|null; client_name?:string|null;
  workflow_status:string; normalized_status:string; dashboard_category:string; client_id:number; submitted_by_name?:string|null; project_manager_name?:string|null; performing_department_label?:string|null; finance_closed_at?:string|null; updated_at?:string; finance_feedback?:string|null; events?:EventRow[]
}
type ClientRow = {
  id:number; client_code:string; client_name:string; location?:string|null; country?:string|null;
  contact_person_name?:string|null; project_count?:number; bd_name?:string|null; source_person_name?:string|null; assigned_bd_name?:string|null
}
type Dashboard = {
  summary:{total:number;draft:number;pending_finance:number;returned:number;outstanding_payments:number;rework_in_progress:number;active_projects:number;approved:number;completion_pending:number;closed:number};
  clients:ClientRow[]; projects:ProjectRow[]
}

function label(value:string){return value.toLowerCase().replaceAll('_',' ').replace(/\b\w/g,c=>c.toUpperCase())}

type CardKey = 'clients'|'all'|'outstanding_payments'|'active_projects'|'draft'|'rework_in_progress'|'closure_pending'|'closed'
const cardTitles:Record<CardKey,string> = {clients:'Total Clients',all:'Total Projects',outstanding_payments:'Outstanding Payments',active_projects:'Active Projects',draft:'Draft',rework_in_progress:'Rework in Progress',closure_pending:'Closure Pending',closed:'Closed'}
function stage(row:ProjectRow){
  const status=row.workflow_status || row.normalized_status
  if (['pending_finance_approval','finance_approved'].includes(status?.toLowerCase())) return 'Ready for PM Assignment'
  return status ? label(status) : 'Not recorded'
}
function DashboardDrilldown({data,kind,onClose}:{data:Dashboard;kind:CardKey;onClose:()=>void}){
  const dialog=useRef<HTMLDialogElement>(null)
  const [query,setQuery]=useState('')
  const [page,setPage]=useState(1)
  useEffect(()=>{const el=dialog.current;el?.showModal();return ()=>{el?.close()}},[])
  const isClient=kind==='clients'
  const projects=data.projects.filter(p=>kind==='all'||p.dashboard_category===kind)
  const rows=isClient ? data.clients.map(c=>({id:c.id,cells:[c.client_code,c.client_name,c.assigned_bd_name||c.bd_name||c.source_person_name||'Not recorded',String(c.project_count??data.projects.filter(p=>p.client_id===c.id).length)],href:`/bd/clients?client=${c.id}`})) : projects.map(p=>({id:p.id,cells:[p.project_code,p.project_name,p.client_name||'Not recorded',p.submitted_by_name||'Not recorded',p.project_manager_name||'Not assigned',p.performing_department_label||'Not recorded',stage(p),...(kind==='closed'?[p.finance_closed_at?new Date(p.finance_closed_at).toLocaleDateString('en-IN'):'Not recorded']:[])],href:`/bd/projects?project=${p.id}`}))
  const filtered=rows.filter(r=>r.cells.some(c=>c.toLowerCase().includes(query.trim().toLowerCase())))
  const pages=Math.ceil(filtered.length/5), current=Math.min(page,Math.max(1,pages)), start=(current-1)*5
  const headers=isClient?['Client Code','Client Name','BD Executive','Projects']:['Project Code','Project Name','Client Name','BD Executive','Project Manager','Department','Current Workflow Stage',...(kind==='closed'?['Closure Date']:[])]
  return <dialog ref={dialog} aria-labelledby="bd-drilldown-title" onCancel={e=>{e.preventDefault();onClose()}} onClick={e=>{if(e.target===e.currentTarget)onClose()}} style={{width:'min(1180px, 94vw)',maxHeight:'85vh',padding:0,border:'1px solid #cbd5e1',borderRadius:16,background:'var(--surface, #fff)',color:'var(--text-primary, #172033)',boxShadow:'0 24px 80px #0005',margin:'auto'}}>
    <style>{'dialog[aria-labelledby="bd-drilldown-title"]::backdrop{background:rgba(15,23,42,.55)}'}</style>
    <div style={{padding:24}}>
      <header style={{display:'flex',justifyContent:'space-between',alignItems:'center',gap:12}}><div><h2 id="bd-drilldown-title" style={{margin:0}}>{cardTitles[kind]}</h2><p>{rows.length} {isClient?'clients':'projects'}</p></div><button className="operations-button secondary" aria-label="Close details" onClick={onClose}>✕</button></header>
      <input aria-label="Search records" placeholder="Search records..." value={query} onChange={e=>{setQuery(e.target.value);setPage(1)}} style={{width:'100%',padding:10,border:'1px solid #94a3b8',borderRadius:8,marginBottom:16,boxSizing:'border-box'}}/>
      {filtered.length===0?<div className="operations-empty">{query?'No matching records.':`No ${cardTitles[kind].toLowerCase()} records available.`}</div>:<div style={{overflowX:'auto'}}><table style={{width:'100%',borderCollapse:'collapse',textAlign:'left',fontSize:13}}><thead><tr>{['Sl. No.',...headers,'Action'].map(h=><th key={h} style={{padding:10,borderBottom:'1px solid #94a3b8'}}>{h}</th>)}</tr></thead><tbody>{filtered.slice(start,start+5).map((r,i)=><tr key={r.id}><td style={{padding:10}}>{start+i+1}</td>{r.cells.map((c,j)=><td key={j} style={{padding:10,borderBottom:'1px solid #cbd5e1'}}>{c}</td>)}<td style={{padding:10}}><Link className="operations-button secondary" to={r.href} onClick={onClose}>View Details</Link></td></tr>)}</tbody></table></div>}
      <footer style={{display:'flex',alignItems:'center',justifyContent:'space-between',gap:12,flexWrap:'wrap',marginTop:20}}><span>Showing {filtered.length?start+1:0}–{Math.min(start+5,filtered.length)} of {filtered.length} {isClient?'clients':'projects'}</span><div style={{display:'flex',gap:6,flexWrap:'wrap',alignItems:'center'}}><button className="operations-button secondary" disabled={current<=1} onClick={()=>setPage(current-1)}>Previous</button><span>Page {pages?current:0} of {pages}</span><button className="operations-button secondary" disabled={current>=pages} onClick={()=>setPage(current+1)}>Next</button></div></footer>
    </div>
  </dialog>
}

export function BDDashboardPage(){
  const greeting = useDashboardGreeting()
  const [data,setData]=useState<Dashboard|null>(null)
  const [error,setError]=useState('')
  const [loading,setLoading]=useState(true)
  const [selectedCard,setSelectedCard]=useState<CardKey|null>(null)

  function load(){
    setLoading(true);setError('')
    void apiFetch<Dashboard>('/operations/workflow/bd/dashboard')
      .then(setData)
      .catch(err=>setError(err instanceof Error?err.message:'Unable to load BD dashboard'))
      .finally(()=>setLoading(false))
  }
  useEffect(load,[])

  const recentProjects=useMemo(()=>data?.projects.slice(0,8)??[],[data])
  const recentActivity=useMemo(()=>{
    return (data?.projects??[]).flatMap(project=>(project.events??[]).map(event=>({...event,project_code:project.project_code})))
      .sort((a,b)=>Date.parse(b.created_at)-Date.parse(a.created_at)).slice(0,10)
  },[data])

  return <div className="operations-page">
    <DashboardHeader variant="ops" icon={BriefcaseBusiness} eyebrow="BUSINESS DEVELOPMENT · PROJECT OPERATIONS" title={greeting} description="Here is your portfolio at a glance — clients, live projects and projects shared with Finance for review." actions={<button className="operations-button secondary" onClick={load}><RefreshCcw size={16}/> Refresh</button>} summary={data?<><StatCard icon={Building2} label="Total Clients" onClick={()=>setSelectedCard('clients')} value={data.clients.length} note="Registered BD clients"/><StatCard icon={BriefcaseBusiness} label="Total Projects" onClick={()=>setSelectedCard('all')} value={data.summary.total} tone="blue" note="Across the V8.1 workflow"/><StatCard icon={Clock3} label="Outstanding Payments" onClick={()=>setSelectedCard('outstanding_payments')} value={data.summary.outstanding_payments} tone="orange" note="Invoices with outstanding balance"/><StatCard icon={CheckCircle2} label="Active Projects" onClick={()=>setSelectedCard('active_projects')} value={data.summary.active_projects} tone="green" note="Live projects not yet closed"/></>:undefined} meta={<><span className="nk-meta-chip"><BriefcaseBusiness size={14}/> Portfolio overview</span><span className="nk-meta-chip"><Workflow size={14}/> BD → Finance → PM → Delivery</span>{data&&<span className="nk-meta-chip"><Building2 size={14}/> {data.clients.length} clients · {data.summary.total} projects</span>}</>}/>

    {error&&<div className="operations-alert error" aria-live="polite">{error}<button className="operations-button secondary" onClick={load} style={{marginLeft:'8px'}}><RefreshCw size={14}/> Retry</button></div>}
    {loading&&<section className="operations-panel"><div className="operations-empty"><span className="spinner"/> Loading BD summary…</div></section>}
    {data&&<>
      <section className="operations-stats-grid">
        <StatCard icon={FileText} label="Draft" onClick={()=>setSelectedCard('draft')} value={data.summary.draft} tone="blue"/>
        <StatCard icon={RotateCcw} label="Rework in Progress" onClick={()=>setSelectedCard('rework_in_progress')} value={data.summary.rework_in_progress} tone="purple"/>
        <StatCard icon={WalletCards} label="Closure Pending" onClick={()=>setSelectedCard('closure_pending')} value={data.summary.completion_pending} tone="orange"/>
        <StatCard icon={Shield} label="Closed" onClick={()=>setSelectedCard('closed')} value={data.summary.closed} tone="teal"/>
      </section>

      <div className="operations-summary-columns">
        <section className="operations-panel"><header><div><span className="operations-kicker">RECENT PROJECTS</span><h2>Latest Portfolio Activity</h2></div><Link className="operations-button secondary" to="/bd/projects">View All</Link></header>
          {!recentProjects.length?<div className="nk-empty"><span className="nk-empty-icon"><BriefcaseBusiness size={22}/></span><h3>No projects in your portfolio yet</h3><p>New client projects appear here as soon as they are created and move through the V8.1 workflow.</p><div className="nk-empty-action"><button className="operations-button secondary" onClick={load}><RefreshCcw size={16}/> Refresh</button></div></div>:<div className="operations-daily-list">{recentProjects.map(row=><article className="operations-daily-card" key={row.id}><div className="operations-daily-heading"><div><span className="operations-kicker">{row.client_code||'CLIENT ID NOT RECORDED'}</span><h3>{row.project_code}</h3><p>{row.project_name}</p></div><span className={`operations-status ${row.normalized_status==='finance_returned'?'danger':row.normalized_status==='closed'?'success':'warning'}`}>{label(row.workflow_status)}</span></div>{row.finance_feedback&&<small><b>Finance feedback:</b> {row.finance_feedback}</small>}</article>)}</div>}
        </section>
        <section className="operations-panel"><header><div><span className="operations-kicker">RECENT ACTIVITY</span><h2>Project History</h2></div></header>
          {!recentActivity.length?<div className="nk-empty"><span className="nk-empty-icon"><Activity size={22}/></span><h3>No workflow activity yet</h3><p>Status changes, finance decisions and project updates stream in here once your first project starts moving.</p><div className="nk-empty-action"><button className="operations-button secondary" onClick={load}><RefreshCcw size={16}/> Refresh</button></div></div>:<div className="operations-activity-list">{recentActivity.map(row=><div key={`${row.project_code}-${row.id}`}><Activity size={15}/><div><strong>{row.project_code} · {label(row.event_type)}</strong><span>{row.actor_name||'System'} · {new Date(row.created_at).toLocaleString('en-IN')}</span>{row.comments&&<small>{row.comments}</small>}</div></div>)}</div>}
        </section>
      </div>
    </>}
    {data&&selectedCard&&<DashboardDrilldown key={selectedCard} data={data} kind={selectedCard} onClose={()=>setSelectedCard(null)}/>}
  </div>
}
