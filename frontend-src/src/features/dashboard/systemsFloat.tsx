import { useEffect, useLayoutEffect, useMemo, useRef } from 'react'
import { useFrame } from '@react-three/fiber'
import * as THREE from 'three'
import type { TopoLevel } from './HubTopology'
import { glowTex, rng } from './HubCosmos3D'

// "Computer Systems", floating in a digital space: each system rides on its own circuit-board slab that hovers above an endless glowing grid.
// The data streams are rivers like in Cosmos: the number of glowing packets, their speed and the thickness of the stream follow the REAL msg/s.

const Metal = ({ c = '#0b1326', m = 0.8, r = 0.35 }: { c?: string; m?: number; r?: number }) => <meshStandardMaterial color={c} metalness={m} roughness={r} />
const Glow = ({ c, k = 2.4 }: { c: string; k?: number }) => <meshStandardMaterial color={c} emissive={c} emissiveIntensity={k} toneMapped={false} />

// ------------------------------------------------------------------ circuit-board texture
const TEX_CACHE = new Map<string, readonly [THREE.CanvasTexture, THREE.CanvasTexture]>()
/** Circuit-board textures, drawn once per theme/seed/density and then shared (never redrawn on re-mount). `dens` thins the traces and chips out. */
export function circuitTextures(light: boolean, seed: number, dens = 1, S = 1024) {
  const key = `${light}|${seed}|${dens}|${S}`, hit = TEX_CACHE.get(key)
  if (hit) return hit
  const out = drawCircuit(light, seed, dens, S)
  TEX_CACHE.set(key, out)
  return out
}
function drawCircuit(light: boolean, seed: number, dens: number, S: number) {
  const mk = () => { const c = document.createElement('canvas'); c.width = c.height = S; return c }
  const col = mk(), glow = mk(), g = col.getContext('2d')!, e = glow.getContext('2d')!, r = rng(seed)
  g.fillStyle = light ? '#dbe6f3' : '#071428'; g.fillRect(0, 0, S, S); e.fillStyle = '#000'; e.fillRect(0, 0, S, S)
  const DIRS = [[1, 0], [0, 1], [-1, 0], [0, -1], [1, 1], [1, -1], [-1, 1], [-1, -1]], STEP = S / 32, K = S / 1024
  for (let t = 0; t < Math.round(70 * dens); t++) {
    let x = Math.floor(r() * 32) * STEP, y = Math.floor(r() * 32) * STEP, d = Math.floor(r() * 8)
    const bright = r() < 0.4, pts: [number, number][] = [[x, y]]
    for (let s = 0; s < 4 + Math.floor(r() * 8); s++) { if (r() < 0.5) d = (d + (r() < 0.5 ? 1 : 7)) % 8; const len = 1 + Math.floor(r() * 4); x += DIRS[d][0] * STEP * len; y += DIRS[d][1] * STEP * len; pts.push([x, y]) }
    for (const [ctx, c, w] of [[g, light ? '#7da6d6' : '#17436f', 5], [e, bright ? '#38bdf8' : '#1d5f9a', 4]] as const) {
      ctx.strokeStyle = c; ctx.lineWidth = w * K; ctx.lineJoin = 'round'; ctx.beginPath(); pts.forEach(([px, py], i) => (i ? ctx.lineTo(px, py) : ctx.moveTo(px, py))); ctx.stroke()
      ctx.fillStyle = c; ctx.beginPath(); ctx.arc(pts[0][0], pts[0][1], 8, 0, 6.3); ctx.fill(); ctx.beginPath(); ctx.arc(x, y, 8, 0, 6.3); ctx.fill()
    }
  }
  for (let k = 0; k < Math.max(1, Math.round(7 * dens)); k++) {   // chips
    const x = (60 + r() * 800) * K, y = (60 + r() * 800) * K, w = (70 + r() * 90) * K, h = (50 + r() * 70) * K
    g.fillStyle = light ? '#b3c7de' : '#0b1a33'; g.fillRect(x, y, w, h); g.strokeStyle = light ? '#4b78b0' : '#2a7bc0'; g.lineWidth = 3; g.strokeRect(x, y, w, h)
    e.strokeStyle = '#38bdf8'; e.lineWidth = 3; e.strokeRect(x, y, w, h)
    for (let p = 0; p < 8; p++) { const px = x + 8 + p * ((w - 16) / 7); for (const [ctx, c] of [[g, '#2a7bc0'], [e, '#2a7bc0']] as const) { ctx.fillStyle = c; ctx.fillRect(px - 2, y - 10, 4, 10); ctx.fillRect(px - 2, y + h, 4, 10) } }
  }
  const T = (c: HTMLCanvasElement, srgb: boolean) => { const t = new THREE.CanvasTexture(c); t.wrapS = t.wrapT = THREE.RepeatWrapping; t.anisotropy = 8; if (srgb) t.colorSpace = THREE.SRGBColorSpace; return t }
  return [T(col, true), T(glow, true)] as const
}

