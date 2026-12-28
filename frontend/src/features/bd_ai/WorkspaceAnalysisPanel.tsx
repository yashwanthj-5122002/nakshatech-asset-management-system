// Right-hand panel of the BD AI project workspace:
// structured analysis, employee modification and manager review.

import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import {
  CheckCircle2,
  Download,
  GitCompare,
  Link2,
  PencilLine,
  RefreshCw,
  Save,
  Send,
  Share2,
  Trash2,
  Undo2,
  X,
} from 'lucide-react'

import {
  capabilityLabels,
  errorStatus,
  errorText,
  submissionLabels,
  workspaceApi,
  type DepartmentOption,
  type DepartmentResponsibility,
  type EligibleEmployee,
  type LinkOptions,
  type WorkspaceAnalysis,
  type WorkspaceDetail,
} from './workspaceApi'

export type PanelTab = 'analysis' | 'edit' | 'documents' | 'review'

interface Props {
  detail: WorkspaceDetail
  departments: DepartmentOption[]
  isManager: boolean
  isEmployee: boolean
  tab: PanelTab
  onTab: (tab: PanelTab) => void
  onClose: () => void
  onChanged: (notice?: string) => Promise<void> | void
  onRegenerate: (message: string) => Promise<void>
}

const lines = (value: string) =>
  value.split('\n').map(item => item.trim()).filter(Boolean)

const list = <T,>(value: T[] | null | undefined): T[] =>
  Array.isArray(value) ? value : []

export function WorkspaceAnalysisPanel({
  detail,
  departments,
  isManager,
  isEmployee,
  tab,
  onTab,
  onClose,
  onChanged,
  onRegenerate,
}: Props) {
  const setTab = onTab
  const [viewOriginal, setViewOriginal] = useState(false)

  const label = useMemo(() => {
    const map = new Map(departments.map(item => [item.code, item.label]))
    return (code: string) => map.get(code) || code
  }, [departments])

  const current = detail.current_analysis
  const original = detail.original_ai_analysis
  const shown = viewOriginal ? original : current

  const tabs: { id: PanelTab; title: string; visible: boolean }[] = [
    { id: 'analysis', title: 'Project Analysis', visible: true },
    { id: 'edit', title: 'Modify Brief', visible: detail.can_modify && Boolean(current) },
    { id: 'documents', title: `Documents (${detail.documents.length})`, visible: true },
    { id: 'review', title: isManager ? 'Manager Review' : 'Submit', visible: true },
  ]

  const activeTab = tabs.find(item => item.id === tab && item.visible)
    ? tab
    : 'analysis'

  return (
    <aside className="bdw-panel bdw-analysis" aria-label="Analysis panel">
      <div className="bdw-panel-head">
        <strong>Project Analysis</strong>
        <button type="button" className="bdw-icon" onClick={onClose} title="Close panel" aria-label="Close panel">
          <X size={14} />
        </button>
      </div>
      <div className="bdw-tabs" role="tablist">
        {tabs.filter(item => item.visible).map(item => (
          <button
            key={item.id}
            type="button"
            role="tab"
            aria-selected={activeTab === item.id}
            className={activeTab === item.id ? 'active' : ''}
            onClick={() => setTab(item.id)}
          >
            {item.title}
          </button>
        ))}
      </div>

      {activeTab === 'analysis' && (
        !current ? (
          <p className="bdw-muted">
            No project analysis yet. Describe the requirement or attach a document in
            the chat, or use “Generate Technical Brief”. The analysis builds up as the
            conversation progresses.
          </p>
        ) : (
          <>
            <div className="bdw-version-bar">
              <span>
                Showing {viewOriginal ? 'original AI recommendation' : `version ${detail.current_version}`}
                {' '}
                <em className={`bdw-source bdw-source-${viewOriginal ? 'ai' : detail.current_source}`}>
                  {viewOriginal ? 'AI' : detail.current_source === 'employee' ? 'Employee-modified' : 'AI'}
                </em>
              </span>
              {original && detail.current_source !== 'ai' && (
                <button type="button" className="bdw-link" onClick={() => setViewOriginal(v => !v)}>
                  {viewOriginal ? 'Show current' : 'Show original AI'}
                </button>
              )}
            </div>
            {shown && <AnalysisView analysis={shown} label={label} />}
          </>
        )
      )}

      {activeTab === 'edit' && current && (
        <ModifyForm
          key={`${detail.workspace.id}:${detail.current_version}`}
          detail={detail}
          analysis={current}
          departments={departments}
          label={label}
          onChanged={onChanged}
          onRegenerate={onRegenerate}
        />
      )}

      {activeTab === 'documents' && (
        <DocumentsTab detail={detail} onChanged={onChanged} />
      )}

      {activeTab === 'review' && (
        <ReviewTab
          detail={detail}
          label={label}
          isManager={isManager}
          isEmployee={isEmployee}
          onChanged={onChanged}
        />
      )}
    </aside>
  )
}

