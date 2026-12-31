import { useState } from 'react'
import { indiaDateInput } from '../../lib/date'
import { apiFetch } from '../../lib/api'
import { PettyCashDialog } from './PettyCashDialog'
import {
  AMOUNT_PATTERN, errorText, newRequestId,
  type PettyCashRecipient, type PettyCashRequest,
} from './pettyCash'

/** "Request Petty Cash" dialog: Admin asks for funds; nothing is credited until Finance releases. */
export function PettyCashRequestDialog({ recipients, defaultRecipientId, defaultBranchId, onClose, onSubmitted }: {
  recipients: PettyCashRecipient[]
  defaultRecipientId?: number
  defaultBranchId?: number
  onClose: () => void
  onSubmitted: (created: PettyCashRequest) => void
}) {
  const [form, setForm] = useState(() => {
    const recipient = recipients.find(item => item.id === defaultRecipientId)
    const branch = recipient?.branches.find(item => item.id === defaultBranchId)
      ?? (recipient?.branches.length === 1 ? recipient?.branches[0] : undefined)
    return {
      submissionKey: newRequestId(),
      recipientId: recipient ? String(recipient.id) : '',
      branchId: branch ? String(branch.id) : '',
      amount: '',
      purpose: '',
      remarks: '',
      date: indiaDateInput(),
    }
  })
  const [file, setFile] = useState<File | null>(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  function change(values: Partial<typeof form>) { setForm(current => ({ ...current, ...values })) }

  function selectRecipient(recipientId: string) {
    const branches = recipients.find(item => String(item.id) === recipientId)?.branches ?? []
    change({ recipientId, branchId: branches.length === 1 ? String(branches[0].id) : '' })
  }

  async function submit() {
    if (busy) return
    setBusy(true)
    setError('')
    try {
      const body = new FormData()
      body.set('submission_key', form.submissionKey)
      body.set('recipient_id', form.recipientId)
      body.set('branch_id', form.branchId)
      body.set('amount', form.amount.trim())
      body.set('purpose', form.purpose.trim())
      body.set('remarks', form.remarks.trim())
      body.set('request_date', form.date)
      if (file) body.set('file', file)
      const created = await apiFetch<PettyCashRequest>('/petty-cash/requests', { method: 'POST', body })
      onSubmitted(created)
    } catch (err) {
      setError(errorText(err, 'Could not submit the request'))
    } finally {
      setBusy(false)
    }
  }

  const branches = recipients.find(item => String(item.id) === form.recipientId)?.branches ?? []
  return (
    <PettyCashDialog
      title="Request Petty Cash"
      description="Both Vinod Kumar CS and Chethan Kumar KG must approve before Finance can release the funds."
      submitLabel="Submit Request" busy={busy} error={error} onSubmit={() => void submit()} onClose={onClose}
    >
      <label className="finance-field"><span>Recipient Admin *</span><select value={form.recipientId} onChange={event => selectRecipient(event.target.value)} required><option value="">Select an Admin</option>{recipients.map(item => <option key={item.id} value={item.id}>{item.name} ({item.email})</option>)}</select></label>
      <label className="finance-field"><span>Branch / Office *</span><select value={form.branchId} onChange={event => change({ branchId: event.target.value })} disabled={!form.recipientId} required><option value="">Select a branch</option>{branches.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}</select></label>
      <label className="finance-field"><span>Amount (₹) *</span><input inputMode="decimal" pattern={AMOUNT_PATTERN} title="Up to 2 decimal places" value={form.amount} onChange={event => change({ amount: event.target.value })} placeholder="0.00" required /></label>
      <label className="finance-field"><span>Request Date *</span><input type="date" max={indiaDateInput()} value={form.date} onChange={event => change({ date: event.target.value })} required /></label>
      <label className="finance-field full"><span>Purpose *</span><input value={form.purpose} onChange={event => change({ purpose: event.target.value })} minLength={5} maxLength={500} placeholder="Why these funds are needed" required /></label>
      <label className="finance-field full"><span>Remarks</span><textarea value={form.remarks} onChange={event => change({ remarks: event.target.value })} maxLength={2000} /></label>
      <label className="finance-field full"><span>Supporting Attachment</span><input type="file" accept="application/pdf,image/jpeg,image/png,image/webp" onChange={event => setFile(event.target.files?.[0] ?? null)} /><small>Optional · PDF, JPG, PNG or WebP · up to 15 MB.</small></label>
    </PettyCashDialog>
  )
}
