import { RefreshCcw } from 'lucide-react'
import { useCallback, useEffect, useState } from 'react'
import { apiFetch } from '../../lib/api'
import { formatInr } from '../finance/finance-utils'
import './petty-cash.css'
import { PettyCashHistoryButtons } from './PettyCashHistoryButtons'
import { PettyCashRequestsTable } from './PettyCashRequestsTable'
import { PettyCashSummaryCards } from './PettyCashSummaryCards'
import { errorText, type PettyCashSummary } from './pettyCash'

/** Petty Cash Management tab inside Finance's Expense Claims & Approvals page. */
export function PettyCashManagement() {
  const [summary, setSummary] = useState<PettyCashSummary | null>(null)
  const [accountId, setAccountId] = useState('')
  const [revision, setRevision] = useState(0)
  const [error, setError] = useState('')
  const refresh = useCallback(() => setRevision(value => value + 1), [])

  useEffect(() => {
    let cancelled = false
    apiFetch<PettyCashSummary>('/petty-cash/summary')
      .then(result => { if (!cancelled) { setSummary(result); setError('') } })
      .catch(err => { if (!cancelled) setError(errorText(err, 'Could not load petty cash')) })
    return () => { cancelled = true }
  }, [revision])

  useEffect(() => {
    const refreshVisible = () => { if (document.visibilityState === 'visible') refresh() }
    window.addEventListener('focus', refreshVisible)
    const timer = window.setInterval(refreshVisible, 30_000)
    return () => { window.removeEventListener('focus', refreshVisible); window.clearInterval(timer) }
  }, [refresh])

  const account = summary?.accounts.find(item => String(item.id) === accountId)
  return (
    <>
      <div className="finance-toolbar">
        <label className="finance-field"><span>Petty cash account</span><select value={accountId} onChange={event => setAccountId(event.target.value)}><option value="">All Admins and branches</option>{summary?.accounts.map(item => <option key={item.id} value={item.id}>{item.recipient_name} · {item.branch_name} · {formatInr(Number(item.available_balance))} available</option>)}</select></label>
        <div className="finance-toolbar-actions">
          <button type="button" className="finance-secondary-button" onClick={refresh}><RefreshCcw size={16} /> Refresh</button>
        </div>
      </div>
      {error && <div className="finance-error" role="alert">{error}</div>}
      <PettyCashSummaryCards summary={summary && account ? { ...summary, ...account } : summary} allocatedLabel="Total Funds Allocated" />
      <section className="finance-panel">
        <div className="panel-title-row"><div><span className="section-kicker">FUND REQUESTS</span><h2>Petty Cash Fund Requests</h2></div></div>
        <div className="approval-note">Admin-raised requests appear here. Funds can be released only after both Vinod Kumar CS and Chethan Kumar KG approve the request.</div>
        <PettyCashRequestsTable mode="finance" revision={revision} onChanged={refresh} />
      </section>
      <PettyCashHistoryButtons
        account={account} allLabel="All Admins and branches" showAccount revision={revision} onChanged={refresh}
        emptyMessages={{ allocations: 'No funds have been allocated yet.', expenses: 'No petty cash expenses have been recorded yet.' }}
      />
    </>
  )
}
