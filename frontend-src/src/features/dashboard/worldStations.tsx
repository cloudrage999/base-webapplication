import { useMemo, useRef, type ReactNode } from 'react'
import { useFrame } from '@react-three/fiber'
import * as THREE from 'three'
import type { TopoLevel } from './HubTopology'
import { glowTex, rng } from './HubCosmos3D'

// 3D stations for the painted worlds. Every body is modelled for a platform of radius 1 and scaled by the caller.
// Status is shown by the core colour and brightness (green/teal-ish "alive", amber connecting, red down, grey offline) AND repeated as text by the caption.

export interface SPal { hull: string; trim: string; glow: string; accent: string; glass: string; leaf?: string }
export type SenderKind = 'crystal' | 'volcano' | 'orbcage' | 'rune' | 'spikedome' | 'tree' | 'sub'
export type HubKind = 'castle' | 'planet' | 'dome' | 'tree' | 'saucer'
export type ReceiverKind = 'dome' | 'spikedome' | 'treehouse'

export const coreColor = (p: SPal, l: TopoLevel) => (l === 'ok' ? p.glow : l === 'warn' ? '#fbbf24' : l === 'down' ? '#ef4444' : '#64748b')
const EM: Record<TopoLevel, number> = { ok: 2.6, warn: 2, down: 1.2, idle: 0.35 }
const Mat = ({ c, e, m = 0.55, r = 0.5 }: { c: string; e?: string; m?: number; r?: number }) => <meshStandardMaterial color={c} metalness={m} roughness={r} flatShading emissive={e ?? '#000'} emissiveIntensity={e ? 1 : 0} />
const Lit = ({ c, k = 1 }: { c: string; k?: number }) => <meshStandardMaterial color={c} emissive={c} emissiveIntensity={k} toneMapped={false} />

function Spin({ speed, axis = 'y', reduce, children, tilt = [0, 0, 0] }: { speed: number; axis?: 'x' | 'y' | 'z'; reduce: boolean; children: ReactNode; tilt?: [number, number, number] }) {
  const g = useRef<THREE.Group>(null)
  useFrame((_, dt) => { if (g.current && !reduce) g.current.rotation[axis] += dt * speed })
  return <group rotation={tilt}><group ref={g}>{children}</group></group>
}

/** A station that gently bobs. */
export function Floating({ pos, phase, reduce, children }: { pos: [number, number, number]; phase: number; reduce: boolean; children: ReactNode }) {
  const g = useRef<THREE.Group>(null)
  useFrame(({ clock }) => { if (g.current && !reduce) { const t = clock.elapsedTime + phase; g.current.position.y = pos[1] + Math.sin(t * 0.7) * 0.28; g.current.rotation.z = Math.sin(t * 0.5) * 0.012 } })
  return <group ref={g} position={pos}>{children}</group>
}

export function Halo({ c, size, o = 0.7, pos = [0, 0, 0] as [number, number, number] }: { c: string; size: number; o?: number; pos?: [number, number, number] }) {
  return <sprite position={pos} scale={[size, size, 1]}><spriteMaterial map={glowTex()} color={c} transparent opacity={o} depthWrite={false} blending={THREE.AdditiveBlending} toneMapped={false} /></sprite>
}

/** Glowing core with a halo; pulses when alive. */
export function Core({ r, pal, level, reduce, pos = [0, 0, 0] as [number, number, number] }: { r: number; pal: SPal; level: TopoLevel; reduce: boolean; pos?: [number, number, number] }) {
  const m = useRef<THREE.MeshStandardMaterial>(null), s = useRef<THREE.Sprite>(null), c = coreColor(pal, level)
  useFrame(({ clock }) => {
    const k = level === 'ok' && !reduce ? 1 + 0.18 * Math.sin(clock.elapsedTime * 2.2) : 1
    if (m.current) m.current.emissiveIntensity = EM[level] * k
    if (s.current) s.current.scale.setScalar(r * (level === 'idle' ? 3 : 6.5) * k)
  })
  return (
    <group position={pos}>
      <mesh><sphereGeometry args={[r, 40, 28]} /><meshStandardMaterial ref={m} color={c} emissive={c} emissiveIntensity={EM[level]} toneMapped={false} /></mesh>
      <sprite ref={s} scale={[r * 6, r * 6, 1]}><spriteMaterial map={glowTex()} color={c} transparent opacity={level === 'idle' ? 0.25 : 0.85} depthWrite={false} blending={THREE.AdditiveBlending} toneMapped={false} /></sprite>
      {level !== 'idle' && <pointLight color={c} intensity={level === 'down' ? 40 : 90} distance={14} decay={2} />}
    </group>
  )
}

