import { useEffect, useId, useRef, useState, type FormEvent, type ReactNode } from 'react'
import { apiFetch, downloadFile } from '../../lib/api'

type Day = {
  date: string; weekday: string; status: string; check_in: string | null; check_out: string | null
  duration_seconds: number | null; missing_punch: boolean; invalid_punch: boolean; scheduled: boolean | null
  approved_leave: { type: string; duration: string; session: string | null }[]
  holidays: string[]; explanation: string | null; explanation_status: string | null; hr_note: string | null
  corrected: boolean; version: string; can_correct: boolean
}
type Leave = {
  id: number; applied_at: string; leave_type: string; from_date: string; to_date: string; duration: string
  half_day_session: string | null; chargeable_days: number | null; reason: string; status: string
  effective_status: string; cancellation_status: string | null; decision_note: string | null
}
type Audit = {
  date: string; revision: number; original_in: string | null; original_out: string | null
  previous_in: string | null; previous_out: string | null; corrected_in: string | null; corrected_out: string | null
  reason: string; corrected_by: string; corrected_at: string
}
type Balance = {
  year: number; configured: boolean; employment_stage: string | null; policy_effective_year?: number
  period_start?: string; period_end?: string; unpaid_in_report_period: number | null; notice: string
  balances: { leave_type: string; entitled: number | null; approved_chargeable_days?: number
    pending_chargeable_days?: number; remaining_provisional: number | null }[]
}
type Report = {
  employee: { user_id: number; name: string; employee_id: string | null; department: string | null
    category: string | null; verified_joining_date: string | null; current_status: string }
  summary: { scheduled: number | null; recorded: number; completed: number; missing: number; total_seconds: number
    average_seconds: number | null; approved_leave: number | null; half_days: number | null
    paid_consumed: number | null; unpaid_consumed: number | null }
  attendance: Day[]; leave_history: Leave[]; leave_counts: Record<string, number>
  leave_distribution: Record<string, number | null>; balances: Balance[]; audit: Audit[]
}

const tabs = ['Overview', 'Attendance', 'Leave History', 'Leave Balance', 'Audit History'] as const
const istDate = new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Kolkata', year: 'numeric', month: '2-digit', day: '2-digit' })
const istTimestamp = new Intl.DateTimeFormat('en-IN', { timeZone: 'Asia/Kolkata', dateStyle: 'medium', timeStyle: 'medium' })
const label = (value: string | null | undefined) => value ? value.replaceAll('_', ' ').replace(/\b\w/g, char => char.toUpperCase()) : '—'
const stamp = (value: string | null) => value ? istTimestamp.format(new Date(value)) : '—'
const duration = (seconds: number | null) => {
  if (seconds === null) return '—'
  const minutes = Math.floor(seconds / 60)
  return `${Math.floor(minutes / 60)} h ${String(minutes % 60).padStart(2, '0')} min`
}
const errorText = (error: unknown) => error instanceof Error ? error.message : 'Request failed'
const lastDay = (year: number, month: number) => new Date(Date.UTC(year, month, 0)).getUTCDate()
const toISTInput = (value: string | null) => value ? new Date(Date.parse(value) + 330 * 60_000).toISOString().slice(0, 19) : ''
const inputToISO = (value: string, original: string | null) =>
  value === toISTInput(original) || (value.length === 16 && `${value}:00` === toISTInput(original)) ? original :
    value ? `${value}+05:30` : null

function Table({ headings, children }: { headings: string[]; children: ReactNode }) {
  return <div className="hrms-table-wrap hrms-profile-table" tabIndex={0}>
    <table><thead><tr>{headings.map(heading => <th key={heading} scope="col">{heading}</th>)}</tr></thead>
      <tbody>{children}</tbody></table>
  </div>
}

