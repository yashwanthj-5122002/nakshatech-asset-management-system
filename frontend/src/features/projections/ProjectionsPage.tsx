import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useAuth } from '../../context/AuthContext'
import { ApiError } from '../../lib/api'
import {
  type BusinessProjection,
  type ComparisonRow,
  type DashboardPayload,
  type FinancialPayload,
  type HistoryPayload,
  type ListResponse,
  type ManpowerPayload,
  type PaymentPayload,
  type ProjectDetail,
  type ProjectionFilters,
  type ProjectionMeta,
  type ProjectRow,
  type Scenario,
  REPORT_OPTIONS,
  createOpportunity,
  downloadProjectionReport,
  fetchBdOpportunityOptions,
  fetchClientOptions,
  fetchClientAutofill,
  fetchExchangeRate,
  type ClientAutofill,
  type ClientOption,
  type ExchangeRate,
  fetchDashboard,
  fetchFinancial,
  fetchHistory,
  fetchLinkableProjects,
  fetchManpower,
  fetchOpportunity,
  fetchOpportunities,
  fetchPayments,
  fetchProjectDetail,
  fetchProjectionMeta,
  fetchProjects,
  linkProject,
  runProjectionAlerts,
  saveForecast,
  saveManpower,
  saveMilestones,
  updateOpportunity,
  workflowAction,
} from './api'
import './projections.css'

type Tab =
  | 'dashboard'
  | 'business'
  | 'projects'
  | 'financial'
  | 'manpower'
  | 'payments'
  | 'compare'
  | 'history'
  | 'reports'

const TABS: Array<{ id: Tab; label: string }> = [
  { id: 'dashboard', label: 'Dashboard' },
  { id: 'business', label: 'Business projections' },
  { id: 'projects', label: 'Project projections' },
  { id: 'financial', label: 'Financial' },
  { id: 'manpower', label: 'Manpower' },
  { id: 'payments', label: 'Revenue & payments' },
  { id: 'compare', label: 'Projected vs actual' },
  { id: 'history', label: 'History' },
  { id: 'reports', label: 'Reports' },
]

const PM_ROLES = ['ortho', 'lidar', 'survey', 'mobile_mapping', 'laser_scanning', 'civil']
const REVIEW_ROLES = ['bd', 'management', 'admin', 'software_team']
const LINK_ROLES = ['bd', 'management', 'admin', 'software_team', 'finance']

function money(value: number | null | undefined, currency = 'INR'): string {
  if (value === null || value === undefined) return '—'
  try {
    return new Intl.NumberFormat('en-IN', {
      style: 'currency', currency, maximumFractionDigits: 0,
    }).format(value)
  } catch {
    return `${value.toLocaleString('en-IN')} ${currency}`
  }
}

function number(value: number | null | undefined): string {
  if (value === null || value === undefined) return '—'
  return new Intl.NumberFormat('en-IN', { maximumFractionDigits: 1 }).format(value)
}

function percent(value: number | null | undefined): string {
  if (value === null || value === undefined) return '—'
  return `${value.toFixed(1)}%`
}

function text(value: unknown): string {
  if (value === null || value === undefined || value === '') return '—'
  return String(value)
}

function date(value: unknown): string {
  if (!value) return '—'
  return String(value).slice(0, 10)
}

function errorText(error: unknown): string {
  if (error instanceof ApiError) return error.message
  if (error instanceof Error) return error.message
  return 'The request failed.'
}

function statusLabel(meta: ProjectionMeta | null, status: string): string {
  return meta?.review_statuses.find(item => item.code === status)?.label || status.replace(/_/g, ' ')
}

function KpiCard({ label, value, note }: { label: string; value: string; note?: string }) {
  return (
    <article className="prj-kpi">
      <p>{label}</p>
      <strong>{value}</strong>
      {note ? <small>{note}</small> : null}
    </article>
  )
}

function BarChart({ title, rows, currency, unit = 'money' }: {
  title: string
  rows: Array<{ label: string; value: number | null }>
  currency?: string
  unit?: 'money' | 'count'
}) {
  const max = Math.max(1, ...rows.map(row => Math.abs(row.value || 0)))
  return (
    <section className="prj-panel">
      <header className="prj-panel-head"><h3>{title}</h3></header>
      {rows.length === 0 ? <p className="prj-empty">No data in the selected range.</p> : (
        <div className="prj-bars">
          {rows.map(row => (
            <div className="prj-bar-row" key={row.label}>
              <span title={row.label}>{row.label}</span>
              <div className="prj-bar-track">
                <div
                  className="prj-bar-fill"
                  style={{ width: `${Math.min(100, (Math.abs(row.value || 0) / max) * 100)}%` }}
                />
              </div>
              <b>{unit === 'count' ? (row.value == null ? '—' : String(row.value)) : money(row.value, currency)}</b>
            </div>
          ))}
        </div>
      )}
    </section>
  )
}

function ColumnChart({ title, rows, currency }: {
  title: string
  rows: Array<{ label: string; a: number | null; b: number | null }>
  currency?: string
}) {
  const max = Math.max(1, ...rows.flatMap(row => [Math.abs(row.a || 0), Math.abs(row.b || 0)]))
  return (
    <section className="prj-panel">
      <header className="prj-panel-head"><h3>{title}</h3></header>
      {rows.length === 0 ? <p className="prj-empty">No data in the selected range.</p> : (
        <div className="prj-columns">
          {rows.map(row => (
            <div className="prj-column" key={row.label}>
              <div className="prj-column-bars">
                <div className="prj-column-a" style={{ height: `${(Math.abs(row.a || 0) / max) * 100}%` }} />
                <div className="prj-column-b" style={{ height: `${(Math.abs(row.b || 0) / max) * 100}%` }} />
              </div>
              <span>{row.label}</span>
              <small>{money(row.a, currency)} · {money(row.b, currency)}</small>
            </div>
          ))}
        </div>
      )}
    </section>
  )
}

function RiskChips({ flags }: { flags?: Array<{ code: string; label: string; reason: string }> }) {
  if (!flags || flags.length === 0) return <span className="prj-chip prj-chip-ok">On track</span>
  return (
    <span className="prj-chips">
      {flags.map(flag => (
        <span className={`prj-chip prj-chip-${flag.code}`} key={flag.code} title={flag.reason}>
          {flag.label}
        </span>
      ))}
    </span>
  )
}

interface ManpowerDraft {
  department_code: string
  role_title: string
  employee_count: string
  required_hours: string
  allocation_percent: string
  start_date: string
  end_date: string
}

interface MilestoneDraft {
  kind: 'invoice' | 'payment'
  label: string
  expected_amount: string
  expected_date: string
  payment_terms_days: string
}

interface FormState {
  name: string
  expected_project_name: string
  client_id: string
  client_name: string
  is_existing_client: boolean
  client_organization: string
  country: string
  project_location: string
  department_code: string
  project_category: string
  service_type: string
  description: string
  scope_of_work: string
  opportunity_source: string
  bd_opportunity_id: string
  project_manager_id: string
  project_type: string
  stage: string
  expected_work_order_date: string
  expected_start_date: string
  expected_end_date: string
  expected_delivery_date: string
  expected_value: string
  currency: string
  estimated_execution_cost: string
  manpower_cost: string
  survey_cost: string
  equipment_cost: string
  software_cost: string
  travel_logistics_cost: string
  subcontracting_cost: string
  other_cost: string
  winning_probability: string
  manpower: ManpowerDraft[]
  milestones: MilestoneDraft[]
}

function emptyManpowerRow(departmentCode: string): ManpowerDraft {
  return {
    department_code: departmentCode, role_title: '', employee_count: '',
    required_hours: '', allocation_percent: '100', start_date: '', end_date: '',
  }
}

function emptyForm(departmentCode: string): FormState {
  return {
    name: '', expected_project_name: '', client_id: '', client_name: '',
    is_existing_client: false, client_organization: '', country: 'India',
    project_location: '', department_code: departmentCode, project_category: '',
    service_type: '', description: '', scope_of_work: '', opportunity_source: '',
    bd_opportunity_id: '', project_manager_id: '', project_type: 'regular',
    stage: 'new_opportunity', expected_work_order_date: '', expected_start_date: '',
    expected_end_date: '', expected_delivery_date: '', expected_value: '', currency: 'INR',
    estimated_execution_cost: '', manpower_cost: '', survey_cost: '', equipment_cost: '',
    software_cost: '', travel_logistics_cost: '', subcontracting_cost: '', other_cost: '',
    winning_probability: '',
    manpower: [emptyManpowerRow(departmentCode)],
    milestones: [
      { kind: 'invoice', label: '', expected_amount: '', expected_date: '', payment_terms_days: '' },
      { kind: 'payment', label: '', expected_amount: '', expected_date: '', payment_terms_days: '' },
    ],
  }
}

function numericOrNull(value: string): number | null {
  const trimmed = value.trim()
  if (!trimmed) return null
  const parsed = Number(trimmed)
  return Number.isFinite(parsed) ? parsed : null
}

function formPayload(form: FormState, technical: boolean, assign: boolean): Record<string, unknown> {
  const payload: Record<string, unknown> = {
    name: form.name.trim(),
    expected_project_name: form.expected_project_name.trim() || null,
    client_id: form.client_id ? Number(form.client_id) : null,
    client_name: form.client_name.trim() || null,
    is_existing_client: form.is_existing_client,
    client_organization: form.client_organization.trim() || null,
    country: form.country.trim() || null,
    project_location: form.project_location.trim() || null,
    department_code: form.department_code || null,
    project_category: form.project_category.trim() || null,
    service_type: form.service_type.trim() || null,
    description: form.description.trim() || null,
    scope_of_work: form.scope_of_work.trim() || null,
    opportunity_source: form.opportunity_source.trim() || null,
    bd_opportunity_id: form.bd_opportunity_id ? Number(form.bd_opportunity_id) : null,
    project_manager_id: form.project_manager_id ? Number(form.project_manager_id) : null,
    project_type: form.project_type,
    stage: form.stage,
    expected_work_order_date: form.expected_work_order_date || null,
    expected_start_date: form.expected_start_date || null,
    expected_end_date: form.expected_end_date || null,
    expected_delivery_date: form.expected_delivery_date || null,
    expected_value: numericOrNull(form.expected_value),
    currency: form.currency,
    estimated_execution_cost: numericOrNull(form.estimated_execution_cost),
    manpower_cost: numericOrNull(form.manpower_cost),
    survey_cost: numericOrNull(form.survey_cost),
    equipment_cost: numericOrNull(form.equipment_cost),
    software_cost: numericOrNull(form.software_cost),
    travel_logistics_cost: numericOrNull(form.travel_logistics_cost),
    subcontracting_cost: numericOrNull(form.subcontracting_cost),
    other_cost: numericOrNull(form.other_cost),
    winning_probability: numericOrNull(form.winning_probability),
    manpower: form.manpower
      .filter(row => row.department_code && Number(row.employee_count) > 0)
      .map(row => ({
        department_code: row.department_code,
        role_title: row.role_title.trim() || null,
        employee_count: Number(row.employee_count) || 0,
        required_hours: numericOrNull(row.required_hours),
        allocation_percent: numericOrNull(row.allocation_percent),
        start_date: row.start_date || null,
        end_date: row.end_date || null,
      })),
    milestones: form.milestones
      .filter(row => numericOrNull(row.expected_amount) !== null || row.expected_date)
      .map((row, index) => ({
        kind: row.kind,
        sequence: index + 1,
        label: row.label.trim() || null,
        expected_amount: numericOrNull(row.expected_amount),
        expected_date: row.expected_date || null,
        payment_terms_days: numericOrNull(row.payment_terms_days),
      })),
  }
  if (!technical) {
    for (const field of ['expected_start_date', 'expected_end_date', 'expected_delivery_date',
      'estimated_execution_cost', 'manpower_cost', 'survey_cost', 'equipment_cost',
      'software_cost', 'travel_logistics_cost', 'subcontracting_cost', 'other_cost', 'manpower']) delete payload[field]
  }
  if (!assign) delete payload.project_manager_id
  return payload
}

