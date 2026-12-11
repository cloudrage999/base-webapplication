import { useMemo, useState } from 'react'
import { ExtrudeGeometry, Shape } from 'three'
import { Edges, Html } from '@react-three/drei'
import { Walls, glowMaterialProps } from './Stage'
import Scene from './Scene'
import { c3 } from '@/lib/color3d'

export interface Slice { label: string; value: number; color: string }

function Wedge({ a0, a1, color, active, onOver, onOut, lift }: { a0: number; a1: number; color: string; active: boolean; onOver: () => void; onOut: () => void; lift: number }) {
  const geo = useMemo(() => {
    const R = 2.6, r = 1.45, gap = Math.min(0.03, (a1 - a0) / 4)
    const s = new Shape()
    s.absarc(0, 0, R, a0 + gap, a1 - gap, false)
    s.absarc(0, 0, r, a1 - gap, a0 + gap, true)
    s.closePath()
    return new ExtrudeGeometry(s, { depth: 0.7 + lift, bevelEnabled: true, bevelSize: 0.04, bevelThickness: 0.04, bevelSegments: 2, curveSegments: 40 })
  }, [a0, a1, lift])
  const mid = (a0 + a1) / 2
  const col = useMemo(() => c3(color), [color])
  const d = active ? 0.22 : 0
  return (
    <group position={[Math.cos(mid) * d, 0, -Math.sin(mid) * d]} rotation={[-Math.PI / 2, 0, 0]}>
      <mesh geometry={geo} onPointerOver={(e) => { e.stopPropagation(); onOver() }} onPointerOut={onOut}>
        <meshStandardMaterial color={col} roughness={0.35} metalness={0.2} emissive={col} emissiveIntensity={active ? 0.55 : 0.2} />
        <Edges color={active ? '#ffffff' : col.clone().multiplyScalar(1.7)} />
      </mesh>
      <mesh geometry={geo} scale={[1.04, 1.04, 1.1]}><meshBasicMaterial {...glowMaterialProps(col, active ? 0.28 : 0.1)} /></mesh>
    </group>
  )
}

/** 3D donut: the slice height follows its share, hovering a slice pulls it out and shows its number in the hole. */
export default function Donut3D({ slices, height = 300, title }: { slices: Slice[]; height?: number; title?: string }) {
  const [hot, setHot] = useState<number | null>(null)
  const total = slices.reduce((a, s) => a + Math.max(0, s.value), 0)
  let acc = 0
  const parts = slices.map((s, i) => {
    const frac = total > 0 ? Math.max(0, s.value) / total : 0
    const a0 = acc * Math.PI * 2; acc += frac
    return { ...s, i, frac, a0, a1: acc * Math.PI * 2 }
  }).filter((p) => p.frac > 0)
  const focus = hot !== null ? slices[hot] : null
  return (
    <div>
      <Scene height={Math.max(height, 280)} camera={[0, 6.2, 6.2]} target={[0, 0.3, 0]} autoRotate hint="drag to rotate · hover a slice">
        <group>
          <Walls w={7.4} h={0.01} d={7.4} yTicks={1} fmt={() => ''} color="#7c8cff" />
          {parts.map((p) => (
            <Wedge key={p.label} a0={p.a0} a1={p.a1} color={p.color} active={hot === p.i} lift={p.frac * 1.6} onOver={() => setHot(p.i)} onOut={() => setHot(null)} />
          ))}
          <Html position={[0, 0.9, 0]} center style={{ pointerEvents: 'none' }}>
            <div className="text-center leading-tight">
              <div className="text-xl font-extrabold tabular-nums" style={{ color: "#fff" }}>{(focus ? focus.value : total).toLocaleString()}</div>
              <div className="text-[10px] font-semibold uppercase tracking-wide" style={{ color: "#cbd5e1" }}>{focus ? `${focus.label} · ${total ? Math.round((focus.value / total) * 100) : 0}%` : title ?? 'total'}</div>
            </div>
          </Html>
        </group>
      </Scene>
      <ul className="mt-2 flex flex-wrap justify-center gap-x-3 gap-y-1 text-[11px] text-gray-600">
        {slices.map((s) => <li key={s.label} className="flex items-center gap-1"><i className="inline-block h-2 w-2 rounded-full" style={{ background: s.color }} />{s.label} <b className="tabular-nums">{s.value.toLocaleString()}</b></li>)}
      </ul>
    </div>
  )
}