/** A hovering circuit-board slab (rectangle or disc): traces and chips on top that glow, lit edges, stepped underside, a soft engine glow below. */
export function CircuitSlab({ shape, w, d, light, seed, tone }: { shape: 'rect' | 'disc'; w: number; d: number; light: boolean; seed: number; tone: string }) {
  const [map, em] = useMemo(() => circuitTextures(light, seed), [light, seed])
  const rep = shape === 'rect' ? [w / 30, d / 30] : [d / 15, d / 15]
  map.repeat.set(rep[0], rep[1]); em.repeat.set(rep[0], rep[1])
  const body = '#0b1326'
  const rect = shape === 'rect'
  return (
    <group>
      <mesh position={[0, -0.6, 0]}>{rect ? <boxGeometry args={[w, 1.2, d]} /> : <cylinderGeometry args={[d, d, 1.2, 72]} />}<Metal c={light ? '#9fb0c6' : body} /></mesh>
      <mesh position={[0, 0.02, 0]} rotation={[-Math.PI / 2, 0, 0]}>{rect ? <planeGeometry args={[w - 0.4, d - 0.4]} /> : <circleGeometry args={[d - 0.2, 72]} />}<meshStandardMaterial map={map} emissiveMap={em} emissive="#ffffff" emissiveIntensity={light ? 0 : 1.5} metalness={0.5} roughness={0.45} /></mesh>
      {rect
        ? <>{[-1, 1].map((s) => <mesh key={s} position={[0, 0.08, s * (d / 2)]}><boxGeometry args={[w, 0.14, 0.24]} /><Glow c={tone} k={3} /></mesh>)}{[-1, 1].map((s) => <mesh key={s} position={[s * (w / 2), 0.08, 0]}><boxGeometry args={[0.24, 0.14, d]} /><Glow c="#ff9d2e" k={2.4} /></mesh>)}</>
        : <><mesh position={[0, 0.08, 0]} rotation={[Math.PI / 2, 0, 0]}><torusGeometry args={[d, 0.14, 8, 120]} /><Glow c={tone} k={3} /></mesh><mesh position={[0, -0.9, 0]} rotation={[Math.PI / 2, 0, 0]}><torusGeometry args={[d * 1.0, 0.1, 8, 120]} /><Glow c="#ff9d2e" k={2.4} /></mesh></>}
      {[0.82, 0.6, 0.38].map((k, i) => <mesh key={i} position={[0, -1.7 - i * 1.1, 0]}>{rect ? <boxGeometry args={[w * k, 0.9, d * k]} /> : <cylinderGeometry args={[d * k, d * k, 0.9, 48]} />}<Metal c={light ? '#8aa0bb' : '#0a1122'} /></mesh>)}
      {[0.82, 0.6, 0.38].map((k, i) => <mesh key={`g${i}`} position={[0, -1.25 - i * 1.1, 0]} rotation={[Math.PI / 2, 0, 0]}>{rect ? <planeGeometry args={[0.1, 0.1]} /> : <torusGeometry args={[d * k, 0.07, 6, 90]} />}<Glow c={i % 2 ? '#ff9d2e' : tone} k={2.6} /></mesh>)}
      <mesh position={[0, -5.4, 0]} rotation={[Math.PI / 2, 0, 0]}><circleGeometry args={[(rect ? Math.min(w, d) : d) * 0.3, 40]} /><meshBasicMaterial color={tone} toneMapped={false} /></mesh>
      <sprite position={[0, -6.6, 0]} scale={[(rect ? w : d * 2) * 0.7, (rect ? w : d * 2) * 0.7, 1]}><spriteMaterial map={glowTex()} color={tone} transparent opacity={0.3} depthWrite={false} blending={THREE.AdditiveBlending} toneMapped={false} /></sprite>
    </group>
  )
}

