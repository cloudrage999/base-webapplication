import { useMemo, useRef, type ReactNode } from 'react'
import { useFrame } from '@react-three/fiber'
import { Html } from '@react-three/drei'
import * as THREE from 'three'
import type { TopoLevel } from './HubTopology'
import { TONE, cloudTexture, glowTex, rng } from './HubCosmos3D'

// Shared pieces for the 3D "base" worlds: a tiled island (a village plot seen from above at an angle), buildings built from boxes and
// cylinders (hub = large rectangular hall, sender = round tower, receiver = rectangular hut), props, weather and background helpers.
// Everything decorative has a FIXED size (particle counts, cloud counts), so cost never follows the message rate.

export const GY = -1.4                         // terrain level (the island top is at y = 0)
export const GLYPH: Record<TopoLevel, string> = { ok: '✓', warn: '!', down: '✕', idle: '–' }
export const WORD: Record<TopoLevel, string> = { ok: 'connected', warn: 'connecting', down: 'down', idle: 'offline' }
export const alive = (l: TopoLevel) => l === 'ok' || l === 'warn'

export interface Pal { ground: string; ground2: string; side: string; wall: string; body: string; body2: string; roof: string; trim: string; glow: string; path: string }

const smooth = (a: number, b: number, x: number) => { const t = Math.min(1, Math.max(0, (x - a) / (b - a))); return t * t * (3 - 2 * t) }
/** A slow on/off weather cycle: returns 0..1 (0 = off). */
export const cycle = (t: number, period: number, offset = 0, lo = 0.45, hi = 0.75) => smooth(lo, hi, 0.5 + 0.5 * Math.sin((t / period) * Math.PI * 2 + offset))

export function checker(c1: string, c2: string) {
  const c = document.createElement('canvas'); c.width = c.height = 64
  const g = c.getContext('2d')!
  g.fillStyle = c1; g.fillRect(0, 0, 64, 64); g.fillStyle = c2; g.fillRect(0, 0, 32, 32); g.fillRect(32, 32, 32, 32)
  const t = new THREE.CanvasTexture(c); t.wrapS = t.wrapT = THREE.RepeatWrapping; t.colorSpace = THREE.SRGBColorSpace; t.magFilter = THREE.NearestFilter; return t
}

/** Fixed-size particle field with a velocity: snow, ash, embers, dust, spores, bubbles. Wraps inside its box. */
export function Particles({ count, box, vel, size, color, reduce, opacity = 0.9, seed = 1, y0 = 0, at, alphaFn, sway = 0.25, tex }: { at?: [number, number, number]; alphaFn?: (t: number) => number; count: number; box: [number, number, number]; vel: [number, number, number]; size: number; color: string; reduce: boolean; opacity?: number; seed?: number; y0?: number; sway?: number; tex?: THREE.Texture }) {
  const ref = useRef<THREE.Points>(null)
  const { geo, ph } = useMemo(() => {
    const r = rng(seed * 977 + count), pos = new Float32Array(count * 3), ph = new Float32Array(count)
    for (let i = 0; i < count; i++) { pos.set([(r() - 0.5) * box[0], (r() - 0.5) * box[1], (r() - 0.5) * box[2]], i * 3); ph[i] = r() }
    const g = new THREE.BufferGeometry(); g.setAttribute('position', new THREE.BufferAttribute(pos, 3)); return { geo: g, ph }
  }, [count, box, seed])
  useFrame(({ clock }, dt) => {
    if (!ref.current) return
    if (alphaFn) { const al = alphaFn(clock.elapsedTime); ref.current.visible = al > 0.02; (ref.current.material as THREE.PointsMaterial).opacity = opacity * al }
    if (reduce || !ref.current.visible) return
    const a = ref.current.geometry.attributes.position as THREE.BufferAttribute, arr = a.array as Float32Array, d = Math.min(dt, 0.1), t = clock.elapsedTime
    for (let i = 0; i < count; i++) {
      const k = 0.55 + ph[i] * 0.9
      for (let ax = 0; ax < 3; ax++) {
        let v = arr[i * 3 + ax] + vel[ax] * d * k
        const h = box[ax] / 2
        if (v > h) v -= box[ax]; else if (v < -h) v += box[ax]
        arr[i * 3 + ax] = v
      }
      arr[i * 3 + 2] += Math.sin(t * 0.6 + ph[i] * 6.28) * sway * d
    }
    a.needsUpdate = true
  })
  return <points ref={ref} geometry={geo} position={at ?? [0, y0, 0]} frustumCulled={false}><pointsMaterial map={tex ?? glowTex()} size={size} color={color} transparent opacity={opacity} depthWrite={false} blending={THREE.AdditiveBlending} sizeAttenuation /></points>
}

