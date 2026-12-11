import { useEffect, useMemo, useRef, useState } from 'react'
import { useThemeStore } from '@/store/theme'
import { usePersonalize } from '@/store/personalize'
import type { TopoLevel } from './HubTopology'

// The seven painted worlds. Each is a painted panorama (public/worlds/<id>.webp) with the three stations in it; everything that is TRUE is drawn
// live on top: names, status (symbol + word + colour), ports, the hub name, the message-rate pills, and a glowing particle stream whose count and
// speed follow the real msg/s. A station that is not healthy is dimmed and tinted (red = down, amber = connecting), never by colour alone.

export type ArtId = 'frozen' | 'lava' | 'magic' | 'poison' | 'forest' | 'desert' | 'sea'
interface Props { hub: TopoLevel; sender: TopoLevel; receiver: TopoLevel; hubName: string | null; sendRate: number; recvRate: number; senderPort?: number | null; receiverPort?: number | null }

export interface Geo { w: number; h: number; sx: number; hx: number; rx: number; sy: number; hy: number; ry: number; cap: number; c: [string, string]; title: string }
// positions are fractions of the picture; sy/hy/ry = height of each station's stream port, cap = height of the captions
export const GEO: Record<ArtId, Geo> = {
  frozen: { w: 1536, h: 532, sx: 0.2, hx: 0.47, rx: 0.8, sy: 0.55, hy: 0.52, ry: 0.55, cap: 0.84, c: ['#38bdf8', '#e0f7ff'], title: 'Ice / Frost' },
  lava:   { w: 1536, h: 532, sx: 0.2, hx: 0.5,  rx: 0.8, sy: 0.55, hy: 0.52, ry: 0.55, cap: 0.84, c: ['#ff7a1a', '#ffd166'], title: 'Magma / Lava' },
  poison: { w: 1536, h: 486, sx: 0.22, hx: 0.48, rx: 0.8, sy: 0.55, hy: 0.52, ry: 0.55, cap: 0.86, c: ['#7dff3a', '#e2ffb0'], title: 'Poison / Spooky' },
  magic:  { w: 1536, h: 486, sx: 0.2, hx: 0.49, rx: 0.82, sy: 0.58, hy: 0.55, ry: 0.58, cap: 0.86, c: ['#c4b5fd', '#fcd34d'], title: 'Magic / Gravity' },
  desert: { w: 1536, h: 476, sx: 0.2, hx: 0.49, rx: 0.81, sy: 0.62, hy: 0.6, ry: 0.62, cap: 0.88, c: ['#ffb347', '#fff1b0'], title: 'Desert' },
  forest: { w: 1536, h: 476, sx: 0.22, hx: 0.5, rx: 0.82, sy: 0.55, hy: 0.55, ry: 0.55, cap: 0.88, c: ['#4ade80', '#5eead4'], title: 'Forest' },
  sea:    { w: 2488, h: 540, sx: 0.17, hx: 0.5, rx: 0.845, sy: 0.55, hy: 0.52, ry: 0.55, cap: 0.88, c: ['#38e1ff', '#e0ffff'], title: 'Sea' },
}
export const isArtId = (v: string): v is ArtId => v in GEO

const GLYPH: Record<TopoLevel, string> = { ok: '✓', warn: '!', down: '✕', idle: '–' }
const WORD: Record<TopoLevel, string> = { ok: 'connected', warn: 'connecting', down: 'down', idle: 'offline' }
const DOT: Record<TopoLevel, string> = { ok: '#4ade80', warn: '#fbbf24', down: '#f87171', idle: '#94a3b8' }
const TINT: Record<TopoLevel, string | null> = { ok: null, warn: 'rgba(251,191,36,.30)', down: 'rgba(239,68,68,.42)', idle: 'rgba(8,10,20,.50)' }
const fmt = (n: number) => (n >= 1000 ? `${(n / 1000).toFixed(1)}k` : `${Math.round(n)}`)

function Station({ x, y, name, sub, level, port }: { x: number; y: number; name: string; sub: string; level: TopoLevel; port?: number | null }) {
  return (
    <div className="pointer-events-none absolute text-center" style={{ left: `${x * 100}%`, top: `${y * 100}%`, transform: 'translate(-50%,-50%)', textShadow: '0 1px 4px #000, 0 0 10px rgba(0,0,0,.9)', color: '#fff', whiteSpace: 'nowrap' }}>
      <div style={{ fontSize: 'clamp(11px, 1.45cqw, 17px)', fontWeight: 700, lineHeight: 1.1 }}>{name}</div>
      <div style={{ fontSize: 'clamp(9px, 1cqw, 12px)', opacity: 0.85 }}>{sub}</div>
      <div style={{ fontSize: 'clamp(9px, 1cqw, 12px)', fontWeight: 600 }}>
        <span style={{ color: DOT[level] }}>{GLYPH[level]}</span> {WORD[level]}{port ? ` · port ${port}` : ''}
      </div>
    </div>
  )
}

