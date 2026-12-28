import type { AdvanceCollectionInvoice } from './advancePaymentApi'

/**
 * Preview the remaining eligible invoice balance in INR (an estimate for
 * foreign-currency invoices). The API remains authoritative for FX rounding,
 * concurrent receipts and financial closure.
 */
export function previewAdvanceSettlement(
  invoice: Pick<AdvanceCollectionInvoice, 'currency' | 'max_advance_inr'> | null | undefined,
  amountText: string,
  availableInr: number | null | undefined,
) {
  if (!invoice || invoice.max_advance_inr == null || availableInr == null ||
      !/^\d+(\.\d{1,2})?$/.test(amountText)) return null

  const cap = Math.round(Number(invoice.max_advance_inr) * 100)
  const available = Math.round(Number(availableInr) * 100)
  const amount = Math.round(Number(amountText) * 100)
  if (![cap, available, amount].every(Number.isSafeInteger) ||
      amount <= 0 || amount > cap || amount > available) return null

  return {
    resultingBalanceInr: (cap - amount) / 100,
    remainingAdvanceInr: (available - amount) / 100,
    isEstimate: invoice.currency.toUpperCase() !== 'INR',
  }
}