/** Drifting cloud / fog sprites. */
export function Clouds({ count, color, y, spread, speed, opacity, scale, seed, reduce, z = -20, depth = 40, flat = 0.5, additive = false }: { count: number; color: string; y: number; spread: number; speed: number; opacity: number; scale: number; seed: number; reduce: boolean; z?: number; depth?: number; flat?: number; additive?: boolean }) {
  const items = useMemo(() => { const r = rng(seed); return Array.from({ length: count }, (_, i) => ({ x: (r() - 0.5) * spread * 2, y: y + (r() - 0.5) * 6, z: z - r() * depth, s: scale * (0.6 + r() * 0.9), k: 0.6 + r() * 0.8, tex: cloudTexture(seed * 13 + i) })) }, [count, y, spread, scale, seed, z, depth])
  const refs = useRef<(THREE.Sprite | null)[]>([])
  useFrame((_, dt) => {
    if (reduce) return
    items.forEach((c, i) => { const s = refs.current[i]; if (!s) return; c.x += speed * c.k * Math.min(dt, 0.1); if (c.x > spread) c.x = -spread; if (c.x < -spread) c.x = spread; s.position.x = c.x })
  })
  return <>{items.map((c, i) => <sprite key={i} ref={(el) => { refs.current[i] = el }} position={[c.x, c.y, c.z]} scale={[c.s, c.s * flat, 1]}><spriteMaterial map={c.tex} color={color} transparent opacity={opacity} depthWrite={false} blending={additive ? THREE.AdditiveBlending : THREE.NormalBlending} /></sprite>)}</>
}

/** Rain / sleet streaks. `amount()` is read every frame (0..1), so it can follow a weather cycle. */
export function Rain({ amount, reduce, color = '#a8c8ff', box = [46, 30, 34], count = 360, slant = 0.12, speed = 30 }: { amount: (t: number) => number; reduce: boolean; color?: string; box?: [number, number, number]; count?: number; slant?: number; speed?: number }) {
  const ref = useRef<THREE.LineSegments>(null)
  const geo = useMemo(() => {
    const r = rng(41), p = new Float32Array(count * 6)
    for (let i = 0; i < count; i++) { const x = (r() - 0.5) * box[0], y = (r() - 0.5) * box[1], z = (r() - 0.5) * box[2]; p.set([x, y, z, x + slant, y - 0.9, z], i * 6) }
    const g = new THREE.BufferGeometry(); g.setAttribute('position', new THREE.BufferAttribute(p, 3)); return g
  }, [count, box, slant])
  useFrame(({ clock }, dt) => {
    const m = ref.current; if (!m) return
    const a = reduce ? 0 : amount(clock.elapsedTime); m.visible = a > 0.02; (m.material as THREE.LineBasicMaterial).opacity = 0.55 * a
    if (!m.visible) return
    const pos = (m.geometry.attributes.position as THREE.BufferAttribute), arr = pos.array as Float32Array, d = Math.min(dt, 0.1)
    for (let i = 0; i < count; i++) {
      const dy = speed * d * (0.8 + ((i * 7) % 5) * 0.1)
      arr[i * 6 + 1] -= dy; arr[i * 6 + 4] -= dy
      if (arr[i * 6 + 4] < -box[1] / 2) { arr[i * 6 + 1] += box[1]; arr[i * 6 + 4] += box[1] }
    }
    pos.needsUpdate = true
  })
  return <lineSegments ref={ref} geometry={geo} position={[0, GY + box[1] / 2, -6]} frustumCulled={false}><lineBasicMaterial color={color} transparent opacity={0} depthWrite={false} /></lineSegments>
}

/** Positions for props on the island: random, but never on the paths or too close to a building. */
export function spots(seed: number, n: number, w = 28, d = 16): { x: number; z: number; s: number; a: number }[] {
  const r = rng(seed), out: { x: number; z: number; s: number; a: number }[] = []
  let guard = 0
  while (out.length < n && guard++ < n * 40) {
    const x = (r() - 0.5) * w, z = (r() - 0.5) * d
    if (Math.abs(z) < 1.5 && Math.abs(x) < 12.6) continue                       // paths between the buildings
    if (Math.hypot(x, z) < 5.4 || Math.hypot(Math.abs(x) - 9.6, z) < 3.4) continue
    if (z > 3.4 && Math.abs(Math.abs(x) - 9.6) < 3.8 || z > 4.6 && Math.abs(x) < 5) continue   // keep the captions readable
    out.push({ x, z, s: 0.75 + r() * 0.6, a: r() * 6.283 })
  }
  return out
}

