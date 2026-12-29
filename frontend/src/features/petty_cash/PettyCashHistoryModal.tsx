import { X } from 'lucide-react'
import { type ReactNode, useEffect, useRef } from 'react'
import { createPortal } from 'react-dom'
import '../finance/pages/sales-revenue.css'
import './petty-cash.css'

/** Wide popup whose table scrolls on its own while the title, filters and paging stay in view. */
export function PettyCashHistoryModal({ title, description, onClose, children }: {
  title: string
  description: string
  onClose: () => void
  children: ReactNode
}) {
  const backdrop = useRef<HTMLDivElement>(null)
  const closeButton = useRef<HTMLButtonElement>(null)

  useEffect(() => {
    const opener = document.activeElement as HTMLElement | null
    const overflow = document.body.style.overflow
    document.body.style.overflow = 'hidden'
    closeButton.current?.focus()
    return () => {
      document.body.style.overflow = overflow
      opener?.focus()
    }
  }, [])

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      // A reversal dialog opened from this popup handles its own Escape first.
      const popups = document.querySelectorAll('.sr-modal-backdrop')
      if (event.key === 'Escape' && popups[popups.length - 1] === backdrop.current) onClose()
    }
    document.addEventListener('keydown', onKeyDown)
    return () => document.removeEventListener('keydown', onKeyDown)
  }, [onClose])

  return createPortal(
    <div className="sr-modal-backdrop" role="presentation" ref={backdrop} onMouseDown={event => { if (event.target === event.currentTarget) onClose() }}>
      <section className="sr-modal petty-cash-history-modal" role="dialog" aria-modal="true" aria-label={title}>
        <div className="sr-modal-header">
          <div><span>PETTY CASH</span><h3>{title}</h3><p>{description}</p></div>
          <button className="sr-modal-close" type="button" ref={closeButton} onClick={onClose} aria-label="Close"><X size={18} /></button>
        </div>
        {children}
      </section>
    </div>,
    document.body,
  )
}
