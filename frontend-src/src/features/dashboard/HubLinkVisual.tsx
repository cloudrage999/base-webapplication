import { lazy, Suspense, useEffect, useMemo, useState, type ReactNode } from 'react'
import { useThemeStore } from '@/store/theme'
import { useCommittedLook } from './hubGate'
import { useTier } from '@/lib/useTier'
import { HubTopology } from './HubTopology'
import { HubSystems2D } from './HubSystems2D'
import type { VisualId } from '@/lib/hubLooks'
import { ScenePoster } from './scenePoster'
import type { TopoLevel } from './HubTopology'

const HubCosmos3D = lazy(() => import('./HubCosmos3D').then((m) => ({ default: m.HubCosmos3D })))
const HubSystems3D = lazy(() => import('./HubSystems3D').then((m) => ({ default: m.HubSystems3D })))
import { HubArt, isArtId } from './HubArt'
const HubWorld3D = lazy(() => import('./HubWorld3D').then((m) => ({ default: m.HubWorld3D })))
/** Mounts its children after the page has painted (two frames), so a heavy 3D scene never blocks the first paint of the Dashboard. */
function Deferred({ children, fallback }: { children: ReactNode; fallback: ReactNode }) {
  const [on, setOn] = useState(false)
  useEffect(() => { let b = 0; const a = requestAnimationFrame(() => { b = requestAnimationFrame(() => setOn(true)) }); return () => { cancelAnimationFrame(a); cancelAnimationFrame(b) } }, [])
  return <>{on ? children : fallback}</>
}

// The hub-link element has nine looks, chosen in Personalise. They all draw the SAME three real things (sender session, hub, receiver session) from the SAME
// props (connection levels, real msg/s, ports, active hub name). Only appearance changes; a failed link is marked with a symbol and text
// in every look, never by colour alone. Nothing here sends, connects or changes anything.

export type { VisualId }

interface Props { hub: TopoLevel; sender: TopoLevel; receiver: TopoLevel; ws?: TopoLevel; hubName: string | null; sendRate: number; recvRate: number; senderPort?: number | null; receiverPort?: number | null }

/** Deterministic pseudo-random in [0,1): decorative particles never jump between renders. */
const rnd = (i: number) => { const x = Math.sin(i * 127.1 + 311.7) * 43758.5453; return x - Math.floor(x) }

const GLYPH: Record<TopoLevel, string> = { ok: '✓', warn: '!', down: '✕', idle: '–' }
const WORD: Record<TopoLevel, string> = { ok: 'connected', warn: 'connecting', down: 'down', idle: 'offline' }
const BADGE: Record<TopoLevel, string> = { ok: '#16a34a', warn: '#d97706', down: '#dc2626', idle: '#64748b' }