export function Island({ pal, w = 30, d = 18, children }: { pal: Pal; w?: number; d?: number; children?: ReactNode }) {
  const tex = useMemo(() => { const t = checker(pal.ground, pal.ground2); t.repeat.set(w / 2, d / 2); return t }, [pal, w, d])
  return (
    <group>
      <mesh position={[0, -0.7, 0]}>
        <boxGeometry args={[w, 1.4, d]} />
        {[0, 1, 4, 5].map((i) => <meshStandardMaterial key={i} attach={`material-${i}`} color={pal.side} roughness={0.9} />)}
        <meshStandardMaterial attach="material-2" map={tex} roughness={0.85} />
        <meshStandardMaterial attach="material-3" color={pal.side} />
      </mesh>
      {[[0, d / 2 + 0.15, w + 0.6, 0.3], [0, -d / 2 - 0.15, w + 0.6, 0.3]].map(([x, z, ww, dd], i) => <mesh key={i} position={[x, 0.16, z]}><boxGeometry args={[ww, 0.32, dd]} /><meshStandardMaterial color={pal.wall} roughness={0.8} /></mesh>)}
      {[-w / 2 - 0.15, w / 2 + 0.15].map((x, i) => <mesh key={i} position={[x, 0.16, 0]}><boxGeometry args={[0.3, 0.32, d + 0.6]} /><meshStandardMaterial color={pal.wall} roughness={0.8} /></mesh>)}
      {[-1, 1].map((k) => <mesh key={k} position={[k * 4.9, 0.03, 0]}><boxGeometry args={[9.6, 0.06, 2]} /><meshStandardMaterial color={pal.path} roughness={0.95} /></mesh>)}
      {children}
    </group>
  )
}

/** Low wall with corner posts around a rectangle: a small nod to base layouts. */
export function WallRing({ w, d, pal, h = 0.55 }: { w: number; d: number; pal: Pal; h?: number }) {
  return (
    <group>
      {[[0, d / 2, w, 0.3], [0, -d / 2, w, 0.3]].map(([x, z, ww, dd], i) => <mesh key={i} position={[x, h / 2, z]}><boxGeometry args={[ww, h, dd]} /><meshStandardMaterial color={pal.wall} roughness={0.8} /></mesh>)}
      {[-w / 2, w / 2].map((x, i) => <mesh key={i} position={[x, h / 2, 0]}><boxGeometry args={[0.3, h, d]} /><meshStandardMaterial color={pal.wall} roughness={0.8} /></mesh>)}
      {[[-1, -1], [1, -1], [-1, 1], [1, 1]].map(([sx, sz], i) => <mesh key={i} position={[sx * w / 2, h * 0.8, sz * d / 2]}><boxGeometry args={[0.5, h * 1.6, 0.5]} /><meshStandardMaterial color={pal.trim} roughness={0.6} metalness={0.2} /></mesh>)}
    </group>
  )
}

export type RoofKind = 'pyramid' | 'gable' | 'flat' | 'dome' | 'spire'
function Roof({ kind, w, d, y, pal, glowing }: { kind: RoofKind; w: number; d: number; y: number; pal: Pal; glowing?: boolean }) {
  const m = <meshStandardMaterial color={pal.roof} roughness={0.7} metalness={0.15} emissive={glowing ? pal.glow : '#000'} emissiveIntensity={glowing ? 0.25 : 0} flatShading />
  if (kind === 'pyramid') return <mesh position={[0, y + Math.min(w, d) * 0.38, 0]} rotation={[0, Math.PI / 4, 0]}><coneGeometry args={[Math.max(w, d) * 0.78, Math.min(w, d) * 0.76, 4]} />{m}</mesh>
  if (kind === 'spire') return <mesh position={[0, y + 1.6, 0]} rotation={[0, Math.PI / 4, 0]}><coneGeometry args={[Math.min(w, d) * 0.68, 3.2, 4]} />{m}</mesh>
  if (kind === 'dome') return <mesh position={[0, y, 0]}><sphereGeometry args={[Math.min(w, d) * 0.62, 20, 12, 0, 6.283, 0, 1.571]} />{m}</mesh>
  if (kind === 'gable') return <group position={[0, y + d * 0.28, 0]}><mesh rotation={[-Math.PI / 2, 0, 0]} scale={[1, 1, 1]}><cylinderGeometry args={[d * 0.62, d * 0.62, w * 1.04, 3]} />{m}</mesh></group>
  return <>{[[-1, -1], [1, -1], [-1, 1], [1, 1]].map(([sx, sz], i) => <mesh key={i} position={[sx * (w / 2 - 0.25), y + 0.3, sz * (d / 2 - 0.25)]}><boxGeometry args={[0.6, 0.6, 0.6]} /><meshStandardMaterial color={pal.roof} roughness={0.7} /></mesh>)}</>
}