function Paged<T>({ rows, size = 15, render }: { rows: T[]; size?: number; render: (rows: T[]) => ReactNode }) {
  const [page, setPage] = useState(0)
  if (!rows.length) return <p className="hrms-muted">No records match this view.</p>
  const current = Math.min(page, Math.ceil(rows.length / size) - 1)
  const start = current * size
  return <>
    {render(rows.slice(start, start + size))}
    {rows.length > size && <div className="hrms-department-pagination">
      <span aria-live="polite">{start + 1}–{Math.min(start + size, rows.length)} of {rows.length}</span>
      <div className="hrms-actions">
        <button type="button" className="hrms-small" disabled={!current} onClick={() => setPage(current - 1)}>Previous</button>
        <button type="button" className="hrms-small" disabled={start + size >= rows.length} onClick={() => setPage(current + 1)}>Next</button>
      </div>
    </div>}
  </>
}

function Overview({ report }: { report: Report }) {
  const data = report.summary
  const metrics = [
    ['Scheduled working days', data.scheduled], ['Days with recorded attendance', data.recorded],
    ['Completed attendance days', data.completed], ['Approved chargeable leave days', data.approved_leave],
    ['Approved half-day leaves', data.half_days], ['Paid leave consumed', data.paid_consumed],
    ['Unpaid leave consumed', data.unpaid_consumed], ['Total recorded hours', duration(data.total_seconds)],
    ['Average daily recorded hours', duration(data.average_seconds)], ['Missing punch days', data.missing],
    ...report.balances.map(balance => [`Remaining paid leave · ${balance.year}`, balance.balances.find(item => item.leave_type === 'paid')?.remaining_provisional]),
  ]
  const chartDays = report.attendance.filter(day => day.duration_seconds !== null).reverse()
  const maxDuration = Math.max(1, ...chartDays.map(day => day.duration_seconds ?? 0))
  const maxLeave = Math.max(1, ...Object.values(report.leave_distribution).map(value => value ?? 0))
  return <>
    <dl className="hrms-profile-metrics">{metrics.map(([name, value]) => <div key={name}><dt>{name}</dt><dd>{value ?? 'Unconfigured'}</dd></div>)}</dl>
    <p className="hrms-muted">Attendance totals cover elapsed dates. A missing punch is not an absence decision. Leave consumption is for this reporting period. Paid balance follows the applicable policy allowance period.</p>
    <div className="hrms-profile-charts">
      <section><h4>Daily recorded hours</h4>
        <Paged rows={chartDays} size={10} render={days => <ul className="hrms-profile-bars">
          {days.map(day => <li key={day.date}><span>{day.date}</span>
            <span className="hrms-profile-bar" aria-hidden="true"><i style={{ width: `${100 * (day.duration_seconds ?? 0) / maxDuration}%` }}/></span>
            <strong>{duration(day.duration_seconds)}</strong></li>)}
        </ul>}/>
      </section>
      <section><h4>Approved leave by type</h4>
        <ul className="hrms-profile-bars">{Object.entries(report.leave_distribution).map(([kind, value]) =>
          <li key={kind}><span>{label(kind)}</span><span className="hrms-profile-bar" aria-hidden="true">
            <i style={{ width: `${100 * (value ?? 0) / maxLeave}%` }}/>
          </span><strong>{value === null ? 'Unconfigured' : `${value} d`}</strong></li>)}</ul>
      </section>
    </div>
  </>
}

