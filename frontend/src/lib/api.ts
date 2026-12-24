const API_BASE = import.meta.env.VITE_API_URL || '/api'

export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
    // Login lock: seconds left before another password try, and the lock kind.
    readonly retryAfter: number | null = null,
    readonly lockKind: string | null = null,
  ) {
    super(message)
    this.name = 'ApiError'
  }
}

type ApiValidationIssue = {
  loc?: unknown
  msg?: unknown
  message?: unknown
  detail?: unknown
}

function fieldLabelFromLocation(location: unknown): string {
  if (!Array.isArray(location)) return ''
  const useful = location
    .filter(item => typeof item === 'string' || typeof item === 'number')
    .map(String)
    .filter(item => !['body', 'query', 'path', 'header', 'cookie'].includes(item.toLowerCase()))

  const field = useful.at(-1)
  if (!field || /^\d+$/.test(field)) return ''
  return field
    .replace(/_/g, ' ')
    .replace(/\b\w/g, letter => letter.toUpperCase())
}

function validationIssueMessage(issue: unknown): string | null {
  if (typeof issue === 'string' && issue.trim()) return issue.trim()
  if (!issue || typeof issue !== 'object') return null

  const item = issue as ApiValidationIssue
  const rawMessage =
    (typeof item.msg === 'string' && item.msg) ||
    (typeof item.message === 'string' && item.message) ||
    (typeof item.detail === 'string' && item.detail) ||
    ''

  if (!rawMessage) return null
  const field = fieldLabelFromLocation(item.loc)
  return field ? `${field}: ${rawMessage}` : rawMessage
}

export function apiErrorMessage(payload: unknown, fallback = 'Request failed'): string {
  if (typeof payload === 'string' && payload.trim()) return payload.trim()
  if (!payload || typeof payload !== 'object') return fallback

  const record = payload as Record<string, unknown>
  const detail = record.detail

  if (typeof detail === 'string' && detail.trim()) return detail.trim()

  if (Array.isArray(detail)) {
    const messages = detail
      .map(validationIssueMessage)
      .filter((message): message is string => Boolean(message))
    if (messages.length) return messages.join(' · ')
  }

  const detailMessage = validationIssueMessage(detail)
  if (detailMessage) return detailMessage

  for (const key of ['message', 'error', 'reason']) {
    const value = record[key]
    if (typeof value === 'string' && value.trim()) return value.trim()
  }

  return fallback
}

export function getToken(): string | null {
  return localStorage.getItem('asset_token') ?? sessionStorage.getItem('asset_token')
}

// The backend must continue enforcing 401. Only the frontend session is reset.
export const AUTH_EXPIRED_EVENT = 'naksha:auth-expired'

// Session expiry: the login page shows this message after the token lifetime ends.
export const SESSION_EXPIRED_NOTICE_KEY = 'asset_session_expired'
export const SESSION_EXPIRED_MESSAGE = 'Your session expired. Sign in again.'

/** Expiry time of a JWT in milliseconds, or null when it cannot be read. */
function tokenClaims(token: string | null): { exp?: unknown; sid?: unknown } | null {
  if (!token) return null
  const payloadPart = token.split('.')[1]
  if (!payloadPart) return null
  try {
    const base64 = payloadPart.replace(/-/g, '+').replace(/_/g, '/')
    const padded = base64.padEnd(Math.ceil(base64.length / 4) * 4, '=')
    return JSON.parse(atob(padded)) as { exp?: unknown; sid?: unknown }
  } catch {
    return null
  }
}

export function tokenExpiresAt(token: string | null): number | null {
  const exp = tokenClaims(token)?.exp
  return typeof exp === 'number' ? exp * 1000 : null
}

export function tokenSessionId(token: string | null): number | null {
  const sid = tokenClaims(token)?.sid
  return typeof sid === 'number' ? sid : null
}

export function isSessionExpired(token: string | null): boolean {
  const expiresAt = tokenExpiresAt(token)
  return expiresAt !== null && expiresAt <= Date.now()
}

function notifyExpiredSession(status: number, requestToken: string | null, path: string): void {
  // Wrong credentials on login/setup pages are not an expired ERP session.
  // Ignore stale 401 responses from a previous account after a new login.
  const publicAuth = /^\/auth\/(login$|register\/|forgot-password\/|mfa\/|(?:management|privileged)\/complete-setup$)/
  if (status !== 401 || !requestToken || publicAuth.test(path) || getToken() !== requestToken) return
  window.dispatchEvent(new Event(AUTH_EXPIRED_EVENT))
}

