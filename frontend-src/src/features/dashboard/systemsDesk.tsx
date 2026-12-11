import { useEffect, useLayoutEffect, useMemo, useRef } from 'react'
import { useFrame } from '@react-three/fiber'
import { MeshReflectorMaterial } from '@react-three/drei'
import * as THREE from 'three'
import { glowTex, rng } from './HubCosmos3D'

// "Computer Systems" as a desk: your PC (monitor with the Market Simulator logo, tower PC with a glowing fan ring, RGB keyboard and mouse) on a glossy
// desk on the left, the Hub Server on a glowing plinth on the right, an orange "Send Order" stream and a green "Response" stream between them.
// Around you (360 degrees) there is only soft colour and out-of-focus city lights, so turning the view stays smooth. Decoration has a FIXED size.

const Metal = ({ c = '#10172a', m = 0.8, r = 0.3 }: { c?: string; m?: number; r?: number }) => <meshStandardMaterial color={c} metalness={m} roughness={r} />
const Glow = ({ c, k = 2.4 }: { c: string; k?: number }) => <meshStandardMaterial color={c} emissive={c} emissiveIntensity={k} toneMapped={false} />
function Halo({ c, s, o = 0.5, pos = [0, 0, 0] as [number, number, number] }: { c: string; s: number; o?: number; pos?: [number, number, number] }) {
  return <sprite position={pos} scale={[s, s, 1]}><spriteMaterial map={glowTex()} color={c} transparent opacity={o} depthWrite={false} blending={THREE.AdditiveBlending} toneMapped={false} /></sprite>
}

// ------------------------------------------------------------------ desk
/** The glossy desk. On a high tier it really mirrors the objects on it; otherwise it is a polished dark surface. Neon edge strips run along its borders. */
export function Desk({ light, reflect }: { light: boolean; reflect: boolean }) {
  const col = light ? '#c9d6e6' : '#0b1020'
  return (
    <group>
      <mesh rotation={[-Math.PI / 2, 0, 0]} position={[0, 0, 2]}>
        <planeGeometry args={[130, 62]} />
        {reflect
          ? <MeshReflectorMaterial color={col} metalness={0.7} roughness={0.55} blur={[260, 80]} mixBlur={1} mixStrength={light ? 0.7 : 1.5} mirror={0.7} resolution={512} depthScale={0.4} minDepthThreshold={0.6} maxDepthThreshold={1.3} />
          : <meshStandardMaterial color={col} metalness={0.8} roughness={0.22} />}
      </mesh>
      <mesh position={[0, -0.7, 2]}><boxGeometry args={[130, 1.4, 62]} /><Metal c={light ? '#9fb0c6' : '#070b16'} /></mesh>
      <mesh position={[0, 0.03, 33]}><boxGeometry args={[130, 0.14, 0.3]} /><Glow c="#38bdf8" k={2.4} /></mesh>
      <mesh position={[0, 0.03, -29]}><boxGeometry args={[130, 0.14, 0.3]} /><Glow c="#ff9d2e" k={2} /></mesh>
      {[-65, 65].map((x) => <mesh key={x} position={[x, 0.03, 2]}><boxGeometry args={[0.3, 0.14, 62]} /><Glow c="#a78bfa" k={2} /></mesh>)}
    </group>
  )
}

