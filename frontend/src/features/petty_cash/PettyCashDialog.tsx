import { X } from 'lucide-react'
import { type FormEvent, type ReactNode, useEffect, useRef } from 'react'
import { createPortal } from 'react-dom'
import '../finance/pages/sales-revenue.css'

export function PettyCashDialog({ title, description, submitLabel, busy, error, onSubmit, onClose, children }: {
  title: string
  description: string
  submitLabel: string
  busy: boolean
  error: string
  onSubmit: () => void
  onClose: () => void
  children: ReactNode
}) {
  const backdrop = useRef<HTMLDivElement>(null)

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      // Popups can be stacked; Escape closes only the top one.
      const popups = document.querySelectorAll('.sr-modal-backdrop')
      if (event.key !== 'Escape' || popups[popups.length - 1] !== backdrop.current) return
      event.stopImmediatePropagation()
      if (!busy) onClose()
    }
    document.addEventListener('keydown', onKeyDown)
    return () => document.removeEventListener('keydown', onKeyDown)
  }, [busy, onClose])

  function submit(event: FormEvent) {
    event.preventDefault()
    if (!busy) onSubmit()
  }

  return createPortal(
    <div className="sr-modal-backdrop" role="presentation" ref={backdrop}>
      <section className="sr-modal sr-target-modal" role="dialog" aria-modal="true" aria-label={title}>
        <div className="sr-modal-header">
          <div><span>PETTY CASH</span><h3>{title}</h3><p>{description}</p></div>
          <button className="sr-modal-close" type="button" onClick={onClose} disabled={busy} aria-label="Close"><X size={18} /></button>
        </div>
        <form onSubmit={submit}>
          <div className="finance-form-grid">{children}</div>
          {error && <div className="finance-error" role="alert" style={{ marginTop: 14 }}>{error}</div>}
          <div className="sr-target-editor-footer">
            <button className="finance-secondary-button" type="button" onClick={onClose} disabled={busy}>Cancel</button>
            <button className="finance-primary-button" type="submit" disabled={busy}>{busy ? 'Saving...' : submitLabel}</button>
          </div>
        </form>
      </section>
    </div>,
    document.body,
  )
}
