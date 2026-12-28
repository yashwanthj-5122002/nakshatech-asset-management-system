// Read-only drill-down for one analytics row (department, BD Executive or client).
// It only re-uses the rows and breakdown item already loaded by the dashboard: no extra requests.
import { X } from 'lucide-react'
import { useEffect, useId, useRef, type KeyboardEvent } from 'react'
import { createPortal } from 'react-dom'
import type { BusinessBreakdownRow, BusinessRecordRow } from '../../types'
import { formatInr } from './business-utils'

export type AnalyticsDimension = 'department' | 'bd_executive' | 'client'

// Same fallback keys the backend uses in _breakdown (service.py).
const UNASSIGNED_DEPARTMENT_KEY = 'unassigned'
const UNASSIGNED_BD_KEY = 'unassigned_bd'
const UNKNOWN_CLIENT_KEY = 'unknown'

export const DIMENSION_LABELS: Record<AnalyticsDimension, string> = {
  department: 'Department',
  bd_executive: 'BD Executive',
  client: 'Client',
}

export function breakdownKeyOf(row: BusinessRecordRow, dimension: AnalyticsDimension): string {
  if (dimension === 'department') return row.department_code || UNASSIGNED_DEPARTMENT_KEY
  if (dimension === 'bd_executive') return row.bd_executive_user_id != null ? String(row.bd_executive_user_id) : UNASSIGNED_BD_KEY
  return row.client_id != null ? String(row.client_id) : UNKNOWN_CLIENT_KEY
}

const isInr = (row: BusinessRecordRow) => (row.currency || 'INR').trim().toUpperCase() === 'INR'

/** Backend _counted_rows: INR rows with a non-zero total, released or pending amount. */
const isCounted = (row: BusinessRecordRow) => isInr(row) && Boolean(row.amount_total || row.amount_released || row.amount_pending)

/** Projects behind one analytics row, using the backend's counting and key rules. */
export function projectsForBreakdown(rows: BusinessRecordRow[], dimension: AnalyticsDimension, key: string): BusinessRecordRow[] {
  return rows.filter((row) => isCounted(row) && breakdownKeyOf(row, dimension) === key)
}

/** Backend _totals: write-offs exist only in live INR billing figures; snapshots keep what Finance entered. */
export function badDebtFor(rows: BusinessRecordRow[], dimension: AnalyticsDimension, key: string): number {
  return rows
    .filter((row) => isInr(row) && row.figure_source === 'live' && breakdownKeyOf(row, dimension) === key)
    .reduce((sum, row) => sum + (row.billing.written_off ?? 0), 0)
}

const FOCUSABLE = 'button:not(:disabled), select:not(:disabled), input:not(:disabled), textarea:not(:disabled), a[href]'

interface Props {
  dimension: AnalyticsDimension
  item: BusinessBreakdownRow
  monthLabel: string
  rows: BusinessRecordRow[]
  onClose: () => void
}