function CorrectionForm({ day, employeeId, onClose, onSaved, onConflict }: {
  day: Day; employeeId: number; onClose: () => void; onSaved: () => void; onConflict: () => void
}) {
  const [checkIn, setCheckIn] = useState(toISTInput(day.check_in))
  const [checkOut, setCheckOut] = useState(toISTInput(day.check_out))
  const [reason, setReason] = useState('')
  const [confirmed, setConfirmed] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const firstInput = useRef<HTMLInputElement>(null)
  useEffect(() => { firstInput.current?.focus() }, [])
  async function save(event: FormEvent) {
    event.preventDefault()
    if (busy || !confirmed) return
    setBusy(true)
    setError('')
    try {
      await apiFetch(`/hrms/hr/employees/${employeeId}/attendance/${day.date}/corrections`, {
        method: 'POST', body: JSON.stringify({
          expected_version: day.version, reason, confirmed,
          check_in: inputToISO(checkIn, day.check_in), check_out: inputToISO(checkOut, day.check_out),
        }),
      })
      onSaved()
    } catch (error) { setError(errorText(error)) }
    finally { setBusy(false) }
  }
  return <form className="hrms-form hrms-correction-form" onSubmit={event => void save(event)}>
    <h4 className="hrms-form-wide">Correct attendance for {day.date}</h4>
    <p className="hrms-muted hrms-form-wide">Current punches (IST) · In {stamp(day.check_in)} · Out {stamp(day.check_out)}</p>
    <label>Corrected check-in (IST)<input ref={firstInput} type="datetime-local" step="1" value={checkIn} disabled={busy}
      onChange={event => { setCheckIn(event.target.value); setConfirmed(false) }}/></label>
    <label>Corrected check-out (IST)<input type="datetime-local" step="1" value={checkOut} disabled={busy}
      onChange={event => { setCheckOut(event.target.value); setConfirmed(false) }}/></label>
    <label className="hrms-form-wide">Correction reason<textarea required rows={2} minLength={8} maxLength={1000} value={reason} disabled={busy}
      onChange={event => { setReason(event.target.value); setConfirmed(false) }}/></label>
    <label className="hrms-form-wide"><input type="checkbox" required checked={confirmed} disabled={busy} onChange={event => setConfirmed(event.target.checked)}/> Confirm the corrected punches</label>
    {error && <div className="hrms-error hrms-form-wide" role="alert">{error}</div>}
    <div className="hrms-actions hrms-form-wide">
      <button type="submit" className="hrms-primary" disabled={busy || !confirmed}>Save correction</button>
      <button type="button" className="hrms-secondary" disabled={busy} onClick={onClose}>Cancel</button>
      {error && <button type="button" className="hrms-small" disabled={busy} onClick={onConflict}>Reload punches</button>}
    </div>
  </form>
}

function Attendance({ report, onSaved, reload }: { report: Report; onSaved: () => void; reload: () => void }) {
  const [filter, setFilter] = useState('')
  const [editing, setEditing] = useState<Day | null>(null)
  const statuses = [...new Set(report.attendance.map(day => day.status))].sort()
  const filtered = report.attendance.filter(day => !filter || (filter === 'missing' ? day.missing_punch : day.status === filter))
  return <>
    <label className="hrms-profile-filter">Attendance filter<select value={filter} onChange={event => setFilter(event.target.value)}>
      <option value="">All records</option><option value="missing">Missing punches</option>
      {statuses.map(status => <option key={status} value={status}>{label(status)}</option>)}
    </select></label>
    {editing && <CorrectionForm key={editing.date} day={editing} employeeId={report.employee.user_id} onClose={() => setEditing(null)}
      onSaved={() => { setEditing(null); onSaved() }} onConflict={() => { setEditing(null); reload() }}/>}
    <Paged key={filter} rows={filtered} render={days => <Table headings={['Date', 'Check-in IST', 'Check-out IST', 'Recorded hours', 'Status', 'Leave / holiday', 'Explanation and HR decision', 'Correction']}>
      {days.map(day => <tr key={day.date}>
        <td>{day.date}<small>{day.weekday}</small></td><td>{stamp(day.check_in)}</td><td>{stamp(day.check_out)}</td>
        <td>{duration(day.duration_seconds)}</td><td><span className={`hrms-status hrms-status--${day.status}`}>{label(day.status)}</span>
          {day.missing_punch && <small>Missing punch</small>}
          {day.scheduled === false && day.status !== 'holiday' && day.status !== 'non_working_day' && <small>Non-working day</small>}</td>
        <td>{day.holidays.map(name => <div key={name}>{name}</div>)}
          {day.approved_leave.map((leave, index) => <div key={index}>{label(leave.type)} · {label(leave.duration)}{leave.session && ` · ${label(leave.session)}`}</div>)}
          {!day.holidays.length && !day.approved_leave.length && '—'}</td>
        <td>{day.explanation || '—'}{day.explanation_status && <small>{label(day.explanation_status)}{day.hr_note && ` · ${day.hr_note}`}</small>}</td>
        <td>{day.corrected && <small>Corrected</small>}{day.can_correct && <button type="button" className="hrms-small"
          onClick={() => setEditing(day)}>Edit Attendance</button>}</td>
      </tr>)}
    </Table>}/>
  </>
}

