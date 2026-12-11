import { useMemo, useState } from 'react'
import { BufferGeometry, Float32BufferAttribute, DoubleSide } from 'three'
import { Html, Line } from '@react-three/drei'
import { Walls } from './Stage'
import Scene from './Scene'
import { c3 } from '@/lib/color3d'
import { useIsDark } from '@/lib/palette'
import type { Series, ChartMarker } from '@/features/scenarios/TimelineChart'

const W = 10          // scene width (x = time)
const H = 3.6         // height of the tallest value
const DEPTH = 0.9     // thickness of each ribbon
const GAP = 0.55      // space between ribbons
const MAX_PTS = 260   // a 3-hour recording would otherwise be 10 800 quads per ribbon

const nice = (v: number) => (v >= 1e6 ? `${(v / 1e6).toFixed(1)}M` : v >= 1e3 ? `${(v / 1e3).toFixed(1)}k` : v >= 10 ? String(Math.round(v)) : v.toFixed(2))

/** Down-sample by taking the max of each bucket (peaks must survive: this is a latency / rate chart). */
function reduce(data: (number | null | undefined)[], total: number): number[] {
  const n = Math.min(total, MAX_PTS)
  const out = new Array<number>(n).fill(0)
  for (let b = 0; b < n; b++) {
    const a = Math.floor((b * total) / n), z = Math.max(a + 1, Math.floor(((b + 1) * total) / n))
    let m = 0
    for (let i = a; i < z; i++) { const v = data[i]; if (typeof v === 'number' && isFinite(v) && v > m) m = v }
    out[b] = m
  }
  return out
}

function Ribbon({ vals, ymax, z0, color, upTo, total, name, fmtT }: { vals: number[]; ymax: number; z0: number; color: string; upTo?: number; total: number; name: string; fmtT: (i: number) => string }) {
  const n = vals.length
  const [tip, setTip] = useState<{ x: number; y: number; i: number } | null>(null)
  const { geo, top } = useMemo(() => {
    const pos: number[] = []
    const shade: number[] = []     // per-vertex brightness: bright at the crest, dark at the floor (reads as a lit surface)
    const topPts: [number, number, number][] = []
    const X = (i: number) => -W / 2 + (i / Math.max(1, n - 1)) * W
    const Y = (v: number) => (v / ymax) * H
    const shown = (i: number) => upTo === undefined || (i / Math.max(1, n - 1)) * (total - 1) <= upTo
    for (let i = 0; i < n - 1; i++) {
      if (!shown(i + 1)) break
      const x0 = X(i), x1 = X(i + 1), y0 = Y(vals[i]), y1 = Y(vals[i + 1])
      const zf = z0 + DEPTH
      // top face
      pos.push(x0, y0, z0, x1, y1, z0, x1, y1, zf, x0, y0, z0, x1, y1, zf, x0, y0, zf)
      shade.push(1, 1, 1, 1, 1, 1)
      // front face
      pos.push(x0, 0, zf, x1, 0, zf, x1, y1, zf, x0, 0, zf, x1, y1, zf, x0, y0, zf)
      shade.push(0.18, 0.18, 1, 0.18, 1, 1)
    }
    for (let i = 0; i < n; i++) { if (!shown(i)) break; topPts.push([X(i), Y(vals[i]) + 0.005, z0 + DEPTH]) }
    const g = new BufferGeometry()
    g.setAttribute('position', new Float32BufferAttribute(pos, 3))
    g.computeVertexNormals()
    g.userData.shade = shade
    return { geo: g, top: topPts }
  }, [vals, ymax, z0, n, upTo, total])
  const col = useMemo(() => c3(color), [color])
  useMemo(() => {
    const sh: number[] = geo.userData.shade ?? []
    const cs: number[] = []
    for (const k of sh) cs.push(col.r * k, col.g * k, col.b * k)
    geo.setAttribute('color', new Float32BufferAttribute(cs, 3))
  }, [geo, col])
  const onMove = (e: { point: { x: number }; stopPropagation: () => void }) => {
    e.stopPropagation()
    const f = Math.max(0, Math.min(1, (e.point.x + W / 2) / W))
    const i = Math.round(f * (n - 1))
    setTip({ x: -W / 2 + (i / Math.max(1, n - 1)) * W, y: (vals[i] / ymax) * H, i })
  }
  return (
    <group>
      <mesh geometry={geo} onPointerMove={onMove} onPointerOut={() => setTip(null)}><meshStandardMaterial vertexColors transparent opacity={0.92} side={DoubleSide} roughness={0.4} metalness={0.1} emissive={col} emissiveIntensity={0.22} /></mesh>
      {top.length > 1 && <Line points={top} color={col.clone().multiplyScalar(1.6)} lineWidth={2.4} />}
      {top.length > 1 && <Line points={top} color={col} lineWidth={8} transparent opacity={0.22} />}
      {tip && (
        <group position={[tip.x, tip.y, z0 + DEPTH]}>
          <mesh><sphereGeometry args={[0.09, 14, 14]} /><meshBasicMaterial color="#ffffff" /></mesh>
          <Html center position={[0, 0.42, 0]} style={{ pointerEvents: 'none' }}>
            <div className="whitespace-nowrap rounded-lg border border-border bg-surface/95 px-2 py-1 text-[11px] shadow-lg">
              <div className="font-bold text-gray-900">{name}: <span className="tabular-nums">{nice(vals[tip.i])}</span></div>
              <div className="text-gray-600">{fmtT(tip.i)}</div>
            </div>
          </Html>
        </group>
      )}
    </group>
  )
}

