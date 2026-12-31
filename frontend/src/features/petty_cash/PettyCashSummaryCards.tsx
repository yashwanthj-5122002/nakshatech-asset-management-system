import { ReceiptIndianRupee, TrendingUp, Wallet } from 'lucide-react'
import { StatCard } from '../../components/StatCard'
import { formatInr } from '../finance/finance-utils'
import type { PettyCashSummary } from './pettyCash'

export function PettyCashSummaryCards({ summary, allocatedLabel }: { summary: PettyCashSummary | null; allocatedLabel: string }) {
  const show = (value?: string) => value === undefined ? '—' : formatInr(Number(value))
  return (
    <section className="stats-grid" style={{ gridTemplateColumns: 'repeat(auto-fit, minmax(210px, 1fr))' }}>
      <StatCard icon={TrendingUp} label={allocatedLabel} value={show(summary?.total_allocated)} />
      <StatCard icon={ReceiptIndianRupee} label="Total Expenses" value={show(summary?.total_expenses)} tone="orange" />
      <StatCard icon={Wallet} label="Available Balance" value={show(summary?.available_balance)} tone="green" />
    </section>
  )
}
