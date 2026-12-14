import { apiFetch, downloadFile } from '../../lib/api'

export type Horizon = '3m' | '6m' | '12m' | 'fy' | 'custom'
export type Scenario = 'confirmed' | 'weighted' | 'all'

export interface ProjectionFilters {
  horizon: Horizon
  start_date?: string
  end_date?: string
  department_code?: string
  client_id?: number
  project_manager_id?: number
  project_type?: string
  stage?: string
  project_status?: string
  scenario: Scenario
}

export function filtersQuery(filters: ProjectionFilters): string {
  const params = new URLSearchParams()
  params.set('horizon', filters.horizon)
  params.set('scenario', filters.scenario)
  if (filters.horizon === 'custom') {
    if (filters.start_date) params.set('start_date', filters.start_date)
    if (filters.end_date) params.set('end_date', filters.end_date)
  }
  if (filters.department_code) params.set('department_code', filters.department_code)
  if (filters.client_id) params.set('client_id', String(filters.client_id))
  if (filters.project_manager_id) params.set('project_manager_id', String(filters.project_manager_id))
  if (filters.project_type) params.set('project_type', filters.project_type)
  if (filters.stage) params.set('stage', filters.stage)
  if (filters.project_status) params.set('project_status', filters.project_status)
  return params.toString()
}

export interface Option {
  code: string
  label: string
}

export interface ProjectionMeta {
  role: string
  departments: Option[]
  stages: Option[]
  review_statuses: Option[]
  project_types: Option[]
  currencies: string[]
  stage_probabilities: Record<string, number>
  risk_thresholds: Record<string, number>
  project_managers: Array<{ id: number; full_name: string; role: string; department?: string | null }>
  can_register: boolean
  can_edit_technical: boolean
  can_assign_pm: boolean
  can_export: boolean
  can_configure: boolean
  financial_access: boolean
  company_financial_access: boolean
}

export interface ManpowerRow {
  id?: number
  department_code: string
  department_label?: string | null
  role_title?: string | null
  employee_count: number
  required_hours?: number | null
  allocation_percent?: number | null
  start_date?: string | null
  end_date?: string | null
  estimated_cost?: number | null
  notes?: string | null
}

export interface MilestoneRow {
  id?: number
  kind: 'invoice' | 'payment'
  sequence: number
  label?: string | null
  expected_amount?: number | null
  expected_date?: string | null
  payment_terms_days?: number | null
  notes?: string | null
}

export interface BusinessProjection {
  id: number
  opportunity_code: string
  name: string
  expected_project_name?: string | null
  client_id?: number | null
  client_name?: string | null
  client_organization?: string | null
  is_existing_client?: boolean
  country?: string | null
  project_location?: string | null
  department_code?: string | null
  department_label?: string | null
  project_category?: string | null
  service_type?: string | null
  description?: string | null
  scope_of_work?: string | null
  opportunity_source?: string | null
  bd_employee_name?: string | null
  bd_manager_name?: string | null
  project_manager_id?: number | null
  project_manager_name?: string | null
  bd_opportunity_id?: number | null
  project_type: string
  stage: string
  stage_label?: string
  status: string
  expected_work_order_date?: string | null
  expected_start_date?: string | null
  expected_end_date?: string | null
  expected_delivery_date?: string | null
  estimated_duration_days?: number | null
  expected_value?: number | null
  expected_value_inr?: number | null
  fx_rate_to_inr?: number | null
  fx_updated_at?: string | null
  fx_locked?: boolean
  fx_stale?: boolean
  pm_estimation_completed_at?: string | null
  created_by_name?: string | null
  origin_role?: string | null
  currency: string
  estimated_execution_cost?: number | null
  execution_cost_total?: number | null
  cost_source?: string | null
  cost_breakdown?: Record<string, number | null>
  winning_probability?: number | null
  suggested_probability?: number
  expected_profit?: number | null
  expected_profit_margin?: number | null
  weighted_revenue?: number | null
  weighted_profit?: number | null
  cost_available?: boolean
  probability_overridden?: boolean
  revision_number: number
  review_comments?: string | null
  linked_project_id?: number | null
  confirmed_at?: string | null
  created_at?: string | null
  updated_at?: string | null
  manpower: ManpowerRow[]
  milestones: MilestoneRow[]
  required_manpower_total: number
  financial_access?: boolean
  financial_hidden?: boolean
  can_edit?: boolean
  can_review?: boolean
  revisions?: RevisionEntry[]
}