// --------------------------------------------------
// Read-only structured analysis
// --------------------------------------------------

function Items({ items, empty = 'None identified' }: { items: string[]; empty?: string }) {
  if (!items.length) return <p className="bdw-muted">{empty}</p>
  return (
    <ul>
      {items.map((item, index) => <li key={`${index}-${item}`}>{item}</li>)}
    </ul>
  )
}

function Block({ title, tag, children }: { title: string; tag?: string; children: ReactNode }) {
  return (
    <details className="bdw-block" open>
      <summary>
        <h4>
          {title}
          {tag && <span className={`bdw-tag bdw-tag-${tag.split(' ')[0].toLowerCase()}`}>{tag}</span>}
        </h4>
      </summary>
      {children}
    </details>
  )
}

// --------------------------------------------------
// Documents
// --------------------------------------------------

function DocumentsTab({ detail, onChanged }: { detail: WorkspaceDetail; onChanged: Props['onChanged'] }) {
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const workspaceId = detail.workspace.id

  async function remove(documentId: number, filename: string) {
    if (!window.confirm(`Remove ${filename} from this conversation?`)) return
    setBusy(true)
    setError('')
    try {
      await workspaceApi.deleteDocument(workspaceId, documentId)
      await onChanged('Document removed.')
    } catch (err) {
      setError(errorText(err, 'Could not remove the document'))
    } finally {
      setBusy(false)
    }
  }

  if (!detail.documents.length) {
    return <p className="bdw-muted">No documents yet. Use the paperclip in the chat to attach PDF, DOCX, XLSX, CSV or TXT files.</p>
  }

  return (
    <div className="bdw-form">
      {error && <div className="bdw-error" role="alert">{error}</div>}
      {detail.documents.map(doc => {
        const warnings = [doc.error, ...(doc.extraction?.warnings || [])].filter(Boolean)
        return (
          <div key={doc.id} className="bdw-block bdw-doc-row">
            <div className="bdw-doc-line">
              <span className={`bdw-doc-status bdw-doc-${doc.status}`}>
                {doc.status === 'processed' ? 'Extracted' : doc.status === 'needs_ocr' ? 'Needs OCR' : 'Failed'}
              </span>
              <strong title={doc.filename}>{doc.filename}</strong>
              <button type="button" className="bdw-icon" title="Download" onClick={() => void workspaceApi.downloadDocument(workspaceId, doc).catch(err => setError(errorText(err)))}>
                <Download size={13} />
              </button>
              <button type="button" className="bdw-icon" title="Remove" disabled={busy} onClick={() => void remove(doc.id, doc.filename)}>
                <Trash2 size={13} />
              </button>
            </div>
            <small className="bdw-muted">
              {(doc.file_size / 1024).toFixed(0)} KB
              {doc.extraction ? ` · ${doc.extraction.char_count.toLocaleString()} characters extracted` : ''}
            </small>
            {warnings.length > 0 && <p className="bdw-doc-note">{warnings.join(' ')}</p>}
          </div>
        )
      })}
    </div>
  )
}

