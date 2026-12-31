/** Read-only chart calculations. All currency arithmetic is integer paise. */
export type Money = bigint

export function paise(value: string): Money {
  const m = /^(-?)(\d+)(?:\.(\d{1,2}))?$/.exec(value)
  if (!m) throw new Error('Invalid amount received from ERP')
  const amount = BigInt(m[2]) * 100n + BigInt((m[3] ?? '').padEnd(2, '0') || '0')
  return m[1] ? -amount : amount
}

export function inr(value: Money): string {
  const abs = value < 0n ? -value : value
  return `${value < 0n ? '−' : ''}₹${(abs / 100n).toLocaleString('en-IN')}.${String(abs % 100n).padStart(2, '0')}`
}

export const magnitude = (value: Money) => value < 0n ? -value : value

export function percentage(value: Money, total: Money): number {
  return total > 0n ? Number(value * 10000n / total) / 100 : 0
}

/** YYYY-MM in India, independent of the browser's timezone. Naive server time is UTC. */
export function indiaMonth(value: Date | string = new Date()): string {
  const date = typeof value === 'string'
    ? new Date(/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}/.test(value) && !/[zZ]|[+-]\d{2}:?\d{2}$/.test(value) ? value + 'Z' : value)
    : value
  if (!Number.isFinite(date.getTime())) throw new Error('Invalid ERP timestamp')
  const parts = new Intl.DateTimeFormat('en-GB', { year: 'numeric', month: '2-digit', timeZone: 'Asia/Kolkata' }).formatToParts(date)
  return parts.find(p => p.type === 'year')!.value.padStart(4, '0') + '-' + parts.find(p => p.type === 'month')!.value
}

export function previousMonths(end: string, count = 6): string[] {
  if (!/^[1-9]\d{3}-(0[1-9]|1[0-2])$/.test(end)) throw new Error('Choose a valid month')
  const [year, month] = end.split('-').map(Number)
  return Array.from({ length: count }, (_, idx) =>
    new Date(Date.UTC(year, month - count + idx, 1)).toISOString().slice(0, 7))
}

export function monthName(value: string, long = false): string {
  return new Intl.DateTimeFormat('en-IN', { month: long ? 'long' : 'short', year: long ? 'numeric' : '2-digit', timeZone: 'UTC' })
    .format(new Date(value + '-01T00:00:00Z'))
}

export interface ExpenseRow { id: number; kind: string; category: string | null; amount: string }
export function expenseBreakdown(rows: ExpenseRow[]) {
  const categories = new Map<string, Money>()
  let gross = 0n
  let corrections = 0n
  for (const row of rows) {
    const amount = paise(row.amount)
    if (amount < 0n) throw new Error('Negative source amount')
    if (row.kind === 'expense_reversal') corrections += amount
    else if (row.kind === 'expense') {
      const category = row.category || 'Uncategorized'
      categories.set(category, (categories.get(category) ?? 0n) + amount)
      gross += amount
    } else throw new Error('Unexpected expense transaction type')
  }
  return { gross, corrections, net: gross - corrections, categories: [...categories].map(([label, amount]) => ({ label, amount })).sort((a, b) => a.amount === b.amount ? a.label.localeCompare(b.label) : a.amount > b.amount ? -1 : 1) }
}
