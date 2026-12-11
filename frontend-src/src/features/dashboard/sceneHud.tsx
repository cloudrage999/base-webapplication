import { useEffect, useRef, useState, type ReactNode } from 'react'
import { Monitor as MonitorIcon } from 'lucide-react'
import type { TopoLevel } from './HubTopology'

// The glass instrument panels and the clock that sit in FRONT of the 3D scenes (Computer Systems and Cosmos): System Metrics, Node Status,
// Data Flow with a one-minute history, Network Health, and the User PC chip with the live clock. Everything shown is real data.
// Status is never colour alone (dot + symbol + word).

export interface HudProps { hub: TopoLevel; sender: TopoLevel; receiver: TopoLevel; sendRate: number; recvRate: number }

export const GLYPH: Record<TopoLevel, string> = { ok: '✓', warn: '!', down: '✕', idle: '–' }
export const WORD: Record<TopoLevel, string> = { ok: 'online', warn: 'connecting', down: 'down', idle: 'offline' }
export const DOT: Record<TopoLevel, string> = { ok: '#22e07a', warn: '#fbbf24', down: '#f43f5e', idle: '#94a3b8' }
export const fmt = (n: number) => (n >= 1000 ? `${(n / 1000).toFixed(2)}k` : n >= 10 ? `${Math.round(n)}` : n.toFixed(1))
const A1 = '#38bdf8'

/** Glass panel look of the concept picture: deep-blue translucent glass, bright cyan edge, soft glow. */
export const chrome = (light: boolean): React.CSSProperties => light
  ? { background: 'linear-gradient(180deg, rgba(255,255,255,.94), rgba(226,238,252,.9))', border: '1px solid rgba(37,99,235,.55)', color: '#0f172a', boxShadow: '0 4px 18px rgba(37,99,235,.2)', backdropFilter: 'blur(6px)' }
  : { background: 'linear-gradient(180deg, rgba(16,40,104,.6), rgba(4,10,40,.8))', border: '1px solid rgba(80,170,255,.8)', color: '#eaf4ff', boxShadow: '0 0 22px rgba(40,130,255,.4), inset 0 0 20px rgba(60,150,255,.14), inset 0 1px 0 rgba(160,220,255,.5)', backdropFilter: 'blur(6px)' }


