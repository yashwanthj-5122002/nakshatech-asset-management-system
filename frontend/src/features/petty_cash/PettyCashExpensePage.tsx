import { Send, UploadCloud } from 'lucide-react'
import { type FormEvent, useEffect, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { DashboardHeader } from '../../components/DashboardHeader'
import { apiFetch } from '../../lib/api'
import { indiaDateInput } from '../../lib/date'
import { formatInr } from '../finance/finance-utils'
import '../finance/finance-expenses.css'
import { AMOUNT_PATTERN, errorText, newRequestId, type PettyCashSummary, type PettyCashTransaction } from './pettyCash'

export function PettyCashExpensePage() {
  const navigate = useNavigate()
  const [summary, setSummary] = useState<PettyCashSummary | null>(null)
  const [requestId] = useState(newRequestId)
  const [form, setForm] = useState({ accountId: '', title: '', category: '', date: indiaDateInput(), amount: '', description: '' })
  const [files, setFiles] = useState<File[]>([])
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    apiFetch<PettyCashSummary>('/petty-cash/summary').then(result => {
      setSummary(result)
      if (result.accounts.length === 1) setForm(current => ({ ...current, accountId: String(result.accounts[0].id) }))
    }).catch(err => setError(errorText(err, 'Could not load your petty cash')))
  }, [])

  function change(values: Partial<typeof form>) { setForm(current => ({ ...current, ...values })) }

  async function submit(event: FormEvent) {
    event.preventDefault()
    if (busy) return
    if (files.length > 5) { setError('Attach up to 5 bills.'); return }
    setBusy(true)
    setError('')
    const body = new FormData()
    body.set('request_id', requestId)
    body.set('account_id', form.accountId)
    body.set('title', form.title)
    body.set('category', form.category)
    body.set('expense_date', form.date)
    body.set('amount', form.amount.trim())
    body.set('description', form.description)
    files.forEach(file => body.append('files', file))
    try {
      const saved = await apiFetch<PettyCashTransaction>('/petty-cash/expenses', { method: 'POST', body })
      navigate('/admin/petty-cash', { replace: true, state: { notice: `${saved.code} recorded for ${formatInr(Number(saved.amount))}.` } })
    } catch (err) {
      setError(errorText(err, 'Could not record the expense'))
      setBusy(false)
    }
  }

  const account = summary?.accounts.find(item => String(item.id) === form.accountId)
  const noFunds = summary?.accounts.length === 0
  return (
    <div className="finance-page">
      <DashboardHeader eyebrow="ADMIN · PETTY CASH" title="Record Petty Cash Expense" description="The amount is deducted from your balance immediately and Finance can see the expense and its bill." />
      {noFunds ? <div className="finance-empty-state">Finance has not allocated any petty cash to you yet, so there is nothing to spend from. <Link to="/admin/my-dashboard">Back to My Dashboard</Link></div> : (
        <form className="finance-form-card" onSubmit={submit}>
          <section className="finance-form-section">
            <div className="finance-form-grid">
              <label className="finance-field"><span>Petty Cash Account *</span><select value={form.accountId} onChange={event => change({ accountId: event.target.value })} required><option value="">Select a branch</option>{summary?.accounts.map(item => <option key={item.id} value={item.id}>{item.branch_name}</option>)}</select></label>
              <label className="finance-field"><span>Expense Title *</span><input value={form.title} onChange={event => change({ title: event.target.value })} maxLength={160} placeholder="Example: Printer paper" required /></label>
              <label className="finance-field"><span>Expense Category *</span><select value={form.category} onChange={event => change({ category: event.target.value })} required><option value="">Select a category</option>{summary?.categories.map(item => <option key={item.value} value={item.value}>{item.label}</option>)}</select></label>
              <label className="finance-field"><span>Expense Date *</span><input type="date" max={indiaDateInput()} value={form.date} onChange={event => change({ date: event.target.value })} required /></label>
              <label className="finance-field"><span>Amount (₹) *</span><input inputMode="decimal" pattern={AMOUNT_PATTERN} title="Up to 2 decimal places" value={form.amount} onChange={event => change({ amount: event.target.value })} placeholder="0.00" required /></label>
              <label className="finance-field full"><span>Description *</span><textarea value={form.description} onChange={event => change({ description: event.target.value })} maxLength={2000} placeholder="What was bought and why" required /></label>
            </div>
            <div className="finance-upload-zone"><UploadCloud size={22} /><label><span>Bill or receipt *</span><input type="file" multiple accept="application/pdf,image/jpeg,image/png,image/webp" onChange={event => setFiles(Array.from(event.target.files || []))} required /></label><p>PDF, JPG, PNG or WebP · up to 5 files · 15 MB per file.</p></div>
            {account && <div className="finance-total-strip"><span>Available Balance</span><strong>{formatInr(Number(account.available_balance))}</strong></div>}
          </section>
          {error && <div className="finance-error" role="alert">{error}</div>}
          <div className="finance-toolbar"><Link className="finance-secondary-button" to="/admin/my-dashboard">Cancel</Link><button className="finance-primary-button" type="submit" disabled={busy || !summary}><Send size={16} /> {busy ? 'Saving...' : 'Record Expense'}</button></div>
        </form>
      )}
      {noFunds && error && <div className="finance-error" role="alert">{error}</div>}
    </div>
  )
}
