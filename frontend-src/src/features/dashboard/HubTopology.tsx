import { useMemo } from 'react'
import { useThemeStore } from '@/store/theme'
import { Hud, TopChip } from './sceneHud'
import { SkyCanvas } from './SkyCanvas'

export type TopoLevel = 'ok' | 'warn' | 'down' | 'idle'

const tone = (l: TopoLevel) =>
  l === 'ok' ? 'rgb(var(--st-accepted))' : l === 'warn' ? '#f59e0b' : l === 'down' ? 'rgb(var(--st-rejected))' : 'rgb(var(--st-pending))'
const streamColours = (l: TopoLevel): [string, string] =>
  l === 'ok' ? ['#22d3ee', '#a78bfa'] : l === 'warn' ? ['#fbbf24', '#f97316'] : l === 'down' ? ['#fb7185', '#be123c'] : ['#94a3b8', '#64748b']

/** Deterministic pseudo-random in [0,1): the starfield and particle offsets never change between renders. */
const rnd = (i: number) => { const x = Math.sin(i * 127.1 + 311.7) * 43758.5453; return x - Math.floor(x) }

interface Palette { a: string; b: string; c: string }   // light side, body, shadow side
const PAL = {
  sender: { a: '#a5f3fc', b: '#0ea5e9', c: '#0c2a5e' } as Palette,
  receiver: { a: '#fed7aa', b: '#f97316', c: '#5b1a3a' } as Palette,
  hub: { a: '#f5d0fe', b: '#8b5cf6', c: '#1e1048' } as Palette,
}

/** A lit sphere: radial body gradient, soft terminator shadow, drifting cloud bands clipped to the disc, a status-coloured
 *  atmosphere, and an optional tilted ring drawn behind and in front of the disc. */
function Planet({ id, cx, cy, r, pal, level, reduce, ring, bands = 3, spinSec = 30, children }: {
  id: string; cx: number; cy: number; r: number; pal: Palette; level: TopoLevel; reduce: boolean; ring?: boolean; bands?: number; spinSec?: number; children?: React.ReactNode
}) {
  const spin = (level === 'ok' || level === 'warn') && !reduce      // turns about its own axis only while its connection is up; otherwise a frozen frame
  const P = r * 4
  const feats = useMemo(() => Array.from({ length: 9 }, (_, i) => ({ x: cx - 2 * r + rnd(i * 3 + r) * P, y: cy - r * 0.8 + rnd(i * 5 + 2 + r) * r * 1.6, rx: r * (0.14 + rnd(i + 40 + r) * 0.26), ry: r * (0.05 + rnd(i + 70 + r) * 0.12), dark: rnd(i + 90 + r) > 0.45 })), [cx, cy, r, P])
  const atmo = tone(level)
  const rx = r * 1.75, ry = r * 0.46
  return (
    <g>
      <defs>
        <radialGradient id={`${id}-body`} cx="34%" cy="30%" r="85%">
          <stop offset="0" stopColor={pal.a} /><stop offset=".42" stopColor={pal.b} /><stop offset="1" stopColor={pal.c} />
        </radialGradient>
        <radialGradient id={`${id}-shade`} cx="30%" cy="28%" r="90%">
          <stop offset=".45" stopColor="#000" stopOpacity="0" /><stop offset="1" stopColor="#000" stopOpacity=".62" />
        </radialGradient>
        <radialGradient id={`${id}-atmo`} cx="50%" cy="50%" r="50%">
          <stop offset=".72" stopColor={atmo} stopOpacity="0" /><stop offset=".86" stopColor={atmo} stopOpacity=".55" /><stop offset="1" stopColor={atmo} stopOpacity="0" />
        </radialGradient>
        <clipPath id={`${id}-clip`}><circle cx={cx} cy={cy} r={r} /></clipPath>
        <linearGradient id={`${id}-ring`} x1="0" x2="1"><stop offset="0" stopColor={pal.a} stopOpacity=".1" /><stop offset=".5" stopColor={pal.a} stopOpacity=".85" /><stop offset="1" stopColor={pal.a} stopOpacity=".1" /></linearGradient>
      </defs>
      <circle cx={cx} cy={cy} r={r * 1.55} fill={`url(#${id}-atmo)`} className={spin ? 'hub-core' : ''} />
      {ring && <ellipse cx={cx} cy={cy} rx={rx} ry={ry} fill="none" stroke={`url(#${id}-ring)`} strokeWidth={r * 0.16} transform={`rotate(-14 ${cx} ${cy})`} />}
      <circle cx={cx} cy={cy} r={r} fill={`url(#${id}-body)`} />
      <g clipPath={`url(#${id}-clip)`}>
        {Array.from({ length: bands }, (_, i) => {
          const y = cy - r * 0.55 + (i * r * 1.1) / bands + rnd(i + r) * r * 0.12
          return <rect key={i} x={cx - r * 2} y={y} width={r * 4} height={r * (0.11 + rnd(i + 3) * 0.1)} fill={i % 2 ? '#fff' : pal.c} rx={r * 0.06} opacity=".26" />
        })}
        <g>
          {spin && <animateTransform attributeName="transform" type="translate" from="0 0" to={`${-P} 0`} dur={`${spinSec}s`} repeatCount="indefinite" />}
          {[0, P].map((dx) => (
            <g key={dx} transform={`translate(${dx} 0)`}>
              {feats.map((f, i) => <ellipse key={i} cx={f.x} cy={f.y} rx={f.rx} ry={f.ry} fill={f.dark ? pal.c : pal.a} opacity={f.dark ? 0.34 : 0.3} />)}
            </g>
          ))}
        </g>
        {children}
        <circle cx={cx} cy={cy} r={r} fill={`url(#${id}-shade)`} />
      </g>
      <circle cx={cx} cy={cy} r={r} fill="none" stroke={atmo} strokeOpacity=".75" strokeWidth="1.6" />
      {ring && (
        <path d={`M ${cx - rx} ${cy} A ${rx} ${ry} 0 0 0 ${cx + rx} ${cy}`} fill="none" stroke={`url(#${id}-ring)`} strokeWidth={r * 0.16} transform={`rotate(-14 ${cx} ${cy})`} />
      )}
    </g>
  )
}

