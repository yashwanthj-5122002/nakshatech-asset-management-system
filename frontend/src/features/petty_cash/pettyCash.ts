import { apiBlob } from '../../lib/api'

/** Amounts are exact decimal strings calculated by the backend; the UI only formats them. */
export interface PettyCashAccount {
  id: number
  recipient_id: number
  recipient_name: string
  branch_id: number
  branch_name: string
  total_allocated: string
  total_expenses: string
  available_balance: string
}

export interface PettyCashSummary {
  total_allocated: string
  total_expenses: string
  available_balance: string
  accounts: PettyCashAccount[]
  categories: { value: string; label: string }[]
}

export interface PettyCashRecipient {
  id: number
  name: string
  email: string
  branches: { id: number; name: string }[]
}

export interface PettyCashMonthlyStatus {
  month: string
  previous_allocated: string
  proposed_amount: string
  resulting_total: string
  requires_confirmation: boolean
}

export interface PettyCashBill { id: number; filename: string; mime_type: string; file_size: number }

export interface PettyCashTransaction {
  id: number
  code: string
  kind: 'allocation' | 'allocation_reversal' | 'expense' | 'expense_reversal'
  amount: string
  balance_after: string
  transaction_date: string
  created_at: string
  account_id: number
  recipient_name: string
  branch_name: string
  created_by_name: string
  payment_mode: string | null
  reference: string | null
  title: string | null
  category: string | null
  notes: string | null
  reverses_code: string | null
  reversed_by_code: string | null
  can_reverse: boolean
  bills: PettyCashBill[]
}

export type PettyCashSection = 'allocations' | 'expenses'

export interface PettyCashTransactionPage {
  total: number
  page: number
  page_size: number
  /** Every month (YYYY-MM) that has a transaction, newest first. */
  months: string[]
  /** Total for the selected month or date, less reversals. Search does not change it. */
  period_total: string
  items: PettyCashTransaction[]
}

export const AMOUNT_PATTERN = '[0-9]{1,10}(\\.[0-9]{1,2})?'

export function monthLabel(value: string): string {
  return new Date(`${value}-01T00:00:00`).toLocaleDateString('en-IN', { month: 'long', year: 'numeric' })
}

export function errorText(error: unknown, fallback: string): string {
  return error instanceof Error ? error.message : fallback
}

/** Identifies one form submission, so retries are recorded once. Works on plain HTTP, unlike crypto.randomUUID. */
export function newRequestId(): string {
  const bytes = crypto.getRandomValues(new Uint8Array(16))
  bytes[6] = (bytes[6] & 0x0f) | 0x40
  bytes[8] = (bytes[8] & 0x3f) | 0x80
  const hex = Array.from(bytes, byte => byte.toString(16).padStart(2, '0')).join('')
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`
}

export async function openBill(bill: PettyCashBill): Promise<void> {
  const url = URL.createObjectURL(await apiBlob(`/petty-cash/bills/${bill.id}/content`))
  if (!window.open(url, '_blank')) {
    const anchor = document.createElement('a')
    anchor.href = url
    anchor.download = bill.filename
    anchor.click()
  }
  window.setTimeout(() => URL.revokeObjectURL(url), 60_000)
}

/** Funding requests: Admin asks, Vinod and Chethan approve, Finance releases. */
export type PettyCashRequestStatus = 'pending_approval' | 'partially_approved' | 'approved' | 'rejected' | 'released'

export interface PettyCashRequestApproval {
  approver_key: 'vinod' | 'chethan'
  approver_name: string
  approver_email: string
  decision: 'approved' | 'rejected' | null
  decided_at: string | null
  remarks: string | null
}

export interface PettyCashRequest {
  id: number
  request_number: string
  requested_by_name: string
  requested_by_id: number
  recipient_name: string
  recipient_id: number
  branch_name: string
  branch_id: number
  amount: string
  purpose: string
  remarks: string | null
  request_date: string
  created_at: string
  status: PettyCashRequestStatus
  approvals: PettyCashRequestApproval[]
  rejection: { by_name: string | null; at: string | null; reason: string | null } | null
  release: {
    amount: string
    payment_mode: string | null
    payment_date: string | null
    reference: string | null
    remarks: string | null
    released_by_name: string | null
    released_at: string | null
    transaction_code: string | null
    transaction_reversed_by_code: string | null
  } | null
  attachment: { id: number; filename: string; mime_type: string; file_size: number } | null
  can_approve: boolean
  can_release: boolean
}

export interface PettyCashRequestPage {
  total: number
  page: number
  page_size: number
  items: PettyCashRequest[]
}

export const REQUEST_STATUS_LABELS: Record<PettyCashRequestStatus, string> = {
  pending_approval: 'Pending Approval',
  partially_approved: 'Partially Approved',
  approved: 'Fully Approved',
  rejected: 'Rejected',
  released: 'Released',
}

export function requestStatusTone(status: PettyCashRequestStatus): string {
  return status === 'released' ? 'success' : status === 'approved' ? 'success'
    : status === 'rejected' ? 'danger' : status === 'partially_approved' ? 'warning' : 'pending'
}

export async function openAttachment(attachment: { id: number; filename: string }): Promise<void> {
  const url = URL.createObjectURL(await apiBlob(`/petty-cash/requests/attachments/${attachment.id}/content`))
  if (!window.open(url, '_blank')) {
    const anchor = document.createElement('a')
    anchor.href = url
    anchor.download = attachment.filename
    anchor.click()
  }
  window.setTimeout(() => URL.revokeObjectURL(url), 60_000)
}
