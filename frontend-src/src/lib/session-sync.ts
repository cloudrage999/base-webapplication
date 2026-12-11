import { apiFetch } from './api'
import { wsManager } from './websocket'
import { queryClient } from './queryClient'
import { useSessionStore } from '@/store/session'
import { logOperation } from '@/store/oplog'
import { alertDialog } from '@/store/confirm'
import { toast } from 'sonner'
import type { SessionInfo, SessionListResponse } from '@/types/api'

// Everything the legacy app did to keep "which hub am I connected to, and in
// what state" consistent across tabs -- spread over websocket.js (the
// hub_connected / hub_disconnected / session_* handlers), auth.js
// (onLoginSuccess's session discovery + restore) and orders-state.js
// (refreshSessionInfo) -- in one place, writing into useSessionStore so
// every tab (Orders, Configuration, Dashboard, header) re-renders from the
// same source of truth. Previously the React port only changed hub state in
// response to the user's OWN connect/disconnect clicks, so a hub dropping,
// another user taking the hub over (hub_takeover) or a session becoming
// ready never reached the UI, and a re-login never rediscovered a session
// that was kept alive on logout.

function currentHub(): string {
  return useSessionStore.getState().currentHubName
}

function invalidateHubViews() {
  queryClient.invalidateQueries({ queryKey: ['config', 'hubs'] })
  queryClient.invalidateQueries({ queryKey: ['dashboard-status'] })
}

// A user-initiated disconnect also makes the backend emit session_ended.
// Configuration already shows its own "Session Ended" result for that, so
// the generic session_ended pop-up is suppressed for a few seconds after a
// local disconnect (otherwise the user would see two identical modals).
let lastLocalDisconnectAt = 0
export function noteLocalDisconnect() {
  lastLocalDisconnectAt = Date.now()
}

/** Re-read every session I have running (several hubs can be live at once) into the store. */
export async function refreshLiveHubs(): Promise<void> {
  try {
    const { sessions } = await apiFetch<SessionListResponse>('/api/sessions/list')
    const m: Record<string, string> = {}
    for (const x of sessions || []) m[x.hub_name] = x.status
    useSessionStore.getState().setLiveHubs(m)
  } catch {
    /* keep what we had */
  }
}

/** Port of refreshSessionInfo(): GET /api/sessions/{hub}/info -> session store. */
export async function refreshSessionInfo(): Promise<SessionInfo | null> {
  const hub = currentHub()
  const store = useSessionStore.getState()
  if (!hub) {
    store.setSessionStatus('no_session')
    return null
  }
  try {
    const info = await apiFetch<SessionInfo>(`/api/sessions/${encodeURIComponent(hub)}/info`)
    useSessionStore.getState().setSessionStatus(info.status, {
      counter: info.current_counter ?? info.counter ?? null,
      stats: info.stats,
    })
    return info
  } catch {
    useSessionStore.getState().setSessionStatus('no_session')
    return null
  }
}

/**
 * session_ready / session_clearing_backlog tail (BUG-4 FIX in the legacy
 * file): restore state THEN flush buffered responses. The backend now
 * flips the session to active immediately, so the frontend must run
 * restore -> ready_for_flush in that order, otherwise buffered responses
 * are flushed before the Orders tab is ready for them and silently dropped.
 * The Orders tab performs the restore (it owns that UI state) and sends
 * ready_for_flush itself when finished; if a restore already happened for
 * this session we only need to flush.
 */
function restoreThenFlush() {
  const st = useSessionStore.getState()
  if (st.currentHubName && !st.hasRestored) {
    st.markRestored()
    st.requestRestore()
  } else {
    wsManager.send({ type: 'ready_for_flush' })
  }
}