export interface RevisionEntry {
  id: number
  revision_number: number
  action: string
  from_status?: string | null
  to_status?: string | null
  comments?: string | null
  changes?: Record<string, { from: unknown; to: unknown }> | null
  actor_name?: string | null
  actor_role?: string | null
  created_at?: string | null
}

export interface ProjectRow {
  project_id: number
  project_code: string
  project_name: string
  client_name?: string | null
  department_code?: string | null
  department_label?: string | null
  project_manager_name?: string | null
  project_status?: string | null
  start_date?: string | null
  planned_end_date?: string | null
  forecast_end_date?: string | null
  actual_completion_date?: string | null
  progress_percent?: number | null
  value?: number | null
  currency?: string | null
  invoiced?: number | null
  received?: number | null
  outstanding?: number | null
  baseline_cost?: number | null
  cost_at_completion?: number | null
  final_profit?: number | null
  final_profit_margin?: number | null
  completed: boolean
  has_baseline: boolean
  current_status?: string | null
  risk_flags?: Array<{ code: string; label: string; reason: string }>
  projected_duration_days?: number | null
  actual_duration_days?: number | null
  projected_profit?: number | null
  actual_profit?: number | null
  actual_profit_margin?: number | null
  profit_variance?: number | null
  delivery_performance_days?: number | null
}

export interface ComparisonRow {
  parameter: string
  unit: string
  original: number | string | null
  latest: number | string | null
  actual: number | string | null
  variance: number | null
}

export interface ProjectDetail {
  project: ProjectRow
  baseline: Record<string, unknown> | null
  latest_forecast: Record<string, unknown> | null
  forecast_history: Record<string, unknown>[]
  revisions: RevisionEntry[]
  actual: {
    hours: Record<string, number | null> | null
    actual_cost?: number | null
    invoiced?: number | null
    received?: number | null
    outstanding?: number | null
    completion_date?: string | null
    progress_percent?: number | null
  }
  financial: Record<string, number | null>
  risk_flags: Array<{ code: string; label: string; reason: string }>
  manpower: ManpowerRow[]
  milestones: MilestoneRow[]
  comparison: ComparisonRow[]
  delivery: Record<string, unknown> | null
  financial_access: boolean
  data_notes: string[]
}

export interface DashboardPayload {
  range: { start: string; end: string; horizon: string; label: string }
  currency: string
  financial_access: boolean
  cards: Record<string, number | null>
  charts: {
    monthly_revenue_forecast: Array<{
      month: string
      label: string
      confirmed_revenue: number | null
      pipeline_weighted_revenue: number | null
      expected_cost: number | null
      expected_profit: number | null
      pipeline_payments: number | null
      payments_received: number | null
    }>
    confirmed_vs_potential: Array<{ label: string; value: number | null }>
    revenue_vs_cost: Array<{ label: string; value: number | null }>
    monthly_profit: Array<{ month: string; label: string; value: number | null }>
    monthly_payments: Array<{ month: string; label: string; value: number | null }>
    department_revenue: Array<{ key: string; label: string; value: number | null }>
    department_manpower: Array<{ key: string; label: string; available: number; required: number; shortage: number }>
    pipeline_by_stage: Array<{ stage: string; label: string; count: number; value: number | null; weighted: number | null }>
    conversion: { confirmed: number; lost_or_cancelled: number; conversion_rate: number | null }
    completion_forecast: Array<{ month: string; label: string; projects: number }>
    health_distribution: Array<{ label: string; count: number }>
    projected_vs_actual_cost: Array<{ project_id: number; project_name: string; projected: number | null; actual: number | null }>
    projected_vs_actual_duration: Array<{ project_id: number; project_name: string; projected_days: number | null; actual_days: number | null }>
    historical_margin: Array<{ label: string; value: number | null }>
  }
  manpower: ManpowerPayload
  upcoming_projects: BusinessProjection[]
  active_projects: ProjectRow[]
  completed_projects: ProjectRow[]
  other_currency_pipeline: Array<{ currency: string; value: number | null; weighted_revenue: number | null }>
  notes: string[]
  review_statuses: Record<string, string>
  scenario: string
}