// ------------------------------------------------------------------ the endless grid far below
export function CyberFloor({ light }: { light: boolean }) {
  const tex = useMemo(() => {
    const c = document.createElement('canvas'); c.width = c.height = 512; const g = c.getContext('2d')!
    g.fillStyle = light ? '#e3edf8' : '#050a1c'; g.fillRect(0, 0, 512, 512)
    for (let i = 0; i < 8; i++) { g.strokeStyle = light ? (i === 0 ? '#5f8fcf' : '#a9c4e6') : (i === 0 ? '#2f9bff' : '#12447a'); g.lineWidth = i === 0 ? 5 : 2; g.beginPath(); g.moveTo(i * 64 + 1, 0); g.lineTo(i * 64 + 1, 512); g.moveTo(0, i * 64 + 1); g.lineTo(512, i * 64 + 1); g.stroke() }
    const t = new THREE.CanvasTexture(c); t.wrapS = t.wrapT = THREE.RepeatWrapping; t.repeat.set(70, 70); t.anisotropy = 16; t.colorSpace = THREE.SRGBColorSpace
    return t
  }, [light])
  useEffect(() => () => tex.dispose(), [tex])
  return <mesh position={[0, -36, 0]} rotation={[-Math.PI / 2, 0, 0]}><planeGeometry args={[3000, 3000]} /><meshBasicMaterial map={tex} /></mesh>
}

// ------------------------------------------------------------------ slowly drifting chips and cubes
export function FloatingBits({ light, reduce }: { light: boolean; reduce: boolean }) {
  const cubes = useRef<THREE.InstancedMesh>(null)
  const N = 44
  const bits = useMemo(() => { const r = rng(33); return Array.from({ length: N }, () => { let x = 0, y = 0, z = 0; do { const a = r() * 6.2832, d = 30 + r() * 150; x = Math.cos(a) * d; z = Math.sin(a) * d; y = -22 + r() * 80 } while (Math.abs(x) < 52 && Math.abs(z) < 24 && y < 36); return { x, y, z, s: 1 + r() * 3.6, sp: 0.15 + r() * 0.4, ph: r() * 6.3, c: ['#38bdf8', '#a78bfa', '#ff9d2e', '#22e07a'][Math.floor(r() * 4)] } }) }, [])
  useLayoutEffect(() => { const c = new THREE.Color(); bits.forEach((b, i) => cubes.current?.setColorAt(i, c.set(b.c).multiplyScalar(light ? 0.9 : 1.6))); if (cubes.current?.instanceColor) cubes.current.instanceColor.needsUpdate = true }, [bits, light])
  const o = useMemo(() => new THREE.Object3D(), [])
  useFrame(({ clock }) => {
    const t = reduce ? 0 : clock.elapsedTime, m = cubes.current; if (!m) return
    bits.forEach((b, i) => { o.position.set(b.x, b.y + Math.sin(t * b.sp + b.ph) * 1.6, b.z); o.rotation.set(t * b.sp * 0.7 + b.ph, t * b.sp, 0); o.scale.setScalar(b.s); o.updateMatrix(); m.setMatrixAt(i, o.matrix) })
    m.instanceMatrix.needsUpdate = true
  })
  return <instancedMesh ref={cubes} args={[undefined, undefined, N]} frustumCulled={false}><boxGeometry args={[1, 1, 1]} /><meshBasicMaterial transparent opacity={light ? 0.5 : 0.55} toneMapped={false} /></instancedMesh>
}

