import type { Role } from '../types'

/** Admin verifies claims under its own path; Finance and Management use the Finance one. */
export function claimsPath(role?: Role): string {
  return role === 'admin' ? '/admin/claims' : '/finance/claims'
}

/** Turn any staff claim link into the signed-in role's own path. Other links are returned unchanged. */
export function claimPathForRole(path: string, role?: Role): string {
  return path.replace(/^\/(?:finance|admin)\/claims(?=[/?#]|$)/, claimsPath(role))
}
