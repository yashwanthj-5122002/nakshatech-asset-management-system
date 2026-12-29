import { AlertTriangle, Inbox, Search, SlidersHorizontal } from 'lucide-react'
import { useEffect, useMemo, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { DashboardHeader } from '../../../components/DashboardHeader'
import { PaginationBar } from '../../../components/PaginationBar'
import { useAuth } from '../../../context/AuthContext'
import { useClientPagination } from '../../../hooks/useClientPagination'
import { claimsPath } from '../../../lib/claimPaths'
import { apiFetch } from '../../../lib/api'
import type { ExpenseClaim, FinanceClaimStatus, FinanceClaimType } from '../../../types'
import { financeClaimTypeLabels, financeStatusLabels, financeStatusTone, formatInr } from '../finance-utils'
import { PettyCashManagement } from '../../petty_cash/PettyCashManagement'
import '../finance-expenses.css'

export function FinanceClaimsPage() {
  const { user } = useAuth()
  const [searchParams, setSearchParams] = useSearchParams()
  const isAdmin = user?.role === 'admin'
  const basePath = claimsPath(user?.role)
  const canManagePettyCash = user?.role === 'finance'
  const pettyCash = canManagePettyCash && searchParams.get('tab') === 'petty-cash'
  const [claims, setClaims] = useState<ExpenseClaim[]>([])
  const [query, setQuery] = useState('')
  const [statusFilter, setStatusFilter] = useState<'all' | FinanceClaimStatus>(() => user?.role === 'admin' ? 'submitted' : user?.role === 'finance' ? 'admin_approved' : 'all')
  const [typeFilter, setTypeFilter] = useState<'all' | FinanceClaimType>('all')
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')

  function load() { setLoading(true); setError(''); void apiFetch<ExpenseClaim[]>('/finance/claims').then(setClaims).catch(err => setError(err instanceof Error ? err.message : 'Could not load expense claims')).finally(() => setLoading(false)) }
  useEffect(load, [])

  const settlementQueue = useMemo(() => claims.filter(claim => {
    const status = claim.settlement?.status
    if (!status) return false
    if (user?.role === 'admin') return status === 'submitted'
    if (user?.role === 'finance') return status === 'admin_approved'
    if (user?.role === 'management') return status !== 'draft'
    return false
  }), [claims, user?.role])

  const visible = useMemo(() => {
    const needle = query.trim().toLowerCase()
    return claims.filter(claim => {
      if (statusFilter !== 'all' && claim.status !== statusFilter) return false
      if (typeFilter !== 'all' && claim.claim_type !== typeFilter) return false
      if (!needle) return true
      return [claim.claim_code, claim.requester_name, claim.requester_email, claim.project.project_code, claim.project.project_name, claim.purpose_description].some(value => value.toLowerCase().includes(needle))
    })
  }, [claims, query, statusFilter, typeFilter])

  // The API returns at most 1000 claims, so other roles keep their single full list.
  const { page, setPage, pageCount, pageRows, total, rangeStart, rangeEnd } = useClientPagination(visible, isAdmin ? 10 : 1000)
  useEffect(() => setPage(1), [query, statusFilter, typeFilter, setPage])
  const pendingCount = claims.filter(claim => claim.status === 'submitted').length

  const actionLabel = user?.role === 'management' ? 'Management read-only review' : user?.role === 'admin' ? 'Admin verification queue' : 'Finance verification, payment & settlement queue'
  const emptyMessage = user?.role === 'admin' && statusFilter === 'submitted' ? 'No new claims are waiting for Admin verification.' : user?.role === 'finance' && statusFilter === 'admin_approved' ? 'No new claims are waiting for Finance verification.' : 'No claims match the selected filters.'
  const reviewLabel = user?.role === 'admin' ? 'Review Claim' : user?.role === 'finance' ? 'Finance Review' : 'View Claim'

  return <div className="finance-page">
    <DashboardHeader eyebrow={isAdmin ? 'ADMIN · CLAIM VERIFICATION' : 'FINANCE CRM'} title={isAdmin ? 'Expense Claim Verification' : 'Expense Claims & Settlements'} description={`${actionLabel}. Original requests, payments, final bills and settlement history remain linked to the same Project ID.`} meta={<>{isAdmin && <span className="nk-meta-chip"><Inbox size={14}/> {pendingCount} claim(s) pending verification</span>}<span className="nk-meta-chip"><Inbox size={14}/> {settlementQueue.length} settlement(s) in your queue</span><span className="nk-meta-chip"><Search size={14}/> Search claims, projects and employees</span><span className="nk-meta-chip"><AlertTriangle size={14}/> Overdue settlements flagged automatically</span></>} />

    {canManagePettyCash && <div className="finance-report-period-tabs" role="tablist" aria-label="Expense sections">
      <button type="button" role="tab" aria-selected={!pettyCash} className={pettyCash ? '' : 'active'} onClick={() => setSearchParams({}, { replace: true })}>Expense Claims</button>
      <button type="button" role="tab" aria-selected={pettyCash} className={pettyCash ? 'active' : ''} onClick={() => setSearchParams({ tab: 'petty-cash' }, { replace: true })}>Petty Cash Management</button>
    </div>}

    {pettyCash ? <PettyCashManagement /> : <>
    {(user?.role === 'admin' || user?.role === 'finance' || user?.role === 'management') && <section className="finance-panel">
      <div className="finance-panel-header"><div><span className="finance-panel-kicker">ADVANCE SETTLEMENT QUEUE</span><h2>{user?.role === 'admin' ? 'Waiting for Admin bill verification' : user?.role === 'finance' ? 'Waiting for Finance final settlement' : 'Settlement activity'}</h2><p>These are post-work settlements against advances already released by the organization.</p></div>{settlementQueue.some(c => c.settlement_overdue) && <span className="finance-status tone-danger"><AlertTriangle size={14}/> Overdue exists</span>}</div>
      {settlementQueue.length === 0 ? <div className="nk-empty">
        <span className="nk-empty-icon"><Inbox size={22}/></span>
        <h3>{user?.role === 'admin' ? 'No settlements awaiting Admin verification' : user?.role === 'finance' ? 'No settlements awaiting Finance settlement' : 'No settlement activity yet'}</h3>
        <p>{user?.role === 'management' ? 'Settlement activity against released advances appears here as employees upload bills.' : 'Post-work settlements against advances already released by the organization appear here the moment they are submitted for your stage of verification.'}</p>
      </div> : <div className="finance-table-wrap"><table className="finance-table"><thead><tr><th>Settlement</th><th>Employee</th><th>Project</th><th>Advance Received</th><th>Actual Bills</th><th>Tally</th><th>Due</th><th>Action</th></tr></thead><tbody>{settlementQueue.map(claim => <tr key={`set-${claim.id}`}><td><strong>{claim.settlement!.settlement_code}</strong><br/><small>{claim.claim_code}</small></td><td>{claim.requester_name}</td><td>{claim.project.project_code}</td><td><strong>{formatInr(claim.settlement!.total_advance_received)}</strong></td><td><strong>{formatInr(claim.settlement!.total_expense_amount)}</strong><br/><small>{claim.settlement!.attachments.length} bill(s)</small></td><td>{claim.settlement!.tally_status.replaceAll('_',' ')}</td><td>{claim.settlement_due_date || '—'}{claim.settlement_overdue && <><br/><small className="finance-danger-text">OVERDUE</small></>}</td><td><Link className="finance-primary-button" to={`${basePath}/${claim.id}`}>{user?.role === 'management' ? 'View' : 'Verify Settlement'}</Link></td></tr>)}</tbody></table></div>}
    </section>}

    <section className="finance-panel"><div className="finance-toolbar finance-filter-toolbar"><label className="finance-search"><Search size={16}/><input value={query} onChange={event=>setQuery(event.target.value)} placeholder="Search claim, employee, Project ID..."/></label><div className="finance-filter-group"><SlidersHorizontal size={15}/><select value={statusFilter} onChange={event=>setStatusFilter(event.target.value as 'all'|FinanceClaimStatus)}><option value="all">All statuses</option>{Object.entries(financeStatusLabels).map(([value,label])=><option key={value} value={value}>{label}</option>)}</select><select value={typeFilter} onChange={event=>setTypeFilter(event.target.value as 'all'|FinanceClaimType)}><option value="all">All request types</option>{Object.entries(financeClaimTypeLabels).map(([value,label])=><option key={value} value={value}>{label}</option>)}</select></div></div>
      {error && <div className="finance-error">{error} <button type="button" className="finance-inline-link" onClick={load}>Retry</button></div>}
      {loading ? <div className="finance-empty-state">Loading claims...</div> : visible.length===0 ? <div className="nk-empty">
        <span className="nk-empty-icon"><Inbox size={22}/></span>
        <h3>{claims.length === 0 ? 'No expense claims yet' : emptyMessage}</h3>
        <p>{claims.length === 0 ? 'Employee Advance, Reimbursement and Additional Advance requests appear here as soon as they are submitted, ready for Admin verification and Finance review.' : 'Adjust or clear the status and request type filters, or clear the search box, to widen the register view.'}</p>
      </div> : <div className="finance-table-wrap"><table className="finance-table"><thead><tr><th>Claim</th><th>Employee</th><th>Project</th><th>Request Type</th><th>Amount</th><th>Status</th><th>Settlement</th><th>Proof</th><th>Action</th></tr></thead><tbody>{pageRows.map(claim=><tr key={claim.id}><td><Link to={`${basePath}/${claim.id}`}>{claim.claim_code}</Link></td><td><strong>{claim.requester_name}</strong><br/><small>{claim.requester_email}</small></td><td><strong>{claim.project.project_code}</strong><br/><small>{claim.project.project_name}</small></td><td>{financeClaimTypeLabels[claim.claim_type]}</td><td><strong>{formatInr(claim.total_amount)}</strong></td><td><span className={`finance-status tone-${financeStatusTone(claim.status)}`}>{financeStatusLabels[claim.status]}</span></td><td>{claim.claim_type === 'advance' ? claim.settlement_status.replaceAll('_',' ') : '—'}</td><td>{claim.attachments.length + (claim.settlement?.attachments.length || 0)} file(s)</td><td><Link className="finance-secondary-button" to={`${basePath}/${claim.id}`}>{reviewLabel}</Link></td></tr>)}</tbody></table></div>}
      {isAdmin && !loading && <PaginationBar page={page} pageCount={pageCount} total={total} rangeStart={rangeStart} rangeEnd={rangeEnd} onPageChange={setPage} />}
    </section>
    </>}
  </div>
}
