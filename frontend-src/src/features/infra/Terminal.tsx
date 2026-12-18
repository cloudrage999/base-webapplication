// The SSH terminal view: the screen model is in vt.ts (enough of VT100/xterm for shells, top, htop, less and vi).
// No dependency: it draws runs of same-styled text as spans, at most once per animation frame.
import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react'
import { ArrowDownToLine, Maximize2, Minimize2, Minus, Plus, Plug, PlugZap, TerminalSquare } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { apiFetch } from '@/lib/api'
import { cn } from '@/lib/utils'
import { BOLD, INV, Screen, UNDER, color, keyToSeq, type Cell } from './vt'

const FG = '#e6edf3', BG = '#0d1117'
const FONT = "'JetBrains Mono Variable', 'JetBrains Mono', 'Cascadia Mono', Consolas, 'DejaVu Sans Mono', monospace"
const SIZE_KEY = 'appBase.terminalFontSize'
const readSize = () => { try { const n = Number(localStorage.getItem(SIZE_KEY)); return n >= 10 && n <= 22 ? n : 14 } catch { return 14 } }

/** One terminal row: runs of same-styled cells as spans, at an exact pixel height (no hairline gaps between coloured rows). */
function Row({ cells, lh }: { cells: Cell[]; lh: number }) {
  const runs: { text: string; c: Cell }[] = []
  for (const c of cells) {
    const last = runs[runs.length - 1]
    if (last && last.c.fg === c.fg && last.c.bg === c.bg && last.c.at === c.at) last.text += c.ch
    else runs.push({ text: c.ch, c })
  }
  return (
    <div className="whitespace-pre" style={{ height: lh, lineHeight: `${lh}px` }}>
      {runs.map((r, i) => {
        let fg = color(r.c.fg + (r.c.at & BOLD && r.c.fg >= 0 && r.c.fg < 8 ? 8 : 0), FG), bg = color(r.c.bg, 'transparent')
        if (r.c.at & INV) [fg, bg] = [bg === 'transparent' ? BG : bg, fg]
        return <span key={i} style={{ color: fg, background: bg, fontWeight: r.c.at & BOLD ? 700 : undefined, textDecoration: r.c.at & UNDER ? 'underline' : undefined, paddingBlock: bg !== 'transparent' ? 1 : undefined }}>{r.text}</span>
      })}
    </div>
  )
}

