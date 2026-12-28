// ChatGPT-style BD AI technical assistant.
// Left: conversations. Centre: chat with a bottom composer.
// Right (toggle): Project Analysis / brief / review panel.
// A draft conversation is created automatically on the first message;
// project details are only required when a formal brief is submitted.

import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  AlertTriangle,
  Bot,
  Check,
  Download,
  FileText,
  Loader2,
  MessageSquarePlus,
  Paperclip,
  PanelRightClose,
  PanelRightOpen,
  Pencil,
  RefreshCw,
  RotateCcw,
  Search,
  Send,
  Sparkles,
  Users,
  X,
} from 'lucide-react'

import {
  errorText,
  submissionLabels,
  workspaceApi,
  type DepartmentOption,
  type WorkspaceDetail,
  type WorkspaceDocument,
  type WorkspaceMessage,
  type WorkspaceSummary,
} from './workspaceApi'
import { WorkspaceAnalysisPanel, type PanelTab } from './WorkspaceAnalysisPanel'
import './bd-ai-workspace.css'

const ACCEPTED = ['.pdf', '.docx', '.xlsx', '.csv', '.txt']
const MAX_FILE_BYTES = 15 * 1024 * 1024
const UPLOAD_PREFIX = 'Uploaded document: '
const BRIEF_REQUEST =
  'Generate the complete technical requirement brief from the whole conversation, ' +
  'the uploaded documents, the confirmed requirements and my corrections.'

const SUGGESTIONS = [
  'I have received a new project.',
  'Help me understand this tender.',
  'Which departments are required for this work?',
  'Client has classified LiDAR data and needs LOD2 building models.',
]

interface Props {
  isManager: boolean
  isEmployee: boolean
}

interface PendingTurn {
  text: string
  files: string[]
  status: 'sending' | 'failed'
  error: string
  // Retry only re-sends the chat turn; documents are already stored.
  workspaceId: number | null
}

export function BDAIWorkspaces({ isManager, isEmployee }: Props) {
  const [departments, setDepartments] = useState<DepartmentOption[]>([])
  const [items, setItems] = useState<WorkspaceSummary[]>([])
  const [search, setSearch] = useState('')
  const [listLoading, setListLoading] = useState(true)
  const [listError, setListError] = useState('')
  const [activeId, setActiveId] = useState<number | null>(null)
  const [detail, setDetail] = useState<WorkspaceDetail | null>(null)
  const [detailError, setDetailError] = useState('')
  const [notice, setNotice] = useState('')
  const [panelOpen, setPanelOpen] = useState(false)
  const [panelTab, setPanelTab] = useState<PanelTab>('analysis')
  // Changes only when the user opens / starts a conversation, so the chat
  // area is not reset while its first message creates the draft.
  const [chatKey, setChatKey] = useState(0)
  const loadSeq = useRef(0)

  useEffect(() => {
    workspaceApi.departments()
      .then(result => setDepartments(result.departments))
      .catch(() => { /* department names fall back to codes */ })
  }, [])

  const loadList = useCallback(async (term: string) => {
    setListLoading(true)
    setListError('')
    try {
      const result = await workspaceApi.list(term)
      setItems(result.items)
    } catch (err) {
      setListError(errorText(err, 'Could not load conversations'))
    } finally {
      setListLoading(false)
    }
  }, [])

  useEffect(() => {
    const timer = window.setTimeout(() => { void loadList(search.trim()) }, 300)
    return () => window.clearTimeout(timer)
  }, [search, loadList])

  const loadDetail = useCallback(async (id: number) => {
    const seq = ++loadSeq.current
    try {
      const result = await workspaceApi.detail(id)
      if (seq === loadSeq.current) {
        setDetail(result)
        setDetailError('')
      }
    } catch (err) {
      if (seq === loadSeq.current) {
        setDetail(null)
        setDetailError(errorText(err, 'Could not open the conversation'))
      }
    }
  }, [])

  function openConversation(id: number) {
    if (id === activeId) return
    setNotice('')
    setDetailError('')
    setDetail(null)
    setActiveId(id)
    setChatKey(key => key + 1)
    void loadDetail(id)
  }

  function newConversation() {
    loadSeq.current++
    setActiveId(null)
    setDetail(null)
    setNotice('')
    setDetailError('')
    setPanelOpen(false)
    setChatKey(key => key + 1)
  }

  async function refresh(message?: string) {
    if (activeId != null) await loadDetail(activeId)
    void loadList(search.trim())
    if (message) setNotice(message)
  }

  async function regenerate(message: string) {
    if (activeId == null) return
    await workspaceApi.analyse(activeId, message)
    await refresh('Analysis updated.')
  }

  return (
    <div className={`bdc-shell${panelOpen && detail ? ' with-panel' : ''}`}>
      <ConversationList
        items={items}
        activeId={activeId}
        search={search}
        loading={listLoading}
        error={listError}
        isManager={isManager}
        onSearch={setSearch}
        onOpen={openConversation}
        onNew={newConversation}
        onRenamed={() => { void loadList(search.trim()); if (activeId != null) void loadDetail(activeId) }}
      />

      <ChatArea
        key={chatKey}
        activeId={activeId}
        detail={detail}
        detailError={detailError}
        notice={notice}
        panelOpen={panelOpen}
        onDismissNotice={() => setNotice('')}
        onTogglePanel={() => setPanelOpen(open => !open)}
        onCreated={(summary) => {
          loadSeq.current++
          setActiveId(summary.id)
          setItems(previous => [summary, ...previous.filter(item => item.id !== summary.id)])
        }}
        onLoaded={async (id) => {
          await loadDetail(id)
          void loadList(search.trim())
        }}
        onBrief={async () => {
          await regenerate(BRIEF_REQUEST)
          setPanelTab('analysis')
          setPanelOpen(true)
        }}
      />

      {panelOpen && detail && (
        <WorkspaceAnalysisPanel
          detail={detail}
          departments={departments}
          isManager={isManager}
          isEmployee={isEmployee}
          tab={panelTab}
          onTab={setPanelTab}
          onClose={() => setPanelOpen(false)}
          onChanged={refresh}
          onRegenerate={regenerate}
        />
      )}
    </div>
  )
}