interface Look {
  bg: string; bgDeep: string; text: string; sub: string; mono: boolean
  link: [string, string]          // flow colours (healthy)
  node: 'rack' | 'reactor' | 'crystal' | 'cell'
  a: string; b: string; c: string // node light / body / shadow
}
const LOOK: Record<Exclude<VisualId, 'cosmos'>, Look> = {
  systems: { bg: '#0b1220', bgDeep: '#070c16', text: '#e2e8f0', sub: '#94a3b8', mono: true, link: ['#38bdf8', '#22d3ee'], node: 'rack', a: '#1e293b', b: '#0f172a', c: '#334155' },
  lava: { bg: '#1a0b07', bgDeep: '#0b0504', text: '#ffedd5', sub: '#fdba74', mono: false, link: ['#fb923c', '#facc15'], node: 'reactor', a: '#fdba74', b: '#ea580c', c: '#3b0d04' },
  frozen: { bg: '#0b1c33', bgDeep: '#050d1c', text: '#e0f2fe', sub: '#93c5fd', mono: false, link: ['#a5f3fc', '#e0f2fe'], node: 'crystal', a: '#e0f2fe', b: '#38bdf8', c: '#0c2a52' },
  magic: { bg: '#0a0624', bgDeep: '#04010f', text: '#f5f0ff', sub: '#c4b5fd', mono: false, link: ['#c4b5fd', '#fcd34d'], node: 'crystal', a: '#ddd6fe', b: '#7c3aed', c: '#1e1048' },
  poison: { bg: '#07140c', bgDeep: '#030a06', text: '#ecfccb', sub: '#a3e635', mono: false, link: ['#a3e635', '#2dd4bf'], node: 'cell', a: '#d9f99d', b: '#65a30d', c: '#052e16' },
  forest: { bg: '#0b2314', bgDeep: '#04110a', text: '#ecfdf5', sub: '#86efac', mono: false, link: ['#86efac', '#5eead4'], node: 'cell', a: '#bbf7d0', b: '#16a34a', c: '#052e16' },
  sea: { bg: '#05355a', bgDeep: '#021a30', text: '#eaffff', sub: '#9fe4ff', mono: false, link: ['#38e1ff', '#e0ffff'], node: 'cell', a: '#bff3ff', b: '#0ea5c8', c: '#06304a' },
  desert: { bg: '#3a2a12', bgDeep: '#1d1408', text: '#fef3c7', sub: '#fcd34d', mono: false, link: ['#fcd34d', '#fb923c'], node: 'reactor', a: '#fde68a', b: '#d97706', c: '#451a03' },
}

function Flow({ id, d, rate, level, look, reduce }: { id: string; d: string; rate: number; level: TopoLevel; look: Look; reduce: boolean }) {
  const live = level === 'ok' && rate >= 0.5 && !reduce
  const f = Math.max(0, Math.min(1, Math.log10(rate + 1) / 4))          // log scale of the REAL msg/s
  const speed = 3 - 2.4 * f
  const n = live ? Math.min(10, 2 + Math.round(8 * f)) : 0               // decorative packets are capped; counters elsewhere stay exact
  const col = level === 'down' ? '#f87171' : level === 'warn' ? '#fbbf24' : level === 'ok' ? look.link[0] : '#64748b'
  return (
    <g fill="none" strokeLinecap="round">
      <path d={d} stroke={col} strokeWidth={9} opacity={live ? 0.18 : 0.08} />
      <path d={d} stroke={col} strokeWidth={2.2} opacity={level === 'idle' ? 0.35 : 0.85} strokeDasharray={level === 'down' ? '3 9' : level === 'ok' ? undefined : '8 8'} />
      {live && <path d={d} stroke={look.link[1]} strokeWidth={2} strokeDasharray="6 26" opacity={0.9}>
        <animate attributeName="stroke-dashoffset" from="0" to="-32" dur={`${speed}s`} repeatCount="indefinite" />
      </path>}
      {Array.from({ length: n }, (_, i) => (
        <circle key={i} r={look.node === 'rack' ? 2.6 : 3} fill="#fff" opacity=".95" style={{ filter: `drop-shadow(0 0 4px ${col})` }}>
          <animateMotion dur={`${speed}s`} begin={`${-(i / n) * speed}s`} repeatCount="indefinite" path={d} />
        </circle>
      ))}
      <title>{id}</title>
    </g>
  )
}