export async function apiFetch<T>(path: string, options: RequestInit = {}): Promise<T> {
  const token = getToken()
  const headers = new Headers(options.headers)
  if (!headers.has('Content-Type') && !(options.body instanceof FormData)) {
    headers.set('Content-Type', 'application/json')
  }
  if (token) headers.set('Authorization', `Bearer ${token}`)

  const response = await fetch(`${API_BASE}${path}`, { cache: 'no-store', ...options, headers })
  if (!response.ok) {
    notifyExpiredSession(response.status, token, path)
    const error = await response.json().catch(() => ({ detail: 'Request failed' }))
    const retryAfter = Number(response.headers.get('retry-after') ?? 0)
    throw new ApiError(
      response.status,
      apiErrorMessage(error),
      retryAfter > 0 ? retryAfter : null,
      response.headers.get('x-auth-lock'),
    )
  }
  if (response.status === 204) return undefined as T
  return response.json() as Promise<T>
}

/**
 * POST/PUT that creates a client or prospect. If the server answers "Duplicate company: ..."
 * the user is asked to Allow (OK) or Deny (Cancel); Allow resends with confirm_company_duplicate.
 * `patch` lets nested payloads (e.g. { client: {...} }) carry the flag. A duplicate e-mail is a hard
 * error and is thrown as usual. Deny throws a DuplicateDeniedError so callers can simply stop.
 */
export class DuplicateDeniedError extends Error {
  constructor() { super('Cancelled: a company with this name already exists.') }
}

export async function apiFetchConfirmDuplicate<T>(
  path: string,
  options: RequestInit,
  withConfirm: (body: Record<string, unknown>) => Record<string, unknown> = body => ({ ...body, confirm_company_duplicate: true }),
): Promise<T> {
  try {
    return await apiFetch<T>(path, options)
  } catch (error) {
    if (!(error instanceof ApiError) || error.status !== 409 || !error.message.startsWith('Duplicate company:')) throw error
    if (!window.confirm(`${error.message.replace('Duplicate company: ', '')}\n\nPress OK to Allow and create it anyway, or Cancel to Deny.`)) {
      throw new DuplicateDeniedError()
    }
    const body = JSON.parse(String(options.body ?? '{}')) as Record<string, unknown>
    return apiFetch<T>(path, { ...options, body: JSON.stringify(withConfirm(body)) })
  }
}

export async function apiBlob(path: string): Promise<Blob> {
  const token = getToken()
  const response = await fetch(`${API_BASE}${path}`, {
    cache: 'no-store',
    headers: token ? { Authorization: `Bearer ${token}` } : {},
  })
  if (!response.ok) {
    notifyExpiredSession(response.status, token, path)
    const error = await response.json().catch(() => ({ detail: 'Request failed' }))
    throw new Error(apiErrorMessage(error))
  }
  return response.blob()
}

export async function downloadFile(path: string, fallbackName: string): Promise<void> {
  const token = getToken()
  const response = await fetch(`${API_BASE}${path}`, {
    headers: token ? { Authorization: `Bearer ${token}` } : {},
  })
  if (!response.ok) {
    notifyExpiredSession(response.status, token, path)
    const error = await response.json().catch(() => ({ detail: 'Download failed' }))
    throw new Error(apiErrorMessage(error, 'Download failed'))
  }
  const blob = await response.blob()
  const disposition = response.headers.get('content-disposition') || ''
  const match = disposition.match(/filename="?([^";]+)"?/)
  const fileName = match?.[1] || fallbackName
  const url = URL.createObjectURL(blob)
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = fileName
  document.body.appendChild(anchor)
  anchor.click()
  anchor.remove()
  URL.revokeObjectURL(url)
}

export async function uploadExcel(path: string, file: File): Promise<Record<string, unknown>> {
  const token = getToken()
  const formData = new FormData()
  formData.append('file', file)
  const response = await fetch(`${API_BASE}${path}`, {
    method: 'POST',
    headers: token ? { Authorization: `Bearer ${token}` } : {},
    body: formData,
  })
  const data = await response.json().catch(() => ({}))
  if (!response.ok) {
    notifyExpiredSession(response.status, token, path)
    throw new Error(apiErrorMessage(data, 'Excel import failed'))
  }
  return data
}
