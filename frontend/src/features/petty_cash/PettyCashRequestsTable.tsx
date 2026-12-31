import { Paperclip, Plus } from 'lucide-react'
import { useCallback, useEffect, useState } from 'react'
import { apiFetch } from '../../lib/api'
import { formatIndiaDateTime, indiaDateInput } from '../../lib/date'
import { PaginationBar } from '../../components/PaginationBar'
import { formatInr } from '../finance/finance-utils'
import { PettyCashDialog } from './PettyCashDialog'
import {
  AMOUNT_PATTERN, REQUEST_STATUS_LABELS, errorText, newRequestId, openAttachment, requestStatusTone,
  type PettyCashRequest, type PettyCashRequestPage, type PettyCashRequestStatus,
} from './pettyCash'

const STATUSES: PettyCashRequestStatus[] = ['pending_approval', 'partially_approved', 'approved', 'rejected', 'released']
const PAGE_SIZE = 10

function blankRelease(request: PettyCashRequest) {
  return { key: newRequestId(), amount: request.amount, mode: 'cash', date: indiaDateInput(), reference: '', remarks: '' }
}

/** Funding request register shared by Admin ("My requests") and Finance ("Fund requests"). */
export function PettyCashRequestsTable({ mode, revision, onChanged }: {
  mode: 'admin' | 'finance'
  revision: number
  onChanged: () => void
}) {
  const [data, setData] = useState<PettyCashRequestPage | null>(null)
  const [status, setStatus] = useState('')
  const [query, setQuery] = useState('')
  const [search, setSearch] = useState('')
  const [page, setPage] = useState(1)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [releaseFor, setReleaseFor] = useState<PettyCashRequest | null>(null)
  const [release, setRelease] = useState<ReturnType<typeof blankRelease> | null>(null)
  const [releaseError, setReleaseError] = useState('')
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    const timer = window.setTimeout(() => { setSearch(query); setPage(1) }, 300)
    return () => window.clearTimeout(timer)
  }, [query])

  const load = useCallback(() => {
    const params = new URLSearchParams({ page: String(page), page_size: String(PAGE_SIZE) })
    if (status) params.set('status', status)
    if (search) params.set('search', search)
    let cancelled = false
    apiFetch<PettyCashRequestPage>(`/petty-cash/requests?${params}`)
      .then(result => { if (!cancelled) { setData(result); setError('') } })
      .catch(err => { if (!cancelled) { setData(null); setError(errorText(err, 'Could not load petty cash requests')) } })
    return () => { cancelled = true }
  }, [page, status, search, revision])

  useEffect(() => load(), [load])

  function openRelease(request: PettyCashRequest) {
    setNotice('')
    setReleaseError('')
    setRelease(blankRelease(request))
    setReleaseFor(request)
  }

  async function submitRelease() {
    if (!releaseFor || !release || busy) return
    setBusy(true)
    setReleaseError('')
    try {
      await apiFetch(`/petty-cash/requests/${releaseFor.id}/release`, {
        method: 'POST',
        body: JSON.stringify({
          release_key: release.key, amount: release.amount.trim(), payment_mode: release.mode,
          payment_date: release.date, reference: release.reference.trim() || null, remarks: release.remarks.trim() || null,
        }),
      })
      setNotice(`Funds released for ${releaseFor.request_number}.`)
      setReleaseFor(null)
      setRelease(null)
      onChanged()
    } catch (err) {
      setReleaseError(errorText(err, 'Could not release the funds'))
    } finally {
      setBusy(false)
    }
  }

  const items = data?.items ?? []
  const pageCount = Math.max(1, Math.ceil((data?.total ?? 0) / PAGE_SIZE))
  return (
    <>
      <div className="finance-toolbar">
        <label className="finance-field"><span>Status</span><select value={status} onChange={event => { setStatus(event.target.value); setPage(1) }}><option value="">All statuses</option>{STATUSES.map(value => <option key={value} value={value}>{REQUEST_STATUS_LABELS[value]}</option>)}</select></label>
        <label className="finance-field"><span>Search</span><input value={query} onChange={event => setQuery(event.target.value)} placeholder="Request number, purpose or name" maxLength={120} /></label>
      </div>
      {error && <div className="finance-error" role="alert">{error}</div>}
      {notice && <div className="success-message" role="status">{notice}</div>}
      <div className="finance-table-wrap">
        <table className="finance-table">
          <thead>
            <tr>
              <th>Request</th><th>Requested By</th><th>Recipient · Branch</th><th>Purpose</th><th>Amount</th>
              <th>Management Approvals</th><th>Status</th><th>Actions</th>
            </tr>
          </thead>
          <tbody>
            {items.map(item => (
              <tr key={item.id}>
                <td><strong>{item.request_number}</strong><br /><small>{item.request_date}</small></td>
                <td>{item.requested_by_name}</td>
                <td>{item.recipient_name}<br /><small>{item.branch_name}</small></td>
                <td>{item.purpose}{item.remarks && <><br /><small>{item.remarks}</small></>}
                  {item.attachment && <><br /><button type="button" className="finance-inline-link" onClick={() => void openAttachment(item.attachment!)}><Paperclip size={13} /> {item.attachment.filename}</button></>}</td>
                <td>{formatInr(Number(item.amount))}</td>
                <td>
                  {item.approvals.map(approval => (
                    <div className="petty-cash-approval-line" key={approval.approver_key}>
                      <span>{approval.approver_name}</span>
                      {approval.decision
                        ? <span className={`finance-status tone-${approval.decision === 'approved' ? 'success' : 'danger'}`}>{approval.decision === 'approved' ? 'Approved' : 'Rejected'}{approval.decided_at ? ` · ${formatIndiaDateTime(approval.decided_at)}` : ''}</span>
                        : <span className="finance-status tone-pending">Pending</span>}
                      {approval.remarks && <small>“{approval.remarks}”</small>}
                    </div>
                  ))}
                </td>
                <td>
                  <span className={`finance-status tone-${requestStatusTone(item.status)}`}>{REQUEST_STATUS_LABELS[item.status]}</span>
                  {item.rejection && <div className="petty-cash-approval-line"><small>Rejected by {item.rejection.by_name} · {formatIndiaDateTime(item.rejection.at ?? undefined)}{item.rejection.reason ? ` · ${item.rejection.reason}` : ''}</small></div>}
                  {item.release && <div className="petty-cash-approval-line"><small>Released by {item.release.released_by_name} · {item.release.payment_mode} · {item.release.payment_date}{item.release.reference ? ` · Ref ${item.release.reference}` : ''} · {item.release.transaction_code}{item.release.transaction_reversed_by_code ? ` (reversed by ${item.release.transaction_reversed_by_code})` : ''}</small>{item.release.remarks && <small>“{item.release.remarks}”</small>}</div>}
                </td>
                <td>
                  {mode === 'finance' && item.can_release
                    && <button type="button" className="finance-primary-button" onClick={() => openRelease(item)}><Plus size={14} /> Release Funds</button>}
                </td>
              </tr>
            ))}
            {!items.length && <tr><td colSpan={8} className="finance-empty-cell">{error ? 'Requests could not be loaded.' : !data ? 'Loading requests…' : status || search ? 'No matching requests.' : mode === 'admin' ? 'You have not raised any petty cash requests yet.' : 'No petty cash fund requests in this view.'}</td></tr>}
          </tbody>
        </table>
      </div>
      <PaginationBar page={page} pageCount={pageCount} total={data?.total ?? 0}
        rangeStart={items.length ? (page - 1) * PAGE_SIZE + 1 : 0} rangeEnd={(page - 1) * PAGE_SIZE + items.length}
        onPageChange={setPage} label="Petty cash requests" />

      {releaseFor && release && <PettyCashDialog
        title={`Release Funds · ${releaseFor.request_number}`}
        description={`${releaseFor.requested_by_name} requested ${formatInr(Number(releaseFor.amount))} for ${releaseFor.recipient_name} · ${releaseFor.branch_name}. Both management approvals are complete.`}
        submitLabel="Release Funds" busy={busy} error={releaseError} onSubmit={() => void submitRelease()}
        onClose={() => { setReleaseFor(null); setRelease(null) }}
      >
        <label className="finance-field"><span>Approved Release Amount (₹) *</span><input inputMode="decimal" pattern={AMOUNT_PATTERN} title="Must match the approved amount" value={release.amount} readOnly required /></label>
        <label className="finance-field"><span>Payment Date *</span><input type="date" max={indiaDateInput()} value={release.date} onChange={event => setRelease(current => current && { ...current, date: event.target.value })} required /></label>
        <label className="finance-field"><span>Payment Mode *</span><select value={release.mode} onChange={event => setRelease(current => current && { ...current, mode: event.target.value })}><option value="cash">Cash</option><option value="bank_transfer">Bank Transfer</option><option value="upi">UPI</option></select></label>
        <label className="finance-field"><span>Transaction Reference{release.mode === 'cash' ? '' : ' *'}</span><input value={release.reference} onChange={event => setRelease(current => current && { ...current, reference: event.target.value })} maxLength={120} required={release.mode !== 'cash'} placeholder={release.mode === 'cash' ? 'Voucher number, if any' : 'UTR / transaction ID'} /></label>
        <label className="finance-field full"><span>Remarks</span><textarea value={release.remarks} onChange={event => setRelease(current => current && { ...current, remarks: event.target.value })} maxLength={2000} /></label>
      </PettyCashDialog>}
    </>
  )
}