function AnalysisView({ analysis, label }: { analysis: WorkspaceAnalysis; label: (code: string) => string }) {
  const responsibilities = list(analysis.department_responsibilities)
  const assessments = list(analysis.capability_assessments)
  const outsourcing = list(analysis.potential_outsourcing)
  const confirmed = list(analysis.confirmed_requirements)
  const references = list(analysis.document_references)
  const dependencies = list(analysis.interdepartmental_dependencies)

  return (
    <div className="bdw-analysis-body">
      <Block title="Project summary">
        <p>{analysis.project_summary || '—'}</p>
      </Block>
      <Block title="Project objective">
        <p>{analysis.project_objective || '—'}</p>
      </Block>
      <Block title="Scope of work">
        <p>{analysis.scope_of_work || '—'}</p>
      </Block>

      <Block title="Client-confirmed requirements" tag="Confirmed">
        {confirmed.length ? (
          <ul>
            {confirmed.map((item, index) => (
              <li key={index}>
                {item.text}
                {item.source && <small className="bdw-source-ref"> — {item.source}</small>}
              </li>
            ))}
          </ul>
        ) : <p className="bdw-muted">No client-confirmed requirements yet.</p>}
      </Block>

      <Block title="Missing information" tag="Missing">
        <Items items={list(analysis.missing_information)} empty="Nothing missing" />
      </Block>
      <Block title="Clarification questions" tag="Missing">
        <Items items={list(analysis.clarification_questions)} empty="No open questions" />
      </Block>
      <Block title="Unverified assumptions" tag="Unverified">
        <Items items={list(analysis.assumptions)} empty="No assumptions" />
      </Block>

      <Block title="Technical specifications">
        <Items items={list(analysis.technical_specifications)} />
      </Block>

      <Block title="Department recommendation" tag="AI recommendation">
        <p>
          <strong>Primary:</strong>{' '}
          {analysis.primary_department_code ? label(analysis.primary_department_code) : 'Not determined'}
        </p>
        <p>
          <strong>Supporting:</strong>{' '}
          {list(analysis.supporting_department_codes).map(label).join(', ') || 'None'}
        </p>
      </Block>

      {responsibilities.length > 0 && (
        <Block title="Department responsibilities">
          {responsibilities.map(item => (
            <div key={item.department_code} className="bdw-dept">
              <strong>{label(item.department_code)}</strong>
              <Items items={list(item.responsibilities)} empty="No responsibilities listed" />
              {list(item.required_inputs).length > 0 && (
                <p><em>Inputs:</em> {item.required_inputs.join('; ')}</p>
              )}
              {list(item.expected_outputs).length > 0 && (
                <p><em>Outputs:</em> {item.expected_outputs.join('; ')}</p>
              )}
            </div>
          ))}
        </Block>
      )}

      <Block title="Execution sequence">
        {list(analysis.execution_sequence).length ? (
          <ol>{analysis.execution_sequence.map(code => <li key={code}>{label(code)}</li>)}</ol>
        ) : <p className="bdw-muted">Not determined</p>}
      </Block>
      <Block title="Interdepartmental dependencies">
        {dependencies.length ? (
          <ul>
            {dependencies.map((item, index) => (
              <li key={index}>
                <strong>{item.department_codes.map(label).join(' → ')}:</strong> {item.description}
              </li>
            ))}
          </ul>
        ) : <p className="bdw-muted">None identified</p>}
      </Block>
      <Block title="Parallel activities"><Items items={list(analysis.parallel_activities)} /></Block>

      <Block title="Technical methodology" tag="AI recommendation">
        <Items items={list(analysis.technical_methodology)} />
      </Block>
      <Block title="Software"><Items items={list(analysis.software_recommendations)} /></Block>
      <Block title="Equipment"><Items items={list(analysis.equipment_recommendations)} /></Block>
      <Block title="Required input data"><Items items={list(analysis.required_input_data)} /></Block>
      <Block title="Expected deliverables"><Items items={list(analysis.expected_deliverables)} /></Block>
      <Block title="Quality control"><Items items={list(analysis.quality_control_requirements)} /></Block>
      <Block title="Acceptance criteria"><Items items={list(analysis.acceptance_criteria)} /></Block>
      <Block title="Constraints"><Items items={list(analysis.project_constraints)} /></Block>
      <Block title="Risks"><Items items={list(analysis.potential_risks)} /></Block>

      <Block title="Capability assessment">
        {assessments.length ? (
          <ul className="bdw-capabilities">
            {assessments.map((item, index) => (
              <li key={index}>
                <span className={`bdw-cap bdw-cap-${item.status}`}>
                  {capabilityLabels[item.status] || item.status}
                </span>
                <strong>{item.requirement}</strong>
                {item.department_code && <small> ({label(item.department_code)})</small>}
                {item.explanation && <p>{item.explanation}</p>}
                {item.verification_required && <p><em>Verify:</em> {item.verification_required}</p>}
              </li>
            ))}
          </ul>
        ) : <p className="bdw-muted">No capability assessment</p>}
      </Block>

      <Block title="Potential outsourcing" tag="Unverified">
        {outsourcing.length ? (
          <ul>
            {outsourcing.map((item, index) => (
              <li key={index}>
                <strong>{item.service}</strong>
                {item.category && <small> — {item.category}</small>}
                {item.reason && <p>{item.reason}</p>}
                {item.verification_needed && <p><em>Verify:</em> {item.verification_needed}</p>}
              </li>
            ))}
          </ul>
        ) : <p className="bdw-muted">No external requirement identified</p>}
        <p className="bdw-muted">No vendor is assigned and no commitment is made.</p>
      </Block>

      <Block title="Document source references">
        {references.length ? (
          <ul>
            {references.map((item, index) => (
              <li key={index}>
                <strong>{item.document}</strong>
                {item.location && <small> ({item.location})</small>}: {item.information}
              </li>
            ))}
          </ul>
        ) : <p className="bdw-muted">No document references</p>}
      </Block>
    </div>
  )
}

// --------------------------------------------------
// Employee modification (creates a new immutable version)
// --------------------------------------------------

