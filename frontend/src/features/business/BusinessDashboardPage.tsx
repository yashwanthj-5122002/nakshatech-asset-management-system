import { CheckCircle2, FolderOpen, History, IndianRupee, RefreshCcw, Save, TrendingUp, Wand2, WalletCards } from 'lucide-react'
import { useCallback, useEffect, useMemo, useState } from 'react'
import { DashboardHeader } from '../../components/DashboardHeader'
import { useAuth } from '../../context/AuthContext'
import { apiFetch } from '../../lib/api'
import type { BusinessBreakdownRow, BusinessHistoryEntry, BusinessOverview, BusinessRecordRow } from '../../types'
import { BusinessAnalyticsModal, type AnalyticsDimension } from './BusinessAnalyticsModal'
import '../finance/finance-expenses.css'
import './business.css'
import {
  businessDepartments,
  businessSourceLabel,
  businessStatusTone,
  businessViewerLabel,
  canEnterBusiness,
  canSeeBusinessTotals,
  currentReportingMonth,
  formatInr,
  monthLabel,
} from './business-utils'

interface Draft {
  amount_total: string
  amount_released: string
  amount_pending: string
  department_code: string
  notes: string
}

const PROJECT_PAGE_SIZE = 10
const ALL = 'all'

interface ProjectFilters {
  search: string
  client: string
  bd: string
  department: string
  manager: string
  billing: string
  record: string
  showAll: boolean
}

const EMPTY_FILTERS: ProjectFilters = { search: '', client: ALL, bd: ALL, department: ALL, manager: ALL, billing: ALL, record: ALL, showAll: false }

const clientOf = (row: BusinessRecordRow) => row.client_name || 'Unassigned client'
const bdOf = (row: BusinessRecordRow) => row.bd_executive_name || 'Unassigned BD'
const managerOf = (row: BusinessRecordRow) => row.project_manager_name || 'PM not assigned'
const recordStatusOf = (row: BusinessRecordRow) => (row.record_id == null ? 'Live' : row.status)

function hasFinancialActivity(row: BusinessRecordRow): boolean {
  return row.record_id != null
    || row.billing.invoice_count > 0
    || row.billing.payment_count > 0
    || row.amount_total > 0
    || row.amount_released > 0
    || row.amount_pending > 0
}

function billingStatusOf(row: BusinessRecordRow): string {
  if (row.amount_total <= 0.004 && row.amount_released <= 0.004) return 'No billing'
  if (row.amount_pending <= 0.004) return 'Fully paid'
  if (row.amount_released > 0.004) return 'Partially paid'
  return 'Unpaid'
}

type HistoryState = { row: BusinessRecordRow; entries: BusinessHistoryEntry[] } | null

function toNumber(value: string): number | null {
  const parsed = Number(value)
  if (!Number.isFinite(parsed) || parsed < 0) return null
  return parsed
}

function draftFromBilling(row: BusinessRecordRow): Draft {
  return {
    amount_total: String(row.billing.total ?? 0),
    amount_released: String(row.billing.released ?? 0),
    amount_pending: String(row.billing.pending ?? 0),
    department_code: row.department_code,
    notes: '',
  }
}

function billingDiffers(row: BusinessRecordRow): boolean {
  if (row.record_id == null) return false
  return Math.abs(row.amount_total - row.billing.total) > 0.004
    || Math.abs(row.amount_released - row.billing.released) > 0.004
    || Math.abs(row.amount_pending - row.billing.pending) > 0.004
}

