// A Windows (RDP) or VNC desktop in the page: fits the space (the remote screen follows its size), keyboard and mouse,
// clipboard both ways, Ctrl+Alt+Del, full screen, and drag & drop of files onto the "App Base" drive of the session.
import { useCallback, useEffect, useRef, useState } from 'react'
import { toast } from 'sonner'
import { ClipboardPaste, Expand, Keyboard, Loader2, Maximize2, Minimize2, Plug, PlugZap, Upload } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { apiFetch } from '@/lib/api'
import { cn } from '@/lib/utils'
import { GuacClient, KEY, keysym } from './guac'

/** canFiles / canClip mirror the person's grant (files into the desktop, clipboard). The server enforces both whatever the
 *  browser does; these only keep controls that would not work off the screen. */
export function Desktop({ serverId, serverName, protocol, canFiles = false, canClip = false }: { serverId: number; serverName: string; protocol: 'rdp' | 'vnc'; canFiles?: boolean; canClip?: boolean }) {
  const wrap = useRef<HTMLDivElement>(null)
  const host = useRef<HTMLDivElement>(null)
  const client = useRef<GuacClient | null>(null)
  const pressed = useRef(new Map<string, number>())
  const buttons = useRef(0)
  const [state, setState] = useState<'idle' | 'connecting' | 'connected' | 'closed'>('idle')
  const [error, setError] = useState('')
  const [scale, setScale] = useState(1)
  const [size, setSize] = useState({ w: 0, h: 0 })
  const [full, setFull] = useState(false)
  const [clip, setClip] = useState<{ open: boolean; remote: string; local: string }>({ open: false, remote: '', local: '' })
  const [uploads, setUploads] = useState<{ name: string; size: number; sent: number; error?: string }[]>([])
  const [drag, setDrag] = useState(false)
  const [fps, setFps] = useState(0)
  const frames = useRef(0)

  const area = () => { const el = wrap.current; return el ? { w: Math.max(320, el.clientWidth), h: Math.max(240, el.clientHeight) } : { w: 1280, h: 720 } }

  const gen = useRef(0)                       // bumped by every connect and on unmount: a connect that was overtaken opens nothing
  const connect = useCallback(async () => {
    const my = ++gen.current
    setError(''); setState('connecting')
    try {
      const { w, h } = area()
      const { ticket } = await apiFetch<{ ticket: string }>(`/api/remote/servers/${serverId}/ticket`, { method: 'POST', body: { protocol, width: w, height: h, dpi: 96 } })
      if (my !== gen.current) return
      const proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:'
      const ws = new WebSocket(`${proto}//${window.location.host}/ws/remote/${serverId}?ticket=${encodeURIComponent(ticket)}`)
      const c = new GuacClient(ws, {
        onState: (s) => { setState(s === 'connecting' ? 'connecting' : s); if (s === 'connected') window.setTimeout(() => host.current?.parentElement?.focus(), 50) },
        onError: (m) => setError(m),
        onSize: (sw, sh) => setSize({ w: sw, h: sh }),
        onClipboard: (t) => {
          setClip((x) => ({ ...x, remote: t }))
          // like Guacamole: what the remote copies lands on this computer's clipboard (the panel keeps it if the browser refuses)
          void navigator.clipboard?.writeText(t).then(() => toast.success('Copied from the remote', { id: 'rclip', duration: 1500 })).catch(() => undefined)
        },
        onFrame: () => { frames.current++ },
      }, (css) => { if (host.current) host.current.style.cursor = css })
      client.current?.close()
      client.current = c
      if (host.current) { host.current.innerHTML = ''; host.current.appendChild(c.display.root) }
      ws.addEventListener('close', (ev) => { if (ev.code === 1008) setError('The session was refused: access removed, remote sessions turned off, or the ticket expired.') })
    } catch (e) {
      if (my !== gen.current) return
      setState('closed'); setError((e as Error).message)
    }
  }, [serverId, protocol])

  useEffect(() => { void connect(); return () => { gen.current++; client.current?.close(); client.current = null } }, [connect])
  useEffect(() => { const t = window.setInterval(() => { setFps(frames.current); frames.current = 0 }, 1000); return () => window.clearInterval(t) }, [])

  // fit: the remote screen follows the space (RDP display-update); anything left over is scaled down, never up
  useEffect(() => {
    const el = wrap.current
    if (!el) return
    let t = 0
    const ro = new ResizeObserver(() => {
      window.clearTimeout(t)
      if (el.clientWidth < 50) return                      // hidden (another session tab is open): keep the remote size
      t = window.setTimeout(() => { const a = area(); client.current?.size(a.w, a.h) }, 350)
    })
    ro.observe(el)
    return () => { ro.disconnect(); window.clearTimeout(t) }
  }, [])
  useEffect(() => {
    const a = area()
    if (size.w && size.h && (wrap.current?.clientWidth ?? 0) >= 50) setScale(Math.min(1, a.w / size.w, a.h / size.h))
  }, [size, full])

  const releaseAll = () => { pressed.current.forEach((k) => client.current?.key(k, false)); pressed.current.clear() }
  const onKeyDown = (e: React.KeyboardEvent) => {
    e.stopPropagation()                                   // every key belongs to the remote desktop, never to the app's shortcuts
    if (!client.current || state !== 'connected') return
    const k = keysym(e.nativeEvent)
    if (k == null) return
    e.preventDefault()
    pressed.current.set(e.code || e.key, k)
    client.current.key(k, true)
  }
  const onKeyUp = (e: React.KeyboardEvent) => {
    e.stopPropagation()
    if (!client.current) return
    const k = pressed.current.get(e.code || e.key) ?? keysym(e.nativeEvent)
    if (k == null) return
    e.preventDefault()
    pressed.current.delete(e.code || e.key)
    client.current.key(k, false)
  }
  const pos = (e: React.PointerEvent | React.WheelEvent) => {
    const r = host.current!.getBoundingClientRect()
    return { x: (e.clientX - r.left) / scale, y: (e.clientY - r.top) / scale }
  }
  const BTN = [1, 2, 4]
  const onPointer = (e: React.PointerEvent) => {
    if (!client.current || state !== 'connected') return
    if (e.type === 'pointerdown') { buttons.current |= BTN[e.button] ?? 0; (e.target as Element).setPointerCapture?.(e.pointerId) }
    if (e.type === 'pointerup') buttons.current &= ~(BTN[e.button] ?? 0)
    const p = pos(e)
    client.current.mouse(p.x, p.y, buttons.current)
  }
  const onWheel = (e: React.WheelEvent) => {
    if (!client.current) return
    const p = pos(e), b = e.deltaY < 0 ? 8 : 16
    client.current.mouse(p.x, p.y, buttons.current | b)
    client.current.mouse(p.x, p.y, buttons.current)
  }
  const cad = () => { const c = client.current; if (!c) return; c.key(KEY.ctrl, true); c.key(KEY.alt, true); c.key(KEY.del, true); c.key(KEY.del, false); c.key(KEY.alt, false); c.key(KEY.ctrl, false) }
  const toggleFull = async () => {
    const el = wrap.current?.parentElement
    if (!el) return
    if (document.fullscreenElement) { await document.exitFullscreen(); setFull(false) } else { await el.requestFullscreen(); setFull(true) }
  }
  useEffect(() => { const f = () => setFull(!!document.fullscreenElement); document.addEventListener('fullscreenchange', f); return () => document.removeEventListener('fullscreenchange', f) }, [])

  const sendFiles = async (files: FileList | File[]) => {
    const c = client.current
    if (!c || protocol !== 'rdp') { toast.error('Files can be dropped into Windows (RDP) sessions only'); return }
    if (!canFiles) { toast.error('You may not put files on this desktop. An administrator can allow it in Access.'); return }
    for (const f of Array.from(files)) {
      setUploads((u) => [...u, { name: f.name, size: f.size, sent: 0 }])
      try {
        await c.upload(f, (sent) => setUploads((u) => u.map((x) => (x.name === f.name ? { ...x, sent } : x))))
        toast.success(`${f.name} is in the "App Base" drive of the session`)
        setUploads((u) => u.filter((x) => x.name !== f.name))
      } catch (e) {
        setUploads((u) => u.map((x) => (x.name === f.name ? { ...x, error: (e as Error).message } : x)))
      }
    }
  }

  return (
    <div className="flex h-full min-h-0 flex-col gap-2 bg-surface" >
      <div className="flex flex-wrap items-center gap-2 text-xs">
        <span className={cn('inline-flex items-center gap-1.5 rounded-full px-2 py-0.5 font-bold', state === 'connected' ? 'bg-emerald-100 text-emerald-800' : state === 'connecting' ? 'bg-sky-100 text-sky-800' : 'bg-slate-100 text-slate-600')}>
          {state === 'connecting' ? <Loader2 className="h-3 w-3 animate-spin" /> : <span className={cn('h-2 w-2 rounded-full', state === 'connected' ? 'bg-emerald-500' : 'bg-slate-400')} />}
          {state === 'connected' ? `${protocol.toUpperCase()} · ${size.w}×${size.h}${scale < 1 ? ` · ${Math.round(scale * 100)}%` : ''} · ${fps ? `${fps} fps` : 'idle'}` : state === 'connecting' ? 'Connecting…' : 'Disconnected'}
        </span>
        <span className="text-gray-500">Click the screen to type. {protocol === 'rdp' && canFiles ? 'Drop files on it to put them in the “App Base” drive.' : ''}</span>
        <span className="ms-auto flex flex-wrap items-center gap-1.5">
          <Button size="sm" variant="outline" disabled={state !== 'connected'} onClick={cad} title="Send Ctrl+Alt+Del"><Keyboard className="h-3.5 w-3.5" />Ctrl+Alt+Del</Button>
          {canClip && <Button size="sm" variant="outline" disabled={state !== 'connected'} onClick={() => setClip((x) => ({ ...x, open: !x.open }))}><ClipboardPaste className="h-3.5 w-3.5" />Clipboard</Button>}
          {protocol === 'rdp' && canFiles && <label className={cn('inline-flex h-8 cursor-pointer items-center gap-1.5 rounded-xl border border-border px-3 text-xs font-bold hover:bg-muted', state !== 'connected' && 'pointer-events-none opacity-50')}>
            <Upload className="h-3.5 w-3.5" />Upload<input type="file" multiple hidden onChange={(e) => { if (e.target.files) void sendFiles(e.target.files); e.target.value = '' }} /></label>}
          <Button size="sm" variant="outline" onClick={() => void toggleFull()} title="Full screen">{full ? <Minimize2 className="h-3.5 w-3.5" /> : <Maximize2 className="h-3.5 w-3.5" />}</Button>
          {state === 'connected' || state === 'connecting'
            ? <Button size="sm" variant="outline" onClick={() => { client.current?.close(); setState('closed') }}><Plug className="h-3.5 w-3.5" />Disconnect</Button>
            : <Button size="sm" onClick={() => void connect()}><PlugZap className="h-3.5 w-3.5" />Reconnect</Button>}
        </span>
      </div>
      {error && <div role="alert" className="rounded-xl border border-red-300 bg-red-50 px-3 py-2 text-xs text-red-900">{error}</div>}
      <div ref={wrap} tabIndex={0} data-keyboard-capture aria-label={`${serverName} desktop`}
        onKeyDown={onKeyDown} onKeyUp={onKeyUp} onBlur={releaseAll}
        onPaste={(e) => { const t = e.clipboardData.getData('text'); if (t && canClip) { client.current?.clipboard(t); e.preventDefault() } }}
        onDragOver={(e) => { e.preventDefault(); if (canFiles && protocol === 'rdp') setDrag(true) }} onDragLeave={() => setDrag(false)}
        onDrop={(e) => { e.preventDefault(); setDrag(false); if (e.dataTransfer.files.length) void sendFiles(e.dataTransfer.files) }}
        onContextMenu={(e) => e.preventDefault()}
        className={cn('scheme-light relative min-h-[420px] flex-1 overflow-hidden rounded-xl border border-slate-700 bg-[#0b0f17] outline-none focus:ring-2 focus:ring-sky-500/60', drag && 'ring-4 ring-sky-400')}>
        <div ref={host} className="absolute left-0 top-0 origin-top-left" style={{ transform: `scale(${scale})` }}
          onPointerDown={onPointer} onPointerUp={onPointer} onPointerMove={onPointer} onWheel={onWheel} />
        {state !== 'connected' && (
          <div className="absolute inset-0 grid place-items-center text-center text-sm text-slate-300">
            {state === 'connecting' ? <span className="inline-flex items-center gap-2"><Loader2 className="h-5 w-5 animate-spin" />Opening {serverName}…</span>
              : <span>Session closed. <button type="button" className="font-bold text-sky-300 underline" onClick={() => void connect()}>Reconnect</button></span>}
          </div>
        )}
        {clip.open && canClip && (
          <div className="absolute end-3 top-3 z-20 grid w-[min(44rem,calc(100%-1.5rem))] gap-2 rounded-xl border border-border bg-surface/95 p-3 shadow-2xl backdrop-blur sm:grid-cols-2" onKeyDown={(e) => e.stopPropagation()} onKeyUp={(e) => e.stopPropagation()}>
            <label className="text-[11px] font-bold text-gray-600">Send to the remote clipboard
              <textarea value={clip.local} onChange={(e) => setClip((x) => ({ ...x, local: e.target.value }))} rows={3} className="mt-1 w-full rounded-lg border border-border bg-surface p-2 font-mono text-xs" placeholder="Type or paste here, then Send" />
              <Button size="sm" className="mt-1" onClick={() => { client.current?.clipboard(clip.local); toast.success('Sent: paste it on the remote with Ctrl+V') }}>Send</Button>
            </label>
            <label className="text-[11px] font-bold text-gray-600">Copied on the remote
              <textarea readOnly value={clip.remote} rows={3} className="mt-1 w-full rounded-lg border border-border bg-surface p-2 font-mono text-xs" placeholder="Copy something on the remote: it appears here" />
              <Button size="sm" variant="outline" className="mt-1" disabled={!clip.remote} onClick={() => void navigator.clipboard?.writeText(clip.remote).then(() => toast.success('Copied to this computer'))}>Copy to this computer</Button>
            </label>
          </div>
        )}
        {drag && <div className="pointer-events-none absolute inset-0 grid place-items-center bg-sky-500/20 text-lg font-extrabold text-white"><span className="inline-flex items-center gap-2"><Expand className="h-6 w-6" />Drop to upload into the session</span></div>}
        {uploads.length > 0 && (
          <div className="absolute bottom-3 end-3 w-72 space-y-1.5 rounded-xl border border-slate-600 bg-slate-900/90 p-2 text-xs text-slate-100 shadow-xl">
            {uploads.map((u) => (
              <div key={u.name}>
                <div className="flex justify-between gap-2"><span className="truncate">{u.name}</span><span className={u.error ? 'text-red-300' : ''}>{u.error ? 'failed' : `${Math.round((100 * u.sent) / Math.max(1, u.size))}%`}</span></div>
                <div className="mt-0.5 h-1 overflow-hidden rounded-full bg-slate-700"><div className="h-full bg-sky-400" style={{ width: `${(100 * u.sent) / Math.max(1, u.size)}%` }} /></div>
                {u.error && <div className="text-[10px] text-red-300">{u.error}</div>}
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  )
}
