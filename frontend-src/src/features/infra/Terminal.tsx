// The SSH terminal view: the screen model is in vt.ts (enough of VT100/xterm for shells, top, htop, less and vi).
// No dependency: it draws runs of same-styled text as spans, at most once per animation frame.
import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react'
import { Plug, PlugZap, TerminalSquare } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { apiFetch } from '@/lib/api'
import { cn } from '@/lib/utils'
import { BOLD, INV, Screen, UNDER, color, keyToSeq, type Cell } from './vt'

function Row({ cells }: { cells: Cell[] }) {
  const runs: { text: string; c: Cell }[] = []
  for (const c of cells) {
    const last = runs[runs.length - 1]
    if (last && last.c.fg === c.fg && last.c.bg === c.bg && last.c.at === c.at) last.text += c.ch
    else runs.push({ text: c.ch, c })
  }
  return (
    <div className="h-[1.25em] whitespace-pre">
      {runs.map((r, i) => {
        let fg = color(r.c.fg + (r.c.at & BOLD && r.c.fg >= 0 && r.c.fg < 8 ? 8 : 0), '#d6dde6'), bg = color(r.c.bg, 'transparent')
        if (r.c.at & INV) [fg, bg] = [bg === 'transparent' ? '#0d1117' : bg, fg]
        return <span key={i} style={{ color: fg, background: bg, fontWeight: r.c.at & BOLD ? 700 : undefined, textDecoration: r.c.at & UNDER ? 'underline' : undefined }}>{r.text}</span>
      })}
    </div>
  )
}

