import { useEffect, useLayoutEffect, useMemo, useRef } from 'react'
import { useFrame } from '@react-three/fiber'
import * as THREE from 'three'
import type { TopoLevel } from './HubTopology'
import { glowTex } from './HubCosmos3D'
import { compose, rng } from './worldGen'
import { coreColor, type SPal } from './worldStations'

// Kit-built detail for the three stations: hanging machinery under the platform, a lit rim, hull greebles (tanks, vents, panels), blinking
// antennas, conduits and little orbiting drones. All in the station's local units (platform radius is about 1).

const cyl = (rt: number, rb: number, h: number, seg = 10) => new THREE.CylinderGeometry(rt, rb, h, seg)

export function StationDetail({ pal, level, reduce, seed = 1, big = false }: { pal: SPal; level: TopoLevel; reduce: boolean; seed?: number; big?: boolean }) {
  const lit = coreColor(pal, level), dim = level === 'idle'
  const { under, top, rimN } = useMemo(() => {
    const r = rng(seed * 131 + 7), U: Parameters<typeof compose>[0] = [], Tp: Parameters<typeof compose>[0] = []
    // hanging core: stacked drums, ribs, a tapering keel
    U.push({ g: cyl(0.58, 0.46, 0.34, 18), c: pal.hull, p: [0, -0.95, 0] }, { g: cyl(0.46, 0.34, 0.3, 18), c: pal.trim, p: [0, -1.25, 0] }, { g: cyl(0.34, 0.2, 0.34, 14), c: pal.hull, p: [0, -1.55, 0] }, { g: new THREE.ConeGeometry(0.2, 0.5, 12), c: pal.trim, p: [0, -2.0, 0], r: [Math.PI, 0, 0] })
    for (const y of [-0.82, -1.12, -1.42]) U.push({ g: new THREE.TorusGeometry(0.6 - (y + 0.82) * -0.28 * 1, 0.025, 8, 40), c: pal.accent, p: [0, y, 0], r: [Math.PI / 2, 0, 0] })
    for (let i = 0; i < 10; i++) {                                    // pipes and struts from the rim to the keel
      const a = (i / 10) * 6.283 + r() * 0.2, L = 0.9 + r() * 0.35, x0 = Math.cos(a) * 0.82, z0 = Math.sin(a) * 0.82, x1 = Math.cos(a) * 0.3, z1 = Math.sin(a) * 0.3
      const mx = (x0 + x1) / 2, mz = (z0 + z1) / 2, dx = x1 - x0, dz = z1 - z0, tilt = Math.atan2(Math.hypot(dx, dz), 1.0)
      U.push({ g: cyl(0.018, 0.026, L, 6), c: i % 2 ? pal.trim : pal.hull, p: [mx, -0.7, mz], r: [Math.sin(a) * tilt * 0.9, 0, -Math.cos(a) * tilt * 0.9] })
    }
    for (let i = 0; i < 14; i++) { const a = r() * 6.283, d = 0.3 + r() * 0.5, h = 0.12 + r() * 0.34; U.push({ g: cyl(0.025 + r() * 0.03, 0.03 + r() * 0.03, h, 6), c: pal.trim, p: [Math.cos(a) * d, -0.62 - h / 2, Math.sin(a) * d] }) }   // dangling machinery
    // top-side greebles between the hull body and the rim
    const n = big ? 70 : 46
    for (let i = 0; i < n; i++) {
      const a = r() * 6.283, d = 0.5 + r() * 0.42, w = 0.035 + r() * 0.07, h = 0.03 + r() * 0.11, x = Math.cos(a) * d, z = Math.sin(a) * d, k = r()
      if (k < 0.45) Tp.push({ g: new THREE.BoxGeometry(w * 1.6, h, w * 1.2), c: k < 0.2 ? pal.hull : pal.trim, p: [x, h / 2, z], r: [0, -a, 0] })
      else if (k < 0.8) Tp.push({ g: cyl(w * 0.7, w * 0.8, h * 1.4, 8), c: pal.trim, p: [x, h * 0.7, z] }, { g: cyl(w * 0.5, w * 0.5, 0.012, 8), c: pal.accent, p: [x, h * 1.4 + 0.006, z] })
      else Tp.push({ g: new THREE.CylinderGeometry(0.004, 0.006, h * 4, 4), c: pal.accent, p: [x, h * 2, z] })
    }
    for (let i = 0; i < 6; i++) { const a = (i / 6) * 6.283 + 0.3; Tp.push({ g: new THREE.BoxGeometry(0.05, 0.09, 0.16), c: pal.hull, p: [Math.cos(a) * 0.97, 0.05, Math.sin(a) * 0.97], r: [0, -a, 0] }) }   // rim bastions
    return { under: compose(U), top: compose(Tp), rimN: big ? 120 : 84 }
  }, [pal, seed, big])
  const mat = useMemo(() => new THREE.MeshStandardMaterial({ vertexColors: true, roughness: 0.42, metalness: 0.65 }), [])
  useEffect(() => () => { under.dispose(); top.dispose(); mat.dispose() }, [under, top, mat])

  // lit rim windows (one draw call)
  const rim = useRef<THREE.InstancedMesh>(null)
  useLayoutEffect(() => {
    const m = rim.current; if (!m) return; const r = rng(seed * 17 + 3), o = new THREE.Object3D(), c = new THREE.Color(), cols = [pal.glow, pal.accent, pal.glass, '#ffffff']
    for (let i = 0; i < rimN; i++) {
      const a = (i / rimN) * 6.283, row = i % 2, rr = row ? 0.97 : 0.9, y = row ? 0.075 : 0.02
      o.position.set(Math.cos(a) * rr, y, Math.sin(a) * rr); o.rotation.set(0, -a, 0); o.scale.set(1, 1, 1); o.updateMatrix(); m.setMatrixAt(i, o.matrix)
      c.set(r() < 0.18 ? '#ffd27a' : cols[Math.floor(r() * cols.length)]); if (dim) c.multiplyScalar(0.25); m.setColorAt(i, c)
    }
    m.instanceMatrix.needsUpdate = true; if (m.instanceColor) m.instanceColor.needsUpdate = true
  }, [pal, rimN, seed, dim])

  // blinking antenna lights, drones
  const blink = useRef<(THREE.Mesh | null)[]>([]), drones = useRef<(THREE.Group | null)[]>([])
  const ant = useMemo(() => { const r = rng(seed * 5 + 2); return Array.from({ length: 4 }, (_, i) => ({ a: (i / 4) * 6.283 + 0.7, h: 0.35 + r() * 0.4, ph: r() * 6 })) }, [seed])
  const dr = useMemo(() => { const r = rng(seed * 9 + 4); return Array.from({ length: big ? 5 : 3 }, (_, i) => ({ R: 1.35 + r() * 0.9, y: 0.15 + r() * 0.8, sp: (0.18 + r() * 0.22) * (i % 2 ? -1 : 1), ph: r() * 6.28, s: 0.05 + r() * 0.03 })) }, [seed, big])
  useFrame(({ clock }) => {
    const t = reduce ? 0 : clock.elapsedTime
    blink.current.forEach((m, i) => { if (m) (m.material as THREE.MeshBasicMaterial).color.setScalar(dim ? 0.2 : 0.35 + 0.65 * (Math.sin(t * 3 + ant[i].ph) > 0.4 ? 1 : 0.1)) })
    drones.current.forEach((g, i) => { const d = dr[i]; if (g && d) { const a = t * d.sp + d.ph; g.position.set(Math.cos(a) * d.R, d.y + Math.sin(t * 1.2 + d.ph) * 0.05, Math.sin(a) * d.R); g.rotation.y = -a + (d.sp > 0 ? Math.PI : 0) } })
  })
  return (
    <group>
      <group scale={[1, 0.5, 1]}>
      <mesh geometry={under} material={mat} />
      <mesh geometry={top} material={mat} />
      <instancedMesh ref={rim} args={[undefined as unknown as THREE.BufferGeometry, undefined as unknown as THREE.Material, rimN]} frustumCulled={false}>
        <boxGeometry args={[0.05, 0.022, 0.028]} /><meshBasicMaterial toneMapped={false} />
      </instancedMesh>
      {/* keel engine glow */}
      <mesh position={[0, -2.28, 0]}><sphereGeometry args={[0.1, 14, 10]} /><meshBasicMaterial color={lit} toneMapped={false} /></mesh>
      <sprite position={[0, -2.28, 0]} scale={[1.7, 1.7, 1]}><spriteMaterial map={glowTex()} color={lit} transparent opacity={dim ? 0.25 : 0.85} depthWrite={false} blending={THREE.AdditiveBlending} toneMapped={false} /></sprite>
      </group>
      {ant.map((a, i) => (
        <group key={i} position={[Math.cos(a.a) * 0.86, 0.04, Math.sin(a.a) * 0.86]}>
          <mesh position={[0, a.h / 2, 0]}><cylinderGeometry args={[0.007, 0.012, a.h, 5]} /><meshStandardMaterial color={pal.trim} metalness={0.8} roughness={0.4} /></mesh>
          <mesh ref={(el) => { blink.current[i] = el }} position={[0, a.h + 0.02, 0]}><sphereGeometry args={[0.022, 8, 6]} /><meshBasicMaterial color="#ff4040" toneMapped={false} /></mesh>
        </group>
      ))}
      {dr.map((d, i) => (
        <group key={i} ref={(el) => { drones.current[i] = el }} scale={d.s / 0.06}>
          <mesh scale={[1.4, 0.55, 0.8]}><sphereGeometry args={[0.06, 14, 10]} /><meshStandardMaterial color={pal.hull} metalness={0.7} roughness={0.35} /></mesh>
          <mesh position={[0.07, 0.005, 0]}><sphereGeometry args={[0.022, 8, 6]} /><meshBasicMaterial color={pal.accent} toneMapped={false} /></mesh>
          <mesh position={[-0.02, 0.0, 0.07]} scale={[1, 0.15, 0.7]}><sphereGeometry args={[0.04, 8, 6]} /><meshStandardMaterial color={pal.trim} metalness={0.7} roughness={0.4} /></mesh>
          <mesh position={[-0.02, 0.0, -0.07]} scale={[1, 0.15, 0.7]}><sphereGeometry args={[0.04, 8, 6]} /><meshStandardMaterial color={pal.trim} metalness={0.7} roughness={0.4} /></mesh>
          <sprite position={[-0.1, 0, 0]} scale={[0.22, 0.22, 1]}><spriteMaterial map={glowTex()} color={lit} transparent opacity={0.9} depthWrite={false} blending={THREE.AdditiveBlending} toneMapped={false} /></sprite>
        </group>
      ))}
    </group>
  )
}