/** A metal ring carrying small lights; slowly turns. */
export function LightRing({ r, tube = 0.035, n = 24, color, speed = 0.25, reduce, tilt = [0, 0, 0] as [number, number, number], y = 0, dim = false }: { r: number; tube?: number; n?: number; color: string; speed?: number; reduce: boolean; tilt?: [number, number, number]; y?: number; dim?: boolean }) {
  const lights = useMemo(() => Array.from({ length: n }, (_, i) => [Math.cos((i / n) * 6.2832) * r, 0, Math.sin((i / n) * 6.2832) * r] as [number, number, number]), [n, r])
  return (
    <group position={[0, y, 0]} rotation={tilt}>
      <Spin speed={speed} reduce={reduce}>
        <mesh rotation={[Math.PI / 2, 0, 0]}><torusGeometry args={[r, tube, 12, 128]} /><meshStandardMaterial color="#8d97a8" metalness={0.8} roughness={0.35} /></mesh>
        {lights.map((p, i) => <mesh key={i} position={p}><sphereGeometry args={[tube * 1.5, 6, 5]} /><meshStandardMaterial color={color} emissive={color} emissiveIntensity={dim ? 0.3 : 2.4} toneMapped={false} /></mesh>)}
      </Spin>
    </group>
  )
}

/** The floating platform every station stands on. `rough` makes it a chunky rock instead of a machined disc. */
export function Platform({ pal, level, reduce, rough = false }: { pal: SPal; level: TopoLevel; reduce: boolean; rough?: boolean }) {
  const geo = useMemo(() => {
    const pts = [[0, -0.8], [0.1, -0.68], [0.3, -0.44], [0.6, -0.24], [0.86, -0.12], [1.03, -0.05], [1.03, 0.0], [0, 0]].map(([x, y]) => new THREE.Vector2(x, y))
    const g = new THREE.LatheGeometry(pts, rough ? 14 : 72)
    if (rough) { const r = rng(7), p = g.attributes.position; for (let i = 0; i < p.count; i++) { const k = 1 + (r() - 0.5) * 0.22; p.setXYZ(i, p.getX(i) * k, p.getY(i) * (1 + (r() - 0.5) * 0.12), p.getZ(i) * k) } g.computeVertexNormals() }
    return g
  }, [rough])
  const spikes = useMemo(() => { const r = rng(11); return Array.from({ length: 9 }, (_, i) => ({ a: (i / 9) * 6.28 + r() * 0.4, d: 0.28 + r() * 0.3, h: 0.35 + r() * 0.5 })) }, [])
  const edge = coreColor(pal, level)
  return (
    <group>
      <mesh geometry={geo}><Mat c={pal.hull} m={0.35} r={0.65} /></mesh>
      <mesh rotation={[-Math.PI / 2, 0, 0]} position={[0, 0.005, 0]}><circleGeometry args={[1.02, 40]} /><Mat c={pal.trim} m={0.3} r={0.8} /></mesh>
      <mesh rotation={[Math.PI / 2, 0, 0]} position={[0, 0.02, 0]}><torusGeometry args={[1.03, 0.035, 12, 120]} /><Lit c={edge} k={level === 'idle' ? 0.2 : 1.6} /></mesh>
      {spikes.map((s, i) => <mesh key={i} position={[Math.cos(s.a) * s.d, -0.4 - s.h * 0.3, Math.sin(s.a) * s.d]} rotation={[Math.PI, 0, 0]}><coneGeometry args={[0.05, s.h * 0.6, 5]} /><Mat c={pal.trim} m={0.5} r={0.5} /></mesh>)}
      <LightRing r={1.3} n={30} color={edge} speed={0.18} reduce={reduce} y={0.06} dim={level === 'idle'} tube={0.025} />
      <LightRing r={1.45} n={0} color={edge} speed={0} reduce={reduce} y={0.08} tube={0.012} />
    </group>
  )
}