function Win({ x, y, z, w = 0.55, h = 0.8, rot = 0, on, color }: { x: number; y: number; z: number; w?: number; h?: number; rot?: number; on: boolean; color: string }) {
  return <mesh position={[x, y, z]} rotation={[0, rot, 0]}><planeGeometry args={[w, h]} /><meshBasicMaterial color={on ? color : '#1b2230'} /></mesh>
}

/** The hub: a large two-storey rectangular hall (think town hall). */
export function Hall({ pal, level, roof, flame = false }: { pal: Pal; level: TopoLevel; roof: RoofKind; flame?: boolean }) {
  const on = alive(level)
  return (
    <group>
      <mesh position={[0, 1.4, 0]}><boxGeometry args={[7.2, 2.8, 5.6]} /><meshStandardMaterial color={pal.body} roughness={0.75} metalness={0.1} flatShading /></mesh>
      <mesh position={[0, 0.2, 0]}><boxGeometry args={[7.6, 0.4, 6]} /><meshStandardMaterial color={pal.trim} roughness={0.7} /></mesh>
      <mesh position={[0, 3.55, 0]}><boxGeometry args={[5.2, 1.7, 4.2]} /><meshStandardMaterial color={pal.body2} roughness={0.75} flatShading /></mesh>
      <mesh position={[0, 2.85, 0]}><boxGeometry args={[7.5, 0.22, 5.9]} /><meshStandardMaterial color={pal.trim} roughness={0.6} /></mesh>
      <Roof kind={roof} w={5.2} d={4.2} y={4.4} pal={pal} glowing={on} />
      {[-2.2, -0.7, 0.7, 2.2].map((x, i) => <Win key={i} x={x} y={1.55} z={2.82} on={on} color={pal.glow} />)}
      {[-1.4, 0, 1.4].map((x, i) => <Win key={i} x={x} y={3.6} z={2.12} w={0.5} h={0.7} on={on} color={pal.glow} />)}
      <mesh position={[0, 0.9, 2.82]}><boxGeometry args={[1.2, 1.5, 0.1]} /><meshStandardMaterial color={pal.roof} roughness={0.6} /></mesh>
      {[-1, 1].map((k) => <Win key={k} x={k * 3.62} y={1.55} z={0} rot={Math.PI / 2} on={on} color={pal.glow} />)}
      {flame && <sprite position={[2.6, 5.2, -1]} scale={[2.2, 3, 1]}><spriteMaterial map={glowTex()} color={pal.glow} transparent opacity={on ? 0.9 : 0.15} depthWrite={false} blending={THREE.AdditiveBlending} /></sprite>}
      <pointLight position={[0, 3.2, 3.4]} intensity={on ? 16 : 2} color={pal.glow} distance={14} />
    </group>
  )
}

