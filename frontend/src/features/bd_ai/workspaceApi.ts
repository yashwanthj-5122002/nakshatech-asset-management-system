// Typed client for the BD AI project workspace API
// (backend/app/modules/bd_ai/workspace_router.py).

import { apiFetch, downloadFile } from '../../lib/api'

export type CapabilityStatus =
  | 'available_internally'
  | 'partially_available'
  | 'capability_not_verified'
  | 'potential_external_requirement'

export interface ConfirmedRequirement {
  text: string
  source: string
}

export interface DepartmentResponsibility {
  department_code: string
  responsibilities: string[]
  required_inputs: string[]
  expected_outputs: string[]
}

export interface DepartmentDependency {
  department_codes: string[]
  description: string
}

export interface CapabilityAssessment {
  requirement: string
  department_code: string
  status: CapabilityStatus
  explanation: string
  outsourcing_category: string
  verification_required: string
}

export interface OutsourcingItem {
  service: string
  reason: string
  category: string
  verification_needed: string
}

export interface DocumentReference {
  document: string
  location: string
  information: string
}

export interface WorkspaceAnalysis {
  conversation_reply: string
  project_summary: string
  project_objective: string
  scope_of_work: string
  technical_specifications: string[]
  confirmed_requirements: ConfirmedRequirement[]
  missing_information: string[]
  clarification_questions: string[]
  primary_department_code: string
  supporting_department_codes: string[]
  department_responsibilities: DepartmentResponsibility[]
  execution_sequence: string[]
  interdepartmental_dependencies: DepartmentDependency[]
  parallel_activities: string[]
  technical_methodology: string[]
  software_recommendations: string[]
  equipment_recommendations: string[]
  required_input_data: string[]
  expected_deliverables: string[]
  quality_control_requirements: string[]
  acceptance_criteria: string[]
  project_constraints: string[]
  potential_risks: string[]
  capability_assessments: CapabilityAssessment[]
  potential_outsourcing: OutsourcingItem[]
  assumptions: string[]
  document_references: DocumentReference[]
}

export interface DepartmentOption {
  code: string
  label: string
  capability: Record<string, string[]> | null
}

export interface WorkspaceSummary {
  id: number
  title: string
  client_name: string
  project_reference: string
  department_code: string | null
  owner_user_id: number
  owner_name: string
  project_id: number | null
  client_id: number | null
  current_version: number
  submission_id: number | null
  submission_status: string | null
  message_count: number
  created_at: string
  updated_at: string
}

export interface WorkspaceMessage {
  id: number
  workspace_id: number
  sender_type: 'ai' | 'employee' | 'manager' | string
  sender_name: string
  kind: 'message' | 'analysis' | 'remark' | 'share' | 'submission' | string
  content: string
  recommendation_version_id: number | null
  created_at: string
}

export interface WorkspaceDocument {
  id: number
  workspace_id: number
  filename: string
  mime_type: string | null
  file_size: number
  status: 'processed' | 'needs_ocr' | 'failed' | string
  error: string | null
  created_at: string
  extraction: {
    status: string
    char_count: number
    structure: unknown
    warnings: string[] | null
    error: string | null
    extracted_at: string
  } | null
}

export interface RecommendationVersion {
  id: number
  version_number: number
  source: 'ai' | 'employee' | string
  remarks: string | null
  created_by: string
  created_by_id: number | null
  created_at: string
}

export interface WorkspaceParticipant {
  user_id: number
  full_name: string
  email: string
  role: 'owner' | 'participant' | string
  shared_by_id: number | null
  created_at: string
}

export interface WorkspaceSubmission {
  id: number
  reference: string
  status: string
  revision_number: number
  employee_user_id: number
  manager_user_id: number | null
  updated_at: string
}

export interface WorkspaceDetail {
  workspace: WorkspaceSummary
  requirements_text: string
  ai_consent: boolean
  participants: WorkspaceParticipant[]
  messages: WorkspaceMessage[]
  documents: WorkspaceDocument[]
  versions: RecommendationVersion[]
  current_version: number
  current_source: string | null
  current_analysis: WorkspaceAnalysis | null
  original_ai_analysis: WorkspaceAnalysis | null
  submission: WorkspaceSubmission | null
  can_modify: boolean
  is_owner: boolean
}

export interface EligibleEmployee {
  id: number
  full_name: string
  email: string
  employee_code: string | null
}

export interface LinkOptions {
  clients: { id: number; code: string; name: string }[]
  projects: { id: number; code: string; name: string; client_id: number | null; client_name: string }[]
}

export interface ChatResult {
  reply: WorkspaceMessage
  user_message: WorkspaceMessage | null
  analysis_updated: boolean
  version: number
  title: string
}

export interface WorkspaceUpdateInput {
  title?: string
  client_name?: string
  project_reference?: string
  requirements?: string
  client_id?: number | null
  project_id?: number | null
}

