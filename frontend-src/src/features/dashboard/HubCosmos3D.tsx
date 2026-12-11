import { Component, createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { Canvas, useFrame, useThree } from '@react-three/fiber'
import { Html, OrbitControls, PerformanceMonitor } from '@react-three/drei'
import { useAdaptive } from './adaptive'
import { useTier } from '@/lib/useTier'
import { Ready, Reveal, useRenderGate } from './hubGate'
import { ScenePoster, SnapShooter } from './scenePoster'
import * as THREE from 'three'
import { RotateCcw } from 'lucide-react'
import { useThemeStore } from '@/store/theme'
import { Hud, TopChip, chrome } from './sceneHud'
import { usePersonalize } from '@/store/personalize'
import { HubTopology } from './HubTopology'
import type { TopoLevel } from './HubTopology'

// ──────────────────────────────────────────────────────────────────────────────────────────────────────────
// Hub link topology as a real 3D space. Sender, Hub and Receiver are lit spheres placed at different depths in
// an open sky: a star shell in every direction, near dust for parallax, soft nebulae, one sun. Drag to fly around the hub, scroll to
// zoom. No grid, no floor, no axes. Rivers of light run between the bodies and their pace follows the real msg/s.
// ──────────────────────────────────────────────────────────────────────────────────────────────────────────

/** Light theme = a light sky: stars become dark ink dots, glows use normal (not additive) blending so they stay visible on white. */
export const LightCtx = createContext(false)
const useLight = () => useContext(LightCtx)
const useBlend = () => (useLight() ? THREE.NormalBlending : THREE.AdditiveBlending)

interface Props { hub: TopoLevel; sender: TopoLevel; receiver: TopoLevel; ws: TopoLevel; hubName: string | null; sendRate: number; recvRate: number; senderPort?: number | null; receiverPort?: number | null }

export const TONE: Record<TopoLevel, string> = { ok: '#34d399', warn: '#f59e0b', down: '#fb7185', idle: '#94a3b8' }
const STREAM: Record<TopoLevel, [string, string]> = { ok: ['#22d3ee', '#a78bfa'], warn: ['#fbbf24', '#f97316'], down: ['#fb7185', '#be123c'], idle: ['#94a3b8', '#64748b'] }
const PAL = {
  sender: { a: '#a5f3fc', b: '#0ea5e9', c: '#0c2a5e' },
  receiver: { a: '#fed7aa', b: '#f97316', c: '#5b1a3a' },
  hub: { a: '#f5d0fe', b: '#8b5cf6', c: '#1e1048' },
}
type Pal = { a: string; b: string; c: string }

export function rng(seed: number) { let t = seed >>> 0; return () => { t += 0x6d2b79f5; let r = Math.imul(t ^ (t >>> 15), 1 | t); r ^= r + Math.imul(r ^ (r >>> 7), 61 | r); return ((r ^ (r >>> 14)) >>> 0) / 4294967296 } }

export const glowTex = (() => { let t: THREE.CanvasTexture | null = null; return () => {
  if (t) return t
  const c = document.createElement('canvas'); c.width = c.height = 128
  const g = c.getContext('2d')!, gr = g.createRadialGradient(64, 64, 0, 64, 64, 64)
  gr.addColorStop(0, 'rgba(255,255,255,1)'); gr.addColorStop(0.25, 'rgba(255,255,255,.55)'); gr.addColorStop(1, 'rgba(255,255,255,0)')
  g.fillStyle = gr; g.fillRect(0, 0, 128, 128)
  t = new THREE.CanvasTexture(c); return t
} })()

/** Cloud-like soft texture: several overlapping radial blobs. Tinted by the sprite colour. */
export function cloudTexture(seed: number) {
  const r = rng(seed), c = document.createElement('canvas'); c.width = c.height = 256
  const g = c.getContext('2d')!
  for (let i = 0; i < 26; i++) {
    const x = 40 + r() * 176, y = 40 + r() * 176, rad = 30 + r() * 70
    const gr = g.createRadialGradient(x, y, 0, x, y, rad)
    gr.addColorStop(0, `rgba(255,255,255,${0.1 + r() * 0.16})`); gr.addColorStop(1, 'rgba(255,255,255,0)')
    g.fillStyle = gr; g.fillRect(0, 0, 256, 256)
  }
  const edge = g.createRadialGradient(128, 128, 60, 128, 128, 128)     // fade to nothing at the border so the sprite has no visible square
  edge.addColorStop(0, 'rgba(0,0,0,0)'); edge.addColorStop(1, 'rgba(0,0,0,1)')
  g.globalCompositeOperation = 'destination-out'; g.fillStyle = edge; g.fillRect(0, 0, 256, 256)
  return new THREE.CanvasTexture(c)
}

/** Surface of a gas / rock world: banded, with storms and a little noise. Wraps seamlessly horizontally. */
function planetTexture(p: Pal, seed: number, bands: number) {
  const r = rng(seed), W = 1024, H = 512, c = document.createElement('canvas'); c.width = W; c.height = H
  const g = c.getContext('2d')!
  const base = g.createLinearGradient(0, 0, 0, H)
  base.addColorStop(0, p.c); base.addColorStop(0.5, p.b); base.addColorStop(1, p.c)
  g.fillStyle = base; g.fillRect(0, 0, W, H)
  for (let i = 0; i < bands * 5; i++) {
    const y = r() * H, h = 6 + r() * 38
    g.fillStyle = r() > 0.5 ? p.a : p.c; g.globalAlpha = 0.08 + r() * 0.22
    g.fillRect(0, y, W, h)
  }
  for (let i = 0; i < 90; i++) {                                    // storms / continents: ellipses drawn twice so the seam is invisible
    const x = r() * W, y = H * 0.12 + r() * H * 0.76, rx = 8 + r() * 54, ry = 3 + r() * 16
    g.fillStyle = r() > 0.45 ? p.a : p.c; g.globalAlpha = 0.1 + r() * 0.22
    for (const dx of [0, -W, W]) { g.beginPath(); g.ellipse(x + dx, y, rx, ry, 0, 0, Math.PI * 2); g.fill() }
  }
  g.globalAlpha = 1
  const px = g.getImageData(0, 0, W, H), d = px.data                  // fine grain
  for (let i = 0; i < d.length; i += 4) { const n = (r() - 0.5) * 16; d[i] += n; d[i + 1] += n; d[i + 2] += n }
  g.putImageData(px, 0, 0)
  const t = new THREE.CanvasTexture(c); t.colorSpace = THREE.SRGBColorSpace; t.wrapS = THREE.RepeatWrapping; t.anisotropy = 4
  return t
}

function ringTexture(p: Pal) {
  const c = document.createElement('canvas'); c.width = 512; c.height = 4
  const g = c.getContext('2d')!, gr = g.createLinearGradient(0, 0, 512, 0)
  const r = rng(7)
  gr.addColorStop(0, 'rgba(255,255,255,0)')
  for (let i = 1; i < 24; i++) gr.addColorStop(i / 24, `rgba(${p.a === '#f5d0fe' ? '245,208,254' : '255,255,255'},${(0.15 + r() * 0.65).toFixed(2)})`)
  gr.addColorStop(1, 'rgba(255,255,255,0)')
  g.fillStyle = gr; g.fillRect(0, 0, 512, 4)
  const t = new THREE.CanvasTexture(c); t.colorSpace = THREE.SRGBColorSpace; return t
}

export function Stars({ count, rMin, rMax, size, seed }: { count: number; rMin: number; rMax: number; size: number; seed: number }) {
  const blend = useBlend(), light = useLight()
  const geo = useMemo(() => {
    const r = rng(seed), pos = new Float32Array(count * 3), col = new Float32Array(count * 3)
    const tints = (light ? ['#3730a3', '#0369a1', '#6d28d9', '#334155', '#be185d'] : ['#ffffff', '#cfe3ff', '#ffe9c9', '#e6d8ff', '#bfe9ff']).map((h) => new THREE.Color(h))
    for (let i = 0; i < count; i++) {
      const u = r() * 2 - 1, th = r() * Math.PI * 2, rad = rMin + r() * (rMax - rMin), s = Math.sqrt(1 - u * u)
      pos.set([rad * s * Math.cos(th), rad * u, rad * s * Math.sin(th)], i * 3)
      const k = tints[Math.floor(r() * tints.length)], b = light ? 0.55 + Math.pow(r(), 2) * 0.45 : 0.35 + Math.pow(r(), 2.2) * 0.65
      col.set([k.r * b, k.g * b, k.b * b], i * 3)
    }
    const g = new THREE.BufferGeometry(); g.setAttribute('position', new THREE.BufferAttribute(pos, 3)); g.setAttribute('color', new THREE.BufferAttribute(col, 3)); return g
  }, [count, rMin, rMax, seed, light])
  return <points geometry={geo}><pointsMaterial map={glowTex()} size={light ? size * 1.5 : size} sizeAttenuation vertexColors transparent opacity={light ? 0.75 : 1} depthWrite={false} blending={blend} /></points>
}

function Nebulae() {
  const blend = useBlend(), light = useLight()
  const items = useMemo(() => {
    const defs: [string, number, number, number, number][] = [['#7c3aed', -70, 25, -90, 150], ['#ec4899', 85, -20, -70, 130], ['#06b6d4', 20, 55, -120, 150], ['#4f46e5', -95, -35, 30, 140], ['#a21caf', 60, 40, 95, 120], ['#0ea5e9', -30, -60, 105, 130]]
    return defs.map(([color, x, y, z, s], i) => ({ color, x, y, z, s, tex: cloudTexture(100 + i) }))
  }, [])
  return <>{items.map((n, i) => <sprite key={i} position={[n.x, n.y, n.z]} scale={[n.s, n.s, 1]}><spriteMaterial map={n.tex} color={n.color} transparent opacity={light ? 0.3 : 0.5} depthWrite={false} blending={blend} /></sprite>)}</>
}

/** Comets: they enter the scene cold and azure, turn white-hot, then glow orange and finally magma-red as they cross the sky,
 *  with a tail that cools from the head's colour to dark ember. Only a few are ever on screen: after leaving the sky each one
 *  waits 6-16 s before it comes back on a new line. */
const TAIL = 28
const RAMP = ['#7dd3fc', '#e0f2fe', '#fff4d6', '#ffc04d', '#ff7a1a', '#e8330c', '#a3120a'].map((h) => new THREE.Color(h))
const EMBER = new THREE.Color('#5a0d06')
const heat = (p: number, out: THREE.Color) => {
  const x = Math.min(0.9999, Math.max(0, p)) * (RAMP.length - 1), i = Math.floor(x)
  return out.copy(RAMP[i]).lerp(RAMP[i + 1], x - i)
}
function Comets({ count, reduce }: { count: number; reduce: boolean }) {
  const tex = useMemo(() => glowTex(), [])
  const blend = useBlend(), light = useLight()
  const groups = useRef<(THREE.Group | null)[]>([])
  const mats = useRef<(THREE.SpriteMaterial | null)[][]>([])
  const tmp = useMemo(() => new THREE.Color(), [])
  const st = useMemo(() => Array.from({ length: count }, (_, i) => {
    const r = rng(500 + i * 17), size = 1.8 + r() * 1.0
    const spawn = (wait: number) => {
      const a = r() * Math.PI * 2, el = (r() - 0.5) * 1.1, R = 85 + r() * 35
      const start = new THREE.Vector3(Math.cos(a) * Math.cos(el) * R, Math.sin(el) * R * 0.7, Math.sin(a) * Math.cos(el) * R)
      const off = new THREE.Vector3((r() - 0.5) * 70, (r() - 0.5) * 36, (r() - 0.5) * 70)     // aim near (not at) the middle: some pass close
      const dir = off.clone().sub(start).normalize()
      return { pos: start, dir, speed: 13 + r() * 8, size, traveled: 0, total: R * 1.9, wait }
    }
    const c = spawn(i * 6 + 2 + r() * 3)                  // staggered start: at most one comet on screen in the first seconds
    return { spawn, c }
  }), [count])
  useFrame((_, dt) => {
    if (reduce) return
    const d = Math.min(dt, 0.25)
    st.forEach((e, i) => {
      const c = e.c, g = groups.current[i]
      if (c.wait > 0) { c.wait -= d; if (g) g.visible = false; return }
      c.pos.addScaledVector(c.dir, c.speed * d); c.traveled += c.speed * d
      if (c.pos.length() > 175 || c.traveled > c.total * 1.4) { e.c = e.spawn(6 + Math.random() * 10); return }
      if (!g) return
      g.visible = true
      g.position.copy(c.pos); g.lookAt(c.pos.x + c.dir.x, c.pos.y + c.dir.y, c.pos.z + c.dir.z)
      const p = c.traveled / c.total
      const ms = mats.current[i]; if (!ms) return
      heat(p, tmp)
      ms[0]?.color.copy(tmp); ms[1]?.color.copy(tmp).lerp(RAMP[2], 0.55)
      for (let k = 0; k < TAIL; k++) { const m = ms[2 + k]; if (m) m.color.copy(tmp).lerp(EMBER, Math.pow((k + 1) / TAIL, 0.8)) }
    })
  })
  return (
    <>
      {st.map((e, i) => (
        <group key={i} visible={false} ref={(el) => { groups.current[i] = el; if (el) el.lookAt(e.c.pos.x + e.c.dir.x, e.c.pos.y + e.c.dir.y, e.c.pos.z + e.c.dir.z) }} position={e.c.pos}>
          <sprite scale={[e.c.size * 3.6, e.c.size * 3.6, 1]}><spriteMaterial ref={(m) => { (mats.current[i] ??= [])[0] = m }} map={tex} color="#7dd3fc" transparent depthWrite={false} blending={blend} /></sprite>
          <sprite scale={[e.c.size * 1.3, e.c.size * 1.3, 1]}><spriteMaterial ref={(m) => { (mats.current[i] ??= [])[1] = m }} map={tex} color="#ffffff" transparent depthWrite={false} blending={blend} /></sprite>
          {Array.from({ length: TAIL }, (_, k) => {
            const t = (k + 1) / TAIL
            return (
              <sprite key={k} position={[0, 0, -k * 0.9 * e.c.size]} scale={[e.c.size * 2.4 * (1 - t * 0.85), e.c.size * 2.4 * (1 - t * 0.85), 1]}>
                <spriteMaterial ref={(m) => { (mats.current[i] ??= [])[2 + k] = m }} map={tex} color="#38bdf8" transparent opacity={(1 - t) * (light ? 0.9 : 0.8)} depthWrite={false} blending={blend} />
              </sprite>
            )
          })}
        </group>
      ))}
    </>
  )
}

/** Stars in layers that turn at different speeds (far = slow, near = faster): this is what makes the sky read as depth when you orbit. */
function StarLayers({ reduce }: { reduce: boolean }) {
  const blend = useBlend(), light = useLight()
  const far = useRef<THREE.Group>(null), mid = useRef<THREE.Group>(null), near = useRef<THREE.Group>(null), tw = useRef<THREE.PointsMaterial>(null)
  useFrame(({ clock }, dt) => {
    if (reduce) return
    if (far.current) far.current.rotation.y += dt * 0.004
    if (mid.current) mid.current.rotation.y -= dt * 0.011
    if (near.current) { near.current.rotation.y += dt * 0.024; near.current.rotation.x = Math.sin(clock.elapsedTime * 0.05) * 0.04 }
    if (tw.current) tw.current.opacity = 0.55 + Math.sin(clock.elapsedTime * 2.1) * 0.25
  })
  const tex = useMemo(() => glowTex(), [])
  const twinkle = useMemo(() => {
    const r = rng(77), n = 260, pos = new Float32Array(n * 3)
    for (let i = 0; i < n; i++) { const u = r() * 2 - 1, th = r() * 6.283, rad = 70 + r() * 110, q = Math.sqrt(1 - u * u); pos.set([rad * q * Math.cos(th), rad * u, rad * q * Math.sin(th)], i * 3) }
    const g = new THREE.BufferGeometry(); g.setAttribute('position', new THREE.BufferAttribute(pos, 3)); return g
  }, [])
  return (
    <>
      <group ref={far}><Stars count={3600} rMin={90} rMax={190} size={0.9} seed={11} /></group>
      <group ref={mid}><Stars count={900} rMin={45} rMax={90} size={0.75} seed={31} /><points geometry={twinkle}><pointsMaterial ref={tw} map={tex} size={1.6} color={light ? "#4338ca" : "#ffffff"} transparent depthWrite={false} blending={blend} sizeAttenuation /></points></group>
      <group ref={near}><Stars count={380} rMin={24} rMax={60} size={0.55} seed={23} /><Stars count={90} rMin={8} rMax={22} size={0.32} seed={41} /></group>
    </>
  )
}

/** The one sun: a bright flare far away in the direction the light comes from, so shadows on the worlds make sense when you orbit. */
const SUN = new THREE.Vector3(-0.62, 0.42, 0.66).normalize()
function Sun() {
  const blend = useBlend(), light = useLight()
  const p = SUN.clone().multiplyScalar(120)
  return (
    <group position={p}>
      <sprite scale={[46, 46, 1]}><spriteMaterial map={glowTex()} color="#fff3d6" transparent depthWrite={false} blending={blend} opacity={0.9} /></sprite>
      <sprite scale={[130, 130, 1]}><spriteMaterial map={glowTex()} color="#ffb86b" transparent depthWrite={false} blending={blend} opacity={0.28} /></sprite>
    </group>
  )
}

const ATMO_VERT = 'varying vec3 vN; varying vec3 vV; void main(){ vN = normalize(normalMatrix * normal); vec4 mv = modelViewMatrix * vec4(position, 1.0); vV = normalize(-mv.xyz); gl_Position = projectionMatrix * mv; }'
const ATMO_FRAG = 'uniform vec3 uColor; uniform float uPow; uniform float uGain; varying vec3 vN; varying vec3 vV; void main(){ float f = pow(1.0 - clamp(dot(vN, vV), 0.0, 1.0), uPow) * uGain; gl_FragColor = vec4(uColor * f, f); }'

function Planet({ pos, r, pal, level, seed, bands, ring, spin, reduce, name, sub, tilt = 0.25, bodyRef, occluders }: {
  bodyRef: React.RefObject<THREE.Mesh>; occluders: React.RefObject<THREE.Mesh>[]; pos: [number, number, number]; r: number; pal: Pal; level: TopoLevel; seed: number; bands: number; ring?: boolean; spin: number; reduce: boolean; name: string; sub: ReactNode; tilt?: number
}) {
  const blend = useBlend(), light = useLight()
  const tex = useMemo(() => planetTexture(pal, seed, bands), [pal, seed, bands])
  const rtex = useMemo(() => (ring ? ringTexture(pal) : null), [ring, pal])
  const ringGeo = useMemo(() => {
    if (!ring) return null
    const inner = r * 1.55, outer = r * 2.45, g = new THREE.RingGeometry(inner, outer, 160, 1)
    const p = g.attributes.position, uv = g.attributes.uv
    for (let i = 0; i < p.count; i++) uv.setXY(i, (Math.hypot(p.getX(i), p.getY(i)) - inner) / (outer - inner), 0.5)    // radial mapping
    return g
  }, [ring, r])
  const body = bodyRef
  const uni = useMemo(() => ({ uColor: { value: new THREE.Color(TONE[level]) }, uPow: { value: 3.4 }, uGain: { value: 1.1 } }), [])   // eslint-disable-line react-hooks/exhaustive-deps
  uni.uColor.value.set(TONE[level])
  const alive = level === 'ok' || level === 'warn'
  useFrame((_, dt) => { if (body.current && alive && !reduce) body.current.rotation.y += dt * spin })
  return (
    <group position={pos}>
      <group rotation={[0, 0, tilt]}>
        <mesh ref={body}><sphereGeometry args={[r, 64, 48]} /><meshStandardMaterial map={tex} roughness={0.92} metalness={0} emissive={pal.c} emissiveIntensity={0.12} /></mesh>
        <mesh scale={1.16}><sphereGeometry args={[r, 48, 32]} /><shaderMaterial vertexShader={ATMO_VERT} fragmentShader={ATMO_FRAG} uniforms={uni} transparent depthWrite={false} blending={THREE.AdditiveBlending} side={THREE.FrontSide} /></mesh>
        {ring && ringGeo && rtex && <mesh geometry={ringGeo} rotation={[-Math.PI / 2 + 0.38, 0, 0.18]}><meshBasicMaterial map={rtex} color={pal.a} transparent opacity={0.8} side={THREE.DoubleSide} depthWrite={false} /></mesh>}
      </group>
      <Html position={[0, -(r + 0.95), 0]} center occlude={occluders} zIndexRange={[20, 0]} style={{ pointerEvents: 'none', transition: 'opacity .25s' }}>
        <div className="select-none whitespace-nowrap text-center leading-tight" style={{ textShadow: light ? '0 1px 5px rgba(255,255,255,.95)' : '0 1px 6px rgba(0,0,0,.85)' }}>
          <div className="text-[13px] font-extrabold" style={{ color: light ? '#0f172a' : '#f8fafc' }}>{name}</div>
          <div className="text-[11px] font-medium" style={{ color: light ? '#3730a3' : '#c7d2fe' }}>{sub}</div>
        </div>
      </Html>
    </group>
  )
}

export function River({ from, to, fromR, toR, bow, rate, level, reduce, width = 0.2, label, colors }: { colors?: [string, string]; from: THREE.Vector3; to: THREE.Vector3; fromR: number; toR: number; bow: THREE.Vector3; rate: number; level: TopoLevel; reduce: boolean; width?: number; label?: boolean }) {
  const blend = useBlend(), light = useLight()
  const curve = useMemo(() => {
    const dir = to.clone().sub(from).normalize()
    const a = from.clone().addScaledVector(dir, fromR * 1.08), b = to.clone().addScaledVector(dir, -toR * 1.08)
    const mid = a.clone().add(b).multiplyScalar(0.5).add(bow)
    return new THREE.CatmullRomCurve3([a, a.clone().lerp(mid, 0.5).addScaledVector(bow, 0.15), mid, mid.clone().lerp(b, 0.5).addScaledVector(bow, 0.15), b])
  }, [from, to, fromR, toR, bow])
  const [c1, c2] = colors && level === 'ok' ? colors : STREAM[level]
  const live = level === 'ok' && rate >= 0.5
  const f = Math.max(0, Math.min(1, Math.log10(rate + 1) / 4))            // same log scale as the 2D version: 10/s and 5 000/s look clearly different
  const N = live ? Math.min(160, 14 + Math.round(146 * f)) : 0
  const secs = 3.4 - 2.9 * f
  const tube = useMemo(() => new THREE.TubeGeometry(curve, 72, width * (0.55 + 0.9 * f), 10, false), [curve, width, f])
  const halo = useMemo(() => new THREE.TubeGeometry(curve, 72, width * (0.55 + 0.9 * f) * 2.4, 10, false), [curve, width, f])
  const pts = useRef<THREE.Points>(null)
  const seeds = useMemo(() => { const r = rng(5); return Array.from({ length: 160 }, () => ({ o: r(), dx: (r() - 0.5), dy: (r() - 0.5), s: 0.7 + r() * 0.6 })) }, [])
  const geo = useMemo(() => {
    const g = new THREE.BufferGeometry()
    g.setAttribute('position', new THREE.BufferAttribute(new Float32Array(160 * 3), 3)); g.setAttribute('color', new THREE.BufferAttribute(new Float32Array(160 * 3), 3)); return g
  }, [])
  const ca = useMemo(() => new THREE.Color(c1), [c1]), cb = useMemo(() => new THREE.Color(c2), [c2]), tmp = useMemo(() => new THREE.Color(), [])
  const P = useMemo(() => new THREE.Vector3(), [])
  const drawn = useRef(0)
  useFrame(({ clock }) => {
    const g = pts.current?.geometry; if (!g) return
    const pos = g.attributes.position as THREE.BufferAttribute, col = g.attributes.color as THREE.BufferAttribute
    const t0 = reduce ? 0 : clock.elapsedTime / secs
    for (let i = 0; i < N; i++) {
      const s = seeds[i], u = (s.o + t0 * s.s) % 1
      curve.getPointAt(u, P)
      pos.setXYZ(i, P.x + s.dx * width * 1.4, P.y + s.dy * width * 1.4, P.z)
      tmp.copy(ca).lerp(cb, u); col.setXYZ(i, tmp.r, tmp.g, tmp.b)
    }
    pos.needsUpdate = col.needsUpdate = true
    g.setDrawRange(0, N); drawn.current = N
  })
  const mid = curve.getPointAt(0.5)
  return (
    <group>
      <mesh geometry={tube}><meshBasicMaterial color={c1} transparent opacity={(live ? 0.2 : 0.07) * (light ? 2.6 : 1)} depthWrite={false} blending={blend} /></mesh>
      <mesh geometry={halo}><meshBasicMaterial color={c2} transparent opacity={(live ? 0.06 : 0.02) * (light ? 3 : 1)} depthWrite={false} blending={blend} /></mesh>
      <points ref={pts} geometry={geo} frustumCulled={false}><pointsMaterial map={glowTex()} size={0.55} sizeAttenuation vertexColors transparent depthWrite={false} blending={blend} /></points>
      {label && live && (
        <Html position={mid.toArray()} center zIndexRange={[20, 0]} style={{ pointerEvents: 'none' }}>
          <span className="whitespace-nowrap rounded-full px-2.5 py-1 text-[16px] font-bold" style={{ background: light ? "rgba(255,255,255,.8)" : "rgba(0,0,0,.4)", color: light ? "#075985" : "#cffafe" }}>{Math.round(rate).toLocaleString()} msg/s</span>
        </Html>
      )}
    </group>
  )
}

function Moon({ center, orbit, reduce }: { center: THREE.Vector3; orbit: number; reduce: boolean }) {
  const ref = useRef<THREE.Group>(null)
  useFrame(({ clock }) => { if (ref.current && !reduce) ref.current.rotation.y = clock.elapsedTime * 0.35 })
  return (
    <group position={center} rotation={[0.45, 0, 0.2]}>
      <group ref={ref}><mesh position={[orbit, 0, 0]}><sphereGeometry args={[0.32, 24, 18]} /><meshStandardMaterial color="#e9d5ff" roughness={0.9} emissive="#6d28d9" emissiveIntensity={0.25} /></mesh></group>
    </group>
  )
}

// ── Orbits: the hub sits in the centre orbit system (inner rings + moon); sender and receiver ride one big outer orbit that goes round the hub ──
const OUTER_R = 9.6, OUTER_TILT = 1.25     // points on the x axis are unchanged by the tilt, so sender (-R) and receiver (+R) sit exactly on the ring
function Orbits({ center, reduce }: { center: THREE.Vector3; reduce: boolean }) {
  const blend = useBlend(), light = useLight()
  const sats = useRef<(THREE.Group | null)[]>([])
  const col = light ? '#4338ca' : '#a5b4fc'
  useFrame(({ clock }) => { if (reduce) return; sats.current.forEach((g, i) => { if (g) g.rotation.z = clock.elapsedTime * (0.05 + i * 0.012) * (i % 2 ? -1 : 1) + i * 2.1 }) })
  const ring = (r: number, o: number, w = 0.025) => <mesh><torusGeometry args={[r, w, 6, 160]} /><meshBasicMaterial color={col} transparent opacity={o} depthWrite={false} blending={blend} /></mesh>
  return (
    <group position={center}>
      <group rotation={[OUTER_TILT, 0, 0]}>
        {ring(OUTER_R, light ? 0.55 : 0.4, 0.035)}
        {ring(OUTER_R + 0.35, light ? 0.18 : 0.12, 0.02)}
        {[0, 1, 2].map((i) => (
          <group key={i} ref={(g) => { sats.current[i] = g }}>
            <mesh position={[OUTER_R, 0, 0]}><sphereGeometry args={[0.16 + i * 0.03, 12, 10]} /><meshStandardMaterial color="#cbd5e1" emissive={col} emissiveIntensity={0.6} roughness={0.5} /></mesh>
          </group>
        ))}
      </group>
      <group rotation={[0.45, 0, 0.2]}>{ring(4.9, light ? 0.4 : 0.28)}</group>
      <group rotation={[0.9, 0.3, 0]}>{ring(6.3, light ? 0.22 : 0.14, 0.02)}</group>
    </group>
  )
}

// ── Far sky: different KINDS of stars, not just dots: flare stars with diffraction spikes, binary pairs, and a few distant spiral galaxies ──
const skyTex = (() => {
  const cache: Record<string, THREE.CanvasTexture> = {}
  return (kind: 'spike' | 'galaxy') => {
    if (cache[kind]) return cache[kind]
    const c = document.createElement('canvas'); c.width = c.height = 128
    const g = c.getContext('2d')!
    if (kind === 'spike') {
      const rg = g.createRadialGradient(64, 64, 0, 64, 64, 30); rg.addColorStop(0, 'rgba(255,255,255,1)'); rg.addColorStop(0.2, 'rgba(255,255,255,.55)'); rg.addColorStop(1, 'rgba(255,255,255,0)')
      g.fillStyle = rg; g.fillRect(0, 0, 128, 128)
      for (const [x0, y0, x1, y1] of [[0, 64, 128, 64], [64, 0, 64, 128]]) {
        const lg = g.createLinearGradient(x0, y0, x1, y1); lg.addColorStop(0, 'rgba(255,255,255,0)'); lg.addColorStop(0.5, 'rgba(255,255,255,.95)'); lg.addColorStop(1, 'rgba(255,255,255,0)')
        g.fillStyle = lg; if (x0 === 0) g.fillRect(0, 63, 128, 2); else g.fillRect(63, 0, 2, 128)
      }
    } else {
      g.translate(64, 64); g.rotate(-0.5); g.scale(1, 0.48)
      const core = g.createRadialGradient(0, 0, 0, 0, 0, 56); core.addColorStop(0, 'rgba(255,255,255,.95)'); core.addColorStop(0.25, 'rgba(255,255,255,.35)'); core.addColorStop(1, 'rgba(255,255,255,0)')
      g.fillStyle = core; g.beginPath(); g.arc(0, 0, 56, 0, 7); g.fill()
      const r = rng(4)
      for (let arm = 0; arm < 2; arm++) for (let i = 0; i < 160; i++) {
        const t = i / 160, a = t * 5 + arm * Math.PI, rad = 6 + t * 50, x = Math.cos(a) * rad + (r() - 0.5) * 6, y = Math.sin(a) * rad + (r() - 0.5) * 6
        g.fillStyle = `rgba(255,255,255,${0.7 - t * 0.5})`; g.fillRect(x, y, 1.6, 1.6)
      }
    }
    const t = new THREE.CanvasTexture(c); t.colorSpace = THREE.SRGBColorSpace; cache[kind] = t; return t
  }
})()
function DeepSky() {
  const blend = useBlend(), light = useLight()
  const items = useMemo(() => {
    const r = rng(77), out: { kind: 'spike' | 'galaxy'; p: THREE.Vector3; s: number; c: string; rot: number }[] = []
    const tints = light ? ['#3730a3', '#be185d', '#0369a1', '#6d28d9'] : ['#bfdbfe', '#fde68a', '#fecaca', '#e9d5ff', '#a7f3d0']
    const place = (rad: number) => { const u = r() * 1.2 - 0.6, th = r() * Math.PI * 2, sq = Math.sqrt(1 - u * u); return new THREE.Vector3(rad * sq * Math.cos(th), rad * u, rad * sq * Math.sin(th) - 40) }
    for (let i = 0; i < 26; i++) out.push({ kind: 'spike', p: place(150 + r() * 120), s: 5 + r() * 9, c: tints[Math.floor(r() * tints.length)], rot: (r() - 0.5) * 0.8 })
    for (let i = 0; i < 9; i++) { const p = place(170 + r() * 90), c1 = tints[Math.floor(r() * tints.length)], c2 = tints[Math.floor(r() * tints.length)]; out.push({ kind: 'spike', p, s: 4, c: c1, rot: 0 }, { kind: 'spike', p: p.clone().add(new THREE.Vector3(2.4, 0.9, 0)), s: 2.8, c: c2, rot: 0 }) }
    for (let i = 0; i < 6; i++) out.push({ kind: 'galaxy', p: place(230 + r() * 60), s: 26 + r() * 22, c: tints[Math.floor(r() * tints.length)], rot: r() * 3 })
    return out
  }, [light])
  return <>{items.map((it, i) => (
    <sprite key={i} position={it.p} scale={[it.s, it.s, 1]}><spriteMaterial map={skyTex(it.kind)} color={it.c} rotation={it.rot} transparent opacity={it.kind === 'galaxy' ? (light ? 0.55 : 0.6) : light ? 0.8 : 0.9} depthWrite={false} blending={blend} /></sprite>
  ))}</>
}

// ── A spaceship crosses the far background now and then: first after ~14 s, then every 45-95 s. Never while motion is reduced. ──
function Spaceship({ reduce }: { reduce: boolean }) {
  const light = useLight()
  const g = useRef<THREE.Group>(null)
  const nav = useRef<THREE.MeshBasicMaterial>(null)
  const st = useRef({ next: 14, start: 0, dur: 20, y: 6, z: -50, dir: 1, on: false, r: rng(31) })
  useFrame(({ clock }) => {
    const m = g.current; if (!m) return
    const t = clock.elapsedTime, s = st.current
    if (reduce) { m.visible = false; return }
    if (!s.on && t >= s.next) { s.on = true; s.start = t; s.dur = 17 + s.r() * 8; s.y = -4 + s.r() * 14; s.z = -42 - s.r() * 22; s.dir = s.r() > 0.5 ? 1 : -1 }
    if (!s.on) { m.visible = false; return }
    const u = (t - s.start) / s.dur
    if (u >= 1) { s.on = false; s.next = t + 45 + s.r() * 50; m.visible = false; return }
    m.visible = true
    m.position.set(s.dir * (-62 + 124 * u), s.y + Math.sin(u * 5) * 0.8, s.z)
    m.rotation.set(0, s.dir > 0 ? 0 : Math.PI, Math.sin(u * 5) * 0.06)
    if (nav.current) nav.current.color.set(Math.floor(t * 2) % 2 ? '#ef4444' : '#22c55e')
  })
  const hull = light ? '#475569' : '#cbd5e1', dark = light ? '#1e293b' : '#64748b'
  return (
    <group ref={g} visible={false} scale={1.6}>
      <mesh rotation={[0, 0, -Math.PI / 2]}><cylinderGeometry args={[0.38, 0.5, 2.6, 12]} /><meshStandardMaterial color={hull} metalness={0.6} roughness={0.35} /></mesh>
      <mesh position={[1.75, 0, 0]} rotation={[0, 0, -Math.PI / 2]}><coneGeometry args={[0.38, 1, 12]} /><meshStandardMaterial color={dark} metalness={0.5} roughness={0.4} /></mesh>
      <mesh position={[-0.3, 0, 0]}><boxGeometry args={[1.2, 0.08, 2.3]} /><meshStandardMaterial color={dark} metalness={0.5} roughness={0.5} /></mesh>
      <mesh position={[-0.6, 0.42, 0]}><boxGeometry args={[0.8, 0.5, 0.08]} /><meshStandardMaterial color={dark} /></mesh>
      <mesh position={[0.9, 0.2, 0]}><sphereGeometry args={[0.22, 12, 8]} /><meshStandardMaterial color="#7dd3fc" emissive="#38bdf8" emissiveIntensity={0.8} /></mesh>
      <sprite position={[-1.8, 0, 0]} scale={[2.6, 1.4, 1]}><spriteMaterial map={glowTex()} color="#38bdf8" transparent opacity={0.9} depthWrite={false} blending={THREE.AdditiveBlending} /></sprite>
      <mesh position={[-0.2, 0, 1.15]}><sphereGeometry args={[0.07, 8, 6]} /><meshBasicMaterial ref={nav} color="#ef4444" /></mesh>
      <mesh position={[-0.2, 0, -1.15]}><sphereGeometry args={[0.07, 8, 6]} /><meshBasicMaterial color="#e2e8f0" /></mesh>
    </group>
  )
}

function Cosmos({ hub, sender, receiver, ws, hubName, sendRate, recvRate, senderPort, receiverPort, reduce }: Props & { reduce: boolean }) {
  const light = useLight()
  const sendOk: TopoLevel = sender === 'ok' && hub === 'ok' ? 'ok' : sender === 'down' || hub === 'down' ? 'down' : sender === 'warn' ? 'warn' : 'idle'
  const recvOk: TopoLevel = receiver === 'ok' && hub === 'ok' ? 'ok' : receiver === 'down' || hub === 'down' ? 'down' : receiver === 'warn' ? 'warn' : 'idle'
  // the classic map layout: sender | hub | receiver in one row (seen straight on at first, free to orbit afterwards)
  const P = useMemo(() => ({ s: new THREE.Vector3(-9.6, 0.4, 0), h: new THREE.Vector3(0, 0.4, 0), r: new THREE.Vector3(9.6, 0.4, 0) }), [])
  const bow = useMemo(() => ({ s: new THREE.Vector3(0, 1.6, -1.2), r: new THREE.Vector3(0, -1.5, 1.2) }), [])
  const bs = useRef<THREE.Mesh>(null), bh = useRef<THREE.Mesh>(null), br = useRef<THREE.Mesh>(null)
  const G = light ? '#15803d' : '#86efac'
  const up = (l: TopoLevel) => (l === 'ok' || l === 'warn' ? '● connected' : '○ offline')
  return (
    <>
      <color attach="background" args={[light ? '#e6edfc' : '#04041a']} />
      <ambientLight intensity={light ? 0.75 : 0.42} />
      <directionalLight position={SUN.clone().multiplyScalar(40).toArray()} intensity={3.1} color="#fff1dc" />
      <pointLight position={[14, -8, -12]} intensity={90} color="#6366f1" distance={60} />
      <StarLayers reduce={reduce} />
      <DeepSky />
      <Comets count={3} reduce={reduce} />
      <Spaceship reduce={reduce} />
      <Orbits center={P.h} reduce={reduce} />
      <Nebulae />
      <Sun />
      <Planet bodyRef={bs} occluders={[bh, br]} pos={P.s.toArray()} r={1.75} pal={PAL.sender} level={sender} seed={3} bands={4} spin={0.22} reduce={reduce} name="Sender" sub={<>order session<br /><span style={{ color: sender === 'ok' || sender === 'warn' ? G : '#64748b' }}>{up(sender)}{senderPort ? ` · port ${senderPort}` : ''}</span></>} />
      <Planet bodyRef={bh} occluders={[bs, br]} pos={P.h.toArray()} r={2.9} pal={PAL.hub} level={hub} seed={9} bands={5} ring spin={0.12} reduce={reduce} tilt={0.3} name="HUB" sub={<>{hubName ?? 'no active hub'}<br /><span style={{ color: hub === 'ok' || hub === 'warn' ? G : '#64748b' }}>{up(hub)}</span></>} />
      <Planet bodyRef={br} occluders={[bs, bh]} pos={P.r.toArray()} r={1.75} pal={PAL.receiver} level={receiver} seed={5} bands={3} spin={0.18} reduce={reduce} name="Receiver" sub={<>response session<br /><span style={{ color: receiver === 'ok' || receiver === 'warn' ? G : '#64748b' }}>{up(receiver)}{receiverPort ? ` · port ${receiverPort}` : ''}</span></>} />
      <River from={P.s} to={P.h} fromR={1.75} toR={2.9} bow={bow.s} rate={sendRate} level={sendOk} reduce={reduce} label />
      <River from={P.h} to={P.r} fromR={2.9} toR={1.75} bow={bow.r} rate={recvRate} level={recvOk} reduce={reduce} label />
      {hub === 'ok' && <Moon center={P.h} orbit={4.9} reduce={reduce} />}
    </>
  )
}

export class Boundary extends Component<{ fallback: ReactNode; children: ReactNode }, { failed: boolean }> {
  state = { failed: false }
  static getDerivedStateFromError() { return { failed: true } }
  render() { return this.state.failed ? this.props.fallback : this.props.children }
}

/** Drops to a still image-only fallback (the flat map) only when the browser cannot create a WebGL context at all. */
export const webgl = (() => { let v: boolean | null = null; return () => { if (v === null) { try { const c = document.createElement('canvas'); v = !!(c.getContext('webgl2') || c.getContext('webgl')) } catch { v = false } } return v } })()

/** The opening view: straight on, framed so all four worlds and their captions fit whatever the box shape. Reset view returns to it. */
const HOME_TARGET = new THREE.Vector3(0, -2.1, 0)
export function Rig({ api, camY = 0.2, look, halfW = 15.5, halfH = 8.4 }: { api: React.MutableRefObject<{ fit: () => void; touched: boolean } | null>; camY?: number; look?: THREE.Vector3; halfW?: number; halfH?: number }) {
  const camera = useThree((st) => st.camera) as THREE.PerspectiveCamera
  const size = useThree((st) => st.size)
  const controls = useThree((st) => st.controls) as unknown as { target: THREE.Vector3; update: () => void; saveState: () => void } | null
  const fit = useCallback(() => {
    const aspect = size.width / Math.max(1, size.height), t = Math.tan((camera.fov * Math.PI) / 360)
    const dist = Math.max(18, halfW / (t * aspect), halfH / t)       // half-width 15.5 / half-height 8.4 must fit (a little air around the captions)
    const tgt = look ?? HOME_TARGET
    camera.position.set(0, camY, dist); camera.up.set(0, 1, 0)
    if (controls) { controls.target.copy(tgt); controls.update(); controls.saveState() } else camera.lookAt(tgt)
  }, [camera, size, controls, camY, look, halfW, halfH])
  useEffect(() => { api.current = { fit: () => { api.current!.touched = false; fit() }, touched: api.current?.touched ?? false }; if (!api.current.touched) fit() }, [fit, api])
  return null
}

/** Very weak machines (<=2 cores, <=2 GB, or the browser's Data Saver) get the light flat map automatically: no switch is shown, the 3D space is the normal view. */
export const lowPower = () => {
  const n = navigator as Navigator & { deviceMemory?: number; connection?: { saveData?: boolean } }
  return (n.hardwareConcurrency ?? 8) <= 2 || (n.deviceMemory ?? 8) <= 2 || !!n.connection?.saveData
}

export function HubCosmos3D(props: Props) {
  const light = !useThemeStore((x) => x.isDark)
  const motion = usePersonalize((s) => s.motion)
  const reduce = useThemeStore((s) => s.reduceMotion) || motion === 'off'
  const box = useRef<HTMLDivElement>(null)
  const ctl = useRef<any>(null)
  const rig = useRef<{ fit: () => void; touched: boolean } | null>(null)
  const tier = useTier()
  const A = useAdaptive(tier === 'high' ? 2 : tier === 'mid' ? 1.5 : 1)
  const idleTimer = useRef<ReturnType<typeof setTimeout>>()
  useEffect(() => () => clearTimeout(idleTimer.current), [])
  const gate = useRenderGate(box), [shown, setShown] = useState(false)
  const label = `Hub link topology in 3D. Hub ${props.hub}, sender ${props.sender}, receiver ${props.receiver}. Sending ${Math.round(props.sendRate)} messages per second, receiving ${Math.round(props.recvRate)}.`
  if (!webgl() || lowPower() || tier === 'flat') return <HubTopology {...props} />
  const run = gate
  return (
    <div ref={box} className="relative overflow-hidden rounded-xl border border-border" style={{ height: 'clamp(380px, calc(100vh - 290px), 680px)', cursor: 'grab', background: light ? '#e6edfc' : '#04041a' }} role="group" aria-label={label}>
      <Boundary fallback={<HubTopology {...props} />}>
        {(
          <Canvas frameloop={!run ? 'never' : reduce ? 'demand' : 'always'} dpr={A.dpr} camera={{ position: [0, 0.9, 24], fov: 46, near: 0.1, far: 600 }} gl={{ antialias: true, powerPreference: 'high-performance' }}>
            <Ready after onReady={() => setShown(true)} />
            <LightCtx.Provider value={light}><Cosmos {...props} reduce={reduce} /></LightCtx.Provider>
            <OrbitControls ref={ctl} makeDefault enableDamping dampingFactor={0.07} enablePan={false} rotateSpeed={0.75} zoomSpeed={0.8}
              minDistance={7} maxDistance={64} target={[0, -2.1, 0]}
              onStart={() => { A.onStart(); if (rig.current) rig.current.touched = true }} onEnd={A.onEnd} />
            <PerformanceMonitor ms={300} iterations={8} bounds={() => [26, 58]} flipflops={1} onFallback={A.decline} />
            <Rig api={rig} />
            <SnapShooter look="cosmos" light={light} ready={shown} />
          </Canvas>
        )}
      </Boundary>
      <Reveal on={shown}><ScenePoster look="cosmos" /></Reveal>
      <TopChip props={props} light={light} flat />
      <button type="button" onClick={() => rig.current?.fit()} className="absolute end-2 top-2 inline-flex items-center gap-1 rounded-xl border px-2.5 py-1.5 text-[11px] font-semibold" style={chrome(light)}>
        <RotateCcw className="h-3 w-3" aria-hidden /> Reset view
      </button>
      <Hud props={props} light={light} flat />
    </div>
  )
}