/** The sender: a round tower with a ring balcony. */
export function Tower({ pal, level, roof, flame = false }: { pal: Pal; level: TopoLevel; roof: RoofKind; flame?: boolean }) {
  const on = alive(level)
  return (
    <group>
      <mesh position={[0, 0.25, 0]}><cylinderGeometry args={[2.1, 2.3, 0.5, 20]} /><meshStandardMaterial color={pal.trim} roughness={0.7} /></mesh>
      <mesh position={[0, 2.4, 0]}><cylinderGeometry args={[1.6, 1.85, 4, 20]} /><meshStandardMaterial color={pal.body} roughness={0.75} flatShading /></mesh>
      <mesh position={[0, 4.55, 0]}><cylinderGeometry args={[2.05, 2.05, 0.5, 20]} /><meshStandardMaterial color={pal.trim} roughness={0.6} /></mesh>
      <mesh position={[0, 5.3, 0]}><cylinderGeometry args={[1.25, 1.4, 1.1, 18]} /><meshStandardMaterial color={pal.body2} roughness={0.75} flatShading /></mesh>
      {roof === 'dome' ? <mesh position={[0, 5.85, 0]}><sphereGeometry args={[1.45, 20, 12, 0, 6.283, 0, 1.571]} /><meshStandardMaterial color={pal.roof} roughness={0.5} metalness={0.2} emissive={on ? pal.glow : '#000'} emissiveIntensity={on ? 0.2 : 0} /></mesh>
        : <mesh position={[0, 6.9, 0]}><coneGeometry args={[1.75, 2.2, 14]} /><meshStandardMaterial color={pal.roof} roughness={0.65} flatShading /></mesh>}
      {[0, 1, 2, 3, 4].map((i) => <Win key={i} x={Math.cos(i * 1.256 + 0.4) * 1.68} y={2.6} z={Math.sin(i * 1.256 + 0.4) * 1.68} w={0.4} h={1.1} rot={-(i * 1.256 + 0.4) + Math.PI / 2} on={on} color={pal.glow} />)}
      {flame && <sprite position={[0, 7.6, 0]} scale={[2.4, 3.2, 1]}><spriteMaterial map={glowTex()} color={pal.glow} transparent opacity={on ? 0.9 : 0.15} depthWrite={false} blending={THREE.AdditiveBlending} /></sprite>}
      <pointLight position={[0, 4, 2]} intensity={on ? 12 : 2} color={pal.glow} distance={11} />
    </group>
  )
}

/** The receiver: a smaller rectangular hut / barracks with a porch. */
export function Hut({ pal, level, roof, flame = false }: { pal: Pal; level: TopoLevel; roof: RoofKind; flame?: boolean }) {
  const on = alive(level)
  return (
    <group>
      <mesh position={[0, 0.2, 0]}><boxGeometry args={[4.6, 0.4, 4.2]} /><meshStandardMaterial color={pal.trim} roughness={0.7} /></mesh>
      <mesh position={[0, 1.6, 0]}><boxGeometry args={[4, 2.6, 3.6]} /><meshStandardMaterial color={pal.body} roughness={0.75} flatShading /></mesh>
      <Roof kind={roof === 'dome' || roof === 'flat' ? roof : roof === 'spire' ? 'pyramid' : roof} w={4} d={3.6} y={2.9} pal={pal} glowing={on} />
      {[-1.1, 1.1].map((x, i) => <Win key={i} x={x} y={1.8} z={1.82} on={on} color={pal.glow} />)}
      <mesh position={[0, 1.0, 1.82]}><boxGeometry args={[1, 1.4, 0.08]} /><meshStandardMaterial color={pal.roof} roughness={0.6} /></mesh>
      <Win x={2.02} y={1.8} z={0} rot={Math.PI / 2} on={on} color={pal.glow} />
      {flame && <sprite position={[1.6, 3.6, -1]} scale={[1.8, 2.4, 1]}><spriteMaterial map={glowTex()} color={pal.glow} transparent opacity={on ? 0.9 : 0.15} depthWrite={false} blending={THREE.AdditiveBlending} /></sprite>}
      <pointLight position={[0, 2.6, 2.6]} intensity={on ? 10 : 2} color={pal.glow} distance={10} />
    </group>
  )
}

/** A flat ring on the ground in the status colour (plus the caption's symbol, so it never rests on colour alone). */
export function StatusPad({ r, level }: { r: number; level: TopoLevel }) {
  return <mesh rotation={[-Math.PI / 2, 0, 0]} position={[0, 0.1, 0]}><ringGeometry args={[r, r + 0.22, 48]} /><meshBasicMaterial color={TONE[level]} transparent opacity={level === 'idle' ? 0.5 : 0.9} /></mesh>
}

export function Caption({ pos, name, sub, level, port, ink, subInk, shadow = '0 1px 6px rgba(0,0,0,.9)' }: { shadow?: string; pos: [number, number, number]; name: string; sub: string; level: TopoLevel; port?: number | null; ink: string; subInk: string }) {
  return (
    <Html position={pos} center zIndexRange={[20, 0]} style={{ pointerEvents: 'none' }}>
      <div className="select-none whitespace-nowrap text-center leading-tight" style={{ textShadow: shadow }}>
        <div className="text-[13px] font-extrabold" style={{ color: ink }}>{name}</div>
        <div className="text-[11px] font-medium" style={{ color: subInk }}>{sub}</div>
        <div className="text-[11px] font-bold" style={{ color: alive(level) ? ink : '#cbd5e1' }}>{GLYPH[level]} {WORD[level]}{port ? ` · port ${port}` : ''}</div>
      </div>
    </Html>
  )
}

