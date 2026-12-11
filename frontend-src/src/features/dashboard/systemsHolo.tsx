import { useEffect, useLayoutEffect, useMemo, useRef } from 'react'
import { useFrame } from '@react-three/fiber'
import { MeshReflectorMaterial } from '@react-three/drei'
import * as THREE from 'three'
import type { TopoLevel } from './HubTopology'
import { glowTex, rng } from './HubCosmos3D'
import { circuitTextures } from './systemsFloat'
import { NODE_TONE } from './systemsParts'

// The look of the concept picture: glass hologram discs with light beams, a hexagonal server tower, a dark neon city all around (the same in every
// direction, so turning 360 degrees stays smooth) and a glossy circuit floor that mirrors the scene on strong machines.

export const FLOOR_Y = -28
const Metal = ({ c = '#0b1326', m = 0.85, r = 0.25 }: { c?: string; m?: number; r?: number }) => <meshStandardMaterial color={c} metalness={m} roughness={r} />
const Glow = ({ c, k = 2.6 }: { c: string; k?: number }) => <meshStandardMaterial color={c} emissive={c} emissiveIntensity={k} toneMapped={false} />
const Add = ({ c, o, side = THREE.DoubleSide }: { c: string; o: number; side?: THREE.Side }) => <meshBasicMaterial color={c} transparent opacity={o} depthWrite={false} blending={THREE.AdditiveBlending} side={side} toneMapped={false} fog={false} />

/** A glass hologram disc: circuit top, glowing rims, turning light arcs, and a beam of light down to the floor. */
export function HoloDisc({ r, tone, light, seed, reduce }: { r: number; tone: string; light: boolean; seed: number; reduce: boolean }) {
  const [map, em] = useMemo(() => circuitTextures(light, seed, 0.6, 512), [light, seed])
  const tm = useMemo(() => { const a = map.clone(), b = em.clone(); a.repeat.set(r / 11, r / 11); b.repeat.set(r / 11, r / 11); return [a, b] as const }, [map, em, r])
  const arcs = useRef<THREE.Group>(null)
  useFrame((_, dt) => { if (!reduce && arcs.current) arcs.current.rotation.y += dt * 0.35 })
  const H = -FLOOR_Y - 3
  return (
    <group>
      <mesh position={[0, -0.3, 0]}><cylinderGeometry args={[r, r * 1.03, 0.6, 96]} /><Metal c={light ? '#9fb4cf' : '#0a1630'} /></mesh>
      <mesh position={[0, 0.02, 0]} rotation={[-Math.PI / 2, 0, 0]}><circleGeometry args={[r * 0.97, 96]} /><meshStandardMaterial map={tm[0]} emissiveMap={tm[1]} emissive="#ffffff" emissiveIntensity={light ? 0 : 1.6} metalness={0.5} roughness={0.35} /></mesh>
      <mesh position={[0, -0.95, 0]}><cylinderGeometry args={[r * 1.07, r * 1.1, 0.7, 96, 1, true]} /><meshBasicMaterial color={tone} transparent opacity={light ? 0.35 : 0.22} depthWrite={false} side={THREE.DoubleSide} toneMapped={false} /></mesh>
      <mesh position={[0, 0.08, 0]} rotation={[Math.PI / 2, 0, 0]}><torusGeometry args={[r * 0.99, 0.2, 10, 160]} /><Glow c={tone} k={3.2} /></mesh>
      <mesh position={[0, 0.06, 0]} rotation={[Math.PI / 2, 0, 0]}><torusGeometry args={[r * 0.74, 0.07, 8, 140]} /><Glow c="#a78bfa" k={2.4} /></mesh>
      <mesh position={[0, -0.6, 0]} rotation={[Math.PI / 2, 0, 0]}><torusGeometry args={[r * 1.1, 0.1, 8, 160]} /><Glow c="#ff9d2e" k={2.4} /></mesh>
      <mesh position={[0, -1.4, 0]} rotation={[Math.PI / 2, 0, 0]}><torusGeometry args={[r * 1.0, 0.07, 8, 160]} /><Glow c="#a78bfa" k={2.2} /></mesh>
      <group ref={arcs} position={[0, -0.3, 0]}>{[0, 2.1, 4.2].map((a) => <mesh key={a} rotation={[Math.PI / 2, 0, a]}><torusGeometry args={[r * 1.22, 0.08, 6, 80, 1.3]} /><Glow c={tone} k={3} /></mesh>)}</group>
      <mesh position={[0, -2.6, 0]}><cylinderGeometry args={[r * 0.6, r * 0.28, 2.4, 64]} /><Metal c={light ? '#8aa0bb' : '#0a1122'} /></mesh>
      <mesh position={[0, -1.5, 0]} rotation={[Math.PI / 2, 0, 0]}><torusGeometry args={[r * 0.58, 0.07, 6, 90]} /><Glow c={tone} k={2.8} /></mesh>
      <mesh position={[0, -3.8 - H / 2, 0]}><cylinderGeometry args={[r * 0.3, r * 0.62, H, 40, 1, true]} /><Add c={tone} o={light ? 0.1 : 0.17} /></mesh>
      <mesh position={[0, -3.8 - H / 2, 0]}><cylinderGeometry args={[r * 0.14, r * 0.28, H, 28, 1, true]} /><Add c="#ffffff" o={light ? 0.08 : 0.2} /></mesh>
      <mesh position={[0, FLOOR_Y + 0.15, 0]} rotation={[-Math.PI / 2, 0, 0]}><ringGeometry args={[r * 0.5, r * 0.64, 64]} /><Add c={tone} o={0.55} side={THREE.FrontSide} /></mesh>
      <mesh position={[0, FLOOR_Y + 0.12, 0]} rotation={[-Math.PI / 2, 0, 0]}><ringGeometry args={[r * 0.9, r * 0.94, 64]} /><Add c="#a78bfa" o={0.45} side={THREE.FrontSide} /></mesh>
      <sprite position={[0, FLOOR_Y + 1, 0]} scale={[r * 3.2, r * 3.2, 1]}><spriteMaterial map={glowTex()} color={tone} transparent opacity={0.4} depthWrite={false} blending={THREE.AdditiveBlending} toneMapped={false} /></sprite>
    </group>
  )
}