export interface ManpowerPayload {
  scenario: string
  months: number
  months_range: string[]
  departments: Array<{
    department_code: string
    department_label: string
    total_employees: number
    available: number
    allocated: number
    pipeline_required: number
    required: number
    shortage: number
    peak_shortage: number
    surplus: number
    utilization_percent: number | null
    by_month: Record<string, { required: number; available: number; shortage: number }>
  }>
  rows: Array<Record<string, number | string | null>>
  overallocated: Array<{
    user_id: number
    employee_name: string
    department_label: string
    concurrent_projects: number
    month: string
  }>
  totals: {
    total_employees: number
    available: number
    allocated: number
    required: number
    pipeline_required: number
    shortage: number
    surplus: number
    overallocated_employees: number
  }
  shortage_departments: Array<{ department_code: string; department_label: string; shortage: number }>
  note: string
}

export interface FinancialPayload {
  range: { start: string; end: string }
  currency: string
  revenue: Record<string, number | null>
  costs: { by_category: Array<{ category: string; amount: number | null }> } & Record<string, unknown>
  profit: Record<string, number | null>
  monthly: Array<{ month: string; label: string; invoicing: number | null; payments: number | null }>
  projects: ProjectRow[]
  departments: string[]
  notes: string[]
}

export interface PaymentPayload {
  range: { start: string; end: string }
  monthly: Array<{ month: string; label: string; confirmed_receivable: number | null; probability_weighted_inflow: number | null }>
  upcoming_payments: Array<Record<string, unknown>>
  overdue_payments: Array<Record<string, unknown>>
  invoices: Array<Record<string, unknown>>
  pipeline_milestones: Array<Record<string, unknown>>
  totals: Record<string, number | null>
  notes: string[]
  currency: string
}

export interface HistoryPayload {
  period: string
  range: { start: string; end: string }
  completed_projects: ProjectRow[]
  lost_or_cancelled: BusinessProjection[]
  accuracy: {
    completed_count: number
    cost_underestimated_count: number
    late_delivery_count: number
    average_actual_margin: number | null
  }
  financial_access: boolean
}

export interface ListResponse<T> {
  items: T[]
  total: number
  page: number
  size: number
  pages: number
  financial_access?: boolean
}

export const fetchProjectionMeta = () => apiFetch<ProjectionMeta>('/projections/meta')

export const fetchDashboard = (filters: ProjectionFilters) =>
  apiFetch<DashboardPayload>(`/projections/dashboard?${filtersQuery(filters)}`)

export const fetchOpportunities = (filters: ProjectionFilters, search: string, page = 1, includeClosed = false) => {
  const params = new URLSearchParams(filtersQuery(filters))
  params.set('page', String(page))
  params.set('size', '25')
  if (search.trim()) params.set('search', search.trim())
  if (includeClosed) params.set('include_closed', 'true')
  return apiFetch<ListResponse<BusinessProjection>>(`/projections/opportunities?${params.toString()}`)
}

export const fetchOpportunity = (id: number) =>
  apiFetch<BusinessProjection>(`/projections/opportunities/${id}`)

export const createOpportunity = (payload: Record<string, unknown>) =>
  apiFetch<BusinessProjection>('/projections/opportunities', {
    method: 'POST',
    body: JSON.stringify(payload),
  })

export const updateOpportunity = (id: number, payload: Record<string, unknown>) =>
  apiFetch<BusinessProjection>(`/projections/opportunities/${id}`, {
    method: 'PATCH',
    body: JSON.stringify(payload),
  })

export const saveManpower = (id: number, rows: Array<Record<string, unknown>>) =>
  apiFetch<BusinessProjection>(`/projections/opportunities/${id}/manpower`, {
    method: 'PUT',
    body: JSON.stringify(rows),
  })

export const saveMilestones = (id: number, rows: Array<Record<string, unknown>>) =>
  apiFetch<BusinessProjection>(`/projections/opportunities/${id}/milestones`, {
    method: 'PUT',
    body: JSON.stringify(rows),
  })

export const workflowAction = (id: number, action: string, comments?: string) =>
  apiFetch<BusinessProjection>(`/projections/opportunities/${id}/workflow`, {
    method: 'POST',
    body: JSON.stringify({ action, comments }),
  })

export const linkProject = (id: number, projectId: number) =>
  apiFetch<BusinessProjection>(`/projections/opportunities/${id}/link-project`, {
    method: 'POST',
    body: JSON.stringify({ project_id: projectId }),
  })