// --------------------------------------------------
// Left sidebar
// --------------------------------------------------

function ConversationList({
  items,
  activeId,
  search,
  loading,
  error,
  isManager,
  onSearch,
  onOpen,
  onNew,
  onRenamed,
}: {
  items: WorkspaceSummary[]
  activeId: number | null
  search: string
  loading: boolean
  error: string
  isManager: boolean
  onSearch: (value: string) => void
  onOpen: (id: number) => void
  onNew: () => void
  onRenamed: () => void
}) {
  // Project-wise history: conversations linked to a client / project are
  // grouped under it; the rest are listed as recent conversations.
  const groups = useMemo(() => {
    const projects = new Map<string, WorkspaceSummary[]>()
    const recent: WorkspaceSummary[] = []
    for (const item of items) {
      const key = [item.client_name, item.project_reference].filter(Boolean).join(' · ')
      if (key) {
        projects.set(key, [...(projects.get(key) || []), item])
      } else {
        recent.push(item)
      }
    }
    return { recent, projects: Array.from(projects.entries()) }
  }, [items])

  return (
    <nav className="bdc-sidebar" aria-label="Conversations">
      <button type="button" className="bdc-new" onClick={onNew}>
        <MessageSquarePlus size={16} /> New conversation
      </button>

      <label className="bdc-search">
        <Search size={14} />
        <input
          value={search}
          onChange={e => onSearch(e.target.value)}
          placeholder="Search conversations"
          aria-label="Search conversations"
        />
      </label>

      {error && <div className="bdw-error">{error}</div>}

      <div className="bdc-history">
        {loading && !items.length ? (
          <p className="bdw-muted">Loading…</p>
        ) : !items.length ? (
          <p className="bdw-muted">{search ? 'No matching conversations.' : 'No conversations yet.'}</p>
        ) : (
          <>
            {groups.recent.length > 0 && (
              <>
                <h5>Recent</h5>
                {groups.recent.map(item => (
                  <ConversationItem key={item.id} item={item} active={item.id === activeId} isManager={isManager} onOpen={onOpen} onRenamed={onRenamed} />
                ))}
              </>
            )}
            {groups.projects.map(([project, conversations]) => (
              <div key={project}>
                <h5 title={project}>{project}</h5>
                {conversations.map(item => (
                  <ConversationItem key={item.id} item={item} active={item.id === activeId} isManager={isManager} onOpen={onOpen} onRenamed={onRenamed} />
                ))}
              </div>
            ))}
          </>
        )}
      </div>
    </nav>
  )
}