// ------------------------------------------------------------------ hexagonal server tower
function rackTexture() {
  const c = document.createElement('canvas'); c.width = 256; c.height = 512; const g = c.getContext('2d')!
  g.fillStyle = '#0a1226'; g.fillRect(0, 0, 256, 512)
  const r = rng(12)
  for (let i = 0; i < 12; i++) {
    const y = 14 + i * 40
    g.fillStyle = '#0f1d3c'; g.fillRect(14, y, 228, 32); g.strokeStyle = '#2a7bc0'; g.lineWidth = 2; g.strokeRect(14, y, 228, 32)
    for (let k = 0; k < 9; k++) { g.fillStyle = '#16294f'; g.fillRect(24 + k * 14, y + 7, 10, 18) }
    for (let k = 0; k < 4; k++) { g.fillStyle = r() < 0.7 ? '#38bdf8' : r() < 0.5 ? '#22e07a' : '#ff9d2e'; g.fillRect(170 + k * 16, y + 12, 8, 8) }
  }
  const t = new THREE.CanvasTexture(c); t.colorSpace = THREE.SRGBColorSpace; t.anisotropy = 8; t.wrapS = THREE.RepeatWrapping; t.repeat.set(6, 1)
  return t
}
export function HexTower({ h = 22, w = 6.4, level, tone, reduce }: { h?: number; w?: number; level: TopoLevel; tone: string; reduce: boolean }) {
  const tex = useMemo(rackTexture, [])
  useEffect(() => () => tex.dispose(), [tex])
  const lamp = useRef<THREE.Mesh>(null)
  useFrame(({ clock }) => { if (lamp.current && !reduce) (lamp.current.material as THREE.MeshStandardMaterial).emissiveIntensity = 2.6 + Math.sin(clock.elapsedTime * 3) * 1.2 })
  const st = level === 'ok' ? '#22e07a' : NODE_TONE[level]
  const rot = Math.PI / 6
  return (
    <group rotation={[0, rot, 0]}>
      <mesh position={[0, h / 2, 0]}><cylinderGeometry args={[w, w, h, 6, 1]} /><meshStandardMaterial map={tex} emissiveMap={tex} emissive="#ffffff" emissiveIntensity={1.3} metalness={0.6} roughness={0.35} flatShading /></mesh>
      {[0, 1, 2, 3, 4, 5].map((i) => { const a = (i / 6) * 6.2832; return <mesh key={i} position={[Math.sin(a) * w, h / 2, Math.cos(a) * w]}><boxGeometry args={[0.22, h + 0.4, 0.22]} /><Glow c={tone} k={2.6} /></mesh> })}
      {[0, h].map((y, i) => <group key={i}><mesh position={[0, y, 0]}><cylinderGeometry args={[w + 0.7, w + 0.7, 0.8, 6]} /><Metal c="#0c1428" /></mesh><mesh position={[0, y + (i ? 0.45 : -0.45), 0]}><cylinderGeometry args={[w + 0.78, w + 0.78, 0.14, 6]} /><Glow c={tone} k={3} /></mesh></group>)}
      <mesh position={[0, h + 1.6, 0]}><cylinderGeometry args={[0.5, 0.9, 1.4, 6]} /><Metal c="#0c1428" /></mesh>
      <mesh ref={lamp} position={[0, h + 2.9, 0]}><sphereGeometry args={[0.8, 20, 14]} /><meshStandardMaterial color={st} emissive={st} emissiveIntensity={2.6} toneMapped={false} /></mesh>
      <sprite position={[0, h + 2.9, 0]} scale={[7, 7, 1]}><spriteMaterial map={glowTex()} color={st} transparent opacity={0.55} depthWrite={false} blending={THREE.AdditiveBlending} toneMapped={false} /></sprite>
    </group>
  )
}