const windows = (n: number, r: number, y: number, c: string, s = 0.045) => Array.from({ length: n }, (_, i) => { const a = (i / n) * 6.2832; return <mesh key={i} position={[Math.cos(a) * r, y, Math.sin(a) * r]} rotation={[0, -a, 0]}><boxGeometry args={[0.02, s * 1.6, s]} /><Lit c={c} k={1.8} /></mesh> })
const spire = (x: number, z: number, h: number, w: number, y: number, c: string) => <mesh key={`${x}${z}${h}`} position={[x, y + h / 2, z]}><coneGeometry args={[w, h, 6]} /><Mat c={c} m={0.5} r={0.45} /></mesh>
const tower = (x: number, z: number, h: number, w: number, y: number, hull: string, roof: string) => (
  <group key={`t${x}${z}`} position={[x, y, z]}>
    <mesh position={[0, h / 2, 0]}><cylinderGeometry args={[w, w * 1.1, h, 8]} /><Mat c={hull} m={0.45} r={0.55} /></mesh>
    <mesh position={[0, h + w * 1.3, 0]}><coneGeometry args={[w * 1.35, w * 3.1, 8]} /><Mat c={roof} m={0.5} r={0.4} /></mesh>
  </group>
)

// ------------------------------------------------------------------ hubs
export function HubBody({ kind, pal, level, reduce }: { kind: HubKind; pal: SPal; level: TopoLevel; reduce: boolean }) {
  const c = coreColor(pal, level)
  if (kind === 'castle') return (
    <group>
      <mesh position={[0, 0.17, 0]}><cylinderGeometry args={[0.64, 0.7, 0.34, 18]} /><Mat c={pal.hull} /></mesh>
      <mesh position={[0, 0.5, 0]}><cylinderGeometry args={[0.48, 0.54, 0.34, 16]} /><Mat c={pal.trim} /></mesh>
      <mesh position={[0, 0.84, 0]}><cylinderGeometry args={[0.31, 0.37, 0.36, 12]} /><Mat c={pal.hull} /></mesh>
      {spire(0, 0, 0.95, 0.15, 1.02, pal.trim)}
      {[0, 1, 2, 3, 4, 5].map((i) => { const a = (i / 6) * 6.28 + 0.3; return spire(Math.cos(a) * 0.4, Math.sin(a) * 0.4, 0.5 + (i % 2) * 0.2, 0.075, 0.67, pal.trim) })}
      {[0, 1, 2, 3].map((i) => { const a = (i / 4) * 6.28 + 0.78; return tower(Math.cos(a) * 0.72, Math.sin(a) * 0.72, 0.42 + (i % 2) * 0.16, 0.07, 0.34, pal.hull, pal.trim) })}
      {windows(26, 0.7, 0.2, pal.accent)}{windows(20, 0.55, 0.52, pal.accent, 0.04)}
      <Core r={0.19} pal={pal} level={level} reduce={reduce} pos={[0, 0.34, 0.66]} />
      <mesh position={[0, 0.34, 0.69]}><torusGeometry args={[0.27, 0.025, 8, 28]} /><Mat c="#aab3c4" m={0.8} r={0.3} /></mesh>
      <LightRing r={0.95} n={26} color={c} speed={0.35} reduce={reduce} y={0.62} tube={0.03} dim={level === 'idle'} />
      <Halo c={c} size={2.4} o={level === 'idle' ? 0.05 : 0.22} pos={[0, 0.5, 0]} />
    </group>
  )
  if (kind === 'dome') return (
    <group>
      <mesh position={[0, 0.14, 0]}><cylinderGeometry args={[0.8, 0.85, 0.28, 24]} /><Mat c={pal.hull} /></mesh>
      <mesh position={[0, 0.3, 0]}><sphereGeometry args={[0.76, 28, 14, 0, 6.2832, 0, Math.PI / 2]} /><meshStandardMaterial color={pal.glass} transparent opacity={0.3} roughness={0.1} metalness={0.2} emissive={pal.glass} emissiveIntensity={0.18} depthWrite={false} /></mesh>
      {[0, 1, 2, 3, 4, 5, 6, 7].map((i) => { const a = (i / 8) * 6.28; return <mesh key={i} position={[Math.cos(a) * 0.38, 0.28 + 0.2, Math.sin(a) * 0.38]}><boxGeometry args={[0.02, 0.5, 0.02]} /><Mat c={pal.trim} /></mesh> })}
      {spire(0, 0, 0.7, 0.12, 0.28, pal.trim)}
      {[0, 1, 2, 3, 4].map((i) => { const a = (i / 5) * 6.28; return tower(Math.cos(a) * 0.46, Math.sin(a) * 0.46, 0.22 + (i % 2) * 0.08, 0.06, 0.28, pal.hull, pal.trim) })}
      {[0, 1, 2, 3, 4, 5].map((i) => { const a = (i / 6) * 6.28 + 0.5; return tower(Math.cos(a) * 0.84, Math.sin(a) * 0.84, 0.5, 0.05, 0.28, pal.hull, pal.accent) })}
      {windows(34, 0.84, 0.18, pal.accent, 0.04)}
      <Core r={0.16} pal={pal} level={level} reduce={reduce} pos={[0, 0.5, 0]} />
      <LightRing r={0.98} n={26} color={c} speed={0.3} reduce={reduce} y={0.34} tube={0.028} dim={level === 'idle'} />
      <Halo c={c} size={2.4} o={level === 'idle' ? 0.05 : 0.2} pos={[0, 0.5, 0]} />
    </group>
  )
  if (kind === 'tree') return <TreeBody pal={pal} level={level} reduce={reduce} big />
  if (kind === 'saucer') return (
    <group>
      <mesh position={[0, 0.16, 0]}><cylinderGeometry args={[0.95, 0.7, 0.2, 36]} /><Mat c={pal.hull} /></mesh>
      <mesh position={[0, 0.34, 0]}><cylinderGeometry args={[0.62, 0.9, 0.16, 36]} /><Mat c={pal.trim} /></mesh>
      <mesh position={[0, 0.7, 0]}><cylinderGeometry args={[0.2, 0.3, 0.6, 12]} /><Mat c={pal.hull} /></mesh>
      {[0, 1, 2, 3, 4].map((i) => { const a = (i / 5) * 6.28; return spire(Math.cos(a) * 0.2, Math.sin(a) * 0.2, 0.55 + (i % 3) * 0.15, 0.07, 0.95, pal.accent) })}
      {spire(0, 0, 0.9, 0.1, 1.0, pal.trim)}
      {windows(40, 0.93, 0.2, pal.accent, 0.04)}
      <Core r={0.17} pal={pal} level={level} reduce={reduce} pos={[0, 0.34, 0.68]} />
      <LightRing r={1.1} n={32} color={c} speed={0.3} reduce={reduce} y={0.5} tube={0.03} dim={level === 'idle'} />
      <Halo c={c} size={2.6} o={level === 'idle' ? 0.05 : 0.22} pos={[0, 0.5, 0]} />
    </group>
  )
  return ( // planet: a crystal heart held by three turning gyro rings
    <group>
      {[0, 1, 2, 3, 4].map((i) => { const a = (i / 5) * 6.28; return spire(Math.cos(a) * 0.55, Math.sin(a) * 0.55, 0.5 + (i % 2) * 0.25, 0.08, 0, pal.trim) })}
      <group position={[0, 0.95, 0]}>
        <mesh><icosahedronGeometry args={[0.42, 1]} /><meshStandardMaterial color={pal.glass} emissive={c} emissiveIntensity={EM[level] * 0.55} flatShading transparent opacity={0.85} toneMapped={false} /></mesh>
        <Core r={0.2} pal={pal} level={level} reduce={reduce} />
        <LightRing r={0.72} n={18} color={pal.accent} speed={0.5} reduce={reduce} tilt={[0.5, 0, 0.2]} tube={0.03} dim={level === 'idle'} />
        <LightRing r={0.92} n={22} color={c} speed={-0.35} reduce={reduce} tilt={[-0.6, 0, 0.5]} tube={0.03} dim={level === 'idle'} />
        <LightRing r={1.14} n={26} color={pal.accent} speed={0.25} reduce={reduce} tilt={[1.1, 0, -0.3]} tube={0.03} dim={level === 'idle'} />
        <Halo c={c} size={3.2} o={level === 'idle' ? 0.05 : 0.3} />
      </group>
    </group>
  )
}

