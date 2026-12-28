import { useEffect, useMemo, useRef, useState, type FormEvent } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { ArrowLeft, CheckCircle2, RefreshCcw, Search, Wallet } from 'lucide-react'
import { useAuth } from '../../../context/AuthContext'
import { apiFetch } from '../../../lib/api'
import { indiaDateInput } from '../../../lib/date'
import {
  applyAdvanceToInvoice, getAdvanceCollection, getAdvanceProjectDetail,
  getAdvanceProjects, recordAdvanceFollowUp, recordAdvanceTransaction,
  type AdvanceCollection, type AdvanceProject, type AdvanceProjectDetail,
} from '../advancePaymentApi'
import { previewAdvanceSettlement } from '../advanceSettlementPreview'
import '../finance-expenses.css'
import './client-advance-payments.css'

type Action = 'receipt' | 'apply' | 'followup' | null
type Filter = 'all' | 'due' | 'overdue' | 'received' | 'available'
const filters: [Filter, string][] = [
  ['all', 'All advances'], ['due', 'Pending'], ['overdue', 'Overdue'],
  ['received', 'Received'], ['available', 'Available to apply'],
]
const modes = ['bank_transfer', 'neft', 'rtgs', 'imps', 'cheque', 'demand_draft', 'upi', 'other']
const channels = ['email', 'phone', 'meeting', 'whatsapp', 'letter', 'portal', 'other']
const label = (value: string | null | undefined) => (value || '—').replace(/_/g, ' ').replace(/\b\w/g, c => c.toUpperCase())
const money = (value: number | null | undefined, currency = 'INR') =>
  value == null ? '—' : new Intl.NumberFormat('en-IN', { style: 'currency', currency, maximumFractionDigits: 2 }).format(Number(value))
const numeric = (value: number | null | undefined) => Number(value ?? 0)
const positive = (value: string) => Number.isFinite(Number(value)) && Number(value) > 0 && /^\d+(\.\d{1,2})?$/.test(value)
const errorText = (err: unknown) => err instanceof Error ? err.message : 'Request failed. Please try again.'
const due = (row: AdvanceProject) => row.collection_due_status || row.status
const available = (row: AdvanceProject) => Math.max(numeric(row.received_amount) - numeric(row.adjusted_amount), 0)
const blankReceipt = (currency = 'INR') => ({ amount: '', currency, payment_date: indiaDateInput(), payment_mode: 'bank_transfer', reference_number: '', bank_reference: '', attachment: '' })
const blankFollowup = () => ({ contact_person: '', communication_type: 'phone', remarks: '', next_followup_date: '' })

function Status({ row }: { row: AdvanceProject }) {
  const state = due(row)
  return <span className={`cap-status cap-${state}`}>{label(state === 'partial_received' ? 'partial payment' : state)}</span>
}

function Fact({ title, value }: { title: string; value: string }) {
  return <div className="cap-fact"><span>{title}</span><strong>{value}</strong></div>
}