/** The SSH terminal view: connects only when the person presses Connect, and closes when the view goes away. */
export function TerminalView({ serverId, serverName, remote = false, autoConnect = false, height, actions }: { serverId: number; serverName: string; remote?: boolean; autoConnect?: boolean; height?: string; actions?: ReactNode }) {
  const box = useRef<HTMLDivElement>(null)
  const measure = useRef<HTMLSpanElement>(null)
  const scr = useRef<Screen>(new Screen(120, 32))
  const ws = useRef<WebSocket | null>(null)
  const gen = useRef(0)                       // bumped by every connect and on unmount: a connect that was overtaken stops
  const [state, setState] = useState<'idle' | 'connecting' | 'open' | 'closed'>('idle')
  const [msg, setMsg] = useState('')
  const [, redraw] = useState(0)
  const frame = useRef(0)
  const paint = useCallback(() => { if (!frame.current) frame.current = requestAnimationFrame(() => { frame.current = 0; redraw((n) => n + 1) }) }, [])

  const fit = useCallback(() => {
    const el = box.current, m = measure.current
    if (!el || !m) return
    const cw = m.getBoundingClientRect().width / 10, ch = m.getBoundingClientRect().height
    if (!cw || !ch) return
    const cols = Math.max(20, Math.floor((el.clientWidth - 20) / cw)), rows = Math.max(5, Math.floor((el.clientHeight - 16) / ch))
    if (cols !== scr.current.cols || rows !== scr.current.rows) {
      scr.current.resize(cols, rows)
      if (ws.current?.readyState === WebSocket.OPEN) ws.current.send(JSON.stringify({ type: 'resize', cols, rows }))
      paint()
    }
  }, [paint])

  // eslint-disable-next-line react-hooks/exhaustive-deps
  useEffect(() => { if (autoConnect) void connect() }, [])
  useEffect(() => {
    const ro = new ResizeObserver(fit)
    if (box.current) ro.observe(box.current)
    return () => { ro.disconnect(); gen.current++; ws.current?.close(); ws.current = null; if (frame.current) cancelAnimationFrame(frame.current) }
  }, [fit])

  const connect = async () => {
    const my = ++gen.current
    ws.current?.close(); ws.current = null
    setState('connecting'); setMsg('')
    try {
      scr.current = new Screen(scr.current.cols, scr.current.rows)
      fit()
      const { ticket } = remote
        ? await apiFetch<{ ticket: string }>(`/api/remote/servers/${serverId}/ticket`, { method: 'POST', body: { protocol: 'ssh', width: scr.current.cols * 9, height: scr.current.rows * 18 } })
        : await apiFetch<{ ticket: string }>(`/api/infra/servers/${serverId}/terminal-ticket`, { method: 'POST' })
      if (my !== gen.current) return              // unmounted or reconnected while the ticket was on its way: open nothing
      const proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:'
      const sock = new WebSocket(`${proto}//${window.location.host}/ws/${remote ? 'remote' : 'infra'}/${serverId}?ticket=${encodeURIComponent(ticket)}`)
      sock.binaryType = 'arraybuffer'
      const dec = new TextDecoder('utf-8')
      ws.current = sock
      sock.onopen = () => { if (ws.current !== sock) { sock.close(); return } setState('open'); sock.send(JSON.stringify({ type: 'resize', cols: scr.current.cols, rows: scr.current.rows })); box.current?.focus() }
      sock.onmessage = (ev) => {
        if (ws.current !== sock) return
        if (typeof ev.data === 'string') {
          try { const m = JSON.parse(ev.data); if (m.type === 'error') setMsg(m.message); if (m.type === 'exit') setMsg('The session ended.') } catch { /* not ours */ }
          return
        }
        scr.current.write(dec.decode(new Uint8Array(ev.data), { stream: true }))
        paint()
      }
      const ping = window.setInterval(() => { if (sock.readyState === WebSocket.OPEN) sock.send(JSON.stringify({ type: 'ping' })) }, 30000)
      sock.onclose = (ev) => { window.clearInterval(ping); if (ws.current !== sock) return; setState('closed'); if (ev.code === 1008) setMsg('The terminal was refused (turned off, access removed, or the ticket expired). Try again.') }
    } catch (e) {
      if (my !== gen.current) return
      setState('closed'); setMsg((e as Error).message)
    }
  }
  const send = (s: string) => { if (ws.current?.readyState === WebSocket.OPEN) ws.current.send(new TextEncoder().encode(s)) }
  const onKey = (e: React.KeyboardEvent) => {
    if (state !== 'open') return
    e.stopPropagation()                                   // keys go to the shell, not to the app's shortcuts
    if ((e.ctrlKey || e.metaKey) && e.shiftKey && (e.key === 'C' || e.key === 'V')) return     // copy / paste shortcuts stay the browser's
    const seq = keyToSeq(e, scr.current.appKeys)
    if (seq != null) { e.preventDefault(); send(seq) }
  }
  const s = scr.current
  const L = s.lines

  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-2 text-xs text-gray-500">
        <TerminalSquare className="h-4 w-4" aria-hidden />
        <span>Interactive shell on <b className="text-gray-800">{serverName}</b>. Every session is written to the audit log.</span>
        <span className="ms-auto flex items-center gap-2">
          {actions}
          {state === 'open' && <span className="inline-flex items-center gap-1 font-bold text-emerald-600"><span className="h-2 w-2 animate-pulse rounded-full bg-emerald-500" />connected</span>}
          {state === 'open'
            ? <Button size="sm" variant="outline" onClick={() => ws.current?.close()}><Plug className="h-3.5 w-3.5" />Disconnect</Button>
            : <Button size="sm" onClick={connect} disabled={state === 'connecting'}><PlugZap className="h-3.5 w-3.5" />{state === 'connecting' ? 'Connecting…' : state === 'closed' ? 'Reconnect' : 'Connect'}</Button>}
        </span>
      </div>
      {msg && <div role="status" className="rounded-lg border border-amber-300 bg-amber-50 px-3 py-1.5 text-xs text-amber-900">{msg}</div>}
      <div ref={box} tabIndex={0} data-keyboard-capture onKeyDown={onKey} aria-label="Terminal"
        onPaste={(e) => { e.preventDefault(); send(e.clipboardData.getData('text')) }}
        style={height ? { height } : undefined}
        className={cn('scheme-light relative h-[min(62vh,560px)] overflow-hidden rounded-xl border border-slate-700 bg-[#0d1117] px-2.5 py-2 font-mono text-[13px] leading-[1.25] text-[#d6dde6] shadow-inner outline-none focus:ring-2 focus:ring-sky-500/60')}>
        <span ref={measure} aria-hidden className="invisible absolute whitespace-pre">0123456789</span>
        {state === 'idle' ? (
          <div className="grid h-full place-items-center text-center text-sm text-slate-400">Press <b className="mx-1 text-slate-200">Connect</b> to open a shell. Click inside to type; Ctrl+Shift+V pastes.</div>
        ) : (
          <div className="relative">
            {L.map((row, i) => <Row key={i} cells={row} />)}
            {s.cursor && state === 'open' && (
              <span aria-hidden className="absolute animate-pulse bg-sky-400/80" style={{ left: `${s.x}ch`, top: `${s.y * 1.25}em`, width: '1ch', height: '1.25em' }} />
            )}
          </div>
        )}
      </div>
    </div>
  )
}