function TreeBody({ pal, level, reduce, big = false }: { pal: SPal; level: TopoLevel; reduce: boolean; big?: boolean }) {
  const c = coreColor(pal, level), leaf = pal.leaf ?? '#2f9f4a', s = big ? 1 : 0.8
  const blobs = useMemo(() => { const r = rng(big ? 3 : 5); return Array.from({ length: big ? 9 : 6 }, (_, i) => { const a = (i / (big ? 9 : 6)) * 6.28 + r(); const d = 0.2 + r() * 0.42; return { x: Math.cos(a) * d, z: Math.sin(a) * d, y: 1.15 + r() * 0.5, s: 0.32 + r() * 0.2, k: r() } }) }, [big])
  return (
    <group scale={s}>
      <mesh position={[0, 0.5, 0]}><cylinderGeometry args={[0.17, 0.32, 1.0, 9]} /><Mat c="#5a3f26" m={0.1} r={0.9} /></mesh>
      {[0, 1, 2, 3, 4, 5].map((i) => { const a = (i / 6) * 6.28; return <mesh key={i} position={[Math.cos(a) * 0.34, 0.16, Math.sin(a) * 0.34]} rotation={[Math.sin(a) * 0.7, 0, -Math.cos(a) * 0.7]}><coneGeometry args={[0.08, 0.5, 5]} /><Mat c="#4a3320" m={0.1} r={0.9} /></mesh> })}
      {blobs.map((b, i) => <mesh key={i} position={[b.x, b.y, b.z]}><icosahedronGeometry args={[b.s, 1]} /><meshStandardMaterial color={b.k > 0.5 ? leaf : '#3fb85a'} flatShading roughness={0.85} /></mesh>)}
      <Core r={0.14} pal={pal} level={level} reduce={reduce} pos={[0, 0.5, 0.2]} />
      <LightRing r={0.62} n={22} color={c} speed={0.3} reduce={reduce} y={0.45} tube={0.025} dim={level === 'idle'} />
      <Halo c={c} size={2.2} o={level === 'idle' ? 0.05 : 0.2} pos={[0, 0.6, 0]} />
    </group>
  )
}