// ------------------------------------------------------------------ monitor
function screenTexture() {
  const c = document.createElement('canvas'); c.width = 1024; c.height = 576
  const g = c.getContext('2d')!
  const bg = g.createLinearGradient(0, 0, 1024, 576); bg.addColorStop(0, '#120a3a'); bg.addColorStop(0.55, '#2b1a8a'); bg.addColorStop(1, '#2a6af0')
  g.fillStyle = bg; g.fillRect(0, 0, 1024, 576)
  g.globalAlpha = 0.35; g.fillStyle = '#7fb4ff'; g.beginPath(); g.moveTo(0, 576); g.bezierCurveTo(260, 470, 520, 560, 1024, 380); g.lineTo(1024, 576); g.closePath(); g.fill(); g.globalAlpha = 1
  // logo: rising bars with a swoosh and an arrow
  const bars = [[372, 330, 54], [440, 296, 88], [508, 262, 122], [576, 214, 170]]
  bars.forEach(([x, y, h], i) => { const gr = g.createLinearGradient(0, y, 0, y + h); gr.addColorStop(0, i % 2 ? '#7fe3ff' : '#38bdf8'); gr.addColorStop(1, '#2563eb'); g.fillStyle = gr; g.fillRect(x, y + 66, 50, h) })
  g.strokeStyle = '#ff9d2e'; g.lineWidth = 12; g.lineCap = 'round'; g.beginPath(); g.moveTo(340, 360); g.quadraticCurveTo(470, 420, 640, 250); g.stroke()
  g.strokeStyle = '#ffd08a'; g.beginPath(); g.moveTo(618, 226); g.lineTo(650, 212); g.lineTo(640, 250); g.stroke()
  g.fillStyle = '#ffffff'; g.font = 'bold 76px system-ui, sans-serif'; g.textAlign = 'center'; g.fillText('Market Simulator', 512, 470)
  const t = new THREE.CanvasTexture(c); t.colorSpace = THREE.SRGBColorSpace; t.anisotropy = 8
  return t
}
export function Monitor({ pos }: { pos: [number, number, number] }) {
  const tex = useMemo(() => screenTexture(), [])
  useEffect(() => () => tex.dispose(), [tex])
  return (
    <group position={pos} rotation={[0, 0.14, 0]}>
      <mesh position={[0, 0.5, 0]}><cylinderGeometry args={[4.2, 4.6, 0.7, 40]} /><Metal c="#0d1322" /></mesh>
      <mesh position={[0, 3.6, -0.6]}><boxGeometry args={[1.1, 6.4, 0.7]} /><Metal c="#0d1322" /></mesh>
      <group position={[0, 10, 0]} rotation={[-0.04, 0, 0]}>
        <mesh><boxGeometry args={[19.4, 11.4, 0.7]} /><Metal c="#06080f" m={0.6} r={0.35} /></mesh>
        <mesh position={[0, 0, 0.37]}><planeGeometry args={[18.6, 10.46]} /><meshBasicMaterial map={tex} toneMapped={false} /></mesh>
        <mesh position={[0, -5.45, 0.38]}><circleGeometry args={[0.16, 14]} /><Glow c="#e6ecff" k={1.2} /></mesh>
        <Halo c="#5a6bff" s={36} o={0.22} pos={[0, 0, 1.5]} />
      </group>
      <pointLight position={[0, 8, 8]} color="#6a7bff" intensity={260} distance={34} decay={2} />
    </group>
  )
}

