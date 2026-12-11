import { getWebSocketUrl } from './config'
import { useAuthStore } from '@/store/auth'
import { useSessionStore } from '@/store/session'
import { logOperation } from '@/store/oplog'

// Port of websocket.js's connection lifecycle (open/close/reconnect and
// the ready_for_flush handshake) plus its message-level behaviour:
//   - order_response de-duplication (processedResponseIds in the legacy
//     file): the same (msg_id, message_type) is only delivered once, EXCEPT
//     0105/0103 trade fills, which are always delivered because one order
//     can legitimately fill several times.
//   - batch frames: anything that isn't an order_response is peeled out and
//     dispatched on its own (legacy BUG FIX 2026-09: bulk_send_progress,
//     hub_connected, session_ended... must never go through the
//     order-response dedup).
//   - connection status mirrored into useSessionStore.wsConnected and
//     logged to the Operation Log ("WebSocket connected/disconnected").
//
// Message handlers are registered with subscribe(type, handler):
//   - Orders registers order_response / bulk_send_*.
//   - lib/session-sync.ts registers hub_connected / hub_disconnected /
//     session_connecting / session_clearing_backlog / session_ready /
//     session_ended / order_generation_progress.
// A synthetic '__open' message is dispatched on every (re)connect so
// session-sync can re-check the session like the legacy onopen did.
//
// This alone is also what makes the backend's /api/dashboard/status report
// websocket_connected: true, since that flag reflects a real server-side
// connection registry, not anything the frontend claims about itself.
type MessageHandler = (msg: Record<string, unknown>) => void

const RECONNECT_DELAY_MS = 2000          // first retry; doubles up to the cap, with jitter, so a restarting backend is not stampeded
const RECONNECT_MAX_MS = 30000
// Close codes that mean "your login is no longer valid / not allowed": reconnecting would loop forever.
const FATAL_CLOSE_CODES = new Set([1008, 4401, 4403])
const MAX_PROCESSED_IDS = 100000

class WebSocketManager {
  private socket: WebSocket | null = null
  private userId: number | null = null
  private shouldReconnect = false
  private reconnectTimer: ReturnType<typeof setTimeout> | null = null
  private handlers = new Map<string, Set<MessageHandler>>()
  private statusListeners = new Set<(connected: boolean) => void>()
  private processedResponseIds = new Set<string>()
  private attempts = 0

  connect(userId: number) {
    if (this.userId === userId && (this.socket || this.reconnectTimer)) return
    this.userId = userId
    this.shouldReconnect = true
    this.attempts = 0
    this.open()
  }

  disconnect() {
    this.shouldReconnect = false
    this.userId = null
    if (this.reconnectTimer) {
      clearTimeout(this.reconnectTimer)
      this.reconnectTimer = null
    }
    const old = this.socket
    this.socket = null                 // detach first: the old socket's late onclose must not touch state or reconnect
    old?.close()
    useSessionStore.getState().setWsConnected(false)
  }

  isConnected(): boolean {
    return this.socket?.readyState === WebSocket.OPEN
  }

  /** Port of waitForWebSocketOpen(): resolves true once open, false after maxWaitMs. */
  waitForOpen(maxWaitMs = 5000): Promise<boolean> {
    return new Promise((resolve) => {
      const start = Date.now()
      const poll = () => {
        if (this.isConnected()) resolve(true)
        else if (Date.now() - start >= maxWaitMs) resolve(false)
        else setTimeout(poll, 50)
      }
      poll()
    })
  }

  /** Sends a JSON frame if the socket is open; returns whether it was sent. */
  send(payload: Record<string, unknown>): boolean {
    if (this.socket?.readyState !== WebSocket.OPEN) return false
    this.socket.send(JSON.stringify(payload))
    return true
  }

  /** Port of clearResponseQueue()'s dedup reset. */
  resetDedup() {
    this.processedResponseIds.clear()
  }

  onStatusChange(listener: (connected: boolean) => void): () => void {
    this.statusListeners.add(listener)
    return () => this.statusListeners.delete(listener)
  }

  subscribe(type: string, handler: MessageHandler): () => void {
    if (!this.handlers.has(type)) this.handlers.set(type, new Set())
    this.handlers.get(type)!.add(handler)
    return () => this.handlers.get(type)?.delete(handler)
  }

  private opening = false

  /** Ask for a one-time ticket first (the session token then never appears in a URL); an older backend answers 404 and we
   *  fall back to the token form. */
  private open() {
    if (this.userId == null || this.opening) return
    this.opening = true
    const uid = this.userId
    void import('./api')
      .then((m) => m.apiFetch<{ ticket: string }>('/api/auth/ws-ticket', { method: 'POST' }))
      .then((r) => r.ticket, () => null)
      .then((ticket) => {
        this.opening = false
        if (this.userId !== uid || !this.shouldReconnect) return    // logged out / superseded while waiting
        this.openWith(ticket)
      })
  }