function Node({ id, cx, cy, r, level, look, label, sub1, sub2, reduce, hubNode }: {
  id: string; cx: number; cy: number; r: number; level: TopoLevel; look: Look; label: string; sub1: string; sub2: string; reduce: boolean; hubNode?: boolean
}) {
  const up = level === 'ok' || level === 'warn'
  const spin = up && !reduce
  const glow = level === 'ok' ? look.link[0] : level === 'warn' ? '#fbbf24' : level === 'down' ? '#f87171' : '#64748b'
  const font = look.mono ? 'ui-monospace, SFMono-Regular, Menlo, Consolas, monospace' : 'inherit'
  let body: React.ReactNode
  if (look.node === 'rack') {
    const w = r * 1.7, h = r * 2.0, x = cx - w / 2, y = cy - h / 2
    body = (
      <g>
        <rect x={x} y={y} width={w} height={h} rx={5} fill={look.b} stroke={look.c} strokeWidth={2} />
        {Array.from({ length: hubNode ? 6 : 4 }, (_, i) => {
          const rh = (h - 18) / (hubNode ? 6 : 4)
          const yy = y + 9 + i * rh
          return (
            <g key={i}>
              <rect x={x + 7} y={yy} width={w - 14} height={rh - 5} rx={2} fill={look.a} stroke={look.c} />
              <circle cx={x + 15} cy={yy + (rh - 5) / 2} r={2.4} fill={up ? (i % 2 ? '#4ade80' : glow) : '#475569'}>
                {spin && <animate attributeName="opacity" values="1;.35;1" dur={`${1.4 + rnd(i + r) * 1.6}s`} repeatCount="indefinite" />}
              </circle>
              <rect x={x + 26} y={yy + (rh - 5) / 2 - 1.5} width={(w - 46) * (0.35 + rnd(i + 3) * 0.55)} height={3} rx={1.5} fill="#475569" />
            </g>
          )
        })}
      </g>
    )
  } else if (look.node === 'reactor') {
    body = (
      <g>
        <circle cx={cx} cy={cy} r={r * 1.18} fill="none" stroke="#3f3f46" strokeWidth={r * 0.26} />
        <circle cx={cx} cy={cy} r={r * 1.18} fill="none" stroke="#18181b" strokeWidth={r * 0.26} strokeDasharray={`${r * 0.5} ${r * 0.5}`}>
          {spin && <animateTransform attributeName="transform" type="rotate" from={`0 ${cx} ${cy}`} to={`360 ${cx} ${cy}`} dur={hubNode ? '40s' : '60s'} repeatCount="indefinite" />}
        </circle>
        <circle cx={cx} cy={cy} r={r} fill={`url(#${id}-g)`} />
        <ellipse cx={cx - r * 0.25} cy={cy - r * 0.3} rx={r * 0.45} ry={r * 0.18} fill="#fff7ed" opacity=".35" />
      </g>
    )
  } else if (look.node === 'crystal') {
    const pts = (k: number) => Array.from({ length: 6 }, (_, i) => `${cx + Math.cos((i * Math.PI) / 3 + Math.PI / 6) * r * k},${cy + Math.sin((i * Math.PI) / 3 + Math.PI / 6) * r * k}`).join(' ')
    body = (
      <g>
        <polygon points={pts(1.12)} fill="none" stroke={look.a} strokeOpacity=".35" strokeWidth={1.5} />
        <polygon points={pts(1)} fill={`url(#${id}-g)`} stroke={look.a} strokeWidth={1.6} />
        {Array.from({ length: 6 }, (_, i) => <line key={i} x1={cx} y1={cy} x2={cx + Math.cos((i * Math.PI) / 3 + Math.PI / 6) * r} y2={cy + Math.sin((i * Math.PI) / 3 + Math.PI / 6) * r} stroke={look.a} strokeOpacity=".4" />)}
        <polygon points={pts(0.45)} fill={look.a} opacity=".3" />
      </g>
    )
  } else {
    body = (
      <g>
        <circle cx={cx} cy={cy} r={r * 1.14} fill="none" stroke={look.b} strokeOpacity=".4" strokeWidth={2}>
          {spin && <animate attributeName="r" values={`${r * 1.1};${r * 1.2};${r * 1.1}`} dur="3.6s" repeatCount="indefinite" />}
        </circle>
        <circle cx={cx} cy={cy} r={r} fill={`url(#${id}-g)`} stroke={look.a} strokeOpacity=".7" strokeWidth={1.5} />
        {[[-.35, -.2, .28], [.3, .25, .2], [.1, -.4, .14]].map(([dx, dy, k], i) => <circle key={i} cx={cx + dx * r} cy={cy + dy * r} r={r * k} fill={look.a} opacity=".35" />)}
        <circle cx={cx} cy={cy} r={r * 0.22} fill={look.a} opacity=".85" />
      </g>
    )
  }
  return (
    <g>
      <defs>
        <radialGradient id={`${id}-g`} cx="35%" cy="30%" r="85%"><stop offset="0" stopColor={look.a} /><stop offset=".5" stopColor={look.b} /><stop offset="1" stopColor={look.c} /></radialGradient>
        <radialGradient id={`${id}-h`} cx="50%" cy="50%" r="50%"><stop offset=".55" stopColor={glow} stopOpacity=".0" /><stop offset=".8" stopColor={glow} stopOpacity=".35" /><stop offset="1" stopColor={glow} stopOpacity="0" /></radialGradient>
      </defs>
      <circle cx={cx} cy={cy} r={r * 1.7} fill={`url(#${id}-h)`} />
      {body}
      {level === 'down' && <circle cx={cx} cy={cy} r={r * 1.3} fill="none" stroke="#f87171" strokeWidth={2} strokeDasharray="5 5" />}
      {/* status badge: a symbol, so state never rests on colour alone */}
      <g transform={`translate(${cx + r * 0.95} ${cy - r * 0.95})`}>
        <circle r={9} fill={BADGE[level]} stroke="#fff" strokeWidth={1.5} />
        <text textAnchor="middle" y={4} fontSize="12" fontWeight="800" fill="#fff">{GLYPH[level]}</text>
      </g>
      <g textAnchor="middle" fontFamily={font}>
        <text x={cx} y={cy + r * 1.38 + 16} fontSize="14" fontWeight="800" fill={look.text} letterSpacing={hubNode ? 2 : 0.5}>{label}</text>
        <text x={cx} y={cy + r * 1.38 + 32} fontSize="11" fill={look.sub}>{sub1}</text>
        <text x={cx} y={cy + r * 1.38 + 47} fontSize="11" fontWeight="700" fill={up ? look.sub : '#94a3b8'}>{`${GLYPH[level]} ${WORD[level]}`}{sub2}</text>
      </g>
    </g>
  )
}