function ModifyForm({
  detail,
  analysis,
  departments,
  label,
  onChanged,
  onRegenerate,
}: {
  detail: WorkspaceDetail
  analysis: WorkspaceAnalysis
  departments: DepartmentOption[]
  label: (code: string) => string
  onChanged: Props['onChanged']
  onRegenerate: Props['onRegenerate']
}) {
  const [primary, setPrimary] = useState(analysis.primary_department_code || '')
  const [supporting, setSupporting] = useState<string[]>(list(analysis.supporting_department_codes))
  const [responsibilities, setResponsibilities] = useState<Record<string, string>>(() =>
    Object.fromEntries(
      list(analysis.department_responsibilities).map(item => [
        item.department_code,
        list(item.responsibilities).join('\n'),
      ])
    )
  )
  const [methodology, setMethodology] = useState(list(analysis.technical_methodology).join('\n'))
  const [deliverables, setDeliverables] = useState(list(analysis.expected_deliverables).join('\n'))
  const [software, setSoftware] = useState(list(analysis.software_recommendations).join('\n'))
  const [equipment, setEquipment] = useState(list(analysis.equipment_recommendations).join('\n'))
  const [remarks, setRemarks] = useState('')
  const [regenNote, setRegenNote] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [conflict, setConflict] = useState(false)
  const lock = useRef(false)

  const selected = [primary, ...supporting.filter(code => code !== primary)].filter(Boolean)

  function toggleSupporting(code: string) {
    setSupporting(previous =>
      previous.includes(code) ? previous.filter(item => item !== code) : [...previous, code]
    )
  }

  async function save() {
    if (lock.current) return
    if (!remarks.trim()) {
      setError('Explain the reason for the modification.')
      return
    }
    if (!primary) {
      setError('Select a primary department.')
      return
    }

    const existing = new Map(
      list(analysis.department_responsibilities).map(item => [item.department_code, item])
    )
    const nextResponsibilities: DepartmentResponsibility[] = selected.map(code => ({
      department_code: code,
      responsibilities: lines(responsibilities[code] || ''),
      required_inputs: list(existing.get(code)?.required_inputs),
      expected_outputs: list(existing.get(code)?.expected_outputs),
    }))

    const sequence = list(analysis.execution_sequence).filter(code => selected.includes(code))
    for (const code of selected) if (!sequence.includes(code)) sequence.push(code)

    const next: WorkspaceAnalysis = {
      ...analysis,
      primary_department_code: primary,
      supporting_department_codes: supporting.filter(code => code !== primary),
      department_responsibilities: nextResponsibilities,
      execution_sequence: sequence,
      interdepartmental_dependencies: list(analysis.interdepartmental_dependencies).filter(item =>
        item.department_codes.every(code => selected.includes(code))
      ),
      technical_methodology: lines(methodology),
      expected_deliverables: lines(deliverables),
      software_recommendations: lines(software),
      equipment_recommendations: lines(equipment),
    }

    lock.current = true
    setBusy(true)
    setError('')
    setConflict(false)
    try {
      await workspaceApi.updateRecommendation(
        detail.workspace.id,
        detail.current_version,
        next,
        remarks.trim()
      )
      await onChanged('Modification saved as a new version. The original AI recommendation is preserved.')
    } catch (err) {
      if (errorStatus(err) === 409) setConflict(true)
      setError(errorText(err, 'Saving the modification failed'))
    } finally {
      lock.current = false
      setBusy(false)
    }
  }

  async function regenerate() {
    if (lock.current) return
    lock.current = true
    setBusy(true)
    setError('')
    try {
      await onRegenerate(
        regenNote.trim() || 'Revise the recommendation using the latest conversation and documents.'
      )
      setRegenNote('')
    } catch (err) {
      setError(errorText(err, 'AI regeneration failed'))
    } finally {
      lock.current = false
      setBusy(false)
    }
  }

  return (
    <div className="bdw-form">
      <p className="bdw-muted">
        Changes are saved as version {detail.current_version + 1}. The original AI
        recommendation is never overwritten.
      </p>

      {error && (
        <div className="bdw-error" role="alert">
          {error}
          {conflict && (
            <button type="button" className="bdw-link" onClick={() => onChanged()}>
              Reload latest version
            </button>
          )}
        </div>
      )}

      <label className="bdw-field">
        <span>Primary department</span>
        <select value={primary} onChange={e => setPrimary(e.target.value)} disabled={busy}>
          <option value="">Select from department master</option>
          {departments.map(item => (
            <option key={item.code} value={item.code}>{item.label}</option>
          ))}
        </select>
      </label>

      <fieldset className="bdw-field">
        <span>Supporting departments</span>
        <div className="bdw-checks">
          {departments.filter(item => item.code !== primary).map(item => (
            <label key={item.code}>
              <input
                type="checkbox"
                checked={supporting.includes(item.code)}
                onChange={() => toggleSupporting(item.code)}
                disabled={busy}
              />
              {item.label}
            </label>
          ))}
        </div>
      </fieldset>

      {selected.map(code => (
        <label key={code} className="bdw-field">
          <span>Responsibilities — {label(code)} (one per line)</span>
          <textarea
            rows={3}
            value={responsibilities[code] || ''}
            onChange={e => setResponsibilities(previous => ({ ...previous, [code]: e.target.value }))}
            disabled={busy}
          />
        </label>
      ))}

      <label className="bdw-field">
        <span>Technical methodology (one step per line)</span>
        <textarea rows={4} value={methodology} onChange={e => setMethodology(e.target.value)} disabled={busy} />
      </label>
      <label className="bdw-field">
        <span>Deliverables (one per line)</span>
        <textarea rows={3} value={deliverables} onChange={e => setDeliverables(e.target.value)} disabled={busy} />
      </label>
      <label className="bdw-field">
        <span>Software (one per line)</span>
        <textarea rows={2} value={software} onChange={e => setSoftware(e.target.value)} disabled={busy} />
      </label>
      <label className="bdw-field">
        <span>Equipment (one per line)</span>
        <textarea rows={2} value={equipment} onChange={e => setEquipment(e.target.value)} disabled={busy} />
      </label>
      <label className="bdw-field">
        <span>Reason for modification *</span>
        <textarea
          rows={2}
          maxLength={2000}
          value={remarks}
          onChange={e => setRemarks(e.target.value)}
          placeholder="e.g. Client confirmed classified LiDAR is available, so no fresh acquisition is needed"
          disabled={busy}
        />
      </label>

      <div className="bdw-actions">
        <button type="button" className="bd-ai-button-primary" onClick={save} disabled={busy}>
          <PencilLine size={15} /> {busy ? 'Saving…' : 'Save modification'}
        </button>
      </div>

      <hr />

      <label className="bdw-field">
        <span>Request AI regeneration (optional instruction)</span>
        <textarea
          rows={2}
          maxLength={4000}
          value={regenNote}
          onChange={e => setRegenNote(e.target.value)}
          placeholder="e.g. Re-check the department sequence given the client's existing LiDAR"
          disabled={busy}
        />
      </label>
      <div className="bdw-actions">
        <button type="button" className="bd-ai-button-secondary" onClick={regenerate} disabled={busy}>
          <RefreshCw size={15} /> Regenerate with AI
        </button>
      </div>
    </div>
  )
}