  private openWith(ticket: string | null) {
    if (this.userId == null) return
    const token = useAuthStore.getState().authToken
    const ws = new WebSocket(getWebSocketUrl(this.userId, token, ticket))
    this.socket = ws

    ws.onopen = () => {
      if (this.socket !== ws) { ws.close(); return }     // stale socket from a superseded connect()
      this.attempts = 0
      useSessionStore.getState().setWsConnected(true)
      this.notifyStatus(true)
      logOperation('✅ WebSocket connected', 'success')
      this.dispatch('__open', {})
      // BUG FIX (item 5, 2026-08, ported): the backend buffers any
      // response that arrives while there's no live WebSocket and only
      // releases that buffer when it receives "ready_for_flush". Sending
      // it on EVERY connection (not just the first) is safe and cheap even
      // when nothing is buffered -- flushing an empty buffer is a no-op.
      ws.send(JSON.stringify({ type: 'ready_for_flush' }))
    }

    ws.onmessage = (event) => {
      if (this.socket !== ws) return
      let msg: Record<string, unknown>
      try {
        msg = JSON.parse(event.data)
      } catch {
        return
      }
      this.route(msg)
    }

    ws.onclose = (ev) => {
      if (this.socket !== ws) return                      // a replaced/closed-by-us socket: ignore completely
      this.socket = null
      useSessionStore.getState().setWsConnected(false)
      this.notifyStatus(false)
      // Only log/reconnect for a close we didn't ask for (a deliberate
      // disconnect() on logout/unmount sets shouldReconnect=false first).
      if (this.shouldReconnect && FATAL_CLOSE_CODES.has(ev.code)) {
        logOperation(`⛔ WebSocket refused (code ${ev.code}) - login no longer valid`, 'error')
        this.shouldReconnect = false
        void import('./auth-actions').then((m) => m.handleExpiredLogin?.())
        return
      }
      if (this.shouldReconnect) {
        logOperation('⚠️ WebSocket disconnected', 'warning')
        const delay = Math.min(RECONNECT_MAX_MS, RECONNECT_DELAY_MS * 2 ** Math.min(this.attempts++, 5)) * (0.75 + Math.random() * 0.5)
        this.reconnectTimer = setTimeout(() => {
          this.reconnectTimer = null
          this.open()
        }, delay)
      }
    }

    ws.onerror = () => {
      // onclose always follows onerror in browsers -- reconnect is
      // driven from there. Logged like the legacy handler did.
      if (this.shouldReconnect) logOperation('❌ WebSocket error', 'error')
    }
  }

  private route(msg: Record<string, unknown>) {
    if (msg.type === 'batch' && Array.isArray(msg.messages)) {
      for (const m of msg.messages as Record<string, unknown>[]) {
        // Anything that isn't an order_response goes through on its own,
        // exactly as if it had arrived as a plain frame.
        this.route({ ...m, type: (m.type as string) ?? 'order_response' })
      }
      return
    }
    if (typeof msg.type !== 'string') return
    if (msg.type === 'order_response' && this.isDuplicateResponse(msg)) return
    this.dispatch(msg.type, msg)
  }

  private isDuplicateResponse(msg: Record<string, unknown>): boolean {
    const type = String(msg.message_type)
    // No msg_id => nothing to dedupe on; the old code keyed everything to "undefined" and silently dropped all but the first.
    if (msg.msg_id === undefined || msg.msg_id === null || msg.msg_id === '') return false
    // 0105/0103 = trade fills -- the same order can fill multiple times
    // (partial fills), so every one of them must get through.
    if (type === '0105' || type === '0103') return false
    const id = `${msg.hub_name ?? ''}_${msg.msg_id}_${type}`
    if (this.processedResponseIds.has(id)) return true
    this.processedResponseIds.add(id)
    // bounded FIFO: a Set iterates in insertion order, so dropping from the front evicts the oldest ids
    while (this.processedResponseIds.size > MAX_PROCESSED_IDS) {
      const oldest = this.processedResponseIds.values().next().value
      if (oldest === undefined) break
      this.processedResponseIds.delete(oldest)
    }
    return false
  }

  private dispatch(type: string, msg: Record<string, unknown>) {
    this.handlers.get(type)?.forEach((h) => {
      try {
        h(msg)
      } catch (err) {
        console.error(`❌ WebSocket handler error (${type}):`, err)
      }
    })
  }

  private notifyStatus(connected: boolean) {
    this.statusListeners.forEach((l) => l(connected))
  }
}

export const wsManager = new WebSocketManager()
