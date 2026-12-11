import { useMemo } from 'react'
import { useThemeStore } from '@/store/theme'
import type { TopoLevel } from './HubTopology'
import { useLowPower } from '@/lib/useLowPower'

// The flat (no-GPU) "Computer systems" scene. Same layout as the 3D one: the user's PC on the left with its Sender / Receiver
// sessions, the hub server rack on the right, an orange stream out and a blue stream back, and four small panels underneath.
// Everything moves (drifting grid, circuit traces, packets, halo rings, blinking LEDs) except with "reduce motion". On a low-power
// computer (no graphics acceleration, or Flat effects) only the packets and status lights move; the scenery holds still.

interface P { hub: TopoLevel; sender: TopoLevel; receiver: TopoLevel; hubName: string | null; sendRate: number; recvRate: number; senderPort?: number | null; receiverPort?: number | null }

const rnd = (i: number) => { const x = Math.sin(i * 127.1 + 311.7) * 43758.5453; return x - Math.floor(x) }
const COL: Record<TopoLevel, string> = { ok: '#34d399', warn: '#fbbf24', down: '#f87171', idle: '#64748b' }
const WORD: Record<TopoLevel, string> = { ok: 'Online', warn: 'Connecting', down: 'Down', idle: 'Offline' }
const FONT = 'ui-monospace, SFMono-Regular, Menlo, Consolas, monospace'
const fmt = (n: number) => (n >= 100 ? Math.round(n).toLocaleString() : n.toFixed(1))

function Packets({ d, color, rate, up, reduce }: { d: string; color: string; rate: number; up: boolean; reduce: boolean }) {
  const f = Math.max(0, Math.min(1, Math.log10(rate + 1) / 4))
  const live = up && !reduce
  const n = live ? Math.min(9, 3 + Math.round(6 * f)) : 0
  const speed = up ? 3.2 - 2.4 * f : 4
  return (
    <g fill="none" strokeLinecap="round">
      <path d={d} stroke={color} strokeWidth={12} opacity={up ? 0.14 : 0.05} />
      <path d={d} stroke={color} strokeWidth={2.4} opacity={up ? 0.9 : 0.3} strokeDasharray={up ? undefined : '6 8'} />
      {live && <path d={d} stroke="#fff" strokeWidth={2} strokeDasharray="4 30" opacity={0.85}><animate attributeName="stroke-dashoffset" from="0" to="-34" dur={`${speed}s`} repeatCount="indefinite" /></path>}
      {Array.from({ length: n }, (_, i) => (
        <circle key={i} r={3.4} fill="#fff" style={{ filter: `drop-shadow(0 0 5px ${color})` }}>
          <animateMotion dur={`${speed}s`} begin={`${-(i / n) * speed}s`} repeatCount="indefinite" path={d} />
        </circle>
      ))}
    </g>
  )
}

function Ring({ cx, cy, r, pct, color, label, reduce }: { cx: number; cy: number; r: number; pct: number; color: string; label: string; reduce: boolean }) {
  const c = 2 * Math.PI * r
  return (
    <g>
      <circle cx={cx} cy={cy} r={r} fill="none" stroke="#1e293b" strokeWidth={5} />
      <circle cx={cx} cy={cy} r={r} fill="none" stroke={color} strokeWidth={5} strokeLinecap="round" strokeDasharray={`${(c * Math.max(0, Math.min(100, pct))) / 100} ${c}`} transform={`rotate(-90 ${cx} ${cy})`} style={{ filter: `drop-shadow(0 0 4px ${color})`, transition: reduce ? undefined : 'stroke-dasharray .8s' }} />
      <text x={cx} y={cy + 4} textAnchor="middle" fontSize="11" fontWeight="800" fill="#e2e8f0" fontFamily={FONT}>{Math.round(pct)}%</text>
      <text x={cx} y={cy + r + 14} textAnchor="middle" fontSize="9.5" fill="#94a3b8">{label}</text>
    </g>
  )
}

