import { useEffect, useState, type ReactNode } from 'react'
import { RefreshCcw, Wallet, Receipt, Banknote } from 'lucide-react'
import { Link } from 'react-router-dom'
import { type PettyCashSummary, REQUEST_STATUS_LABELS, type PettyCashRequestStatus } from '../petty_cash/pettyCash'
import { loadBalance, loadCashPeriod, loadRequests, loadTickets } from './analyticsData'
import { expenseBreakdown, indiaMonth, inr, magnitude, monthName, paise, percentage } from './analyticsMath'
import './admin-analytics.css'

type Load<T> = { status: 'loading' } | { status: 'ready'; data: T } | { status: 'failed' }
type CashPeriod = Awaited<ReturnType<typeof loadCashPeriod>>
type RequestCounts = Awaited<ReturnType<typeof loadRequests>>
type TicketCounts = Awaited<ReturnType<typeof loadTickets>>
type Slice = { label: string; value: bigint; color: string }

const COLORS = ['#087f91', '#1d4f78', '#c08a36', '#6c65b5', '#ca6568', '#569b76', '#6382a4', '#a77b55']
const currency = (value: bigint) => inr(value)
const count = (value: bigint) => value.toLocaleString('en-IN')

function WithData<T>({ state, children }: { state: Load<T>; children: (value: T) => ReactNode }) {
  if (state.status === 'loading') return <div className="aa-placeholder" role="status">Loading analytics…</div>
  if (state.status === 'failed') return <div className="aa-placeholder aa-error" role="alert">Could not load these figures. Use Refresh analytics to try again.</div>
  return <>{children(state.data)}</>
}

function ChartPanel({ title, subtitle, action, children, wide = false }: { title: string; subtitle: string; action?: ReactNode; children: ReactNode; wide?: boolean }) {
  return <section className={'aa-panel' + (wide ? ' aa-wide' : '')} aria-label={title}>
    <div className="aa-panel-head">
      <div><h3>{title}</h3><p>{subtitle}</p></div>
      {action}
    </div>
    {children}
  </section>
}

function Donut({ slices, format, center, centerLabel, empty }: { slices: Slice[]; format: (value: bigint) => string; center: string; centerLabel: string; empty: string }) {
  if (slices.some(slice => slice.value < 0n)) return <div className="aa-placeholder">A proportional chart is not applicable to negative values.</div>
  const total = slices.reduce((sum, slice) => sum + slice.value, 0n)
  if (total === 0n) return <div className="aa-placeholder">{empty}</div>
  let start = 0
  const positive = slices.filter(slice => slice.value > 0n)
  const stops = positive.map((slice, i) => {
    const end = i === positive.length - 1 ? 100 : start + percentage(slice.value, total)
    const stop = `${slice.color} ${start}% ${end}%`
    start = end
    return stop
  }).join(', ')
  return <div className="aa-donut-layout">
    <div className="aa-donut" style={{ background: `conic-gradient(${stops})` }} aria-hidden="true">
      <div className="aa-donut-center"><strong>{center}</strong><span>{centerLabel}</span></div>
    </div>
    <ul className="aa-legend" aria-label="Chart values">
      {slices.map(slice => <li key={slice.label}>
        <span className="aa-swatch" style={{ background: slice.color }} />
        <span className="aa-legend-name">{slice.label}</span>
        <strong title={`${format(slice.value)} · ${percentage(slice.value, total).toFixed(1)}%`}>{format(slice.value)}</strong>
        <small>{percentage(slice.value, total).toFixed(1)}%</small>
      </li>)}
    </ul>
  </div>
}

