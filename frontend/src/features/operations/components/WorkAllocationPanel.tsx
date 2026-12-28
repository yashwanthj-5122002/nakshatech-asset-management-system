import { FileSpreadsheet, Loader2, Trash2, Upload } from 'lucide-react'
import { useEffect, useMemo, useState } from 'react'
import { apiFetch, uploadExcel } from '../../../lib/api'

// V8.3 Team Lead Excel-driven work allocation â€” SHARED by Project Operations (/ortho, the
// authoritative entry point) and Production Tracking (which only links here). Both pages use
// the exact same backend endpoints, so there is one source of truth:
//   master-import/preview Â· master-import/commit Â· allocation-options Â· area-files Â· assign-files

export type MasterPreview = {
  filename: string
  project_id: number
  project_code: string
  rows: number
  valid: number
  errors: number
  lots: number
  codes: number
  areas: number
  files: number
  new_rows: number
  skipped_existing: number
  conflicts: { row: number; lot: string; code: string; area_name: string; item_number: string; reason: string }[]
  planned_by_unit: { measurement_type: string; unit: string; quantity: number; rows: number }[]
  lot_list: string[]
}

export type AllocationArea = {
  work_package_id: number
  lot?: string | null
  code?: string | null
  area_name?: string | null
  planned_quantity?: number | null
  planned_unit?: string | null
  supply_date?: string | null
  declared_total_files?: number | null
  file_count: number
  assigned_files?: number
  available_files?: number
  files_completed: number
  production_status: string
  qc_status: string
  qa_status: string
  ready_for_delivery: boolean
  delivered_files: number
}

export type AllocationOptions = {
  project_id: number
  project_code: string
  team_lead_user_id?: number | null
  lots: { lot: string; areas: { code?: string | null; area_name?: string | null; work_package_id: number }[] }[]
  areas: AllocationArea[]
  team: {
    production: { user_id: number; full_name?: string | null }[]
    qc: { user_id: number; full_name?: string | null }[]
    qa: { user_id: number; full_name?: string | null }[]
  }
}

export type AreaFilesResponse = {
  work_package_id: number
  package_code: string
  area_name: string
  lot?: string | null
  planned_quantity?: number | null
  planned_unit?: string | null
  supply_date?: string | null
  declared_total_files?: number | null
  total_files?: number
  assigned_files?: number
  available_files?: number
  remarks?: string | null
  files: {
    work_package_item_id: number
    item_number: string
    item_name?: string | null
    planned_quantity?: number | null
    planned_unit?: string | null
    production_status: string
    production_user_id?: number | null
    production_user?: string | null
    production_target_date?: string | null
    qc_user_id?: number | null
    qa_user_id?: number | null
    qc_user?: string | null
    qa_user?: string | null
    qc_attempts?: number
    qa_attempts?: number
  }[]
  planned_groups: { measurement_type: string; unit: string; quantity: number; rows: number }[]
}

/** One Production employee's assignment draft/saved card for the selected area. */
type ProdAssignment = {
  key: string
  userId: string
  itemIds: number[]
  targetDate: string
  instructions: string
  editing: boolean
}

function fmtQty(value: number | null | undefined): string {
  if (value === null || value === undefined) return '”'
  return Number.isInteger(value) ? String(value) : String(Math.round(value * 1000) / 1000)
}

// ===========================================================================================
// STEP 1 â€” WORK FILE MASTER (upload -> preview -> transactional confirm)
// ===========================================================================================

type ImportedAreaForUndo = {
  work_package_id: number
  source_filename: string
  lot?: string | null
  code: string
  area_name: string
  file_count: number
  can_remove: boolean
  blocked_reason?: string | null
}