function Backdrop({ kind, look, reduce }: { kind: Exclude<VisualId, 'cosmos'>; look: Look; reduce: boolean }) {
  const parts = useMemo(() => Array.from({ length: 18 }, (_, i) => ({ x: rnd(i) * 760, y: rnd(i + 30) * 350, r: 0.8 + rnd(i + 60) * 1.8, t: 6 + rnd(i + 90) * 8, d: rnd(i + 120) * 6 })), [])
  return (
    <g aria-hidden>
      <defs>
        <radialGradient id={`bg-${kind}`} cx="50%" cy="45%" r="75%"><stop offset="0" stopColor={look.bg} /><stop offset="1" stopColor={look.bgDeep} /></radialGradient>
        <pattern id="grid-sys" width="24" height="24" patternUnits="userSpaceOnUse"><path d="M24 0H0V24" fill="none" stroke="#1e293b" strokeWidth="1" /></pattern>
      </defs>
      <rect width="760" height="350" fill={`url(#bg-${kind})`} />
      {kind === 'systems' && <rect width="760" height="350" fill="url(#grid-sys)" opacity=".7" />}
      {kind === 'lava' && <>
        <ellipse cx="380" cy="360" rx="420" ry="70" fill="#ea580c" opacity=".22" />
        <ellipse cx="380" cy="360" rx="260" ry="40" fill="#facc15" opacity=".16" />
        {!reduce && parts.slice(0, 14).map((p, i) => (
          <circle key={i} cx={p.x} cy={330} r={p.r} fill={i % 3 ? '#fb923c' : '#fde047'} opacity=".0">
            <animate attributeName="cy" from="340" to="40" dur={`${p.t}s`} begin={`${-p.d}s`} repeatCount="indefinite" />
            <animate attributeName="opacity" values="0;.8;0" dur={`${p.t}s`} begin={`${-p.d}s`} repeatCount="indefinite" />
          </circle>
        ))}
      </>}
      {kind === 'magic' && parts.slice(0, 16).map((p, i) => (
        <circle key={i} cx={p.x} cy={p.y} r={p.r * 1.6} fill={i % 2 ? '#fcd34d' : '#c4b5fd'} opacity=".7">
          {!reduce && <animate attributeName="opacity" values=".15;.9;.15" dur={`${p.t / 2}s`} begin={`${-p.d}s`} repeatCount="indefinite" />}
        </circle>
      ))}
      {kind === 'sea' && parts.slice(0, 16).map((p, i) => (
        <circle key={i} cx={p.x} cy={p.y} r={p.r * 1.6} fill="none" stroke="#bff3ff" strokeOpacity=".5">
          {!reduce && <animate attributeName="cy" from={360} to={-10} dur={`${p.t}s`} begin={`${-p.d}s`} repeatCount="indefinite" />}
        </circle>
      ))}
      {kind === 'forest' && <>
        <path d="M0 350 Q 120 230 240 350Z M500 350 Q 640 220 760 350Z" fill="#0f3d20" opacity=".8" />
        {parts.slice(0, 14).map((p, i) => <line key={i} x1={p.x} y1={p.y} x2={p.x - 6} y2={p.y + 22} stroke="#bae6fd" strokeOpacity=".5">
          {!reduce && <animate attributeName="y1" from={-20} to={350} dur={`${1 + p.t / 10}s`} begin={`${-p.d}s`} repeatCount="indefinite" />}
        </line>)}
      </>}
      {kind === 'desert' && <>
        <circle cx="130" cy="70" r="30" fill="#fde68a" opacity=".85" />
        <path d="M0 350 Q 160 270 330 350Z M300 350 Q 520 250 760 350Z" fill="#b45309" opacity=".55" />
        <path d="M560 300 L610 230 L660 300Z" fill="#d6a85b" opacity=".8" />
      </>}
      {kind === 'frozen' && <>
        <path d="M0 350 L90 270 L170 330 L280 250 L380 335 L500 260 L610 330 L700 265 L760 320 V350Z" fill="#0f2a4d" opacity=".7" />
        <path d="M0 350 L120 300 L220 345 L340 295 L440 350Z" fill="#17375f" opacity=".6" />
        {parts.slice(0, 14).map((p, i) => (
          <circle key={i} cx={p.x} cy={p.y} r={p.r} fill="#e0f2fe" opacity=".7">
            {!reduce && <animate attributeName="cy" from={-10} to={360} dur={`${p.t + 6}s`} begin={`${-p.d}s`} repeatCount="indefinite" />}
          </circle>
        ))}
      </>}
      {kind === 'poison' && <>
        <ellipse cx="140" cy="300" rx="200" ry="70" fill="#4d7c0f" opacity=".2" />
        <ellipse cx="640" cy="60" rx="200" ry="70" fill="#0f766e" opacity=".22" />
        {parts.slice(0, 12).map((p, i) => (
          <circle key={i} cx={p.x} cy={p.y} r={p.r * 2.2} fill="none" stroke="#a3e635" strokeOpacity=".35">
            {!reduce && <animate attributeName="cy" from={p.y} to={p.y - 60} dur={`${p.t}s`} begin={`${-p.d}s`} repeatCount="indefinite" />}
          </circle>
        ))}
      </>}
    </g>
  )
}