// ------------------------------------------------------------------ the data river (same idea as Cosmos)
const TONE: Record<TopoLevel, [string, string]> = { ok: ['#38bdf8', '#e0f7ff'], warn: ['#fbbf24', '#fde68a'], down: ['#f43f5e', '#fecdd3'], idle: ['#64748b', '#94a3b8'] }
/** A river of glowing packets along a path. More packets, faster flow and a thicker stream as the real rate grows (log scale: 10/s and 5 000/s look clearly different). */
export function DataRiver({ points, rate, level, c1, c2, reduce, light, width = 0.8 }: { points: THREE.Vector3[]; rate: number; level: TopoLevel; c1: string; c2: string; reduce: boolean; light: boolean; width?: number }) {
  const curve = useMemo(() => new THREE.CatmullRomCurve3(points, false, 'catmullrom', 0.5), [points])
  const [a, b] = level === 'ok' || level === 'idle' ? [c1, c2] : TONE[level]
  const live = level === 'ok' && rate >= 0.5
  const f = Math.max(0, Math.min(1, Math.log10(rate + 1) / 4))
  const N = live ? Math.min(220, 18 + Math.round(200 * f)) : 0
  const w = width * (0.55 + 0.9 * f) * (light ? 0.55 : 1)
  const tube = useMemo(() => new THREE.TubeGeometry(curve, 90, w, 10, false), [curve, w])
  const halo = useMemo(() => new THREE.TubeGeometry(curve, 90, w * 2.4, 10, false), [curve, w])
  const core = useMemo(() => new THREE.TubeGeometry(curve, 90, w * 0.3, 8, false), [curve, w])
  useEffect(() => () => { tube.dispose(); halo.dispose(); core.dispose() }, [tube, halo, core])
  const pts = useRef<THREE.Points>(null), phase = useRef(0), speed = useRef(0)
  const seeds = useMemo(() => { const r = rng(5); return Array.from({ length: 220 }, () => ({ o: r(), dx: r() - 0.5, dy: r() - 0.5, s: 0.7 + r() * 0.6 })) }, [])
  const geo = useMemo(() => { const g = new THREE.BufferGeometry(); g.setAttribute('position', new THREE.BufferAttribute(new Float32Array(220 * 3), 3)); g.setAttribute('color', new THREE.BufferAttribute(new Float32Array(220 * 3), 3)); return g }, [])
  useEffect(() => () => geo.dispose(), [geo])
  const ca = useMemo(() => new THREE.Color(a), [a]), cb = useMemo(() => new THREE.Color(b), [b]), tmp = useMemo(() => new THREE.Color(), []), P = useMemo(() => new THREE.Vector3(), [])
  useFrame((_, dt) => {
    const g = pts.current?.geometry; if (!g) return
    const target = live ? 1 / (3.6 - 3.0 * f) : 0
    speed.current += (target - speed.current) * Math.min(1, dt * 3)           // eases when the rate changes: no jumps
    if (!reduce) phase.current += dt * speed.current
    const pos = g.attributes.position as THREE.BufferAttribute, col = g.attributes.color as THREE.BufferAttribute
    for (let i = 0; i < N; i++) {
      const s = seeds[i], u = (s.o + phase.current * s.s) % 1
      curve.getPointAt(u, P)
      pos.setXYZ(i, P.x + s.dx * w * 1.6, P.y + s.dy * w * 1.6, P.z)
      tmp.copy(ca).lerp(cb, u); col.setXYZ(i, tmp.r, tmp.g, tmp.b)
    }
    pos.needsUpdate = col.needsUpdate = true; g.setDrawRange(0, N)
  })
  const blend = light ? THREE.NormalBlending : THREE.AdditiveBlending
  return (
    <group>
      <mesh geometry={tube}><meshBasicMaterial color={a} transparent opacity={live ? (light ? 0.55 : 0.34) : (light ? 0.8 : 0.5)} depthWrite={false} blending={blend} toneMapped={false} /></mesh>
      <mesh geometry={core}><meshBasicMaterial color={b} transparent opacity={light ? 0.95 : live ? 0.75 : 0.6} depthWrite={false} toneMapped={false} /></mesh>
      <mesh geometry={halo}><meshBasicMaterial color={b} transparent opacity={(live ? 0.1 : 0.14) * (light ? 1.2 : 1)} depthWrite={false} blending={blend} toneMapped={false} /></mesh>
      <points ref={pts} geometry={geo} frustumCulled={false}><pointsMaterial map={glowTex()} size={light ? 1.8 : 1.5} sizeAttenuation vertexColors transparent depthWrite={false} blending={blend} toneMapped={false} /></points>
    </group>
  )
}