// ---------------------------------------------------------------- the panels at the bottom (real data only)
function Panel({ title, icon, children, light, className = '', tilt = [8, 0], flat }: { title: string; icon?: ReactNode; children: ReactNode; light: boolean; className?: string; tilt?: [number, number]; flat?: boolean }) {
  return (
    <div className={`rounded-xl px-3 py-2 ${className}`}
      style={flat ? { ...chrome(light), textRendering: 'geometricPrecision' } : { ...chrome(light), transform: `rotateX(${tilt[0]}deg) rotateY(${tilt[1]}deg)`, transformOrigin: '50% 100%', transformStyle: 'preserve-3d' }}>
      <div className="mb-1 flex items-center gap-1.5 text-[12px] font-bold tracking-wide" style={{ color: light ? '#1d4ed8' : '#7fd0ff' }}>{icon}{title}</div>
      {children}
    </div>
  )
}
function Ring({ pct, color, label, light }: { pct: number; color: string; label: string; light: boolean }) {
  const C = 2 * Math.PI * 22, p = Math.max(0, Math.min(100, pct))
  return (
    <div className="text-center">
      <svg width="58" height="58" viewBox="0 0 58 58" role="img" aria-label={`${label} ${Math.round(p)} percent`}>
        <circle cx="29" cy="29" r="22" fill="none" stroke={light ? '#cbd5e1' : 'rgba(255,255,255,.14)'} strokeWidth="6" />
        <circle cx="29" cy="29" r="22" fill="none" stroke={color} strokeWidth="6" strokeLinecap="round" strokeDasharray={`${(p / 100) * C} ${C}`} transform="rotate(-90 29 29)" style={{ filter: light ? 'none' : `drop-shadow(0 0 4px ${color})` }} />
        <text x="29" y="33" textAnchor="middle" fontSize="13" fontWeight="800" fill="currentColor">{Math.round(p)}%</text>
      </svg>
      <div className="-mt-0.5 text-[11px] opacity-85">{label}</div>
    </div>
  )
}
/** `flat` keeps the panels square to the screen: a tilted layer is resampled by the browser, which softens text and thin chart lines (the Asteroids scene uses it). */
export function Hud({ props, light, docked, flat }: { props: HudProps; light: boolean; docked?: boolean; flat?: boolean }) {
  const { hub, sender, receiver, sendRate, recvRate } = props
  const hist = useRef<{ s: number[]; r: number[] }>({ s: [], r: [] })
  const live = useRef({ s: sendRate, r: recvRate }); live.current = { s: sendRate, r: recvRate }
  const [, tick] = useState(0)
  useEffect(() => {
    const step = () => { const h = hist.current; h.s.push(live.current.s); h.r.push(live.current.r); if (h.s.length > 60) { h.s.shift(); h.r.shift() } tick((n) => n + 1) }
    step()
    const id = window.setInterval(step, 1000)
    return () => window.clearInterval(id)
  }, [])
  const online = [sender, hub, receiver].filter((l) => l === 'ok').length
  const max = Math.max(1, ...hist.current.s, ...hist.current.r)
  const pts = (a: number[]) => a.map((v, i) => `${(i / 59) * 100 + (60 - a.length) * (100 / 59)},${46 - (v / max) * 42}`)
  const area = (a: number[]) => (a.length ? `M${pts(a)[0]} L${pts(a).join(' L')} L100,46 L${(60 - a.length) * (100 / 59)},46 Z` : '')
  const mute = light ? '#475569' : '#9fb4d6'
  const delivery = sendRate >= 0.5 ? Math.min(100, (recvRate / sendRate) * 100) : 0
  const load = Math.min(100, (sendRate / max) * 100)
  const row = (name: string, level: TopoLevel) => (
    <div className="flex items-center gap-2 text-[13px]"><span aria-hidden className="inline-block h-3 w-3 rounded-full" style={{ background: DOT[level], boxShadow: `0 0 8px ${DOT[level]}` }} /><span className="w-16">{name}</span><span style={{ color: DOT[level] }} className="font-semibold">{GLYPH[level]} {WORD[level][0].toUpperCase() + WORD[level].slice(1)}</span></div>)
  return (
    <div className={docked ? 'pointer-events-none relative flex items-end gap-2 p-2' : 'pointer-events-none absolute inset-x-2 bottom-2 flex items-end gap-2'} style={flat ? undefined : { perspective: 1100, perspectiveOrigin: '50% 0%' }}>
      <Panel flat={flat} title="System Metrics" icon={<span aria-hidden>▮▮</span>} light={light} className="hidden sm:block" tilt={[9, 12]}>
        <div className="flex items-center gap-3">
          <Ring pct={delivery} color="#38bdf8" label="Delivery" light={light} />
          <Ring pct={load} color="#ff9d2e" label="Load" light={light} />
          <Ring pct={(online / 3) * 100} color="#22e07a" label="Nodes" light={light} />
          <svg width="120" height="54" viewBox="0 0 100 50" preserveAspectRatio="none" className="hidden lg:block" role="img" aria-label="Send rate history, last minute"><path d={area(hist.current.s)} fill="#38bdf855" /><polyline points={pts(hist.current.s).join(' ')} fill="none" stroke="#38bdf8" strokeWidth="1.4" vectorEffect="non-scaling-stroke" /></svg>
        </div>
      </Panel>
      <Panel flat={flat} title="Node Status" icon={<span aria-hidden>◉</span>} light={light} tilt={[9, 5]}><div className="space-y-1">{row('Sender', sender)}{row('Receiver', receiver)}{row('Hub', hub)}</div></Panel>
      <Panel flat={flat} title="Data Flow" icon={<span aria-hidden>≈</span>} light={light} className="min-w-0 flex-1" tilt={[9, 0]}>
        <div className="flex items-center gap-3">
          <div className="shrink-0 text-[17px]"><div style={{ color: '#22e07a' }} className="font-bold">Out ↑ {fmt(sendRate)} msg/s</div><div style={{ color: '#ff9d2e' }} className="font-bold">In ↓ {fmt(recvRate)} msg/s</div><div className="text-[11px]" style={{ color: mute }}>last minute</div></div>
          <svg className="h-[54px] min-w-0 flex-1" viewBox="0 0 100 50" preserveAspectRatio="none" role="img" aria-label="Send and receive rate history, last minute">
            <path d={area(hist.current.s)} fill="#22e07a55" /><polyline points={pts(hist.current.s).join(' ')} fill="none" stroke="#22e07a" strokeWidth="1.4" vectorEffect="non-scaling-stroke" />
            <path d={area(hist.current.r)} fill="#ff9d2e44" /><polyline points={pts(hist.current.r).join(' ')} fill="none" stroke="#ff9d2e" strokeWidth="1.4" strokeDasharray="3 2" vectorEffect="non-scaling-stroke" />
          </svg>
        </div>
      </Panel>
      <Panel flat={flat} title="Network Health" icon={<span aria-hidden>♥</span>} light={light} className="hidden md:block" tilt={[9, -12]}>
        <Ring pct={(online / 3) * 100} color={online === 3 ? '#22e07a' : online === 0 ? '#f43f5e' : '#fbbf24'} label={online === 3 ? '✓ all up' : online === 0 ? '✕ none up' : '! degraded'} light={light} />
      </Panel>
    </div>
  )
}