function Themed({ kind, hub, sender, receiver, hubName, sendRate, recvRate, senderPort, receiverPort }: Props & { kind: Exclude<VisualId, 'cosmos'> }) {
  const reduce = useThemeStore((s) => s.reduceMotion)
  const look = LOOK[kind]
  const sendOk: TopoLevel = sender === 'ok' && hub === 'ok' ? 'ok' : sender === 'down' || hub === 'down' ? 'down' : sender === 'warn' ? 'warn' : 'idle'
  const recvOk: TopoLevel = receiver === 'ok' && hub === 'ok' ? 'ok' : receiver === 'down' || hub === 'down' ? 'down' : receiver === 'warn' ? 'warn' : 'idle'
  const label = `Hub link topology. Hub ${hub}, sender ${sender}, receiver ${receiver}. Sending ${Math.round(sendRate)} messages per second, receiving ${Math.round(recvRate)}.`
  const m = (n: number) => `${Math.round(n).toLocaleString()} msg/s`
  const font = look.mono ? 'ui-monospace, SFMono-Regular, Menlo, Consolas, monospace' : 'inherit'
  return (
    <div className="relative w-full" style={{ height: 'clamp(340px, 42vw, 540px)', background: look.bgDeep }}>
      <svg viewBox="0 0 760 350" preserveAspectRatio="xMidYMid meet" className="absolute inset-0 h-full w-full" role="img" aria-label={label}>
        <Backdrop kind={kind} look={look} reduce={reduce} />
        <Flow id={`Sender to hub: ${m(sendRate)}`} d="M150 150 C 220 110, 260 190, 318 150" rate={sendRate} level={sendOk} look={look} reduce={reduce} />
        <Flow id={`Hub to receiver: ${m(recvRate)}`} d="M442 150 C 500 190, 540 110, 610 150" rate={recvRate} level={recvOk} look={look} reduce={reduce} />
        <Node id={`${kind}-s`} cx={88} cy={150} r={44} level={sender} look={look} label="Sender" sub1="order session" sub2={senderPort ? ` · port ${senderPort}` : ''} reduce={reduce} />
        <Node id={`${kind}-h`} cx={380} cy={150} r={62} level={hub} look={look} label="HUB" sub1={hubName ?? 'no active hub'} sub2="" reduce={reduce} hubNode />
        <Node id={`${kind}-r`} cx={672} cy={150} r={44} level={receiver} look={look} label="Receiver" sub1="response session" sub2={receiverPort ? ` · port ${receiverPort}` : ''} reduce={reduce} />
        <g textAnchor="middle" fontSize="16" fontWeight="700" fill={look.text} fontFamily={font}>
          {sendOk === 'ok' && sendRate >= 0.5 && <text x="234" y="112">{m(sendRate)}</text>}
          {recvOk === 'ok' && recvRate >= 0.5 && <text x="526" y="112">{m(recvRate)}</text>}
        </g>
      </svg>
    </div>
  )
}