export function ProjectionsPage() {
  const { user } = useAuth()
  const role = user?.role || ''
  const isPm = PM_ROLES.includes(role)
  const isBd = ['bd', 'bd_employee'].includes(role)
  const canReview = REVIEW_ROLES.includes(role)
  const canLink = LINK_ROLES.includes(role)

  const [tab, setTab] = useState<Tab>('dashboard')
  const [meta, setMeta] = useState<ProjectionMeta | null>(null)
  const [dashboard, setDashboard] = useState<DashboardPayload | null>(null)
  const [opportunities, setOpportunities] = useState<ListResponse<BusinessProjection> | null>(null)
  const [projects, setProjects] = useState<ListResponse<ProjectRow> | null>(null)
  const [financial, setFinancial] = useState<FinancialPayload | null>(null)
  const [payments, setPayments] = useState<PaymentPayload | null>(null)
  const [manpower, setManpower] = useState<ManpowerPayload | null>(null)
  const [history, setHistory] = useState<HistoryPayload | null>(null)
  const [selectedOpportunity, setSelectedOpportunity] = useState<BusinessProjection | null>(null)
  const [selectedProject, setSelectedProject] = useState<ProjectDetail | null>(null)
  const [manpowerScenario, setManpowerScenario] = useState<Scenario>('weighted')
  const [historyPeriod, setHistoryPeriod] = useState('recent')
  const [includeCompleted, setIncludeCompleted] = useState(false)
  const [search, setSearch] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [formOpen, setFormOpen] = useState(false)
  const [form, setForm] = useState<FormState>(() => emptyForm('ortho'))
  const [editing, setEditing] = useState<BusinessProjection | null>(null)
  const [initialForm, setInitialForm] = useState<FormState | null>(null)
  const [clientMatch, setClientMatch] = useState<ClientAutofill | null>(null)
  const [clientLookupError, setClientLookupError] = useState('')
  const [rate, setRate] = useState<ExchangeRate | null>(null)
  const technical = meta?.can_edit_technical === true
  const canAssign = meta?.can_assign_pm === true
  const [clientOptions, setClientOptions] = useState<ClientOption[]>([])
  const [clientResults, setClientResults] = useState<ClientOption[]>([])
  const [clientSearching, setClientSearching] = useState(false)
  const [clientSearchEnabled, setClientSearchEnabled] = useState(true)
  const clientRequest = useRef(0)
  const [bdOptions, setBdOptions] = useState<Array<{ id: number; opportunity_code: string; title: string }>>([])
  const [linkableProjects, setLinkableProjects] = useState<Array<{ id: number; project_code: string; project_name: string }>>([])
  const [linkProjectId, setLinkProjectId] = useState('')
  const [forecastDraft, setForecastDraft] = useState<Record<string, string>>({})
  const [reportProjectId, setReportProjectId] = useState('')
  const [filters, setFilters] = useState<ProjectionFilters>({
    horizon: '6m', scenario: 'confirmed',
  })

  const query = useMemo(() => ({ ...filters }), [filters])

  const notify = useCallback((message: string) => {
    setNotice(message)
    window.setTimeout(() => setNotice(null), 5000)
  }, [])

  const run = useCallback(async (task: () => Promise<void>) => {
    setBusy(true)
    setError(null)
    try {
      await task()
    } catch (taskError) {
      setError(errorText(taskError))
    } finally {
      setBusy(false)
    }
  }, [])

  useEffect(() => {
    void run(async () => {
      const loaded = await fetchProjectionMeta()
      setMeta(loaded)
      setForm(emptyForm(loaded.departments[0]?.code || 'ortho'))
      setDashboard(await fetchDashboard(filters))
    })
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  useEffect(() => {
    void run(async () => {
      if (tab === 'dashboard' || tab === 'reports') setDashboard(await fetchDashboard(query))
      if (tab === 'business') setOpportunities(await fetchOpportunities(query, search))
      if (tab === 'projects' || tab === 'compare') setProjects(await fetchProjects(query, includeCompleted))
      if (tab === 'financial') setFinancial(await fetchFinancial(query))
      if (tab === 'payments') setPayments(await fetchPayments(query))
      if (tab === 'manpower') setManpower(await fetchManpower(manpowerScenario))
      if (tab === 'history') setHistory(await fetchHistory(query, historyPeriod))
    })
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tab, query, includeCompleted, manpowerScenario, historyPeriod])

  useEffect(() => {
    const timer = window.setInterval(() => {
      if (tab === 'dashboard') void fetchDashboard(query).then(setDashboard).catch(() => {})
      if (tab === 'business') void fetchOpportunities(query, search).then(setOpportunities).catch(() => {})
    }, 60000)
    return () => window.clearInterval(timer)
  }, [tab, query, search])

  useEffect(() => {
    if (!formOpen) return
    void run(async () => {
      const [clients, bd] = await Promise.all([fetchClientOptions(), fetchBdOpportunityOptions()])
      setClientOptions(clients.items)
      setBdOptions(bd.items)
    })
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [formOpen])

  const chooseClient = useCallback(async (option: ClientOption) => {
    const request = ++clientRequest.current
    setClientLookupError(''); setClientMatch(null); setClientSearching(true)
    try {
      const details = await fetchClientAutofill(option)
      if (request === clientRequest.current) setClientMatch(details)
    } catch (exc) {
      if (request === clientRequest.current) setClientLookupError(errorText(exc))
    } finally {
      if (request === clientRequest.current) setClientSearching(false)
    }
  }, [])

  useEffect(() => {
    if (!formOpen || !clientSearchEnabled || form.client_id || form.is_existing_client) return
    const term = form.client_name.trim()
    if (term.length < 2) return
    const request = ++clientRequest.current
    setClientSearching(true)
    const timer = window.setTimeout(() => {
      void fetchClientOptions(term, true).then(r => {
        if (request !== clientRequest.current) return
        setClientResults(r.items)
        const exact = r.items.filter(c => c.client_name.trim().toLowerCase() === term.toLowerCase())
        if (exact.length === 1) void chooseClient(exact[0])
        else setClientSearching(false)
      }).catch(() => {
        if (request === clientRequest.current) {
          setClientLookupError('Client search unavailable; edit the client name to retry.')
          setClientSearching(false)
        }
      })
    }, 300)
    return () => { window.clearTimeout(timer); ++clientRequest.current }
  }, [formOpen, form.client_name, form.client_id, form.is_existing_client, clientSearchEnabled, chooseClient])

  useEffect(() => {
    if (!formOpen) return
    let alive = true
    setRate(null)
    const load = () => {
      void fetchExchangeRate(form.currency).then(r => { if (alive) setRate(r) })
        .catch(() => { if (alive) setRate(null) })
    }
    load()
    const timer = window.setInterval(load, 60000)
    return () => { alive = false; window.clearInterval(timer) }
  }, [formOpen, form.currency])

  const resetClientLookup = () => {
    ++clientRequest.current
    setClientMatch(null); setClientLookupError(''); setClientResults([]); setClientSearching(false)
  }

  const closeForm = () => {
    resetClientLookup(); setFormOpen(false)
  }

  const startNew = () => {
    resetClientLookup(); setClientSearchEnabled(true)
    setEditing(null); setInitialForm(null)
    setForm(emptyForm(meta?.departments[0]?.code || 'ortho')); setFormOpen(true)
  }

  const startEdit = (row: BusinessProjection) => {
    const draft = emptyForm(row.department_code || 'ortho')
    for (const key of Object.keys(draft) as Array<keyof FormState>) {
      if (key === 'manpower' || key === 'milestones') continue
      const val = row[key as keyof BusinessProjection]
      if (key === 'is_existing_client') { draft.is_existing_client = Boolean(row.client_id || row.is_existing_client); continue }
      if (typeof val === 'string' || typeof val === 'number') Object.assign(draft, { [key]: String(val) })
      else if (val === null) Object.assign(draft, { [key]: '' })
    }
    for (const [key, val] of Object.entries(row.cost_breakdown || {})) {
      if (key in draft) Object.assign(draft, { [key]: val == null ? '' : String(val) })
    }
    resetClientLookup(); setClientSearchEnabled(false)
    setEditing(row); setInitialForm(draft); setForm(draft)
    setSelectedOpportunity(null); setFormOpen(true)
  }

  const openOpportunity = useCallback(async (id: number) => {
    await run(async () => {
      const detail = await fetchOpportunity(id)
      setSelectedOpportunity(detail)
      setSelectedProject(null)
      if (canLink && !detail.linked_project_id) {
        const options = await fetchLinkableProjects()
        setLinkableProjects(options.items)
      }
    })
  }, [canLink, run])

  const openProject = useCallback(async (projectId: number) => {
    await run(async () => {
      const detail = await fetchProjectDetail(projectId)
      setSelectedProject(detail)
      setSelectedOpportunity(null)
      setForecastDraft({
        planned_revenue: String(detail.latest_forecast?.planned_revenue ?? ''),
        planned_execution_cost: String(detail.latest_forecast?.planned_execution_cost ?? ''),
        planned_duration_days: String(detail.latest_forecast?.planned_duration_days ?? ''),
        planned_delivery_date: String(detail.latest_forecast?.planned_delivery_date ?? ''),
        planned_manpower_count: String(detail.latest_forecast?.planned_manpower_count ?? ''),
        planned_production_hours: String(detail.latest_forecast?.planned_production_hours ?? ''),
        planned_qc_hours: String(detail.latest_forecast?.planned_qc_hours ?? ''),
        planned_qa_hours: String(detail.latest_forecast?.planned_qa_hours ?? ''),
        planned_rework_hours: String(detail.latest_forecast?.planned_rework_hours ?? ''),
        revision_reason: '',
      })
    })
  }, [run])

  const applyWorkflow = async (action: string, comments?: string) => {
    if (!selectedOpportunity) return
    await run(async () => {
      const updated = await workflowAction(selectedOpportunity.id, action, comments)
      setSelectedOpportunity(updated)
      notify(`Projection updated: ${statusLabel(meta, updated.status)}`)
    })
  }

  const submitForm = async () => {
    if (clientSearching) { setError('Wait for client lookup to finish.'); return }
    if (clientMatch) { setError('Confirm Auto Fill or cancel the existing client selection.'); return }
    if (!form.name.trim()) {
      setError('Opportunity name is required.')
      return
    }
    await run(async () => {
      const payload = formPayload(form, technical, canAssign)
      let created: BusinessProjection
      if (editing && initialForm) {
        const original = formPayload(initialForm, technical, canAssign)
        delete payload.manpower; delete payload.milestones
        for (const key of Object.keys(payload)) {
          if (JSON.stringify(payload[key]) === JSON.stringify(original[key])) delete payload[key]
        }
        created = Object.keys(payload).length ? await updateOpportunity(editing.id, payload) : editing
      } else {
        created = await createOpportunity(payload)
      }
      setForm(emptyForm(meta?.departments[0]?.code || 'ortho'))
      setFormOpen(false)
      setSelectedOpportunity(created)
      notify(`Opportunity ${created.opportunity_code} ${editing ? 'updated' : 'created'}.`)
      setEditing(null); setInitialForm(null); setClientMatch(null)
      setOpportunities(await fetchOpportunities(query, search))
    })
  }

  const submitProbability = async (value: string) => {
    if (!selectedOpportunity) return
    await run(async () => {
      const updated = await updateOpportunity(selectedOpportunity.id, {
        winning_probability: numericOrNull(value),
        revision_reason: 'Winning probability updated',
      })
      setSelectedOpportunity(updated)
      notify('Winning probability updated and revision recorded.')
    })
  }

  const submitManpower = async () => {
    if (!selectedOpportunity) return
    await run(async () => {
      const updated = await saveManpower(
        selectedOpportunity.id,
        selectedOpportunity.manpower.map(row => ({
          department_code: row.department_code,
          role_title: row.role_title || null,
          employee_count: row.employee_count || 0,
          required_hours: row.required_hours,
          allocation_percent: row.allocation_percent,
          start_date: row.start_date || null,
          end_date: row.end_date || null,
          estimated_cost: row.estimated_cost,
          notes: row.notes,
        })),
      )
      setSelectedOpportunity(updated)
      notify('Manpower estimate saved.')
    })
  }

  const addDetailManpower = () => {
    if (!selectedOpportunity) return
    setSelectedOpportunity({
      ...selectedOpportunity,
      manpower: [...selectedOpportunity.manpower, {
        department_code: meta?.departments[0]?.code || 'ortho',
        role_title: '', employee_count: 1, required_hours: null,
        allocation_percent: 100, start_date: null, end_date: null,
        estimated_cost: null, notes: null,
      }],
    })
  }

  const updateManpowerRow = (index: number, patch: Record<string, unknown>) => {
    if (!selectedOpportunity) return
    const next = selectedOpportunity.manpower.map((row, rowIndex) =>
      rowIndex === index ? { ...row, ...patch } as typeof row : row)
    setSelectedOpportunity({ ...selectedOpportunity, manpower: next })
  }

  const submitLinkProject = async () => {
    if (!selectedOpportunity || !linkProjectId) {
      setError('Select a project to link.')
      return
    }
    await run(async () => {
      const updated = await linkProject(selectedOpportunity.id, Number(linkProjectId))
      setSelectedOpportunity(updated)
      setLinkProjectId('')
      notify('Confirmed project linked. The opportunity left the active pipeline.')
    })
  }

  const submitForecast = async () => {
    if (!selectedProject) return
    await run(async () => {
      const payload: Record<string, unknown> = {
        planned_revenue: numericOrNull(forecastDraft.planned_revenue || ''),
        planned_execution_cost: numericOrNull(forecastDraft.planned_execution_cost || ''),
        planned_duration_days: numericOrNull(forecastDraft.planned_duration_days || ''),
        planned_delivery_date: forecastDraft.planned_delivery_date || null,
        planned_manpower_count: numericOrNull(forecastDraft.planned_manpower_count || ''),
        planned_production_hours: numericOrNull(forecastDraft.planned_production_hours || ''),
        planned_qc_hours: numericOrNull(forecastDraft.planned_qc_hours || ''),
        planned_qa_hours: numericOrNull(forecastDraft.planned_qa_hours || ''),
        planned_rework_hours: numericOrNull(forecastDraft.planned_rework_hours || ''),
        revision_reason: forecastDraft.revision_reason || null,
      }
      const result = await saveForecast(selectedProject.project.project_id, payload)
      await openProject(selectedProject.project.project_id)
      notify(result.created ? `Forecast version ${result.version} saved.` : 'Forecast unchanged.')
    })
  }

  const runAlerts = async () => {
    await run(async () => {
      const result = await runProjectionAlerts()
      notify(`${result.created} projection notification(s) created.`)
    })
  }

  const download = async (key: string, format: 'xlsx' | 'pdf') => {
    await run(async () => {
      await downloadProjectionReport(
        key, format, query, reportProjectId ? Number(reportProjectId) : undefined,
      )
      notify('Report downloaded.')
    })
  }

  const cards = dashboard?.cards || {}
  const unavailable = (value: number | null | undefined) => value === null || value === undefined

  return (
    <div className="prj-page">
      <header className="page-header">
        <div>
          <span className="prj-eyebrow">Forecast &amp; pipeline</span>
          <h1>Projections</h1>
          <p>
            Business pipeline, confirmed project forecasts, financial outlook and manpower
            requirements, calculated from live ERP records.
          </p>
        </div>
        <div className="prj-header-actions">
          {meta?.can_register ? (
            <button className="primary-button" type="button" onClick={startNew}>
              New opportunity
            </button>
          ) : null}
          {['management', 'admin', 'software_team', 'finance'].includes(role) ? (
            <button className="prj-secondary" type="button" onClick={() => void runAlerts()}>
              Run alerts
            </button>
          ) : null}
        </div>
      </header>

      <nav className="prj-tabs" aria-label="Projection sections">
        {TABS.filter(item => {
          if (item.id === 'manpower' && isBd) return false
          if (item.id === 'financial' && !meta?.company_financial_access) return false
          if (item.id === 'payments' && !meta?.company_financial_access) return false
          return true
        }).map(item => (
          <button
            key={item.id}
            type="button"
            className={tab === item.id ? 'active' : ''}
            onClick={() => setTab(item.id)}
          >
            {item.label}
          </button>
        ))}
      </nav>

      {notice ? <div className="prj-notice" role="status">{notice}</div> : null}
      {error ? (
        <div className="prj-error" role="alert">
          {error}
          <button type="button" onClick={() => setError(null)}>Dismiss</button>
        </div>
      ) : null}

      <section className="prj-filters">
        <label>
          <span>Horizon</span>
          <select
            value={filters.horizon}
            onChange={event => setFilters({ ...filters, horizon: event.target.value as ProjectionFilters['horizon'] })}
          >
            <option value="3m">Next 3 months</option>
            <option value="6m">Next 6 months</option>
            <option value="12m">Next 12 months</option>
            <option value="fy">Current financial year</option>
            <option value="custom">Custom range</option>
          </select>
        </label>
        {filters.horizon === 'custom' ? (
          <>
            <label>
              <span>From</span>
              <input type="date" value={filters.start_date || ''}
                onChange={event => setFilters({ ...filters, start_date: event.target.value })} />
            </label>
            <label>
              <span>To</span>
              <input type="date" value={filters.end_date || ''}
                onChange={event => setFilters({ ...filters, end_date: event.target.value })} />
            </label>
          </>
        ) : null}
        <label>
          <span>Department</span>
          <select value={filters.department_code || ''}
            onChange={event => setFilters({ ...filters, department_code: event.target.value || undefined })}>
            <option value="">All departments</option>
            {meta?.departments.map(dept => (
              <option key={dept.code} value={dept.code}>{dept.label}</option>
            ))}
          </select>
        </label>
        <label>
          <span>Project Manager</span>
          <select value={filters.project_manager_id || ''}
            onChange={event => setFilters({
              ...filters,
              project_manager_id: event.target.value ? Number(event.target.value) : undefined,
            })}>
            <option value="">All managers</option>
            {meta?.project_managers.map(pm => (
              <option key={pm.id} value={pm.id}>{pm.full_name}</option>
            ))}
          </select>
        </label>
        <label>
          <span>Project type</span>
          <select value={filters.project_type || ''}
            onChange={event => setFilters({ ...filters, project_type: event.target.value || undefined })}>
            <option value="">All types</option>
            {meta?.project_types.map(type => (
              <option key={type.code} value={type.code}>{type.label}</option>
            ))}
          </select>
        </label>
        <label>
          <span>Opportunity stage</span>
          <select value={filters.stage || ''}
            onChange={event => setFilters({ ...filters, stage: event.target.value || undefined })}>
            <option value="">All stages</option>
            {meta?.stages.map(stage => (
              <option key={stage.code} value={stage.code}>{stage.label}</option>
            ))}
          </select>
        </label>
        <label>
          <span>Forecast scenario</span>
          <select value={filters.scenario}
            onChange={event => setFilters({ ...filters, scenario: event.target.value as Scenario })}>
            <option value="confirmed">Confirmed projects only</option>
            <option value="weighted">Confirmed + weighted pipeline</option>
            <option value="all">Confirmed + all opportunities</option>
          </select>
        </label>
        {busy ? <span className="prj-busy">Updating…</span> : null}
      </section>

      {tab === 'dashboard' && dashboard ? (
        <>
          <div className="prj-kpis">
            <KpiCard label="Open opportunities" value={number(cards.open_opportunities)} />
            <KpiCard label="Potential business value" value={money(cards.pipeline_value)} />
            <KpiCard label="Probability-weighted revenue" value={money(cards.weighted_pipeline_revenue)} />
            <KpiCard label="Confirmed project value" value={money(cards.confirmed_project_value)} />
            <KpiCard label="Active projects" value={number(cards.active_projects)} />
            <KpiCard label="Recently completed" value={number(cards.recently_completed_projects)} />
            <KpiCard label="Expected revenue" value={money(cards.expected_revenue)} />
            <KpiCard label="Expected execution cost" value={money(cards.expected_execution_cost)} />
            <KpiCard label="Expected profit" value={money(cards.expected_profit)} />
            <KpiCard label="Expected profit margin" value={percent(cards.expected_profit_margin)} />
            <KpiCard label="Expected client payments" value={money(cards.expected_client_payments)} />
            <KpiCard label="Outstanding receivables" value={money(cards.outstanding_receivables)} />
            <KpiCard label="Available manpower" value={number(cards.available_manpower)} />
            <KpiCard label="Required manpower" value={number(cards.required_manpower)} />
            <KpiCard label="Manpower shortage" value={number(cards.manpower_shortage)} />
            <KpiCard label="Delayed projects" value={number(cards.delayed_projects)} />
            <KpiCard label="At-risk projects" value={number(cards.at_risk_projects)} />
            <KpiCard label="Cost overruns" value={number(cards.cost_overrun_projects)} />
          </div>

          <div className="prj-grid-2">
            <ColumnChart
              title="Monthly revenue forecast (confirmed vs weighted pipeline)"
              rows={dashboard.charts.monthly_revenue_forecast.map(row => ({
                label: row.label, a: row.confirmed_revenue, b: row.pipeline_weighted_revenue,
              }))}
            />
            <BarChart title="Expected monthly profit"
              rows={dashboard.charts.monthly_profit.map(row => ({ label: row.label, value: row.value }))} />
            <BarChart title="Department-wise revenue"
              rows={dashboard.charts.department_revenue.map(row => ({ label: row.label, value: row.value }))} />
            <BarChart title="Monthly client payment forecast"
              rows={dashboard.charts.monthly_payments.map(row => ({ label: row.label, value: row.value }))} />
            <BarChart title="Business opportunity pipeline by stage"
              rows={dashboard.charts.pipeline_by_stage.map(row => ({ label: `${row.label} (${row.count})`, value: row.value }))} />
            <BarChart title="Available vs required manpower (shortage)" unit="count"
              rows={dashboard.charts.department_manpower.map(row => ({ label: row.label, value: row.shortage }))} />
          </div>

          <section className="prj-panel">
            <header className="prj-panel-head">
              <h3>Upcoming projects</h3>
              <span>{dashboard.upcoming_projects.length} in range</span>
            </header>
            <div className="prj-table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Opportunity</th><th>Client</th><th>Department</th><th>Stage</th>
                    <th>Value</th><th>Winning %</th><th>Weighted revenue</th>
                    <th>Start</th><th>Completion</th><th>Manpower</th><th>Review</th>
                  </tr>
                </thead>
                <tbody>
                  {dashboard.upcoming_projects.length === 0 ? (
                    <tr><td colSpan={11} className="prj-empty">No upcoming opportunities in this range.</td></tr>
                  ) : dashboard.upcoming_projects.map(row => (
                    <tr key={row.id} onClick={() => void openOpportunity(row.id)}>
                      <td><strong>{row.opportunity_code}</strong><small>{row.name}</small></td>
                      <td>{text(row.client_name)}</td>
                      <td>{text(row.department_label)}</td>
                      <td>{row.stage_label || row.stage}</td>
                      <td>{money(row.expected_value, row.currency)}{row.currency !== 'INR' && <small>{money(row.expected_value_inr)} INR</small>}</td>
                      <td>{percent(row.winning_probability)}</td>
                      <td>{money(row.weighted_revenue, row.currency)}</td>
                      <td>{date(row.expected_start_date)}</td>
                      <td>{date(row.expected_end_date)}</td>
                      <td>{number(row.required_manpower_total)}</td>
                      <td><span className="prj-status">{statusLabel(meta, row.status)}</span></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>

          <section className="prj-panel">
            <header className="prj-panel-head">
              <h3>Active projects</h3>
              <span>{dashboard.active_projects.length} in range</span>
            </header>
            <div className="prj-table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Project</th><th>Project Manager</th><th>Planned completion</th>
                    <th>Forecast completion</th><th>Progress</th><th>Planned cost</th>
                    <th>Forecast cost</th><th>Expected profit</th><th>Risk</th><th>Status</th>
                  </tr>
                </thead>
                <tbody>
                  {dashboard.active_projects.length === 0 ? (
                    <tr><td colSpan={10} className="prj-empty">No active confirmed projects in this range.</td></tr>
                  ) : dashboard.active_projects.map(row => (
                    <tr key={row.project_id} onClick={() => void openProject(row.project_id)}>
                      <td><strong>{row.project_code}</strong><small>{row.project_name}</small></td>
                      <td>{text(row.project_manager_name)}</td>
                      <td>{date(row.planned_end_date)}</td>
                      <td>{date(row.forecast_end_date)}</td>
                      <td>{percent(row.progress_percent)}</td>
                      <td>{money(row.baseline_cost, row.currency || 'INR')}</td>
                      <td>{money(row.cost_at_completion, row.currency || 'INR')}</td>
                      <td>{money(row.final_profit, row.currency || 'INR')}</td>
                      <td><RiskChips flags={row.risk_flags} /></td>
                      <td>{text(row.current_status)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>

          <section className="prj-panel">
            <header className="prj-panel-head">
              <h3>Completed projects</h3>
              <span>{dashboard.completed_projects.length} recently completed</span>
            </header>
            <div className="prj-table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Project</th><th>Client</th><th>Completion</th><th>Projected days</th>
                    <th>Actual days</th><th>Projected profit</th><th>Actual profit</th>
                    <th>Variance</th><th>Delivery (days)</th>
                  </tr>
                </thead>
                <tbody>
                  {dashboard.completed_projects.length === 0 ? (
                    <tr><td colSpan={9} className="prj-empty">No completed projects recorded for this range.</td></tr>
                  ) : dashboard.completed_projects.map(row => (
                    <tr key={row.project_id} onClick={() => void openProject(row.project_id)}>
                      <td><strong>{row.project_code}</strong><small>{row.project_name}</small></td>
                      <td>{text(row.client_name)}</td>
                      <td>{date(row.actual_completion_date)}</td>
                      <td>{text(row.projected_duration_days)}</td>
                      <td>{text(row.actual_duration_days)}</td>
                      <td>{money(row.projected_profit, 'INR')}</td>
                      <td>{money(row.actual_profit, 'INR')}</td>
                      <td>{money(row.profit_variance, 'INR')}</td>
                      <td>{text(row.delivery_performance_days)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>

          <p className="prj-note">{dashboard.notes.join(' ')}</p>
        </>
      ) : null}

      {tab === 'business' ? (
        <section className="prj-panel">
          <header className="prj-panel-head">
            <h3>Business projections</h3>
            <div className="prj-inline">
              <input placeholder="Search opportunity, client" value={search}
                onChange={event => setSearch(event.target.value)} />
              <button className="prj-secondary" type="button"
                onClick={() => void run(async () => {
                  setOpportunities(await fetchOpportunities(query, search))
                })}>
                Search
              </button>
              <label className="prj-inline-check">
                <input type="checkbox" checked={includeCompleted}
                  onChange={event => setIncludeCompleted(event.target.checked)} />
                Include closed
              </label>
            </div>
          </header>
          <div className="prj-table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Opportunity</th><th>Client</th><th>Department</th><th>Type</th>
                  <th>Stage</th><th>Value</th><th>Winning %</th><th>Weighted</th>
                  <th>Start</th><th>Review</th><th>Linked project</th>
                </tr>
              </thead>
              <tbody>
                {(opportunities?.items || []).length === 0 ? (
                  <tr><td colSpan={11} className="prj-empty">No business projections found.</td></tr>
                ) : (opportunities?.items || []).map(row => (
                  <tr key={row.id} onClick={() => void openOpportunity(row.id)}>
                    <td><strong>{row.opportunity_code}</strong><small>{row.name}</small></td>
                    <td>{text(row.client_name)}</td>
                    <td>{text(row.department_label)}</td>
                    <td>{row.project_type.replace('_', ' ')}</td>
                    <td>{row.stage_label || row.stage}</td>
                    <td>{money(row.expected_value, row.currency)}{row.currency !== 'INR' && <small>{money(row.expected_value_inr)} INR</small>}</td>
                    <td>{percent(row.winning_probability)}</td>
                    <td>{money(row.weighted_revenue, row.currency)}</td>
                    <td>{date(row.expected_start_date)}</td>
                    <td><span className="prj-status">{statusLabel(meta, row.status)}</span></td>
                    <td>{row.linked_project_id ? `#${row.linked_project_id}` : '—'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      ) : null}

      {(tab === 'projects' || tab === 'compare') ? (
        <section className="prj-panel">
          <header className="prj-panel-head">
            <h3>{tab === 'compare' ? 'Select a project to compare' : 'Project projections'}</h3>
            <label className="prj-inline-check">
              <input type="checkbox" checked={includeCompleted}
                onChange={event => setIncludeCompleted(event.target.checked)} />
              Show completed projects
            </label>
          </header>
          <div className="prj-table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Project</th><th>Client</th><th>Manager</th><th>Planned end</th>
                  <th>Forecast end</th><th>Progress</th><th>Value</th><th>Cost at completion</th>
                  <th>Profit</th><th>Risk</th>
                </tr>
              </thead>
              <tbody>
                {(projects?.items || []).length === 0 ? (
                  <tr><td colSpan={10} className="prj-empty">No project projections available.</td></tr>
                ) : (projects?.items || []).map(row => (
                  <tr key={row.project_id} onClick={() => void openProject(row.project_id)}>
                    <td><strong>{row.project_code}</strong><small>{row.project_name}</small></td>
                    <td>{text(row.client_name)}</td>
                    <td>{text(row.project_manager_name)}</td>
                    <td>{date(row.planned_end_date)}</td>
                    <td>{date(row.forecast_end_date)}</td>
                    <td>{percent(row.progress_percent)}</td>
                    <td>{money(row.value, row.currency || 'INR')}</td>
                    <td>{money(row.cost_at_completion, row.currency || 'INR')}</td>
                    <td>{money(row.final_profit, row.currency || 'INR')}</td>
                    <td><RiskChips flags={row.risk_flags} /></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      ) : null}

      {tab === 'financial' && financial ? (
        <>
          <div className="prj-kpis">
            <KpiCard label="Confirmed project revenue" value={money(financial.revenue.confirmed_project_revenue as number | null)} />
            <KpiCard label="Unconfirmed opportunity value" value={money(financial.revenue.unconfirmed_opportunity_value as number | null)} />
            <KpiCard label="Weighted opportunity revenue" value={money(financial.revenue.probability_weighted_opportunity_revenue as number | null)} />
            <KpiCard label="Actual invoiced" value={money(financial.revenue.actual_invoiced_revenue as number | null)} />
            <KpiCard label="Payments received" value={money(financial.revenue.actual_payments_received as number | null)} />
            <KpiCard label="Outstanding receivables" value={money(financial.revenue.outstanding_receivables as number | null)} />
            <KpiCard label="Estimated cost at completion" value={money(financial.costs.estimated_cost_at_completion as number | null)} />
            <KpiCard label="Actual cost incurred" value={money(financial.costs.actual_cost_incurred as number | null)} />
            <KpiCard label="Estimated remaining cost" value={money(financial.costs.estimated_remaining_cost as number | null)} />
            <KpiCard label="Forecast final profit" value={money(financial.profit.forecast_final_profit as number | null)} />
            <KpiCard label="Forecast final margin" value={percent(financial.profit.forecast_final_profit_margin as number | null)} />
          </div>
          <section className="prj-panel">
            <header className="prj-panel-head"><h3>Cost by category</h3></header>
            <div className="prj-table-wrap">
              <table>
                <thead><tr><th>Category</th><th>Approved amount</th></tr></thead>
                <tbody>
                  {financial.costs.by_category.length === 0 ? (
                    <tr><td colSpan={2} className="prj-empty">No approved project expenses recorded.</td></tr>
                  ) : financial.costs.by_category.map(row => (
                    <tr key={row.category}><td>{row.category}</td><td>{money(row.amount)}</td></tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
          <BarChart title="Monthly invoicing vs payments"
            rows={financial.monthly.map(row => ({ label: row.label, value: row.invoicing }))} />
          <p className="prj-note">{financial.notes.join(' ')}</p>
        </>
      ) : null}

      {tab === 'manpower' && manpower ? (
        <>
          <div className="prj-kpis">
            <KpiCard label="Active employees" value={number(manpower.totals.total_employees)} />
            <KpiCard label="Available now" value={number(manpower.totals.available)} />
            <KpiCard label="Allocated" value={number(manpower.totals.allocated)} />
            <KpiCard label="Required (scenario)" value={number(manpower.totals.required)} />
            <KpiCard label="Shortage" value={number(manpower.totals.shortage)} />
            <KpiCard label="Overallocated employees" value={number(manpower.totals.overallocated_employees)} />
          </div>
          <div className="prj-inline prj-scenario">
            {(['confirmed', 'weighted', 'all'] as Scenario[]).map(value => (
              <button key={value} type="button"
                className={manpowerScenario === value ? 'primary-button' : 'prj-secondary'}
                onClick={() => setManpowerScenario(value)}>
                {value === 'confirmed' ? 'Confirmed only' : value === 'weighted' ? 'Confirmed + weighted' : 'All opportunities'}
              </button>
            ))}
          </div>
          <section className="prj-panel">
            <header className="prj-panel-head"><h3>Department manpower dashboard</h3></header>
            <div className="prj-table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Department</th><th>Employees</th><th>Allocated</th><th>Available</th>
                    <th>Pipeline demand</th><th>Required</th><th>Shortage</th>
                    <th>Peak shortage</th><th>Surplus</th><th>Utilization</th>
                  </tr>
                </thead>
                <tbody>
                  {manpower.departments.map(row => (
                    <tr key={row.department_code}>
                      <td>{row.department_label}</td>
                      <td>{row.total_employees}</td>
                      <td>{row.allocated}</td>
                      <td>{row.available}</td>
                      <td>{row.pipeline_required}</td>
                      <td>{row.required}</td>
                      <td className={row.shortage > 0 ? 'prj-danger' : ''}>{row.shortage}</td>
                      <td>{row.peak_shortage}</td>
                      <td>{row.surplus}</td>
                      <td>{percent(row.utilization_percent)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
          <BarChart title="Available vs required manpower (required headcount)" unit="count"
            rows={manpower.departments.map(row => ({ label: row.department_label, value: row.required }))} />
          {manpower.overallocated.length ? (
            <section className="prj-panel">
              <header className="prj-panel-head"><h3>Overallocated employees</h3></header>
              <div className="prj-table-wrap">
                <table>
                  <thead><tr><th>Employee</th><th>Department</th><th>Concurrent projects</th><th>Month</th></tr></thead>
                  <tbody>
                    {manpower.overallocated.map(row => (
                      <tr key={`${row.user_id}-${row.month}`}>
                        <td>{row.employee_name}</td><td>{row.department_label}</td>
                        <td>{row.concurrent_projects}</td><td>{row.month}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </section>
          ) : null}
          <p className="prj-note">{manpower.note}</p>
        </>
      ) : null}

      {tab === 'payments' && payments ? (
        <>
          <div className="prj-kpis">
            <KpiCard label="Expected this month" value={money(payments.totals.expected_payments_this_month)} />
            <KpiCard label="Expected next month" value={money(payments.totals.expected_payments_next_month)} />
            <KpiCard label="Weighted potential inflow" value={money(payments.totals.weighted_potential_inflow)} />
            <KpiCard label="Overdue payments" value={number(payments.totals.overdue_payment_count)} />
            <KpiCard label="Overdue amount" value={money(payments.totals.overdue_amount)} />
          </div>
          <BarChart title="Monthly cash inflow forecast"
            rows={payments.monthly.map(row => ({ label: row.label, value: row.confirmed_receivable }))} />
          <section className="prj-panel">
            <header className="prj-panel-head"><h3>Actual invoice balances</h3></header>
            <div className="prj-table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Invoice</th><th>Project</th><th>Due date</th><th>Amount</th>
                    <th>Received</th><th>Outstanding</th><th>Overdue</th>
                  </tr>
                </thead>
                <tbody>
                  {payments.invoices.length === 0 ? (
                    <tr><td colSpan={7} className="prj-empty">No invoices recorded for these projects.</td></tr>
                  ) : payments.invoices.map((row, index) => (
                    <tr key={`${row.invoice_id}-${index}`}>
                      <td>{text(row.invoice_number)}</td>
                      <td>{text(row.project_name)}</td>
                      <td>{date(row.due_date)}</td>
                      <td>{money(row.amount as number | null)}</td>
                      <td>{money(row.received as number | null)}</td>
                      <td>{money(row.outstanding as number | null)}</td>
                      <td>{row.overdue ? 'Yes' : 'No'}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
          <p className="prj-note">{payments.notes.join(' ')}</p>
        </>
      ) : null}

      {tab === 'history' && history ? (
        <>
          <section className="prj-panel">
            <header className="prj-panel-head">
              <h3>Completed and closed projects</h3>
              <select value={historyPeriod} onChange={event => setHistoryPeriod(event.target.value)}>
                <option value="recent">Recent (120 days)</option>
                <option value="this_month">Completed this month</option>
                <option value="last_month">Completed last month</option>
                <option value="this_quarter">Completed this quarter</option>
                <option value="this_fy">Completed this financial year</option>
                <option value="custom">Custom date range</option>
              </select>
            </header>
            <div className="prj-table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Project</th><th>Client</th><th>Completion</th><th>Projected profit</th>
                    <th>Actual profit</th><th>Margin</th><th>Variance</th><th>Delivery (days)</th>
                  </tr>
                </thead>
                <tbody>
                  {history.completed_projects.length === 0 ? (
                    <tr><td colSpan={8} className="prj-empty">No completed projects for this period.</td></tr>
                  ) : history.completed_projects.map(row => (
                    <tr key={row.project_id} onClick={() => void openProject(row.project_id)}>
                      <td><strong>{row.project_code}</strong><small>{row.project_name}</small></td>
                      <td>{text(row.client_name)}</td>
                      <td>{date(row.actual_completion_date)}</td>
                      <td>{money(row.projected_profit)}</td>
                      <td>{money(row.actual_profit)}</td>
                      <td>{percent(row.actual_profit_margin)}</td>
                      <td>{money(row.profit_variance)}</td>
                      <td>{text(row.delivery_performance_days)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
          <section className="prj-panel">
            <header className="prj-panel-head"><h3>Lost and cancelled opportunities</h3></header>
            <div className="prj-table-wrap">
              <table>
                <thead>
                  <tr><th>Opportunity</th><th>Client</th><th>Stage</th><th>Value</th><th>Status</th><th>Updated</th></tr>
                </thead>
                <tbody>
                  {history.lost_or_cancelled.length === 0 ? (
                    <tr><td colSpan={6} className="prj-empty">No lost or cancelled opportunities in this period.</td></tr>
                  ) : history.lost_or_cancelled.map(row => (
                    <tr key={row.id} onClick={() => void openOpportunity(row.id)}>
                      <td><strong>{row.opportunity_code}</strong><small>{row.name}</small></td>
                      <td>{text(row.client_name)}</td>
                      <td>{row.stage_label || row.stage}</td>
                      <td>{money(row.expected_value, row.currency)}{row.currency !== 'INR' && <small>{money(row.expected_value_inr)} INR</small>}</td>
                      <td>{statusLabel(meta, row.status)}</td>
                      <td>{date(row.updated_at)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
          <section className="prj-panel">
            <header className="prj-panel-head"><h3>Estimation accuracy</h3></header>
            <div className="prj-kpis prj-kpis-tight">
              <KpiCard label="Completed projects" value={number(history.accuracy.completed_count)} />
              <KpiCard label="Cost underestimated" value={number(history.accuracy.cost_underestimated_count)} />
              <KpiCard label="Late deliveries" value={number(history.accuracy.late_delivery_count)} />
              <KpiCard label="Average actual margin" value={percent(history.accuracy.average_actual_margin)} />
            </div>
          </section>
        </>
      ) : null}

      {tab === 'reports' && meta ? (
        <section className="prj-panel">
          <header className="prj-panel-head"><h3>Reports and exports</h3></header>
          <p className="prj-note">
            Exports respect the selected filters and your role. Financial reports are available
            only to authorized roles.
          </p>
          <div className="prj-report-grid">
            {REPORT_OPTIONS.filter(option => !option.financial || meta.company_financial_access).map(option => (
              <article key={option.key} className="prj-report">
                <strong>{option.label}</strong>
                <div className="prj-inline">
                  {option.project ? (
                    <select value={reportProjectId} onChange={event => setReportProjectId(event.target.value)}>
                      <option value="">Select project</option>
                      {(projects?.items || []).map(row => (
                        <option key={row.project_id} value={row.project_id}>{row.project_name}</option>
                      ))}
                    </select>
                  ) : null}
                  <button className="prj-secondary" type="button" onClick={() => void download(option.key, 'xlsx')}>
                    Excel
                  </button>
                  <button className="prj-secondary" type="button" onClick={() => void download(option.key, 'pdf')}>
                    PDF
                  </button>
                </div>
              </article>
            ))}
          </div>
        </section>
      ) : null}

      {selectedOpportunity ? (
        <div className="prj-drawer-backdrop" onClick={() => setSelectedOpportunity(null)}>
          <aside className="prj-drawer" onClick={event => event.stopPropagation()}>
            <header className="prj-drawer-head">
              <div>
                <span className="prj-eyebrow">{selectedOpportunity.opportunity_code}</span>
                <h2>{selectedOpportunity.name}</h2>
                <span className="prj-status">{statusLabel(meta, selectedOpportunity.status)}</span>
              </div>
              <button type="button" className="prj-close" onClick={() => setSelectedOpportunity(null)}>×</button>
            </header>

            <section className="prj-drawer-section">
              <h3>Summary</h3>
              {selectedOpportunity.can_edit && <button type="button" className="prj-secondary"
                onClick={() => startEdit(selectedOpportunity)}>Edit opportunity</button>}
              <dl className="prj-details">
                <div><dt>Client</dt><dd>{text(selectedOpportunity.client_name)}</dd></div>
                <div><dt>Department</dt><dd>{text(selectedOpportunity.department_label)}</dd></div>
                <div><dt>Type</dt><dd>{selectedOpportunity.project_type.replace('_', ' ')}</dd></div>
                <div><dt>Stage</dt><dd>{selectedOpportunity.stage_label || selectedOpportunity.stage}</dd></div>
                <div><dt>Project Manager</dt><dd>{text(selectedOpportunity.project_manager_name)}</dd></div>
                {!isBd && <>
                  <div><dt>Expected start</dt><dd>{date(selectedOpportunity.expected_start_date)}</dd></div>
                  <div><dt>Expected end</dt><dd>{date(selectedOpportunity.expected_end_date)}</dd></div>
                  <div><dt>Expected delivery</dt><dd>{date(selectedOpportunity.expected_delivery_date)}</dd></div>
                  <div><dt>Duration</dt><dd>{selectedOpportunity.estimated_duration_days ?? '—'} days</dd></div>
                </>}
                <div><dt>Expected value</dt><dd>{money(selectedOpportunity.expected_value, selectedOpportunity.currency)}</dd></div>
                <div><dt>Value in INR</dt><dd>{money(selectedOpportunity.expected_value_inr)} {selectedOpportunity.fx_locked ? '(locked)' : selectedOpportunity.fx_stale ? '(rate unavailable or stale)' : ''}</dd></div>
                <div><dt>Created by</dt><dd>{text(selectedOpportunity.created_by_name)} ({text(selectedOpportunity.origin_role)})</dd></div>
                <div><dt>PM estimation</dt><dd>{selectedOpportunity.pm_estimation_completed_at ? 'Completed' : 'Pending'}</dd></div>
                <div><dt>Execution cost</dt><dd>{money(selectedOpportunity.execution_cost_total, selectedOpportunity.currency)}</dd></div>
                <div><dt>Expected profit</dt><dd>{money(selectedOpportunity.expected_profit, selectedOpportunity.currency)}</dd></div>
                <div><dt>Profit margin</dt><dd>{percent(selectedOpportunity.expected_profit_margin)}</dd></div>
                <div><dt>Winning probability</dt><dd>{percent(selectedOpportunity.winning_probability)}</dd></div>
                <div><dt>Weighted revenue</dt><dd>{money(selectedOpportunity.weighted_revenue, selectedOpportunity.currency)}</dd></div>
                <div><dt>Weighted profit</dt><dd>{money(selectedOpportunity.weighted_profit, selectedOpportunity.currency)}</dd></div>
                <div><dt>Revision</dt><dd>v{selectedOpportunity.revision_number}</dd></div>
              </dl>
              {selectedOpportunity.cost_source === 'components' ? (
                <p className="prj-note">Execution cost is the sum of the cost components.</p>
              ) : null}
            </section>

            <section className="prj-drawer-section">
              <h3>Winning probability</h3>
              <div className="prj-inline">
                <input type="number" min={0} max={100} defaultValue={selectedOpportunity.winning_probability ?? ''}
                  onBlur={event => {
                    if (event.target.value !== String(selectedOpportunity.winning_probability ?? '')) {
                      void submitProbability(event.target.value)
                    }
                  }} />
                <span>% (suggested {selectedOpportunity.suggested_probability ?? 0}%)</span>
              </div>
            </section>

            {technical && (
            <section className="prj-drawer-section">
              <h3>Manpower requirements</h3>
              <div className="prj-table-wrap">
                <table>
                  <thead><tr><th>Department</th><th>Role</th><th>Count</th><th>Hours</th></tr></thead>
                  <tbody>
                    {selectedOpportunity.manpower.length === 0 ? (
                      <tr><td colSpan={4} className="prj-empty">No manpower estimate yet.</td></tr>
                    ) : selectedOpportunity.manpower.map((row, index) => (
                      <tr key={`${row.department_code}-${index}`}>
                        <td>
                          <select value={row.department_code}
                            onChange={event => updateManpowerRow(index, { department_code: event.target.value })}>
                            {meta?.departments.map(dept => (
                              <option key={dept.code} value={dept.code}>{dept.label}</option>
                            ))}
                          </select>
                        </td>
                        <td>
                          <input value={row.role_title || ''} placeholder="Role"
                            onChange={event => updateManpowerRow(index, { role_title: event.target.value })} />
                        </td>
                        <td>
                          <input type="number" min={0} value={row.employee_count}
                            onChange={event => updateManpowerRow(index, { employee_count: Number(event.target.value) || 0 })} />
                        </td>
                        <td>
                          <input type="number" min={0} value={row.required_hours ?? ''}
                            onChange={event => updateManpowerRow(index, { required_hours: numericOrNull(event.target.value) })} />
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              {selectedOpportunity.can_edit ? (
                <div className="prj-inline">
                  <button className="prj-secondary" type="button" onClick={addDetailManpower}>Add row</button>
                  <button className="primary-button" type="button" onClick={() => void submitManpower()}>Save manpower</button>
                </div>
              ) : null}
            </section>
            )}

            <section className="prj-drawer-section">
              <h3>Billing and payment milestones</h3>
              <div className="prj-table-wrap">
                <table>
                  <thead><tr><th>Kind</th><th>Label</th><th>Amount</th><th>Expected date</th></tr></thead>
                  <tbody>
                    {selectedOpportunity.milestones.length === 0 ? (
                      <tr><td colSpan={4} className="prj-empty">No milestones.</td></tr>
                    ) : selectedOpportunity.milestones.map(row => (
                      <tr key={`${row.kind}-${row.sequence}`}>
                        <td>{row.kind}</td><td>{text(row.label)}</td>
                        <td>{money(row.expected_amount, selectedOpportunity.currency)}</td>
                        <td>{date(row.expected_date)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              {canReview ? (
                <button className="prj-secondary" type="button"
                  onClick={() => void run(async () => {
                    const updated = await saveMilestones(selectedOpportunity.id,
                      selectedOpportunity.milestones.map((row, index) => ({
                        kind: row.kind, sequence: index + 1, label: row.label,
                        expected_amount: row.expected_amount, expected_date: row.expected_date,
                        payment_terms_days: row.payment_terms_days,
                      })))
                    setSelectedOpportunity(updated)
                    notify('Milestones saved.')
                  })}>
                  Save milestones
                </button>
              ) : null}
            </section>

            <section className="prj-drawer-section">
              <h3>Review actions</h3>
              <div className="prj-actions">
                {selectedOpportunity.can_edit && ['draft', 'correction_requested', 'on_hold'].includes(selectedOpportunity.status) ? (
                  <button className="primary-button" type="button" onClick={() => void applyWorkflow('submit')}>
                    Submit for review
                  </button>
                ) : null}
                {technical && selectedOpportunity.can_edit && selectedOpportunity.status === 'submitted' ? (
                  <button className="primary-button" type="button" onClick={() => void applyWorkflow('start_pm_estimation')}>
                    Start PM estimation
                  </button>
                ) : null}
                {technical && selectedOpportunity.can_edit && selectedOpportunity.status === 'pm_estimation' ? (
                  <button className="primary-button" type="button" onClick={() => void applyWorkflow('pm_estimation_complete')}>
                    Complete PM estimation
                  </button>
                ) : null}
                {role === 'finance' && selectedOpportunity.status === 'finance_estimation' ? (
                  <button className="primary-button" type="button" onClick={() => void applyWorkflow('finance_estimation_complete')}>
                    Complete Finance estimation
                  </button>
                ) : null}
                {['bd', 'management', 'admin', 'software_team'].includes(role) && selectedOpportunity.status === 'bd_review' ? (
                  <button className="primary-button" type="button" onClick={() => void applyWorkflow('bd_review_approve')}>
                    Approve (BD Manager)
                  </button>
                ) : null}
                {['management', 'admin', 'software_team'].includes(role) && selectedOpportunity.status === 'management_review' ? (
                  <button className="primary-button" type="button" onClick={() => void applyWorkflow('management_approve')}>
                    Approve (Management)
                  </button>
                ) : null}
                {canReview && !['confirmed', 'lost', 'cancelled'].includes(selectedOpportunity.status) ? (
                  <>
                    <button className="prj-secondary" type="button" onClick={() => void applyWorkflow('request_correction')}>
                      Request correction
                    </button>
                    <button className="prj-secondary" type="button" onClick={() => void applyWorkflow('place_on_hold')}>
                      Place on hold
                    </button>
                    <button className="prj-secondary" type="button" onClick={() => void applyWorkflow('mark_lost')}>
                      Mark lost
                    </button>
                    <button className="prj-secondary" type="button" onClick={() => void applyWorkflow('mark_cancelled')}>
                      Cancel
                    </button>
                  </>
                ) : null}
              </div>
              {canLink && !selectedOpportunity.linked_project_id && selectedOpportunity.status === 'approved' ? (
                <div className="prj-inline">
                  <select value={linkProjectId} onChange={event => setLinkProjectId(event.target.value)}>
                    <option value="">Select confirmed project</option>
                    {linkableProjects.map(project => (
                      <option key={project.id} value={project.id}>
                        {project.project_code} · {project.project_name}
                      </option>
                    ))}
                  </select>
                  <button className="primary-button" type="button" onClick={() => void submitLinkProject()}>
                    Link confirmed project
                  </button>
                </div>
              ) : null}
              {selectedOpportunity.linked_project_id ? (
                <p className="prj-note">Linked to Finance project #{selectedOpportunity.linked_project_id}. The opportunity is confirmed and no longer counted as pipeline revenue.</p>
              ) : null}
            </section>

            <section className="prj-drawer-section">
              <h3>Revision history</h3>
              <ol className="prj-revisions">
                {(selectedOpportunity.revisions || []).map(revision => (
                  <li key={revision.id}>
                    <strong>{revision.action.replace(/_/g, ' ')}</strong>
                    <span>v{revision.revision_number} · {revision.actor_name || 'System'} · {date(revision.created_at)}</span>
                    {revision.comments ? <p>{revision.comments}</p> : null}
                  </li>
                ))}
              </ol>
            </section>
          </aside>
        </div>
      ) : null}

      {selectedProject ? (
        <div className="prj-drawer-backdrop" onClick={() => setSelectedProject(null)}>
          <aside className="prj-drawer" onClick={event => event.stopPropagation()}>
            <header className="prj-drawer-head">
              <div>
                <span className="prj-eyebrow">{selectedProject.project.project_code}</span>
                <h2>{selectedProject.project.project_name}</h2>
                <RiskChips flags={selectedProject.risk_flags} />
              </div>
              <button type="button" className="prj-close" onClick={() => setSelectedProject(null)}>×</button>
            </header>

            <section className="prj-drawer-section">
              <h3>Project overview</h3>
              <dl className="prj-details">
                <div><dt>Client</dt><dd>{text(selectedProject.project.client_name)}</dd></div>
                <div><dt>Manager</dt><dd>{text(selectedProject.project.project_manager_name)}</dd></div>
                <div><dt>Planned end</dt><dd>{date(selectedProject.project.planned_end_date)}</dd></div>
                <div><dt>Forecast end</dt><dd>{date(selectedProject.project.forecast_end_date)}</dd></div>
                <div><dt>Actual completion</dt><dd>{date(selectedProject.project.actual_completion_date)}</dd></div>
                <div><dt>Progress</dt><dd>{percent(selectedProject.project.progress_percent)}</dd></div>
                <div><dt>Confirmed revenue</dt><dd>{money(selectedProject.financial.confirmed_revenue)}</dd></div>
                <div><dt>Cost at completion</dt><dd>{money(selectedProject.financial.cost_at_completion)}</dd></div>
                <div><dt>Forecast profit</dt><dd>{money(selectedProject.financial.final_profit)}</dd></div>
                <div><dt>Forecast margin</dt><dd>{percent(selectedProject.financial.final_profit_margin)}</dd></div>
              </dl>
              {selectedProject.data_notes.map(note => <p className="prj-note" key={note}>{note}</p>)}
            </section>

            <section className="prj-drawer-section">
              <h3>Projected vs actual</h3>
              <div className="prj-table-wrap">
                <table>
                  <thead><tr><th>Parameter</th><th>Original</th><th>Latest</th><th>Actual</th><th>Variance</th></tr></thead>
                  <tbody>
                    {selectedProject.comparison.map((row: ComparisonRow) => (
                      <tr key={row.parameter}>
                        <td>{row.parameter}</td>
                        <td>{row.unit === 'currency' ? money(row.original as number | null)
                          : row.unit === 'percent' ? percent(row.original as number | null)
                            : text(row.original)}</td>
                        <td>{row.unit === 'currency' ? money(row.latest as number | null)
                          : row.unit === 'percent' ? percent(row.latest as number | null)
                            : text(row.latest)}</td>
                        <td>{row.unit === 'currency' ? money(row.actual as number | null)
                          : row.unit === 'percent' ? percent(row.actual as number | null)
                            : text(row.actual)}</td>
                        <td>{text(row.variance)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </section>

            {(isPm || ['management', 'admin', 'software_team', 'finance'].includes(role)) ? (
              <section className="prj-drawer-section">
                <h3>Save project forecast</h3>
                <div className="prj-form-grid">
                  {([
                    ['planned_revenue', 'Planned revenue'],
                    ['planned_execution_cost', 'Planned execution cost'],
                    ['planned_duration_days', 'Planned duration (days)'],
                    ['planned_manpower_count', 'Planned manpower'],
                    ['planned_production_hours', 'Planned production hours'],
                    ['planned_qc_hours', 'Planned QC hours'],
                    ['planned_qa_hours', 'Planned QA hours'],
                    ['planned_rework_hours', 'Rework allowance (hours)'],
                  ] as Array<[string, string]>).map(([key, label]) => (
                    <label key={key}>
                      <span>{label}</span>
                      <input type="number" min={0} value={forecastDraft[key] || ''}
                        onChange={event => setForecastDraft({ ...forecastDraft, [key]: event.target.value })} />
                    </label>
                  ))}
                  <label>
                    <span>Planned delivery date</span>
                    <input type="date" value={forecastDraft.planned_delivery_date || ''}
                      onChange={event => setForecastDraft({ ...forecastDraft, planned_delivery_date: event.target.value })} />
                  </label>
                  <label className="prj-span-2">
                    <span>Revision reason</span>
                    <input value={forecastDraft.revision_reason || ''}
                      onChange={event => setForecastDraft({ ...forecastDraft, revision_reason: event.target.value })} />
                  </label>
                </div>
                <button className="primary-button" type="button" onClick={() => void submitForecast()}>
                  Save forecast version
                </button>
              </section>
            ) : null}

            <section className="prj-drawer-section">
              <h3>Actual hours</h3>
              {selectedProject.actual.hours ? (
                <dl className="prj-details">
                  <div><dt>Production</dt><dd>{number(selectedProject.actual.hours.production_hours)}</dd></div>
                  <div><dt>QC</dt><dd>{number(selectedProject.actual.hours.qc_hours)}</dd></div>
                  <div><dt>QA</dt><dd>{number(selectedProject.actual.hours.qa_hours)}</dd></div>
                  <div><dt>Reportable</dt><dd>{number(selectedProject.actual.hours.reportable_hours)}</dd></div>
                </dl>
              ) : <p className="prj-note">Actual hours are not available for this project.</p>}
            </section>

            <section className="prj-drawer-section">
              <h3>Forecast history</h3>
              <ol className="prj-revisions">
                {selectedProject.forecast_history.map(version => (
                  <li key={String(version.id)}>
                    <strong>v{String(version.version)}{version.is_baseline ? ' (baseline)' : ''}</strong>
                    <span>
                      Revenue {money(version.planned_revenue as number | null)} ·
                      Cost {money(version.planned_execution_cost as number | null)} ·
                      Delivery {date(version.planned_delivery_date)}
                    </span>
                    {version.revision_reason ? <p>{String(version.revision_reason)}</p> : null}
                  </li>
                ))}
              </ol>
            </section>
          </aside>
        </div>
      ) : null}

      {formOpen ? (
        <div className="prj-drawer-backdrop" onClick={closeForm}>
          <aside className="prj-drawer prj-drawer-wide" onClick={event => event.stopPropagation()}>
            <header className="prj-drawer-head">
              <div>
                <span className="prj-eyebrow">Business projections</span>
                <h2>{editing ? 'Edit opportunity' : 'Register an upcoming opportunity'}</h2>
              </div>
              <button type="button" className="prj-close" onClick={closeForm}>×</button>
            </header>
            <div className="prj-form-grid">
              <label className="prj-span-2">
                <span>Opportunity name *</span>
                <input value={form.name} onChange={event => setForm({ ...form, name: event.target.value })} />
              </label>
              <label><span>Expected project name</span>
                <input value={form.expected_project_name}
                  onChange={event => setForm({ ...form, expected_project_name: event.target.value })} /></label>
              <label><span>Existing BD opportunity</span>
                <select value={form.bd_opportunity_id}
                  onChange={event => setForm({ ...form, bd_opportunity_id: event.target.value })}>
                  <option value="">None (manual registration)</option>
                  {bdOptions.map(option => (
                    <option key={option.id} value={option.id}>{option.opportunity_code} · {option.title}</option>
                  ))}
                </select></label>
              <label><span>Existing client</span>
                <select value={form.client_id}
                  onChange={event => {
                    const id = Number(event.target.value)
                    resetClientLookup()
                    if (id) {
                      const option = clientOptions.find(c => c.id === id)
                      if (option) void chooseClient(option)
                    } else {
                      setClientSearchEnabled(false)
                      setForm(old => ({ ...old, client_id: '', is_existing_client: false }))
                    }
                  }}>
                  <option value="">{form.is_existing_client && !form.client_id ? 'Existing client (previous opportunity)' : 'New / not in Client Master'}</option>
                  {clientOptions.map(option => (
                    <option key={option.id} value={option.id}>{option.client_code} · {option.client_name}</option>
                  ))}
                </select></label>
              <label><span>Client name</span>
                <input value={form.client_name} onChange={event => {
                  resetClientLookup(); setClientSearchEnabled(true)
                  setForm(old => ({ ...old, client_name: event.target.value, client_id: '', is_existing_client: false }))
                }} /></label>
              {form.is_existing_client && !clientMatch && !clientSearching &&
                <p className="prj-note prj-span-2" role="status">Existing client selected: {form.client_name}</p>}
              {clientSearching && <p className="prj-note prj-span-2" role="status">Searching client history…</p>}
              {!form.is_existing_client && clientSearchEnabled && form.client_name.trim().length >= 2 &&
                !clientSearching && !clientMatch && !clientLookupError && (
                <div className="prj-span-2 prj-note" role="status">
                  {clientResults.length ? 'Existing client matches:' : 'No existing client found. You can continue with a new opportunity.'}
                  {clientResults.map(c =>
                    <button type="button" key={`${c.source}-${c.id}`} className="prj-secondary" onClick={() => void chooseClient(c)}>
                      {c.source === 'master' ? c.client_code : 'Previous opportunity'} · {c.client_name} — Auto Fill
                    </button>)}
                </div>
              )}
              {clientLookupError && <p className="prj-note prj-span-2" role="alert">{clientLookupError}</p>}
              {clientMatch && (
                <div className="prj-span-2 prj-panel" role="group" aria-label="Existing client found">
                  <h3>Existing client found</h3>
                  <p>{clientMatch.client_code || 'Previous opportunity'} · {clientMatch.client_name} · {clientMatch.country || '—'}</p>
                  <p>Client source: {clientMatch.source_person_name || '—'}</p>
                  <strong>Previous projects</strong>
                  {clientMatch.projects.length ? <ul>{clientMatch.projects.map(p => <li key={p.id}>{p.project_code} · {p.project_name}</li>)}</ul> : <p>None recorded.</p>}
                  <strong>Previous opportunities</strong>
                  {clientMatch.opportunities.length ? <ul>{clientMatch.opportunities.map(p => <li key={p.id}>{p.name} · {p.stage} · {money(p.expected_value, p.currency)}{p.project_location ? ` · ${p.project_location}` : ''}</li>)}</ul> : <p>None recorded.</p>}
                  <button type="button" className="primary-button" onClick={() => {
                    const match = clientMatch
                    // A previous opportunity ID is never a Client Master ID.
                    if (match.source === 'master') setClientOptions(old => old.some(c => c.id === match.id) ? old : [...old, match])
                    setForm(old => ({ ...old, client_id: match.source === 'master' ? String(match.id) : '', client_name: match.client_name,
                      country: match.country || old.country, is_existing_client: true,
                      client_organization: match.client_organization || match.client_name }))
                    resetClientLookup(); setClientSearchEnabled(false)
                  }}>Auto Fill</button>
                  <button type="button" className="prj-secondary" onClick={() => setClientMatch(null)}>Cancel</button>
                </div>
              )}
              <label><span>Country</span>
                <input value={form.country} onChange={event => setForm({ ...form, country: event.target.value })} /></label>
              <label><span>Location</span>
                <input value={form.project_location}
                  onChange={event => setForm({ ...form, project_location: event.target.value })} /></label>
              <label><span>Department</span>
                <select value={form.department_code}
                  onChange={event => setForm({ ...form, department_code: event.target.value })}>
                  {meta?.departments.map(dept => <option key={dept.code} value={dept.code}>{dept.label}</option>)}
                </select></label>
              <label><span>Project type</span>
                <select value={form.project_type} onChange={event => setForm({ ...form, project_type: event.target.value })}>
                  {meta?.project_types.map(type => <option key={type.code} value={type.code}>{type.label}</option>)}
                </select></label>
              <label><span>Opportunity stage</span>
                <select value={form.stage} onChange={event => setForm({ ...form, stage: event.target.value })}>
                  {meta?.stages.map(stage => <option key={stage.code} value={stage.code}
                    disabled={stage.code === 'confirmed' || (!editing?.pm_estimation_completed_at &&
                      stage.code !== form.stage && ['proposal_preparation','quotation_submitted','negotiation','awaiting_work_order'].includes(stage.code))}>{stage.label}</option>)}
                </select></label>
              {canAssign && <>
<label><span>Project Manager</span>
                <select value={form.project_manager_id}
                  onChange={event => setForm({ ...form, project_manager_id: event.target.value })}>
                  <option value="">Not assigned</option>
                  {meta?.project_managers.map(pm => <option key={pm.id} value={pm.id}>{pm.full_name}</option>)}
                </select></label>
              </>}
              <label><span>Service type</span>
                <input value={form.service_type} onChange={event => setForm({ ...form, service_type: event.target.value })} /></label>
              <label><span>Opportunity source</span>
                <input value={form.opportunity_source}
                  onChange={event => setForm({ ...form, opportunity_source: event.target.value })} /></label>
              <label><span>Expected work order</span>
                <input type="date" value={form.expected_work_order_date}
                  onChange={event => setForm({ ...form, expected_work_order_date: event.target.value })} /></label>
              {technical && <>
<label><span>Expected start</span>
                <input type="date" value={form.expected_start_date}
                  onChange={event => setForm({ ...form, expected_start_date: event.target.value })} /></label>
              <label><span>Expected end</span>
                <input type="date" value={form.expected_end_date}
                  onChange={event => setForm({ ...form, expected_end_date: event.target.value })} /></label>
              <label><span>Expected delivery</span>
                <input type="date" value={form.expected_delivery_date}
                  onChange={event => setForm({ ...form, expected_delivery_date: event.target.value })} /></label>
              </>}
              <label><span>Expected project value</span>
                <input type="number" min={0} value={form.expected_value}
                  onChange={event => setForm({ ...form, expected_value: event.target.value })} /></label>
              <label><span>Currency</span>
                <select value={form.currency} onChange={event => setForm({ ...form, currency: event.target.value })}>
                  {Array.from(new Set([...(meta?.currencies || ['INR']), form.currency])).map(code => <option key={code} value={code}>{code}</option>)}
                </select></label>
              <label><span>Expected project value (INR)</span>
                <input readOnly value={form.expected_value.trim() && rate?.currency === form.currency && rate.rate != null
                  ? new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR', minimumFractionDigits: 2 }).format(Number(form.expected_value) * rate.rate) : '—' } />
                <small>{rate?.stale ? 'Rate unavailable or stale. ' : ''}{rate?.updated_at ? `Updated ${rate.updated_at} UTC` : ''}
                  {' '}<a href="https://www.exchangerate-api.com" target="_blank" rel="noreferrer">Rates By Exchange Rate API</a></small>
              </label>
              {technical && <>
<label><span>Explicit total execution cost</span>
                <input type="number" min={0} value={form.estimated_execution_cost}
                  onChange={event => setForm({ ...form, estimated_execution_cost: event.target.value })} /></label>
              <label><span>Manpower cost</span>
                <input type="number" min={0} value={form.manpower_cost}
                  onChange={event => setForm({ ...form, manpower_cost: event.target.value })} /></label>
              <label><span>Survey cost</span>
                <input type="number" min={0} value={form.survey_cost}
                  onChange={event => setForm({ ...form, survey_cost: event.target.value })} /></label>
              <label><span>Equipment cost</span>
                <input type="number" min={0} value={form.equipment_cost}
                  onChange={event => setForm({ ...form, equipment_cost: event.target.value })} /></label>
              <label><span>Software cost</span>
                <input type="number" min={0} value={form.software_cost}
                  onChange={event => setForm({ ...form, software_cost: event.target.value })} /></label>
              <label><span>Travel and logistics</span>
                <input type="number" min={0} value={form.travel_logistics_cost}
                  onChange={event => setForm({ ...form, travel_logistics_cost: event.target.value })} /></label>
              <label><span>Subcontracting</span>
                <input type="number" min={0} value={form.subcontracting_cost}
                  onChange={event => setForm({ ...form, subcontracting_cost: event.target.value })} /></label>
              <label><span>Other expenses</span>
                <input type="number" min={0} value={form.other_cost}
                  onChange={event => setForm({ ...form, other_cost: event.target.value })} /></label>
              </>}
              <label><span>Winning probability (%)</span>
                <input type="number" min={0} max={100} value={form.winning_probability}
                  onChange={event => setForm({ ...form, winning_probability: event.target.value })} /></label>
              <label className="prj-span-2"><span>Description</span>
                <textarea rows={2} value={form.description}
                  onChange={event => setForm({ ...form, description: event.target.value })} /></label>
              <label className="prj-span-2"><span>Expected scope of work</span>
                <textarea rows={2} value={form.scope_of_work}
                  onChange={event => setForm({ ...form, scope_of_work: event.target.value })} /></label>
            </div>

            {technical && !editing && (
            <section className="prj-drawer-section">
              <h3>Manpower estimate</h3>
              {form.manpower.map((row, index) => (
                <div className="prj-form-row" key={index}>
                  <select value={row.department_code}
                    onChange={event => {
                      const next = [...form.manpower]
                      next[index] = { ...row, department_code: event.target.value }
                      setForm({ ...form, manpower: next })
                    }}>
                    {meta?.departments.map(dept => <option key={dept.code} value={dept.code}>{dept.label}</option>)}
                  </select>
                  <input placeholder="Role" value={row.role_title}
                    onChange={event => {
                      const next = [...form.manpower]
                      next[index] = { ...row, role_title: event.target.value }
                      setForm({ ...form, manpower: next })
                    }} />
                  <input type="number" min={0} placeholder="Count" value={row.employee_count}
                    onChange={event => {
                      const next = [...form.manpower]
                      next[index] = { ...row, employee_count: event.target.value }
                      setForm({ ...form, manpower: next })
                    }} />
                  <input type="number" min={0} placeholder="Hours" value={row.required_hours}
                    onChange={event => {
                      const next = [...form.manpower]
                      next[index] = { ...row, required_hours: event.target.value }
                      setForm({ ...form, manpower: next })
                    }} />
                  <button className="prj-secondary" type="button"
                    onClick={() => setForm({
                      ...form,
                      manpower: form.manpower.filter((_, rowIndex) => rowIndex !== index),
                    })}>Remove</button>
                </div>
              ))}
              <button className="prj-secondary" type="button"
                onClick={() => setForm({
                  ...form,
                  manpower: [...form.manpower, emptyManpowerRow(meta?.departments[0]?.code || 'ortho')],
                })}>
                Add manpower row
              </button>
            </section>
            )}

            {!editing && (
            <section className="prj-drawer-section">
              <h3>Billing and payment forecast</h3>
              {form.milestones.map((row, index) => (
                <div className="prj-form-row" key={index}>
                  <select value={row.kind}
                    onChange={event => {
                      const next = [...form.milestones]
                      next[index] = { ...row, kind: event.target.value as 'invoice' | 'payment' }
                      setForm({ ...form, milestones: next })
                    }}>
                    <option value="invoice">Invoice</option>
                    <option value="payment">Payment</option>
                  </select>
                  <input placeholder="Label" value={row.label}
                    onChange={event => {
                      const next = [...form.milestones]
                      next[index] = { ...row, label: event.target.value }
                      setForm({ ...form, milestones: next })
                    }} />
                  <input type="number" min={0} placeholder="Amount" value={row.expected_amount}
                    onChange={event => {
                      const next = [...form.milestones]
                      next[index] = { ...row, expected_amount: event.target.value }
                      setForm({ ...form, milestones: next })
                    }} />
                  <input type="date" value={row.expected_date}
                    onChange={event => {
                      const next = [...form.milestones]
                      next[index] = { ...row, expected_date: event.target.value }
                      setForm({ ...form, milestones: next })
                    }} />
                </div>
              ))}
              <p className="prj-note">Projected milestones are forecasts. They never create invoices or payments.</p>
            </section>
            )}

            <footer className="prj-drawer-footer">
              <button className="prj-secondary" type="button" onClick={closeForm}>Cancel</button>
              <button className="primary-button" type="button" onClick={() => void submitForm()}>
                {editing ? 'Save changes' : 'Save draft'}
              </button>
            </footer>
          </aside>
        </div>
      ) : null}

      {!meta && !error ? <p className="prj-empty">Loading projections…</p> : null}
    </div>
  )
}