function ConversationItem({
  item,
  active,
  isManager,
  onOpen,
  onRenamed,
}: {
  item: WorkspaceSummary
  active: boolean
  isManager: boolean
  onOpen: (id: number) => void
  onRenamed: () => void
}) {
  const [editing, setEditing] = useState(false)
  const [title, setTitle] = useState(item.title)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  async function save() {
    const value = title.trim()
    if (!value || value === item.title) {
      setEditing(false)
      setTitle(item.title)
      return
    }
    setBusy(true)
    try {
      await workspaceApi.update(item.id, { title: value })
      setEditing(false)
      setError('')
      onRenamed()
    } catch (err) {
      setError(errorText(err, 'Rename failed'))
    } finally {
      setBusy(false)
    }
  }

  if (editing) {
    return (
      <div className="bdc-item editing">
        <input
          autoFocus
          value={title}
          maxLength={255}
          disabled={busy}
          onChange={e => setTitle(e.target.value)}
          onKeyDown={e => {
            if (e.key === 'Enter') void save()
            if (e.key === 'Escape') { setEditing(false); setTitle(item.title) }
          }}
          aria-label="Conversation title"
        />
        <button type="button" className="bdc-icon" onClick={() => void save()} disabled={busy} title="Save name"><Check size={14} /></button>
        <button type="button" className="bdc-icon" onClick={() => { setEditing(false); setTitle(item.title) }} title="Cancel"><X size={14} /></button>
        {error && <p className="bdc-item-error">{error}</p>}
      </div>
    )
  }

  return (
    <div className={`bdc-item${active ? ' active' : ''}`}>
      <button type="button" className="bdc-item-open" onClick={() => onOpen(item.id)} title={item.title}>
        <span>{item.title}</span>
        <small>
          {item.submission_status
            ? submissionLabels[item.submission_status] || item.submission_status
            : new Date(item.updated_at).toLocaleDateString()}
          {isManager && item.owner_name ? ` · ${item.owner_name}` : ''}
        </small>
      </button>
      <button type="button" className="bdc-icon bdc-rename" onClick={() => setEditing(true)} title="Rename">
        <Pencil size={13} />
      </button>
    </div>
  )
}

// --------------------------------------------------
// Chat area
// --------------------------------------------------

