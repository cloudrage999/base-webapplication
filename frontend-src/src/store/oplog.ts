import { create } from 'zustand'

// Shared Operation Log -- port of orders-responses.js's logOperation() /
// clearOperationLog() / restoreOperationLog(). In the legacy app this was a
// global function callable from ANY module (websocket.js logged
// "WebSocket connected", configuration.js/auth.js logged session events,
// ...), with the entries persisted to sessionStorage so they survive a
// refresh. In the React port the log lived inside OrdersTab's own state, so
// nothing outside that component could write to it. Moving it to a store
// restores the legacy "log from anywhere" behaviour.
//
// Same batching as the legacy version: entries are queued and flushed at
// most once per animation frame, so thousands of calls under load collapse
// into a handful of state updates. Cap raised to 1000 to match the legacy
// MAX_OPERATION_LOG_ENTRIES (the first React port had 500).
export type LogType = 'success' | 'error' | 'warning' | 'info' | 'executed'
export interface LogEntry {
  message: string
  type: LogType
  ts: string
}

export const MAX_OPERATION_LOG_ENTRIES = 1000
export const OPLOG_STORAGE_KEY = 'marketSimOperationLog_v1'

function loadPersisted(): LogEntry[] {
  try {
    const raw = sessionStorage.getItem(OPLOG_STORAGE_KEY)
    const parsed = raw ? JSON.parse(raw) : []
    return Array.isArray(parsed) ? parsed.slice(-MAX_OPERATION_LOG_ENTRIES) : []
  } catch {
    return []
  }
}

interface OpLogState {
  entries: LogEntry[]
}

export const useOpLogStore = create<OpLogState>(() => ({ entries: loadPersisted() }))

let queue: LogEntry[] = []
let flushScheduled = false

function flush() {
  flushScheduled = false
  if (queue.length === 0) return
  const queued = queue
  queue = []
  const next = [...useOpLogStore.getState().entries, ...queued]
  const capped = next.length > MAX_OPERATION_LOG_ENTRIES ? next.slice(-MAX_OPERATION_LOG_ENTRIES) : next
  useOpLogStore.setState({ entries: capped })
  try {
    sessionStorage.setItem(OPLOG_STORAGE_KEY, JSON.stringify(capped))
  } catch {
    /* quota / private mode -- non-fatal */
  }
}

export function logOperation(message: string, type: LogType = 'info') {
  queue.push({ message, type, ts: new Date().toLocaleTimeString() })
  if (!flushScheduled) {
    flushScheduled = true
    // rAF is paused in background tabs; fall back to a timer so entries
    // logged while the tab is hidden (e.g. a bulk send finishing) are
    // still captured instead of piling up until the tab is focused.
    if (document.hidden) setTimeout(flush, 250)
    else requestAnimationFrame(flush)
  }
}

export function clearOperationLog() {
  queue = []
  useOpLogStore.setState({ entries: [] })
  try {
    sessionStorage.removeItem(OPLOG_STORAGE_KEY)
  } catch {
    /* ignore */
  }
}
