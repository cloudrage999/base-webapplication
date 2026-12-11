import { useMemo } from 'react'
import { AdditiveBlending, BufferGeometry, CanvasTexture, DoubleSide, Float32BufferAttribute } from 'three'
import { Html, Line } from '@react-three/drei'
import { c3 } from '@/lib/color3d'

/** The "holo box" every 3D chart sits in: a glowing floor with a radial fade, two back walls with value gridlines and
 *  labelled ticks, and a faint outline of the volume. It is what makes heights, widths and depths readable at a glance. */
export function Walls({ w, h, d, yTicks = 4, fmt, color = '#8b5cff', floor = true }: { w: number; h: number; d: number; yTicks?: number; fmt: (frac: number) => string; color?: string; floor?: boolean }) {
  const col = useMemo(() => c3(color), [color])
  const fade = useMemo(() => {
    const c = document.createElement('canvas'); c.width = c.height = 256
    const g = c.getContext('2d')!
    const gr = g.createRadialGradient(128, 128, 8, 128, 128, 128)
    gr.addColorStop(0, 'rgba(255,255,255,.55)'); gr.addColorStop(0.55, 'rgba(255,255,255,.16)'); gr.addColorStop(1, 'rgba(255,255,255,0)')
    g.fillStyle = gr; g.fillRect(0, 0, 256, 256)
    return new CanvasTexture(c)
  }, [])
  const grid = useMemo(() => {
    const pts: number[] = []
    for (let i = 0; i <= yTicks; i++) {
      const y = (i / yTicks) * h
      pts.push(-w / 2, y, -d / 2, w / 2, y, -d / 2)        // back wall
      pts.push(-w / 2, y, -d / 2, -w / 2, y, d / 2)        // left wall
    }
    const cols = 10
    for (let i = 0; i <= cols; i++) { const x = -w / 2 + (i / cols) * w; pts.push(x, 0, -d / 2, x, h, -d / 2) }
    const dz = 4
    for (let i = 0; i <= dz; i++) { const z = -d / 2 + (i / dz) * d; pts.push(-w / 2, 0, z, -w / 2, h, z) }
    const g = new BufferGeometry(); g.setAttribute('position', new Float32BufferAttribute(pts, 3)); return g
  }, [w, h, d, yTicks])
  const floorGrid = useMemo(() => {
    const pts: number[] = []
    for (let i = 0; i <= 12; i++) { const x = -w / 2 + (i / 12) * w; pts.push(x, 0, -d / 2, x, 0, d / 2) }
    for (let i = 0; i <= 6; i++) { const z = -d / 2 + (i / 6) * d; pts.push(-w / 2, 0, z, w / 2, 0, z) }
    const g = new BufferGeometry(); g.setAttribute('position', new Float32BufferAttribute(pts, 3)); return g
  }, [w, d])
  return (
    <group>
      {floor && <mesh rotation={[-Math.PI / 2, 0, 0]} position={[0, -0.01, 0]}><planeGeometry args={[w * 1.5, d * 2.2]} /><meshBasicMaterial map={fade} color={col} transparent blending={AdditiveBlending} depthWrite={false} side={DoubleSide} /></mesh>}
      <lineSegments geometry={floorGrid}><lineBasicMaterial color={col} transparent opacity={0.28} /></lineSegments>
      <lineSegments geometry={grid}><lineBasicMaterial color={col} transparent opacity={0.16} /></lineSegments>
      <Line points={[[-w / 2, 0, -d / 2], [-w / 2, h, -d / 2], [w / 2, h, -d / 2]]} color={col} lineWidth={1.4} transparent opacity={0.55} />
      {Array.from({ length: yTicks + 1 }, (_, i) => ((i === 0 || fmt(i / yTicks) === '') ? null : (
        <Html key={i} position={[-w / 2 - 0.15, (i / yTicks) * h, d / 2]} center style={{ pointerEvents: 'none', transform: 'translateX(-50%)' }}>
          <span className="whitespace-nowrap rounded bg-surface/80 px-1 text-[10px] font-semibold tabular-nums text-gray-700">{fmt(i / yTicks)}</span>
        </Html>
      )))}
    </group>
  )
}

/** Soft additive halo around a coloured mesh: cheap "neon" without post-processing. Pass the same geometry scaled up a little. */
export const glowMaterialProps = (color: ReturnType<typeof c3>, opacity = 0.18) => ({ color, transparent: true, opacity, blending: AdditiveBlending, depthWrite: false } as const)