function MoneyTrend({ rows }: { rows: CashPeriod['rows'] }) {
  const all = rows.flatMap(row => [row.received, row.spent])
  const max = all.reduce((largest, value) => magnitude(value) > largest ? magnitude(value) : largest, 0n)
  if (max === 0n) return <div className="aa-placeholder">No petty cash activity in this six-month period.</div>
  const hasNegative = all.some(value => value < 0n)
  const height = (value: bigint) => percentage(magnitude(value), max) * (hasNegative ? 0.5 : 1)
  const ticks = hasNegative
    ? [max, max / 2n, 0n, -max / 2n, -max]
    : [max, max * 3n / 4n, max / 2n, max / 4n, 0n]
  // Axis labels are abbreviated for space; all underlying values remain exact paise.
  const axisCurrency = (value: bigint) => {
    if (value === 0n) return '₹0'
    const amount = Number(value) / 100
    return new Intl.NumberFormat('en-IN', {
      style: 'currency', currency: 'INR', notation: 'compact', maximumFractionDigits: 2,
    }).format(amount)
  }
  return <>
    <div className="aa-trend-key"><span><i style={{ background: COLORS[0] }} /> Funds received</span><span><i style={{ background: COLORS[1] }} /> Expenses</span></div>
    <div className="aa-trend-scroll">
      <div className="aa-trend" role="group" aria-label="Six-month funds and expenses chart">
        <div className="aa-axis" aria-hidden="true">
          {ticks.map((tick, i) => <span key={i} style={{ top: (i * 25) + '%' }} title={inr(tick)}>{axisCurrency(tick)}</span>)}
        </div>
        <div className="aa-plot">
          <div className="aa-gridlines" aria-hidden="true">{ticks.map((_, i) => <span key={i} className={'aa-gridline' + (i === (hasNegative ? 2 : 4) ? ' aa-zero-line' : '')} style={{ top: (i * 25) + '%' }} />)}</div>
          {rows.map(row => <div className="aa-month-column" key={row.month}>
            <div className="aa-month-bars">
              {([['Funds received', row.received, COLORS[0]], ['Expenses', row.spent, COLORS[1]]] as const).map(([label, value, color]) =>
                <div className="aa-bar-slot" key={label}>
                  <span className="aa-vertical-bar" aria-hidden="true" title={label + ': ' + inr(value)}
                    style={{ background: color, height: height(value) + '%', ...(value < 0n ? { top: '50%' } : { bottom: hasNegative ? '50%' : '0' }) }} />
                </div>)}
            </div>
            <div className="aa-month-detail">
              <span className="aa-month-label">{monthName(row.month)}</span>
              <strong className="aa-received-value" title={inr(row.received)} aria-label={'Funds received ' + monthName(row.month) + ': ' + inr(row.received)}>{inr(row.received)}</strong>
              <strong className="aa-spent-value" title={inr(row.spent)} aria-label={'Expenses ' + monthName(row.month) + ': ' + inr(row.spent)}>{inr(row.spent)}</strong>
            </div>
          </div>)}
        </div>
      </div>
    </div>
    {hasNegative && <p className="aa-note">Bars below zero are net reversals in that month.</p>}
  </>
}

function RequestBars({ values }: { values: RequestCounts }) {
  const statuses: PettyCashRequestStatus[] = ['pending_approval', 'partially_approved', 'approved', 'released', 'rejected']
  const colors = [COLORS[2], COLORS[3], COLORS[1], COLORS[0], COLORS[4]]
  const total = statuses.reduce((sum, status) => sum + values[status], 0)
  const max = Math.max(1, ...statuses.map(status => values[status]))
  if (total === 0) return <div className="aa-placeholder">No petty cash requests for this month.</div>
  return <div className="aa-count-bars">{statuses.map((status, i) => <div key={status} className="aa-count-row">
    <span>{REQUEST_STATUS_LABELS[status]}</span>
    <div className="aa-bar-track" aria-hidden="true"><span style={{ background: colors[i], width: values[status] / max * 100 + '%', left: 0 }} /></div>
    <strong>{values[status].toLocaleString('en-IN')}</strong>
  </div>)}<p className="aa-note">{total.toLocaleString('en-IN')} funding requests in this period.</p></div>
}

function CategoryChart({ value }: { value: ReturnType<typeof expenseBreakdown> }) {
  return <>
    <Donut slices={value.categories.map((row, i) => ({ label: row.label, value: row.amount, color: COLORS[i % COLORS.length] }))}
      format={currency} center={String(value.categories.length)} centerLabel="categories" empty="No original expense entries this month." />
    <div className="aa-category-summary">
      <span>Gross expenses <strong>{inr(value.gross)}</strong></span>
      <span>Corrections <strong>{inr(value.corrections)}</strong></span>
      <span>Net expenses <strong>{inr(value.net)}</strong></span>
    </div>
    {value.corrections > 0n && <p className="aa-note">Corrections are shown separately because the register does not expose the original expense category on reversal entries.</p>}
  </>
}

