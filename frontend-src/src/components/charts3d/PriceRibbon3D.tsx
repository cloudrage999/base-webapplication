import { useMemo } from 'react'
import { BufferGeometry, Float32BufferAttribute, DoubleSide } from 'three'
import { Html, Line } from '@react-three/drei'
import { Walls } from './Stage'
import Scene from './Scene'
import { c3 } from '@/lib/color3d'
import { statusColor, useIsDark } from '@/lib/palette'

export interface RibbonPoint { t: number; last: number | null; bid: number | null; ask: number | null }
const W = 10, H = 3.2, D = 2.6
const clock = (t: number) => new Date(t).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' })

/** Last price, best bid and best ask as three glowing ribbons side by side in depth (ask at the back, bid at the front), with a
 *  translucent curtain under each. The gap between the back and front ribbons is the spread. */
export default function PriceRibbon3D({ points, height = 420 }: { points: RibbonPoint[]; height?: number }) {
  const dark = useIsDark()
  const m = useMemo(() => {
    const use = points.slice(-400)
    const vals = use.flatMap((p) => [p.last, p.bid, p.ask]).filter((v): v is number => v != null)
    if (use.length < 2 || !vals.length) return null
    let lo = Math.min(...vals), hi = Math.max(...vals); const pad = (hi - lo) * 0.1 || Math.abs(hi) * 0.01 || 1; lo -= pad; hi += pad
    const t0 = use[0].t, t1 = use[use.length - 1].t || t0 + 1
    const X = (t: number) => -W / 2 + ((t - t0) / Math.max(1, t1 - t0)) * W
    const Y = (v: number) => ((v - lo) / (hi - lo)) * H
    return { use, lo, hi, t0, t1, X, Y }
  }, [points])
  const lanes = useMemo(() => {
    if (!m) return []
    const spec = [
      { key: 'ask' as const, z: -D / 2 + 0.3, color: c3(statusColor('rejected')), name: 'Best ask' },
      { key: 'last' as const, z: 0, color: c3('#f59e0b'), name: 'Last price' },
      { key: 'bid' as const, z: D / 2 - 0.3, color: c3(statusColor('accepted')), name: 'Best bid' },
    ]
    return spec.map((s) => {
      const pts: [number, number, number][] = []
      for (const p of m.use) { const v = p[s.key]; if (v != null) pts.push([m.X(p.t), m.Y(v), s.z]) }
      const pos: number[] = []
      pts.forEach(([x, y, z]) => { pos.push(x, y, z, x, 0, z) })
      const idx: number[] = []
      for (let i = 0; i < pts.length - 1; i++) { const a = i * 2; idx.push(a, a + 1, a + 2, a + 1, a + 3, a + 2) }
      const g = new BufferGeometry(); g.setAttribute('position', new Float32BufferAttribute(pos, 3)); g.setIndex(idx)
      return { ...s, pts, geo: g }
    })
  }, [m, dark])
  if (!m) return <p className="grid h-48 place-items-center text-center text-xs text-gray-500">The ribbons appear once two moments have been seen.</p>
  return (
    <Scene height={Math.max(height, 300)} camera={[0, 4.4, 9]} target={[0, 1.4, 0]} autoRotate hint="drag to rotate · amber = last, red = ask (back), green = bid (front)">
      <Walls w={W} h={H} d={D} fmt={(f) => (m.lo + (m.hi - m.lo) * f).toLocaleString(undefined, { maximumFractionDigits: 2 })} color="#7c8cff" />
      {lanes.map((l) => l.pts.length > 1 && (
        <group key={l.key}>
          <mesh geometry={l.geo}><meshBasicMaterial color={l.color} transparent opacity={0.16} side={DoubleSide} depthWrite={false} /></mesh>
          <Line points={l.pts} color={l.color} lineWidth={3} />
        </group>
      ))}
      <Html position={[-W / 2, -0.15, D / 2 + 0.3]} center style={{ pointerEvents: 'none' }}><span className="rounded bg-surface/80 px-1 text-[10px] font-semibold">{clock(m.t0)}</span></Html>
      <Html position={[W / 2, -0.15, D / 2 + 0.3]} center style={{ pointerEvents: 'none' }}><span className="rounded bg-surface/80 px-1 text-[10px] font-semibold">{clock(m.t1)}</span></Html>
    </Scene>
  )
}
