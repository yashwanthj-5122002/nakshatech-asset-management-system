import { apiFetch } from '../../lib/api'
import { ticketProgressFromStatus, type TicketProgressState } from '../employee_portal/ticketProgress'
import type { SupportTicketSummary } from '../../types'
import type { PettyCashSummary, PettyCashTransaction, PettyCashTransactionPage, PettyCashRequest, PettyCashRequestPage, PettyCashRequestStatus } from '../petty_cash/pettyCash'
import { expenseBreakdown, indiaMonth, paise, previousMonths } from './analyticsMath'

interface Page<T> { total: number; page: number; page_size: number; items: T[] }
async function allPages<T extends { id: number }, P extends Page<T>>(path: string, signal: AbortSignal): Promise<{ first: P; items: T[] }> {
  const first = await apiFetch<P>(path + '&page=1&page_size=100', { signal })
  const items = [...first.items]
  if (!Number.isInteger(first.total) || first.total < 0 || first.page_size < 1) throw new Error('Invalid ERP pagination')
  const pages = Math.ceil(first.total / first.page_size)
  for (let page = 2; page <= pages; page++) {
    const response = await apiFetch<P>(path + '&page=' + page + '&page_size=100', { signal })
    if (response.total !== first.total || response.page !== page) throw new Error('Data changed while loading. Please refresh.')
    items.push(...response.items)
  }
  if (items.length !== first.total || new Set(items.map(item => item.id)).size !== items.length) throw new Error('Data changed while loading. Please refresh.')
  return { first, items }
}

const transactions = (section: 'allocations' | 'expenses', month?: string) =>
  '/petty-cash/transactions?section=' + section + (month ? '&month=' + encodeURIComponent(month) : '')

export async function loadBalance(signal: AbortSignal) {
  const data = await apiFetch<PettyCashSummary>('/petty-cash/summary', { signal })
  const amounts = [data.total_allocated, data.total_expenses, data.available_balance].map(paise)
  if (amounts[0] - amounts[1] !== amounts[2]) throw new Error('Petty cash totals do not reconcile. Please refresh.')
  return data
}

export async function loadCashPeriod(month: string, signal: AbortSignal) {
  const months = previousMonths(month)
  // The unfiltered register exposes the complete list of months. Fetch only
  // months with activity and use server-calculated period totals, not page sums.
  const [allocIndex, expenseIndex] = await Promise.all([
    apiFetch<PettyCashTransactionPage>(transactions('allocations') + '&page_size=1', { signal }),
    apiFetch<PettyCashTransactionPage>(transactions('expenses') + '&page_size=1', { signal }),
  ])
  const rows: { month: string; received: bigint; spent: bigint }[] = []
  let breakdown = expenseBreakdown([])
  for (const key of months) {
    const [alloc, exp] = await Promise.all([
      allocIndex.months.includes(key)
        ? apiFetch<PettyCashTransactionPage>(transactions('allocations', key) + '&page_size=1', { signal })
        : Promise.resolve(null),
      expenseIndex.months.includes(key)
        ? key === month
          ? allPages<PettyCashTransaction, PettyCashTransactionPage>(transactions('expenses', key), signal)
          : apiFetch<PettyCashTransactionPage>(transactions('expenses', key) + '&page_size=1', { signal }).then(first => ({ first, items: [] }))
        : Promise.resolve(null),
    ])
    rows.push({ month: key, received: alloc ? paise(alloc.period_total) : 0n, spent: exp ? paise(exp.first.period_total) : 0n })
    if (key === month && exp) {
      breakdown = expenseBreakdown(exp.items)
      if (breakdown.net !== paise(exp.first.period_total)) throw new Error('Expense totals changed while loading. Please refresh.')
    }
  }
  return { rows, breakdown }
}

export async function loadRequests(month: string, signal: AbortSignal) {
  const { items } = await allPages<PettyCashRequest, PettyCashRequestPage>('/petty-cash/requests?month=' + encodeURIComponent(month), signal)
  const values: Record<PettyCashRequestStatus, number> = { pending_approval: 0, partially_approved: 0, approved: 0, rejected: 0, released: 0 }
  for (const row of items) {
    if (!(row.status in values)) throw new Error('Unknown request status')
    values[row.status]++
  }
  return values
}

export async function loadTickets(month: string, email: string, signal: AbortSignal) {
  if (!email) throw new Error('Admin identity is not available')
  const rows = await apiFetch<SupportTicketSummary[]>('/tickets', { signal })
  const values: Record<TicketProgressState, number> = { not_started: 0, ongoing: 0, completed: 0 }
  for (const row of rows) {
    // The Admin API is already scoped to the requester. Keep an additional
    // client-side check to avoid mixing another user's rows in these charts.
    if (row.requester_email.toLowerCase() !== email.toLowerCase() || indiaMonth(row.created_at) !== month) continue
    values[ticketProgressFromStatus(row.status)]++
  }
  return { values, capped: rows.length >= 500 }
}