export function BusinessAnalyticsModal({ dimension, item, monthLabel, rows, onClose }: Props) {
  const headingId = useId()
  const dialogRef = useRef<HTMLElement>(null)
  const closeRef = useRef(onClose)
  closeRef.current = onClose

  const projects = projectsForBreakdown(rows, dimension, item.key)
  const badDebt = badDebtFor(rows, dimension, item.key)
  const hasSnapshots = projects.some((row) => row.figure_source !== 'live')

  // Same focus handling as DepartmentChangeDialog, plus the dashboard scroll position is put back on close.
  useEffect(() => {
    const previousFocus = document.activeElement instanceof HTMLElement ? document.activeElement : null
    const scrolled: Array<{ element: HTMLElement; top: number; left: number }> = []
    for (let node: HTMLElement | null = previousFocus; node; node = node.parentElement) {
      if (node.scrollTop || node.scrollLeft) scrolled.push({ element: node, top: node.scrollTop, left: node.scrollLeft })
    }
    const windowX = window.scrollX
    const windowY = window.scrollY
    const previousOverflow = document.body.style.overflow
    document.body.style.overflow = 'hidden'
    const frame = window.requestAnimationFrame(() => {
      dialogRef.current?.querySelector<HTMLElement>('button:not(:disabled)')?.focus()
    })
    function onKey(event: globalThis.KeyboardEvent) {
      if (event.key !== 'Escape') return
      event.preventDefault()
      closeRef.current()
    }
    document.addEventListener('keydown', onKey)
    return () => {
      window.cancelAnimationFrame(frame)
      document.removeEventListener('keydown', onKey)
      document.body.style.overflow = previousOverflow
      previousFocus?.focus({ preventScroll: true })
      window.scrollTo(windowX, windowY)
      for (const { element, top, left } of scrolled) {
        element.scrollTop = top
        element.scrollLeft = left
      }
    }
  }, [])

  function trapTab(event: KeyboardEvent<HTMLElement>) {
    if (event.key !== 'Tab') return
    const elements = Array.from(dialogRef.current?.querySelectorAll<HTMLElement>(FOCUSABLE) ?? [])
      .filter((element) => element.getClientRects().length > 0)
    if (!elements.length) { event.preventDefault(); return }
    const first = elements[0]
    const last = elements[elements.length - 1]
    const inside = dialogRef.current?.contains(document.activeElement)
    if (event.shiftKey && (document.activeElement === first || !inside)) {
      event.preventDefault(); last.focus()
    } else if (!event.shiftKey && (document.activeElement === last || !inside)) {
      event.preventDefault(); first.focus()
    }
  }

  return createPortal(
    <div
      className="business-analytics-backdrop"
      role="presentation"
      onMouseDown={(event) => { if (event.target === event.currentTarget) onClose() }}
    >
      <section
        ref={dialogRef}
        className="business-analytics-modal"
        role="dialog"
        aria-modal="true"
        aria-labelledby={headingId}
        onKeyDown={trapTab}
      >
        <header className="business-analytics-header">
          <div>
            <span className="business-analytics-kicker">{DIMENSION_LABELS[dimension].toUpperCase()} · {monthLabel}</span>
            <h2 id={headingId}>{item.label}</h2>
          </div>
          <button type="button" className="business-analytics-x" aria-label="Close" onClick={onClose}><X size={17} /></button>
        </header>

        <dl className="business-analytics-kpis">
          <div><dt>Total Business</dt><dd>{formatInr(item.total)}</dd></div>
          <div><dt>Released</dt><dd>{formatInr(item.released)}</dd></div>
          <div><dt>Pending</dt><dd>{formatInr(item.pending)}</dd></div>
          <div><dt>Bad Debt</dt><dd>{formatInr(badDebt)}</dd></div>
          <div><dt>Projects</dt><dd>{item.project_count}</dd></div>
        </dl>

        <div className="business-analytics-scroll">
          {projects.length === 0
            ? <p className="business-analytics-empty">No projects with business activity for {item.label} in {monthLabel}.</p>
            : (
              <table className="finance-table business-analytics-table">
                <thead>
                  <tr>
                    <th>Project</th><th>Client</th><th>Department</th><th>BD Executive</th>
                    <th>Total Business</th><th>Released</th><th>Pending</th><th>Bad Debt</th>
                  </tr>
                </thead>
                <tbody>
                  {projects.map((row) => (
                    <tr key={row.project_id}>
                      <td><strong>{row.project_code}</strong><br /><small>{row.project_name}</small></td>
                      <td>{row.client_name || 'Unknown client'}</td>
                      <td>{row.department_label}</td>
                      <td>{row.bd_executive_name || 'Unassigned BD'}</td>
                      <td>{formatInr(row.amount_total)}</td>
                      <td>{formatInr(row.amount_released)}</td>
                      <td>{formatInr(row.amount_pending)}</td>
                      <td>{row.figure_source === 'live' ? formatInr(row.billing.written_off ?? 0) : '—'}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
        </div>

        <footer className="business-analytics-footer">
          <small>
            {hasSnapshots && 'Saved and verified snapshots keep the amounts Finance entered and carry no write-off figure (shown as —). '}
            Bad Debt is the approved write-off on live billing figures.
          </small>
          <button type="button" className="finance-secondary-button" onClick={onClose}>Close</button>
        </footer>
      </section>
    </div>,
    document.body,
  )
}
