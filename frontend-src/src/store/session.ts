import { create } from 'zustand'

// Live connection state -- separate from identity (store/auth.ts) because
// it changes on a completely different rhythm (every hub connect/
// disconnect vs. once per login) and Dashboard/Logs/the header all need
// to react to it independently. currentHubName is the one piece worth
// persisting (matches the old app keeping it in localStorage across
// logout, specifically so a session can be resumed/restored on the NEXT
// login) -- hubConnected and wsConnected are always live/derived, never
// persisted, since a stale "connected" flag surviving a page reload
// would be actively misleading.
//
// PARITY ADDITIONS (ported from the legacy globals in config.js /
// orders-state.js / websocket.js):
//   - wsConnected is now actually maintained by lib/websocket.ts (it was
//     declared but never set, so nothing could show "WebSocket not
//     connected").
//   - sessionStatus / sessionCounter / sessionStats mirror the legacy
//     `cachedSessionStatus` + updateSessionStatusDisplay() inputs, fed by
//     session_* WebSocket events and /api/sessions/{hub}/info.
//   - hasRestored mirrors `hasRestoredThisSession` (restore-from-Redis
//     runs once per session, reset when the session ends).
//   - restoreNonce / resetNonce are "event counters" the Orders tab
//     reacts to: restoreNonce => run restoreOrdersStateFromRedis(),
//     resetNonce => run clearOrdersTabState() (hub disconnected).
export type SessionStatus = 'no_session' | 'connecting' | 'clearing_backlog' | 'active' | 'ended'

interface SessionStats {
  sent: number
  accepted: number
}

interface SessionState {
  currentHubName: string
  hubConnected: boolean
  wsConnected: boolean
  // every hub this user currently has a session on (hub -> status) -- several can run at once;
  // currentHubName is the one the tabs are LOOKING at
  liveHubs: Record<string, string>
  sessionStatus: SessionStatus
  sessionCounter: number | null
  sessionStats: SessionStats | null
  hasRestored: boolean
  restoreNonce: number
  resetNonce: number
  setHub: (hubName: string, connected: boolean) => void
  setLiveHubs: (m: Record<string, string>) => void
  upsertLiveHub: (hub: string, status: string) => void
  removeLiveHub: (hub: string) => void
  switchHub: (hub: string) => void
  setWsConnected: (connected: boolean) => void
  setSessionStatus: (status: string, data?: { counter?: number | null; stats?: Partial<SessionStats> | null }) => void
  markRestored: () => void
  resetRestoreFlag: () => void
  requestRestore: () => void
  requestOrdersReset: () => void
  clear: () => void
}

const KNOWN_STATUSES: SessionStatus[] = ['no_session', 'connecting', 'clearing_backlog', 'active', 'ended']

export const useSessionStore = create<SessionState>((set, get) => ({
  currentHubName: localStorage.getItem('currentHubName') || '',
  hubConnected: false,
  wsConnected: false,
  liveHubs: {},
  sessionStatus: 'no_session',
  sessionCounter: null,
  sessionStats: null,
  hasRestored: false,
  restoreNonce: 0,
  resetNonce: 0,
  setHub: (hubName, connected) => {
    // BUG FIX (2026-09, same pattern as store/auth.ts's setItem bug):
    // this only ever WROTE localStorage when hubName was truthy, never
    // cleared it on disconnect (hubName=''). So after disconnecting, the
    // OLD hub name stayed in localStorage and would incorrectly
    // rehydrate as "currentHubName" on the next page load/login, even
    // though hubConnected itself correctly reset to false in memory.
    if (hubName) localStorage.setItem('currentHubName', hubName)
    else localStorage.removeItem('currentHubName')
    set({ currentHubName: hubName, hubConnected: connected })
  },
  setLiveHubs: (m) => set({ liveHubs: m }),
  upsertLiveHub: (hub, status) => set((s) => ({ liveHubs: { ...s.liveHubs, [hub]: status } })),
  removeLiveHub: (hub) => set((s) => { const n = { ...s.liveHubs }; delete n[hub]; return { liveHubs: n } }),
  // Look at another of my running sessions: the Orders tab drops the old hub's view and restores the new
  // hub's state (history, counters, file, running bulk job) from the server; other tabs follow currentHubName.
  switchHub: (hub) => {
    const st = get()
    if (!hub || hub === st.currentHubName) return
    const status = st.liveHubs[hub] ?? 'active'
    localStorage.setItem('currentHubName', hub)
    set({
      currentHubName: hub, hubConnected: status === 'active' || status === 'clearing_backlog', hasRestored: true,
      sessionStatus: (KNOWN_STATUSES as string[]).includes(status) ? (status as SessionStatus) : 'active',
      sessionCounter: null, sessionStats: null,
      resetNonce: st.resetNonce + 1, restoreNonce: st.restoreNonce + 1,
    })
  },
  setWsConnected: (connected) => set({ wsConnected: connected }),
  // Same semantics as updateSessionStatusDisplay(): unknown statuses fall
  // back to 'connecting', and counter/stats keep their previous value
  // when the caller doesn't supply a new one (the legacy cache did the
  // same with `data.counter || cached.counter`).
  setSessionStatus: (status, data = {}) => {
    const known = (KNOWN_STATUSES as string[]).includes(status) ? (status as SessionStatus) : 'connecting'
    const prev = get()
    const stats = data.stats
      ? { sent: Number(data.stats.sent) || 0, accepted: Number(data.stats.accepted) || 0 }
      : prev.sessionStats
    set({ sessionStatus: known, sessionCounter: data.counter || prev.sessionCounter, sessionStats: stats })
  },
  markRestored: () => set({ hasRestored: true }),
  resetRestoreFlag: () => set({ hasRestored: false }),
  requestRestore: () => set((s) => ({ restoreNonce: s.restoreNonce + 1 })),
  requestOrdersReset: () => set((s) => ({ resetNonce: s.resetNonce + 1 })),
  clear: () =>
    set({
      currentHubName: '',
      hubConnected: false,
      wsConnected: false,
      sessionStatus: 'no_session',
      sessionCounter: null,
      sessionStats: null,
      hasRestored: false,
    }),
}))
