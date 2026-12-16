import { AlertTriangle, Clock3, Database, FileCheck2, HardDrive, RefreshCw, ShieldCheck } from 'lucide-react'
import { useCallback, useEffect, useState } from 'react'
import { apiFetch } from '../lib/api'
import type { RecoveryOverview } from '../types'

const HEALTH = {
  healthy: { label: 'Protected', tone: 'success' },
  warning: { label: 'Needs attention', tone: 'warning' },
  critical: { label: 'Not protected', tone: 'danger' },
  not_configured: { label: 'Not set up', tone: 'warning' },
} as const

function size(value?: number | null) {
  if (value == null) return '—'
  const units = ['B', 'KB', 'MB', 'GB', 'TB']
  const index = value > 0 ? Math.min(Math.floor(Math.log(value) / Math.log(1024)), units.length - 1) : 0
  return `${(value / 1024 ** index).toFixed(index > 1 ? 1 : 0)} ${units[index]}`
}

function when(value?: string | null) {
  return value ? new Date(value).toLocaleString() : 'Never'
}

function brief(value?: string | null) {
  return value ? new Date(value).toLocaleString(undefined, { day: 'numeric', month: 'short', hour: 'numeric', minute: '2-digit' }) : 'Never'
}

/** Live state of the encrypted PostgreSQL + document recovery vault. */
export function RecoveryVaultPanel() {
  const [data, setData] = useState<RecoveryOverview | null>(null)
  const [error, setError] = useState('')

  const load = useCallback(async () => {
    try {
      setData(await apiFetch<RecoveryOverview>('/backups/recovery?limit=72'))
      setError('')
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to load recovery status')
    }
  }, [])

  useEffect(() => {
    void load()
    const timer = window.setInterval(() => void load(), 60_000)
    return () => window.clearInterval(timer)
  }, [load])

  if (error && !data) return <div className="error-message">Recovery vault: {error}</div>
  if (!data) return null

  const health = HEALTH[data.health]
  const latest = data.points[0]
  const { hourly_hours: hours, daily_days: days, monthly_months: months } = data.retention
  return (
    <section className="panel backup-history-panel" data-testid="recovery-vault">
      <div className="backup-history-heading">
        <div>
          <span className="section-kicker">DISASTER RECOVERY</span>
          <h2>Encrypted recovery vault</h2>
        </div>
        <button className="text-button" onClick={() => void load()}><RefreshCw size={16} /> Refresh</button>
      </div>
      {error && <div className="error-message">Showing the last known state. {error}</div>}

      <div className="backup-health-grid">
        <article className="backup-health-card">
          <span className={`backup-health-icon ${health.tone === 'success' ? 'success' : 'warning'}`}>
            {health.tone === 'success' ? <ShieldCheck size={22} /> : <AlertTriangle size={22} />}
          </span>
          <div><span>Protection</span><strong>{health.label}</strong><small>Worker seen {brief(data.worker_seen_at)}</small></div>
        </article>
        <article className="backup-health-card">
          <span className="backup-health-icon info"><Clock3 size={22} /></span>
          <div><span>Latest verified point</span><strong title={when(latest?.created_at)}>{brief(latest?.created_at)}</strong><small>Every {data.interval_minutes} minutes</small></div>
        </article>
        <article className="backup-health-card">
          <span className="backup-health-icon info"><HardDrive size={22} /></span>
          <div><span>Vault</span><strong>{data.total_points} points · {size(data.total_bytes)}</strong><small>{size(data.free_bytes)} free on disk</small></div>
        </article>
        <article className="backup-health-card">
          <span className="backup-health-icon info"><FileCheck2 size={22} /></span>
          <div><span>Retention</span><strong>{hours ? `${hours}h · ${days}d · ${months}mo` : '—'}</strong><small>Hourly · daily · monthly</small></div>
        </article>
      </div>

      {data.reasons.length > 0 && (
        <div
          className={data.health === 'critical' ? 'error-message' : undefined}
          style={data.health === 'critical' ? undefined : { margin: '14px 0', padding: '12px 14px', borderRadius: 10, color: '#7a4d00', background: '#fff3d8' }}
          role="status"
        >
          <ul style={{ margin: 0, paddingLeft: 18 }}>{data.reasons.map(reason => <li key={reason}>{reason}</li>)}</ul>
        </div>
      )}

      <div className="table-scroll">
        <table className="backup-history-table">
          <thead><tr><th>Recovery point</th><th>Created</th><th>Database</th><th>Documents</th><th>Consistency</th><th>Kept as</th><th>Size</th><th>Time taken</th></tr></thead>
          <tbody>
            {data.points.map(point => (
              <tr key={point.id}>
                <td><strong>{point.id}</strong><small>{point.trigger}</small></td>
                <td>{when(point.created_at)}</td>
                <td>{point.tables} tables · {point.rows.toLocaleString()} rows</td>
                <td>{point.documents ?? 'Not included'}</td>
                <td>
                  <span className={`status-badge ${point.consistency === 'consistent' ? 'success' : 'warning'}`}>
                    {point.consistency === 'incomplete'
                      ? `${point.missing_documents} missing · ${point.checksum_mismatches} changed`
                      : point.consistency.replaceAll('_', ' ')}
                  </span>
                </td>
                <td>{point.retained_as.join(', ') || 'expiring'}</td>
                <td>{size(point.size_bytes)}</td>
                <td>{point.duration_seconds}s</td>
              </tr>
            ))}
            {!data.points.length && (
              <tr><td colSpan={8}><div className="backup-empty-state"><Database size={28} /><strong>No recovery points yet</strong><span>Set up the vault and start the backup worker. See docs/RECOVERY_VAULT.md.</span></div></td></tr>
            )}
          </tbody>
        </table>
      </div>

      {data.failures.length > 0 && (
        <details>
          <summary>Recent failed attempts ({data.failures.length})</summary>
          <ul>{data.failures.map(failure => <li key={failure.at}>{when(failure.at)}: {failure.error}</li>)}</ul>
        </details>
      )}
      <p><small>Recovery always goes into a new, separate database from the command line, never from this page.{data.vault_path ? ` Vault: ${data.vault_path}` : ''}</small></p>
    </section>
  )
}
