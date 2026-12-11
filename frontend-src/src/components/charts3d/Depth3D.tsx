import { useMemo, useState } from 'react'
import { Edges, Html } from '@react-three/drei'
import { Walls, glowMaterialProps } from './Stage'
import Scene from './Scene'
import { c3 } from '@/lib/color3d'
import { statusColor, useIsDark } from '@/lib/palette'

export interface DepthLevel { price: number; cum: number }

const W = 10, H = 3.4
const compact = (v: number) => (v >= 1e9 ? `${(v / 1e9).toFixed(1)}B` : v >= 1e6 ? `${(v / 1e6).toFixed(1)}M` : v >= 1e3 ? `${(v / 1e3).toFixed(0)}k` : String(Math.round(v)))

/** Order-book depth as a skyline: bids rise to the left of the middle price, asks to the right; height = quantity you could trade up to that price. */
export default function Depth3D({ bids, asks, mid, height = 460 }: { bids: DepthLevel[]; asks: DepthLevel[]; mid: number; height?: number }) {
  const dark = useIsDark()
  const all = [...bids, ...asks]
  const lo = Math.min(mid, ...all.map((l) => l.price)), hi = Math.max(mid, ...all.map((l) => l.price))
  const span = hi - lo || 1
  const ymax = Math.max(1, ...all.map((l) => l.cum))
  const X = (p: number) => -W / 2 + ((p - lo) / span) * W
  const green = useMemo(() => c3(statusColor('accepted')), [dark]), red = useMemo(() => c3(statusColor('rejected')), [dark])   // same tokens as the 2D chart
  void dark
  const [hot, setHot] = useState<string | null>(null)
  // each level is a box reaching from its price to the next level out (towards the middle for the previous one)
  const boxes = (levels: DepthLevel[], side: 1 | -1) => levels.map((l, i) => {
    const inner = i === 0 ? mid : levels[i - 1].price
    const x0 = X(Math.min(l.price, inner)), x1 = X(Math.max(l.price, inner))
    const w = Math.max(0.03, x1 - x0), h = Math.max(0.02, (l.cum / ymax) * H)
    return { key: `${side}${i}`, x: (x0 + x1) / 2, w, h, price: l.price, cum: l.cum, color: side === 1 ? green : red, side }
  })
  const all3 = [...boxes(bids, 1), ...boxes(asks, -1)]
  return (
    <Scene height={Math.max(height, 300)} camera={[0, 5, 10.5]} target={[0, 1.3, 0]} hint="drag to rotate · scroll to zoom · green = bids, red = asks">
      <Walls w={W} h={H} d={1.9} fmt={(f) => compact(f * ymax)} color="#7c8cff" />
      {all3.map((b) => {
        const on = hot === b.key
        return (
          <group key={b.key} position={[b.x, b.h / 2, 0]}>
            <mesh onPointerOver={(e) => { e.stopPropagation(); setHot(b.key) }} onPointerOut={() => setHot(null)}>
              <boxGeometry args={[b.w, b.h, 1.6]} />
              <meshStandardMaterial color={b.color} transparent opacity={on ? 0.98 : 0.86} roughness={0.35} metalness={0.15} emissive={b.color} emissiveIntensity={on ? 0.5 : 0.18} />
              <Edges color={on ? '#ffffff' : b.color.clone().multiplyScalar(1.6)} />
            </mesh>
            <mesh scale={[1.12, 1.03, 1.12]}><boxGeometry args={[b.w, b.h, 1.6]} /><meshBasicMaterial {...glowMaterialProps(b.color, on ? 0.3 : 0.12)} /></mesh>
            {on && (
              <Html position={[0, b.h / 2 + 0.35, 0]} center style={{ pointerEvents: 'none' }}>
                <div className="whitespace-nowrap rounded-lg border border-border bg-surface/95 px-2 py-1 text-[11px] shadow-lg">
                  <div className="font-bold tabular-nums text-gray-900">{b.price.toLocaleString(undefined, { maximumFractionDigits: 4 })}</div>
                  <div className="tabular-nums text-gray-600">{b.side === 1 ? 'can sell' : 'can buy'} {b.cum.toLocaleString()}</div>
                </div>
              </Html>
            )}
          </group>
        )
      })}
      <mesh position={[X(mid), H / 2, 0]}><planeGeometry args={[0.03, H]} /><meshBasicMaterial color="#8b5cff" /></mesh>
      <Html position={[X(mid), H + 0.3, 0]} center style={{ pointerEvents: 'none' }}><span className="whitespace-nowrap rounded bg-surface/85 px-1.5 text-[10px] font-bold text-primary">mid {mid.toLocaleString(undefined, { maximumFractionDigits: 4 })}</span></Html>
      {[lo, (lo + hi) / 2, hi].map((p, i) => (
        <Html key={i} position={[X(p), 0, 1.2]} center style={{ pointerEvents: 'none' }}><span className="rounded bg-surface/80 px-1 text-[10px] text-gray-700">{p.toLocaleString(undefined, { maximumFractionDigits: 4 })}</span></Html>
      ))}
    </Scene>
  )
}