export function HubArt({ world, ...p }: Props & { world: ArtId }) {
  const g = GEO[world]
  const motion = usePersonalize((s) => s.motion)
  const reduce = useThemeStore((s) => s.reduceMotion) || motion === 'off'
  const box = useRef<HTMLDivElement>(null)
  const cv = useRef<HTMLCanvasElement>(null)
  const img = useRef<HTMLImageElement>(null)
  const [vis, setVis] = useState(true)
  const [ok, setOk] = useState(true)
  const sendOk: TopoLevel = p.sender === 'ok' && p.hub === 'ok' ? 'ok' : p.sender === 'down' || p.hub === 'down' ? 'down' : p.sender === 'warn' ? 'warn' : 'idle'
  const recvOk: TopoLevel = p.receiver === 'ok' && p.hub === 'ok' ? 'ok' : p.receiver === 'down' || p.hub === 'down' ? 'down' : p.receiver === 'warn' ? 'warn' : 'idle'
  const live = useRef({ sendOk, recvOk, s: p.sendRate, r: p.recvRate }); live.current = { sendOk, recvOk, s: p.sendRate, r: p.recvRate }
  const src = `${import.meta.env.BASE_URL}worlds/${world}.webp`

  useEffect(() => {
    const el = box.current; if (!el) return
    const io = new IntersectionObserver(([e]) => setVis(e.isIntersecting), { rootMargin: '60px' }); io.observe(el)
    const onv = () => setVis(document.visibilityState === 'visible' && el.getBoundingClientRect().bottom > 0)
    document.addEventListener('visibilitychange', onv)
    return () => { io.disconnect(); document.removeEventListener('visibilitychange', onv) }
  }, [])

  // the stream: particles ride a gentle S-curve between the two stations' ports; count and speed follow log(msg/s); stops when the link is not healthy
  const P = useMemo(() => ({ n1: 46, n2: 46 }), [])
  useEffect(() => {
    const c = cv.current, el = box.current; if (!c || !el) return
    const ctx = c.getContext('2d'); if (!ctx) return
    let raf = 0, W = 0, H = 0
    const size = () => { const r = el.getBoundingClientRect(), d = Math.min(1.5, window.devicePixelRatio || 1); W = r.width; H = r.height; c.width = Math.round(W * d); c.height = Math.round(H * d); ctx.setTransform(d, 0, 0, d, 0, 0) }
    size(); const ro = new ResizeObserver(size); ro.observe(el)
    const seeds = Array.from({ length: 2 * P.n1 }, (_, i) => ({ u: (i * 0.6180339) % 1, k: (i * 0.37) % 1 }))
    const pt = (x0: number, y0: number, x1: number, y1: number, u: number, ph: number) => {
      const x = x0 + (x1 - x0) * u, amp = H * 0.045 * Math.sin(Math.PI * u) ; return [x, y0 + (y1 - y0) * u + Math.sin(u * Math.PI * 2 + ph) * amp] as const
    }
    let last = performance.now(), t = 0
    const draw = (now: number) => {
      raf = requestAnimationFrame(draw)
      if (!vis) { last = now; return }
      const dt = Math.min(0.05, (now - last) / 1000); last = now; t += reduce ? 0 : dt
      ctx.clearRect(0, 0, W, H); ctx.globalCompositeOperation = 'lighter'
      const L = live.current
      const link = (x0: number, y0: number, x1: number, y1: number, lvl: TopoLevel, rate: number, off: number) => {
        if (lvl !== 'ok' || rate < 0.5) return
        const n = Math.round(14 + Math.min(1, Math.log10(1 + rate) / 3.6) * (P.n1 - 14)), spd = 0.08 + Math.min(1, Math.log10(1 + rate) / 3.6) * 0.34
        for (let i = 0; i < n; i++) {
          const s = seeds[off + i], u = (s.u + t * spd * (0.7 + s.k * 0.6)) % 1, [x, y] = pt(x0, y0, x1, y1, u, t * 0.9)
          const a = Math.sin(Math.PI * u) , r = (0.7 + s.k * 1.1) * (W / 1100)
          const gr = ctx.createRadialGradient(x, y, 0, x, y, r * 3); gr.addColorStop(0, g.c[1]); gr.addColorStop(0.35, g.c[0] + 'cc'); gr.addColorStop(1, g.c[0] + '00')
          ctx.globalAlpha = 0.25 + 0.75 * a; ctx.fillStyle = gr; ctx.beginPath(); ctx.arc(x, y, r * 3, 0, 6.2832); ctx.fill()
        }
      }
      link(W * (g.sx + 0.05), H * g.sy, W * (g.hx - 0.06), H * g.hy, L.sendOk, L.s, 0)
      link(W * (g.hx + 0.06), H * g.hy, W * (g.rx - 0.05), H * g.ry, L.recvOk, L.r, P.n1)
      ctx.globalAlpha = 1; ctx.globalCompositeOperation = 'source-over'
      if (reduce) { cancelAnimationFrame(raf); raf = 0 }
    }
    raf = requestAnimationFrame(draw)
    return () => { cancelAnimationFrame(raf); ro.disconnect() }
  }, [g, P, reduce, vis, world])

  const onMove = (e: React.PointerEvent) => {
    if (reduce || !img.current || !box.current) return
    const r = box.current.getBoundingClientRect(), x = (e.clientX - r.left) / r.width - 0.5, y = (e.clientY - r.top) / r.height - 0.5
    img.current.style.transform = `scale(1.05) translate(${(-x * 14).toFixed(1)}px, ${(-y * 8).toFixed(1)}px)`
  }
  const label = `Hub link topology, ${g.title} world. Hub ${p.hub}, sender ${p.sender}, receiver ${p.receiver}. Sending ${Math.round(p.sendRate)} messages per second, receiving ${Math.round(p.recvRate)}.`
  const glowAt = (x: number, y: number, lvl: TopoLevel) => TINT[lvl] && <div className="pointer-events-none absolute" style={{ left: `${(x - 0.14) * 100}%`, top: `${(y - 0.5) * 100}%`, width: '28%', height: '100%', background: `radial-gradient(closest-side, ${TINT[lvl]}, transparent)`, mixBlendMode: lvl === 'idle' ? 'multiply' : 'normal' }} />
  if (!ok) return <div className="grid place-items-center text-xs text-slate-400" style={{ aspectRatio: `${g.w} / ${g.h}`, background: '#05060f' }}>The picture for this world could not be loaded.</div>
  return (
    <div ref={box} onPointerMove={onMove} className="relative overflow-hidden" role="img" aria-label={label}
      style={{ aspectRatio: `${g.w} / ${g.h}`, maxHeight: 560, width: '100%', containerType: 'inline-size', background: '#05060f' }}>
      <img ref={img} src={src} alt="" draggable={false} onError={() => setOk(false)} className="absolute inset-0 h-full w-full select-none object-cover" style={{ transform: 'scale(1.05)', transition: 'transform .35s ease-out' }} />
      {glowAt(g.sx, g.sy - 0.1, p.sender)}{glowAt(g.hx, g.hy - 0.1, p.hub)}{glowAt(g.rx, g.ry - 0.1, p.receiver)}
      {sendOk !== 'ok' && <div className="pointer-events-none absolute" style={{ left: `${(g.sx + 0.05) * 100}%`, width: `${(g.hx - g.sx - 0.11) * 100}%`, top: `${(g.sy - 0.1) * 100}%`, height: '20%', background: 'radial-gradient(closest-side, rgba(3,5,12,.82), rgba(3,5,12,.6) 60%, transparent)' }} />}
      {recvOk !== 'ok' && <div className="pointer-events-none absolute" style={{ left: `${(g.hx + 0.06) * 100}%`, width: `${(g.rx - g.hx - 0.11) * 100}%`, top: `${(g.ry - 0.1) * 100}%`, height: '20%', background: 'radial-gradient(closest-side, rgba(3,5,12,.82), rgba(3,5,12,.6) 60%, transparent)' }} />}
      <canvas ref={cv} className="pointer-events-none absolute inset-0 h-full w-full" aria-hidden />
      {sendOk === 'ok' && p.sendRate >= 0.5 && <div className="pointer-events-none absolute rounded-full px-2.5 py-1 text-[15px] font-bold text-white" style={{ left: `${((g.sx + g.hx) / 2) * 100}%`, top: `${(g.sy - 0.2) * 100}%`, transform: 'translateX(-50%)', background: 'rgba(0,0,0,.55)', backdropFilter: 'blur(3px)' }}>{fmt(p.sendRate)} msg/s</div>}
      {recvOk === 'ok' && p.recvRate >= 0.5 && <div className="pointer-events-none absolute rounded-full px-2.5 py-1 text-[15px] font-bold text-white" style={{ left: `${((g.hx + g.rx) / 2) * 100}%`, top: `${(g.ry - 0.2) * 100}%`, transform: 'translateX(-50%)', background: 'rgba(0,0,0,.55)', backdropFilter: 'blur(3px)' }}>{fmt(p.recvRate)} msg/s</div>}
      <Station x={g.sx} y={g.cap} name="Sender" sub="order session" level={p.sender} port={p.senderPort} />
      <Station x={g.hx} y={g.cap} name="HUB" sub={p.hubName ?? 'no active hub'} level={p.hub} />
      <Station x={g.rx} y={g.cap} name="Receiver" sub="response session" level={p.receiver} port={p.receiverPort} />
      <span className="pointer-events-none absolute start-2 top-1.5 rounded px-1.5 text-[10px] font-semibold text-white/80" style={{ background: 'rgba(0,0,0,.35)' }}>{g.title}</span>
    </div>
  )
}
