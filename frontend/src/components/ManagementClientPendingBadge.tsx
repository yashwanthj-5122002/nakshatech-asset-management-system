import { useEffect, useState } from 'react'
import { useAuth } from '../context/AuthContext'
import { apiFetch } from '../lib/api'

const refreshEvent = 'naksha:management-client-pending-changed'
export function refreshManagementClientPending() {
  window.dispatchEvent(new Event(refreshEvent))
}

export function ManagementClientPendingBadge() {
  const { user } = useAuth()
  const userId = user?.id
  const enabled = user?.role === 'bd' || user?.role === 'bd_employee'
  const [result, setResult] = useState<{ userId: typeof userId; count: number } | null>(null)
  useEffect(() => {
    if (!enabled || userId == null) return
    let disposed = false
    let sequence = 0
    const refresh = () => {
      const request = ++sequence
      void apiFetch<{ count: number }>('/management/client-register/assigned/pending-count')
        .then(data => {
          if (!disposed && request === sequence) setResult({ userId, count: data.count })
        }).catch(() => undefined)
    }
    refresh()
    const timer = window.setInterval(refresh, 10000)
    window.addEventListener(refreshEvent, refresh)
    window.addEventListener('focus', refresh)
    return () => {
      disposed = true
      window.clearInterval(timer)
      window.removeEventListener(refreshEvent, refresh)
      window.removeEventListener('focus', refresh)
    }
  }, [enabled, userId])
  const count = enabled && result?.userId === userId ? result?.count ?? 0 : 0
  if (count <= 0) return null
  return <span aria-label={`${count} Management clients awaiting project creation`} title={`${count} Management clients awaiting project creation`} style={{display:'inline-flex',alignItems:'center',justifyContent:'center',background:'#dc2626',color:'#fff',borderRadius:999,minWidth:20,height:20,padding:'0 5px',fontSize:11,fontWeight:700,flexShrink:0,marginLeft:'auto'}}>{count}</span>
}
