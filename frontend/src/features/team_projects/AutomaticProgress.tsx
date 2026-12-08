import type { FormEvent } from 'react'
import type { Automatic, Contribution } from './dashboardMath'

export type Task = { id:number; title:string; employee_id:number; employee_name:string; due_date:string; status:string; version:number }
type Employee = {id:number;name:string;number:string}
type Submit = (event:FormEvent<HTMLFormElement>, action:(data:FormData)=>Promise<unknown>,text?:string)=>void
const val=(f:FormData,k:string)=>String(f.get(k)||'')
const fmt=(p:number|null)=>p===null?'Not available':`${p}%`
export function AutomaticProgress({data}:{data:Automatic}) {
  return <section className="tp-panel"><h3>{data.mode==='quantity'?'Live Production / QC / QA progress':'Automatic task progress'}</h3><p><strong>{fmt(data.progress)}</strong> · {data.mode==='quantity'?`${data.items} eligible physical work items`:`${data.completed_tasks||0} of ${data.items} tasks completed`}</p>
    {data.note&&<p role="status" className="tp2-muted">{data.note}</p>}
    {data.mode==='quantity'&&<><p className="tp2-muted">Production 70% · QC 20% · QA 10%. Quantity is taken directly from planned work. No duplicate employee assignment is necessary.</p>
    {data.groups.length>0&&<div className="tp-scroll"><table><thead><tr><th>Unit</th><th>Planned</th><th>Production complete</th><th>QC passed</th><th>QA passed</th><th>Progress</th></tr></thead><tbody>{data.groups.map((g,i)=><tr key={`${g.unit}-${i}`}><td>{g.unit}</td><td>{g.total}</td><td>{g.production}</td><td>{g.qc}</td><td>{g.qa}</td><td>{g.progress}%</td></tr>)}</tbody></table></div>}
    <h3>Employee-wise live work allocation</h3><p className="tp2-muted">Current assignees from Project Operations. Each stage and measurement unit is shown separately.</p>
    {data.employees.length?<div className="tp-scroll"><table><thead><tr><th>Employee</th><th>Stage</th><th>Unit</th><th>Assigned quantity</th><th>Completed quantity</th><th>Files</th><th>Progress</th></tr></thead><tbody>{data.employees.map((e,i)=><tr key={`${e.employee_id}-${e.stage}-${i}`}><td>{e.name}</td><td>{e.stage.toUpperCase()}</td><td>{e.unit}</td><td>{e.total}</td><td>{e.done}</td><td>{e.finished}/{e.assigned}</td><td>{fmt(e.progress)}</td></tr>)}</tbody></table></div>:<p>No mapped employee assignments yet.</p>}</>}
  </section>
}
export function InternalTasks({c,tasks,employees,writable,busy,submit,save}:{c:Contribution;tasks:Task[];employees:Employee[];writable:boolean;busy:boolean;submit:Submit;save:(id:number|null,payload:unknown)=>Promise<unknown>}) {
  return <details open><summary>Assigned internal tasks ({tasks.filter(t=>t.status==='completed').length}/{tasks.filter(t=>t.status!=='cancelled').length} completed)</summary>
    <p>Each active task has equal weight. Adding or reopening a task recalculates project progress. Only your department can change its tasks.</p>
    {writable&&<form onSubmit={e=>submit(e,f=>save(null,{title:val(f,'title'),employee_id:Number(val(f,'employee')),due_date:val(f,'due')}),'Task registered')}><div className="tp-formrow"><label>Task<input name="title" required maxLength={255}/></label><label>Assign employee<select name="employee" required><option value="">Select employee</option>{employees.map(e=><option key={e.id} value={e.id}>{e.name} ({e.number})</option>)}</select></label><label>Task deadline<input name="due" type="date" defaultValue={c.due_date||undefined} min={c.start_date} required/></label></div><button disabled={busy}>Add task</button></form>}
    {!tasks.length&&<p>No tasks registered.</p>}
    {tasks.map(t=><details key={`${t.id}-${t.version}`}><summary>{t.title} · {t.employee_name} · {t.status.replace(/_/g,' ')} · {t.due_date}</summary>{writable&&<form onSubmit={e=>submit(e,f=>save(t.id,{title:val(f,'title'),employee_id:Number(val(f,'employee')),due_date:val(f,'due'),status:val(f,'status'),version:t.version,reason:val(f,'reason')}),'Task updated')}><div className="tp-formrow"><label>Task<input name="title" defaultValue={t.title} required maxLength={255}/></label><label>Employee<select name="employee" defaultValue={t.employee_id} required>{!employees.some(e=>e.id===t.employee_id)&&<option value={t.employee_id}>{t.employee_name} (inactive)</option>}{employees.map(e=><option key={e.id} value={e.id}>{e.name}</option>)}</select></label><label>Deadline<input type="date" name="due" defaultValue={t.due_date} min={c.start_date} required/></label><label>Status<select name="status" defaultValue={t.status}><option value="pending">Pending</option><option value="in_progress">In progress</option><option value="completed">Completed</option><option value="cancelled">Cancelled</option></select></label></div><label>Reason (required for reopening, cancellation or reassignment)<input name="reason"/></label><button disabled={busy}>Save task</button></form>}</details>)}
  </details>
}

export type OwnTask = {id:number;title:string;project_name:string;project_code:string;due_date:string;status:string;version:number}
export function MyInternalTasks({tasks,busy,submit,refresh,save}:{tasks:OwnTask[];busy:boolean;submit:Submit;refresh:()=>void;save:(id:number,payload:unknown)=>Promise<unknown>}) {
  const activeTasks = tasks.filter(task => task.status !== 'completed')
  const completedTasks = tasks.filter(task => task.status === 'completed')

  function renderTask(task: OwnTask) {
    const completed = task.status === 'completed'
    return (
      <details key={`${task.id}-${task.version}`} open={!completed}>
        <summary>{task.project_name} · {task.title} · Due {task.due_date}</summary>
        <form onSubmit={event => submit(event, form => save(task.id, {
          status: val(form, 'status'),
          version: task.version,
          reason: val(form, 'reason'),
        }), 'Task status updated')}>
          <label>Status
            <select name="status" defaultValue={task.status}>
              <option value="pending">Pending</option>
              <option value="in_progress">In progress</option>
              <option value="completed">Completed</option>
            </select>
          </label>
          <label>Reason (required when reopening a completed task)<input name="reason"/></label>
          <button disabled={busy}>Update task status</button>
        </form>
      </details>
    )
  }

  return (
    <section className="tp-panel">
      <div className="tp-heading">
        <div><h2>My assigned internal tasks</h2><p>Updating a task automatically updates department project progress.</p></div>
        <button onClick={refresh} disabled={busy}>Refresh tasks</button>
      </div>
      {activeTasks.length ? activeTasks.map(renderTask) : <p>No active internal tasks.</p>}
      <details>
        <summary>Completed task history ({completedTasks.length})</summary>
        {completedTasks.length ? completedTasks.map(renderTask) : <p>No completed tasks.</p>}
      </details>
    </section>
  )
}