// --------------------------------------------------
// Versions, differences, sharing, submission and review
// --------------------------------------------------

interface DiffRow {
  field: string
  added: string[]
  removed: string[]
}

function diffAnalyses(
  before: WorkspaceAnalysis,
  after: WorkspaceAnalysis,
  label: (code: string) => string
): DiffRow[] {
  const responsibilityLines = (analysis: WorkspaceAnalysis) =>
    list(analysis.department_responsibilities).flatMap(item =>
      list(item.responsibilities).map(text => `${label(item.department_code)}: ${text}`)
    )

  const fields: [string, (a: WorkspaceAnalysis) => string[]][] = [
    ['Primary department', a => (a.primary_department_code ? [label(a.primary_department_code)] : [])],
    ['Supporting departments', a => list(a.supporting_department_codes).map(label)],
    ['Execution sequence', a => list(a.execution_sequence).map(label)],
    ['Responsibilities', responsibilityLines],
    ['Technical methodology', a => list(a.technical_methodology)],
    ['Deliverables', a => list(a.expected_deliverables)],
    ['Software', a => list(a.software_recommendations)],
    ['Equipment', a => list(a.equipment_recommendations)],
  ]

  return fields
    .map(([field, pick]) => {
      const old = pick(before)
      const now = pick(after)
      return {
        field,
        added: now.filter(item => !old.includes(item)),
        removed: old.filter(item => !now.includes(item)),
      }
    })
    .filter(row => row.added.length || row.removed.length)
}