/** A river of data between two points: a banked, glowing ribbon with layered currents moving along it and droplets
 *  whose number and speed follow the real message rate. Idle or broken links keep a still, dim channel. */
function River({ id, d, rate, level, reduce, width = 22 }: { id: string; d: string; rate: number; level: TopoLevel; reduce: boolean; width?: number }) {
  const [c1, c2] = streamColours(level)
  const live = level === 'ok' && rate >= 0.5 && !reduce
  // Everything is on a log scale of the real msg/s so 10/s and 5 000/s are both clearly different: volume (bank width, droplets,
  // brightness) and speed (seconds for a drop to cross, 3.2 s trickle -> 0.45 s torrent) all follow the measured rate.
  const f = Math.max(0, Math.min(1, Math.log10(rate + 1) / 4))
  const speed = 3.2 - 2.75 * f
  const drops = live ? Math.min(18, 2 + Math.round(16 * f)) : 0
  width = width * (0.55 + 0.75 * f)
  const drift = useMemo(() => Array.from({ length: 18 }, (_, i) => ({ dy: (rnd(i + 9) - 0.5) * width * 0.7, r: 1.4 + rnd(i + 21) * 2.6, delay: rnd(i + 5) })), [width])
  return (
    <g fill="none" strokeLinecap="round">
      <defs>
        <linearGradient id={`${id}-g`} gradientUnits="userSpaceOnUse" x1="0" y1="0" x2="760" y2="0">
          <stop offset="0" stopColor={c1} /><stop offset="1" stopColor={c2} />
        </linearGradient>
        <filter id={`${id}-glow`} x="-20%" y="-60%" width="140%" height="220%"><feGaussianBlur stdDeviation="5" /></filter>
      </defs>
      {/* banks and soft glow */}
      <path d={d} stroke={`url(#${id}-g)`} strokeWidth={width + 12} opacity={live ? 0.28 : 0.1} filter={`url(#${id}-glow)`} />
      <path d={d} stroke={`url(#${id}-g)`} strokeWidth={width} opacity={live ? 0.34 : 0.16} />
      <path d={d} style={{ stroke: 'rgb(var(--surface))' }} strokeWidth={width - 8} opacity=".35" />
      {/* currents: three strands at different widths and speeds */}
      {[{ w: width * 0.62, dash: '34 22', t: 1.1, o: 0.8 }, { w: width * 0.34, dash: '12 30', t: 0.8, o: 0.9 }, { w: 2.5, dash: '3 18', t: 0.55, o: 1 }].map((s, i) => (
        <path key={i} d={d} stroke={`url(#${id}-g)`} strokeWidth={s.w} strokeDasharray={s.dash} opacity={live ? s.o * 0.75 : 0.18}>
          {live && <animate attributeName="stroke-dashoffset" from="0" to={-(parseInt(s.dash) + parseInt(s.dash.split(' ')[1]))} dur={`${speed * 1.4 * s.t}s`} repeatCount="indefinite" />}
        </path>
      ))}
      {/* droplets riding the current */}
      {drift.slice(0, drops).map((p, i) => (
        <g key={i} transform={`translate(0 ${p.dy})`}>
          <circle r={p.r} fill="#fff" opacity=".95" style={{ filter: `drop-shadow(0 0 5px ${c1})` }}>
            <animateMotion dur={`${speed * (0.85 + p.delay * 0.5)}s`} begin={`${-p.delay * speed}s`} repeatCount="indefinite" path={d} />
          </circle>
        </g>
      ))}
    </g>
  )
}

