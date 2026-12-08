import { useEffect, useState } from 'react'
import { apiFetch, downloadFile } from '../../../lib/api'

type Projection = {
  version: number
  estimated_total_hours: number
  production_hours: number | null
  qc_hours: number | null
  qa_hours: number | null
  expected_completion_date: string | null
  revision_reason: string | null
}

type ProjectionData = {
  project_id: number
  has_projection: boolean
  original: Projection | null
  latest: Projection | null
  history: Projection[]
  actual_total_hours?: number
  reportable_hours?: number
  remaining_hours?: number | null
  consumption_percent?: number | null
  warning?: boolean
  role_warning?: boolean
  can_download_report: boolean
  delivery?: { fully_delivered: boolean }
}

function hours(value: number | null | undefined) {
  return value == null
    ? 'Not provided'
    : `${Number(value).toFixed(2)} hrs`
}

export function ProjectProjectionPanel({
  projectId,
  monitoring = false,
}: {
  projectId: number
  monitoring?: boolean
}) {
  const [data, setData] = useState<ProjectionData | null>(null)
  const [error, setError] = useState('')
  const [downloading, setDownloading] = useState(false)

  const path = `/operations/projections/projects/${projectId}`

  useEffect(() => {
    let active = true
    let loading = false

    async function refresh() {
      if (loading) return
      loading = true

      try {
        const result = await apiFetch<ProjectionData>(
          monitoring ? `${path}/monitoring` : path
        )

        if (active) {
          setData(result)
          setError('')
        }
      } catch (e) {
        if (active) {
          setError(e instanceof Error
            ? e.message
            : 'Unable to load projections')
        }
      } finally {
        loading = false
      }
    }

    setData(null)
    setError('')
    void refresh()

    const timer = window.setInterval(() => {
      if (!document.hidden) void refresh()
    }, 30000)

    return () => {
      active = false
      window.clearInterval(timer)
    }
  }, [path, monitoring])

  async function downloadReport() {
    if (!data?.can_download_report || downloading) return

    setDownloading(true)

    try {
      await downloadFile(
        `${path}/report.xlsx`,
        `Project_${projectId}_Productivity_Report.xlsx`
      )
    } catch (e) {
      setError(e instanceof Error
        ? e.message
        : 'Report download failed')
    } finally {
      setDownloading(false)
    }
  }

  const card = (label: string, value: string) => (
    <div key={label} style={{
      background: '#fff',
      border: '1px solid #dbe4ef',
      borderRadius: 8,
      padding: 12
    }}>
      <small style={{color:'#526987'}}>{label}</small>
      <div style={{
        fontSize: 19,
        fontWeight: 700,
        color: '#173b63',
        marginTop: 6
      }}>{value}</div>
    </div>
  )

  return (
    <section style={{
      padding: 18,
      margin: '16px 0',
      background: '#f5f8ff',
      border: '1px solid #b6c9ef',
      borderRadius: 12
    }}>
      <h2 style={{marginTop:0,color:'#173b63'}}>
        Projections
      </h2>

      {error && <p role="alert" style={{color:'#b91c1c'}}>
        {error}
      </p>}

      {!data && !error && <p>Loading projections...</p>}

      {data && data.project_id === projectId && <>
        {!data.has_projection &&
          <p>No projection has been provided for this project.</p>}

        <div style={{
          display:'grid',
          gridTemplateColumns:'repeat(auto-fit,minmax(160px,1fr))',
          gap:12
        }}>
          {card('Original Projection',
            hours(data.original?.estimated_total_hours))}

          {card('Latest Projection',
            hours(data.latest?.estimated_total_hours))}

          {card('Expected Completion',
            data.latest?.expected_completion_date || 'Not available')}

          {monitoring && <>
            {card('Total Actual Effort',
              hours(data.actual_total_hours))}
            {card('Reportable Working Hours',
              hours(data.reportable_hours))}
            {card('Remaining Estimated Hours',
              hours(data.remaining_hours))}
            {card('Projection Consumed',
              data.consumption_percent == null
                ? 'Not available'
                : `${data.consumption_percent.toFixed(1)}%`)}
          </>}
        </div>

        {data.latest?.production_hours != null &&
          <div style={{
            display:'grid',
            gridTemplateColumns:'repeat(auto-fit,minmax(130px,1fr))',
            gap:12,
            marginTop:12
          }}>
            {card('Production',
              hours(data.latest.production_hours))}
            {card('QC', hours(data.latest.qc_hours))}
            {card('QA', hours(data.latest.qa_hours))}
          </div>
        }

        {monitoring && (data.warning || data.role_warning) &&
          <p role="status" style={{
            color:'#92400e',
            background:'#fff7ed',
            border:'1px solid #fed7aa',
            padding:12,
            borderRadius:8
          }}>
            Projection exceeded. Review the working hours.
            Project execution can continue normally.
          </p>
        }

        {monitoring && !!data.history?.length &&
          <details style={{marginTop:16}}>
            <summary>Projection Revision History</summary>

            {data.history.map(row =>
              <div key={row.version} style={{
                padding:10,
                borderBottom:'1px solid #dbe4ef'
              }}>
                <strong>
                  {row.version === 1
                    ? 'Original'
                    : `Revision ${row.version - 1}`}
                </strong>
                {' - '}{hours(row.estimated_total_hours)}
                {' - '}{row.expected_completion_date || 'No date'}
                {row.revision_reason &&
                  <p>{row.revision_reason}</p>}
              </div>
            )}
          </details>
        }

        {monitoring && <div style={{marginTop:16}}>
          <button
            type="button"
            className="operations-button"
            disabled={!data.can_download_report || downloading || !!error}
            onClick={() => void downloadReport()}
          >
            {downloading
              ? 'Downloading...'
              : 'Download Productivity Excel'}
          </button>

          {!data.can_download_report &&
            <p style={{fontSize:12}}>
              Report available to authorized users after full delivery.
            </p>
          }
        </div>}
      </>}
    </section>
  )
}