export function MasterImportPanel({ projectId, onImported }: { projectId: number; onImported: () => void }) {
  const [allowedProjectId, setAllowedProjectId] = useState<number | null>(null)
  const canImportExcel = allowedProjectId === projectId
  useEffect(() => {
    let active = true
    setAllowedProjectId(null)
    void apiFetch<{ can_import_excel: boolean }>(
      `/operations/workflow/ortho/projects/${projectId}/master-import/permission`,
    ).then(result => {
      if (active && result.can_import_excel) setAllowedProjectId(projectId)
    }).catch(() => { if (active) setAllowedProjectId(null) })
    return () => { active = false }
  }, [projectId])
  const [file, setFile] = useState<File | null>(null)
  const [preview, setPreview] = useState<MasterPreview | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')

  const [removeOpen, setRemoveOpen] = useState(false)
  const [removeLoading, setRemoveLoading] = useState(false)
  const [importAreas, setImportAreas] = useState<ImportedAreaForUndo[]>([])
  const [selectedUndoIds, setSelectedUndoIds] = useState<number[]>([])
  useEffect(() => {
    setRemoveOpen(false)
    setImportAreas([])
    setSelectedUndoIds([])
  }, [projectId])

  async function loadUndoOptions() {
    setRemoveLoading(true); setError('')
    try {
      const response = await apiFetch<{ areas: ImportedAreaForUndo[] }>(
        `/operations/workflow/ortho/projects/${projectId}/master-import/undo-options`,
      )
      setImportAreas(response.areas)
      setSelectedUndoIds([])
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Unable to load imported areas')
    } finally {
      setRemoveLoading(false)
    }
  }

  async function removeImportedAreas() {
    if (!selectedUndoIds.length) return
    const count = importAreas.filter(a => selectedUndoIds.includes(a.work_package_id))
      .reduce((sum, a) => sum + a.file_count, 0)
    if (!window.confirm(
      `Undo ${selectedUndoIds.length} imported area(s) and their ${count} untouched file(s)? ` +
      'This cannot be undone. Assigned or worked files are protected.',
    )) return
    setRemoveLoading(true); setError(''); setNotice('')
    try {
      const result = await apiFetch<{ removed_areas: number; removed_files: number }>(
        `/operations/workflow/ortho/projects/${projectId}/master-import/undo`,
        { method: 'POST', body: JSON.stringify({ package_ids: selectedUndoIds }) },
      )
      setNotice(`Removed ${result.removed_files} unworked file(s) from ${result.removed_areas} area(s).`)
      await loadUndoOptions()
      onImported()
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Unable to undo imported areas')
    } finally {
      setRemoveLoading(false)
    }
  }

  async function previewMaster(selected: File) {
    if (!canImportExcel) return
    setBusy(true); setError(''); setNotice('')
    try {
      const result = await uploadExcel(
        `/operations/workflow/ortho/projects/${projectId}/master-import/preview`, selected,
      ) as unknown as MasterPreview
      setFile(selected)
      setPreview(result)
    } catch (e) {
      setPreview(null); setFile(null)
      setError(e instanceof Error ? e.message : 'Preview failed')
    } finally {
      setBusy(false)
    }
  }

  async function confirmMaster() {
    if (!file || !canImportExcel) return
    setBusy(true); setError(''); setNotice('')
    try {
      const summary = await uploadExcel(
        `/operations/workflow/ortho/projects/${projectId}/master-import/commit`, file,
      ) as unknown as {
        created_packages: number; created_items: number; skipped_existing: number
        conflicts: { reason: string }[]
      }
      setNotice(
        `Imported ${summary.created_items} file(s) into ${summary.created_packages} new area(s)`
        + (summary.skipped_existing ? ` A· ${summary.skipped_existing} already present (skipped)` : '')
        + (summary.conflicts.length
          ? ` A· ${summary.conflicts.length} with existing work history (skipped, never overwritten)`
          : '')
        + '.',
      )
      setPreview(null)
      setFile(null)
      if (removeOpen) void loadUndoOptions()
      onImported()
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Import failed')
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="operations-panel pt-master-panel">
      <header>
        <div>
          <span className="operations-kicker">{canImportExcel ? "PROJECT MANAGER - WORK FILE MASTER" : "IMPORTED WORK FILES"}</span>
          <h2>{canImportExcel ? "Upload the work file (Excel)" : "Imported work files"}</h2>
          {canImportExcel && <p>
            Columns: MARCHE LOTTO 3 , CODE , AREA NAME , FILE NUMBER , PLANNED LENGTH , UOM 
            REMARKS (optional) · FILE NAME (optional). For count-based areas use TOTAL FILES instead
            of FILE NUMBER ” the ERP then creates File 1..N for that Lot/Code/Area (no per-file
            length is invented). You will see a preview first ” nothing is saved until you confirm,
            and files that already have work history are never overwritten.
          </p>}
        </div>
        {canImportExcel && <label className="operations-button">
          <Upload size={15} /> {busy ? 'Working…' : 'Upload Excel'}
          <input
            type="file"
            accept=".csv,.xlsx,.xls"
            hidden
            disabled={busy}
            onChange={(e) => {
              const chosen = e.target.files?.[0]
              e.target.value = ''
              if (chosen) void previewMaster(chosen)
            }}
          />
        </label>}
      </header>
      {error && <div className="operations-alert error">{error}</div>}
      {notice && <div className="operations-alert success">{notice}</div>}
      <div className="operations-actions">
        <button type="button" className="operations-button secondary" disabled={busy || removeLoading}
          onClick={() => {
            if (removeOpen) { setRemoveOpen(false); setSelectedUndoIds([]) }
            else { setRemoveOpen(true); void loadUndoOptions() }
          }}>
          <Trash2 size={15} /> {removeOpen ? 'Hide Imported Files' : 'Manage Imported Files'}
        </button>
      </div>
      {removeOpen && <div className="pt-preview">
        <strong>Undo accidental import (before any allocation or work)</strong>
        <p>Only newly imported, untouched areas can be removed. Select exactly the areas from the wrong Excel; existing work stays protected.</p>
        {removeLoading && <p>Checking imported areas...</p>}
        {!removeLoading && importAreas.length === 0 && <p>No imported areas found for this project.</p>}
        {importAreas.length > 0 && <>
          <div className="operations-actions">
            <label><input type="checkbox"
              checked={importAreas.some(a => a.can_remove) && importAreas.filter(a => a.can_remove).every(a => selectedUndoIds.includes(a.work_package_id))}
              onChange={e => setSelectedUndoIds(e.target.checked ? importAreas.filter(a => a.can_remove).map(a => a.work_package_id) : [])}/>
              {' '}Select all removable areas
            </label>
          </div>
          <div style={{ maxHeight: 250, overflowY: 'auto' }}>
            {importAreas.map(area => <label key={area.work_package_id} style={{ display: 'block', padding: '5px 0' }}>
              <input type="checkbox" disabled={!area.can_remove || busy || removeLoading}
                checked={selectedUndoIds.includes(area.work_package_id)}
                onChange={e => setSelectedUndoIds(current => e.target.checked
                  ? [...current, area.work_package_id]
                  : current.filter(id => id !== area.work_package_id))}/>
              {' '}{area.source_filename} | {area.lot || '-'} / {area.code} / {area.area_name}
              {' '}({area.file_count} file(s))
              {!area.can_remove && <small> - Locked: {area.blocked_reason}</small>}
            </label>)}
          </div>
          <div className="operations-actions">
            <button type="button" className="operations-button secondary"
              disabled={!selectedUndoIds.length || busy || removeLoading}
              onClick={() => { void removeImportedAreas() }}>
              <Trash2 size={15} /> Remove Selected ({selectedUndoIds.length})
            </button>
          </div>
        </>}
      </div>}
      {canImportExcel && preview && (
        <div className="pt-preview">
          <div className="pt-preview-head">
            <strong><FileSpreadsheet size={14} /> {preview.filename}</strong>
            <span>Project {preview.project_code}</span>
          </div>
          <div className="pt-preview-grid">
            <div><span>Rows</span><strong>{preview.rows}</strong></div>
            <div><span>Valid</span><strong>{preview.valid}</strong></div>
            <div><span>Errors</span><strong>{preview.errors}</strong></div>
            <div><span>Lots</span><strong>{preview.lots}</strong></div>
            <div><span>Codes</span><strong>{preview.codes}</strong></div>
            <div><span>Areas</span><strong>{preview.areas}</strong></div>
            <div><span>Files</span><strong>{preview.files}</strong></div>
            <div><span>New rows</span><strong>{preview.new_rows}</strong></div>
            <div><span>Already present</span><strong>{preview.skipped_existing}</strong></div>
            <div><span>With history (skipped)</span><strong>{preview.conflicts.length}</strong></div>
          </div>
          <div className="pt-preview-planned">
            <strong>Planned Quantity</strong>
            <span>
              {preview.planned_by_unit.length
                ? preview.planned_by_unit.map((g) => `${g.quantity} ${g.unit}`).join(' + ')
                : '”'}
            </span>
          </div>
          {preview.conflicts.length > 0 && (
            <ul className="pt-preview-conflicts">
              {preview.conflicts.slice(0, 10).map((c) => (
                <li key={`${c.row}-${c.item_number}`}>
                  Row {c.row} A· {c.lot} / {c.code} / {c.area_name} A, file {c.item_number} ” {c.reason}
                </li>
              ))}
            </ul>
          )}
          <div className="operations-actions">
            <button type="button" className="operations-button secondary" disabled={busy}
              onClick={() => { setPreview(null); setFile(null) }}>
              Cancel
            </button>
            <button type="button" className="operations-button" disabled={busy} onClick={confirmMaster}>
              {busy ? 'Importing¦' : 'Confirm Import'}
            </button>
          </div>
        </div>
      )}
    </section>
  )
}

// ===========================================================================================
// STEP 2 — ALLOCATE IMPORTED WORK (project-scope, V8.6).
// The implementation lives in ProjectAllocationPanel.tsx so there is ONE allocation UI.
// ===========================================================================================
export { ImportedAllocationPanel } from './ProjectAllocationPanel'