// ------------------------------------------------------------------ monitor frame + arrow heads
/** A thin glass frame floating behind/around a monitor, with a glowing ring, like the concept picture. */
export function GlassFrame({ w, h, tone }: { w: number; h: number; tone: string }) {
  return (
    <group>
      <mesh><planeGeometry args={[w, h]} /><meshBasicMaterial color={tone} transparent opacity={0.06} depthWrite={false} side={THREE.DoubleSide} toneMapped={false} /></mesh>
      {[[0, h / 2, w, 0.12], [0, -h / 2, w, 0.12], [-w / 2, 0, 0.12, h], [w / 2, 0, 0.12, h]].map(([x, y, a, b], i) => <mesh key={i} position={[x, y, 0]}><boxGeometry args={[a, b, 0.12]} /><Glow c={tone} k={2.4} /></mesh>)}
    </group>
  )
}
/** Arrow head at the end of a stream; points along `dir`. */
export function Arrow({ pos, dir, color, reduce }: { pos: [number, number, number]; dir: [number, number, number]; color: string; reduce: boolean }) {
  const ref = useRef<THREE.Group>(null)
  const q = useMemo(() => new THREE.Quaternion().setFromUnitVectors(new THREE.Vector3(0, 1, 0), new THREE.Vector3(...dir).normalize()), [dir])
  useFrame(({ clock }) => { if (ref.current && !reduce) ref.current.scale.setScalar(1 + Math.sin(clock.elapsedTime * 4) * 0.12) })
  return <group position={pos} quaternion={q}><group ref={ref}><mesh><coneGeometry args={[1.5, 3.4, 4]} /><Glow c={color} k={3} /></mesh></group></group>
}

// ------------------------------------------------------------------ the space around: a huge circuit-board dome, same pattern as the floor
export function CircuitDome({ light }: { light: boolean }) {
  const [map, em] = useMemo(() => circuitTextures(light, 123, 0.3, 1024), [light])
  const tm = useMemo(() => { const a = map.clone(), b = em.clone(); a.repeat.set(8, 4); b.repeat.set(8, 4); return [a, b] as const }, [map, em])
  return (
    <group position={[0, FLOOR_Y, 0]}>
      <mesh><sphereGeometry args={[1000, 64, 32, 0, 6.2832, 0, 1.5708]} /><meshBasicMaterial map={tm[0]} color={light ? '#ffffff' : '#46557a'} side={THREE.BackSide} fog={false} toneMapped={false} /></mesh>
      {!light && <mesh><sphereGeometry args={[995, 64, 32, 0, 6.2832, 0, 1.5708]} /><meshBasicMaterial map={tm[1]} transparent opacity={0.45} depthWrite={false} blending={THREE.AdditiveBlending} side={THREE.BackSide} fog={false} toneMapped={false} /></mesh>}
    </group>
  )
}

