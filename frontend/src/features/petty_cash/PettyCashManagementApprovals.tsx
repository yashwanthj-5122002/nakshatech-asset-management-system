import { CheckCircle2, Paperclip, RefreshCcw, ThumbsDown } from 'lucide-react'
import { useCallback, useEffect, useState } from 'react'
import { apiFetch } from '../../lib/api'
import { PaginationBar } from '../../components/PaginationBar'
import './petty-cash.css'
import { formatIndiaDateTime } from '../../lib/date'
import { formatInr } from '../finance/finance-utils'
import {
  REQUEST_STATUS_LABELS, errorText, openAttachment,
  type PettyCashRequest, type PettyCashRequestPage,
} from './pettyCash'

/** Petty cash funding requests inside the Management approval area. */
export function PettyCashManagementApprovals() {
  const PAGE_SIZE = 10
  const [data, setData] = useState<PettyCashRequestPage | null>(null)
  const [filter, setFilter] = useState('')
  const [page, setPage] = useState(1)
  const [revision, setRevision] = useState(0)
  const items = data?.items ?? []
  const refresh = useCallback(() => setRevision(value => value + 1), [])
  const [error, setError] = useState('')
  const [message, setMessage] = useState('')
  const [notes, setNotes] = useState<Record<number, string>>({})
  const [busy, setBusy] = useState('')

  const load = useCallback(() => {
    let cancelled = false
    const params = new URLSearchParams({ page: String(page), page_size: String(PAGE_SIZE) })
    if (filter) params.set('status', filter)
    apiFetch<PettyCashRequestPage>(`/petty-cash/requests?${params}`)
      .then(result => { if (!cancelled) { setData(result); setError('') } })
      .catch(err => { if (!cancelled) { setData(null); setError(errorText(err, 'Unable to load petty cash requests')) } })
    return () => { cancelled = true }
  }, [page, filter, revision])

  useEffect(() => load(), [load])

  useEffect(() => {
    const refreshVisible = () => { if (document.visibilityState === 'visible') refresh() }
    window.addEventListener('focus', refreshVisible)
    const timer = window.setInterval(refreshVisible, 30_000)
    return () => { window.removeEventListener('focus', refreshVisible); window.clearInterval(timer) }
  }, [refresh])

  async function decide(item: PettyCashRequest, action: 'approve' | 'reject') {
    if (busy || !item.can_approve) return
    const note = (notes[item.id] || '').trim()
    if (action === 'reject' && !note) {
      setError('A rejection reason is required.')
      return
    }
    setBusy(`${item.id}-${action}`)
    setError('')
    setMessage('')
    try {
      await apiFetch(`/petty-cash/requests/${item.id}/decision`, {
        method: 'POST',
        body: JSON.stringify({ action, remarks: note || null }),
      })
      setMessage(`${item.request_number} decision saved: ${action}.`)
      setNotes(current => ({ ...current, [item.id]: '' }))
      refresh()
    } catch (err) {
      setError(errorText(err, 'Unable to save the decision'))
    } finally {
      setBusy('')
    }
  }

  return (
    <section className="panel management-approval-queue">
      <div className="panel-title-row">
        <div><span className="section-kicker">PETTY CASH GOVERNANCE</span><h2>Petty Cash Fund Requests</h2></div>
        <span className="count-chip">{data?.total ?? 0}</span>
      </div>
      <div className="management-decision-actions">
        <label className="finance-field"><span>Status</span><select value={filter} onChange={event => { setFilter(event.target.value); setPage(1) }}>
          <option value="">All statuses</option><option value="open">Awaiting management approval</option>
          {Object.entries(REQUEST_STATUS_LABELS).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
        </select></label>
        <button type="button" className="secondary-button" onClick={refresh}><RefreshCcw size={16} /> Refresh</button>
      </div>
      {message && <div className="success-message" role="status">{message}</div>}
      {error && <div className="error-message">{error}</div>}
      <div className="management-approval-list">
        {items.map(item => (
          <article className="management-approval-card" key={item.id}>
            <header>
              <div><span>Petty Cash Request</span><h3>{item.request_number} · {formatInr(Number(item.amount))}</h3></div>
              <div><span className={`status ${item.status}`}>{REQUEST_STATUS_LABELS[item.status]}</span></div>
            </header>
            <div className="management-approval-meta">
              <span>Requested by <b>{item.requested_by_name}</b></span>
              <span>For {item.recipient_name} · {item.branch_name}</span>
              <span>{item.request_date}</span>
              {item.attachment && <button type="button" className="ghost-link" onClick={() => void openAttachment(item.attachment!)}><Paperclip size={14} /> {item.attachment.filename}</button>}
            </div>
            <p>{item.purpose}{item.remarks ? ` · ${item.remarks}` : ''}</p>
            <div className="management-approval-meta">
              {item.approvals.map(approval => (
                <span key={approval.approver_key}>{approval.approver_name}: <b>{approval.decision ? `${approval.decision}${approval.decided_at ? ` · ${formatIndiaDateTime(approval.decided_at)}` : ''}` : 'Pending'}</b>{approval.remarks ? ` · ${approval.remarks}` : ''}</span>
              ))}
            </div>
            {item.rejection && <div className="approval-note">Rejected by {item.rejection.by_name} · {formatIndiaDateTime(item.rejection.at ?? undefined)}{item.rejection.reason ? ` · ${item.rejection.reason}` : ''}</div>}
            {item.release && <div className="approval-note">Released by {item.release.released_by_name} · {item.release.payment_mode} · {item.release.payment_date}{item.release.reference ? ` · Ref ${item.release.reference}` : ''} · {item.release.transaction_code}</div>}
            {item.can_approve ? <>
              <label className="management-decision-remarks"><span>Your Remarks</span><textarea rows={2} value={notes[item.id] || ''} onChange={event => setNotes(current => ({ ...current, [item.id]: event.target.value }))} placeholder="Required for rejection; optional for approval" /></label>
              <div className="management-decision-actions">
                <button className="primary-button" onClick={() => void decide(item, 'approve')} disabled={!!busy}><CheckCircle2 size={16} /> Approve Request</button>
                <button className="danger-button" onClick={() => void decide(item, 'reject')} disabled={!!busy}><ThumbsDown size={16} /> Reject Request</button>
              </div>
            </> : item.status === 'released' || item.status === 'rejected'
              ? null
              : <div className="approval-note">Both management approvals are required before Finance can release the funds.</div>}
          </article>
        ))}
        {!items.length && !error && <div className="empty-state"><CheckCircle2 size={28} /><strong>{data ? 'No petty cash fund requests in this view' : 'Loading petty cash requests…'}</strong><span>Admin-raised requests appear here for approval.</span></div>}
      </div>
      <PaginationBar page={page} pageCount={Math.max(1, Math.ceil((data?.total ?? 0) / PAGE_SIZE))}
        total={data?.total ?? 0} rangeStart={items.length ? (page - 1) * PAGE_SIZE + 1 : 0}
        rangeEnd={(page - 1) * PAGE_SIZE + items.length} onPageChange={setPage} label="Petty cash requests" />
    </section>
  )
}
