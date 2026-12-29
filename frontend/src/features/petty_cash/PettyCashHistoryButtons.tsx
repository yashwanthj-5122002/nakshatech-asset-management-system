import { History, ReceiptIndianRupee } from 'lucide-react'
import { useState } from 'react'
import './petty-cash.css'
import { PettyCashHistory } from './PettyCashHistory'
import type { PettyCashAccount, PettyCashSection } from './pettyCash'

const TITLES: Record<PettyCashSection, string> = { allocations: 'Fund Allocation History', expenses: 'Petty Cash Expense Register' }

/** The two history buttons shared by Finance and Admin. `account` limits both popups to one account. */
export function PettyCashHistoryButtons({ account, allLabel, emptyMessages, showAccount, revision, onChanged }: {
  account?: PettyCashAccount
  allLabel: string
  emptyMessages: Record<PettyCashSection, string>
  showAccount: boolean
  revision: number
  onChanged: () => void
}) {
  const [open, setOpen] = useState<PettyCashSection | null>(null)
  const accountLabel = account && (showAccount ? `${account.recipient_name} · ${account.branch_name}` : account.branch_name)
  return (
    <>
      <div className="petty-cash-history-buttons">
        <button type="button" className="finance-secondary-button" aria-haspopup="dialog" onClick={() => setOpen('allocations')}><History size={18} /> {TITLES.allocations}</button>
        <button type="button" className="finance-secondary-button" aria-haspopup="dialog" onClick={() => setOpen('expenses')}><ReceiptIndianRupee size={18} /> {TITLES.expenses}</button>
      </div>
      {open && <PettyCashHistory
        key={open} section={open} title={TITLES[open]} description={accountLabel ?? allLabel} emptyMessage={emptyMessages[open]}
        accountId={account ? String(account.id) : ''} showAccount={showAccount} revision={revision} onChanged={onChanged} onClose={() => setOpen(null)}
      />}
    </>
  )
}