function ReviewTab({
  detail,
  label,
  isManager,
  isEmployee,
  onChanged,
}: {
  detail: WorkspaceDetail
  label: (code: string) => string
  isManager: boolean
  isEmployee: boolean
  onChanged: Props['onChanged']
}) {
  const original = detail.original_ai_analysis
  const current = detail.current_analysis
  const diff = original && current && detail.current_source !== 'ai'
    ? diffAnalyses(original, current, label)
    : []
  const submission = detail.submission

  return (
    <div className="bdw-form">
      <Block title="Submission status">
        <p>
          {submission
            ? `${submission.reference} — ${submissionLabels[submission.status] || submission.status} (revision ${submission.revision_number})`
            : 'Not yet submitted to the BD Manager'}
        </p>
      </Block>

      <Block title="Original AI vs final recommendation">
        {!original ? (
          <p className="bdw-muted">No AI recommendation yet.</p>
        ) : diff.length === 0 ? (
          <p className="bdw-muted">The current recommendation matches the original AI output.</p>
        ) : (
          <div className="bdw-diff">
            {diff.map(row => (
              <div key={row.field}>
                <strong><GitCompare size={13} /> {row.field}</strong>
                {row.removed.map(item => <p key={`-${item}`} className="bdw-del">− {item}</p>)}
                {row.added.map(item => <p key={`+${item}`} className="bdw-add">+ {item}</p>)}
              </div>
            ))}
          </div>
        )}
      </Block>

      <Block title="Version history">
        {detail.versions.length ? (
          <ol className="bdw-versions">
            {detail.versions.map(version => (
              <li key={version.id}>
                <strong>v{version.version_number}</strong>{' '}
                <em className={`bdw-source bdw-source-${version.source}`}>
                  {version.source === 'ai' ? 'AI' : 'Employee'}
                </em>{' '}
                {version.created_by && <span>by {version.created_by}</span>}{' '}
                <small>{new Date(version.created_at).toLocaleString()}</small>
                {version.remarks && <p>Reason: {version.remarks}</p>}
              </li>
            ))}
          </ol>
        ) : <p className="bdw-muted">No versions yet.</p>}
      </Block>

      {(detail.is_owner || isManager) && <ProjectDetails detail={detail} onChanged={onChanged} />}
      {isEmployee && detail.is_owner && <SubmitBox detail={detail} onChanged={onChanged} />}
      {isManager && <ManagerBox detail={detail} onChanged={onChanged} />}
    </div>
  )
}

function ProjectDetails({ detail, onChanged }: { detail: WorkspaceDetail; onChanged: Props['onChanged'] }) {
  const { workspace } = detail
  const analysis = detail.current_analysis
  const suggested = [analysis?.project_summary, analysis?.scope_of_work].filter(Boolean).join('\n\n')
  const [clientName, setClientName] = useState(workspace.client_name)
  const [reference, setReference] = useState(workspace.project_reference)
  const [requirements, setRequirements] = useState(detail.requirements_text || suggested)
  const [clientId, setClientId] = useState<string>(workspace.client_id ? String(workspace.client_id) : '')
  const [projectId, setProjectId] = useState<string>(workspace.project_id ? String(workspace.project_id) : '')
  const [options, setOptions] = useState<LinkOptions | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const editable = detail.is_owner && !['pending_review', 'approved'].includes(detail.submission?.status || '')

  useEffect(() => {
    if (!detail.is_owner) return
    let active = true
    workspaceApi.linkOptions()
      .then(result => { if (active) setOptions(result) })
      .catch(() => { if (active) setOptions({ clients: [], projects: [] }) })
    return () => { active = false }
  }, [detail.is_owner])

  const projects = (options?.projects || []).filter(item => !clientId || item.client_id === Number(clientId))

  function pickClient(value: string) {
    setClientId(value)
    const client = options?.clients.find(item => String(item.id) === value)
    if (client) setClientName(client.name)
    if (value && projectId && !projects.some(item => String(item.id) === projectId && item.client_id === Number(value))) {
      setProjectId('')
    }
  }

  function pickProject(value: string) {
    setProjectId(value)
    const project = options?.projects.find(item => String(item.id) === value)
    if (project) {
      setReference(project.code || project.name)
      if (project.client_id) {
        setClientId(String(project.client_id))
        if (project.client_name) setClientName(project.client_name)
      }
    }
  }

  async function save() {
    if (requirements.trim() && requirements.trim().length < 20) {
      setError('The requirement summary needs at least 20 characters.')
      return
    }
    setBusy(true)
    setError('')
    try {
      await workspaceApi.update(workspace.id, {
        client_name: clientName.trim() || undefined,
        project_reference: reference.trim() || undefined,
        requirements: requirements.trim() || undefined,
        client_id: clientId ? Number(clientId) : null,
        project_id: projectId ? Number(projectId) : null,
      })
      await onChanged('Project details saved.')
    } catch (err) {
      setError(errorText(err, 'Saving project details failed'))
    } finally {
      setBusy(false)
    }
  }

  if (!editable) {
    return (
      <Block title="Project details">
        <p><strong>Client:</strong> {workspace.client_name || 'Not specified'}</p>
        <p><strong>Project reference:</strong> {workspace.project_reference || 'Not specified'}</p>
        {detail.requirements_text && <p style={{ whiteSpace: 'pre-wrap' }}>{detail.requirements_text}</p>}
      </Block>
    )
  }

  return (
    <Block title="Project details (required for submission)">
      {error && <div className="bdw-error" role="alert">{error}</div>}
      {options && (options.clients.length > 0 || options.projects.length > 0) && (
        <div className="bdw-two">
          <label className="bdw-field">
            <span><Link2 size={11} /> Link existing client</span>
            <select value={clientId} onChange={e => pickClient(e.target.value)} disabled={busy}>
              <option value="">Not linked</option>
              {options.clients.map(item => <option key={item.id} value={item.id}>{item.name} ({item.code})</option>)}
            </select>
          </label>
          <label className="bdw-field">
            <span><Link2 size={11} /> Link existing project</span>
            <select value={projectId} onChange={e => pickProject(e.target.value)} disabled={busy}>
              <option value="">Not linked</option>
              {projects.map(item => <option key={item.id} value={item.id}>{item.name} ({item.code})</option>)}
            </select>
          </label>
        </div>
      )}
      <div className="bdw-two">
        <label className="bdw-field">
          <span>Client name</span>
          <input value={clientName} maxLength={160} onChange={e => setClientName(e.target.value)} disabled={busy} />
        </label>
        <label className="bdw-field">
          <span>Project / enquiry reference</span>
          <input value={reference} maxLength={160} onChange={e => setReference(e.target.value)} disabled={busy} />
        </label>
      </div>
      <label className="bdw-field">
        <span>Client requirement summary (20+ characters)</span>
        <textarea rows={4} maxLength={10000} value={requirements} onChange={e => setRequirements(e.target.value)} disabled={busy} />
      </label>
      <div className="bdw-actions">
        <button type="button" className="bd-ai-button-secondary" onClick={() => void save()} disabled={busy}>
          <Save size={15} /> Save details
        </button>
      </div>
    </Block>
  )
}