export function ClientAdvancePaymentsPage() {
  const { user } = useAuth()
  const [query, setQuery] = useSearchParams()
  const projectFromLink = query.get("project")
  const isEmployee = user?.role === 'bd_employee'
  const canWrite = ['finance', 'admin', 'software_team'].includes(user?.role || '')
  const canOpenBilling = canWrite || user?.role === 'management'
  const [projects, setProjects] = useState<AdvanceProject[]>([])
  const [filter, setFilter] = useState<Filter>('all')
  const [search, setSearch] = useState('')
  const [department, setDepartment] = useState('')
  const [showAll, setShowAll] = useState(false)
  const [loading, setLoading] = useState(true)
  const [listError, setListError] = useState('')
  const [selected, setSelected] = useState<number | null>(null)
  const [detail, setDetail] = useState<AdvanceProjectDetail | null>(null)
  const [collection, setCollection] = useState<AdvanceCollection | null>(null)
  const [detailError, setDetailError] = useState('')
  const [collectionError, setCollectionError] = useState('')
  const [detailLoading, setDetailLoading] = useState(false)
  const [action, setAction] = useState<Action>(null)
  const [receipt, setReceipt] = useState(blankReceipt)
  const [apply, setApply] = useState({ invoice_id: '', amount: '' })
  const [followup, setFollowup] = useState(blankFollowup)
  const [busy, setBusy] = useState(false)
  const busyRef = useRef(false)
  const [notice, setNotice] = useState('')
  const [actionError, setActionError] = useState('')
  const listRequest = useRef(0)
  const detailRequest = useRef(0)

  async function refreshList() {
    const request = ++listRequest.current
    setLoading(true); setListError('')
    try {
      const rows = isEmployee
        ? (await apiFetch<{ projects: AdvanceProject[] }>('/bd-employee/direct/finance/advance-payments/projects')).projects
        : await getAdvanceProjects()
      if (request === listRequest.current) setProjects(rows)
    } catch (err) {
      if (request === listRequest.current) setListError(errorText(err))
    } finally {
      if (request === listRequest.current) setLoading(false)
    }
  }
  async function refreshDetail(projectId: number) {
    const request = ++detailRequest.current
    setDetailLoading(true); setDetailError(''); setCollectionError('')
    const results = await Promise.allSettled([
      isEmployee ? apiFetch<AdvanceProjectDetail>(`/bd-employee/direct/finance/advance-payments/${projectId}`) : getAdvanceProjectDetail(projectId),
      isEmployee ? Promise.resolve(null) : getAdvanceCollection(projectId),
    ] as const)
    if (request !== detailRequest.current) return
    if (results[0].status === 'fulfilled') setDetail(results[0].value)
    else { setDetail(null); setDetailError(errorText(results[0].reason)) }
    if (results[1].status === 'fulfilled') setCollection(results[1].value)
    else { setCollection(null); setCollectionError(errorText(results[1].reason)) }
    setDetailLoading(false)
  }
  useEffect(() => {
    setSelected(null); setDetail(null); setCollection(null); setProjects([]); setNotice(''); setAction(null)
    void refreshList()
    return () => { listRequest.current++; detailRequest.current++ }
    // Reload when auth scope changes, never reuse another role's records.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [user?.email, user?.role])

  function open(row: AdvanceProject) {
    if (busyRef.current) return
    setSelected(row.project_id); setDetail(null); setCollection(null); setAction(null)
    setNotice(''); setActionError(''); setReceipt(blankReceipt(row.advance_currency || 'INR'))
    setApply({ invoice_id: '', amount: '' }); setFollowup(blankFollowup())
    void refreshDetail(row.project_id)
  }
  function back() {
    if (busyRef.current) return
    detailRequest.current++
    setSelected(null); setDetail(null); setCollection(null); setAction(null); setNotice('')
    if (projectFromLink) setQuery({}, { replace: true })
  }
  useEffect(() => {
    if (selected != null || !projectFromLink || loading || listError) return
    const linked = projects.find(row => String(row.project_id) === projectFromLink)
    if (linked) open(linked)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [projectFromLink, projects, loading, selected, listError])

  function chooseAction(next: Action) {
    setAction(next); setActionError(''); setNotice('')
    if (next === 'receipt') setReceipt(blankReceipt(detail?.advance_currency || 'INR'))
    if (next === 'apply') setApply({ invoice_id: '', amount: '' })
    if (next === 'followup') setFollowup(blankFollowup())
  }
  const scoped = useMemo(() => projects.filter(row =>
    (showAll || row.advance_required || numeric(row.received_amount) > 0) &&
    (!department || row.department_code === department) &&
    `${row.project_name} ${row.client || ''} ${row.bd_person || ''} ${row.project_id}`.toLowerCase().includes(search.trim().toLowerCase())
  ), [projects, showAll, department, search])
  const visible = scoped.filter(row => {
    const state = due(row)
    if (filter === 'due') return ['requested', 'pending', 'partial_received', 'overdue'].includes(state)
    if (filter === 'overdue') return state === 'overdue'
    if (filter === 'received') return state === 'received' || state === 'adjusted' || state === 'closed'
    if (filter === 'available') return row.financial_amounts_visible && available(row) > 0
    return true
  })
  const amountVisible = projects.some(row => row.financial_amounts_visible)
  const sum = (field: 'advance_amount' | 'received_amount' | 'pending_amount', rows = scoped) =>
    amountVisible ? money(rows.reduce((n, row) => n + numeric(row[field]), 0)) : '—'
  const eligible = collection?.invoices.filter(row => numeric(row.max_advance_inr) > 0) || []
  const invoice = eligible.find(row => String(row.invoice_id) === apply.invoice_id)
  const maxApply = Math.min(numeric(invoice?.max_advance_inr), numeric(collection?.advance_unapplied_inr))
  const applyPreview = previewAdvanceSettlement(invoice, apply.amount, collection?.advance_unapplied_inr)

  async function submit(event: FormEvent) {
    event.preventDefault()
    if (!canWrite || selected == null || busyRef.current || !detail || !action) return
    const id = selected
    setActionError(''); setNotice('')
    if (action === 'receipt' && (!positive(receipt.amount) || !receipt.payment_date || receipt.payment_date > indiaDateInput() || !(receipt.reference_number.trim() || receipt.bank_reference.trim()))) {
      setActionError('Enter a positive amount, a valid payment date and at least one payment reference.'); return
    }
    if (action === 'apply' && !applyPreview) {
      setActionError('Select an eligible invoice and enter an amount within the available limit.'); return
    }
    if (action === 'followup' && (followup.contact_person.trim().length < 2 || followup.remarks.trim().length < 2)) {
      setActionError('Enter the contact person and follow-up notes.'); return
    }
    busyRef.current = true; setBusy(true)
    try {
      if (action === 'receipt') {
        await recordAdvanceTransaction(id, {
          ...receipt, amount: Number(receipt.amount),
          reference_number: receipt.reference_number.trim() || null,
          bank_reference: receipt.bank_reference.trim() || null,
          attachment: receipt.attachment.trim() || null,
        })
        setNotice('Advance receipt recorded successfully. No project work status was changed.')
      } else if (action === 'apply') {
        await applyAdvanceToInvoice(id, { invoice_id: Number(apply.invoice_id), amount: Number(apply.amount) })
        setNotice('Advance applied to invoice. No additional cash receipt was created.')
      } else {
        await recordAdvanceFollowUp(id, { ...followup, contact_person: followup.contact_person.trim(), remarks: followup.remarks.trim(), next_followup_date: followup.next_followup_date || null })
        setNotice('Follow-up recorded successfully.')
      }
      setAction(null)
      // A failed refresh must not be presented as a failed financial write.
      await Promise.all([refreshDetail(id), refreshList()])
    } catch (err) {
      setActionError(`${errorText(err)} Check payment history before retrying if the connection was interrupted.`)
    } finally {
      busyRef.current = false; setBusy(false)
    }
  }

  return <div className="finance-page cap-page">
    <header className="cap-heading">
      <div><h1>Client Advance Payments</h1><p>Track advance receipts, invoice adjustments and pending client collections independently of project delivery.</p></div>
      <button className="finance-secondary-button" disabled={busy || loading || detailLoading} onClick={() => { void refreshList(); if (selected != null) void refreshDetail(selected) }}><RefreshCcw size={16}/> Refresh</button>
    </header>
    {listError && <div className="cap-error" role="alert">Project list could not be refreshed: {listError}</div>}
    {selected == null ? <>
      <div className="finance-kpi-grid cap-kpis">
        {[['Expected advance', sum('advance_amount')], ['Received advance', sum('received_amount')], ['Pending advance', sum('pending_amount')], ['Overdue advance', sum('pending_amount', scoped.filter(r => due(r) === 'overdue'))]].map(([title, value]) => <div className="finance-kpi-card" key={title}><span>{title}</span><strong>{value}</strong><small>{amountVisible ? 'INR · selected projects' : 'Amounts restricted'}</small></div>)}
      </div>
      <section className="finance-panel cap-panel">
        <div className="cap-controls">
          <label className="cap-search"><Search size={18}/><input value={search} onChange={e => setSearch(e.target.value)} placeholder="Search client or project" aria-label="Search client or project"/></label>
          <label><span>Department</span><select value={department} onChange={e => setDepartment(e.target.value)}><option value="">All departments</option>{Array.from(new Map(projects.map(row => [row.department_code, row.department]))).map(([code, name]) => <option key={code} value={code}>{name}</option>)}</select></label>
          <label className="cap-checkbox"><input type="checkbox" checked={showAll} onChange={e => setShowAll(e.target.checked)}/> Include projects without advance terms</label>
        </div>
        <div className="cap-filters">{filters.filter(([key]) => key !== 'available' || amountVisible).map(([key, name]) => <button key={key} className={filter === key ? 'finance-primary-button' : 'finance-secondary-button'} aria-pressed={filter === key} onClick={() => setFilter(key)}>{name}</button>)}</div>
        {loading ? <p role="status">Loading projects…</p> : !visible.length ? <p className="cap-empty">No matching projects.</p> :
          <div className="cap-table-wrap"><table className="cap-table"><thead><tr><th>Project / Client</th><th>Expected</th><th>Received</th><th>Pending</th><th>Available</th><th>Final due date</th><th>Collection status</th><th/></tr></thead>
            <tbody>{visible.map(row => <tr key={row.project_id}><td><strong>{row.project_name}</strong><small>{row.client || '—'} · {row.department}</small></td><td>{money(row.advance_amount)}</td><td>{money(row.received_amount)}</td><td>{money(row.pending_amount)}</td><td>{row.financial_amounts_visible ? money(available(row)) : '—'}</td><td>{row.final_date || '—'}</td><td><Status row={row}/></td><td><button className="finance-secondary-button" onClick={() => open(row)}>View project</button></td></tr>)}</tbody>
          </table></div>}
        <small className="cap-muted">{visible.length} matching projects · amounts in INR</small>
      </section>
    </> : <>
      <div><button className="finance-secondary-button" disabled={busy} onClick={back}><ArrowLeft size={16}/> All projects</button></div>
      {detailLoading && <p role="status">Loading payment details…</p>}
      {detailError && <div className="cap-error" role="alert">{detailError} <button className="finance-secondary-button" onClick={() => void refreshDetail(selected)}>Retry</button></div>}
      {notice && <div role="status" className="cap-success"><CheckCircle2 size={18}/>{notice}</div>}
      {detail && <section className="finance-panel cap-panel">
        <div className="cap-heading"><div><h2>{detail.project_name}</h2><p>{detail.client || '—'} · {detail.department} · Project #{detail.project_id}</p></div><Status row={detail}/></div>
        <div className="cap-facts">
          <Fact title="Expected advance" value={money(detail.advance_amount)}/><Fact title="Received advance" value={money(detail.received_amount)}/>
          <Fact title="Pending advance" value={money(detail.pending_amount)}/><Fact title="Available to apply" value={detail.financial_amounts_visible ? money(available(detail)) : '—'}/>
          <Fact title="Applied to invoices" value={money(detail.adjusted_amount)}/><Fact title="ERP workflow" value={label(detail.workflow_status)}/>
          <Fact title="Expected date" value={detail.expected_date || '—'}/><Fact title="Final due date" value={detail.final_date || '—'}/>
          <Fact title="Operational completion" value={detail.operational_completion_date ? `Completed · ${detail.operational_completion_date}` : 'Not recorded'}/>
          <Fact title="Finance closure" value={detail.finance_closed_at ? `Closed · ${detail.finance_closed_at.slice(0,10)}` : 'Not closed'}/>
        </div>
        {detail.payment_terms && <p><strong>Agreed payment terms:</strong> {detail.payment_terms}</p>}
        {!detail.financial_amounts_visible && <p>Financial amounts and payment history are restricted for your role.</p>}
        {canWrite && detail.financial_amounts_visible && <div className="finance-toolbar-actions">
          {detail.advance_required && <button className="finance-primary-button" disabled={busy || detailLoading || action === 'receipt'} onClick={() => chooseAction('receipt')}><Wallet size={16}/> Record received payment</button>}
          <button className="finance-secondary-button" disabled={busy || detailLoading || action === 'apply' || !eligible.length || numeric(collection?.advance_unapplied_inr) <= 0} onClick={() => chooseAction('apply')}>Apply to invoice</button>
          {detail.advance_required && <button className="finance-secondary-button" disabled={busy || detailLoading || action === 'followup'} onClick={() => chooseAction('followup')}>Add follow-up</button>}
        </div>}
        {canWrite && action && <form className="cap-form" onSubmit={submit}>
          <h3>{action === 'receipt' ? 'Record received advance' : action === 'apply' ? 'Apply advance to invoice' : 'Record collection follow-up'}</h3>
          {actionError && <div className="cap-error" role="alert">{actionError}</div>}
          <fieldset disabled={busy || detailLoading || !!detailError}>
            {action === 'receipt' && <div className="cap-form-grid">
              <label><span>Amount received *</span><input required inputMode="decimal" type="number" min="0.01" max="100000000000" step="0.01" value={receipt.amount} onChange={e => setReceipt({...receipt, amount: e.target.value})}/></label>
              <label><span>Currency *</span><select value={receipt.currency} onChange={e => setReceipt({...receipt, currency: e.target.value})}>{Array.from(new Set(['INR', detail.advance_currency || 'INR'])).map(c => <option key={c}>{c}</option>)}</select></label>
              <label><span>Payment date *</span><input required type="date" max={indiaDateInput()} value={receipt.payment_date} onChange={e => setReceipt({...receipt, payment_date: e.target.value})}/></label>
              <label><span>Payment method *</span><select value={receipt.payment_mode} onChange={e => setReceipt({...receipt, payment_mode: e.target.value})}>{modes.map(mode => <option key={mode} value={mode}>{label(mode)}</option>)}</select></label>
              <label><span>Receipt / payment reference</span><input maxLength={160} value={receipt.reference_number} onChange={e => setReceipt({...receipt, reference_number: e.target.value})}/></label>
              <label><span>Bank / UTR reference</span><input maxLength={160} value={receipt.bank_reference} onChange={e => setReceipt({...receipt, bank_reference: e.target.value})}/></label>
              <label className="cap-full"><span>Supporting document reference (optional)</span><input maxLength={512} value={receipt.attachment} onChange={e => setReceipt({...receipt, attachment: e.target.value})} placeholder="Receipt number or document reference"/></label>
              <p className="cap-full cap-muted">Record actual money received only. Foreign currency uses the existing locked commercial rate. At least one payment reference is required.</p>
              {receipt.currency === 'INR' && Number(receipt.amount) > numeric(detail.pending_amount) && <p className="cap-full cap-warning">This receipt exceeds the pending advance. Verify the actual amount before saving.</p>}
            </div>}
            {action === 'apply' && <div className="cap-form-grid">
              <label><span>Payable invoice *</span><select required value={apply.invoice_id} onChange={e => setApply({invoice_id:e.target.value, amount:''})}><option value="">Choose invoice</option>{eligible.map(row => <option key={row.invoice_id} value={row.invoice_id}>{row.invoice_number} · {money(row.balance, row.currency)} balance</option>)}</select></label>
              <label><span>Amount to apply (INR) *</span><input required type="number" min="0.01" step="0.01" max={maxApply} value={apply.amount} onChange={e => setApply({...apply, amount:e.target.value})}/></label>
              <p className="cap-full">Available: <strong>{money(collection?.advance_unapplied_inr)}</strong> · Maximum for this invoice: <strong>{money(maxApply)}</strong></p>
              <button className="finance-secondary-button" type="button" disabled={!invoice || maxApply <= 0} onClick={() => setApply({...apply, amount:maxApply.toFixed(2)})}>Use maximum</button>
              {applyPreview && <p className="cap-full" role="status">Resulting Balance{applyPreview.isEstimate ? ' (estimated INR equivalent)' : ' (INR)'}: <strong>{money(applyPreview.resultingBalanceInr)}</strong> · Advance remaining: <strong>{money(applyPreview.remainingAdvanceInr)}</strong></p>}
              <p className="cap-full cap-muted">Only previously received money is applied. The invoice face value and actual cash collected do not change.</p>
            </div>}
            {action === 'followup' && <div className="cap-form-grid">
              <label><span>Contact person *</span><input required minLength={2} maxLength={255} value={followup.contact_person} onChange={e => setFollowup({...followup,contact_person:e.target.value})}/></label>
              <label><span>Method</span><select value={followup.communication_type} onChange={e => setFollowup({...followup,communication_type:e.target.value})}>{channels.map(channel => <option key={channel} value={channel}>{label(channel)}</option>)}</select></label>
              <label><span>Next follow-up</span><input type="date" min={indiaDateInput()} value={followup.next_followup_date} onChange={e => setFollowup({...followup,next_followup_date:e.target.value})}/></label>
              <label className="cap-full"><span>Notes *</span><textarea required minLength={2} maxLength={5000} rows={3} value={followup.remarks} onChange={e => setFollowup({...followup,remarks:e.target.value})}/></label>
            </div>}
          </fieldset>
          <div className="finance-toolbar-actions"><button className="finance-primary-button" type="submit" disabled={busy || detailLoading || !!detailError || (action === 'apply' && !applyPreview)}>{busy ? 'Saving…' : action === 'receipt' ? 'Save receipt' : action === 'apply' ? 'Confirm application' : 'Save follow-up'}</button><button className="finance-secondary-button" type="button" disabled={busy} onClick={() => chooseAction(null)}>Cancel</button></div>
        </form>}
      </section>}
      {collectionError && <div className="cap-error" role="alert">Invoice and project collection data could not be loaded: {collectionError} <button className="finance-secondary-button" onClick={() => void refreshDetail(selected)}>Retry</button></div>}
      {collection && <section className="finance-panel cap-panel">
        <div className="cap-heading"><div><h2>Project collections &amp; invoices</h2><p>Payment and write-off balances are separate from project delivery.</p></div><span className="cap-status">{collection.collection_status}</span></div>
        {collection.financial_amounts_visible && <div className="cap-facts"><Fact title="Project value" value={money(collection.project_value_inr)}/><Fact title="Invoice cash received" value={money(collection.invoice_cash_payments_inr)}/><Fact title="Total cash collected" value={money(collection.total_collected_inr)}/><Fact title="Project value less cash collected (INR)" value={money(collection.remaining_project_balance_inr)}/><Fact title="Approved bad debt remaining" value={money(collection.approved_bad_debt_inr)}/><Fact title="Collectible raised invoice balance" value={money(collection.collectible_invoiced_inr)}/></div>}
        {collection.invoices.length ? <div className="cap-table-wrap"><table className="cap-table"><thead><tr><th>Invoice</th><th>Status</th><th>Value</th><th>Cash paid</th><th>Advance applied</th><th>Balance</th><th>Bad debt</th><th>Collectible</th>{canOpenBilling && <th/>}</tr></thead><tbody>
          {collection.invoices.map(row => <tr key={row.invoice_id}><td>{row.invoice_number}</td><td>{label(row.status)}</td><td>{money(row.invoice_total,row.currency)}</td><td>{money(row.cash_payments,row.currency)}</td><td>{money(row.advance_applied,row.currency)}</td><td>{money(row.balance,row.currency)}</td><td>{money(row.approved_bad_debt,row.currency)}</td><td>{money(row.collectible_balance,row.currency)}</td>{canOpenBilling && <td><Link className="finance-secondary-button" to={`/finance/billing?project=${selected}&invoice=${row.invoice_id}`}>Billing / bad debt</Link></td>}</tr>)}
        </tbody></table></div> : <p className="cap-empty">No invoices raised yet. Advance receipts can be recorded before billing.</p>}
        <p className="cap-muted">Project value less collected cash is an informational INR figure, not the invoice-native collectible balance. Bad debt is never received cash. Finance proposes overdue invoice write-offs in Billing &amp; Invoices; Management approval is required. Approved debt recovery stays in Billing.</p>
      </section>}
      {detail?.financial_amounts_visible && <section className="finance-panel cap-panel">
        <h2>Payment history</h2>
        {detail.transactions.length ? <div className="cap-table-wrap"><table className="cap-table"><thead><tr><th>Date</th><th>Received</th><th>Reference</th><th>Applied (INR)</th><th>Allocation history</th><th>Recorded by</th></tr></thead><tbody>
          {detail.transactions.map(row => <tr key={row.id}><td>{row.payment_date}<small>{label(row.payment_mode)}</small></td><td>{money(row.amount,row.currency)}<small>{row.is_reversed ? 'Reversed — not counted' : money(row.amount_inr)}</small></td><td>{row.reference_number || row.bank_reference || '—'}{row.reference_number && row.bank_reference && <small>{row.bank_reference}</small>}{row.attachment && <small>Proof: {row.attachment}</small>}</td><td>{money(row.adjusted_amount_inr)}</td><td>{row.allocations?.length ? row.allocations.map((a,index) => <small key={index}>{collection?.invoices.find(inv => inv.invoice_id === a.invoice_id)?.invoice_number || `Invoice #${a.invoice_id}`}: {money(a.amount_inr)}</small>) : '—'}</td><td>{row.recorded_by || '—'}</td></tr>)}
        </tbody></table></div> : <p className="cap-empty">No advance receipts recorded yet.</p>}
        <h2>Follow-up history</h2>
        {detail.followups.length ? detail.followups.map(row => <article className="cap-log" key={row.id}><strong>{row.contact_person} · {label(row.communication_type)}</strong><small>{row.followup_date} · {row.created_by || '—'}{row.next_followup_date && ` · Next: ${row.next_followup_date}`}</small><p>{row.remarks}</p></article>) : <p className="cap-empty">No follow-ups recorded.</p>}
        <details><summary>Advance status audit history ({detail.status_history.length})</summary>{detail.status_history.map(row => <article className="cap-log" key={row.id}><strong>{row.old_status_label || 'Initial'} → {row.new_status_label}</strong><small>{row.created_at} · {row.created_by || '—'}</small><p>{row.remarks}</p></article>)}</details>
      </section>}
    </>}
  </div>
}