export const fetchProjects = (filters: ProjectionFilters, includeCompleted: boolean, page = 1) => {
  const params = new URLSearchParams(filtersQuery(filters))
  params.set('page', String(page))
  params.set('size', '25')
  if (includeCompleted) params.set('include_completed', 'true')
  return apiFetch<ListResponse<ProjectRow>>(`/projections/projects?${params.toString()}`)
}

export const fetchProjectDetail = (id: number) =>
  apiFetch<ProjectDetail>(`/projections/projects/${id}`)

export const saveForecast = (id: number, payload: Record<string, unknown>) =>
  apiFetch<{ created: boolean; version: number }>(`/projections/projects/${id}/forecast`, {
    method: 'PUT',
    body: JSON.stringify(payload),
  })

export const fetchManpower = (scenario: Scenario, months = 12) =>
  apiFetch<ManpowerPayload>(`/projections/manpower?scenario=${scenario}&months=${months}`)

export const fetchFinancial = (filters: ProjectionFilters) =>
  apiFetch<FinancialPayload>(`/projections/financial?${filtersQuery(filters)}`)

export const fetchPayments = (filters: ProjectionFilters) =>
  apiFetch<PaymentPayload>(`/projections/payments?${filtersQuery(filters)}`)

export const fetchHistory = (filters: ProjectionFilters, period: string) =>
  apiFetch<HistoryPayload>(`/projections/history?${filtersQuery(filters)}&period=${period}`)

export type ClientOption = {
  id: number
  client_code: string
  client_name: string
  country?: string | null
  source: 'master' | 'projection'
}

export const fetchClientOptions = (search = '', includeHistory = false) =>
  apiFetch<{ items: ClientOption[] }>(
    `/projections/options/clients?search=${encodeURIComponent(search)}&include_history=${includeHistory}`,
  )

export type ClientAutofill = ClientOption & {
  client_organization?: string | null
  source_person_name?: string | null
  projects: Array<{ id: number; project_code: string; project_name: string }>
  opportunities: Array<{ id: number; name: string; stage: string; expected_value: number | null; currency: string; project_location?: string | null }>
}
export const fetchClientAutofill = (option: ClientOption) => apiFetch<ClientAutofill>(
  `/projections/options/${option.source === 'projection' ? 'previous-clients' : 'clients'}/${option.id}`,
)
export type ExchangeRate = { currency: string; rate: number | null; updated_at: string | null; stale: boolean }
export const fetchExchangeRate = (currency: string) =>
  apiFetch<ExchangeRate>(`/projections/exchange-rate?currency=${encodeURIComponent(currency)}`)

export const fetchBdOpportunityOptions = () =>
  apiFetch<{ items: Array<{ id: number; opportunity_code: string; title: string; client_name?: string; stage: string; expected_value?: number | null }> }>(
    '/projections/options/bd-opportunities',
  )

export const fetchLinkableProjects = (search = '') =>
  apiFetch<{ items: Array<{ id: number; project_code: string; project_name: string }> }>(
    `/projections/options/projects?search=${encodeURIComponent(search)}`,
  )

export const runProjectionAlerts = () =>
  apiFetch<{ created: number }>('/projections/alerts/run', { method: 'POST' })

export const REPORT_OPTIONS: Array<{ key: string; label: string; financial: boolean; project?: boolean }> = [
  { key: 'business', label: 'Business Projection report', financial: false },
  { key: 'upcoming', label: 'Upcoming project report', financial: false },
  { key: 'project', label: 'Project Projection report', financial: false },
  { key: 'financial', label: 'Financial Projection report', financial: true },
  { key: 'revenue', label: 'Revenue forecast report', financial: true },
  { key: 'payments', label: 'Payment forecast report', financial: true },
  { key: 'manpower', label: 'Manpower forecast report', financial: false },
  { key: 'department', label: 'Department-wise projection report', financial: false },
  { key: 'comparison', label: 'Projected vs Actual report', financial: false, project: true },
  { key: 'completed', label: 'Completed project report', financial: false },
  { key: 'management', label: 'Management summary report', financial: false },
]

export function downloadProjectionReport(
  key: string,
  format: 'xlsx' | 'pdf',
  filters: ProjectionFilters,
  projectId?: number,
): Promise<void> {
  const params = new URLSearchParams(filtersQuery(filters))
  params.set('format', format)
  if (projectId) params.set('project_id', String(projectId))
  return downloadFile(
    `/projections/reports/${key}?${params.toString()}`,
    `${key}_projection_report.${format}`,
  )
}
