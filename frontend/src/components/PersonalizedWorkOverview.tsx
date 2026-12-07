import { useEffect, useState } from 'react'
import {
  ClipboardList,
  Clock,
  CheckCircle2,
  CalendarDays,
  ChevronRight,
} from 'lucide-react'
import { Link } from 'react-router-dom'
import { apiFetch } from '../lib/api'
import './personalized-work-overview.css'

type Priority = {
  id: string
  title: string
  project_code?: string | null
  module: string
  due_date?: string | null
  status: string
  href: string | null
}

type WorkOverview = {
  summary: {
    assigned_tasks: number | null
    in_progress: number | null
    completed_today: number | null
    upcoming_deadlines: number | null
  }
  priorities: Priority[]
  priorities_available: boolean
  progress: {
    completed: number
    in_progress: number
    pending: number
  } | null
  coverage_note?: string | null
}

function count(value?: number | null) {
  return typeof value === 'number' &&
    Number.isInteger(value) &&
    value >= 0
    ? value.toLocaleString('en-IN')
    : '\u2014'
}

function safeRoute(value: string | null) {
  return value &&
    value.startsWith('/') &&
    !value.startsWith('//') &&
    !value.includes('\\')
    ? value
    : null
}

export function PersonalizedWorkOverview() {
  const [data, setData] = useState<WorkOverview | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [retry, setRetry] = useState(0)
  const [showAll, setShowAll] = useState(false)

  useEffect(() => {
    let active = true

    setLoading(true)
    setError('')
    setData(null)

    void apiFetch<WorkOverview>('/account/work-summary')
      .then(result => {
        if (active) setData(result)
      })
      .catch(() => {
        if (active) setError('Work summary is currently unavailable.')
      })
      .finally(() => {
        if (active) setLoading(false)
      })

    return () => {
      active = false
    }
  }, [retry])

  const cards = [
    {
      label: 'Assigned Tasks',
      icon: ClipboardList,
      value: data?.summary?.assigned_tasks,
      color: 'blue',
    },
    {
      label: 'In Progress',
      icon: Clock,
      value: data?.summary?.in_progress,
      color: 'amber',
    },
    {
      label: 'Completed Today',
      icon: CheckCircle2,
      value: data?.summary?.completed_today,
      color: 'green',
    },
    {
      label: 'Upcoming Deadlines',
      icon: CalendarDays,
      value: data?.summary?.upcoming_deadlines,
      color: 'red',
    },
  ]

  const progress = data?.progress

  const segments = progress ? [
    {
      label: 'Completed',
      value: progress.completed,
      color: 'green',
    },
    {
      label: 'In Progress',
      value: progress.in_progress,
      color: 'amber',
    },
    {
      label: 'Pending',
      value: progress.pending,
      color: 'blue',
    },
  ] : []

  const total = segments.reduce((sum, part) => sum + part.value, 0)

  const percent = progress && total > 0
    ? Math.round(progress.completed / total * 100)
    : 0

  const priorities = data?.priorities ?? []
  const visible = showAll ? priorities : priorities.slice(0, 5)

  return (
    <div className="profile-work-overview" aria-busy={loading}>
      {error && (
        <div className="profile-alert error" role="alert">
          {error}
          <button
            type="button"
            className="secondary-button"
            onClick={() => setRetry(value => value + 1)}
          >
            Retry
          </button>
        </div>
      )}

      {data?.coverage_note && (
        <p className="pwo-note">{data.coverage_note}</p>
      )}

      <div className="pwo-stats">
        {cards.map(card => {
          const Icon = card.icon
          return (
            <section
              key={card.label}
              className={`panel pwo-card pwo-${card.color}`}
            >
              <div className="pwo-icon">
                <Icon size={22} />
              </div>

              <span>{card.label}</span>

              <strong>
                {loading ? '...' : count(card.value)}
              </strong>
            </section>
          )
        })}
      </div>

      <section className="panel pwo-priorities">
        <h2>Today's Priorities</h2>

        {loading ? (
          <p className="pwo-note">Loading your responsibilities...</p>
        ) : !data?.priorities_available ? (
          <p className="pwo-note">Priority information unavailable.</p>
        ) : priorities.length === 0 ? (
          <p className="pwo-note">No actionable responsibilities.</p>
        ) : (
          <>
            {visible.map(item => {
              const route = safeRoute(item.href)

              const details = (
                <>
                  <div className="pwo-task-copy">
                    <strong>{item.title}</strong>
                    <span>
                      {[
                        item.module,
                        item.project_code,
                        item.due_date
                          ? `Due: ${item.due_date}`
                          : null,
                      ].filter(Boolean).join(' | ')}
                    </span>
                  </div>

                  <span className="pwo-task-status">
                    {item.status.replace(/_/g, ' ')}
                  </span>

                  {route && <ChevronRight size={18} />}
                </>
              )

              return route ? (
                <Link
                  key={item.id}
                  className="pwo-task pwo-task-link"
                  to={route}
                >
                  {details}
                </Link>
              ) : (
                <div key={item.id} className="pwo-task">
                  {details}
                </div>
              )
            })}

            {priorities.length > 5 && (
              <button
                type="button"
                className="secondary-button"
                onClick={() => setShowAll(value => !value)}
              >
                {showAll ? 'Show less' : 'View all priorities'}
              </button>
            )}
          </>
        )}
      </section>

      <section className="panel pwo-progress">
        <div className="pwo-progress-heading">
          <h2>My Work Progress</h2>
          {progress && total > 0 && (
            <strong>{percent}% complete</strong>
          )}
        </div>

        {!progress ? (
          <p className="pwo-note">
            {loading ? 'Loading progress...' : 'Progress information unavailable.'}
          </p>
        ) : total === 0 ? (
          <p className="pwo-note">No recorded workload in this scope.</p>
        ) : (
          <>
            <div
              className="pwo-progress-track"
              role="img"
              aria-label={`${percent}% of displayed work completed`}
            >
              {segments.filter(part => part.value > 0).map(part => (
                <div
                  key={part.label}
                  className={`pwo-segment pwo-${part.color}`}
                  style={{ width: `${part.value / total * 100}%` }}
                />
              ))}
            </div>

            <div className="pwo-progress-legend">
              {segments.map(part => (
                <div key={part.label}>
                  <span>
                    <i className={`pwo-dot pwo-${part.color}`} />
                    {part.label}
                  </span>
                  <strong>{count(part.value)}</strong>
                </div>
              ))}
            </div>

            <p className="pwo-note">
              Current open responsibilities and today's completions.
            </p>
          </>
        )}
      </section>
    </div>
  )
}