// ------------------------------------------------------------------ tower PC
export function TowerPC({ pos, reduce }: { pos: [number, number, number]; reduce: boolean }) {
  const blades = useRef<THREE.Group>(null), small = useRef<THREE.Group>(null)
  useFrame((_, dt) => { if (reduce) return; if (blades.current) blades.current.rotation.z += dt * 3; if (small.current) small.current.rotation.z -= dt * 4 })
  return (
    <group position={pos} rotation={[0, 0.3, 0]}>
      <mesh position={[0, 6.4, 0]}><boxGeometry args={[6, 12.8, 10.4]} /><Metal c="#0c1220" m={0.7} r={0.35} /></mesh>
      <mesh position={[3.05, 6.4, 0]}><boxGeometry args={[0.12, 12, 9.6]} /><meshPhysicalMaterial color="#1a2a55" transparent opacity={0.55} roughness={0.08} metalness={0.2} /></mesh>
      <mesh position={[3.12, 6.4, 4.7]}><boxGeometry args={[0.1, 11.4, 0.3]} /><Glow c="#8a5cff" k={2.8} /></mesh>
      {/* big fan with a glowing ring */}
      <group position={[3.14, 8.6, 0]} rotation={[0, Math.PI / 2, 0]}>
        <mesh><torusGeometry args={[2.5, 0.2, 10, 56]} /><Glow c="#b36bff" k={3} /></mesh>
        <mesh position={[0, 0, -0.05]}><circleGeometry args={[2.3, 40]} /><meshBasicMaterial color="#0a0f20" /></mesh>
        <group ref={blades}>{[0, 1, 2, 3, 4, 5, 6].map((i) => <mesh key={i} rotation={[0, 0, (i / 7) * 6.2832]} position={[Math.cos((i / 7) * 6.2832) * 1.1, Math.sin((i / 7) * 6.2832) * 1.1, 0.02]}><boxGeometry args={[1.5, 0.7, 0.05]} /><Metal c="#6b4cc9" m={0.3} r={0.5} /></mesh>)}</group>
        <mesh position={[0, 0, 0.05]}><circleGeometry args={[0.5, 20]} /><Glow c="#e0c8ff" k={2} /></mesh>
      </group>
      <group position={[3.14, 3.4, 0]} rotation={[0, Math.PI / 2, 0]}>
        <mesh><torusGeometry args={[1.5, 0.12, 8, 40]} /><Glow c="#38bdf8" k={2.8} /></mesh>
        <group ref={small}>{[0, 1, 2, 3, 4].map((i) => <mesh key={i} rotation={[0, 0, (i / 5) * 6.2832]} position={[Math.cos((i / 5) * 6.2832) * 0.7, Math.sin((i / 5) * 6.2832) * 0.7, 0.02]}><boxGeometry args={[1, 0.5, 0.05]} /><Metal c="#2a6bd0" m={0.3} r={0.5} /></mesh>)}</group>
      </group>
      <Halo c="#8a5cff" s={20} o={0.25} pos={[4, 6.4, 0]} />
      <pointLight position={[6, 6, 2]} color="#8a5cff" intensity={200} distance={22} decay={2} />
    </group>
  )
}

