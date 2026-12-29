import { Plus, RefreshCcw } from 'lucide-react'
import { useCallback, useEffect, useState } from 'react'
import { ApiError, apiFetch } from '../../lib/api'
import { indiaDateInput } from '../../lib/date'
import { formatInr } from '../finance/finance-utils'
import './petty-cash.css'
import { PettyCashDialog } from './PettyCashDialog'
import { PettyCashHistoryButtons } from './PettyCashHistoryButtons'
import { PettyCashSummaryCards } from './PettyCashSummaryCards'
import { AMOUNT_PATTERN, errorText, monthLabel, newRequestId, type PettyCashMonthlyStatus, type PettyCashRecipient, type PettyCashSummary } from './pettyCash'

function blankForm() {
  return { requestId: newRequestId(), recipientId: '', branchId: '', amount: '', date: indiaDateInput(), mode: 'cash', reference: '', remarks: '' }
}

/** Petty Cash Management tab inside Finance's Expense Claims & Approvals page. */
export function PettyCashManagement() {
  const [summary, setSummary] = useState<PettyCashSummary | null>(null)
  const [accountId, setAccountId] = useState('')
  const [revision, setRevision] = useState(0)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [recipients, setRecipients] = useState<PettyCashRecipient[]>([])
  const [form, setForm] = useState<ReturnType<typeof blankForm> | null>(null)
  const [formError, setFormError] = useState('')
  const [busy, setBusy] = useState(false)
  const [repeat, setRepeat] = useState<PettyCashMonthlyStatus | null>(null)
  const refresh = useCallback(() => setRevision(value => value + 1), [])

  useEffect(() => {
    let cancelled = false
    apiFetch<PettyCashSummary>('/petty-cash/summary')
      .then(result => { if (!cancelled) { setSummary(result); setError('') } })
      .catch(err => { if (!cancelled) setError(errorText(err, 'Could not load petty cash')) })
    return () => { cancelled = true }
  }, [revision])

  async function openForm() {
    setNotice('')
    setError('')
    setFormError('')
    try {
      setRecipients(await apiFetch<PettyCashRecipient[]>('/petty-cash/recipients'))
      setForm(blankForm())
    } catch (err) {
      setError(errorText(err, 'Could not load the authorized recipients'))
    }
  }

  function change(values: Partial<ReturnType<typeof blankForm>>) { setForm(current => current && { ...current, ...values }) }

  function selectRecipient(recipientId: string) {
    const branches = recipients.find(item => String(item.id) === recipientId)?.branches ?? []
    change({ recipientId, branchId: branches.length === 1 ? String(branches[0].id) : '' })
  }

  /** Record the allocation. `confirmed` is the month's existing total that the user agreed to add to. */
  async function submit(confirmed?: string) {
    if (!form || busy) return
    setBusy(true)
    setFormError('')
    const details = { request_id: form.requestId, recipient_id: Number(form.recipientId), branch_id: Number(form.branchId), allocation_date: form.date, amount: form.amount.trim() }
    const checkMonth = async () => {
      const query = new URLSearchParams(Object.entries(details).map(([key, value]) => [key, String(value)]))
      const status = await apiFetch<PettyCashMonthlyStatus>(`/petty-cash/allocations/monthly-status?${query}`)
      const needed = status.requires_confirmation && status.previous_allocated !== confirmed
      setRepeat(needed ? status : null)
      return needed
    }
    try {
      if (confirmed === undefined && await checkMonth()) return
      try {
        await apiFetch('/petty-cash/allocations', {
          method: 'POST',
          body: JSON.stringify({ ...details, payment_mode: form.mode, reference: form.reference, remarks: form.remarks, confirmed_month_allocated: confirmed }),
        })
      } catch (err) {
        // Someone else may have allocated meanwhile: show the new month total and ask again.
        if (err instanceof ApiError && err.status === 409 && await checkMonth()) return
        throw err
      }
      setNotice(`${formatInr(Number(form.amount))} allocated to ${recipient?.name}.`)
      setRepeat(null)
      setForm(null)
      refresh()
    } catch (err) {
      setRepeat(null)
      setFormError(errorText(err, 'Could not record the allocation'))
    } finally {
      setBusy(false)
    }
  }

  const recipient = recipients.find(item => String(item.id) === form?.recipientId)
  const branches = recipient?.branches ?? []
  const branchName = branches.find(item => String(item.id) === form?.branchId)?.name
  const account = summary?.accounts.find(item => String(item.id) === accountId)
  return (
    <>
      <div className="finance-toolbar">
        <label className="finance-field"><span>Petty cash account</span><select value={accountId} onChange={event => setAccountId(event.target.value)}><option value="">All Admins and branches</option>{summary?.accounts.map(item => <option key={item.id} value={item.id}>{item.recipient_name} · {item.branch_name} · {formatInr(Number(item.available_balance))} available</option>)}</select></label>
        <div className="finance-toolbar-actions">
          <button type="button" className="finance-secondary-button" onClick={refresh}><RefreshCcw size={16} /> Refresh</button>
          <button type="button" className="finance-primary-button" onClick={() => void openForm()}><Plus size={16} /> Allocate Funds</button>
        </div>
      </div>
      {error && <div className="finance-error" role="alert">{error}</div>}
      {notice && <div className="success-message" role="status">{notice}</div>}
      <PettyCashSummaryCards summary={summary && account ? { ...summary, ...account } : summary} allocatedLabel="Total Funds Allocated" />
      <PettyCashHistoryButtons
        account={account} allLabel="All Admins and branches" showAccount revision={revision} onChanged={refresh}
        emptyMessages={{ allocations: 'No funds have been allocated yet.', expenses: 'No petty cash expenses have been recorded yet.' }}
      />

      {form && <PettyCashDialog title="Allocate Funds" description="Record funds already handed over or transferred to an Admin." submitLabel="Allocate Funds" busy={busy} error={formError} onSubmit={() => void submit()} onClose={() => setForm(null)}>
        <label className="finance-field"><span>Recipient Admin *</span><select value={form.recipientId} onChange={event => selectRecipient(event.target.value)} required><option value="">Select an Admin</option>{recipients.map(item => <option key={item.id} value={item.id}>{item.name} ({item.email})</option>)}</select></label>
        <label className="finance-field"><span>Branch / Office *</span><select value={form.branchId} onChange={event => change({ branchId: event.target.value })} disabled={!form.recipientId} required><option value="">Select a branch</option>{branches.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}</select></label>
        <label className="finance-field"><span>Amount (₹) *</span><input inputMode="decimal" pattern={AMOUNT_PATTERN} title="Up to 2 decimal places" value={form.amount} onChange={event => change({ amount: event.target.value })} placeholder="0.00" required /></label>
        <label className="finance-field"><span>Allocation Date *</span><input type="date" max={indiaDateInput()} value={form.date} onChange={event => change({ date: event.target.value })} required /></label>
        <label className="finance-field"><span>Payment Mode *</span><select value={form.mode} onChange={event => change({ mode: event.target.value })}><option value="cash">Cash</option><option value="bank_transfer">Bank Transfer</option><option value="upi">UPI</option></select></label>
        <label className="finance-field"><span>Transaction Reference{form.mode === 'cash' ? '' : ' *'}</span><input value={form.reference} onChange={event => change({ reference: event.target.value })} maxLength={120} required={form.mode !== 'cash'} placeholder={form.mode === 'cash' ? 'Voucher number, if any' : 'UTR / transaction ID'} /></label>
        <label className="finance-field full"><span>Remarks</span><textarea value={form.remarks} onChange={event => change({ remarks: event.target.value })} maxLength={2000} /></label>
      </PettyCashDialog>}
      {repeat && <PettyCashDialog
        title="Funds Already Allocated"
        description={`${recipient?.name} (${branchName}) already has funds allocated for ${monthLabel(repeat.month)}. Nothing is recorded unless you continue.`}
        submitLabel="Continue Allocation" busy={busy} error="" onSubmit={() => void submit(repeat.previous_allocated)} onClose={() => setRepeat(null)}
      >
        <dl className="petty-cash-confirm full">
          <div><dt>Recipient</dt><dd>{recipient?.name} · {branchName}</dd></div>
          <div><dt>Allocation Month</dt><dd>{monthLabel(repeat.month)}</dd></div>
          <div><dt>Previous Net Allocated Amount</dt><dd>{formatInr(Number(repeat.previous_allocated))}</dd></div>
          <div><dt>Additional Amount</dt><dd>{formatInr(Number(repeat.proposed_amount))}</dd></div>
          <div><dt>Resulting Monthly Total</dt><dd>{formatInr(Number(repeat.resulting_total))}</dd></div>
        </dl>
      </PettyCashDialog>}
    </>
  )
}