function LeaveHistory({ report }: { report: Report }) {
  const [kind, setKind] = useState('')
  const [status, setStatus] = useState('')
  const rows = report.leave_history.filter(row => (!kind || row.leave_type === kind) && (!status || row.effective_status === status))
  return <>
    <dl className="hrms-profile-metrics">{Object.entries(report.leave_counts).map(([key, value]) =>
      <div key={key}><dt>{label(key)} applications</dt><dd>{value}</dd></div>)}</dl>
    <div className="hrms-actions">
      <label>Leave type<select value={kind} onChange={event => setKind(event.target.value)}><option value="">All types</option>
        {['paid', 'casual', 'sick', 'earned', 'unpaid'].map(value => <option key={value} value={value}>{label(value)}</option>)}</select></label>
      <label>Application status<select value={status} onChange={event => setStatus(event.target.value)}><option value="">All statuses</option>
        {Object.keys(report.leave_counts).map(value => <option key={value} value={value}>{label(value)}</option>)}</select></label>
    </div>
    <Paged key={JSON.stringify([kind, status])} rows={rows} render={leaves => <Table headings={['Applied IST', 'Type', 'Dates', 'Duration', 'Period chargeable days', 'Reason', 'Approval', 'Cancellation', 'HR note']}>
      {leaves.map(row => <tr key={row.id}><td>{stamp(row.applied_at)}</td><td>{label(row.leave_type)}</td>
        <td>{row.from_date}<br/>{row.to_date}</td><td>{label(row.duration)}{row.half_day_session && <small>{label(row.half_day_session)}</small>}</td>
        <td>{row.chargeable_days ?? 'Unconfigured'}</td><td>{row.reason}</td><td>{label(row.status)}</td>
        <td>{label(row.cancellation_status)}</td><td>{row.decision_note || '—'}</td></tr>)}
    </Table>}/>
  </>
}

function LeaveBalance({ report }: { report: Report }) {
  return <>{report.balances.map(balance => {
    const paid = balance.balances.find(row => row.leave_type === 'paid')
    return <section className="hrms-profile-balance" key={balance.year}>
      <h4>Leave balance · {balance.year}</h4>
      <p className="hrms-muted">{balance.notice}</p>
      {balance.configured && <p className="hrms-muted">Allowance period {balance.period_start} to {balance.period_end}. The shared paid pool covers Paid, Casual, Sick and Earned leave.</p>}
      <dl className="hrms-profile-metrics">
        {[
          ['Employment category', label(report.employee.category)], ['Service stage', label(balance.employment_stage)],
          ['Applicable policy year', balance.policy_effective_year], ['Paid entitlement', paid?.entitled],
          ['Approved paid leave consumed', paid?.approved_chargeable_days], ['Pending paid leave days', paid?.pending_chargeable_days],
          ['Available paid balance', paid?.remaining_provisional], ['Unpaid leave in reporting period', balance.unpaid_in_report_period],
        ].map(([key, value]) => <div key={key}><dt>{key}</dt><dd>{value ?? 'Unconfigured'}</dd></div>)}
      </dl>
    </section>
  })}</>
}