// ---------------------------------------------------------------- props
export function Pine({ x, z, s, snow }: { x: number; z: number; s: number; snow?: boolean }) {
  return (
    <group position={[x, 0, z]} scale={s}>
      <mesh position={[0, 0.4, 0]}><cylinderGeometry args={[0.18, 0.24, 0.8, 6]} /><meshStandardMaterial color="#5a3a22" /></mesh>
      {[0, 1, 2].map((i) => <mesh key={i} position={[0, 1.2 + i * 0.85, 0]}><coneGeometry args={[1.05 - i * 0.28, 1.3, 7]} /><meshStandardMaterial color={snow ? '#e8f3ff' : '#1f6b3a'} roughness={0.85} flatShading /></mesh>)}
      {snow && [0, 1, 2].map((i) => <mesh key={'g' + i} position={[0, 1.0 + i * 0.85, 0]}><coneGeometry args={[1.12 - i * 0.28, 1.1, 7]} /><meshStandardMaterial color="#2d6b52" roughness={0.9} flatShading /></mesh>)}
    </group>
  )
}
export function RoundTree({ x, z, s, c1 = '#2f8f3f', c2 = '#3fae4f', trunk = '#6a4528' }: { x: number; z: number; s: number; c1?: string; c2?: string; trunk?: string }) {
  return (
    <group position={[x, 0, z]} scale={s}>
      <mesh position={[0, 0.7, 0]}><cylinderGeometry args={[0.2, 0.3, 1.4, 6]} /><meshStandardMaterial color={trunk} roughness={0.9} /></mesh>
      <mesh position={[0, 2.0, 0]}><icosahedronGeometry args={[1.1, 0]} /><meshStandardMaterial color={c1} roughness={0.85} flatShading /></mesh>
      <mesh position={[0.5, 2.5, 0.2]}><icosahedronGeometry args={[0.8, 0]} /><meshStandardMaterial color={c2} roughness={0.85} flatShading /></mesh>
    </group>
  )
}
export function Palm({ x, z, s, lean = 0.2 }: { x: number; z: number; s: number; lean?: number }) {
  return (
    <group position={[x, 0, z]} scale={s} rotation={[0, x, 0]}>
      {[0, 1, 2, 3].map((i) => <mesh key={i} position={[i * lean * 0.5, 0.6 + i * 0.9, 0]} rotation={[0, 0, -lean * 0.4]}><cylinderGeometry args={[0.16 - i * 0.015, 0.2 - i * 0.015, 1, 6]} /><meshStandardMaterial color="#8b6b3d" roughness={0.9} /></mesh>)}
      <group position={[4 * lean * 0.5, 3.9, 0]}>
        {Array.from({ length: 7 }, (_, i) => <mesh key={i} rotation={[0.55, (i / 7) * 6.283, 0]} position={[Math.sin((i / 7) * 6.283) * 0.7, -0.1, Math.cos((i / 7) * 6.283) * 0.7]}><boxGeometry args={[0.35, 0.05, 1.7]} /><meshStandardMaterial color="#2f8f3f" roughness={0.8} /></mesh>)}
        <mesh position={[0, -0.2, 0]}><sphereGeometry args={[0.22, 8, 6]} /><meshStandardMaterial color="#6b4a1f" /></mesh>
      </group>
    </group>
  )
}
export function Cactus({ x, z, s }: { x: number; z: number; s: number }) {
  return (
    <group position={[x, 0, z]} scale={s}>
      <mesh position={[0, 1, 0]}><cylinderGeometry args={[0.3, 0.34, 2, 8]} /><meshStandardMaterial color="#3b8a4a" roughness={0.85} /></mesh>
      <mesh position={[0.6, 1.25, 0]}><cylinderGeometry args={[0.18, 0.2, 0.9, 8]} /><meshStandardMaterial color="#3b8a4a" /></mesh>
      <mesh position={[0.4, 0.8, 0]} rotation={[0, 0, Math.PI / 2]}><cylinderGeometry args={[0.16, 0.16, 0.5, 8]} /><meshStandardMaterial color="#3b8a4a" /></mesh>
      <mesh position={[-0.55, 1.5, 0]}><cylinderGeometry args={[0.17, 0.19, 0.8, 8]} /><meshStandardMaterial color="#3b8a4a" /></mesh>
      <mesh position={[-0.4, 1.1, 0]} rotation={[0, 0, Math.PI / 2]}><cylinderGeometry args={[0.15, 0.15, 0.45, 8]} /><meshStandardMaterial color="#3b8a4a" /></mesh>
    </group>
  )
}
export function DeadTree({ x, z, s, c = '#2a2320' }: { x: number; z: number; s: number; c?: string }) {
  return (
    <group position={[x, 0, z]} scale={s}>
      <mesh position={[0, 1.2, 0]}><cylinderGeometry args={[0.1, 0.28, 2.4, 5]} /><meshStandardMaterial color={c} roughness={1} /></mesh>
      {[[0.5, 1.9, 0.5], [-0.5, 1.6, -0.55], [0.35, 2.4, -0.3]].map(([bx, by, rz], i) => <mesh key={i} position={[bx * 0.7, by, 0]} rotation={[0, i, bx > 0 ? -0.8 : 0.8]}><cylinderGeometry args={[0.03, 0.09, 1.3, 4]} /><meshStandardMaterial color={c} roughness={1} /></mesh>)}
    </group>
  )
}
export function Tomb({ x, z, s, a = 0 }: { x: number; z: number; s: number; a?: number }) {
  return (
    <group position={[x, 0, z]} scale={s} rotation={[0, a * 0.15, 0]}>
      <mesh position={[0, 0.5, 0]}><boxGeometry args={[0.9, 1, 0.22]} /><meshStandardMaterial color="#6e6a78" roughness={0.95} flatShading /></mesh>
      <mesh position={[0, 1.0, 0]} rotation={[Math.PI / 2, 0, 0]}><cylinderGeometry args={[0.45, 0.45, 0.22, 10, 1, false, 0, Math.PI]} /><meshStandardMaterial color="#6e6a78" roughness={0.95} /></mesh>
    </group>
  )
}
export function Pumpkin({ x, z, s }: { x: number; z: number; s: number }) {
  return (
    <group position={[x, 0.4 * s, z]} scale={s}>
      <mesh scale={[1, 0.8, 1]}><sphereGeometry args={[0.5, 12, 8]} /><meshStandardMaterial color="#e8731a" emissive="#ff8a1a" emissiveIntensity={0.55} roughness={0.7} /></mesh>
      <mesh position={[0, 0.45, 0]}><cylinderGeometry args={[0.06, 0.09, 0.2, 5]} /><meshStandardMaterial color="#3d5a1e" /></mesh>
      <pointLight intensity={4} color="#ff8a1a" distance={4} position={[0, 0.2, 0.3]} />
    </group>
  )
}
export function Shroom({ x, z, s, c = '#7dff6a' }: { x: number; z: number; s: number; c?: string }) {
  return (
    <group position={[x, 0, z]} scale={s}>
      <mesh position={[0, 0.35, 0]}><cylinderGeometry args={[0.14, 0.2, 0.7, 7]} /><meshStandardMaterial color="#d9e8c0" /></mesh>
      <mesh position={[0, 0.7, 0]}><sphereGeometry args={[0.55, 12, 8, 0, 6.283, 0, 1.571]} /><meshStandardMaterial color={c} emissive={c} emissiveIntensity={0.7} /></mesh>
      <sprite position={[0, 0.8, 0]} scale={[2, 2, 1]}><spriteMaterial map={glowTex()} color={c} transparent opacity={0.4} depthWrite={false} blending={THREE.AdditiveBlending} /></sprite>
    </group>
  )
}
export function Rock({ x, z, s, c = '#6f7683', a = 0 }: { x: number; z: number; s: number; c?: string; a?: number }) {
  return <mesh position={[x, 0.3 * s, z]} rotation={[a, a * 2, 0]} scale={[s, s * 0.7, s]}><dodecahedronGeometry args={[0.6, 0]} /><meshStandardMaterial color={c} roughness={0.95} flatShading /></mesh>
}
export function IceSpike({ x, z, s, c = '#aee4ff', e = '#4cc3ff' }: { x: number; z: number; s: number; c?: string; e?: string }) {
  return <mesh position={[x, 0.9 * s, z]} scale={s}><cylinderGeometry args={[0.02, 0.4, 1.8, 6]} /><meshStandardMaterial color={c} emissive={e} emissiveIntensity={0.55} flatShading transparent opacity={0.9} roughness={0.15} /></mesh>
}
export function Torch({ x, z, color = '#ff9a3c', s = 1 }: { x: number; z: number; color?: string; s?: number }) {
  return (
    <group position={[x, 0, z]} scale={s}>
      <mesh position={[0, 0.7, 0]}><cylinderGeometry args={[0.06, 0.09, 1.4, 5]} /><meshStandardMaterial color="#3b2a1a" /></mesh>
      <sprite position={[0, 1.7, 0]} scale={[1.2, 1.6, 1]}><spriteMaterial map={glowTex()} color={color} transparent opacity={0.9} depthWrite={false} blending={THREE.AdditiveBlending} /></sprite>
      <pointLight position={[0, 1.7, 0]} intensity={5} color={color} distance={6} />
    </group>
  )
}
export function Snowman({ x, z, s }: { x: number; z: number; s: number }) {
  return (
    <group position={[x, 0, z]} scale={s}>
      {[[0.55, 0.55], [1.35, 0.4], [1.95, 0.28]].map(([y, r], i) => <mesh key={i} position={[0, y, 0]}><sphereGeometry args={[r, 12, 8]} /><meshStandardMaterial color="#f4f9ff" roughness={0.9} /></mesh>)}
      <mesh position={[0, 1.95, 0.28]} rotation={[Math.PI / 2, 0, 0]}><coneGeometry args={[0.05, 0.3, 5]} /><meshStandardMaterial color="#ff7a1a" /></mesh>
    </group>
  )
}
export function Bush({ x, z, s, c = '#2f7a3a' }: { x: number; z: number; s: number; c?: string }) {
  return <mesh position={[x, 0.4 * s, z]} scale={s}><icosahedronGeometry args={[0.6, 0]} /><meshStandardMaterial color={c} roughness={0.9} flatShading /></mesh>
}
export function Vat({ x, z, s, c = '#3a7a2a', glow = '#a3e635' }: { x: number; z: number; s: number; c?: string; glow?: string }) {
  return (
    <group position={[x, 0, z]} scale={s}>
      <mesh position={[0, 0.7, 0]}><cylinderGeometry args={[0.7, 0.7, 1.4, 12]} /><meshStandardMaterial color="#59554a" metalness={0.6} roughness={0.5} /></mesh>
      <mesh position={[0, 1.42, 0]} rotation={[-Math.PI / 2, 0, 0]}><circleGeometry args={[0.62, 14]} /><meshBasicMaterial color={glow} /></mesh>
      <sprite position={[0, 1.8, 0]} scale={[2.2, 2.2, 1]}><spriteMaterial map={glowTex()} color={glow} transparent opacity={0.5} depthWrite={false} blending={THREE.AdditiveBlending} /></sprite>
      <mesh position={[0, 0.4, 0]}><torusGeometry args={[0.72, 0.05, 6, 20]} /><meshStandardMaterial color={c} /></mesh>
    </group>
  )
}

