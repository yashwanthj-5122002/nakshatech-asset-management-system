import { FileText, RotateCcw, Search } from 'lucide-react'
import { useEffect, useState } from 'react'
import { PaginationBar } from '../../components/PaginationBar'
import { apiFetch } from '../../lib/api'
import { formatStandardDateTime } from '../../lib/dateTime'
import { formatInr } from '../finance/finance-utils'
import { PettyCashDialog } from './PettyCashDialog'
import { PettyCashHistoryModal } from './PettyCashHistoryModal'
import { errorText, monthLabel, newRequestId, openBill, type PettyCashBill, type PettyCashSection, type PettyCashTransaction, type PettyCashTransactionPage } from './pettyCash'

const PAGE_SIZE = 10

function displayDate(value: string) { return new Date(`${value}T00:00:00`).toLocaleDateString('en-IN', { day: '2-digit', month: 'short', year: 'numeric' }) }

/**
 * Allocation history or expense register in a popup, with month and date filters.
 * `showAccount` adds the recipient and branch for Finance.
 */
export function PettyCashHistory({ section, title, description, emptyMessage, accountId, showAccount, revision, onChanged, onClose }: {
  section: PettyCashSection
  title: string
  description: string
  emptyMessage: string
  accountId: string
  showAccount: boolean
  revision: number
  onChanged: () => void
  onClose: () => void
}) {
  const [data, setData] = useState<PettyCashTransactionPage | null>(null)
  const [page, setPage] = useState(1)
  const [query, setQuery] = useState('')
  const [search, setSearch] = useState('')
  const [month, setMonth] = useState('')
  const [date, setDate] = useState('')
  const [error, setError] = useState('')
  const [reversing, setReversing] = useState<{ item: PettyCashTransaction; requestId: string } | null>(null)
  const [reason, setReason] = useState('')
  const [reverseError, setReverseError] = useState('')
  const [busy, setBusy] = useState(false)
  const expenses = section === 'expenses'

  useEffect(() => {
    const timer = window.setTimeout(() => { setSearch(query.trim()); setPage(1) }, 300)
    return () => window.clearTimeout(timer)
  }, [query])
  useEffect(() => setPage(1), [accountId])

  useEffect(() => {
    let cancelled = false
    const params = new URLSearchParams({ section, page: String(page), page_size: String(PAGE_SIZE) })
    if (accountId) params.set('account_id', accountId)
    if (search) params.set('search', search)
    if (month) params.set('month', month)
    if (date) params.set('on_date', date)
    apiFetch<PettyCashTransactionPage>(`/petty-cash/transactions?${params}`)
      .then(result => { if (!cancelled) { setData(result); setError('') } })
      .catch(err => { if (!cancelled) setError(errorText(err, 'Could not load petty cash history')) })
    return () => { cancelled = true }
  }, [section, page, search, accountId, month, date, revision])

  function filterMonth(value: string) {
    setMonth(value)
    if (value && !date.startsWith(value)) setDate('')
    setPage(1)
  }

  function filterDate(value: string) {
    setDate(value)
    if (value) setMonth(value.slice(0, 7))
    setPage(1)
  }

  function clearFilters() {
    setMonth('')
    setDate('')
    setQuery('')
    setSearch('')
    setPage(1)
  }

  async function viewBill(bill: PettyCashBill) {
    try { await openBill(bill) } catch (err) { setError(errorText(err, 'Could not open the bill')) }
  }

  async function reverse() {
    if (!reversing) return
    setBusy(true)
    setReverseError('')
    try {
      await apiFetch(`/petty-cash/transactions/${reversing.item.id}/reverse`, {
        method: 'POST', body: JSON.stringify({ request_id: reversing.requestId, reason }),
      })
      setReversing(null)
      onChanged()
    } catch (err) {
      setReverseError(errorText(err, 'Could not reverse the transaction'))
    } finally {
      setBusy(false)
    }
  }

  function status(item: PettyCashTransaction) {
    if (item.reverses_code) return <span className="finance-status tone-warning">Reversal of {item.reverses_code}</span>
    if (item.reversed_by_code) return <span className="finance-status tone-danger">Reversed by {item.reversed_by_code}</span>
    return <span className="finance-status tone-success">Recorded</span>
  }

  const items = data?.items ?? []
  const total = data?.total ?? 0
  const kind = expenses ? 'Expense' : 'Allocation'
  const months = data?.months ?? []
  const period = date ? displayDate(date) : month ? monthLabel(month) : 'All Months'

  return (
    <PettyCashHistoryModal title={title} description={description} onClose={onClose}>
      <div className="petty-cash-filters">
        <label className="finance-field"><span>{kind} Month</span><select value={month} onChange={event => filterMonth(event.target.value)}><option value="">All Months</option>{month && !months.includes(month) && <option value={month}>{monthLabel(month)}</option>}{months.map(value => <option key={value} value={value}>{monthLabel(value)}</option>)}</select></label>
        <label className="finance-field"><span>{kind} Date</span><input type="date" value={date} onChange={event => filterDate(event.target.value)} /></label>
        <button type="button" className="finance-secondary-button" onClick={clearFilters} disabled={!month && !date && !query}><RotateCcw size={15} /> Clear Filters</button>
        <div className="petty-cash-period-total" role="status"><span>Total {expenses ? 'Expenses' : 'Allocated'} · {period}</span><strong>{data ? formatInr(Number(data.period_total)) : '—'}</strong><small>Net of reversals{search ? ' · not limited by search' : ''}</small></div>
      </div>
      <div className="finance-toolbar"><label className="finance-search"><Search size={16} /><input value={query} onChange={event => setQuery(event.target.value)} aria-label={`Search ${title}`} placeholder={expenses ? 'Search title, category or description' : 'Search reference or remarks'} /></label></div>
      {error && <div className="finance-error">{error}</div>}
      {!data ? !error && <div className="finance-empty-state">Loading...</div> : items.length === 0 ? <div className="finance-empty-state">{search || month || date ? 'Nothing matches your search or filters.' : emptyMessage}</div> : (
        <div className="finance-table-wrap"><table className="finance-table">
          <thead><tr><th>Entry</th><th>Date</th>{showAccount && <th>Admin / Branch</th>}{!showAccount && <th>Branch</th>}{expenses ? <><th>Expense</th><th>Bills</th></> : <><th>Payment</th><th>Remarks</th></>}<th>Amount</th><th>Balance After</th><th>Status</th></tr></thead>
          <tbody>{items.map(item => <tr key={item.id}>
            <td><strong>{item.code}</strong><br /><small>{item.created_by_name}</small><br /><small>{formatStandardDateTime(item.created_at)}</small></td>
            <td>{displayDate(item.transaction_date)}</td>
            <td>{showAccount ? <><strong>{item.recipient_name}</strong><br /><small>{item.branch_name}</small></> : item.branch_name}</td>
            {expenses ? <>
              <td>{item.title && <><strong>{item.title}</strong><br /></>}<small>{[item.category, item.notes].filter(Boolean).join(' · ')}</small></td>
              <td>{item.bills.length === 0 ? '—' : item.bills.map(bill => <button key={bill.id} type="button" className="finance-secondary-button" title={bill.filename} onClick={() => void viewBill(bill)}><FileText size={14} /> View Bill</button>)}</td>
            </> : <>
              <td>{item.payment_mode || '—'}{item.reference && <><br /><small>{item.reference}</small></>}</td>
              <td>{item.notes || '—'}</td>
            </>}
            <td><strong>{item.reverses_code ? '−' : ''}{formatInr(Number(item.amount))}</strong></td>
            <td>{formatInr(Number(item.balance_after))}</td>
            <td>{status(item)}{item.can_reverse && <><br /><button type="button" className="finance-inline-link" onClick={() => { setReason(''); setReverseError(''); setReversing({ item, requestId: newRequestId() }) }}>Reverse entry</button></>}</td>
          </tr>)}</tbody>
        </table></div>
      )}
      <PaginationBar page={page} pageCount={Math.max(1, Math.ceil(total / PAGE_SIZE))} total={total} rangeStart={(page - 1) * PAGE_SIZE + 1} rangeEnd={Math.min(page * PAGE_SIZE, total)} onPageChange={setPage} />
      {reversing && <PettyCashDialog
        title={`Reverse ${reversing.item.code}`}
        description={`${formatInr(Number(reversing.item.amount))} will be ${expenses ? 'returned to' : 'removed from'} the balance. The original entry stays in the history.`}
        submitLabel="Reverse Entry" busy={busy} error={reverseError} onSubmit={() => void reverse()} onClose={() => setReversing(null)}
      >
        <label className="finance-field full"><span>Reason *</span><textarea value={reason} onChange={event => setReason(event.target.value)} minLength={5} maxLength={2000} required autoFocus /></label>
      </PettyCashDialog>}
    </PettyCashHistoryModal>
  )
}