// ------------------------------------------------------------------ senders
export function SenderBody({ kind, pal, level, reduce }: { kind: SenderKind; pal: SPal; level: TopoLevel; reduce: boolean }) {
  const c = coreColor(pal, level)
  if (kind === 'crystal') return (
    <group>
      {[[0, 0, 1.55, 0.3], [0.32, 0.12, 1.05, 0.2], [-0.34, -0.1, 1.15, 0.22], [0.1, -0.36, 0.8, 0.17], [-0.12, 0.36, 0.9, 0.18]].map(([x, z, h, w], i) => (
        <mesh key={i} position={[x, h / 2, z]} rotation={[(i - 2) * 0.09, i, (i - 2) * 0.07]} scale={[w, h / 2, w]}><octahedronGeometry args={[1, 0]} /><meshStandardMaterial color={pal.glass} emissive={c} emissiveIntensity={EM[level] * 0.35} flatShading transparent opacity={0.82} roughness={0.12} metalness={0.2} toneMapped={false} /></mesh>))}
      <Core r={0.17} pal={pal} level={level} reduce={reduce} pos={[0, 0.7, 0]} />
      <Halo c={c} size={2.6} o={level === 'idle' ? 0.05 : 0.3} pos={[0, 0.8, 0]} />
    </group>
  )
  if (kind === 'volcano') return (
    <group>
      <mesh position={[0, 0.46, 0]}><coneGeometry args={[0.82, 0.92, 9]} /><Mat c={pal.hull} m={0.1} r={0.95} /></mesh>
      {[0, 1, 2, 3, 4, 5].map((i) => { const a = (i / 6) * 6.28; return <mesh key={i} position={[Math.cos(a) * 0.36, 0.42, Math.sin(a) * 0.36]} rotation={[Math.sin(a) * 0.45, 0, -Math.cos(a) * 0.45]}><boxGeometry args={[0.04, 0.8, 0.02]} /><Lit c={c} k={level === 'idle' ? 0.2 : 1.6} /></mesh> })}
      <mesh position={[0, 0.94, 0]} rotation={[-Math.PI / 2, 0, 0]}><circleGeometry args={[0.22, 16]} /><Lit c={c} k={EM[level]} /></mesh>
      {[0, 1, 2, 3, 4].map((i) => { const a = (i / 5) * 6.28; return spire(Math.cos(a) * 0.78, Math.sin(a) * 0.78, 0.4 + (i % 2) * 0.22, 0.09, 0, pal.trim) })}
      <Halo c={c} size={2.4} o={level === 'idle' ? 0.05 : 0.45} pos={[0, 1.0, 0]} />
      <pointLight color={c} position={[0, 1.1, 0]} intensity={level === 'idle' ? 0 : 80} distance={12} />
    </group>
  )
  if (kind === 'orbcage') return (
    <group position={[0, 0.74, 0]}>
      <mesh><sphereGeometry args={[0.52, 20, 14]} /><meshStandardMaterial color={pal.glass} transparent opacity={0.4} emissive={c} emissiveIntensity={EM[level] * 0.2} toneMapped={false} /></mesh>
      <Core r={0.22} pal={pal} level={level} reduce={reduce} />
      {[[0, 0, 0], [Math.PI / 2, 0, 0], [0, 0, Math.PI / 2]].map((t, i) => <mesh key={i} rotation={t as [number, number, number]}><torusGeometry args={[0.6, 0.04, 6, 28]} /><Mat c={pal.trim} m={0.7} r={0.5} /></mesh>)}
      {[0, 1, 2, 3, 4, 5, 6, 7].map((i) => { const a = (i / 8) * 6.28; return <mesh key={i} position={[Math.cos(a) * 0.62, 0, Math.sin(a) * 0.62]} rotation={[0, 0, -Math.PI / 2 + 0.0]}><coneGeometry args={[0.04, 0.2, 5]} /><Mat c={pal.trim} /></mesh> })}
      <Halo c={c} size={2.8} o={level === 'idle' ? 0.05 : 0.3} />
    </group>
  )
  if (kind === 'rune') return (
    <group position={[0, 0.85, 0]}>
      <mesh><octahedronGeometry args={[0.34, 0]} /><meshStandardMaterial color={pal.glass} emissive={c} emissiveIntensity={EM[level] * 0.6} flatShading toneMapped={false} /></mesh>
      <LightRing r={0.6} n={16} color={pal.accent} speed={0.7} reduce={reduce} tilt={[0.3, 0, 0.2]} tube={0.03} dim={level === 'idle'} />
      <LightRing r={0.78} n={20} color={c} speed={-0.5} reduce={reduce} tilt={[1.1, 0, 0.5]} tube={0.03} dim={level === 'idle'} />
      <Halo c={c} size={2.8} o={level === 'idle' ? 0.05 : 0.35} />
    </group>
  )
  if (kind === 'spikedome') return (
    <group>
      <mesh position={[0, 0.1, 0]}><cylinderGeometry args={[0.8, 0.86, 0.2, 20]} /><Mat c={pal.hull} /></mesh>
      <mesh position={[0, 0.2, 0]}><sphereGeometry args={[0.72, 24, 12, 0, 6.2832, 0, Math.PI / 2]} /><Mat c={pal.hull} m={0.6} r={0.4} /></mesh>
      {Array.from({ length: 14 }, (_, i) => { const a = (i / 14) * 6.28; return <mesh key={i} position={[Math.cos(a) * 0.64, 0.46, Math.sin(a) * 0.64]} rotation={[Math.sin(a) * 0.5, 0, -Math.cos(a) * 0.5]}><coneGeometry args={[0.05, 0.4, 5]} /><Mat c={pal.trim} /></mesh> })}
      {windows(18, 0.7, 0.34, c, 0.05)}
      <Core r={0.2} pal={pal} level={level} reduce={reduce} pos={[0, 0.5, 0]} />
      <LightRing r={0.98} n={24} color={c} speed={0.3} reduce={reduce} y={0.3} tube={0.028} dim={level === 'idle'} />
      <Halo c={c} size={2.4} o={level === 'idle' ? 0.05 : 0.25} pos={[0, 0.5, 0]} />
    </group>
  )
  if (kind === 'tree') return <TreeBody pal={pal} level={level} reduce={reduce} />
  // sub
  return (
    <group position={[0, 0.82, 0]} rotation={[0, 0.25, 0]}>
      <mesh scale={[1.25, 0.62, 0.62]}><sphereGeometry args={[0.7, 22, 14]} /><Mat c={pal.hull} m={0.65} r={0.35} /></mesh>
      <mesh position={[0, 0.5, 0]}><cylinderGeometry args={[0.14, 0.18, 0.28, 10]} /><Mat c={pal.trim} /></mesh>
      <mesh position={[0, 0.76, 0]}><cylinderGeometry args={[0.012, 0.012, 0.3, 4]} /><Mat c={pal.trim} /></mesh>
      {[-0.4, -0.1, 0.2, 0.5].map((x, i) => <mesh key={i} position={[x, 0.08, 0.4]}><sphereGeometry args={[0.07, 10, 8]} /><Lit c={pal.accent} k={1.8} /></mesh>)}
      <Spin speed={6} axis="x" reduce={reduce}><group position={[-0.95, 0, 0]}>{[0, 1, 2].map((i) => <mesh key={i} rotation={[(i / 3) * 6.28, 0, 0]}><boxGeometry args={[0.04, 0.4, 0.07]} /><Mat c={pal.trim} /></mesh>)}</group></Spin>
      <Core r={0.15} pal={pal} level={level} reduce={reduce} pos={[0.88, 0, 0]} />
      <Halo c={c} size={2.4} o={level === 'idle' ? 0.05 : 0.3} />
    </group>
  )
}