function ChatArea({
  activeId,
  detail,
  detailError,
  notice,
  panelOpen,
  onDismissNotice,
  onTogglePanel,
  onCreated,
  onLoaded,
  onBrief,
}: {
  activeId: number | null
  detail: WorkspaceDetail | null
  detailError: string
  notice: string
  panelOpen: boolean
  onDismissNotice: () => void
  onTogglePanel: () => void
  onCreated: (summary: WorkspaceSummary) => void
  onLoaded: (id: number) => Promise<void>
  onBrief: () => Promise<void>
}) {
  const [draft, setDraft] = useState('')
  const [files, setFiles] = useState<File[]>([])
  const [consent, setConsent] = useState(false)
  const [teamNote, setTeamNote] = useState(false)
  const [pending, setPending] = useState<PendingTurn | null>(null)
  const [composerError, setComposerError] = useState('')
  const [briefBusy, setBriefBusy] = useState(false)
  const lock = useRef(false)
  const fileInput = useRef<HTMLInputElement>(null)
  const endRef = useRef<HTMLDivElement>(null)

  const isNew = activeId == null
  const loading = !isNew && !detail && !detailError && !pending
  const messages = detail?.messages || []
  const sending = pending?.status === 'sending'
  const hasAnalysis = Boolean(detail?.current_analysis)
  const questions = (detail?.current_analysis?.clarification_questions || []).filter(item => item.trim())
  const lastIsAI = messages.length > 0 && messages[messages.length - 1].sender_type === 'ai'

  useEffect(() => {
    endRef.current?.scrollIntoView({ block: 'end' })
  }, [messages.length, pending?.status])

  function addFiles(list: FileList | null) {
    if (!list) return
    const accepted: File[] = []
    const rejected: string[] = []
    for (const file of Array.from(list)) {
      const extension = file.name.slice(file.name.lastIndexOf('.')).toLowerCase()
      if (!ACCEPTED.includes(extension)) rejected.push(`${file.name} (unsupported type)`)
      else if (file.size > MAX_FILE_BYTES) rejected.push(`${file.name} (over 15 MB)`)
      else if (file.size === 0) rejected.push(`${file.name} (empty file)`)
      else accepted.push(file)
    }
    setFiles(previous => [...previous, ...accepted].slice(0, 10))
    setComposerError(rejected.length ? `Not attached: ${rejected.join(', ')}. Supported: PDF, DOCX, XLSX, CSV, TXT.` : '')
    if (fileInput.current) fileInput.current.value = ''
  }

  async function runChat(workspaceId: number, text: string, fileNames: string[]) {
    setPending({ text, files: fileNames, status: 'sending', error: '', workspaceId })
    try {
      await workspaceApi.chat(workspaceId, text)
      await onLoaded(workspaceId)
      setPending(null)
    } catch (err) {
      await onLoaded(workspaceId).catch(() => undefined)
      setPending({ text, files: fileNames, status: 'failed', error: errorText(err, 'The AI assistant did not respond'), workspaceId })
    }
  }

  async function send(textOverride?: string) {
    if (lock.current) return
    const text = (textOverride ?? draft).trim()
    const queued = files
    if (!text && !queued.length) return
    if (isNew && !consent) {
      setComposerError('Confirm AI processing consent before sending your first message.')
      return
    }

    lock.current = true
    setComposerError('')
    try {
      let workspaceId = activeId
      if (workspaceId == null) {
        const created = await workspaceApi.startConversation()
        workspaceId = created.id
        onCreated(created)
      }

      // Team note: a message for the manager / employees, not the AI.
      if (teamNote && !isNew) {
        if (!text) return
        await workspaceApi.postMessage(workspaceId, text)
        setDraft('')
        await onLoaded(workspaceId)
        return
      }

      setDraft('')
      setFiles([])
      setPending({ text, files: queued.map(file => file.name), status: 'sending', error: '', workspaceId })

      const failures: string[] = []
      for (const file of queued) {
        try {
          await workspaceApi.uploadDocument(workspaceId, file)
        } catch (err) {
          failures.push(`${file.name}: ${errorText(err, 'upload failed')}`)
        }
      }
      if (failures.length) setComposerError(`Upload problem — ${failures.join(' | ')}`)

      if (!text && failures.length === queued.length) {
        setPending(null)
        await onLoaded(workspaceId)
        return
      }

      await runChat(workspaceId, text, queued.map(file => file.name))
    } catch (err) {
      setComposerError(errorText(err, 'Could not send the message'))
      setPending(null)
    } finally {
      lock.current = false
    }
  }

  async function retry() {
    if (!pending?.workspaceId || lock.current) return
    lock.current = true
    try {
      await runChat(pending.workspaceId, pending.text, pending.files)
    } finally {
      lock.current = false
    }
  }

  async function generateBrief() {
    if (lock.current) return
    lock.current = true
    setBriefBusy(true)
    setComposerError('')
    try {
      await onBrief()
    } catch (err) {
      setComposerError(errorText(err, 'Generating the technical brief failed'))
      if (activeId != null) await onLoaded(activeId).catch(() => undefined)
    } finally {
      setBriefBusy(false)
      lock.current = false
    }
  }

  const documents = detail?.documents || []
  const busy = sending || briefBusy

  return (
    <section className="bdc-chat" aria-label="AI conversation">
      <header className="bdc-chat-head">
        <div className="bdc-chat-title">
          <Bot size={18} />
          <div>
            <strong>{detail?.workspace.title || (isNew ? 'New conversation' : 'Loading…')}</strong>
            {detail && (
              <small>
                {[detail.workspace.client_name, detail.workspace.project_reference].filter(Boolean).join(' · ') || 'Not linked to a client or project yet'}
                {detail.submission && ` · ${submissionLabels[detail.submission.status] || detail.submission.status}`}
                {detail.participants.length > 1 && (
                  <> · <Users size={11} /> {detail.participants.map(item => item.full_name).join(', ')}</>
                )}
              </small>
            )}
          </div>
        </div>
        {detail && (
          <div className="bdc-head-actions">
            <button type="button" className="bdc-ghost" onClick={() => void onLoaded(detail.workspace.id)} title="Reload conversation" disabled={busy}>
              <RefreshCw size={14} />
            </button>
            <button type="button" className="bdc-ghost" onClick={() => void generateBrief()} disabled={busy || messages.length === 0}>
              {briefBusy ? <Loader2 size={14} className="bdc-spin" /> : <Sparkles size={14} />} Generate Technical Brief
            </button>
            <button type="button" className="bdc-ghost" onClick={onTogglePanel} aria-pressed={panelOpen}>
              {panelOpen ? <PanelRightClose size={14} /> : <PanelRightOpen size={14} />} Project Analysis
              {hasAnalysis && <em className="bdc-dot">v{detail.current_version}</em>}
            </button>
          </div>
        )}
      </header>

      {notice && (
        <div className="bdw-notice bdc-banner" role="status">
          {notice}
          <button type="button" className="bdc-icon" onClick={onDismissNotice} title="Dismiss"><X size={13} /></button>
        </div>
      )}

      <div className="bdc-thread" aria-live="polite">
        {detailError ? (
          <div className="bdw-error" role="alert">{detailError}</div>
        ) : loading ? (
          <p className="bdw-muted bdc-center"><Loader2 size={16} className="bdc-spin" /> Loading conversation…</p>
        ) : messages.length === 0 && !pending ? (
          <Welcome onPick={text => setDraft(text)} />
        ) : (
          <>
            {messages.map(message => (
              <MessageBubble key={message.id} message={message} documents={documents} workspaceId={detail?.workspace.id ?? 0} />
            ))}
            {pending && (
              <>
                {(pending.text || pending.files.length > 0) && !messages.some(m => m.content === pending.text && m.sender_type !== 'ai' && pending.text) && (
                  <div className="bdc-msg bdc-user">
                    {pending.status === 'sending' && pending.files.map(name => (
                      <span key={name} className="bdc-attachment"><FileText size={13} /> {name}</span>
                    ))}
                    {pending.text && <p>{pending.text}</p>}
                  </div>
                )}
                {pending.status === 'sending' ? (
                  <div className="bdc-msg bdc-ai bdc-typing" role="status">
                    <Loader2 size={14} className="bdc-spin" />
                    {pending.files.length ? 'Reading the documents and thinking…' : 'Thinking…'}
                  </div>
                ) : (
                  <div className="bdc-msg bdc-failed" role="alert">
                    <AlertTriangle size={15} />
                    <div>
                      <p>{pending.error}</p>
                      <div className="bdc-failed-actions">
                        <button type="button" onClick={() => void retry()}><RotateCcw size={13} /> Retry</button>
                        <button type="button" onClick={() => { setDraft(pending.text); setPending(null) }}>Edit message</button>
                      </div>
                    </div>
                  </div>
                )}
              </>
            )}
            {briefBusy && (
              <div className="bdc-msg bdc-ai bdc-typing" role="status">
                <Loader2 size={14} className="bdc-spin" /> Preparing the technical brief…
              </div>
            )}
          </>
        )}
        <div ref={endRef} />
      </div>

      {/* Follow-up questions from the latest analysis */}
      {questions.length > 0 && lastIsAI && !busy && (
        <div className="bdc-followups">
          {questions.slice(0, 4).map(question => (
            <button
              key={question}
              type="button"
              onClick={() => setDraft(previous => `${previous ? `${previous}\n` : ''}${question}\n→ `)}
              title="Answer this question"
            >
              {question}
            </button>
          ))}
        </div>
      )}

      {/* Composer */}
      <div className="bdc-composer">
        {composerError && <div className="bdw-error">{composerError}</div>}

        {files.length > 0 && (
          <div className="bdc-attachments">
            {files.map((file, index) => (
              <span key={`${file.name}-${index}`} className="bdc-attachment">
                <FileText size={13} /> {file.name}
                <small>{Math.max(1, Math.round(file.size / 1024))} KB</small>
                <button type="button" onClick={() => setFiles(previous => previous.filter((_, i) => i !== index))} title={`Remove ${file.name}`} aria-label={`Remove ${file.name}`}>
                  <X size={12} />
                </button>
              </span>
            ))}
          </div>
        )}

        <div className={`bdc-input${teamNote ? ' team' : ''}`}>
          <button
            type="button"
            className="bdc-icon bdc-attach"
            title="Attach documents (PDF, DOCX, XLSX, CSV, TXT)"
            aria-label="Attach documents"
            onClick={() => fileInput.current?.click()}
            disabled={busy || teamNote}
          >
            <Paperclip size={17} />
          </button>
          <input ref={fileInput} type="file" multiple hidden accept={ACCEPTED.join(',')} onChange={e => addFiles(e.target.files)} />
          <textarea
            rows={1}
            maxLength={4000}
            value={draft}
            onChange={e => {
              setDraft(e.target.value)
              e.target.style.height = 'auto'
              e.target.style.height = `${Math.min(e.target.scrollHeight, 220)}px`
            }}
            onKeyDown={e => {
              if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
                e.preventDefault()
                void send()
              }
            }}
            placeholder={teamNote ? 'Write a note to the BD team (not sent to the AI)…' : 'Message the technical assistant…'}
            aria-label="Message"
            disabled={busy}
          />
          <button
            type="button"
            className="bdc-send"
            onClick={() => void send()}
            disabled={busy || (!draft.trim() && (!files.length || teamNote))}
            title={teamNote ? 'Post team note' : 'Send'}
            aria-label="Send"
          >
            {sending ? <Loader2 size={16} className="bdc-spin" /> : <Send size={16} />}
          </button>
        </div>

        <div className="bdc-composer-foot">
          {isNew ? (
            <label className="bdw-check">
              <input type="checkbox" checked={consent} onChange={e => setConsent(e.target.checked)} />
              I confirm this information is approved for processing through the AI provider.
            </label>
          ) : (
            <label className="bdw-check" title="Messages for the BD Manager / employees without calling the AI">
              <input type="checkbox" checked={teamNote} onChange={e => setTeamNote(e.target.checked)} />
              Team note (to {detail?.participants.length && detail.participants.length > 1 ? 'participants / manager' : 'the BD Manager'}, not the AI)
            </label>
          )}
          <span>Enter to send · Shift+Enter for a new line · AI output requires human verification</span>
        </div>
      </div>
    </section>
  )
}

