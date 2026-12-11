import { useMemo, useState } from 'react'
import { BufferGeometry, Float32BufferAttribute, DoubleSide } from 'three'
import { Html, Line } from '@react-three/drei'
import { Walls } from './Stage'
import Scene from './Scene'
import { c3 } from '@/lib/color3d'
import { statusColor, useIsDark } from '@/lib/palette'

export interface SurfaceSnap { t: number; last: number | null; lv: [number, number][] }
const W = 9, D = 5, H = 3.2
const NT = 36, NP = 40
const compact = (v: number) => (v >= 1e9 ? `${(v / 1e9).toFixed(1)}B` : v >= 1e6 ? `${(v / 1e6).toFixed(1)}M` : v >= 1e3 ? `${(v / 1e3).toFixed(0)}k` : String(Math.round(v)))
const clock = (t: number) => new Date(t).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' })

/** The order book as a landscape: price runs left to right, time front to back (newest in front), height = quantity resting at that price.
 *  Green ridges are bids, red ridges are asks; the white line is the last traded price. Drag to turn it around. */
export default function BookSurface3D({ snaps, height = 460 }: { snaps: SurfaceSnap[]; height?: number }) {
  const dark = useIsDark()
  const [hot, setHot] = useState<{ p: number; t: number; q: number } | null>(null)
  const m = useMemo(() => {
    const use = snaps.filter((s) => s.lv.length)
    if (use.length < 2) return null
    const prices = use.flatMap((s) => s.lv.map((x) => x[0])).sort((a, b) => a - b)
    const q = (f: number) => prices[Math.min(prices.length - 1, Math.floor(prices.length * f))]
    let lo = q(0.02), hi = q(0.98); if (hi <= lo) { lo -= 1; hi += 1 }
    const rows: { t: number; v: Float64Array; side: Float64Array; last: number | null }[] = []
    for (let i = 0; i < NT; i++) {
      const s = use[Math.min(use.length - 1, Math.round((i / (NT - 1)) * (use.length - 1)))]
      const v = new Float64Array(NP), side = new Float64Array(NP)
      for (const [p, x] of s.lv) { const c = Math.round(((p - lo) / (hi - lo)) * (NP - 1)); if (c < 0 || c >= NP) continue; v[c] += Math.abs(x); side[c] += x }
      rows.push({ t: s.t, v, side, last: s.last })
    }
    // light smoothing in both directions: a landscape of single-price spikes is hard to read
    const sm = (a: Float64Array) => { const o = new Float64Array(NP); for (let j = 0; j < NP; j++) o[j] = 0.25 * (a[j - 1] ?? a[j]) + 0.5 * a[j] + 0.25 * (a[j + 1] ?? a[j]); return o }
    for (const r of rows) { r.v = sm(sm(r.v)); r.side = sm(sm(r.side)) }
    for (let i = 1; i < rows.length - 1; i++) for (let j = 0; j < NP; j++) { const a = rows[i - 1].v[j], b = rows[i].v[j], c = rows[i + 1].v[j]; rows[i].v[j] = 0.25 * a + 0.5 * b + 0.25 * c }
    let max = 1
    for (const r of rows) for (const x of r.v) max = Math.max(max, x)
    return { rows, lo, hi, max }
  }, [snaps])
  const geo = useMemo(() => {
    if (!m) return null
    const pos: number[] = [], col: number[] = [], idx: number[] = []
    const g = c3(statusColor('accepted')), r = c3(statusColor('rejected'))
    for (let i = 0; i < NT; i++) for (let j = 0; j < NP; j++) {
      const row = m.rows[i], k = Math.sqrt(row.v[j] / m.max)          // square root keeps small ridges visible beside a giant one
      pos.push(-W / 2 + (j / (NP - 1)) * W, k * H, -D / 2 + (i / (NT - 1)) * D)
      const base = row.side[j] >= 0 ? g : r, w = Math.min(1, k * 0.6)
      col.push(base.r + (1 - base.r) * w * 0.55, base.g + (1 - base.g) * w * 0.55, base.b + (1 - base.b) * w * 0.55)
    }
    for (let i = 0; i < NT - 1; i++) for (let j = 0; j < NP - 1; j++) { const a = i * NP + j; idx.push(a, a + NP, a + 1, a + 1, a + NP, a + NP + 1) }
    const geo = new BufferGeometry()
    geo.setAttribute('position', new Float32BufferAttribute(pos, 3)); geo.setAttribute('color', new Float32BufferAttribute(col, 3))
    geo.setIndex(idx); geo.computeVertexNormals()
    return geo
  }, [m, dark])
  const lastLine = useMemo(() => {
    if (!m) return null
    const pts: [number, number, number][] = []
    m.rows.forEach((r, i) => { if (r.last != null) pts.push([-W / 2 + ((r.last - m.lo) / (m.hi - m.lo)) * W, 0.04, -D / 2 + (i / (NT - 1)) * D]) })
    return pts.length > 1 ? pts : null
  }, [m])
  if (!m || !geo) return <p className="grid h-48 place-items-center text-center text-xs text-gray-500">The landscape builds up as the book changes. Keep the instrument loaded for a minute.</p>
  const first = m.rows[0], lastRow = m.rows[m.rows.length - 1]
  return (
    <Scene height={Math.max(height, 320)} camera={[0, 5.2, 9.5]} target={[0, 1, 0]} hint="drag to rotate · scroll to zoom · green = bids, red = asks · front = newest">
      <Walls w={W} h={H} d={D} fmt={(f) => compact(m.max * f * f)} color="#7c8cff" />
      <mesh geometry={geo} onPointerMove={(e) => {
        e.stopPropagation()
        const j = Math.round(((e.point.x + W / 2) / W) * (NP - 1)), i = Math.round(((e.point.z + D / 2) / D) * (NT - 1))
        const row = m.rows[i]; if (row && j >= 0 && j < NP) setHot({ p: m.lo + (j / (NP - 1)) * (m.hi - m.lo), t: row.t, q: row.v[j] })
      }} onPointerOut={() => setHot(null)}>
        <meshStandardMaterial vertexColors side={DoubleSide} roughness={0.5} metalness={0.15} />
      </mesh>
      <lineSegments><wireframeGeometry args={[geo]} /><lineBasicMaterial color="#ffffff" transparent opacity={0.07} /></lineSegments>
      {lastLine && <Line points={lastLine} color="#ffffff" lineWidth={2.2} />}
      <Html position={[-W / 2, -0.15, D / 2 + 0.3]} center style={{ pointerEvents: 'none' }}><span className="rounded bg-surface/80 px-1 text-[10px] font-semibold tabular-nums">{m.lo.toLocaleString(undefined, { maximumFractionDigits: 2 })}</span></Html>
      <Html position={[W / 2, -0.15, D / 2 + 0.3]} center style={{ pointerEvents: 'none' }}><span className="rounded bg-surface/80 px-1 text-[10px] font-semibold tabular-nums">{m.hi.toLocaleString(undefined, { maximumFractionDigits: 2 })}</span></Html>
      <Html position={[W / 2 + 0.4, 0, D / 2]} center style={{ pointerEvents: 'none' }}><span className="rounded bg-surface/80 px-1 text-[10px] font-semibold">{clock(lastRow.t)}</span></Html>
      <Html position={[W / 2 + 0.4, 0, -D / 2]} center style={{ pointerEvents: 'none' }}><span className="rounded bg-surface/80 px-1 text-[10px] font-semibold">{clock(first.t)}</span></Html>
      {hot && <Html position={[0, H + 0.5, 0]} center style={{ pointerEvents: 'none' }}><div className="whitespace-nowrap rounded-lg bg-black/70 px-2 py-1 text-center text-xs font-bold text-white">{hot.p.toLocaleString(undefined, { maximumFractionDigits: 2 })} · {hot.q.toLocaleString()} · {clock(hot.t)}</div></Html>}
    </Scene>
  )
}