function SubmitBox({ detail, onChanged }: { detail: WorkspaceDetail; onChanged: Props['onChanged'] }) {
  const [verified, setVerified] = useState(false)
  const [acknowledged, setAcknowledged] = useState(false)
  const [revisionNote, setRevisionNote] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const lock = useRef(false)

  const analysis = detail.current_analysis
  const status = detail.submission?.status
  const openQuestions = list(analysis?.clarification_questions).filter(item => item.trim())
  const missing = list(analysis?.missing_information).filter(item => item.trim())
  const isRevision = status === 'returned'
  const blocked = status === 'pending_review' || status === 'approved'
  const detailsMissing =
    !detail.workspace.client_name.trim() ||
    !detail.workspace.project_reference.trim() ||
    (detail.requirements_text || '').trim().length < 20

  async function submit() {
    if (lock.current) return
    lock.current = true
    setBusy(true)
    setError('')
    try {
      const result = await workspaceApi.submit(detail.workspace.id, verified, acknowledged, revisionNote.trim())
      await onChanged(`Technical brief ${result.workflow_action} to the BD Manager${result.reference ? ` (${result.reference})` : ''}.`)
    } catch (err) {
      setError(errorText(err, 'Submission failed'))
    } finally {
      lock.current = false
      setBusy(false)
    }
  }

  return (
    <Block title="Submit to BD Manager">
      {blocked ? (
        <p className="bdw-muted">
          {status === 'approved'
            ? 'This brief has been approved by the BD Manager.'
            : 'This brief is awaiting BD Manager review.'}
        </p>
      ) : !analysis ? (
        <p className="bdw-muted">Generate an AI analysis before submitting.</p>
      ) : (
        <>
          {detailsMissing && (
            <div className="bdw-warning">
              Save the client name, project reference and requirement summary above before submitting.
            </div>
          )}
          {openQuestions.length > 0 && (
            <div className="bdw-warning">
              {openQuestions.length} clarification question(s) remain. Answer them in the
              conversation and update the analysis before submitting.
            </div>
          )}
          {error && <div className="bdw-error" role="alert">{error}</div>}
          <label className="bdw-check">
            <input type="checkbox" checked={verified} onChange={e => setVerified(e.target.checked)} disabled={busy} />
            I have reviewed and verified this recommendation.
          </label>
          {missing.length > 0 && (
            <label className="bdw-check">
              <input type="checkbox" checked={acknowledged} onChange={e => setAcknowledged(e.target.checked)} disabled={busy} />
              I acknowledge {missing.length} item(s) of missing information.
            </label>
          )}
          {isRevision && (
            <label className="bdw-field">
              <span>Revision note for the manager *</span>
              <textarea rows={2} maxLength={2000} value={revisionNote} onChange={e => setRevisionNote(e.target.value)} disabled={busy} />
            </label>
          )}
          <div className="bdw-actions">
            <button
              type="button"
              className="bd-ai-button-primary"
              onClick={submit}
              disabled={
                busy || !verified || openQuestions.length > 0 || detailsMissing ||
                (missing.length > 0 && !acknowledged) ||
                (isRevision && !revisionNote.trim())
              }
            >
              <Send size={15} /> {isRevision ? 'Resubmit to manager' : 'Submit to manager'}
            </button>
          </div>
        </>
      )}
    </Block>
  )
}

