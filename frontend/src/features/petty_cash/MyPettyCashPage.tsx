import { FilePlus2, RefreshCcw } from 'lucide-react'
import { useCallback, useEffect, useState } from 'react'
import { Link, useLocation } from 'react-router-dom'
import { DashboardHeader } from '../../components/DashboardHeader'
import { apiFetch } from '../../lib/api'
import { formatInr } from '../finance/finance-utils'
import '../finance/finance-expenses.css'
import { PettyCashHistoryButtons } from './PettyCashHistoryButtons'
import { PettyCashSummaryCards } from './PettyCashSummaryCards'
import { errorText, type PettyCashSummary } from './pettyCash'

export function MyPettyCashPage() {
  const notice = (useLocation().state as { notice?: string } | null)?.notice
  const [summary, setSummary] = useState<PettyCashSummary | null>(null)
  const [accountId, setAccountId] = useState('')
  const [revision, setRevision] = useState(0)
  const [error, setError] = useState('')
  const refresh = useCallback(() => setRevision(value => value + 1), [])

  useEffect(() => {
    let cancelled = false
    apiFetch<PettyCashSummary>('/petty-cash/summary')
      .then(result => { if (!cancelled) { setSummary(result); setError('') } })
      .catch(err => { if (!cancelled) setError(errorText(err, 'Could not load your petty cash')) })
    return () => { cancelled = true }
  }, [revision])

  const accounts = summary?.accounts ?? []
  const account = accounts.find(item => String(item.id) === accountId)
  return (
    <div className="finance-page">
      <DashboardHeader eyebrow="ADMIN · PETTY CASH" title="My Petty Cash" description="Funds received from Finance, office expenses recorded against them, and the balance left to spend." />
      <div className="finance-toolbar">
        {accounts.length > 1 ? <label className="finance-field"><span>Branch / Office</span><select value={accountId} onChange={event => setAccountId(event.target.value)}><option value="">All branches</option>{accounts.map(item => <option key={item.id} value={item.id}>{item.branch_name} · {formatInr(Number(item.available_balance))} available</option>)}</select></label> : <span />}
        <div className="finance-toolbar-actions">
          <button type="button" className="finance-secondary-button" onClick={refresh}><RefreshCcw size={16} /> Refresh</button>
          <Link className="finance-primary-button" to="/admin/petty-cash/new"><FilePlus2 size={16} /> Record Expense</Link>
        </div>
      </div>
      {error && <div className="finance-error" role="alert">{error}</div>}
      {notice && <div className="success-message" role="status">{notice}</div>}
      <PettyCashSummaryCards summary={summary && account ? { ...summary, ...account } : summary} allocatedLabel="Total Funds Received" />
      <PettyCashHistoryButtons
        account={account} allLabel="All branches" showAccount={false} revision={revision} onChanged={refresh}
        emptyMessages={{ allocations: 'Finance has not allocated any petty cash to you yet.', expenses: 'You have not recorded any petty cash expenses yet.' }}
      />
    </div>
  )
}