// ------------------------------------------------------------------ receivers
export function ReceiverBody({ kind, pal, level, reduce }: { kind: ReceiverKind; pal: SPal; level: TopoLevel; reduce: boolean }) {
  const c = coreColor(pal, level)
  if (kind === 'spikedome') return <SenderBody kind="spikedome" pal={pal} level={level} reduce={reduce} />
  if (kind === 'treehouse') return (
    <group>
      <group position={[-0.28, 0, -0.1]}><TreeBody pal={pal} level="idle" reduce={reduce} /></group>
      <mesh position={[0.3, 0.36, 0.1]}><boxGeometry args={[0.6, 0.5, 0.5]} /><Mat c={pal.hull} m={0.1} r={0.9} /></mesh>
      <mesh position={[0.3, 0.8, 0.1]} rotation={[0, Math.PI / 4, 0]}><coneGeometry args={[0.52, 0.4, 4]} /><Mat c={pal.trim} m={0.1} r={0.9} /></mesh>
      {[-0.1, 0.1].map((z, i) => <mesh key={i} position={[0.6, 0.38, 0.1 + z * 1.6]}><boxGeometry args={[0.02, 0.2, 0.12]} /><Lit c={pal.accent} k={2} /></mesh>)}
      <Core r={0.15} pal={pal} level={level} reduce={reduce} pos={[0.3, 0.2, 0.42]} />
      <LightRing r={1.0} n={22} color={c} speed={0.3} reduce={reduce} y={0.3} tube={0.025} dim={level === 'idle'} />
      <Halo c={c} size={2.2} o={level === 'idle' ? 0.05 : 0.22} pos={[0.3, 0.5, 0]} />
    </group>
  )
  return ( // glass dome
    <group>
      <mesh position={[0, 0.1, 0]}><cylinderGeometry args={[0.78, 0.84, 0.2, 24]} /><Mat c={pal.hull} /></mesh>
      <mesh position={[0, 0.2, 0]}><sphereGeometry args={[0.74, 26, 14, 0, 6.2832, 0, Math.PI / 2]} /><meshStandardMaterial color={pal.glass} transparent opacity={0.3} roughness={0.1} emissive={pal.glass} emissiveIntensity={0.2} depthWrite={false} /></mesh>
      {[0, 1, 2, 3, 4].map((i) => { const a = (i / 5) * 6.28; return tower(Math.cos(a) * 0.38, Math.sin(a) * 0.38, 0.22 + (i % 2) * 0.1, 0.06, 0.2, pal.hull, pal.trim) })}
      {spire(0, 0, 0.5, 0.1, 0.2, pal.trim)}
      {windows(20, 0.8, 0.14, pal.accent, 0.04)}
      <Core r={0.17} pal={pal} level={level} reduce={reduce} pos={[0, 0.5, 0]} />
      <LightRing r={0.98} n={24} color={c} speed={0.3} reduce={reduce} y={0.28} tube={0.028} dim={level === 'idle'} />
      <Halo c={c} size={2.4} o={level === 'idle' ? 0.05 : 0.25} pos={[0, 0.5, 0]} />
    </group>
  )
}
