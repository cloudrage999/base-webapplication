import { apiFetch } from './api'
import { useAuthStore } from '@/store/auth'
import { useSessionStore } from '@/store/session'
import { confirmDialog } from '@/store/confirm'
import { wipeOrdersWorkingState } from './working-state'
import type { SessionListResponse } from '@/types/api'

/**
 * Logout, with the same two-path choice the old showLogoutDialog()/logout()
 * pair offered: if a hub session is active, ask whether to end it or leave
 * it running in Redis to resume after logging back in. Ends with a full
 * page reload -- deliberately, same reasoning as the original (item 14,
 * 2026-08): it's the simplest guarantee that nothing from this user's
 * session (query cache, component state) can leak into the next login on
 * a shared machine, cheaper than trying to enumerate every place state
 * could be hiding.
 */
export async function logoutWithDialog() {
  const { hubConnected, currentHubName } = useSessionStore.getState()

  let endSessions = false
  if (hubConnected) {
    const result = await confirmDialog({
      title: 'Active Session',
      message:
        'You have an active trading session. Do you want to end it, or keep it running so you can resume after logging back in?',
      confirmLabel: 'End Session',
      cancelLabel: 'Keep Session',
    })
    endSessions = result
  }

  try {
    if (endSessions) {
      const { sessions } = await apiFetch<SessionListResponse>('/api/sessions/list')
      for (const session of sessions) {
        await apiFetch('/api/sessions/end', { method: 'POST', body: { hub_name: session.hub_name } })
      }
    }
    await apiFetch('/api/auth/logout', { method: 'POST' })
  } catch (err) {
    console.error('Logout request failed (clearing local session anyway):', err)
  }

  try { sessionStorage.setItem('noAutoLogin', '1') } catch { /* private mode */ }   // BEFORE the state change: the login page mounts as soon as we log out
  useAuthStore.getState().logout()
  if (endSessions) {
    // Only clear the remembered hub when sessions were actually ended --
    // otherwise keep it so a future login can offer to resume, matching
    // the old code's explicit choice to NOT remove currentHubName on a
    // plain logout.
    localStorage.removeItem('currentHubName')
  }
  useSessionStore.getState().clear()
  // "Keep Session": leave every tab's saved state alone (flow chart, loaded file, Generate
  // Orders draft, ...) so logging back in resumes exactly where you were -- lib/working-state.ts
  // only drops it if a DIFFERENT user logs in. "End Session": the hub session is over, so the
  // Orders tab's saved data goes too. Wait for the IndexedDB delete before the reload kills it.
  if (endSessions) {
    // Let React unmount the tabs first so none of them re-saves its state a moment later.
    await new Promise((resolve) => setTimeout(resolve, 80))
    await wipeOrdersWorkingState()
  }
  window.location.reload()
}

let expiredHandled = false
/** Called on the first 401 / fatal WebSocket close: clear the dead login and reload once. Later calls are no-ops. */
export function handleExpiredLogin() {
  if (expiredHandled || !useAuthStore.getState().authToken) return
  expiredHandled = true
  useAuthStore.getState().logout()
  useSessionStore.getState().clear()
  try { sessionStorage.setItem('loginNotice', 'Your session expired. Please sign in again.') } catch { /* private mode */ }
  window.location.reload()
}