// ------------------------------------------------------------------ keyboard and mouse
export function Keyboard({ pos }: { pos: [number, number, number] }) {
  const keys = useRef<THREE.InstancedMesh>(null), lamps = useRef<THREE.InstancedMesh>(null)
  const COLS = 15, ROWS = 5
  useLayoutEffect(() => {
    const o = new THREE.Object3D(), c = new THREE.Color()
    for (let r = 0; r < ROWS; r++) for (let k = 0; k < COLS; k++) {
      const id = r * COLS + k, x = (k - (COLS - 1) / 2) * 1.02, z = (r - (ROWS - 1) / 2) * 0.98
      o.position.set(x, 0.55, z); o.scale.set(0.84, 0.32, 0.84); o.updateMatrix(); keys.current?.setMatrixAt(id, o.matrix); keys.current?.setColorAt(id, c.set((r + k) % 7 === 0 ? '#1c2c4c' : '#111a2e'))
      o.position.set(x, 0.72, z + 0.18); o.scale.set(0.46, 0.03, 0.08); o.updateMatrix(); lamps.current?.setMatrixAt(id, o.matrix); lamps.current?.setColorAt(id, c.set('#38bdf8').multiplyScalar(1.1 + ((r * 7 + k * 3) % 5) * 0.12))
    }
    for (const m of [keys.current, lamps.current]) if (m) { m.instanceMatrix.needsUpdate = true; if (m.instanceColor) m.instanceColor.needsUpdate = true }
  }, [])
  return (
    <group position={pos} rotation={[0, 0.06, 0]}>
      <mesh position={[0, 0.04, 0]}><boxGeometry args={[30, 0.1, 13]} /><Metal c="#0a1020" m={0.3} r={0.7} /></mesh>
      <group position={[0, 0.2, 0]} rotation={[0.06, 0, 0]}>
        <mesh position={[0, 0.25, 0]}><boxGeometry args={[16.2, 0.5, 5.9]} /><Metal c="#080c18" /></mesh>
        <mesh position={[0, 0.02, 3.02]}><boxGeometry args={[16.2, 0.08, 0.1]} /><Glow c="#38bdf8" k={2.4} /></mesh>
        <instancedMesh ref={keys} args={[undefined, undefined, COLS * ROWS]} frustumCulled={false}><boxGeometry args={[1, 1, 1]} /><meshStandardMaterial color="#ffffff" metalness={0.4} roughness={0.5} /></instancedMesh>
        <instancedMesh ref={lamps} args={[undefined, undefined, COLS * ROWS]} frustumCulled={false}><boxGeometry args={[1, 1, 1]} /><meshBasicMaterial toneMapped={false} /></instancedMesh>
      </group>
      <group position={[12.4, 0.4, 0.8]} rotation={[0, -0.3, 0]}>
        <mesh scale={[1.25, 0.6, 2.1]}><sphereGeometry args={[1, 28, 18]} /><Metal c="#0b0f1c" m={0.5} r={0.35} /></mesh>
        <mesh position={[0, 0.5, -1.2]}><boxGeometry args={[0.12, 0.1, 1.2]} /><Glow c="#38bdf8" k={2.6} /></mesh>
        <mesh position={[0, -0.25, 0]} rotation={[Math.PI / 2, 0, 0]}><torusGeometry args={[1.35, 0.05, 6, 30]} /><Glow c="#38bdf8" k={2.4} /></mesh>
      </group>
    </group>
  )
}

// ------------------------------------------------------------------ hub plinth and orbiting rings
export function Plinth({ r = 11, tone }: { r?: number; tone: string }) {
  return (
    <group>
      <mesh position={[0, 0.5, 0]}><cylinderGeometry args={[r, r * 1.04, 1, 72]} /><Metal c="#121a30" /></mesh>
      <mesh position={[0, 1.2, 0]}><cylinderGeometry args={[r * 0.84, r * 0.9, 0.8, 72]} /><Metal c="#0e1528" /></mesh>
      <mesh position={[0, 1.02, 0]} rotation={[Math.PI / 2, 0, 0]}><torusGeometry args={[r * 1.0, 0.12, 8, 120]} /><Glow c={tone} k={3} /></mesh>
      <mesh position={[0, 1.62, 0]} rotation={[Math.PI / 2, 0, 0]}><torusGeometry args={[r * 0.86, 0.1, 8, 120]} /><Glow c="#ff9d2e" k={2.8} /></mesh>
      <mesh position={[0, 0.06, 0]} rotation={[Math.PI / 2, 0, 0]}><torusGeometry args={[r * 1.1, 0.07, 8, 120]} /><Glow c="#a78bfa" k={2.2} /></mesh>
      <Halo c={tone} s={r * 2.6} o={0.25} pos={[0, 1.2, 0]} />
    </group>
  )
}
/** Two thin glowing rings that circle the hub tower, tilted, turning at different speeds. */
export function Orbiters({ y, reduce, tone }: { y: number; reduce: boolean; tone: string }) {
  const a = useRef<THREE.Group>(null), b = useRef<THREE.Group>(null)
  useFrame((_, dt) => { if (reduce) return; if (a.current) a.current.rotation.y += dt * 0.5; if (b.current) b.current.rotation.y -= dt * 0.35 })
  return (
    <group position={[0, y, 0]}>
      <group ref={a} rotation={[0.35, 0, 0.2]}><mesh rotation={[Math.PI / 2, 0, 0]}><torusGeometry args={[8.2, 0.07, 8, 120]} /><Glow c={tone} k={3} /></mesh><mesh position={[8.2, 0, 0]}><sphereGeometry args={[0.28, 12, 10]} /><Glow c="#ffffff" k={3} /></mesh></group>
      <group ref={b} rotation={[-0.25, 0, -0.3]}><mesh rotation={[Math.PI / 2, 0, 0]}><torusGeometry args={[9.4, 0.06, 8, 120]} /><Glow c="#ff9d2e" k={2.6} /></mesh><mesh position={[-9.4, 0, 0]}><sphereGeometry args={[0.24, 12, 10]} /><Glow c="#ffd9a0" k={3} /></mesh></group>
    </group>
  )
}
/** A port on the hub's left side where a stream plugs in: a lit ring around a dark socket. */
export function Port({ pos, color }: { pos: [number, number, number]; color: string }) {
  return (
    <group position={pos} rotation={[0, -Math.PI / 2, 0]}>
      <mesh><torusGeometry args={[1.0, 0.16, 10, 40]} /><Glow c={color} k={3.2} /></mesh>
      <mesh position={[0, 0, 0.05]}><circleGeometry args={[0.9, 30]} /><meshBasicMaterial color="#05070d" /></mesh>
      <mesh position={[0, 0, 0.1]}><circleGeometry args={[0.4, 20]} /><Glow c={color} k={1.8} /></mesh>
      <Halo c={color} s={5} o={0.5} pos={[0, 0, 0.5]} />
    </group>
  )
}