export interface WorkspaceCreateInput {
  title: string
  client_name: string
  project_reference: string
  requirements: string
  department_code: string
  ai_consent: boolean
}

const base = '/bd-ai/workspaces'

export const workspaceApi = {
  departments: () =>
    apiFetch<{ departments: DepartmentOption[] }>('/bd-ai/departments'),

  list: (search: string) =>
    apiFetch<{ items: WorkspaceSummary[]; total: number; has_more: boolean }>(
      `${base}?limit=100&search=${encodeURIComponent(search)}`
    ),

  create: (input: WorkspaceCreateInput) =>
    apiFetch<WorkspaceSummary>(base, {
      method: 'POST',
      body: JSON.stringify(input),
    }),

  detail: (id: number) => apiFetch<WorkspaceDetail>(`${base}/${id}`),

  startConversation: () =>
    apiFetch<WorkspaceSummary>(`${base}/conversations`, {
      method: 'POST',
      body: JSON.stringify({ ai_consent: true }),
    }),

  chat: (id: number, message: string) =>
    apiFetch<ChatResult>(`${base}/${id}/chat`, {
      method: 'POST',
      body: JSON.stringify({ message }),
    }),

  update: (id: number, input: WorkspaceUpdateInput) =>
    apiFetch<WorkspaceSummary>(`${base}/${id}`, {
      method: 'PATCH',
      body: JSON.stringify(input),
    }),

  linkOptions: () => apiFetch<LinkOptions>(`${base}/link-options`),

  analyse: (id: number, message: string) =>
    apiFetch<{ analysis: WorkspaceAnalysis; version: number }>(
      `${base}/${id}/analyse`,
      { method: 'POST', body: JSON.stringify({ message }) }
    ),

  postMessage: (id: number, content: string) =>
    apiFetch<WorkspaceMessage>(`${base}/${id}/messages`, {
      method: 'POST',
      body: JSON.stringify({ content }),
    }),

  updateRecommendation: (
    id: number,
    expectedVersion: number,
    analysis: WorkspaceAnalysis,
    remarks: string
  ) =>
    apiFetch<{ version: number }>(`${base}/${id}/recommendation`, {
      method: 'POST',
      body: JSON.stringify({
        expected_version: expectedVersion,
        analysis,
        remarks,
      }),
    }),

  eligibleEmployees: () =>
    apiFetch<{ items: EligibleEmployee[] }>(`${base}/eligible-employees`),

  share: (id: number, userIds: number[], remarks: string, clarification: string) =>
    apiFetch<unknown>(`${base}/${id}/share`, {
      method: 'POST',
      body: JSON.stringify({ user_ids: userIds, remarks, clarification }),
    }),

  uploadDocument: (id: number, file: File) => {
    const form = new FormData()
    form.append('file', file)
    return apiFetch<WorkspaceDocument>(`${base}/${id}/documents`, {
      method: 'POST',
      body: form,
    })
  },

  downloadDocument: (id: number, doc: WorkspaceDocument) =>
    downloadFile(`${base}/${id}/documents/${doc.id}/content`, doc.filename),

  deleteDocument: (id: number, documentId: number) =>
    apiFetch<unknown>(`${base}/${id}/documents/${documentId}`, {
      method: 'DELETE',
    }),

  submit: (
    id: number,
    humanVerified: boolean,
    pendingAcknowledged: boolean,
    revisionNote: string
  ) =>
    apiFetch<{ reference?: string; workflow_action: string }>(
      `${base}/${id}/submit`,
      {
        method: 'POST',
        body: JSON.stringify({
          human_verified: humanVerified,
          pending_acknowledged: pendingAcknowledged,
          revision_note: revisionNote,
        }),
      }
    ),

  // Existing manager approval workflow (submission_router.py).
  review: (
    submissionId: number,
    decision: 'approve' | 'return',
    expectedRevision: number,
    note: string
  ) =>
    apiFetch<unknown>(`/bd-ai/manager/submissions/${submissionId}/${decision}`, {
      method: 'POST',
      body: JSON.stringify({ expected_revision: expectedRevision, note }),
    }),
}

export function errorText(err: unknown, fallback = 'Request failed'): string {
  return err instanceof Error && err.message ? err.message : fallback
}

export function errorStatus(err: unknown): number | null {
  const status = (err as { status?: unknown } | null)?.status
  return typeof status === 'number' ? status : null
}

export const capabilityLabels: Record<CapabilityStatus, string> = {
  available_internally: 'Available internally',
  partially_available: 'Partially available internally',
  capability_not_verified: 'Capability not verified',
  potential_external_requirement: 'Potential external requirement',
}

export const submissionLabels: Record<string, string> = {
  pending_review: 'Awaiting manager review',
  returned: 'Returned for clarification',
  approved: 'Approved',
  rejected: 'Rejected',
}