function ManagerBox({ detail, onChanged }: { detail: WorkspaceDetail; onChanged: Props['onChanged'] }) {
  const [employees, setEmployees] = useState<EligibleEmployee[]>([])
  const [selected, setSelected] = useState<number[]>([])
  const [shareRemarks, setShareRemarks] = useState('')
  const [clarification, setClarification] = useState('')
  const [reviewNote, setReviewNote] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const lock = useRef(false)

  useEffect(() => {
    let active = true
    workspaceApi.eligibleEmployees()
      .then(result => { if (active) setEmployees(result.items) })
      .catch(err => { if (active) setError(errorText(err, 'Could not load BD employees')) })
    return () => { active = false }
  }, [])

  const participantIds = new Set(detail.participants.map(item => item.user_id))
  const submission = detail.submission
  const canReview = submission?.status === 'pending_review'

  async function run(action: () => Promise<unknown>, notice: string) {
    if (lock.current) return
    lock.current = true
    setBusy(true)
    setError('')
    try {
      await action()
      await onChanged(notice)
    } catch (err) {
      setError(errorText(err, 'Action failed'))
    } finally {
      lock.current = false
      setBusy(false)
    }
  }

  function share() {
    if (!selected.length) {
      setError('Select at least one BD employee.')
      return
    }
    void run(async () => {
      await workspaceApi.share(detail.workspace.id, selected, shareRemarks.trim(), clarification.trim())
      setSelected([])
      setShareRemarks('')
      setClarification('')
    }, 'Workspace shared with the selected employees.')
  }

  function review(decision: 'approve' | 'return', prefix = '') {
    if (!submission) return
    const note = reviewNote.trim()
    if (decision === 'return' && !note) {
      setError('Manager remarks are required to return the brief.')
      return
    }
    const verb = decision === 'approve' ? 'approve' : prefix ? 'request revision for' : 'return'
    if (!window.confirm(`Confirm: ${verb} ${submission.reference}?`)) return
    void run(async () => {
      await workspaceApi.review(
        submission.id,
        decision,
        submission.revision_number,
        prefix && note ? `${prefix}: ${note}` : note
      )
      setReviewNote('')
    }, decision === 'approve' ? 'Technical brief approved.' : 'Technical brief returned to the employee.')
  }

  return (
    <>
      {error && <div className="bdw-error" role="alert">{error}</div>}

      <Block title="Share with BD employees">
        <div className="bdw-checks">
          {employees.length === 0 && <p className="bdw-muted">No active BD employees found.</p>}
          {employees.map(employee => (
            <label key={employee.id}>
              <input
                type="checkbox"
                checked={selected.includes(employee.id)}
                disabled={busy || participantIds.has(employee.id)}
                onChange={() =>
                  setSelected(previous =>
                    previous.includes(employee.id)
                      ? previous.filter(id => id !== employee.id)
                      : [...previous, employee.id]
                  )
                }
              />
              {employee.full_name}
              {participantIds.has(employee.id) && <small> (already has access)</small>}
            </label>
          ))}
        </div>
        <label className="bdw-field">
          <span>Manager remarks</span>
          <textarea rows={2} maxLength={2000} value={shareRemarks} onChange={e => setShareRemarks(e.target.value)} disabled={busy} />
        </label>
        <label className="bdw-field">
          <span>Clarification request (optional)</span>
          <textarea rows={2} maxLength={2000} value={clarification} onChange={e => setClarification(e.target.value)} disabled={busy} />
        </label>
        <div className="bdw-actions">
          <button type="button" className="bd-ai-button-secondary" onClick={share} disabled={busy || !selected.length}>
            <Share2 size={15} /> Share analysis
          </button>
        </div>
      </Block>

      <Block title="Manager decision">
        {!submission ? (
          <p className="bdw-muted">The employee has not submitted this brief yet.</p>
        ) : !canReview ? (
          <p className="bdw-muted">
            {submissionLabels[submission.status] || submission.status}. No decision is pending.
          </p>
        ) : (
          <>
            <label className="bdw-field">
              <span>Manager remarks (required to return)</span>
              <textarea rows={3} maxLength={1900} value={reviewNote} onChange={e => setReviewNote(e.target.value)} disabled={busy} />
            </label>
            <div className="bdw-actions">
              <button type="button" className="bd-ai-button-secondary" onClick={() => review('return', 'Clarification required')} disabled={busy}>
                <Undo2 size={15} /> Return for clarification
              </button>
              <button type="button" className="bd-ai-button-secondary" onClick={() => review('return', 'Revision requested')} disabled={busy}>
                <PencilLine size={15} /> Request revision
              </button>
              <button type="button" className="bd-ai-button-primary" onClick={() => review('approve')} disabled={busy}>
                <CheckCircle2 size={15} /> Approve
              </button>
            </div>
            <p className="bdw-muted">
              Approval uses the existing BD manager workflow. Department collaboration starts only
              after approval, through the normal OPI project workflow.
            </p>
          </>
        )}
      </Block>
    </>
  )
}
