import { getWebSocketUrl } from './config'
import { useAuthStore } from '@/store/auth'
import { create } from 'zustand'

/** Whether this browser's live connection is up (for a status dot; most screens never need it). */
export const useWsStatus = create<{ connected: boolean }>(() => ({ connected: false }))

// One WebSocket per signed-in browser tab: chat, notifications, role and tab changes, admin events and whatever the
// product pushes. open / close / reconnect with backoff; a close that means "your login is no longer valid" signs out
// instead of looping. Handlers register with subscribe(type, handler); a synthetic '__open' is dispatched on every
// (re)connect so a screen can re-read what it may have missed. High-rate streams may arrive grouped in a 'batch' frame;
// each message inside is dispatched as if it had arrived on its own.
type MessageHandler = (msg: Record<string, unknown>) => void

const RECONNECT_DELAY_MS = 2000          // first retry; doubles up to the cap, with jitter, so a restarting backend is not stampeded
const RECONNECT_MAX_MS = 30000
// Close codes that mean "your login is no longer valid / not allowed": reconnecting would loop forever.
const FATAL_CLOSE_CODES = new Set([1008, 4401, 4403])

class WebSocketManager {
  private socket: WebSocket | null = null
  private userId: number | null = null
  private shouldReconnect = false
  private reconnectTimer: ReturnType<typeof setTimeout> | null = null
  private handlers = new Map<string, Set<MessageHandler>>()
  private statusListeners = new Set<(connected: boolean) => void>()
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
    useWsStatus.setState({ connected: false })
  }

  isConnected(): boolean {
    return this.socket?.readyState === WebSocket.OPEN
  }

  /** Resolves true once open, false after maxWaitMs. */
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
      useWsStatus.setState({ connected: true })
      this.notifyStatus(true)
      this.dispatch('__open', {})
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
      useWsStatus.setState({ connected: false })
      this.notifyStatus(false)
      // Only log/reconnect for a close we didn't ask for (a deliberate
      // disconnect() on logout/unmount sets shouldReconnect=false first).
      if (this.shouldReconnect && FATAL_CLOSE_CODES.has(ev.code)) {
        console.warn(`WebSocket refused (code ${ev.code}): the sign-in is no longer valid`)
        this.shouldReconnect = false
        void import('./auth-actions').then((m) => m.handleExpiredLogin?.())
        return
      }
      if (this.shouldReconnect) {
        const delay = Math.min(RECONNECT_MAX_MS, RECONNECT_DELAY_MS * 2 ** Math.min(this.attempts++, 5)) * (0.75 + Math.random() * 0.5)
        this.reconnectTimer = setTimeout(() => {
          this.reconnectTimer = null
          this.open()
        }, delay)
      }
    }

    ws.onerror = () => { /* onclose always follows onerror in browsers; reconnecting is driven from there */ }
  }

  private route(msg: Record<string, unknown>) {
    if (msg.type === 'batch' && Array.isArray(msg.messages)) {
      for (const m of msg.messages as Record<string, unknown>[]) this.route(m)
      return
    }
    if (typeof msg.type === 'string') this.dispatch(msg.type, msg)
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
