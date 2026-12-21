import { useState } from 'react'
import { CalendarClock, FolderKanban, Users } from 'lucide-react'
import { active, averageProgress, deadlineRows, daysUntil, departmentColor, departmentGroups, departmentLabel, distribution, formatDate, progressValue, statusLabel, statusSlices, type ChartSlice, type DashboardRow as Contribution, type Department, type DistributionMode } from './dashboardMath'

function Donut({slices, centerLabel, unit, empty}: {slices:ChartSlice[];centerLabel:string;unit:string;empty:string}) {
  const values=slices.filter(s=>s.value>0)
  const total=values.reduce((n,s)=>n+s.value,0)
  let offset=0
  return <div className="tp2-chart-body">
    <div className="tp2-donut" role="img" aria-label={total?`${centerLabel}: ${values.map(s=>`${s.label} ${s.value.toFixed(2)}`).join(', ')}`:empty}>
      <svg viewBox="0 0 200 200" aria-hidden="true"><circle cx="100" cy="100" r="77" fill="none" stroke="#94a3b8" strokeOpacity=".18" strokeWidth="25"/>
        {values.map(s=>{const pct=s.value/total*100;const start=offset;offset+=pct;return <circle key={s.key} cx="100" cy="100" r="77" fill="none" stroke={s.color} strokeWidth="25" pathLength="100" strokeDasharray={`${pct} ${Math.max(0,100-pct)}`} strokeDashoffset={-start} transform="rotate(-90 100 100)"/>})}
      </svg><div className="tp2-donut-center"><strong>{unit==='count'?total:total.toLocaleString('en-IN',{maximumFractionDigits:2})}</strong><small>{centerLabel}</small></div>
    </div>
    <div className="tp2-legend">{values.length?values.map(s=><div key={s.key} className="tp2-legend-row"><span className="tp2-dot" style={{background:s.color}}/><span>{s.label}</span><strong>{s.value.toLocaleString('en-IN',{maximumFractionDigits:2})}{unit==='h'?' h':unit==='days'?' d':''}</strong><small>{(s.value/total*100).toFixed(1)}%</small></div>):<p className="tp2-muted">{empty}</p>}</div>
  </div>
}
function Ring({value,color,small=false}: {value:number|null;color:string;small?:boolean}) {
  const pct=value===null?0:Math.min(100,Math.max(0,value))
  return <div className={`tp2-ring${small?' tp2-ring-small':''}`} role="img" aria-label={value===null?'Progress unavailable':`${(pct===100?100:Math.min(99.99,Math.round(pct*100)/100))} percent progress`}><svg viewBox="0 0 100 100" aria-hidden="true"><circle cx="50" cy="50" r="40" fill="none" stroke="#94a3b8" strokeOpacity=".22" strokeWidth="10"/>{pct>0&&<circle cx="50" cy="50" r="40" fill="none" stroke={color} strokeWidth="10" pathLength="100" strokeDasharray={`${pct} ${100-pct}`} transform="rotate(-90 50 50)"/>}</svg><strong>{value===null?'—':`${(pct===100?100:Math.min(99.99,Math.round(pct*100)/100))}%`}</strong></div>
}
function Deadline({row,today}:{row:Contribution;today:string}) {const d=daysUntil(row.due_date,today);return <span className={`tp2-date ${d<0?'tp2-late':d<=7?'tp2-soon':''}`}><b>{formatDate(row.due_date)}</b><small>{!row.due_date?'Set deadline':d<0?`${-d} day${d===-1?'':'s'} overdue`:d===0?'Due today':`${d} day${d===1?'':'s'} left`}</small></span>}
export function DepartmentDashboard({rows,catalog,selected,oversight,today,onSelect,onOpen}: {rows:Contribution[];catalog:Department[];selected:string;oversight:boolean;today:string;onSelect:(d:string)=>void;onOpen:(id:number)=>void}) {
  const [mode,setMode]=useState<DistributionMode>('projects')
  const [group,setGroup]=useState<'department'|'project'>(oversight?'department':'project')
  const by=oversight?group:'project'
  const groups=departmentGroups(rows,catalog,selected), upcoming=deadlineRows(rows)
  const slices=distribution(rows,catalog,mode,by)
  const currentRows = rows.filter(row => row.status !== 'completed')
  const completedRows = rows.filter(row => row.status === 'completed')
  function renderProject(r: Contribution) {
    return <article key={r.id} className="tp2-project"><Ring value={progressValue(r)} color={departmentColor(r.department_code)}/><div><strong>{r.project.name}</strong><small>{departmentLabel(r.department_code,catalog)} · {statusLabel(r.status)}</small><small>Deadline: {formatDate(r.due_date)}</small>{r.automatic&&<small>{r.automatic.mode==='quantity'?'Auto · ERP quantity':'Auto · internal tasks'}{r.progress===null?' · data needed':''}</small>}<button type="button" onClick={()=>onOpen(r.id)}>{r.summary_only?'View summary':'View details'}</button></div></article>
  }
  return <div className="tp2-dashboard">
    <div className="tp2-chart-grid">
      <section className="tp-panel"><h2>Project status</h2><p className="tp2-muted">Contribution count by current status</p><Donut slices={statusSlices(rows)} centerLabel="Contributions" unit="count" empty="No registered projects in this period."/></section>
      <section className="tp-panel"><div className="tp-heading"><h2>Project &amp; effort distribution</h2>{oversight&&<label className="tp2-group-label">Group by<select value={group} onChange={e=>setGroup(e.target.value as 'department'|'project')}><option value="department">Department</option><option value="project">Project</option></select></label>}</div><div className="tp-actions tp2-modes"><button type="button" aria-pressed={mode==='projects'} onClick={()=>setMode('projects')}>Project count</button><button type="button" aria-pressed={mode==='hours'} onClick={()=>setMode('hours')}>Actual hours</button><button type="button" aria-pressed={mode==='allocation'} onClick={()=>setMode('allocation')}>Resource allocation</button></div><Donut slices={slices} centerLabel={mode==='projects'?'Contributions':mode==='hours'?'Hours':'Person-days'} unit={mode==='projects'?'count':mode==='hours'?'h':'days'} empty={mode==='projects'?'No non-cancelled projects in this period.':mode==='hours'?'No recorded working hours. Project progress is shown above.':'No recorded allocation in this period.'}/><small className="tp2-muted">{mode==='projects'?'Shared projects count once per participating department.':mode==='hours'?'Based on actual validated working time.':'Based on allocated person-days.'}</small></section>
    </div>
    <section className="tp-panel"><div className="tp-heading"><div><h2>Department performance</h2><p className="tp2-muted">Live project progress · {selected?departmentLabel(selected,catalog):oversight?'All departments':'Your department'}</p></div>{selected&&oversight&&<button type="button" onClick={()=>onSelect('')}>Show all departments</button>}</div>
      <div className="tp2-dept-grid">{groups.map(g=>{const color=departmentColor(g.code),working=g.rows.filter(active),done=g.rows.filter(r=>r.status==='completed'),late=working.filter(r=>r.overdue),next=deadlineRows(g.rows)[0];return <article className="tp2-dept" key={g.code} style={{borderTopColor:color}}>
        <div className="tp2-dept-head"><span className="tp2-dept-icon" style={{color}}><FolderKanban size={21}/></span><div><h3>{g.label}</h3><small>{g.rows.length} registered contribution{g.rows.length===1?'':'s'}</small></div></div>
        <div className="tp2-dept-body"><Ring value={averageProgress(g.rows)} color={color}/><div><strong>Mean project progress</strong><small>Equal weight per non-cancelled contribution with available progress</small><div className="tp2-mini-stats"><span><b>{working.length}</b> Open</span><span><b>{done.length}</b> Done</span><span className={late.length?'tp2-late':''}><b>{late.length}</b> Overdue</span></div></div></div>
        {next?<div className="tp2-next"><CalendarClock size={16}/><div><small>Earliest open deadline</small><strong>{next.project.name}</strong></div><Deadline row={next} today={today}/></div>:<p className="tp2-muted tp2-next-empty">{g.rows.length?'No open deadlines':'No projects in this period'}</p>}
        <button type="button" aria-pressed={selected===g.code} onClick={()=>onSelect(selected===g.code?'':g.code)}>{selected===g.code?'Clear department filter':'View department projects'}</button>
      </article>})}</div>
      <p className="tp2-muted tp2-note">Department panels show registered contributions in the selected period. The progress ring is a simple descriptive mean, not a weighted overall completion measure. A dash means no eligible contributions or insufficient quantity/task data.</p>
    </section>
    <section className="tp-panel"><div className="tp-heading"><div><h2><CalendarClock size={20}/> Project deadlines</h2><p className="tp2-muted">Open contributions · earliest deadline first · as of {formatDate(today)}</p></div><span className="tp2-count">{upcoming.length} open</span></div>
      {upcoming.length?<div className="tp2-deadline-list">{upcoming.map(r=><div className="tp2-deadline-row" key={r.id}><Ring value={progressValue(r)} color={departmentColor(r.department_code)} small/><div className="tp2-project-name"><strong>{r.project.name}</strong><small>{r.project.code} · {departmentLabel(r.department_code,catalog)} · {statusLabel(r.status)}</small></div><Deadline row={r} today={today}/><button type="button" onClick={()=>onOpen(r.id)}>{r.summary_only?'View summary':'View project'}</button></div>)}</div>:<p className="tp2-muted">No open deadlines in the selected period.</p>}
    </section>
    <section className="tp-panel">
      <h2><Users size={20}/> Project-wise progress</h2>
      {currentRows.length ? <div className="tp2-project-grid">{currentRows.map(renderProject)}</div> : <p>No current projects in the selected period.</p>}
      <details>
        <summary>Completed project history ({completedRows.length} department contributions)</summary>
        {completedRows.length ? <div className="tp2-project-grid">{completedRows.map(renderProject)}</div> : <p>No completed projects in the selected period.</p>}
      </details>
    </section>
  </div>
}