/** The SSH terminal view: connects only when the person presses Connect, and closes when the view goes away. */
export function TerminalView({ serverId, serverName, remote = false, autoConnect = false, height, actions }: { serverId: number; serverName: string; remote?: boolean; autoConnect?: boolean; height?: string; actions?: ReactNode }) {
  const frameEl = useRef<HTMLDivElement>(null)
  const box = useRef<HTMLDivElement>(null)
  const measure = useRef<HTMLSpanElement>(null)
  const [fontSize, setFontSize] = useState(readSize)
  const [cell, setCell] = useState({ w: 8.4, h: 18 })        // one character in pixels (measured)
  const [full, setFull] = useState(false)
  const [back, setBack] = useState(0)                         // lines scrolled back into the history (0 = live)
  const [focused, setFocused] = useState(false)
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
    const cw = m.getBoundingClientRect().width / 10, ch = Math.round(fontSize * 1.32)
    if (!cw || !ch) return
    setCell((c) => (c.w === cw && c.h === ch ? c : { w: cw, h: ch }))
    const cols = Math.max(20, Math.floor((el.clientWidth - 20) / cw)), rows = Math.max(5, Math.floor((el.clientHeight - 16) / ch))
    if (cols !== scr.current.cols || rows !== scr.current.rows) {
      scr.current.resize(cols, rows)
      if (ws.current?.readyState === WebSocket.OPEN) ws.current.send(JSON.stringify({ type: 'resize', cols, rows }))
      paint()
    }
  }, [paint, fontSize])
  useEffect(() => { try { localStorage.setItem(SIZE_KEY, String(fontSize)) } catch { /* private mode */ } ; const t = window.setTimeout(fit, 30); return () => window.clearTimeout(t) }, [fontSize, fit])
  useEffect(() => { void document.fonts?.ready.then(() => fit()) }, [fit])
  useEffect(() => {
    const f = () => { setFull(document.fullscreenElement === frameEl.current); window.setTimeout(fit, 60) }
    document.addEventListener('fullscreenchange', f); return () => document.removeEventListener('fullscreenchange', f)
  }, [fit])
  const toggleFull = async () => {
    try {
      if (document.fullscreenElement) await document.exitFullscreen()
      else { await frameEl.current?.requestFullscreen(); box.current?.focus() }
    } catch { /* the browser refused (not from a click) */ }
  }

  // eslint-disable-next-line react-hooks/exhaustive-deps
  useEffect(() => { if (autoConnect) void connect() }, [])
  useEffect(() => {                                       // re-measure on resize (fit changes with the font size: only re-observe)
    const ro = new ResizeObserver(fit)
    if (box.current) ro.observe(box.current)
    return () => ro.disconnect()
  }, [fit])
  useEffect(() => () => {                                 // leaving the view: stop any connect on its way, close the session
    gen.current++; ws.current?.close(); ws.current = null
    if (frame.current) cancelAnimationFrame(frame.current)
    frame.current = 0                                     // or paint() would never schedule a frame again (remount)
  }, [])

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
    if (e.key === 'F11') { e.preventDefault(); void toggleFull(); return }
    if (e.shiftKey && (e.key === 'PageUp' || e.key === 'PageDown') && !scr.current.alt) {        // Shift+PgUp/PgDn: through the history
      e.preventDefault(); const step = Math.max(1, scr.current.rows - 2)
      setBack((b) => Math.max(0, Math.min(scr.current.scrollback.length, b + (e.key === 'PageUp' ? step : -step)))); return
    }
    const seq = keyToSeq(e, scr.current.appKeys)
    if (seq != null) { e.preventDefault(); setBack(0); send(seq) }
  }
  const s = scr.current
  // the visible rows: live screen, or a window into scrollback + screen when scrolled back (main screen only)
  const hist = s.alt ? 0 : Math.min(back, s.scrollback.length)
  const L = hist ? [...s.scrollback, ...s.lines].slice(s.scrollback.length - hist, s.scrollback.length - hist + s.rows) : s.lines
  const onWheel = (e: React.WheelEvent) => {
    if (s.alt || !s.scrollback.length) return
    const n = Math.max(1, Math.round(Math.abs(e.deltaY) / cell.h)) * (e.deltaY < 0 ? 1 : -1) * 3
    setBack((b) => Math.max(0, Math.min(s.scrollback.length, b + n)))
  }
  const under = s.cursor && !hist && state === 'open' ? s.lines[s.y]?.[s.x] : undefined

  return (
    <div ref={frameEl} className={cn('space-y-2', full && 'flex h-screen flex-col bg-surface p-3')}>
      <div className="flex flex-wrap items-center gap-2 text-xs text-gray-500">
        <TerminalSquare className="h-4 w-4" aria-hidden />
        <span>Interactive shell on <b className="text-gray-800">{serverName}</b>. Every session is written to the audit log.</span>
        <span className="ms-auto flex items-center gap-2">
          {actions}
          <span className="inline-flex items-center rounded-lg border border-border" role="group" aria-label="Text size">
            <button type="button" className="rounded-s-lg px-1.5 py-1 hover:bg-muted disabled:opacity-40" disabled={fontSize <= 10} onClick={() => setFontSize((n) => n - 1)} title="Smaller text" aria-label="Smaller text"><Minus className="h-3 w-3" /></button>
            <span className="w-7 text-center text-[11px] tabular-nums text-gray-600" aria-live="polite">{fontSize}</span>
            <button type="button" className="rounded-e-lg px-1.5 py-1 hover:bg-muted disabled:opacity-40" disabled={fontSize >= 22} onClick={() => setFontSize((n) => n + 1)} title="Larger text" aria-label="Larger text"><Plus className="h-3 w-3" /></button>
          </span>
          <Button size="sm" variant="outline" onClick={() => void toggleFull()} title={full ? 'Leave full screen (Esc)' : 'Full screen (F11)'} aria-label={full ? 'Leave full screen' : 'Full screen'}>{full ? <Minimize2 className="h-3.5 w-3.5" /> : <Maximize2 className="h-3.5 w-3.5" />}</Button>
          {state === 'open' && <span className="inline-flex items-center gap-1 font-bold text-emerald-600"><span className="h-2 w-2 animate-pulse rounded-full bg-emerald-500" />connected</span>}
          {state === 'open'
            ? <Button size="sm" variant="outline" onClick={() => ws.current?.close()}><Plug className="h-3.5 w-3.5" />Disconnect</Button>
            : <Button size="sm" onClick={connect} disabled={state === 'connecting'}><PlugZap className="h-3.5 w-3.5" />{state === 'connecting' ? 'Connecting…' : state === 'closed' ? 'Reconnect' : 'Connect'}</Button>}
        </span>
      </div>
      {msg && <div role="status" className="rounded-lg border border-amber-300 bg-amber-50 px-3 py-1.5 text-xs text-amber-900">{msg}</div>}
      <div ref={box} tabIndex={0} data-keyboard-capture onKeyDown={onKey} aria-label="Terminal" onWheel={onWheel}
        onFocus={() => setFocused(true)} onBlur={() => setFocused(false)}
        onPaste={(e) => { e.preventDefault(); setBack(0); send(e.clipboardData.getData('text')) }}
        style={{ ...(full ? {} : height ? { height } : {}), fontFamily: FONT, fontSize, background: BG, color: FG, fontVariantLigatures: 'none', fontKerning: 'none' }}
        className={cn('scheme-light terminal-screen relative select-text overflow-hidden rounded-xl border border-slate-700 px-2.5 py-2 antialiased shadow-inner outline-none focus:ring-2 focus:ring-sky-500/60',
          full ? 'min-h-0 flex-1' : !height && 'h-[min(62vh,560px)]')}>
        <span ref={measure} aria-hidden className="invisible absolute whitespace-pre" style={{ fontFamily: FONT, fontSize }}>0123456789</span>
        {state === 'idle' ? (
          <div className="grid h-full place-items-center text-center text-sm text-slate-400">Press <b className="mx-1 text-slate-200">Connect</b> to open a shell. Click inside to type; Ctrl+Shift+V pastes, Ctrl+Shift+C copies the selection, Shift+PgUp scrolls back, F11 full screen.</div>
        ) : (
          <div className="relative">
            {L.map((row, i) => <Row key={i} cells={row} lh={cell.h} />)}
            {under && (                                                 // a block cursor showing the character under it
              <span aria-hidden className={cn('pointer-events-none absolute whitespace-pre text-center', focused ? 'terminal-cursor bg-[#7cc4ff] text-[#0d1117]' : 'outline outline-1 -outline-offset-1 outline-[#7cc4ff]')}
                style={{ left: s.x * cell.w, top: s.y * cell.h, width: cell.w, height: cell.h, lineHeight: `${cell.h}px` }}>{focused ? under.ch : ''}</span>
            )}
            {hist > 0 && (
              <button type="button" onClick={() => { setBack(0); box.current?.focus() }}
                className="absolute bottom-1 end-1 inline-flex items-center gap-1 rounded-full bg-sky-500/90 px-2.5 py-1 font-sans text-[11px] font-bold text-white shadow-lg hover:bg-sky-500">
                <ArrowDownToLine className="h-3 w-3" />{hist} lines back · back to live
              </button>
            )}
          </div>
        )}
      </div>
    </div>
  )
}