/** The floor uses the SAME sparse circuit pattern as the space around it (mirror on high tier only). */
export function GlossFloor({ light, reflect }: { light: boolean; reflect: boolean }) {
  const [map, em] = useMemo(() => circuitTextures(light, 123, 0.3, 1024), [light])
  const tm = useMemo(() => { const a = map.clone(), b = em.clone(); a.repeat.set(22, 22); b.repeat.set(22, 22); return [a, b] as const }, [map, em])
  return (
    <group position={[0, FLOOR_Y, 0]}>
      <mesh rotation={[-Math.PI / 2, 0, 0]}>
        <planeGeometry args={[2000, 2000]} />
        {reflect
          ? <MeshReflectorMaterial color={light ? '#c9d9ec' : '#46557a'} map={tm[0]} metalness={0.4} roughness={0.8} blur={[300, 90]} mixBlur={1} mixStrength={light ? 0.6 : 1.2} mirror={0.7} resolution={512} depthScale={0.3} minDepthThreshold={0.7} maxDepthThreshold={1.4} />
          : <meshBasicMaterial map={tm[0]} color={light ? '#ffffff' : '#46557a'} fog={false} toneMapped={false} />}
      </mesh>
      {!light && <mesh rotation={[-Math.PI / 2, 0, 0]} position={[0, 0.05, 0]}><planeGeometry args={[2000, 2000]} /><meshBasicMaterial map={tm[1]} transparent opacity={0.45} depthWrite={false} blending={THREE.AdditiveBlending} fog={false} toneMapped={false} /></mesh>}
    </group>
  )
}