function DraftInput({
  label,
  value,
  onChange,
  disabled,
}: {
  label: string
  value: string
  onChange: (next: string) => void
  disabled: boolean
}) {
  return (
    <label style={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
      <span style={{ fontSize: '0.68rem', color: '#5a6b7c', textTransform: 'uppercase', letterSpacing: '0.03em' }}>{label}</span>
      <input
        className="business-amount-input"
        type="number"
        min={0}
        step="0.01"
        inputMode="decimal"
        value={value}
        disabled={disabled}
        onChange={(event) => onChange(event.target.value)}
      />
    </label>
  )
}

export function BusinessDashboardPage({ employeeScoped = false }: { employeeScoped?: boolean } = {}) {
  const { user } = useAuth()
  const role = user?.role
  const isFinance = !employeeScoped && canEnterBusiness(role)
  const isPrivileged = employeeScoped || canSeeBusinessTotals(role)
  const canVerify = !employeeScoped && (role === 'management' || role === 'software_team')
  const overviewPath = employeeScoped ? '/bd-employee/direct/business/overview' : '/business/overview'

  const [month, setMonth] = useState(currentReportingMonth)
  const [data, setData] = useState<BusinessOverview | null>(null)
  const [drafts, setDrafts] = useState<Record<number, Draft>>({})
  const [history, setHistory] = useState<HistoryState>(null)
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [savedRow, setSavedRow] = useState<number | null>(null)
  const [analyticsSelection, setAnalyticsSelection] = useState<{ dimension: AnalyticsDimension; item: BusinessBreakdownRow } | null>(null)
  // Rows open for editing: the table stays a compact read-only view until Finance chooses to edit a row.
  const [editing, setEditing] = useState<Set<number>>(new Set())
  const setRowEditing = (projectId: number, on: boolean) => setEditing((current) => {
    const next = new Set(current)
    if (on) next.add(projectId)
    else next.delete(projectId)
    return next
  })

  const load = useCallback(() => {
    setLoading(true)
    setError('')
    setHistory(null)
    void apiFetch<BusinessOverview>(`${overviewPath}?month=${encodeURIComponent(month)}`)
      .then((payload) => setData(payload))
      .catch((err) => setError(err instanceof Error ? err.message : 'Could not load Business data'))
      .finally(() => setLoading(false))
  }, [month, overviewPath])

  useEffect(load, [load])

  // Not-yet-saved rows start from the Billing & Invoices figures so Finance only has to verify and save.
  useEffect(() => {
    if (!data) return
    const next: Record<number, Draft> = {}
    for (const row of data.rows) {
      const saved = row.record_id != null
      next[row.project_id] = saved
        ? {
            amount_total: String(row.amount_total ?? 0),
            amount_released: String(row.amount_released ?? 0),
            amount_pending: String(row.amount_pending ?? 0),
            department_code: row.department_code,
            notes: row.notes ?? '',
          }
        : draftFromBilling(row)
    }
    setDrafts(next)
  }, [data])

  const [filters, setFilters] = useState<ProjectFilters>(EMPTY_FILTERS)
  const [projectPage, setProjectPage] = useState(1)

  const allRows = data?.rows ?? []
  const filterOptions = useMemo(() => {
    const uniq = (values: string[]) => [...new Set(values)].sort((a, b) => a.localeCompare(b))
    return {
      clients: uniq(allRows.map(clientOf)),
      bds: uniq(allRows.map(bdOf)),
      departments: uniq(allRows.map((row) => row.department_label)),
      managers: uniq(allRows.map(managerOf)),
      billing: uniq(allRows.map(billingStatusOf)),
      records: uniq(allRows.map(recordStatusOf)),
    }
  }, [allRows])

  // Table-only filtering: the KPI cards and the analytics panels read data.totals / breakdowns and never this list.
  const filteredRows = useMemo(() => {
    const needle = filters.search.trim().toLowerCase()
    return allRows
      .filter((row) => filters.showAll || hasFinancialActivity(row))
      .filter((row) => filters.client === ALL || clientOf(row) === filters.client)
      .filter((row) => filters.bd === ALL || bdOf(row) === filters.bd)
      .filter((row) => filters.department === ALL || row.department_label === filters.department)
      .filter((row) => filters.manager === ALL || managerOf(row) === filters.manager)
      .filter((row) => filters.billing === ALL || billingStatusOf(row) === filters.billing)
      .filter((row) => filters.record === ALL || recordStatusOf(row) === filters.record)
      .filter((row) => !needle
        || row.project_name.toLowerCase().includes(needle)
        || row.project_code.toLowerCase().includes(needle)
        || clientOf(row).toLowerCase().includes(needle))
      .sort((a, b) => clientOf(a).localeCompare(clientOf(b)) || a.project_code.localeCompare(b.project_code))
  }, [allRows, filters])

  const filteredTotals = useMemo(() => filteredRows.reduce(
    (sum, row) => ({ total: sum.total + row.amount_total, released: sum.released + row.amount_released, pending: sum.pending + row.amount_pending }),
    { total: 0, released: 0, pending: 0 },
  ), [filteredRows])

  const pageCount = Math.max(1, Math.ceil(filteredRows.length / PROJECT_PAGE_SIZE))
  const currentPage = Math.min(projectPage, pageCount)
  const pageRows = filteredRows.slice((currentPage - 1) * PROJECT_PAGE_SIZE, currentPage * PROJECT_PAGE_SIZE)

  useEffect(() => { setProjectPage(1) }, [filters, month])

  // Project Manager view: its own search / filters / 5-per-page list (display only).
  const [pmSearch, setPmSearch] = useState('')
  const [pmClient, setPmClient] = useState(ALL)
  const [pmBilling, setPmBilling] = useState(ALL)
  const [pmPage, setPmPage] = useState(1)
  const pmClients = useMemo(() => [...new Set(allRows.map(clientOf))].sort((a, b) => a.localeCompare(b)), [allRows])
  const pmBillingOptions = useMemo(() => [...new Set(allRows.map(billingStatusOf))].sort(), [allRows])
  const pmRows = useMemo(() => {
    const needle = pmSearch.trim().toLowerCase()
    return allRows
      .filter((row) => pmClient === ALL || clientOf(row) === pmClient)
      .filter((row) => pmBilling === ALL || billingStatusOf(row) === pmBilling)
      .filter((row) => !needle
        || row.project_name.toLowerCase().includes(needle)
        || row.project_code.toLowerCase().includes(needle)
        || clientOf(row).toLowerCase().includes(needle))
  }, [allRows, pmSearch, pmClient, pmBilling])
  const PM_PAGE_SIZE = 5
  const pmPageCount = Math.max(1, Math.ceil(pmRows.length / PM_PAGE_SIZE))
  const pmCurrentPage = Math.min(pmPage, pmPageCount)
  const pmPageRows = pmRows.slice((pmCurrentPage - 1) * PM_PAGE_SIZE, pmCurrentPage * PM_PAGE_SIZE)
  useEffect(() => { setPmPage(1) }, [pmSearch, pmClient, pmBilling, month])

  function setFilter(patch: Partial<ProjectFilters>) {
    setFilters((current) => ({ ...current, ...patch }))
  }

  const enteredRows = (data?.rows ?? []).filter((row) => row.record_id != null)
  const verifiedCount = enteredRows.filter((row) => row.status === 'verified').length
  const pendingBillingRows = (data?.rows ?? []).filter(
    (row) => row.record_id == null && (row.billing.invoice_count > 0 || row.billing.payment_count > 0),
  )

  function updateDraft(projectId: number, patch: Partial<Draft>) {
    setDrafts((current) => ({ ...current, [projectId]: { ...current[projectId], ...patch } }))
  }

  function fillFromBilling(row: BusinessRecordRow) {
    setDrafts((current) => ({ ...current, [row.project_id]: { ...current[row.project_id], ...draftFromBilling(row) } }))
  }

  function fillAllFromBilling() {
    setDrafts((current) => {
      const next = { ...current }
      for (const row of pendingBillingRows) next[row.project_id] = { ...next[row.project_id], ...draftFromBilling(row) }
      return next
    })
    setEditing((current) => new Set([...current, ...pendingBillingRows.map((row) => row.project_id)]))
    setNotice(`Filled ${pendingBillingRows.length} project(s) from Billing & Invoices. Review, then save.`)
  }

  async function saveRow(row: BusinessRecordRow) {
    const draft = drafts[row.project_id]
    if (!draft) return
    const amounts = {
      amount_total: toNumber(draft.amount_total),
      amount_released: toNumber(draft.amount_released),
      amount_pending: toNumber(draft.amount_pending),
    }
    if (Object.values(amounts).some((value) => value === null)) {
      setError('Enter a valid non-negative amount for every field.')
      return
    }
    setBusy(true)
    setError('')
    setNotice('')
    try {
      await apiFetch('/business/records', {
        method: 'POST',
        body: JSON.stringify({
          project_id: row.project_id,
          reporting_month: month,
          ...amounts,
          department_code: draft.department_code,
          notes: draft.notes || null,
        }),
      })
      setNotice(`Saved ${row.project_code} for ${monthLabel(month)}.`)
      setSavedRow(row.project_id)
      setRowEditing(row.project_id, false)
      await load()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not save this month')
    } finally {
      setBusy(false)
      window.setTimeout(() => setSavedRow(null), 2500)
    }
  }

  async function verifyMonth(verified: boolean) {
    setBusy(true)
    setError('')
    setNotice('')
    try {
      const result = await apiFetch<{ records_updated: number }>('/business/verify', {
        method: 'POST',
        body: JSON.stringify({ reporting_month: month, verified }),
      })
      setNotice(`${monthLabel(month)} ${verified ? 'verified' : 'reopened'} (${result.records_updated} record(s)).`)
      await load()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not update the verification state')
    } finally {
      setBusy(false)
    }
  }

  async function openHistory(row: BusinessRecordRow) {
    if (row.record_id == null) return
    setError('')
    try {
      const historyPath = employeeScoped
        ? `/bd-employee/direct/business/records/${row.record_id}/history`
        : `/business/records/${row.record_id}/history`
      const entries = await apiFetch<BusinessHistoryEntry[]>(historyPath)
      setHistory({ row, entries })
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not load history')
    }
  }

  const headerActions = (
    <div className="finance-header-actions">

      <button className="finance-secondary-button" type="button" onClick={load}><RefreshCcw size={16} /> Refresh</button>
      {canVerify && enteredRows.length > 0 && (verifiedCount < enteredRows.length
        ? <button className="finance-primary-button" type="button" disabled={busy} onClick={() => verifyMonth(true)}><CheckCircle2 size={16} /> Verify Month</button>
        : <button className="finance-secondary-button" type="button" disabled={busy} onClick={() => verifyMonth(false)}>Reopen Month</button>)}
    </div>
  )

  return (
    <div className="finance-page">
      <DashboardHeader
        variant="ops"
        icon={TrendingUp}
        eyebrow="BUSINESS · TOTAL SELL"
        title={employeeScoped ? 'My Business & Total Sell' : data ? businessViewerLabel(data.viewer) : 'Business & Total Sell'}
        description={employeeScoped
          ? 'Your authorized BD clients and projects only. Monthly figures come from the same Finance business records as the BD Manager view; this page is read-only.'
          : isPrivileged
            ? 'Figures come from Billing & Invoices for the month. Verify them, save, and every change is kept in history.'
            : 'Track how much business your projects have done and how much the client has paid.'}
        actions={headerActions}
        meta={<>
          <span className="nk-meta-chip"><TrendingUp size={14} /> Business done vs client paid</span>
          <span className="nk-meta-chip"><IndianRupee size={14} /> Reporting month {monthLabel(month)}</span>
          <span className="nk-meta-chip"><CheckCircle2 size={14} /> Figures come from Billing & Invoices</span>
        </>}
      />

      <section className="business-month-bar">
        <label className="business-month-field">
          <span>Reporting month</span>
          <input type="month" value={month} onChange={(event) => setMonth(event.target.value || currentReportingMonth())} />
        </label>
        {!!data?.months?.length && (
          <div className="finance-header-actions">
            {data.months.slice(0, 6).map((value) => (
              <button
                key={value}
                type="button"
                className={value === month ? 'finance-primary-button' : 'finance-secondary-button'}
                onClick={() => setMonth(value)}
              >
                {monthLabel(value)}
              </button>
            ))}
          </div>
        )}
      </section>

      {notice && <div className="finance-success-message">{notice}</div>}
      {error && <div className="finance-error">{error} <button type="button" className="finance-inline-link" onClick={load}>Retry</button></div>}
      {loading && <div className="finance-panel finance-empty-state">Loading Business data…</div>}

      {!loading && data?.viewer === 'unavailable' && (
        <div className="nk-empty">
          <span className="nk-empty-icon"><FolderOpen size={22} /></span>
          <h3>No projects assigned to you</h3>
          <p>You are not currently assigned as a Project Manager on any project, so there is no business data to show for {monthLabel(month)}. Projects appear here as soon as an assignment is made.</p>
        </div>
      )}

      {!loading && data?.viewer === 'project_manager' && (
        <>
          <section className="finance-kpi-grid" style={{ gridTemplateColumns: 'repeat(2, minmax(0, 1fr))' }}>
            <article className="finance-kpi-card"><span><TrendingUp size={15} /> Business done</span><strong>{formatInr(data.totals.total)}</strong><small>{monthLabel(data.month)}</small></article>
            <article className="finance-kpi-card"><span><IndianRupee size={15} /> Client paid</span><strong>{formatInr(data.totals.released)}</strong><small>Amount received from the client</small></article>
          </section>

          {data.my_monthly_history.length > 0 && (
            <section className="finance-panel">
              <div className="finance-panel-header">
                <div><span className="finance-panel-kicker">MONTH-BY-MONTH</span><h2>My Business History</h2><p>Business done and client payments each month across your projects.</p></div>
              </div>
              <div className="finance-table-wrap">
                <table className="finance-table business-trend-table">
                  <thead><tr><th>Month</th><th>Business done</th><th>Client paid</th></tr></thead>
                  <tbody>
                    {data.my_monthly_history.map((point) => (
                      <tr key={point.month}>
                        <td><strong>{point.label}</strong></td>
                        <td>{formatInr(point.total)}</td>
                        <td>{formatInr(point.released)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </section>
          )}

          <section className="finance-panel">
            <div className="finance-panel-header">
              <div><span className="finance-panel-kicker">MY PROJECTS</span><h2>{monthLabel(data.month)} Business</h2><p>Business done and the amount the client has paid for each of your projects.</p></div>
            </div>
            {data.rows.length === 0
              ? <div className="nk-empty">
                  <span className="nk-empty-icon"><WalletCards size={22} /></span>
                  <h3>No business recorded this month</h3>
                  <p>No invoice or payment has been recorded for your projects in {monthLabel(data.month)} yet. Business done and client-paid figures appear here automatically as Billing & Invoices records them.</p>
                  <div className="nk-empty-action"><button type="button" className="finance-secondary-button" onClick={load}><RefreshCcw size={16} /> Refresh</button></div>
                </div>
              : <>
                <div className="business-filter-bar">
                  <label className="business-filter-field business-filter-search">
                    <span>Search</span>
                    <input type="search" placeholder="Project name, code or client" value={pmSearch} onChange={(event) => setPmSearch(event.target.value)} />
                  </label>
                  <label className="business-filter-field">
                    <span>Client</span>
                    <select value={pmClient} onChange={(event) => setPmClient(event.target.value)}>
                      <option value={ALL}>All</option>
                      {pmClients.map((value) => <option key={value} value={value}>{value}</option>)}
                    </select>
                  </label>
                  <label className="business-filter-field">
                    <span>Payment Status</span>
                    <select value={pmBilling} onChange={(event) => setPmBilling(event.target.value)}>
                      <option value={ALL}>All</option>
                      {pmBillingOptions.map((value) => <option key={value} value={value}>{value}</option>)}
                    </select>
                  </label>
                  <button type="button" className="finance-secondary-button" onClick={() => { setPmSearch(''); setPmClient(ALL); setPmBilling(ALL) }}>Reset Filters</button>
                </div>
                <div className="finance-table-wrap">
                  <table className="finance-table">
                    <thead><tr><th>Project</th><th>Client</th><th>Business done</th><th>Client paid</th></tr></thead>
                    <tbody>
                      {pmPageRows.length === 0 && <tr><td colSpan={4} className="business-table-empty">No projects match the current filters.</td></tr>}
                      {pmPageRows.map((row) => (
                        <tr key={row.project_id}>
                          <td><strong>{row.project_code}</strong><br /><small>{row.project_name}</small></td>
                          <td>{row.client_name || '—'}</td>
                          <td><strong>{formatInr(row.amount_total)}</strong></td>
                          <td>{formatInr(row.amount_released)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
                <div className="business-table-footer">
                  <span><strong>{pmRows.length}</strong> project(s)</span>
                  <span className="business-table-pager">
                    <button type="button" className="finance-secondary-button" disabled={pmCurrentPage <= 1} onClick={() => setPmPage(pmCurrentPage - 1)}>Previous</button>
                    <small>Page {pmCurrentPage} of {pmPageCount}</small>
                    <button type="button" className="finance-secondary-button" disabled={pmCurrentPage >= pmPageCount} onClick={() => setPmPage(pmCurrentPage + 1)}>Next</button>
                  </span>
                </div>
              </>}
          </section>
        </>
      )}

      {!loading && data && isPrivileged && (
        <>
          <section className="finance-kpi-grid" style={{ gridTemplateColumns: 'repeat(4, minmax(0, 1fr))' }}>
            <article className="finance-kpi-card"><span><TrendingUp size={15} /> Total business</span><strong>{formatInr(data.totals.total)}</strong><small>{monthLabel(data.month)} · invoiced</small></article>
            <article className="finance-kpi-card"><span><IndianRupee size={15} /> Released</span><strong>{formatInr(data.totals.released)}</strong><small>Received from clients this month</small></article>
            <article className="finance-kpi-card"><span><WalletCards size={15} /> Pending</span><strong>{formatInr(data.totals.pending)}</strong><small>Outstanding at month-end on this month's invoices</small></article>
            <article className="finance-kpi-card"><span><WalletCards size={15} /> Bad debt</span><strong>{formatInr(data.totals.written_off ?? 0)}</strong><small>Approved write-offs on this month's invoices, not pending</small></article>
          </section>

          <p className="business-basis-note" aria-label="Figure sources">
            Figures: {data.totals.live_rows ?? 0} live from Billing &amp; Invoices · {data.totals.saved_rows ?? 0} saved snapshot(s) · {data.totals.verified_rows ?? 0} verified snapshot(s).
            {!!data.totals.fx_missing_invoices && <> {data.totals.fx_missing_invoices} foreign-currency invoice(s) have no FX rate and are not included.</>}
            {!!data.totals.fx_missing_payments && <> {data.totals.fx_missing_payments} foreign-currency payment(s) have no FX rate and are not included.</>}
            {!!data.totals.excluded_non_inr_rows && <> {data.totals.excluded_non_inr_rows} saved snapshot(s) in another currency are shown but not added to the INR totals.</>}
          </p>

          <section className="finance-breakdown-grid">
            {([['By Department', data.by_department, 'department'], ['By BD Executive', data.by_bd_executive ?? [], 'bd_executive'], ['By Client', data.by_client, 'client']] as const).map(([title, items, dimension]) => (
              <BreakdownPanel key={title} title={title} items={items} onSelect={(item) => setAnalyticsSelection({ dimension, item })} />
            ))}
          </section>

          {analyticsSelection && (
            <BusinessAnalyticsModal
              dimension={analyticsSelection.dimension}
              item={analyticsSelection.item}
              monthLabel={monthLabel(data.month)}
              rows={data.rows}
              onClose={() => setAnalyticsSelection(null)}
            />
          )}

          <section className="finance-panel">
            <div className="finance-panel-header">
              <div>
                <span className="finance-panel-kicker">{isFinance ? 'FINANCE ENTRY · FROM BILLING & INVOICES' : 'MONTHLY BUSINESS BY PROJECT'}</span>
                <h2>{isFinance ? 'Monthly Business Entry' : `${monthLabel(data.month)} Business`}</h2>
                <p>{isFinance
                  ? 'Values are pre-filled from Billing & Invoices. Check them against the billing record, adjust if needed, then Save. Every change is kept in history.'
                  : employeeScoped
                    ? 'Only your authorized BD projects. Values are recorded by Finance and cannot be edited here.'
                    : 'Project-wise business for the selected month: live from Billing & Invoices, or the saved / verified Finance snapshot where one exists.'}</p>
              </div>
              {isPrivileged && <small>{verifiedCount} of {enteredRows.length} record(s) verified</small>}
            </div>

            {allRows.length === 0 && (
              <div className="nk-empty">
                <span className="nk-empty-icon"><FolderOpen size={22} /></span>
                <h3>No projects to record for this month</h3>
                <p>No client projects are mapped for {monthLabel(month)} yet. Choose another reporting month above, or refresh once projects have billing activity.</p>
                <div className="nk-empty-action"><button type="button" className="finance-secondary-button" onClick={load}><RefreshCcw size={16} /> Refresh</button></div>
              </div>
            )}

            {allRows.length > 0 && (
              <>
                <div className="business-filter-bar">
                  <label className="business-filter-field business-filter-search">
                    <span>Search</span>
                    <input
                      type="search"
                      placeholder="Project name, code or client"
                      value={filters.search}
                      onChange={(event) => setFilter({ search: event.target.value })}
                    />
                  </label>
              <label className="business-filter-field">
                <span>Client</span>
                <select value={filters.client} onChange={(event) => setFilter({ client: event.target.value })}>
                  <option value={ALL}>All</option>
                  {filterOptions.clients.map((value) => <option key={value} value={value}>{value}</option>)}
                </select>
              </label>
              <label className="business-filter-field">
                <span>BD Executive</span>
                <select value={filters.bd} onChange={(event) => setFilter({ bd: event.target.value })}>
                  <option value={ALL}>All</option>
                  {filterOptions.bds.map((value) => <option key={value} value={value}>{value}</option>)}
                </select>
              </label>
              <label className="business-filter-field">
                <span>Department</span>
                <select value={filters.department} onChange={(event) => setFilter({ department: event.target.value })}>
                  <option value={ALL}>All</option>
                  {filterOptions.departments.map((value) => <option key={value} value={value}>{value}</option>)}
                </select>
              </label>
              <label className="business-filter-field">
                <span>Project Manager</span>
                <select value={filters.manager} onChange={(event) => setFilter({ manager: event.target.value })}>
                  <option value={ALL}>All</option>
                  {filterOptions.managers.map((value) => <option key={value} value={value}>{value}</option>)}
                </select>
              </label>
              <label className="business-filter-field">
                <span>Billing Status</span>
                <select value={filters.billing} onChange={(event) => setFilter({ billing: event.target.value })}>
                  <option value={ALL}>All</option>
                  {filterOptions.billing.map((value) => <option key={value} value={value}>{value}</option>)}
                </select>
              </label>
              <label className="business-filter-field">
                <span>Record Status</span>
                <select value={filters.record} onChange={(event) => setFilter({ record: event.target.value })}>
                  <option value={ALL}>All</option>
                  {filterOptions.records.map((value) => <option key={value} value={value}>{value}</option>)}
                </select>
              </label>
                  <label className="business-filter-check">
                    <input type="checkbox" checked={filters.showAll} onChange={(event) => setFilter({ showAll: event.target.checked })} />
                    <span>Show all projects</span>
                  </label>
                  <button type="button" className="finance-secondary-button" onClick={() => setFilters(EMPTY_FILTERS)}>Reset Filters</button>
                </div>

                <div className="business-table-scroll">
                  <table className="finance-table business-entry-table business-compact-table">
                    <thead>
                      <tr>
                        <th>Client Name</th>
                        <th>Project</th>
                        <th>BD Executive</th>
                        <th>Project Manager</th>
                        <th>Department</th>
                        <th>Total</th>
                        <th>Released</th>
                        <th>Pending</th>
                        <th>Status</th>
                        <th>{isFinance ? 'Action' : 'History'}</th>
                      </tr>
                    </thead>
                    <tbody>
                      {pageRows.length === 0 && (
                        <tr><td colSpan={10} className="business-table-empty">No projects match the current filters.</td></tr>
                      )}
                      {pageRows.map((row) => {
                        const draft = drafts[row.project_id]
                        const editable = isFinance && editing.has(row.project_id)
                        const hasBilling = row.billing.invoice_count > 0 || row.billing.payment_count > 0
                        return (
                          <tr key={row.project_id} className={savedRow === row.project_id ? 'business-row-saved' : undefined}>
                            <td>{clientOf(row)}</td>
                            <td>
                              <strong>{row.project_code}</strong><br /><small>{row.project_name}</small>
                              <br /><span className="business-source-tag">{businessSourceLabel(row.figure_source)}</span>
                              {billingDiffers(row) && <><br /><small className="business-drift">Billing now: {formatInr(row.billing.total)} / {formatInr(row.billing.released)}</small></>}
                            </td>
                            <td title={row.bd_executive_basis ? `Current ownership (${row.bd_executive_basis.replace(/_/g, ' ')}); not a verified historical snapshot` : 'No BD ownership mapping found'}>{row.bd_executive_name || 'Unassigned BD'}</td>
                            <td>{row.project_manager_name || 'PM not assigned'}</td>
                            <td>
                              {editable ? (
                                <select
                                  className="business-department-select"
                                  value={draft?.department_code || row.department_code}
                                  onChange={(event) => updateDraft(row.project_id, { department_code: event.target.value })}
                                >
                                  {businessDepartments.map((department) => (
                                    <option key={department.code} value={department.code}>{department.label}</option>
                                  ))}
                                </select>
                              ) : row.department_label}
                            </td>
                            {editable && draft ? (
                              <>
                                <td><DraftInput label="total" value={draft.amount_total} disabled={busy} onChange={(value) => updateDraft(row.project_id, { amount_total: value })} /></td>
                                <td><DraftInput label="released" value={draft.amount_released} disabled={busy} onChange={(value) => updateDraft(row.project_id, { amount_released: value })} /></td>
                                <td><DraftInput label="pending" value={draft.amount_pending} disabled={busy} onChange={(value) => updateDraft(row.project_id, { amount_pending: value })} /></td>
                              </>
                            ) : (
                              <>
                                <td><strong>{formatInr(row.amount_total)}</strong></td>
                                <td>{formatInr(row.amount_released)}</td>
                                <td>{formatInr(row.amount_pending)}</td>
                              </>
                            )}
                            <td>
                              {row.record_id == null
                                ? <span className="finance-status tone-draft">Live</span>
                                : <span className={`finance-status tone-${businessStatusTone(row.status)}`}>{row.status}</span>}
                            </td>
                            <td>
                              <div className="finance-header-actions">
                                {editable && hasBilling && <button className="finance-secondary-button" type="button" disabled={busy} onClick={() => fillFromBilling(row)}><Wand2 size={15} /> Use Billing</button>}
                                {editable && <button className="finance-primary-button" type="button" disabled={busy} onClick={() => saveRow(row)}><Save size={15} /> Save</button>}
                                {editable && <button className="finance-secondary-button" type="button" disabled={busy} onClick={() => { setDrafts((current) => ({ ...current, [row.project_id]: row.record_id != null ? { amount_total: String(row.amount_total ?? 0), amount_released: String(row.amount_released ?? 0), amount_pending: String(row.amount_pending ?? 0), department_code: row.department_code, notes: row.notes ?? '' } : draftFromBilling(row) })); setRowEditing(row.project_id, false) }}>Cancel</button>}
                                {row.record_id != null && <button className="finance-secondary-button" type="button" onClick={() => openHistory(row)}><History size={15} /> History</button>}
                              </div>
                            </td>
                          </tr>
                        )
                      })}
                    </tbody>
                  </table>
                </div>

                <div className="business-table-footer">
                  <span><strong>{filteredRows.length}</strong> project(s)</span>
                  <span>Total business <strong>{formatInr(filteredTotals.total)}</strong></span>
                  <span>Released <strong>{formatInr(filteredTotals.released)}</strong></span>
                  <span>Pending <strong>{formatInr(filteredTotals.pending)}</strong></span>
                  <span className="business-table-pager">
                    <button type="button" className="finance-secondary-button" disabled={currentPage <= 1} onClick={() => setProjectPage(currentPage - 1)}>Previous</button>
                    <small>Page {currentPage} of {pageCount}</small>
                    <button type="button" className="finance-secondary-button" disabled={currentPage >= pageCount} onClick={() => setProjectPage(currentPage + 1)}>Next</button>
                  </span>
                </div>
              </>
            )}

            {history && (
              <div className="business-history-panel">
                <h4>History · {history.row.project_code} ({monthLabel(month)})</h4>
                {history.entries.length === 0 && <div className="finance-empty-state">No changes recorded yet.</div>}
                <div className="business-history-list">
                  {history.entries.map((entry) => (
                    <div className="business-history-item" key={entry.id}>
                      <b>{entry.action}</b> · {entry.actor_name || 'System'} ({entry.actor_role || 'system'}) · {new Date(entry.created_at).toLocaleString('en-IN')}
                      {entry.changes && (
                        <span> — {Object.entries(entry.changes).map(([field, change]) => `${field}: ${change.from ?? '—'} → ${change.to ?? '—'}`).join('; ')}</span>
                      )}
                    </div>
                  ))}
                </div>
              </div>
            )}
          </section>
        </>
      )}
    </div>
  )
}

function BreakdownPanel({ title, items, onSelect }: { title: string; items: BusinessOverview['by_department']; onSelect?: (item: BusinessBreakdownRow) => void }) {
  const max = useMemo(() => Math.max(1, ...items.map((item) => item.total)), [items])
  // Footer reconciles with the KPI cards: every panel adds up the same business total and project count.
  const totalBusiness = useMemo(() => items.reduce((sum, item) => sum + item.total, 0), [items])
  const totalProjects = useMemo(() => items.reduce((sum, item) => sum + item.project_count, 0), [items])
  return (
    <article className="finance-panel business-breakdown-panel">
      <div className="finance-panel-header">
        <div><span className="finance-panel-kicker">ANALYTICS</span><h2>{title}</h2><p>Business done in the selected month.</p></div>
      </div>
      <div className="business-breakdown-scroll">
      {items.length === 0
        ? <div className="nk-empty">
            <span className="nk-empty-icon"><IndianRupee size={22} /></span>
            <h3>Nothing recorded yet</h3>
            <p>No invoice or payment falls in this breakdown for the selected month. Figures appear automatically as Billing &amp; Invoices records them.</p>
          </div>
        : <div className="finance-breakdown-list">
            {items.map((item) => (
              <div
                className={onSelect ? 'finance-breakdown-row business-breakdown-row-clickable' : 'finance-breakdown-row'}
                key={item.key}
                {...(onSelect ? {
                  role: 'button',
                  tabIndex: 0,
                  'aria-label': `${item.label}: show project details`,
                  onClick: () => onSelect(item),
                  onKeyDown: (event: React.KeyboardEvent) => {
                    if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); onSelect(item) }
                  },
                } : {})}
              >
                <div><span>{item.label}</span><span>{formatInr(item.total)} · {item.project_count} project(s)</span></div>
                <div className="finance-breakdown-track"><i style={{ width: `${item.total > 0 ? Math.max(4, (item.total / max) * 100) : 0}%` }} /></div>
              </div>
            ))}
          </div>}
      </div>
      <footer className="business-breakdown-footer">
        <span>Total business <strong>{formatInr(totalBusiness)}</strong></span>
        <span><strong>{totalProjects}</strong> project(s)</span>
      </footer>
    </article>
  )
}