export function Clock({ light }: { light: boolean }) {
  const [now, setNow] = useState(() => new Date())
  useEffect(() => { const id = window.setInterval(() => setNow(new Date()), 1000); return () => window.clearInterval(id) }, [])
  return (
    <div className="leading-tight text-end" style={{ color: light ? '#0f172a' : '#fff' }}>
      <div className="text-[18px] font-extrabold tabular-nums">{now.toLocaleTimeString([], { hour12: false })}</div>
      <div className="text-[11px] opacity-75">{now.toLocaleDateString([], { month: 'short', day: 'numeric', year: 'numeric' })}</div>
    </div>
  )
}


/** "User PC" chip with the connection state and the live clock, top left of the scene. */
export function TopChip({ props, light, flat }: { props: HudProps; light: boolean; flat?: boolean }) {
  const pcOk = props.sender === 'ok' && props.receiver === 'ok'
  return (
    <div className="pointer-events-none absolute start-2 top-2 flex items-center gap-3 rounded-xl px-3.5 py-2" style={{ ...chrome(light), ...(flat ? { textRendering: 'geometricPrecision' as const } : { transform: 'perspective(900px) rotateX(-6deg) rotateY(7deg)', transformOrigin: '0 0' }) }}>
      <MonitorIcon className="h-7 w-7" style={{ color: A1 }} aria-hidden />
      <div className="leading-tight"><div className="text-[16px] font-extrabold tracking-wide">User PC</div><div className="text-[11px] opacity-80">Web Application</div></div>
      <span aria-hidden className="h-7 w-px" style={{ background: light ? '#cbd5e1' : 'rgba(255,255,255,.25)' }} />
      <span className="inline-flex items-center gap-1.5 text-[13px] font-bold"><span aria-hidden className="inline-block h-3 w-3 rounded-full" style={{ background: pcOk ? '#22e07a' : '#f43f5e', boxShadow: `0 0 8px ${pcOk ? '#22e07a' : '#f43f5e'}` }} /><span style={{ color: pcOk ? (light ? '#047857' : '#22e07a') : (light ? '#64748b' : '#94a3b8') }}>{pcOk ? 'Connected' : 'Disconnected'}</span></span>
      <span aria-hidden className="h-7 w-px" style={{ background: light ? '#cbd5e1' : 'rgba(255,255,255,.25)' }} />
      <Clock light={light} />
    </div>
  )
}