function AuditHistory({ rows }: { rows: Audit[] }) {
  return <Paged rows={rows} render={audit => <Table headings={['Date / revision', 'Original punches IST', 'Previous punches IST', 'Corrected punches IST', 'Reason', 'Corrected by', 'Corrected at IST']}>
    {audit.map(row => <tr key={`${row.date}-${row.revision}`}>
      <td>{row.date}<small>Revision {row.revision}</small></td>
      <td>{stamp(row.original_in)}<br/>{stamp(row.original_out)}</td>
      <td>{stamp(row.previous_in)}<br/>{stamp(row.previous_out)}</td>
      <td>{stamp(row.corrected_in)}<br/>{stamp(row.corrected_out)}</td>
      <td>{row.reason}</td><td>{row.corrected_by}</td><td>{stamp(row.corrected_at)}</td>
    </tr>)}
  </Table>}/>
}

export function EmployeeAttendanceProfile({ employeeId, name, onClose, onSaved }: {
  employeeId: number; name: string; onClose: () => void; onSaved: () => void
}) {
  const today = istDate.format(new Date())
  const tabId = useId()
  const [mode, setMode] = useState<'monthly' | 'yearly' | 'custom'>('monthly')
  const [year, setYear] = useState(today.slice(0, 4))
  const [month, setMonth] = useState(today.slice(5, 7))
  const [from, setFrom] = useState(`${today.slice(0, 7)}-01`)
  const [to, setTo] = useState(today)
  const [tab, setTab] = useState<(typeof tabs)[number]>('Overview')
  const [result, setResult] = useState<{ key: string; report?: Report; error?: string } | null>(null)
  const [revision, setRevision] = useState(0)
  const [exporting, setExporting] = useState(false)
  const [exportError, setExportError] = useState('')
  const [notice, setNotice] = useState('')
  const start = mode === 'custom' ? from : mode === 'yearly' ? `${year}-01-01` : `${year}-${month}-01`
  const end = mode === 'custom' ? to : mode === 'yearly' ? `${year}-12-31` : `${year}-${month}-${lastDay(Number(year), Number(month))}`
  const valid = Boolean(start && end && start <= end && start >= '2020-01-01' && end <= '2100-12-31' &&
    (Date.parse(end) - Date.parse(start)) / 86_400_000 < 1830)
  const path = `/hrms/hr/employees/${employeeId}/attendance-profile`
  const query = `?from_date=${start}&to_date=${end}`
  const key = `${path}${query}#${revision}`
  const report = valid && result?.key === key ? result.report : undefined
  const error = valid && result?.key === key ? result.error : undefined
  const reload = () => setRevision(previous => previous + 1)

  useEffect(() => {
    if (!valid) return
    const controller = new AbortController()
    void apiFetch<Report>(path + query, { signal: controller.signal })
      .then(report => { if (!controller.signal.aborted) setResult({ key, report }) })
      .catch(error => { if (!controller.signal.aborted) setResult({ key, error: errorText(error) }) })
    return () => controller.abort()
  }, [valid, path, query, key])

  async function exportReport(format: 'xlsx' | 'pdf') {
    setExporting(true)
    setExportError('')
    try { await downloadFile(`${path}/export/${format}${query}`, `attendance-${employeeId}-${start}-${end}.${format}`) }
    catch (error) { setExportError(errorText(error)) }
    finally { setExporting(false) }
  }

  return <section className="hrms-employee-profile" aria-label={`${name} attendance and leave profile`}>
    <div className="hrms-row"><h3>{name} · Attendance &amp; leave profile</h3>
      <button type="button" className="hrms-small" onClick={onClose}>Close profile</button>
    </div>
    {report && <p className="hrms-muted">{report.employee.employee_id || `User ${employeeId}`} · {report.employee.department?.trim() || 'Unassigned Department'} · {report.employee.category ? label(report.employee.category) : 'Category unconfigured'} · Verified joining {report.employee.verified_joining_date ?? 'unconfigured'} · Current status {label(report.employee.current_status)}</p>}
    <div className="hrms-profile-controls">
      <label>Reporting period<select value={mode} onChange={event => setMode(event.target.value as typeof mode)}>
        <option value="monthly">Monthly</option><option value="yearly">Yearly</option><option value="custom">Custom date range</option>
      </select></label>
      {mode === 'monthly' && <label>Month<select value={month} onChange={event => setMonth(event.target.value)}>
        {Array.from({ length: 12 }, (_, index) => <option key={index} value={String(index + 1).padStart(2, '0')}>
          {new Intl.DateTimeFormat('en-IN', { month: 'long', timeZone: 'UTC' }).format(new Date(Date.UTC(2020, index, 1)))}
        </option>)}
      </select></label>}
      {mode !== 'custom' ? <label>Year<input type="number" value={year} min={2020} max={2100} onChange={event => setYear(event.target.value)}/></label> :
        <><label>From<input type="date" value={from} max={to || '2100-12-31'} min="2020-01-01" onChange={event => setFrom(event.target.value)}/></label>
          <label>To<input type="date" value={to} min={from || '2020-01-01'} max="2100-12-31" onChange={event => setTo(event.target.value)}/></label></>}
      <div className="hrms-actions">
        <button type="button" className="hrms-secondary" disabled={!report || exporting} onClick={() => void exportReport('xlsx')}>Export Excel</button>
        <button type="button" className="hrms-secondary" disabled={!report || exporting} onClick={() => void exportReport('pdf')}>Export PDF</button>
      </div>
    </div>
    {notice && <p role="status" className="hrms-success">{notice}</p>}
    {exportError && <p role="alert" className="hrms-error">{exportError}</p>}
    {!valid && <p className="hrms-error" role="alert">Choose an ordered date range of up to five years between 2020 and 2100.</p>}
    {error && <div className="hrms-error" role="alert">{error} <button type="button" className="hrms-small" onClick={reload}>Retry</button></div>}
    {valid && !error && !report && <p role="status" className="hrms-muted">Loading employee profile…</p>}
    {report && <>
      <div className="hrms-profile-tabs" role="tablist" aria-label="Profile views">
        {tabs.map((value, index) => <button type="button" role="tab" className="hrms-small" key={value}
          id={`${tabId}-${index}`} aria-controls={`${tabId}-panel`} aria-selected={tab === value}
          tabIndex={tab === value ? 0 : -1} onClick={() => setTab(value)} onKeyDown={event => {
            const nextByKey: Partial<Record<string, number>> = {
              ArrowRight: (index + 1) % tabs.length, ArrowLeft: (index + tabs.length - 1) % tabs.length,
              Home: 0, End: tabs.length - 1,
            }
            const next = nextByKey[event.key]
            if (next === undefined) return
            event.preventDefault()
            setTab(tabs[next])
            event.currentTarget.parentElement?.querySelectorAll('button')[next]?.focus()
          }}>{value}</button>)}
      </div>
      <div className="hrms-profile-view" key={key} role="tabpanel" id={`${tabId}-panel`} aria-labelledby={`${tabId}-${tabs.indexOf(tab)}`}>
        {tab === 'Overview' && <Overview report={report}/>}
        {tab === 'Attendance' && <Attendance report={report} reload={reload} onSaved={() => { setNotice('Attendance correction saved.'); reload(); onSaved() }}/>}
        {tab === 'Leave History' && <LeaveHistory report={report}/>}
        {tab === 'Leave Balance' && <LeaveBalance report={report}/>}
        {tab === 'Audit History' && <AuditHistory rows={report.audit}/>}
      </div>
    </>}
  </section>
}