/** Registers all session-related WebSocket handlers; returns the cleanup. */
export function registerSessionSync(): () => void {
  const unsubs: (() => void)[] = []
  const on = (type: string, h: (msg: Record<string, unknown>) => void) => unsubs.push(wsManager.subscribe(type, h))

  // Every (re)connect: re-check the session (legacy onopen did this 500ms in).
  on('__open', () => {
    if (currentHub()) setTimeout(() => void refreshSessionInfo(), 500)
  })

  // Config saved while a session is live: rate/fault changes already applied, the rest needs a reconnect.
  on('hub_config_stale', (m) => {
    invalidateHubViews()
    toast.warning(String(m.message ?? `Hub settings changed (${(m.changed as string[] | undefined)?.join(', ') ?? ''}). Reconnect to apply.`))
  })
  // Orders refused by the rate limiter (never sent to the hub).
  on('rate_limited', (m) => {
    toast.warning(`Rate limit: ${String(m.refused ?? '?')} of ${String(m.requested ?? '?')} orders were not sent (${String(m.hub_name ?? '')}).`)
  })

  on('hub_connected', (m) => {
    void refreshLiveHubs()
    if (m.hub_name && m.hub_name !== currentHub()) return          // another of my sessions: not the one on screen
    const hub = currentHub()
    if (hub) useSessionStore.getState().setHub(hub, true)
    invalidateHubViews()
    if (hub) setTimeout(() => void refreshSessionInfo(), 500)
  })

  on('hub_disconnected', (m) => {
    void refreshLiveHubs()
    if (m.hub_name && m.hub_name !== currentHub()) return

    // Stats survive a hub disconnect -- Redis is the source of truth
    // (legacy comment: resetting here caused chart drop-to-0 on temporary
    // TCP drops).
    const hub = currentHub()
    useSessionStore.getState().setHub(hub, false)
    useSessionStore.getState().setSessionStatus('ended')
    // The Configuration hub cards are store-driven now, so this refresh is
    // what the legacy handler's loadHubs() call achieved.
    invalidateHubViews()
  })

  on('session_connecting', () => {
    useSessionStore.getState().setSessionStatus('connecting')
    logOperation('🔄 Session connecting...', 'info')
  })

  const sessionReady = (msg: Record<string, unknown>, fallback: boolean) => {
    const hub = currentHub()
    const counter = (msg.counter ?? msg.start_counter) as number | undefined
    if (hub) useSessionStore.getState().setHub(hub, true)
    useSessionStore.getState().setSessionStatus('active', { counter: counter ?? null, stats: { sent: 0, accepted: 0 } })
    logOperation(fallback ? '✅ Session ready (instant)' : '✅ Session ready - You can send orders now', 'success')
    invalidateHubViews()
    restoreThenFlush()
  }
  // BUG-4 FIX (legacy): the backend no longer sends session_clearing_backlog
  // but an in-flight message from an older backend is treated as ready.
  on('session_clearing_backlog', (m) => sessionReady(m, true))
  on('session_ready', (m) => sessionReady(m, false))

  on('session_ended', (msg) => {
    void refreshLiveHubs()
    if (msg.hub_name && msg.hub_name !== currentHub()) {
      // a session I am NOT looking at ended (taken over / hub dropped): tell me, but leave the current view alone
      logOperation(`⚠️ Session on "${String(msg.hub_name)}" ended: ${String(msg.reason)}`, 'warning')
      invalidateHubViews()
      return
    }
    const hub = currentHub()
    useSessionStore.getState().setHub(hub, false)
    // BUG-3 FIX (legacy): reset the restoration flag so the next session on
    // the same page gets a clean restore.
    useSessionStore.getState().resetRestoreFlag()
    useSessionStore.getState().setSessionStatus('ended')
    // The session is over (ended here, from another browser, or taken over): its Orders data is
    // no longer meaningful, so the Orders tab starts clean -- same as a Disconnect.
    useSessionStore.getState().requestOrdersReset()
    logOperation(`⚠️ Session ended: ${msg.reason}`, 'warning')
    invalidateHubViews()

    if (Date.now() - lastLocalDisconnectAt < 5000) return
    // ENHANCEMENT (legacy 2026-09): a hub_takeover kick carries a
    // human-readable `message` saying WHO connected and WHY this session
    // was displaced -- show that when present, else the generic
    // reason/hub line.
    const hubName = (msg.hub_name as string) || 'unknown'
    void alertDialog({
      type: 'info',
      title: 'Session Ended',
      message: msg.message ? `${msg.message}\nHub: ${hubName}` : `Reason: ${msg.reason}\nHub: ${hubName}`,
    })
  })

  // Purely informational (the download itself still arrives via the
  // original fetch() response) -- same as the legacy handler.
  on('order_generation_progress', (msg) => {
    const done = Number(msg.done) || 0
    const total = Number(msg.total) || 0
    const pct = total > 0 ? Math.round((done / total) * 100) : 0
    logOperation(`⚙️ Generating: ${done}/${total} (${pct}%)`, 'info')
  })

  return () => unsubs.forEach((u) => u())
}

/**
 * Port of onLoginSuccess()'s "Step 2: check for active sessions in Redis".
 * Runs on every authenticated app start -- fresh login, forced-password-
 * change completion, or a page refresh with a stored token (the legacy
 * checkExistingSession() path). The hub is DISCOVERED from the server's
 * session list rather than trusted from localStorage, so a session kept
 * alive on logout is found again on the next login (even from another
 * browser), and a stale remembered hub is cleared.
 */
export async function bootstrapSession(): Promise<void> {
  await wsManager.waitForOpen(5000)
  try {
    const { sessions } = await apiFetch<SessionListResponse>('/api/sessions/list')
    const found = sessions || []
    const st = useSessionStore.getState()
    st.setLiveHubs(Object.fromEntries(found.map((x) => [x.hub_name, x.status])))
    if (found.length > 0) {
      const remembered = localStorage.getItem('currentHubName')
      const s = found.find((x) => x.hub_name === remembered) ?? found.find((x) => x.status === 'active') ?? found[0]
      st.setHub(s.hub_name, s.status === 'active' || s.status === 'clearing_backlog')
      st.setSessionStatus(s.status, {
        counter: s.current_counter ?? null,
        stats: (s.stats as { sent?: number; accepted?: number } | undefined) ?? null,
      })
      // Orders tab: restore stats / history / batch file from Redis (and
      // flush buffered responses when done).
      st.markRestored()
      st.requestRestore()
      invalidateHubViews()
    } else {
      st.setHub('', false)
      st.setSessionStatus('no_session')
    }
  } catch (err) {
    console.error('❌ SESSION CHECK FAILED', err)
    // Fallback: verify the remembered hub directly (previous behaviour).
    const hub = currentHub()
    if (!hub) return
    try {
      const info = await apiFetch<{ status: string }>(`/api/sessions/${encodeURIComponent(hub)}/info`)
      useSessionStore.getState().setHub(hub, info.status === 'active' || info.status === 'clearing_backlog')
    } catch {
      // Session genuinely gone (expired / backend restarted) -- clear the
      // stale hub name rather than leaving the UI pointed at a hub that no
      // longer exists. (setHub, not clear(): the WebSocket itself is fine.)
      useSessionStore.getState().setHub('', false)
      useSessionStore.getState().setSessionStatus('no_session')
    }
  }
}