export default function TimeSeries3D({ series, total, upTo, labels, markers, cursor, height = 300, yTitle }: {
  series: Series[]; total: number; upTo?: number; labels?: string[]; markers?: ChartMarker[]; cursor?: number; height?: number; yTitle?: string
}) {
  const dark = useIsDark()
  const reduced = useMemo(() => series.map((s) => reduce(s.data, total)), [series, total])
  const ymax = useMemo(() => {
    let m = 0
    for (const r of reduced) for (const v of r) if (v > m) m = v
    return m > 0 ? m : 1
  }, [reduced])
  const S = series.length
  const span = S * DEPTH + (S - 1) * GAP
  const zStart = -span / 2
  void dark
  const px = (t: number) => -W / 2 + (Math.max(0, Math.min(total - 1, t)) / Math.max(1, total - 1)) * W
  const label = (i: number) => (labels ? labels[Math.min(labels.length - 1, Math.round((i / Math.max(1, total - 1)) * (labels.length - 1)))] : `${Math.round(i)}s`)
  return (
    <Scene height={Math.max(height, 280)} camera={[0, 4.4 + S * 0.5, 8.2 + S * 0.9]} target={[0, 1.4, 0]}>
      <Walls w={W + 1} h={H} d={span + 1.2} fmt={(f) => nice(f * ymax)} color="#7c8cff" />
      {series.map((s, k) => <Ribbon key={s.label} vals={reduced[k]} ymax={ymax} z0={zStart + k * (DEPTH + GAP)} color={s.color} upTo={upTo} total={total} name={s.label} fmtT={(i) => label((i / Math.max(1, reduced[k].length - 1)) * (total - 1))} />)}
      {(markers ?? []).map((m, i) => (
        <mesh key={i} position={[px(m.t), H / 2, 0]}>
          <planeGeometry args={[0.02, H]} />
          <meshBasicMaterial color={m.kind === 'file' ? '#a855f7' : '#f59e0b'} transparent opacity={0.7} side={DoubleSide} />
        </mesh>
      ))}
      {cursor !== undefined && (
        <mesh position={[px(cursor), H / 2, 0]}>
          <planeGeometry args={[0.04, H]} />
          <meshBasicMaterial color="#ef4444" side={DoubleSide} />
        </mesh>
      )}
      {[0, 0.5, 1].map((f) => (
        <Html key={`x${f}`} position={[-W / 2 + f * W, 0, zStart + span + 0.6]} center style={{ pointerEvents: 'none' }}>
          <span className="whitespace-nowrap rounded bg-surface/80 px-1 text-[10px] text-gray-700">{label(f * (total - 1))}</span>
        </Html>
      ))}
      {series.map((s, k) => (
        <Html key={`l${s.label}`} position={[W / 2 + 0.5, 0.15, zStart + k * (DEPTH + GAP) + DEPTH / 2]} style={{ pointerEvents: 'none' }}>
          <span className="flex items-center gap-1 whitespace-nowrap text-[11px] font-bold" style={{ color: s.color }}>
            <i className="inline-block h-2 w-2 rounded-full" style={{ background: s.color }} />{s.label}
          </span>
        </Html>
      ))}
    </Scene>
  )
}