// ------------------------------------------------------------------ surroundings: soft colour only
/** Out-of-focus city lights as soft glowing discs all around (no shapes, no edges), so turning 360 degrees stays smooth. */
export function Bokeh({ light }: { light: boolean }) {
  const items = useMemo(() => { const r = rng(91); const cols = light ? ['#ffe2b0', '#cfe6ff', '#ffffff', '#ffd0a0'] : ['#ff9a5a', '#ff6aa0', '#5a8aff', '#7affd0', '#c07aff', '#ffc27a']; return Array.from({ length: 80 }, () => { const a = r() * 6.2832, d = 140 + r() * 160; return { x: Math.cos(a) * d, z: Math.sin(a) * d, y: -10 + r() * 90, s: 10 + r() * 34, c: cols[Math.floor(r() * cols.length)], o: 0.2 + r() * 0.3 } }) }, [light])
  return <>{items.map((b, i) => <sprite key={i} position={[b.x, b.y, b.z]} scale={[b.s, b.s, 1]}><spriteMaterial map={glowTex()} color={b.c} transparent opacity={light ? b.o * 0.7 : b.o} depthWrite={false} fog={false} toneMapped={false} blending={THREE.AdditiveBlending} /></sprite>)}</>
}

export function Plant({ pos, s = 1 }: { pos: [number, number, number]; s?: number }) {
  const leaves = useMemo(() => { const r = rng(Math.round(pos[0]) + 7); return Array.from({ length: 11 }, (_, i) => ({ a: (i / 11) * 6.2832 + r() * 0.4, tilt: 0.35 + r() * 0.7, len: 2.6 + r() * 2.2 })) }, [pos])
  return (
    <group position={pos} scale={s}>
      <mesh position={[0, 1.4, 0]}><cylinderGeometry args={[1.5, 1.1, 2.8, 20]} /><Metal c="#1b2238" m={0.3} r={0.6} /></mesh>
      {leaves.map((l, i) => <group key={i} rotation={[0, l.a, 0]}><mesh position={[0.9 + l.len * 0.35, 3.2 + l.len * 0.5, 0]} rotation={[0, 0, -l.tilt - 0.3]} scale={[l.len, 0.12, 0.9]}><sphereGeometry args={[1, 12, 8]} /><meshStandardMaterial color="#2c8a4a" emissive="#0c3a1c" emissiveIntensity={0.7} roughness={0.7} /></mesh></group>)}
    </group>
  )
}
