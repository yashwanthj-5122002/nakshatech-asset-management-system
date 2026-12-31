import { useState, type FormEvent } from 'react'
import type { Automatic, Contribution } from './dashboardMath'

export type Task = { id:number; title:string; employee_id:number; employee_name:string; due_date:string; status:string; version:number; rework_reason?:string|null; rework_count?:number }
type Employee = {id:number;name:string;number:string}
type Submit = (event:FormEvent<HTMLFormElement>, action:(data:FormData)=>Promise<unknown>,text?:string)=>void
const val=(f:FormData,k:string)=>String(f.get(k)||'')
const fmt=(p:number|null)=>p===null?'Not available':`${p}%`
const STATUS_LABELS: Record<string, string> = {
  pending: 'Pending',
  in_progress: 'In progress',
  rework: 'Rework',
  completed: 'Completed',
  cancelled: 'Cancelled',
}
const statusText = (s: string) => STATUS_LABELS[s] || s.replace(/_/g, ' ')

export function AutomaticProgress({data}:{data:Automatic}) {
  return <section className="tp-panel"><h3>{data.mode==='quantity'?'Live Production / QC / QA progress':'Automatic task progress'}</h3><p><strong>{fmt(data.progress)}</strong> · {data.mode==='quantity'?`${data.items} eligible physical work items`:`${data.completed_tasks||0} of ${data.items} tasks completed`}</p>
    {data.note&&<p role="status" className="tp2-muted">{data.note}</p>}
    {data.mode==='quantity'&&<><p className="tp2-muted">Production 70% · QC 20% · QA 10%. Quantity is taken directly from planned work. No duplicate employee assignment is necessary.</p>
    {data.groups.length>0&&<div className="tp-scroll"><table><thead><tr><th>Unit</th><th>Planned</th><th>Production complete</th><th>QC passed</th><th>QA passed</th><th>Progress</th></tr></thead><tbody>{data.groups.map((g,i)=><tr key={`${g.unit}-${i}`}><td>{g.unit}</td><td>{g.total}</td><td>{g.production}</td><td>{g.qc}</td><td>{g.qa}</td><td>{g.progress}%</td></tr>)}</tbody></table></div>}
    <h3>Employee-wise live work allocation</h3><p className="tp2-muted">Current assignees from Project Operations. Each stage and measurement unit is shown separately.</p>
    {data.employees.length?<div className="tp-scroll"><table><thead><tr><th>Employee</th><th>Stage</th><th>Unit</th><th>Assigned quantity</th><th>Completed quantity</th><th>Files</th><th>Progress</th></tr></thead><tbody>{data.employees.map((e,i)=><tr key={`${e.employee_id}-${e.stage}-${i}`}><td>{e.name}</td><td>{e.stage.toUpperCase()}</td><td>{e.unit}</td><td>{e.total}</td><td>{e.done}</td><td>{e.finished}/{e.assigned}</td><td>{fmt(e.progress)}</td></tr>)}</tbody></table></div>:<p>No mapped employee assignments yet.</p>}</>}
  </section>
}

