import { useEffect, useRef, useState } from 'react'
import { wsManager } from '@/lib/websocket'

export interface FeedStatus {
  mode: 'live' | 'fallback' | 'paused' | 'connecting'
  error: string | null
  asOf: string | null           // server time of the data on screen
  intervalMs: number | null     // how often the server currently re-reads (adaptive)
  queryMs: number | null
  throttledMs: number | null     // time this view waited for the shared database budget
}

/**
 * Live market data pushed by the server over the user's WebSocket (see backend market_feed.py): the server polls
 * Oracle once per distinct view with an adaptive interval and sends only CHANGES, so there is no browser timer.
 * Unsubscribes while the tab is hidden / the component is inactive / paused; resubscribes after a reconnect.
 * If the socket or the feed is unavailable it degrades to one REST read every `fallbackMs` (default 10 s).
 */
export function useMarketFeed<T>(opts: {
  enabled: boolean
  kind: 'orderbook' | 'summary'
  params?: Record<string, unknown>          // isin, buy_limit, sell_limit, include_stops
  onData: (d: T) => void
  fetchOnce: () => Promise<T>               // REST read, used for the fallback
  fallbackMs?: number
  minMs?: number                             // viewer-chosen refresh interval (server never goes faster than its own minimum)
}): FeedStatus & { refresh: () => void } {
  const id = useRef(`mv-${Math.random().toString(36).slice(2, 10)}`).current
  const [st, setSt] = useState<FeedStatus>({ mode: 'connecting', error: null, asOf: null, intervalMs: null, queryMs: null, throttledMs: null })
  const cb = useRef(opts); cb.current = opts
  const paramKey = JSON.stringify(opts.params ?? {})
  const [hidden, setHidden] = useState(typeof document !== 'undefined' && document.hidden)
  const [fallback, setFallback] = useState(false)

  useEffect(() => {
    const h = () => setHidden(document.hidden)
    document.addEventListener('visibilitychange', h)
    return () => document.removeEventListener('visibilitychange', h)
  }, [])

  // live subscription
  useEffect(() => {
    if (!opts.enabled || hidden) { setSt((s) => ({ ...s, mode: 'paused' })); return }
    const sub = () => { wsManager.send({ type: 'market_subscribe', sub: id, kind: opts.kind, min_ms: opts.minMs, ...(opts.params ?? {}) }) }
    const off = wsManager.subscribe('market_feed', (m) => {
      if (m.sub !== id) return
      if (m.error) {
        setSt((s) => ({ ...s, error: String(m.error), mode: m.fallback ? 'fallback' : s.mode }))
        if (m.fallback) setFallback(true)
        return
      }
      const base = { error: null, intervalMs: (m.interval_ms as number) ?? null, queryMs: (m.query_ms as number) ?? null, throttledMs: (m.throttled_ms as number) ?? null }
      if (m.heartbeat) { setSt((s) => ({ ...s, ...base, mode: 'live', asOf: (m.as_of as string) ?? s.asOf })); return }
      const d = m.data as T & { as_of?: string }
      cb.current.onData(d)
      setFallback(false)
      setSt({ ...base, mode: 'live', asOf: d?.as_of ?? new Date().toISOString() })
    })
    const offOpen = wsManager.subscribe('__open', sub)
    if (wsManager.isConnected()) sub()
    else setSt((s) => ({ ...s, mode: 'connecting' }))
    return () => { off(); offOpen(); wsManager.send({ type: 'market_unsubscribe', sub: id }) }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [opts.enabled, opts.kind, paramKey, hidden, opts.minMs])

  // slow REST fallback: socket down, or the server refused the feed
  const wsUp = wsManager.isConnected()
  useEffect(() => {
    if (!opts.enabled || hidden || (wsUp && !fallback)) return
    let stop = false
    const run = async () => {
      try {
        const d = await cb.current.fetchOnce()
        if (!stop) { cb.current.onData(d); setSt((s) => ({ ...s, mode: 'fallback', error: null, asOf: (d as { as_of?: string })?.as_of ?? new Date().toISOString() })) }
      } catch (e) { if (!stop) setSt((s) => ({ ...s, mode: 'fallback', error: e instanceof Error ? e.message : String(e) })) }
    }
    void run()
    const t = setInterval(run, Math.max(opts.fallbackMs ?? 10000, opts.minMs ?? 0))
    return () => { stop = true; clearInterval(t) }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [opts.enabled, hidden, wsUp, fallback, paramKey, opts.kind])

  return { ...st, refresh: () => { wsManager.send({ type: 'market_refresh', sub: id }) } }
}


/** True after `ms` without pointer/keyboard activity (and while the window is hidden). Used to let a watched view slow
 *  down when nobody is interacting; the first movement snaps it back. */
export function useIdle(ms: number): boolean {
  const [idle, setIdle] = useState(false)
  useEffect(() => {
    let t: ReturnType<typeof setTimeout>
    const arm = () => { clearTimeout(t); t = setTimeout(() => setIdle(true), ms) }
    const on = () => { setIdle((v) => (v ? false : v)); arm() }
    const evs = ['pointermove', 'pointerdown', 'keydown', 'wheel'] as const
    evs.forEach((e) => window.addEventListener(e, on, { passive: true }))
    arm()
    return () => { clearTimeout(t); evs.forEach((e) => window.removeEventListener(e, on)) }
  }, [ms])
  return idle
}