// ------------------------------------------------------------------ the hub as one big server case
function caseTextures() {
  const mk = (w: number, h: number) => { const c = document.createElement('canvas'); c.width = w; c.height = h; return c }
  const f = mk(512, 820), g = f.getContext('2d')!, r = rng(7)
  g.fillStyle = '#0a1226'; g.fillRect(0, 0, 512, 820)
  g.fillStyle = '#0f1d3c'; g.fillRect(18, 18, 476, 52); g.strokeStyle = '#2a7bc0'; g.lineWidth = 3; g.strokeRect(18, 18, 476, 52)
  g.fillStyle = '#38bdf8'; g.fillRect(34, 36, 120, 16); for (let i = 0; i < 6; i++) { g.fillStyle = i % 3 === 0 ? '#22e07a' : '#38bdf8'; g.beginPath(); g.arc(380 + i * 18, 44, 5, 0, 6.3); g.fill() }
  for (let i = 0; i < 9; i++) {
    const y = 88 + i * 80
    g.fillStyle = '#0d1a36'; g.fillRect(18, y, 476, 68); g.strokeStyle = '#2a7bc0'; g.lineWidth = 2; g.strokeRect(18, y, 476, 68)
    for (let a = 0; a < 5; a++) for (let b = 0; b < 12; b++) { g.fillStyle = '#16294f'; g.beginPath(); g.arc(40 + b * 11, y + 14 + a * 10, 2.6, 0, 6.3); g.fill() }
    for (let k = 0; k < 4; k++) {
      const x = 190 + k * 76; g.fillStyle = '#122448'; g.fillRect(x, y + 10, 66, 48); g.strokeStyle = '#3a5a9a'; g.strokeRect(x, y + 10, 66, 48)
      g.fillStyle = r() < 0.75 ? '#38bdf8' : r() < 0.5 ? '#22e07a' : '#ff9d2e'; g.fillRect(x + 8, y + 18, 10, 6); g.fillStyle = '#1d3566'; g.fillRect(x + 8, y + 32, 50, 14)
    }
  }
  const sd = mk(256, 512), e = sd.getContext('2d')!
  e.fillStyle = '#0a1226'; e.fillRect(0, 0, 256, 512)
  for (let i = 0; i < 24; i++) { e.fillStyle = '#16294f'; e.fillRect(20, 20 + i * 20, 216, 8) }
  const T = (c: HTMLCanvasElement) => { const t = new THREE.CanvasTexture(c); t.colorSpace = THREE.SRGBColorSpace; t.anisotropy = 8; return t }
  return [T(f), T(sd)] as const
}
/** The Hub Server as one big server case: a tall chassis with a front of drive bays and LEDs, vented sides, fan grills on top, glowing edges and a status lamp. */
export function ServerCase({ level, tone, reduce, w = 15, h = 24, d = 11 }: { level: TopoLevel; tone: string; reduce: boolean; w?: number; h?: number; d?: number }) {
  const [front, side] = useMemo(caseTextures, [])
  useEffect(() => () => { front.dispose(); side.dispose() }, [front, side])
  const lamp = useRef<THREE.Mesh>(null)
  useFrame(({ clock }) => { if (lamp.current && !reduce) (lamp.current.material as THREE.MeshStandardMaterial).emissiveIntensity = 2.6 + Math.sin(clock.elapsedTime * 3) * 1.2 })
  const st = level === 'ok' ? '#22e07a' : NODE_TONE[level]
  const y0 = 1.6
  const sideMat = <meshStandardMaterial attach="material-0" map={side} emissiveMap={side} emissive="#ffffff" emissiveIntensity={0.9} metalness={0.6} roughness={0.4} />
  return (
    <group>
      <mesh position={[0, y0 + h / 2, 0]}>
        <boxGeometry args={[w, h, d]} />
        {sideMat}
        <meshStandardMaterial attach="material-1" map={side} emissiveMap={side} emissive="#ffffff" emissiveIntensity={0.9} metalness={0.6} roughness={0.4} />
        <meshStandardMaterial attach="material-2" color="#0c1428" metalness={0.8} roughness={0.3} />
        <meshStandardMaterial attach="material-3" color="#0c1428" />
        <meshStandardMaterial attach="material-4" map={front} emissiveMap={front} emissive="#ffffff" emissiveIntensity={1.25} metalness={0.5} roughness={0.4} />
        <meshStandardMaterial attach="material-5" color="#0c1428" />
      </mesh>
      {[-1, 1].map((sx) => <mesh key={sx} position={[sx * (w / 2), y0 + h / 2, d / 2]}><boxGeometry args={[0.28, h + 0.2, 0.28]} /><Glow c={tone} k={2.8} /></mesh>)}
      <mesh position={[0, y0 + h, d / 2]}><boxGeometry args={[w + 0.2, 0.28, 0.28]} /><Glow c={tone} k={2.8} /></mesh>
      <mesh position={[0, y0, d / 2]}><boxGeometry args={[w + 0.2, 0.28, 0.28]} /><Glow c="#ff9d2e" k={2.6} /></mesh>
      <mesh position={[0, y0 / 2, 0]}><boxGeometry args={[w + 1.4, y0, d + 1.4]} /><Metal c="#0a1020" /></mesh>
      {[-4, 0, 4].map((x) => <group key={x} position={[x, y0 + h + 0.04, 0]} rotation={[-Math.PI / 2, 0, 0]}><mesh><ringGeometry args={[1.2, 1.6, 32]} /><Glow c={tone} k={2.4} /></mesh><mesh><circleGeometry args={[1.2, 32]} /><meshBasicMaterial color="#050810" /></mesh></group>)}
      <mesh ref={lamp} position={[w / 2 - 1.2, y0 + h - 1.2, d / 2 + 0.2]}><sphereGeometry args={[0.55, 16, 12]} /><meshStandardMaterial color={st} emissive={st} emissiveIntensity={2.6} toneMapped={false} /></mesh>
      <sprite position={[w / 2 - 1.2, y0 + h - 1.2, d / 2 + 0.4]} scale={[5, 5, 1]}><spriteMaterial map={glowTex()} color={st} transparent opacity={0.6} depthWrite={false} blending={THREE.AdditiveBlending} toneMapped={false} /></sprite>
    </group>
  )
}