export function InternalTasks({c,tasks,employees,writable,busy,submit,save,rework}:{c:Contribution;tasks:Task[];employees:Employee[];writable:boolean;busy:boolean;submit:Submit;save:(id:number|null,payload:unknown)=>Promise<unknown>;rework:(id:number,payload:{version:number;reason:string;employee_id?:number})=>Promise<unknown>}) {
  const [showAdd, setShowAdd] = useState(false)
  const [editingId, setEditingId] = useState<number | null>(null)
  const [reworkId, setReworkId] = useState<number | null>(null)
  const activeCount = tasks.filter(t => t.status !== 'cancelled').length
  const completedCount = tasks.filter(t => t.status === 'completed').length
  const reworkCount = tasks.filter(t => t.status === 'rework').length
  const editingTask = tasks.find(t => t.id === editingId) || null
  const reworkTask = tasks.find(t => t.id === reworkId) || null

  return (
    <section className="tp-panel tp2-task-section">
      <div className="tp-heading">
        <div>
          <h3>Assigned internal tasks ({completedCount}/{activeCount} completed{reworkCount ? ` · ${reworkCount} in rework` : ''})</h3>
          <p className="tp2-muted">Each active task has equal weight. Sending a task for rework or reopening it recalculates project progress.</p>
        </div>
        {writable && (
          <button
            type="button"
            className={showAdd ? 'tp2-btn-secondary' : undefined}
            onClick={() => { setShowAdd(v => !v); setEditingId(null); setReworkId(null) }}
          >
            {showAdd ? 'Close form' : '+ Add task'}
          </button>
        )}
      </div>

      {writable && showAdd && (
        <form
          className="tp2-task-box"
          onSubmit={e => submit(e, async f => {
            await save(null, { title: val(f, 'title'), employee_id: Number(val(f, 'employee')), due_date: val(f, 'due') })
            setShowAdd(false)
          }, 'Task registered')}
        >
          <h4>New internal task</h4>
          <div className="tp-formrow">
            <label>Task<input name="title" required maxLength={255} placeholder="Describe the deliverable" /></label>
            <label>Assign employee
              <select name="employee" required>
                <option value="">Select employee</option>
                {employees.map(e => <option key={e.id} value={e.id}>{e.name} ({e.number})</option>)}
              </select>
            </label>
            <label>Task deadline<input name="due" type="date" defaultValue={c.due_date || undefined} min={c.start_date} required /></label>
          </div>
          <div className="tp-actions">
            <button disabled={busy}>Add task</button>
            <button type="button" className="tp2-btn-secondary" onClick={() => setShowAdd(false)}>Cancel</button>
          </div>
        </form>
      )}

      {!tasks.length ? (
        <p className="tp2-muted">No tasks registered yet.</p>
      ) : (
        <div className="tp-scroll">
          <table className="tp2-task-table">
            <thead>
              <tr>
                <th>Task</th>
                <th>Assigned employee</th>
                <th>Deadline</th>
                <th>Status</th>
                {writable && <th>Actions</th>}
              </tr>
            </thead>
            <tbody>
              {tasks.map(t => (
                <tr key={`${t.id}-${t.version}`}>
                  <td>
                    <div className="tp2-task-title">
                      <strong>{t.title}</strong>
                      {(t.rework_count ?? 0) > 0 && (
                        <span className="tp2-rework-count">Reworked ×{t.rework_count}</span>
                      )}
                    </div>
                    {t.rework_reason && (
                      <div className="tp2-rework-note">
                        <strong>Rework feedback:</strong> {t.rework_reason}
                      </div>
                    )}
                  </td>
                  <td>{t.employee_name}</td>
                  <td>{t.due_date}</td>
                  <td>
                    <span className={`tp2-badge tp2-badge-${t.status}`}>{statusText(t.status)}</span>
                  </td>
                  {writable && (
                    <td>
                      <div className="tp-actions">
                        {t.status !== 'cancelled' && (
                          <button
                            type="button"
                            className="tp2-btn-warn tp2-btn-sm"
                            disabled={busy}
                            onClick={() => { setReworkId(t.id); setEditingId(null); setShowAdd(false) }}
                          >
                            Rework
                          </button>
                        )}
                        <button
                          type="button"
                          className="tp2-btn-secondary tp2-btn-sm"
                          disabled={busy}
                          onClick={() => { setEditingId(t.id); setReworkId(null); setShowAdd(false) }}
                        >
                          Edit
                        </button>
                      </div>
                    </td>
                  )}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {writable && reworkTask && (
        <form
          key={`rework-${reworkTask.id}-${reworkTask.version}`}
          className="tp2-task-box tp2-task-box-warn"
          onSubmit={e => submit(e, async f => {
            await rework(reworkTask.id, {
              version: reworkTask.version,
              reason: val(f, 'reason'),
              employee_id: Number(val(f, 'employee')),
            })
            setReworkId(null)
          }, 'Task sent for rework')}
        >
          <h4>Send task for rework: {reworkTask.title}</h4>
          <p className="tp2-muted">Currently assigned to {reworkTask.employee_name}. You can keep the same employee or reassign to another team member.</p>
          <div className="tp-formrow">
            <label>Assign / Reassign employee
              <select name="employee" defaultValue={reworkTask.employee_id} required>
                {!employees.some(e => e.id === reworkTask.employee_id) && (
                  <option value={reworkTask.employee_id}>{reworkTask.employee_name} (inactive)</option>
                )}
                {employees.map(e => <option key={e.id} value={e.id}>{e.name} ({e.number})</option>)}
              </select>
            </label>
          </div>
          <label>What needs to be reworked? (required)
            <textarea name="reason" required maxLength={4000} placeholder="Explain what is missing or needs correction..." />
          </label>
          <div className="tp-actions">
            <button className="tp2-btn-warn" disabled={busy}>Send for rework</button>
            <button type="button" className="tp2-btn-secondary" onClick={() => setReworkId(null)}>Cancel</button>
          </div>
        </form>
      )}

      {writable && editingTask && (
        <form
          key={`edit-${editingTask.id}-${editingTask.version}`}
          className="tp2-task-box"
          onSubmit={e => submit(e, async f => {
            await save(editingTask.id, {
              title: val(f, 'title'),
              employee_id: Number(val(f, 'employee')),
              due_date: val(f, 'due'),
              status: val(f, 'status'),
              version: editingTask.version,
              reason: val(f, 'reason'),
            })
            setEditingId(null)
          }, 'Task updated')}
        >
          <h4>Edit task: {editingTask.title}</h4>
          <div className="tp-formrow">
            <label>Task<input name="title" defaultValue={editingTask.title} required maxLength={255} /></label>
            <label>Assign / Reassign employee
              <select name="employee" defaultValue={editingTask.employee_id} required>
                {!employees.some(e => e.id === editingTask.employee_id) && (
                  <option value={editingTask.employee_id}>{editingTask.employee_name} (inactive)</option>
                )}
                {employees.map(e => <option key={e.id} value={e.id}>{e.name} ({e.number})</option>)}
              </select>
            </label>
            <label>Deadline<input type="date" name="due" defaultValue={editingTask.due_date} min={c.start_date} required /></label>
            <label>Status
              <select name="status" defaultValue={editingTask.status}>
                <option value="pending">Pending</option>
                <option value="in_progress">In progress</option>
                <option value="rework">Rework</option>
                <option value="completed">Completed</option>
                <option value="cancelled">Cancelled</option>
              </select>
            </label>
          </div>
          <label>Reason (required for rework, reopening, cancellation or reassignment)<input name="reason" /></label>
          <div className="tp-actions">
            <button disabled={busy}>Save task</button>
            <button type="button" className="tp2-btn-secondary" onClick={() => setEditingId(null)}>Cancel</button>
          </div>
        </form>
      )}
    </section>
  )
}

export type OwnTask = {id:number;title:string;project_name:string;project_code:string;due_date:string;status:string;version:number;rework_reason?:string|null;rework_count?:number}
export function MyInternalTasks({tasks,busy,submit,refresh,save}:{tasks:OwnTask[];busy:boolean;submit:Submit;refresh:()=>void;save:(id:number,payload:unknown)=>Promise<unknown>}) {
  const activeTasks = tasks.filter(task => task.status !== 'completed')
  const completedTasks = tasks.filter(task => task.status === 'completed')

  function renderTask(task: OwnTask) {
    return (
      <div key={`${task.id}-${task.version}`} className={`tp2-task-box ${task.status === 'rework' ? 'tp2-task-box-warn' : ''}`}>
        <div className="tp-heading">
          <div>
            <strong>{task.project_name} · {task.title}</strong>
            <p className="tp2-muted">Due {task.due_date}{(task.rework_count ?? 0) > 0 ? ` · Reworked ×${task.rework_count}` : ''}</p>
          </div>
          <span className={`tp2-badge tp2-badge-${task.status}`}>{statusText(task.status)}</span>
        </div>
        {task.rework_reason && (
          <div className="tp2-rework-note">
            <strong>Rework feedback:</strong> {task.rework_reason}
          </div>
        )}
        <form onSubmit={event => submit(event, form => save(task.id, {
          status: val(form, 'status'),
          version: task.version,
          reason: val(form, 'reason'),
        }), 'Task status updated')}>
          <div className="tp-formrow">
            <label>Status
              <select name="status" defaultValue={task.status === 'rework' ? 'in_progress' : task.status}>
                <option value="pending">Pending</option>
                <option value="in_progress">In progress</option>
                <option value="completed">Completed</option>
              </select>
            </label>
            <label>Note / Reason (required when reopening a completed task)<input name="reason" /></label>
          </div>
          <button disabled={busy}>Update task status</button>
        </form>
      </div>
    )
  }

  return (
    <section className="tp-panel">
      <div className="tp-heading">
        <div><h2>My assigned internal tasks</h2><p className="tp2-muted">Updating a task automatically updates department project progress.</p></div>
        <button type="button" className="tp2-btn-secondary" onClick={refresh} disabled={busy}>Refresh tasks</button>
      </div>
      {activeTasks.length ? activeTasks.map(renderTask) : <p className="tp2-muted">No active internal tasks.</p>}
      <details>
        <summary>Completed task history ({completedTasks.length})</summary>
        {completedTasks.length ? completedTasks.map(renderTask) : <p className="tp2-muted">No completed tasks.</p>}
      </details>
    </section>
  )
}
