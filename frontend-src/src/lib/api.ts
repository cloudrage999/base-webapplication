import { BASE_URL } from './config'
import { useAuthStore } from '@/store/auth'

export class ApiError extends Error {
  status: number
  constructor(status: number, message: string) {
    super(message)
    this.status = status
    this.name = 'ApiError'
  }
}

interface ApiFetchOptions extends Omit<RequestInit, 'body'> {
  body?: unknown
  auth?: boolean // default true -- attach Authorization header from the auth store
  tokenOverride?: string // use this token instead of the store's (e.g. the
  // short-lived token issued mid forced-password-change, before login() has
  // put anything in the store yet)
}

/**
 * Thin fetch wrapper matching what every old *.js module did by hand:
 * BASE_URL + path, Bearer token, JSON body/response, and surfacing the
 * backend's {detail: "..."} error shape as the thrown error's .message
 * (so existing call-site patterns like `catch (err) { toast(err.message) }`
 * read exactly like the old `alert('...: ' + err.message)` code did).
 */
export async function apiFetch<T>(path: string, options: ApiFetchOptions = {}): Promise<T> {
  const { body, auth = true, tokenOverride, headers, ...rest } = options
  const token = tokenOverride ?? useAuthStore.getState().authToken

  const finalHeaders: Record<string, string> = {
    ...(body !== undefined ? { 'Content-Type': 'application/json' } : {}),
    ...(auth && token ? { Authorization: `Bearer ${token}` } : {}),
    ...(headers as Record<string, string> | undefined),
  }

  const res = await fetch(`${BASE_URL}${path}`, {
    ...rest,
    headers: finalHeaders,
    body: body !== undefined ? JSON.stringify(body) : undefined,
  })

  // The backend this session was pinned to died and the server moved the session to a live one (backend slot_failover.py):
  // adopt the new token so HTTP and the WebSocket route to the new slot. Nothing for the user to do.
  const moved = res.headers.get('X-Session-Token')
  if (moved && auth && !tokenOverride && moved !== token) useAuthStore.setState({ authToken: moved })

  if (!res.ok) {
    let detail = `HTTP ${res.status}`
    try {
      const errJson = await res.json()
      // BUG FIX (2026-09, ported from the old admin.js's _parseApiError):
      // FastAPI's 422 validation errors return `detail` as an ARRAY of
      // {loc, msg, type} objects, not a string -- e.g. whenever
      // validate_password_strength rejects a password. Plain
      // `errJson.detail || detail` silently produced the string
      // "[object Object]" (or a stringified array) instead of the actual
      // useful message. This mirrors that fix here, once, so every
      // apiFetch call site gets a real message instead of each needing
      // its own parsing.
      if (typeof errJson.detail === 'string') {
        detail = errJson.detail
      } else if (Array.isArray(errJson.detail)) {
        detail = errJson.detail.map((e: { msg?: string }) => e.msg || JSON.stringify(e)).join('; ')
      } else if (errJson.detail) {
        detail = JSON.stringify(errJson.detail)
      }
    } catch {
      /* non-JSON error body -- keep the generic HTTP status message */
    }
    // A 401 on an authenticated call means the token is gone/expired: log out ONCE (not once per in-flight request).
    if (res.status === 401 && auth && !tokenOverride && token) void import('./auth-actions').then((m) => m.handleExpiredLogin?.())
    throw new ApiError(res.status, detail)
  }

  if (res.status === 204) return undefined as T
  return res.json() as Promise<T>
}

/** Download an authenticated file (a CSV export, say) and save it under the server's file name, or `fallbackName`. */
export async function apiDownload(path: string, fallbackName: string): Promise<{ rows: number | null }> {
  const token = useAuthStore.getState().authToken
  const res = await fetch(`${BASE_URL}${path}`, { headers: token ? { Authorization: `Bearer ${token}` } : {} })
  if (!res.ok) {
    let detail = `HTTP ${res.status}`
    try { const j = await res.json(); if (typeof j.detail === 'string') detail = j.detail } catch { /* not JSON */ }
    throw new ApiError(res.status, detail)
  }
  const cd = res.headers.get('Content-Disposition') || ''
  const name = /filename="?([^";]+)"?/.exec(cd)?.[1] || fallbackName
  const url = URL.createObjectURL(await res.blob())
  const a = document.createElement('a')
  a.href = url; a.download = name; document.body.appendChild(a); a.click(); a.remove()
  setTimeout(() => URL.revokeObjectURL(url), 10_000)
  const rows = res.headers.get('X-Rows')
  return { rows: rows == null ? null : Number(rows) }
}