/** The selected look (chosen in Personalise: Settings > Personalise > Dashboard hub link). */
export function HubLinkVisual(props: Props) {
  const id = useCommittedLook()
  const tier = useTier(), gl = tier !== 'flat'                // can this computer run the 3D scenes? (a real GPU, or the person chose a quality; Personalise > Dashboard)
  const H = 'clamp(340px, 42vw, 540px)'
  const HS = 'clamp(360px, calc(100vh - 290px), 680px)'
  return (
    <div className="overflow-hidden rounded-xl border border-border">
      {id === 'cosmos'
        ? !gl ? <HubTopology {...props} ws={props.ws ?? 'idle'} /> : <Deferred fallback={<ScenePoster look="cosmos" height={HS} />}><Suspense fallback={<ScenePoster look="cosmos" height={HS} />}><HubCosmos3D ws={props.ws ?? 'idle'} {...props} /></Suspense></Deferred>
        : isArtId(id) ? (gl ? <Deferred fallback={<HubArt world={id} {...props} />}><Suspense fallback={<HubArt world={id} {...props} />}><HubWorld3D world={id} {...props} fallback={<HubArt world={id} {...props} />} /></Suspense></Deferred> : <HubArt world={id} {...props} />)
        : !gl ? (id === 'systems' ? <HubSystems2D {...props} /> : <Themed kind={id} {...props} />)
        : id === 'systems' ? <Deferred fallback={<ScenePoster look="systems" height={HS} />}><Suspense fallback={<ScenePoster look="systems" height={HS} />}><HubSystems3D {...props} fallback={<ScenePoster look="systems" />} /></Suspense></Deferred> : null}
    </div>
  )
}