interface Props { hub: TopoLevel; sender: TopoLevel; receiver: TopoLevel; ws: TopoLevel; hubName: string | null; sendRate: number; recvRate: number; senderPort?: number | null; receiverPort?: number | null }

/** Sender -> Hub -> Receiver as three planets joined by rivers of data. */
export function HubTopology({ hub, sender, receiver, ws, hubName, sendRate, recvRate, senderPort, receiverPort }: Props) {
  const reduce = useThemeStore((s) => s.reduceMotion)
  const label = `Hub link topology. Hub ${hub}, sender ${sender}, receiver ${receiver}. Sending ${Math.round(sendRate)} messages per second, receiving ${Math.round(recvRate)}.`
  const sendOk = sender === 'ok' && hub === 'ok' ? 'ok' : sender === 'down' || hub === 'down' ? 'down' : sender === 'warn' ? 'warn' : 'idle'
  const recvOk = receiver === 'ok' && hub === 'ok' ? 'ok' : receiver === 'down' || hub === 'down' ? 'down' : receiver === 'warn' ? 'warn' : 'idle'
  return (
    <div className="flex flex-col overflow-hidden rounded-xl" style={{ background: '#05051a', minHeight: 'clamp(360px, calc(100vh - 290px), 680px)' }}>
    <div className="relative min-h-[240px] flex-1 overflow-hidden">
      <svg viewBox="0 0 760 350" preserveAspectRatio="xMidYMid slice" className="absolute inset-0 h-full w-full" aria-hidden="true">
        <defs>
          <radialGradient id="topo-sky" cx="50%" cy="45%" r="75%"><stop offset="0" stopColor="#1b1450" /><stop offset=".6" stopColor="#0b0a2a" /><stop offset="1" stopColor="#05051a" /></radialGradient>
          <radialGradient id="topo-neb1" cx="20%" cy="25%" r="40%"><stop offset="0" stopColor="#7c3aed" stopOpacity=".38" /><stop offset="1" stopColor="#7c3aed" stopOpacity="0" /></radialGradient>
          <radialGradient id="topo-neb2" cx="85%" cy="80%" r="40%"><stop offset="0" stopColor="#ec4899" stopOpacity=".3" /><stop offset="1" stopColor="#ec4899" stopOpacity="0" /></radialGradient>
          <radialGradient id="topo-neb3" cx="70%" cy="15%" r="30%"><stop offset="0" stopColor="#06b6d4" stopOpacity=".28" /><stop offset="1" stopColor="#06b6d4" stopOpacity="0" /></radialGradient>
        </defs>
        <rect width="760" height="350" fill="url(#topo-sky)" />
        {[['topo-neb1', '18 6; -10 -5; 18 6', 80], ['topo-neb2', '-14 -4; 12 6; -14 -4', 100], ['topo-neb3', '6 8; -12 -3; 6 8', 120]].map(([nid, vals, dur]) => (
          <rect key={nid as string} x="-40" y="-30" width="840" height="410" fill={`url(#${nid})`}>
            {!reduce && <animateTransform attributeName="transform" type="translate" values={vals as string} dur={`${dur}s`} repeatCount="indefinite" calcMode="spline" keyTimes="0;.5;1" keySplines=".45 0 .55 1;.45 0 .55 1" />}
          </rect>
        ))}
      </svg>
      <SkyCanvas reduce={reduce} />
      <svg viewBox="0 0 760 350" className="absolute inset-0 h-full w-full" role="img" aria-label={label}>
      <River id="rv-send" d="M118 170 C 190 110, 240 235, 322 170" rate={sendRate} level={sendOk} reduce={reduce} />
      <River id="rv-recv" d="M438 170 C 520 235, 570 110, 642 170" rate={recvRate} level={recvOk} reduce={reduce} />

      <Planet id="p-send" cx={88} cy={170} r={38} pal={PAL.sender} level={sender} reduce={reduce} bands={4} spinSec={24}>
        <circle cx={76} cy={160} r={6} fill="#000" opacity=".12" /><circle cx={100} cy={182} r={4} fill="#000" opacity=".1" />
      </Planet>
      <Planet id="p-hub" cx={380} cy={170} r={58} pal={PAL.hub} level={hub} reduce={reduce} ring bands={5} spinSec={40} />
      <Planet id="p-recv" cx={672} cy={170} r={38} pal={PAL.receiver} level={receiver} reduce={reduce} bands={3} spinSec={30}>
        <ellipse cx={660} cy={158} rx={9} ry={5} fill="#7c2d12" opacity=".35" />
      </Planet>

      {/* a small moon circling the hub */}
      {!reduce && hub === 'ok' && (
        <g>
          <circle r="5.5" fill="#e9d5ff" style={{ filter: 'drop-shadow(0 0 5px #c4b5fd)' }}>
            <animateMotion dur="14s" repeatCount="indefinite" path="M380 96 A96 30 0 1 1 379.9 96" />
          </circle>
        </g>
      )}

      <text x="380" y="176" textAnchor="middle" fill="#fff" fontSize="16" fontWeight="800" letterSpacing="3" style={{ textShadow: '0 1px 4px rgba(0,0,0,.6)' }}>HUB</text>
      <g textAnchor="middle" fontSize="13" fontWeight="700" fill="#f1f5ff">
        <text x="88" y="226">Sender</text><text x="672" y="226">Receiver</text>
      </g>
      <g textAnchor="middle" fontSize="11" fill="#b9c3ea">
        <text x="88" y="242">order session</text><text x="672" y="242">response session</text>
        <text x="88" y="257" fill={sender === 'ok' || sender === 'warn' ? '#86efac' : '#94a3b8'}>{sender === 'ok' || sender === 'warn' ? '● connected' : '○ offline'}{senderPort ? ` · port ${senderPort}` : ''}</text>
        <text x="672" y="257" fill={receiver === 'ok' || receiver === 'warn' ? '#86efac' : '#94a3b8'}>{receiver === 'ok' || receiver === 'warn' ? '● connected' : '○ offline'}{receiverPort ? ` · port ${receiverPort}` : ''}</text>
        <text x="380" y="247">{hubName ?? 'no active hub'}</text>
        <text x="380" y="262" fill={hub === 'ok' || hub === 'warn' ? '#86efac' : '#94a3b8'}>{hub === 'ok' || hub === 'warn' ? '● connected' : '○ offline'}</text>
      </g>
      <g textAnchor="middle" fontSize="16" fontWeight="700" fill="#e0f2fe">
        {sendOk === 'ok' && sendRate >= 0.5 && <text x="220" y="140">{Math.round(sendRate).toLocaleString()} msg/s</text>}
        {recvOk === 'ok' && recvRate >= 0.5 && <text x="540" y="140">{Math.round(recvRate).toLocaleString()} msg/s</text>}
      </g>
      </svg>
      <TopChip props={{ hub, sender, receiver, sendRate, recvRate }} light={false} />
    </div>
    <Hud docked props={{ hub, sender, receiver, sendRate, recvRate }} light={false} />
    </div>
  )
}