export function HubSystems2D({ hub, sender, receiver, hubName, sendRate, recvRate, senderPort, receiverPort }: P) {
  const reduce = useThemeStore((s) => s.reduceMotion)
  // on a low-power computer the scenery holds still; packets on the links and the status lights keep moving
  const lowPower = useLowPower()
  // port chips sized to their text (the labels are monospace: ~6.3 px a character at 10 px bold), the receiver chip right after the sender's
  const sLabel = `Sender${senderPort ? ' :' + senderPort : ''}`, rLabel = `Receiver${receiverPort ? ' :' + receiverPort : ''}`
  const chipW = (t: string) => Math.round(28 + t.length * 6.3)
  const rX = 58 + chipW(sLabel) + 6
  const decor = !reduce && !lowPower
  const sendUp = sender === 'ok' && hub === 'ok', recvUp = receiver === 'ok' && hub === 'ok'
  const parts = useMemo(() => Array.from({ length: 26 }, (_, i) => ({ x: rnd(i) * 800, y: rnd(i + 30) * 270, r: 0.8 + rnd(i + 60) * 1.8, t: 6 + rnd(i + 90) * 9, d: rnd(i + 120) * 8 })), [])
  const traces = useMemo(() => Array.from({ length: 9 }, (_, i) => {
    const y = 20 + rnd(i + 5) * 230, x = rnd(i + 9) * 560, a = 60 + rnd(i + 11) * 120, b = 20 + rnd(i + 13) * 70
    return `M${x} ${y} h${a} l${b} ${b} h${40 + rnd(i) * 60}`
  }), [])
  const nodes = [sender, receiver, hub].filter((l) => l === 'ok').length
  const delivery = sendUp && recvUp ? 100 : sendUp || recvUp ? 50 : 0
  const load = Math.min(100, Math.round((Math.log10(sendRate + recvRate + 1) / 4) * 100))
  const health = hub === 'ok' ? (sender === 'ok' && receiver === 'ok' ? 100 : 66) : hub === 'warn' ? 40 : 0
  const label = `Hub link. Hub ${hub}, sender ${sender}, receiver ${receiver}. Sending ${Math.round(sendRate)} messages per second, receiving ${Math.round(recvRate)}.`
  const hubCol = COL[hub]
  return (
    <div className="relative w-full overflow-hidden" style={{ height: 'clamp(360px, calc(100vh - 290px), 680px)', background: '#050a18' }}>
      <svg viewBox="0 0 800 440" preserveAspectRatio="xMidYMid meet" className="absolute inset-0 h-full w-full overflow-visible" role="img" aria-label={label} fontFamily={FONT}>
        <defs>
          <radialGradient id="s2-bg" cx="50%" cy="38%" r="80%"><stop offset="0" stopColor="#10244a" /><stop offset=".6" stopColor="#081330" /><stop offset="1" stopColor="#030712" /></radialGradient>
          <pattern id="s2-grid" width="32" height="32" patternUnits="userSpaceOnUse"><path d="M32 0H0V32" fill="none" stroke="#1d4ed8" strokeOpacity=".22" strokeWidth="1" /></pattern>
          <linearGradient id="s2-beam" x1="0" x2="0" y1="0" y2="1"><stop offset="0" stopColor="#38bdf8" stopOpacity="0" /><stop offset=".5" stopColor="#38bdf8" stopOpacity=".28" /><stop offset="1" stopColor="#38bdf8" stopOpacity="0" /></linearGradient>
          <linearGradient id="s2-screen" x1="0" x2="1" y1="0" y2="1"><stop offset="0" stopColor="#1e1b4b" /><stop offset="1" stopColor="#0c4a6e" /></linearGradient>
          <linearGradient id="s2-rack" x1="0" x2="1"><stop offset="0" stopColor="#1e3a8a" /><stop offset=".5" stopColor="#0f2a5e" /><stop offset="1" stopColor="#0b1b44" /></linearGradient>
          <radialGradient id="s2-halo" cx="50%" cy="50%" r="50%"><stop offset=".5" stopColor={hubCol} stopOpacity="0" /><stop offset=".85" stopColor={hubCol} stopOpacity=".28" /><stop offset="1" stopColor={hubCol} stopOpacity="0" /></radialGradient>
          <filter id="s2-blur"><feGaussianBlur stdDeviation="14" /></filter>
        </defs>
        <rect x="-1200" y="-1200" width="3200" height="2840" fill="url(#s2-bg)" />
        <rect x="-1216" y="-1216" width="3232" height="2880" fill="url(#s2-grid)">
          {decor && <animateTransform attributeName="transform" type="translate" from="0 0" to="32 32" dur="6s" repeatCount="indefinite" />}
        </rect>
        {/* aurora glows */}
        <ellipse cx="150" cy="120" rx="180" ry="90" fill="#7c3aed" opacity=".22" filter="url(#s2-blur)">{decor && <animate attributeName="opacity" values=".12;.3;.12" dur="7s" repeatCount="indefinite" />}</ellipse>
        <ellipse cx="640" cy="90" rx="200" ry="100" fill="#0ea5e9" opacity=".22" filter="url(#s2-blur)">{decor && <animate attributeName="opacity" values=".3;.12;.3" dur="9s" repeatCount="indefinite" />}</ellipse>
        {/* light beams */}
        {[110, 300, 500, 690].map((x, i) => <rect key={x} x={x} y="0" width="22" height="300" fill="url(#s2-beam)" opacity=".5">{decor && <animate attributeName="opacity" values=".15;.6;.15" dur={`${5 + i * 1.3}s`} repeatCount="indefinite" />}</rect>)}
        {/* circuit traces with travelling light */}
        <g fill="none" strokeLinecap="round" strokeLinejoin="round">
          {traces.map((d, i) => (
            <g key={i}>
              <path d={d} stroke="#2563eb" strokeOpacity=".35" strokeWidth="1.5" />
              {decor && <path d={d} stroke="#67e8f9" strokeWidth="2" strokeDasharray="8 120" opacity=".8"><animate attributeName="stroke-dashoffset" from="0" to="-128" dur={`${4 + rnd(i + 20) * 5}s`} begin={`${-rnd(i) * 6}s`} repeatCount="indefinite" /></path>}
            </g>
          ))}
        </g>
        {/* floating particles */}
        {parts.map((p, i) => (
          <circle key={i} cx={p.x} cy={p.y} r={p.r} fill={i % 3 ? '#7dd3fc' : '#c4b5fd'} opacity=".6">
            {decor && <animate attributeName="cy" from={p.y + 40} to={p.y - 60} dur={`${p.t}s`} begin={`${-p.d}s`} repeatCount="indefinite" />}
            {decor && <animate attributeName="opacity" values="0;.8;0" dur={`${p.t}s`} begin={`${-p.d}s`} repeatCount="indefinite" />}
          </circle>
        ))}

        {/* streams: orange out, blue back */}
        <Packets d="M232 160 C 300 96, 380 96, 486 150" color="#fb923c" rate={sendRate} up={sendUp} reduce={reduce} />
        <Packets d="M486 200 C 400 262, 320 262, 244 196" color="#38bdf8" rate={recvRate} up={recvUp} reduce={reduce} />
        <g fontWeight="800" fontSize="15" textAnchor="middle">
          <text x="358" y="94" fill="#fdba74">{`Out ↑ ${fmt(sendRate)} msg/s`}</text>
          <text x="364" y="282" fill="#7dd3fc">{`In ↓ ${fmt(recvRate)} msg/s`}</text>
        </g>

        {/* user PC */}
        <g>
          <ellipse cx="140" cy="238" rx="112" ry="22" fill="#0ea5e9" opacity=".12" />
          {[96, 76, 56].map((rx, i) => (
            <ellipse key={rx} cx="140" cy="236" rx={rx} ry={rx * 0.2} fill="none" stroke={i === 1 ? '#fde047' : '#22d3ee'} strokeWidth="2" opacity={0.85 - i * 0.2}>
              {decor && <animate attributeName="rx" values={`${rx};${rx + 8};${rx}`} dur={`${3 + i}s`} repeatCount="indefinite" />}
            </ellipse>
          ))}
          <rect x="78" y="118" width="124" height="82" rx="7" fill="#0b1220" stroke="#38bdf8" strokeWidth="2.5" />
          <rect x="84" y="124" width="112" height="70" rx="4" fill="url(#s2-screen)" />
          <polyline points="92,184 112,170 128,176 148,150 166,158 188,134" fill="none" stroke="#34d399" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round">
            {decor && <animate attributeName="stroke-opacity" values="1;.55;1" dur="3s" repeatCount="indefinite" />}
          </polyline>
          <text x="140" y="146" textAnchor="middle" fontSize="9.5" fontWeight="800" fill="#e0f2fe">Market Simulator</text>
          <rect x="126" y="200" width="28" height="8" fill="#1e293b" /><rect x="108" y="208" width="64" height="6" rx="3" fill="#334155" />
          <g fontSize="10" fontWeight="800">
            <rect x="58" y="84" width={chipW(sLabel)} height="22" rx="6" fill="#0b1220" stroke="#fb923c" strokeOpacity=".9" />
            <circle cx="70" cy="95" r="4" fill={COL[sender]}>{sender === 'ok' && !reduce && <animate attributeName="opacity" values="1;.3;1" dur="1.6s" repeatCount="indefinite" />}</circle>
            <text x="78" y="99" fill="#fed7aa">{sLabel}</text>
            <rect x={rX} y="84" width={chipW(rLabel)} height="22" rx="6" fill="#0b1220" stroke="#38bdf8" strokeOpacity=".9" />
            <circle cx={rX + 12} cy="95" r="4" fill={COL[receiver]}>{receiver === 'ok' && !reduce && <animate attributeName="opacity" values="1;.3;1" dur="1.9s" repeatCount="indefinite" />}</circle>
            <text x={rX + 20} y="99" fill="#bae6fd">{rLabel}</text>
          </g>
          <text x="140" y="266" textAnchor="middle" fontSize="13" fontWeight="800" fill="#e2e8f0">User PC</text>
        </g>

        {/* hub server rack */}
        <g>
          <circle cx="590" cy="170" r="120" fill="url(#s2-halo)">{decor && <animate attributeName="r" values="112;128;112" dur="4s" repeatCount="indefinite" />}</circle>
          <ellipse cx="590" cy="244" rx="96" ry="19" fill="#0ea5e9" opacity=".14" />
          <ellipse cx="590" cy="240" rx="82" ry="15" fill="none" stroke="#22d3ee" strokeWidth="2" opacity=".8" />
          <ellipse cx="590" cy="240" rx="62" ry="11" fill="none" stroke="#fde047" strokeWidth="1.8" opacity=".6" />
          <rect x="530" y="82" width="120" height="156" rx="8" fill="url(#s2-rack)" stroke={hubCol} strokeWidth="2.5" />
          {Array.from({ length: 8 }, (_, i) => (
            <g key={i}>
              <rect x="538" y={90 + i * 18.4} width="104" height="14" rx="3" fill="#0b1b44" stroke="#3b82f6" strokeOpacity=".5" />
              <circle cx="548" cy={97 + i * 18.4} r="2.6" fill={hub === 'ok' ? (i % 3 ? '#34d399' : '#fbbf24') : '#475569'}>
                {hub === 'ok' && decor && <animate attributeName="opacity" values="1;.25;1" dur={`${0.9 + rnd(i + 4) * 1.8}s`} repeatCount="indefinite" />}
              </circle>
              <rect x="558" y={95.5 + i * 18.4} width={30 + rnd(i + 8) * 44} height="3" rx="1.5" fill="#60a5fa" opacity=".55" />
            </g>
          ))}
          <g fontSize="10" fontWeight="800">
            <rect x="520" y="54" width="140" height="22" rx="6" fill="#0b1220" stroke={hubCol} />
            <circle cx="532" cy="65" r="4" fill={hubCol} />
            <text x="540" y="69" fill="#e2e8f0">{hubName ? `Hub · ${hubName}` : 'Hub Server'}</text>
          </g>
          <text x="590" y="266" textAnchor="middle" fontSize="13" fontWeight="800" fill="#e2e8f0">Hub Server</text>
          <text x="590" y="281" textAnchor="middle" fontSize="10.5" fill={hubCol}>{WORD[hub]}{hubName ? '' : ' · no active hub'}</text>
        </g>

        {/* panels */}
        <g>
          <rect x="14" y="318" width="236" height="108" rx="10" fill="#0b1630" fillOpacity=".85" stroke="#1d4ed8" strokeOpacity=".6" />
          <text x="26" y="336" fontSize="10.5" fontWeight="800" fill="#7dd3fc">SYSTEM METRICS</text>
          <Ring cx={66} cy={378} r={19} pct={delivery} color="#34d399" label="Delivery" reduce={reduce} />
          <Ring cx={132} cy={378} r={19} pct={load} color="#fbbf24" label="Load" reduce={reduce} />
          <Ring cx={198} cy={378} r={19} pct={(nodes / 3) * 100} color="#a78bfa" label="Nodes" reduce={reduce} />
          <rect x="262" y="318" width="170" height="108" rx="10" fill="#0b1630" fillOpacity=".85" stroke="#1d4ed8" strokeOpacity=".6" />
          <text x="274" y="336" fontSize="10.5" fontWeight="800" fill="#7dd3fc">NODE STATUS</text>
          {([['Sender', sender], ['Receiver', receiver], ['Hub', hub]] as [string, TopoLevel][]).map(([n, l], i) => (
            <g key={n} fontSize="11.5">
              <circle cx="280" cy={358 + i * 22} r="4.5" fill={COL[l]}>{l === 'ok' && !reduce && <animate attributeName="opacity" values="1;.35;1" dur={`${1.5 + i * 0.4}s`} repeatCount="indefinite" />}</circle>
              <text x="292" y={362 + i * 22} fill="#e2e8f0">{n}</text>
              <text x="418" y={362 + i * 22} textAnchor="end" fill={COL[l]} fontWeight="700">{WORD[l]}</text>
            </g>
          ))}
          <rect x="444" y="318" width="214" height="108" rx="10" fill="#0b1630" fillOpacity=".85" stroke="#1d4ed8" strokeOpacity=".6" />
          <text x="456" y="336" fontSize="10.5" fontWeight="800" fill="#7dd3fc">DATA FLOW · LAST MINUTE</text>
          <text x="456" y="368" fontSize="17" fontWeight="800" fill="#fdba74">{`↑ ${fmt(sendRate)} msg/s`}</text>
          <text x="456" y="396" fontSize="17" fontWeight="800" fill="#7dd3fc">{`↓ ${fmt(recvRate)} msg/s`}</text>
          <rect x="670" y="318" width="116" height="108" rx="10" fill="#0b1630" fillOpacity=".85" stroke="#1d4ed8" strokeOpacity=".6" />
          <text x="682" y="336" fontSize="10.5" fontWeight="800" fill="#7dd3fc">NETWORK</text>
          <Ring cx={728} cy={376} r={21} pct={health} color={health >= 90 ? '#34d399' : health > 0 ? '#fbbf24' : '#f87171'} label="Health" reduce={reduce} />
        </g>
      </svg>
    </div>
  )
}