function Welcome({ onPick }: { onPick: (text: string) => void }) {
  return (
    <div className="bdc-welcome">
      <div className="bdc-welcome-icon"><Bot size={30} /></div>
      <h2>How can I help with your project?</h2>
      <p>
        Describe a client requirement, ask a technical question or attach a tender
        (PDF, DOCX, XLSX, CSV, TXT). I will ask what I need, recommend departments from
        the OPI department master and build the project analysis as we talk.
      </p>
      <div className="bdc-suggestions">
        {SUGGESTIONS.map(text => (
          <button key={text} type="button" onClick={() => onPick(text)}>{text}</button>
        ))}
      </div>
    </div>
  )
}

function MessageBubble({
  message,
  documents,
  workspaceId,
}: {
  message: WorkspaceMessage
  documents: WorkspaceDocument[]
  workspaceId: number
}) {
  const [error, setError] = useState('')

  if (message.content.startsWith(UPLOAD_PREFIX)) {
    const name = message.content.slice(UPLOAD_PREFIX.length)
    const doc = documents.find(item => item.filename === name)
    const note = doc ? [doc.error, ...(doc.extraction?.warnings || [])].filter(Boolean).join(' ') : 'This document was removed.'
    return (
      <div className={`bdc-msg bdc-user bdc-doc${message.sender_type === 'manager' ? ' bdc-manager' : ''}`}>
        <span className="bdc-attachment">
          <FileText size={13} /> {name}
          {doc && (
            <em className={`bdw-doc-status bdw-doc-${doc.status}`}>
              {doc.status === 'processed' ? 'Extracted' : doc.status === 'needs_ocr' ? 'Needs OCR' : 'Unreadable'}
            </em>
          )}
          {doc && (
            <button
              type="button"
              title="Download"
              onClick={() => void workspaceApi.downloadDocument(workspaceId, doc).catch(err => setError(errorText(err)))}
            >
              <Download size={12} />
            </button>
          )}
        </span>
        {note && <small className="bdc-doc-note">{note}</small>}
        {error && <small className="bdc-doc-note">{error}</small>}
      </div>
    )
  }

  if (message.sender_type === 'ai') {
    return (
      <div className="bdc-msg bdc-ai">
        <div className="bdc-avatar"><Bot size={14} /></div>
        <div>
          <p>{message.content}</p>
          {message.kind === 'analysis' && <small className="bdc-meta">Project analysis updated</small>}
        </div>
      </div>
    )
  }

  const system = message.kind === 'share' || message.kind === 'submission'
  return (
    <div className={`bdc-msg ${system ? 'bdc-system' : message.sender_type === 'manager' ? 'bdc-user bdc-manager' : 'bdc-user'}`}>
      {(message.sender_type === 'manager' || message.kind === 'remark' || system) && (
        <small className="bdc-meta">
          {message.sender_name || message.sender_type}
          {message.sender_type === 'manager' ? ' · BD Manager' : ''}
          {message.kind === 'remark' ? ' · team note' : ''}
        </small>
      )}
      <p>{message.content}</p>
      <small className="bdc-time">{new Date(message.created_at).toLocaleString()}</small>
    </div>
  )
}