export function AdminAnalytics({ email }: { email: string }) {
  const [month, setMonth] = useState(() => indiaMonth())
  const [revision, setRevision] = useState(0)
  const [balance, setBalance] = useState<Load<PettyCashSummary>>({ status: 'loading' })
  const [cash, setCash] = useState<Load<CashPeriod>>({ status: 'loading' })
  const [requests, setRequests] = useState<Load<RequestCounts>>({ status: 'loading' })
  const [tickets, setTickets] = useState<Load<TicketCounts>>({ status: 'loading' })

  useEffect(() => {
    const controller = new AbortController()
    const signal = controller.signal
    function run<T>(promise: Promise<T>, set: (state: Load<T>) => void) {
      set({ status: 'loading' })
      void promise.then(data => { if (!signal.aborted) set({ status: 'ready', data }) })
        .catch(() => { if (!signal.aborted) set({ status: 'failed' }) })
    }
    run(loadBalance(signal), setBalance)
    run(loadCashPeriod(month, signal), setCash)
    run(loadRequests(month, signal), setRequests)
    run(loadTickets(month, email, signal), setTickets)
    return () => controller.abort()
  }, [month, email, revision])

  const selectedLabel = monthName(month, true)
  const busy = [balance, cash, requests, tickets].some(item => item.status === 'loading')

  return <section className="admin-analytics" aria-label="My dashboard analytics">
    <div className="aa-header">
      <div><h2>My Dashboard Analytics</h2><p>Personal petty cash and support activity · All your authorized offices</p></div>
      <div className="aa-controls">
        <label><span>Reporting month</span><input type="month" aria-label="Reporting month" value={month} max={indiaMonth()} min="2000-01" onChange={event => {
          const value = event.target.value
          if (/^\d{4}-(0[1-9]|1[0-2])$/.test(value) && value >= '2000-01' && value <= indiaMonth()) setMonth(value)
        }} /></label>
        <button type="button" className="secondary-button" onClick={() => setRevision(value => value + 1)} disabled={busy}><RefreshCcw size={16} /> Refresh analytics</button>
      </div>
    </div>

    <WithData state={balance}>{data => <div className="aa-kpis" aria-label="Current petty cash totals">
      {([{ label: 'Total Funds Received', amount: data.total_allocated, icon: Banknote, color: 'teal' },
        { label: 'Total Expenses', amount: data.total_expenses, icon: Receipt, color: 'navy' },
        { label: 'Available Balance', amount: data.available_balance, icon: Wallet, color: 'green' }]).map(({ label, amount, icon: Icon, color }) =>
        <div className={'aa-kpi aa-' + color} key={label}><Icon size={21} aria-hidden="true" /><div><span>{label}</span><strong>{inr(paise(amount))}</strong><small>Current · net of corrections</small></div></div>)}
    </div>}</WithData>

    <div className="aa-grid">
      <ChartPanel title="Funds received vs expenses" subtitle={'Six months ending ' + selectedLabel + ' · net of reversals'} wide action={<Link to="/admin/petty-cash" className="aa-link">View register</Link>}>
        <WithData state={cash}>{value => <MoneyTrend rows={value.rows} />}</WithData>
      </ChartPanel>

      <ChartPanel title="Petty cash utilization" subtitle="Current lifetime balance · net of corrections" action={<Link to="/admin/petty-cash" className="aa-link">My petty cash</Link>}>
        <WithData state={balance}>{data => {
          const used = paise(data.total_expenses), available = paise(data.available_balance)
          return <Donut slices={[{ label: 'Spent', value: used, color: COLORS[1] }, { label: 'Available', value: available, color: COLORS[0] }]}
            format={currency} center={percentage(used, used + available).toFixed(0) + '%'} centerLabel="utilized" empty="No petty cash funds received yet." />
        }}</WithData>
      </ChartPanel>

      <ChartPanel title="Expense categories" subtitle={selectedLabel + ' · gross expense entries'} action={<Link to="/admin/petty-cash" className="aa-link">View expenses</Link>}>
        <WithData state={cash}>{value => <CategoryChart value={value.breakdown} />}</WithData>
      </ChartPanel>

      <ChartPanel title="Petty cash request status" subtitle={'Current status of requests dated ' + selectedLabel} action={<Link to="/admin/petty-cash" className="aa-link">View requests</Link>}>
        <WithData state={requests}>{values => <RequestBars values={values} />}</WithData>
      </ChartPanel>

      <ChartPanel title="Support ticket status" subtitle={'Current status of tickets opened in ' + selectedLabel} action={<Link to="/tickets" className="aa-link">My tickets</Link>}>
        <WithData state={tickets}>{({ values, capped }) => <>
          <Donut slices={[{ label: 'Not started', value: BigInt(values.not_started), color: COLORS[2] }, { label: 'Ongoing', value: BigInt(values.ongoing), color: COLORS[1] }, { label: 'Completed', value: BigInt(values.completed), color: COLORS[0] }]}
            format={count} center={String(values.not_started + values.ongoing + values.completed)} centerLabel="tickets" empty="No matching tickets returned for this month." />
          {capped && <p className="aa-note">The ticket API returns at most 500 records. These counts cover the returned records only.</p>}
        </>}</WithData>
      </ChartPanel>
    </div>
  </section>
}
