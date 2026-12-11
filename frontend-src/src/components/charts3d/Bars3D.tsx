import { useMemo, useState } from 'react'
import { Edges, Html } from '@react-three/drei'
import { Walls, glowMaterialProps } from './Stage'
import Scene from './Scene'
import { c3 } from '@/lib/color3d'
import type { Slice } from './Donut3D'

function Bar({ x, w, hgt, color, active, onOver, onOut }: { x: number; w: number; hgt: number; color: string; active: boolean; onOver: () => void; onOut: () => void }) {
  const col = useMemo(() => c3(color), [color])
  const h = Math.max(hgt, 0.04)
  return (
    <group position={[x, h / 2, 0]}>
      <mesh onPointerOver={(e) => { e.stopPropagation(); onOver() }} onPointerOut={onOut}>
        <boxGeometry args={[w, h, w]} />
        <meshStandardMaterial color={col} roughness={0.35} metalness={0.2} emissive={col} emissiveIntensity={active ? 0.55 : 0.2} />
        <Edges color={active ? '#ffffff' : col.clone().multiplyScalar(1.7)} />
      </mesh>
      <mesh scale={[1.08, 1.02, 1.08]}><boxGeometry args={[w, h, w]} /><meshBasicMaterial {...glowMaterialProps(col, active ? 0.28 : 0.1)} /></mesh>
    </group>
  )
}

/** 3D bar chart: one bar per category, height = value; hover a bar for its number. */
export default function Bars3D({ slices, height = 380, title }: { slices: Slice[]; height?: number; title?: string }) {
  const [hot, setHot] = useState<number | null>(null)
  const max = Math.max(1, ...slices.map((s) => s.value))
  const W = 7, H = 3.6, n = slices.length, step = W / n, bw = step * 0.56
  const focus = hot !== null ? slices[hot] : null
  return (
    <div>
      <Scene height={height} camera={[0, 4.6, 8]} target={[0, 1.4, 0]} autoRotate hint="drag to rotate · hover a bar">
        <group>
          <Walls w={W} h={H} d={2.4} yTicks={4} fmt={(f) => Math.round(max * f).toLocaleString()} color="#7c8cff" />
          {slices.map((s, i) => (
            <Bar key={s.label} x={-W / 2 + step * (i + 0.5)} w={bw} hgt={(s.value / max) * H} color={s.color} active={hot === i} onOver={() => setHot(i)} onOut={() => setHot(null)} />
          ))}
          <Html position={[0, H + 0.6, 0]} center style={{ pointerEvents: 'none' }}>
            <div className="text-center leading-tight">
              <div className="text-xl font-extrabold tabular-nums" style={{ color: '#fff' }}>{focus ? focus.value.toLocaleString() : ''}</div>
              <div className="text-[10px] font-semibold uppercase tracking-wide" style={{ color: '#cbd5e1' }}>{focus ? focus.label : title ?? ''}</div>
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
