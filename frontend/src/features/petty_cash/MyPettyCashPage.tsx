import { FilePlus2, Plus, RefreshCcw } from 'lucide-react'
import { useCallback, useEffect, useState } from 'react'
import { Link, useLocation, useSearchParams } from 'react-router-dom'
import { useAuth } from '../../context/AuthContext'
import { DashboardHeader } from '../../components/DashboardHeader'
import { apiFetch } from '../../lib/api'
import { formatInr } from '../finance/finance-utils'
import '../finance/finance-expenses.css'
import './petty-cash.css'
import { PettyCashHistoryButtons } from './PettyCashHistoryButtons'
import { PettyCashRequestDialog } from './PettyCashRequestDialog'
import { PettyCashRequestsTable } from './PettyCashRequestsTable'
import { PettyCashSummaryCards } from './PettyCashSummaryCards'
import { errorText, type PettyCashRecipient, type PettyCashSummary } from './pettyCash'

export function MyPettyCashPage() {
  const { user } = useAuth()
  const [searchParams, setSearchParams] = useSearchParams()
  const notice = (useLocation().state as { notice?: string } | null)?.notice
  const [summary, setSummary] = useState<PettyCashSummary | null>(null)
  const [accountId, setAccountId] = useState('')
  const [revision, setRevision] = useState(0)
  const [error, setError] = useState('')
  const [recipients, setRecipients] = useState<PettyCashRecipient[]>([])
  const [requesting, setRequesting] = useState(false)
  const [loadingRecipients, setLoadingRecipients] = useState(false)
  const [recipientError, setRecipientError] = useState('')
  const [requestNotice, setRequestNotice] = useState('')
  const refresh = useCallback(() => setRevision(value => value + 1), [])

  useEffect(() => {
    let cancelled = false
    apiFetch<PettyCashSummary>('/petty-cash/summary')
      .then(result => { if (!cancelled) { setSummary(result); setError('') } })
      .catch(err => { if (!cancelled) setError(errorText(err, 'Could not load your petty cash')) })
    return () => { cancelled = true }
  }, [revision])

  const openRequest = useCallback(async () => {
    setRecipientError('')
    setLoadingRecipients(true)
    try {
      const result = await apiFetch<PettyCashRecipient[]>('/petty-cash/recipients')
      if (!result.some(item => item.id === user?.id)) {
        throw new Error('Your Admin account is not eligible to receive petty cash. Check your account and branch access.')
      }
      setRecipients(result)
      setRequesting(true)
    } catch (err) {
      setRecipientError(errorText(err, 'Could not load the authorized recipients'))
    } finally {
      setLoadingRecipients(false)
    }
  }, [user?.id])

  useEffect(() => {
    if (searchParams.get('request') !== '1') return
    setSearchParams({}, { replace: true })
    void openRequest()
  }, [searchParams, setSearchParams, openRequest])

  useEffect(() => {
    const refreshVisible = () => { if (document.visibilityState === 'visible') refresh() }
    window.addEventListener('focus', refreshVisible)
    const timer = window.setInterval(refreshVisible, 30_000)
    return () => { window.removeEventListener('focus', refreshVisible); window.clearInterval(timer) }
  }, [refresh])

  const accounts = summary?.accounts ?? []
  const account = accounts.find(item => String(item.id) === accountId)
  return (
    <div className="finance-page">
      <DashboardHeader eyebrow="ADMIN · PETTY CASH" title="My Petty Cash" description="Funds requested and received from Finance, office expenses recorded against them, and the balance left to spend." />
      <div className="finance-toolbar">
        {accounts.length > 1 ? <label className="finance-field"><span>Branch / Office</span><select value={accountId} onChange={event => setAccountId(event.target.value)}><option value="">All branches</option>{accounts.map(item => <option key={item.id} value={item.id}>{item.branch_name} · {formatInr(Number(item.available_balance))} available</option>)}</select></label> : <span />}
        <div className="finance-toolbar-actions">
          <button type="button" className="finance-secondary-button" onClick={refresh}><RefreshCcw size={16} /> Refresh</button>
          <button type="button" className="finance-secondary-button" onClick={() => void openRequest()} disabled={loadingRecipients}><Plus size={16} /> {loadingRecipients ? 'Loading…' : 'Request Petty Cash'}</button>
          <Link className="finance-primary-button" to="/admin/petty-cash/new"><FilePlus2 size={16} /> Record Expense</Link>
        </div>
      </div>
      {(error || recipientError) && <div className="finance-error" role="alert">{recipientError || error}</div>}
      {(notice || requestNotice) && <div className="success-message" role="status">{requestNotice || notice}</div>}
      <PettyCashSummaryCards summary={summary && account ? { ...summary, ...account } : summary} allocatedLabel="Total Funds Received" />
      <section className="finance-panel">
        <div className="panel-title-row"><div><span className="section-kicker">REQUESTS</span><h2>My Petty Cash Requests</h2></div></div>
        <PettyCashRequestsTable mode="admin" revision={revision} onChanged={refresh} />
      </section>
      <PettyCashHistoryButtons
        account={account} allLabel="All branches" showAccount={false} revision={revision} onChanged={refresh}
        emptyMessages={{ allocations: 'Finance has not allocated any petty cash to you yet.', expenses: 'You have not recorded any petty cash expenses yet.' }}
      />
      {requesting && <PettyCashRequestDialog recipients={recipients} defaultRecipientId={user?.id} defaultBranchId={user?.selected_branch_id} onClose={() => setRequesting(false)}
        onSubmitted={created => {
          setRequesting(false)
          setRequestNotice(`${created.request_number} submitted for approval. ${created.approvals.map(item => item.approver_name).join(' and ')} must approve before Finance releases the funds.`)
          refresh()
        }} />}
    </div>
  )
}
