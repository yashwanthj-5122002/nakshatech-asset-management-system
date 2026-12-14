import { useEffect, useRef, useState } from 'react'
import { apiFetch, getToken, tokenExpiresAt, tokenSessionId } from '../lib/api'

const WARNING_MS = 2 * 60_000
const ACTIVITY_INTERVAL_MS = 10_000
const STATUS_INTERVAL_MS = 60_000
const ACTIVITY_KEY = 'asset_session_activity'

export function useSessionActivity(token: string | null, onExpire: () => void) {
  const [warning, setWarning] = useState(false)
  const continueSession = useRef<() => void>(() => undefined)
  const expire = useRef(onExpire)
  expire.current = onExpire

  useEffect(() => {
    setWarning(false)
    if (!token) return
    const sessionId = tokenSessionId(token)
    const expiresAt = tokenExpiresAt(token)
    if (sessionId === null || expiresAt === null) {
      expire.current()
      return
    }
    const hardDeadline = expiresAt

    let disposed = false
    let deadline: number | null = null
    let deadlineTimer = 0
    let activityTimer = 0
    let lastActivityReport = 0
    const isCurrent = () => !disposed && getToken() === token

    function displayDeadline() {
      window.clearTimeout(deadlineTimer)
      if (!isCurrent() || deadline === null) return
      const remaining = deadline - Date.now()
      if (remaining <= 0) {
        // Another tab may have extended the session while this tab was suspended.
        void checkSession(false, true)
        return
      }
      setWarning(remaining <= WARNING_MS)
      deadlineTimer = window.setTimeout(displayDeadline, remaining > WARNING_MS ? remaining - WARNING_MS : remaining)
    }

    async function checkSession(activity = false, atDeadline = false) {
      const startedAt = Date.now()
      try {
        const result = await apiFetch<{ remaining_ms: number }>(
          activity ? '/auth/session/activity' : '/auth/session',
          activity ? { method: 'POST', keepalive: true } : {},
        )
        if (!isCurrent()) return
        if (result.remaining_ms <= 0) {
          expire.current()
          return
        }
        const nextDeadline = Math.min(startedAt + result.remaining_ms, hardDeadline)
        // A slower response for an earlier read must not overwrite a newer extension.
        deadline = Math.max(deadline ?? 0, nextDeadline)
        if (activity) {
          localStorage.setItem(ACTIVITY_KEY, JSON.stringify({ sessionId, deadline }))
        }
        if (nextDeadline <= Date.now() && atDeadline) {
          deadlineTimer = window.setTimeout(() => void checkSession(false, true), 250)
          return
        }
        displayDeadline()
      } catch {
        // The API client handles revocation via 401. When offline, sign out at the known deadline.
        if (atDeadline && isCurrent() && (deadline ?? hardDeadline) <= Date.now()) expire.current()
      }
    }

    function reportActivity() {
      window.clearTimeout(activityTimer)
      if (!isCurrent()) return
      lastActivityReport = Date.now()
      void checkSession(true)
    }

    function handleInput(event: Event) {
      if (!event.isTrusted || (event instanceof KeyboardEvent && event.repeat)) return
      if (event.target instanceof Element && event.target.closest('.session-idle-warning button')) return
      const now = Date.now()
      const wait = ACTIVITY_INTERVAL_MS - (now - lastActivityReport)
      window.clearTimeout(activityTimer)
      if (wait <= 0 || (deadline !== null && deadline - now <= WARNING_MS)) reportActivity()
      else activityTimer = window.setTimeout(reportActivity, wait)
    }

    function handleStorage(event: StorageEvent) {
      if (event.key !== ACTIVITY_KEY || !event.newValue || !isCurrent()) return
      try {
        const activity = JSON.parse(event.newValue) as { sessionId: number; deadline: number }
        if (activity.sessionId !== sessionId || !Number.isFinite(activity.deadline)) return
        deadline = Math.max(deadline ?? 0, Math.min(activity.deadline, hardDeadline))
        displayDeadline()
      } catch { /* Session status is also checked against the server. */ }
    }

    const onFocus = () => { if (document.visibilityState === 'visible') void checkSession() }
    const inputs = ['click', 'keydown', 'wheel', 'touchstart']
    for (const input of inputs) window.addEventListener(input, handleInput, { passive: true })
    window.addEventListener('storage', handleStorage)
    window.addEventListener('focus', onFocus)
    document.addEventListener('visibilitychange', onFocus)
    const statusTimer = window.setInterval(() => void checkSession(), STATUS_INTERVAL_MS)
    const hardTimer = window.setTimeout(() => { if (isCurrent()) expire.current() }, Math.max(0, hardDeadline - Date.now()))
    continueSession.current = reportActivity
    void checkSession()

    return () => {
      disposed = true
      window.clearTimeout(deadlineTimer)
      window.clearTimeout(activityTimer)
      window.clearInterval(statusTimer)
      window.clearTimeout(hardTimer)
      for (const input of inputs) window.removeEventListener(input, handleInput)
      window.removeEventListener('storage', handleStorage)
      window.removeEventListener('focus', onFocus)
      document.removeEventListener('visibilitychange', onFocus)
      continueSession.current = () => undefined
    }
  }, [token])

  return { warning, continueSession: () => continueSession.current() }
}