/** Far mountains / hills / dunes as a seeded ring, never in front of the camera's opening view. */
export function Ring({ n, seed, rMin, rMax, make, skipFront = true }: { n: number; seed: number; rMin: number; rMax: number; make: (i: number, r: () => number) => ReactNode; skipFront?: boolean }) {
  const items = useMemo(() => {
    const r = rng(seed), out: { x: number; z: number; i: number; q: number }[] = []
    for (let i = 0, g = 0; out.length < n && g < n * 4; i++, g++) {
      const a = r() * Math.PI * 2, d = rMin + r() * (rMax - rMin), x = Math.cos(a) * d, z = Math.sin(a) * d - 6
      if (skipFront && z > -4 && Math.abs(x) < 52) continue
      out.push({ x, z, i: out.length, q: r() * 1e6 })
    }
    return out
  }, [n, seed, rMin, rMax, skipFront])
  return <>{items.map((m) => <group key={m.i} position={[m.x, GY, m.z]}>{make(m.i, rng(Math.floor(m.q)))}</group>)}</>
}

/** A sprite whose opacity follows a weather function (e.g. sea mist that comes and goes). */
export function Haze({ fn, color, pos, scale, seed, reduce }: { fn: (t: number) => number; color: string; pos: [number, number, number]; scale: [number, number]; seed: number; reduce: boolean }) {
  const ref = useRef<THREE.Sprite>(null)
  const tex = useMemo(() => cloudTexture(seed), [seed])
  useFrame(({ clock }) => { if (ref.current) (ref.current.material as THREE.SpriteMaterial).opacity = reduce ? 0.25 : fn(clock.elapsedTime) })
  return <sprite ref={ref} position={pos} scale={[scale[0], scale[1], 1]}><spriteMaterial map={tex} color={color} transparent opacity={0.3} depthWrite={false} /></sprite>
}
