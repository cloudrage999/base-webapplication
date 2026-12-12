import { apiFetch } from './api'
import { useAuthStore } from '@/store/auth'

/**
 * Sign out, then reload the page. The full reload is deliberate: it is the simplest guarantee that nothing from this
 * person's session (query cache, component state) can leak into the next sign-in on a shared computer.
 */
export async function logoutWithDialog() {
  try {
    await apiFetch('/api/auth/logout', { method: 'POST' })
  } catch (err) {
    console.error('Logout request failed (clearing local session anyway):', err)
  }
  try { sessionStorage.setItem('noAutoLogin', '1') } catch { /* private mode */ }   // BEFORE the state change: the login page mounts as soon as we log out
  useAuthStore.getState().logout()
  window.location.reload()
}

let expiredHandled = false
/** Called on the first 401 / fatal WebSocket close: clear the dead login and reload once. Later calls are no-ops. */
export function handleExpiredLogin() {
  if (expiredHandled || !useAuthStore.getState().authToken) return
  expiredHandled = true
  useAuthStore.getState().logout()
  try { sessionStorage.setItem('loginNotice', 'Your session expired. Please sign in again.') } catch { /* private mode */ }
  window.location.reload()
}
