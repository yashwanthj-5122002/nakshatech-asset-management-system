import assert from 'node:assert/strict'
import { paise, inr, previousMonths, indiaMonth, percentage, expenseBreakdown } from '../src/features/admin_analytics/analyticsMath.ts'

assert.equal(paise('5000.50'), 500050n)
assert.equal(paise('-12.3'), -1230n)
assert.equal(inr(375025n), '₹3,750.25')
assert.equal(inr(-1230n), '−₹12.30')
assert.equal(inr(123456789n), '₹12,34,567.89')
assert.throws(() => paise('2.123'))
assert.deepEqual(previousMonths('2027-01'), ['2026-08','2026-09','2026-10','2026-11','2026-12','2027-01'])
assert.equal(indiaMonth('2026-12-31T18:29:59Z'), '2026-12')
assert.equal(indiaMonth('2026-12-31T18:30:00Z'), '2027-01')
assert.equal(indiaMonth('2026-12-31T18:30:00'), '2027-01')
assert.equal(percentage(1500000n, 2500000n), 60)
assert.equal(percentage(0n, 0n), 0)
const breakdown = expenseBreakdown([
  { id: 1, kind: 'expense', category: 'Office supplies', amount: '1250.25' },
  { id: 2, kind: 'expense', category: 'Office supplies', amount: '249.75' },
  { id: 3, kind: 'expense', category: 'Travel', amount: '75.50' },
  { id: 4, kind: 'expense_reversal', category: null, amount: '500.50' },
])
assert.equal(breakdown.gross, 157550n)
assert.equal(breakdown.corrections, 50050n)
assert.equal(breakdown.net, 107500n)
assert.deepEqual(breakdown.categories, [{ label: 'Office supplies', amount: 150000n }, { label: 'Travel', amount: 7550n }])
assert.equal(expenseBreakdown([{ id: 1, kind: 'expense_reversal', category: null, amount: '10.50' }]).net, -1050n)
assert.deepEqual(expenseBreakdown([]), { gross: 0n, corrections: 0n, net: 0n, categories: [] })
assert.throws(() => expenseBreakdown([{ id: 2, kind: 'allocation', category: null, amount: '10' }]))
console.log('Admin analytics calculation checks passed.')
