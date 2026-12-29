import { useEffect, useState } from 'react'
import { apiFetch } from '../lib/api'
import type { ExpenseClaim } from '../types'

const refreshEvent = 'naksha:expense-claims-pending-changed'
export function refreshExpenseClaimPending() {
  window.dispatchEvent(new Event(refreshEvent))
}

/** Claims waiting for Admin verification. Rendered only in the Admin sidebar. */
export function ExpenseClaimPendingBadge() {
  const [count, setCount] = useState(0)
  useEffect(() => {
    let disposed = false
    let sequence = 0
    const refresh = () => {
      const request = ++sequence
      void apiFetch<ExpenseClaim[]>('/finance/claims?status=submitted')
        .then(claims => { if (!disposed && request === sequence) setCount(claims.length) })
        .catch(() => undefined)
    }
    refresh()
    const timer = window.setInterval(refresh, 30_000)
    window.addEventListener(refreshEvent, refresh)
    window.addEventListener('focus', refresh)
    return () => {
      disposed = true
      window.clearInterval(timer)
      window.removeEventListener(refreshEvent, refresh)
      window.removeEventListener('focus', refresh)
    }
  }, [])
  if (count === 0) return null
  const label = `${count} expense claim(s) pending verification`
  return <span className="expense-claim-pending-badge" aria-label={label} title={label} style={{ display: 'inline-flex', alignItems: 'center', justifyContent: 'center', background: '#dc2626', color: '#fff', borderRadius: 999, minWidth: 20, height: 20, padding: '0 5px', fontSize: 11, fontWeight: 700, flexShrink: 0, marginLeft: 'auto' }}>{count}</span>
}
