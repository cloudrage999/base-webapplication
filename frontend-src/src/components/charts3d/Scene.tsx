import { useContext } from 'react'
import { ChartBoxContext } from '@/lib/chartBox'
import { useEffect, useRef, useState, type ReactNode } from 'react'
import { Canvas } from '@react-three/fiber'
import { OrbitControls } from '@react-three/drei'
import type { OrbitControls as OrbitImpl } from 'three-stdlib'
import { RotateCcw } from 'lucide-react'
import { usePersonalize } from '@/store/personalize'
import { useThemeStore } from '@/store/theme'

/** Shared 3D stage: Google-Earth style navigation (drag = orbit, wheel/pinch = zoom, end-drag/two fingers = pan),
 *  rendering only when something changes (frameloop "demand"), and only while the chart is on screen. */
export default function Scene({ children, height, camera = [7, 5, 9], target = [0, 1.2, 0], autoRotate = false, hint = 'drag to rotate · scroll to zoom · end-drag to pan' }: {
  children: ReactNode; height: number; camera?: [number, number, number]; target?: [number, number, number]; autoRotate?: boolean; hint?: string
}) {
  const full = useContext(ChartBoxContext)
  const motion = usePersonalize((s) => s.motion)
  const reduce = useThemeStore((s) => s.reduceMotion) || motion === 'off'
  const ctl = useRef<OrbitImpl>(null)
  const box = useRef<HTMLDivElement>(null)
  const [visible, setVisible] = useState(true)
  useEffect(() => {
    const el = box.current
    if (!el || typeof IntersectionObserver === 'undefined') return
    const io = new IntersectionObserver(([e]) => setVisible(e.isIntersecting), { rootMargin: '120px' })
    io.observe(el)
    return () => io.disconnect()
  }, [])
  return (
    <div ref={box} className="relative overflow-hidden rounded-xl border border-border" style={{ height: full ? full.h : height, background: 'radial-gradient(120% 90% at 50% 0%, #1b1450 0%, #0a0929 55%, #05051a 100%)' }}>
      {visible ? (
        <Canvas
          flat
          frameloop="demand"
          dpr={[1.5, 2]}
          camera={{ position: camera, fov: 42, near: 0.1, far: 200 }}
          gl={{ antialias: true, alpha: true, powerPreference: "high-performance" }}
          aria-label="Interactive 3D chart"
        >
          <ambientLight intensity={0.7} />
          <directionalLight position={[6, 9, 5]} intensity={0.75} />
          <directionalLight position={[-6, 4, -4]} intensity={0.3} />
          <fog attach="fog" args={['#05051a', 18, 46]} />
          {children}
          <OrbitControls
            ref={ctl as never}
            makeDefault
            enableDamping
            dampingFactor={0.09}
            target={target}
            minDistance={3}
            maxDistance={28}
            maxPolarAngle={Math.PI / 2.02}
            autoRotate={autoRotate && !reduce}
            autoRotateSpeed={0.7}
          />
        </Canvas>
      ) : null}
      <button
        type="button"
        onClick={() => ctl.current?.reset()}
        className="absolute end-2 top-2 inline-flex items-center gap-1 rounded-lg border border-border bg-surface/80 px-2 py-1 text-[11px] font-semibold text-gray-600 backdrop-blur hover:text-gray-900"
        title="Reset the view"
        aria-label="Reset the 3D view"
      >
        <RotateCcw className="h-3 w-3" aria-hidden /> Reset view
      </button>
      <span className="pointer-events-none absolute bottom-1.5 start-2 text-[10px]" style={{ color: "#94a3b8" }}>{hint}</span>
    </div>
  )
}
