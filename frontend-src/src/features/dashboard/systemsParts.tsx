import { useEffect, useLayoutEffect, useMemo, useRef } from 'react'
import { useFrame } from '@react-three/fiber'
import * as THREE from 'three'
import type { TopoLevel } from './HubTopology'
import { cloudTexture, glowTex, rng } from './HubCosmos3D'

// Parts of the "Computer Systems" space station: stacked server tiers around a glowing column, a ring of floating hologram panels, a hologram globe,
// two console platforms with a floating crystal / cube, and the sky (planet, nebula, stars, city lights, ships). Everything decorative has a FIXED size.

export const NODE_TONE: Record<TopoLevel, string> = { ok: '#38bdf8', warn: '#fbbf24', down: '#ef4444', idle: '#64748b' }

// ------------------------------------------------------------------ canvases
function vnoise(x: number, y: number, s: number) {
  const h = (a: number, b: number) => { const v = Math.sin(a * 127.1 + b * 311.7 + s * 74.7) * 43758.5453; return v - Math.floor(v) }
  const xi = Math.floor(x), yi = Math.floor(y), xf = x - xi, yf = y - yi, u = xf * xf * (3 - 2 * xf), v = yf * yf * (3 - 2 * yf)
  return (h(xi, yi) * (1 - u) + h(xi + 1, yi) * u) * (1 - v) + (h(xi, yi + 1) * (1 - u) + h(xi + 1, yi + 1) * u) * v
}
const fbm = (x: number, y: number, s: number) => { let a = 0.5, t = 0, f = 1; for (let o = 0; o < 5; o++) { t += a * vnoise(x * f, y * f, s + o); f *= 2.03; a *= 0.5 } return t }

/** A planet surface: [colour map, city-light map]. `earth` = oceans + continents with lights; otherwise a cloudy blue-white world. */
export function planetTextures(seed: number, earth: boolean, W = 320, H = 160) {
  const c = document.createElement('canvas'), l = document.createElement('canvas'); c.width = l.width = W; c.height = l.height = H
  const g = c.getContext('2d')!, gl = l.getContext('2d')!, im = g.createImageData(W, H), lm = gl.createImageData(W, H), r = rng(seed)
  for (let y = 0; y < H; y++) for (let x = 0; x < W; x++) {
    const n = fbm((x * 320 / W) / 70, (y * 160 / H) / 70, seed), cl = fbm((x * 320 / W) / 40 + 9, (y * 160 / H) / 30, seed + 5), i = (y * W + x) * 4, lat = Math.abs(y / H - 0.5) * 2
    let R: number, G: number, B: number, L = 0
    if (earth) {
      if (n > 0.52) { const k = Math.min(1, (n - 0.52) * 4); R = 30 + 60 * k; G = 70 + 50 * k; B = 60; if (lat > 0.8) { R = G = B = 220 } if (r() < 0.05 && n > 0.54) L = 255 }
      else { const d = n / 0.52; R = 6 + 10 * d; G = 24 + 50 * d; B = 70 + 90 * d }
      const w = Math.max(0, cl - 0.55) * 3; R += w * 200; G += w * 205; B += w * 215
    } else {
      const k = Math.min(1, Math.max(0, (cl - 0.35) * 2.2)); R = 40 + 160 * k; G = 90 + 130 * k; B = 150 + 100 * k; if (n > 0.55) { R *= 0.6; G *= 0.8; B *= 0.9 }
    }
    im.data[i] = R; im.data[i + 1] = G; im.data[i + 2] = B; im.data[i + 3] = 255
    lm.data[i] = 255; lm.data[i + 1] = 200; lm.data[i + 2] = 120; lm.data[i + 3] = L
  }
  g.putImageData(im, 0, 0); gl.putImageData(lm, 0, 0)
  const a = new THREE.CanvasTexture(c), b = new THREE.CanvasTexture(l); a.colorSpace = THREE.SRGBColorSpace; b.colorSpace = THREE.SRGBColorSpace; a.anisotropy = b.anisotropy = 8
  return [a, b] as const
}

/** A UI panel for the hologram ring and the consoles: header bar, then code lines / bars / a graph / a list. */
export function uiTexture(kind: number, color: string, text?: string) {
  const c = document.createElement('canvas'); c.width = 320; c.height = 200
  const g = c.getContext('2d')!, r = rng(kind * 17 + 3)
  g.fillStyle = 'rgba(4,14,38,.86)'; g.fillRect(0, 0, 320, 200)
  g.strokeStyle = color; g.lineWidth = 3; g.strokeRect(2, 2, 316, 196)
  g.fillStyle = color; g.globalAlpha = 0.9; g.fillRect(10, 10, 90 + r() * 80, 12); g.globalAlpha = 0.35; g.fillRect(10, 30, 300, 2); g.globalAlpha = 1
  if (text) { g.font = 'bold 34px monospace'; g.textAlign = 'center'; g.fillStyle = color; g.fillText(text, 160, 118); return tex(c) }
  const k = kind % 4
  if (k === 0) for (let i = 0; i < 9; i++) { g.globalAlpha = 0.4 + r() * 0.5; g.fillStyle = i % 3 === 0 ? '#fbbf24' : color; g.fillRect(14 + (i % 2) * 18, 44 + i * 16, 40 + r() * 190, 7) }
  else if (k === 1) for (let i = 0; i < 12; i++) { g.globalAlpha = 0.85; g.fillStyle = color; const h = 20 + r() * 110; g.fillRect(16 + i * 24, 182 - h, 16, h) }
  else if (k === 2) { g.strokeStyle = color; g.lineWidth = 3; g.beginPath(); for (let i = 0; i <= 30; i++) { const y = 120 - 45 * (0.5 + 0.4 * Math.sin(i * 0.45 + kind) + 0.2 * Math.sin(i * 1.3)); i ? g.lineTo(16 + i * 9.8, y) : g.moveTo(16, y) } g.stroke() }
  else for (let i = 0; i < 6; i++) { g.globalAlpha = 0.9; g.fillStyle = i % 2 ? '#a78bfa' : color; g.beginPath(); g.arc(24, 54 + i * 24, 5, 0, 6.3); g.fill(); g.globalAlpha = 0.6; g.fillRect(40, 51 + i * 24, 80 + r() * 150, 6) }
  return tex(c)
}
function tex(c: HTMLCanvasElement) { const t = new THREE.CanvasTexture(c); t.colorSpace = THREE.SRGBColorSpace; t.anisotropy = 8; return t }

// ------------------------------------------------------------------ small pieces
function Lights({ n, r, y, colors, size = 0.16, boost = 2.4, up = false }: { n: number; r: number; y: number; colors: string[]; size?: number; boost?: number; up?: boolean }) {
  const ref = useRef<THREE.InstancedMesh>(null)
  useLayoutEffect(() => {
    const m = ref.current; if (!m) return; const d = new THREE.Object3D(), c = new THREE.Color()
    for (let i = 0; i < n; i++) { const a = (i / n) * 6.2832; d.position.set(Math.cos(a) * r, y, Math.sin(a) * r); d.rotation.set(0, -a, 0); d.updateMatrix(); m.setMatrixAt(i, d.matrix); m.setColorAt(i, c.set(colors[i % colors.length]).multiplyScalar(boost)) }
    m.instanceMatrix.needsUpdate = true; if (m.instanceColor) m.instanceColor.needsUpdate = true
  }, [n, r, y, colors, boost])
  return <instancedMesh ref={ref} args={[undefined, undefined, n]} frustumCulled={false}><boxGeometry args={up ? [size, size * 2.4, size] : [size * 2.2, size, size]} /><meshBasicMaterial toneMapped={false} /></instancedMesh>
}
const Metal = ({ c = '#1b2433', m = 0.85, r = 0.34 }: { c?: string; m?: number; r?: number }) => <meshStandardMaterial color={c} metalness={m} roughness={r} />
const Glow = ({ c, k = 2.4 }: { c: string; k?: number }) => <meshStandardMaterial color={c} emissive={c} emissiveIntensity={k} toneMapped={false} />
function Halo({ c, s, o = 0.6, pos = [0, 0, 0] as [number, number, number] }: { c: string; s: number; o?: number; pos?: [number, number, number] }) {
  return <sprite position={pos} scale={[s, s, 1]}><spriteMaterial map={glowTex()} color={c} transparent opacity={o} depthWrite={false} blending={THREE.AdditiveBlending} toneMapped={false} /></sprite>
}

/** A server tier: a thick disc with glowing rim lights and a ring of server cabinets around it. */
export function Tier({ r, y, h = 1.1, a1, a2, racks = 20, rackH = 2.6, spin = 0, reduce }: { r: number; y: number; h?: number; a1: string; a2: string; racks?: number; rackH?: number; spin?: number; reduce: boolean }) {
  const rk = useRef<THREE.InstancedMesh>(null), win = useRef<THREE.InstancedMesh>(null), grp = useRef<THREE.Group>(null)
  useLayoutEffect(() => {
    const d = new THREE.Object3D(), c = new THREE.Color()
    for (let i = 0; i < racks; i++) {
      const a = (i / racks) * 6.2832, rr = r - 1.5
      d.position.set(Math.cos(a) * rr, h + rackH / 2, Math.sin(a) * rr); d.rotation.set(0, -a + Math.PI / 2, 0); d.scale.set(1.5, rackH * (0.8 + ((i * 37) % 5) * 0.07), 1.0); d.updateMatrix(); rk.current?.setMatrixAt(i, d.matrix)
      d.position.set(Math.cos(a) * (rr + 0.52), h + rackH * 0.55, Math.sin(a) * (rr + 0.52)); d.scale.set(1.1, 0.12 + ((i * 11) % 4) * 0.08, 0.05); d.updateMatrix(); win.current?.setMatrixAt(i, d.matrix); win.current?.setColorAt(i, c.set(i % 3 === 0 ? a2 : a1).multiplyScalar(2.2))
    }
    if (rk.current) rk.current.instanceMatrix.needsUpdate = true; if (win.current) { win.current.instanceMatrix.needsUpdate = true; if (win.current.instanceColor) win.current.instanceColor.needsUpdate = true }
  }, [r, h, racks, rackH, a1, a2])
  useFrame((_, dt) => { if (grp.current && spin && !reduce) grp.current.rotation.y += dt * spin })
  const cols = useMemo(() => [a1, a2, '#ff9d2e', a1], [a1, a2])
  return (
    <group position={[0, y, 0]}>
      <mesh position={[0, h / 2, 0]}><cylinderGeometry args={[r, r * 1.04, h, 72]} /><Metal /></mesh>
      <mesh position={[0, h + 0.02, 0]} rotation={[-Math.PI / 2, 0, 0]}><ringGeometry args={[r * 0.35, r * 0.98, 72]} /><meshStandardMaterial color="#0c1a2e" metalness={0.9} roughness={0.25} /></mesh>
      <mesh position={[0, h, 0]} rotation={[Math.PI / 2, 0, 0]}><torusGeometry args={[r * 0.99, 0.07, 10, 120]} /><Glow c={a1} k={3} /></mesh>
      <mesh position={[0, 0.05, 0]} rotation={[Math.PI / 2, 0, 0]}><torusGeometry args={[r * 1.0, 0.06, 10, 120]} /><Glow c={a2} k={2.6} /></mesh>
      <mesh position={[0, h * 0.5, 0]} rotation={[Math.PI / 2, 0, 0]}><torusGeometry args={[r * 1.045, 0.16, 8, 120]} /><Metal c="#2a3a52" /></mesh>
      <Lights n={Math.round(r * 5)} r={r * 1.04} y={h * 0.5} colors={cols} size={0.2} />
      <group ref={grp}>
        <instancedMesh ref={rk} args={[undefined, undefined, racks]} frustumCulled={false}><boxGeometry args={[1, 1, 1]} /><Metal c="#0f1828" m={0.7} r={0.4} /></instancedMesh>
        <instancedMesh ref={win} args={[undefined, undefined, racks]} frustumCulled={false}><boxGeometry args={[1, 1, 1]} /><meshBasicMaterial toneMapped={false} /></instancedMesh>
      </group>
      <pointLight position={[0, h + 1.5, 0]} color={a1} intensity={r * 26} distance={r * 3} decay={2} />
    </group>
  )
}

/** The glowing column through the middle of the hub: a glass tube full of server blocks around a bright core beam. */
export function Column({ h, a1, a2, level, reduce }: { h: number; a1: string; a2: string; level: TopoLevel; reduce: boolean }) {
  const beam = useRef<THREE.Mesh>(null), blocks = useRef<THREE.InstancedMesh>(null), wins = useRef<THREE.InstancedMesh>(null)
  const core = NODE_TONE[level] === NODE_TONE.ok ? a1 : NODE_TONE[level]
  const items = useMemo(() => { const r = rng(21); return Array.from({ length: 46 }, (_, i) => { const a = r() * 6.2832, d = 1.0 + r() * 1.5; return { x: Math.cos(a) * d, z: Math.sin(a) * d, y: 1.5 + r() * (h - 4), w: 0.5 + r() * 0.7, hh: 0.9 + r() * 2.2, i } }) }, [h])
  useLayoutEffect(() => {
    const d = new THREE.Object3D(), c = new THREE.Color()
    items.forEach((b, i) => { d.position.set(b.x, b.y, b.z); d.scale.set(b.w, b.hh, b.w); d.rotation.set(0, i, 0); d.updateMatrix(); blocks.current?.setMatrixAt(i, d.matrix)
      d.position.set(b.x * 1.0, b.y + 0.1, b.z); d.scale.set(b.w * 0.5, b.hh * 0.5, b.w * 1.02); d.updateMatrix(); wins.current?.setMatrixAt(i, d.matrix); wins.current?.setColorAt(i, c.set(i % 4 === 0 ? '#ff9d2e' : i % 2 ? a1 : a2).multiplyScalar(1.8)) })
    if (blocks.current) blocks.current.instanceMatrix.needsUpdate = true; if (wins.current) { wins.current.instanceMatrix.needsUpdate = true; if (wins.current.instanceColor) wins.current.instanceColor.needsUpdate = true }
  }, [items, a1, a2])
  useFrame(({ clock }) => { if (beam.current && !reduce) (beam.current.material as THREE.MeshBasicMaterial).opacity = (level === 'idle' ? 0.15 : 0.5) + 0.12 * Math.sin(clock.elapsedTime * 2) })
  return (
    <group>
      <mesh ref={beam} position={[0, h / 2, 0]}><cylinderGeometry args={[0.55, 0.55, h, 24, 1, true]} /><meshBasicMaterial color={core} transparent opacity={0.5} depthWrite={false} blending={THREE.AdditiveBlending} toneMapped={false} /></mesh>
      <mesh position={[0, h / 2, 0]}><cylinderGeometry args={[0.13, 0.13, h, 12]} /><meshBasicMaterial color={new THREE.Color(core).multiplyScalar(3)} toneMapped={false} /></mesh>
      <mesh position={[0, h / 2, 0]}><cylinderGeometry args={[3.7, 3.7, h, 40, 1, true]} /><meshPhysicalMaterial color="#6fb5ff" transparent opacity={0.1} roughness={0.05} metalness={0.1} side={THREE.DoubleSide} depthWrite={false} /></mesh>
      <instancedMesh ref={blocks} args={[undefined, undefined, items.length]} frustumCulled={false}><boxGeometry args={[1, 1, 1]} /><Metal c="#101a2c" m={0.7} r={0.35} /></instancedMesh>
      <instancedMesh ref={wins} args={[undefined, undefined, items.length]} frustumCulled={false}><boxGeometry args={[1, 1, 1]} /><meshBasicMaterial toneMapped={false} /></instancedMesh>
      {[0.3, 0.55, 0.8].map((k, i) => <mesh key={i} position={[0, h * k, 0]} rotation={[Math.PI / 2, 0, 0]}><torusGeometry args={[3.75, 0.08, 8, 64]} /><Glow c={i === 1 ? a2 : a1} k={2.6} /></mesh>)}
      <Halo c={core} s={14} o={level === 'idle' ? 0.08 : 0.28} pos={[0, h * 0.45, 0]} />
      <pointLight position={[0, h * 0.5, 0]} color={core} intensity={400} distance={46} decay={2} />
    </group>
  )
}

/** A ring of floating hologram panels that slowly turns around the tower. */
export function HoloRing({ y, r, n, a1, a2, reduce }: { y: number; r: number; n: number; a1: string; a2: string; reduce: boolean }) {
  const g = useRef<THREE.Group>(null)
  const texs = useMemo(() => [0, 1, 2, 3, 4, 5].map((k) => uiTexture(k, k % 3 === 2 ? a2 : a1)), [a1, a2])
  useEffect(() => () => texs.forEach((t) => t.dispose()), [texs])
  useFrame((_, dt) => { if (g.current && !reduce) g.current.rotation.y += dt * 0.09 })
  return (
    <group position={[0, y, 0]}>
      <group ref={g}>
        {Array.from({ length: n }, (_, i) => { const a = (i / n) * 6.2832; return (
          <mesh key={i} position={[Math.cos(a) * r, Math.sin(i * 1.7) * 0.5, Math.sin(a) * r]} rotation={[0, -a + Math.PI / 2, 0]}><planeGeometry args={[3.6, 2.25]} /><meshBasicMaterial map={texs[i % 6]} transparent opacity={0.94} side={THREE.DoubleSide} toneMapped={false} /></mesh>) })}
      </group>
      {[-1.9, 1.9].map((dy, i) => <mesh key={i} position={[0, dy, 0]} rotation={[Math.PI / 2, 0, 0]}><torusGeometry args={[r + 0.3, 0.07, 8, 140]} /><Glow c={a1} k={2.8} /></mesh>)}
      <mesh rotation={[Math.PI / 2, 0, 0]}><torusGeometry args={[r - 0.6, 0.03, 6, 140]} /><Glow c={a2} k={2} /></mesh>
    </group>
  )
}

/** The hologram globe on the base: land, ocean and city lights, a wire shell, orbit rings with satellites. */
export function Globe({ y, r, a1, a2, reduce }: { y: number; r: number; a1: string; a2: string; reduce: boolean }) {
  const [map, lights] = useMemo(() => planetTextures(5, true), [])
  const ball = useRef<THREE.Mesh>(null), orbs = useRef<THREE.Group>(null)
  useEffect(() => () => { map.dispose(); lights.dispose() }, [map, lights])
  useFrame((_, dt) => { if (reduce) return; if (ball.current) ball.current.rotation.y += dt * 0.12; if (orbs.current) orbs.current.rotation.y += dt * 0.3 })
  return (
    <group position={[0, y, 0]}>
      <mesh ref={ball}><sphereGeometry args={[r, 64, 48]} /><meshStandardMaterial map={map} emissiveMap={lights} emissive="#ffd9a0" emissiveIntensity={1.6} roughness={0.55} metalness={0.15} /></mesh>
      <mesh><sphereGeometry args={[r * 1.05, 40, 28]} /><meshBasicMaterial color={a1} wireframe transparent opacity={0.22} toneMapped={false} /></mesh>
      <mesh><sphereGeometry args={[r * 1.1, 40, 28]} /><meshBasicMaterial color={a1} transparent opacity={0.1} depthWrite={false} blending={THREE.AdditiveBlending} side={THREE.BackSide} toneMapped={false} /></mesh>
      <group ref={orbs}>
        {[[0.3, 0, 1.45, a1], [-0.5, 0.4, 1.7, a2], [1.1, -0.3, 1.95, '#ff9d2e']].map(([rx, rz, k, c], i) => (
          <group key={i} rotation={[rx as number, 0, rz as number]}>
            <mesh rotation={[Math.PI / 2, 0, 0]}><torusGeometry args={[r * (k as number), 0.035, 8, 120]} /><Glow c={c as string} k={2.4} /></mesh>
            <mesh position={[r * (k as number), 0, 0]}><sphereGeometry args={[0.18, 12, 10]} /><Glow c={c as string} k={3} /></mesh>
          </group>))}
      </group>
      <Halo c={a1} s={r * 5} o={0.35} />
      <pointLight color={a1} intensity={160} distance={26} decay={2} />
    </group>
  )
}

// ------------------------------------------------------------------ side stations
export function Console({ x, y, side, level, accent, accent2, reduce }: { x: number; y: number; side: -1 | 1; level: TopoLevel; accent: string; accent2: string; reduce: boolean }) {
  const tone = level === 'ok' ? accent : NODE_TONE[level], gem = useRef<THREE.Group>(null), rings = useRef<THREE.Group>(null)
  const screens = useMemo(() => (level === 'ok' ? [0, 1, 2].map((k) => uiTexture(side > 0 ? k + 1 : k, side > 0 ? accent2 : accent)) : [uiTexture(2, tone, level === 'down' ? 'LINK DOWN' : level === 'warn' ? 'CONNECTING' : 'OFFLINE')]), [level, side, accent, accent2, tone])
  useEffect(() => () => screens.forEach((t) => t.dispose()), [screens])
  useFrame(({ clock }, dt) => { if (reduce) return; if (gem.current) { gem.current.rotation.y += dt * 0.6; gem.current.position.y = 7.2 + Math.sin(clock.elapsedTime * 1.1 + x) * 0.25 } if (rings.current) rings.current.rotation.y -= dt * 0.7 })
  return (
    <group position={[x, y, 0]}>
      <mesh position={[0, 0.3, 0]}><cylinderGeometry args={[8.2, 8.6, 0.8, 56]} /><Metal /></mesh>
      <mesh position={[0, 0.72, 0]} rotation={[Math.PI / 2, 0, 0]}><torusGeometry args={[8.15, 0.09, 8, 100]} /><Glow c={tone} k={3} /></mesh>
      <mesh position={[0, -0.12, 0]} rotation={[Math.PI / 2, 0, 0]}><torusGeometry args={[8.5, 0.07, 8, 100]} /><Glow c="#ff9d2e" k={2.4} /></mesh>
      <Lights n={44} r={8.45} y={0.3} colors={[tone, '#ff9d2e', tone, accent2]} size={0.17} />
      <mesh position={[0, -9, 0]}><cylinderGeometry args={[1.2, 2.2, 18, 20]} /><Metal c="#0f1828" m={0.7} r={0.4} /></mesh>
      {[-1, 1].map((s) => <mesh key={s} position={[s * 3.4, -5, -1]}><cylinderGeometry args={[0.3, 0.3, 11, 10]} /><Metal c="#16243a" /></mesh>)}
      {/* desk with three monitors and keyboards */}
      <mesh position={[0, 1.15, 0.6]}><boxGeometry args={[9.4, 0.5, 3.4]} /><Metal c="#121d30" m={0.7} r={0.4} /></mesh>
      {[-3.1, 0, 3.1].map((dx, i) => (
        <group key={i} position={[dx, 2.9, -0.2]} rotation={[-0.08, -dx * 0.06 * side, 0]}>
          <mesh><boxGeometry args={[2.9, 1.95, 0.18]} /><Metal c="#05080f" m={0.6} r={0.4} /></mesh>
          <mesh position={[0, 0, 0.1]}><planeGeometry args={[2.7, 1.75]} /><meshBasicMaterial map={screens[i % screens.length]} toneMapped={false} /></mesh>
          <mesh position={[0, -1.35, 0]}><boxGeometry args={[0.18, 0.8, 0.2]} /><Metal /></mesh>
        </group>))}
      {[-3, 0.2, 3].map((dx, i) => <mesh key={i} position={[dx, 1.45, 1.6]}><boxGeometry args={[2.1, 0.12, 0.7]} /><Glow c={i === 1 ? accent2 : tone} k={0.9} /></mesh>)}
      {/* two cabinets */}
      {[-6.2, 6.2].map((dx, i) => <group key={i} position={[dx, 2.4, 0]}><mesh><boxGeometry args={[1.6, 3.6, 1.8]} /><Metal c="#0f1828" m={0.7} r={0.4} /></mesh>
        {[0, 1, 2, 3, 4].map((k) => <mesh key={k} position={[0, -1.3 + k * 0.62, 0.92]}><boxGeometry args={[1.2, 0.1, 0.04]} /><Glow c={k % 2 ? accent2 : tone} k={2.2} /></mesh>)}</group>)}
      {/* floating crystal (sender) or cube (receiver) with turning rings */}
      <group ref={gem} position={[0, 7.2, 0]}>
        {side < 0
          ? <mesh scale={[1, 1.5, 1]}><octahedronGeometry args={[1.35, 0]} /><meshStandardMaterial color={tone} emissive={tone} emissiveIntensity={level === 'idle' ? 0.3 : 1.7} transparent opacity={0.88} roughness={0.1} metalness={0.3} flatShading toneMapped={false} /></mesh>
          : <mesh><boxGeometry args={[2, 2, 2]} /><meshStandardMaterial color={level === 'ok' ? accent2 : tone} emissive={level === 'ok' ? accent2 : tone} emissiveIntensity={level === 'idle' ? 0.3 : 1.6} transparent opacity={0.85} roughness={0.1} metalness={0.3} toneMapped={false} /></mesh>}
      </group>
      <group position={[0, 7.2, 0]} ref={rings}>
        {[2.7, 3.4, 4.1].map((rr, i) => <mesh key={i} rotation={[Math.PI / 2, 0, i * 0.5]}><torusGeometry args={[rr, 0.035, 8, 90]} /><Glow c={i === 1 ? accent2 : tone} k={2.4} /></mesh>)}
      </group>
      <mesh position={[0, 4.4, 0]}><cylinderGeometry args={[0.05, 1.8, 5.6, 24, 1, true]} /><meshBasicMaterial color={tone} transparent opacity={0.1} depthWrite={false} blending={THREE.AdditiveBlending} side={THREE.DoubleSide} toneMapped={false} /></mesh>
      <Halo c={tone} s={11} o={level === 'idle' ? 0.06 : 0.3} pos={[0, 7.2, 0]} />
      <pointLight position={[0, 6, 2]} color={tone} intensity={260} distance={26} decay={2} />
    </group>
  )
}

// ------------------------------------------------------------------ sky
function Planet({ light }: { light: boolean }) {
  const [map, lights] = useMemo(() => planetTextures(11, false), [])
  useEffect(() => () => { map.dispose(); lights.dispose() }, [map, lights])
  const fres = useMemo(() => new THREE.ShaderMaterial({ transparent: true, depthWrite: false, blending: THREE.AdditiveBlending, side: THREE.BackSide, toneMapped: false,
    uniforms: { c: { value: new THREE.Color(light ? '#9fd0ff' : '#5aa9ff') } },
    vertexShader: 'varying vec3 n; varying vec3 v; void main(){ n=normalize(normalMatrix*normal); vec4 p=modelViewMatrix*vec4(position,1.); v=normalize(-p.xyz); gl_Position=projectionMatrix*p; }',
    fragmentShader: 'uniform vec3 c; varying vec3 n; varying vec3 v; void main(){ float f=pow(1.0-abs(dot(n,v)),2.2); gl_FragColor=vec4(c*f*2.2,f); }' }), [light])
  return (
    <group position={[78, 34, -150]}>
      <mesh rotation={[0.3, 0.6, 0.1]}><sphereGeometry args={[26, 64, 48]} /><meshStandardMaterial map={map} roughness={0.9} metalness={0} emissive="#1c4a8a" emissiveIntensity={light ? 0.15 : 0.4} /></mesh>
      <mesh material={fres}><sphereGeometry args={[29, 48, 36]} /></mesh>
    </group>
  )
}

function CityLights({ light }: { light: boolean }) {
  const geo = useMemo(() => { const r = rng(5), p = new Float32Array(900 * 3), c = new Float32Array(900 * 3), col = new THREE.Color(); for (let i = 0; i < 900; i++) { p[i * 3] = (r() - 0.5) * 220; p[i * 3 + 1] = -22 - r() * 4; p[i * 3 + 2] = -10 - r() * 120; col.set(r() < 0.6 ? '#ffd9a0' : r() < 0.5 ? '#7fd0ff' : '#c4a8ff'); c.set([col.r, col.g, col.b], i * 3) } const g = new THREE.BufferGeometry(); g.setAttribute('position', new THREE.BufferAttribute(p, 3)); g.setAttribute('color', new THREE.BufferAttribute(c, 3)); return g }, [])
  return light ? null : <points geometry={geo}><pointsMaterial size={0.7} vertexColors transparent opacity={0.9} depthWrite={false} blending={THREE.AdditiveBlending} sizeAttenuation toneMapped={false} fog={false} /></points>
}

function Ships({ reduce }: { reduce: boolean }) {
  const refs = useRef<(THREE.Group | null)[]>([])
  const ships = useMemo(() => { const r = rng(9); return Array.from({ length: 7 }, (_, i) => ({ y: 8 + r() * 22, z: -26 - r() * 40, sp: 1.2 + r() * 2.4, ph: r() * 100, dir: i % 2 ? 1 : -1, s: 0.8 + r() * 1.2 })) }, [])
  useFrame(({ clock }) => { if (reduce) return; ships.forEach((s, i) => { const g = refs.current[i]; if (!g) return; const x = ((clock.elapsedTime * s.sp * s.dir + s.ph) % 140) - 70; g.position.set(x, s.y + Math.sin(clock.elapsedTime * 0.5 + i) * 0.6, s.z) }) })
  return <>{ships.map((s, i) => (
    <group key={i} ref={(el) => { refs.current[i] = el }} scale={s.s} rotation={[0, s.dir > 0 ? 0 : Math.PI, 0]}>
      <mesh><boxGeometry args={[3, 0.35, 0.9]} /><Metal c="#1d2a40" /></mesh>
      <mesh position={[1.7, 0, 0]} rotation={[0, 0, -Math.PI / 2]}><coneGeometry args={[0.45, 1.1, 8]} /><Metal c="#25365a" /></mesh>
      <mesh position={[-1.55, 0, 0]}><sphereGeometry args={[0.22, 8, 6]} /><Glow c="#6fd0ff" k={3} /></mesh>
      <mesh position={[0.2, 0.28, 0]}><boxGeometry args={[0.15, 0.1, 0.15]} /><Glow c="#ff4d4d" k={3} /></mesh>
    </group>))}</>
}

/** Nebula, planet, stars, city lights far below, passing ships and the big dark structures at the screen edges. */
export function Sky({ light, reduce, a1, a2 }: { light: boolean; reduce: boolean; a1: string; a2: string }) {
  const clouds = useMemo(() => { const r = rng(33); return Array.from({ length: 22 }, (_, i) => ({ t: cloudTexture(40 + i), x: (r() - 0.5) * 170, y: -8 + r() * 46, z: -45 - r() * 70, s: 50 + r() * 70, c: [a1, a2, '#7c3aed', '#2563eb', '#c026d3'][i % 5], o: 0.12 + r() * 0.16 })) }, [a1, a2])
  const low = useMemo(() => Array.from({ length: 9 }, (_, i) => ({ t: cloudTexture(90 + i), x: -80 + i * 20, z: -22 - (i % 3) * 14, s: 60 + (i % 4) * 12 })), [])
  useEffect(() => () => { clouds.forEach((c) => c.t.dispose()); low.forEach((c) => c.t.dispose()) }, [clouds, low])
  const stars = useMemo(() => { const r = rng(2), p = new Float32Array(2600 * 3); for (let i = 0; i < 2600; i++) { const a = r() * 6.2832, b = Math.acos(2 * r() - 1), d = 180 + r() * 60; p.set([d * Math.sin(b) * Math.cos(a), Math.abs(d * Math.cos(b)) * 0.8 - 6, -Math.abs(d * Math.sin(b) * Math.sin(a)) - 20], i * 3) } const g = new THREE.BufferGeometry(); g.setAttribute('position', new THREE.BufferAttribute(p, 3)); return g }, [])
  return (
    <group>
      {!light && <points geometry={stars}><pointsMaterial size={1.1} color="#dfeaff" transparent opacity={0.9} sizeAttenuation={false} depthWrite={false} fog={false} toneMapped={false} /></points>}
      {clouds.map((c, i) => <sprite key={i} position={[c.x, c.y, c.z]} scale={[c.s, c.s * 0.62, 1]}><spriteMaterial map={c.t} color={light ? '#ffffff' : c.c} transparent opacity={light ? 0.35 : c.o} depthWrite={false} blending={light ? THREE.NormalBlending : THREE.AdditiveBlending} fog={false} toneMapped={false} /></sprite>)}
      {low.map((c, i) => <sprite key={i} position={[c.x, -13, c.z]} scale={[c.s, c.s * 0.34, 1]}><spriteMaterial map={c.t} color={light ? '#ffffff' : '#b9a6ff'} transparent opacity={light ? 0.55 : 0.32} depthWrite={false} blending={light ? THREE.NormalBlending : THREE.AdditiveBlending} fog={false} toneMapped={false} /></sprite>)}
      <Planet light={light} />
      <CityLights light={light} />
      <Ships reduce={reduce} />
      {/* big dark platforms at the left and right edges, with long colour strips */}
      {[-1, 1].map((s) => (
        <group key={s} position={[s * 42, 0, -6]} rotation={[0, s * 0.35, 0]}>
          {[10, 17, 24].map((y, i) => <group key={y} position={[0, y, 0]}><mesh><cylinderGeometry args={[11 - i * 1.5, 11.6 - i * 1.5, 1.3, 40]} /><Metal c="#0d1626" /></mesh>
            <mesh position={[0, 0.7, 0]} rotation={[Math.PI / 2, 0, 0]}><torusGeometry args={[10.9 - i * 1.5, 0.1, 8, 90]} /><Glow c={s < 0 ? '#ff9d2e' : '#a855f7'} k={2.6} /></mesh>
            <mesh position={[0, -0.7, 0]} rotation={[Math.PI / 2, 0, 0]}><torusGeometry args={[11.2 - i * 1.5, 0.08, 8, 90]} /><Glow c={s < 0 ? a1 : a2} k={2.2} /></mesh></group>)}
          <mesh position={[0, 8, 0]}><cylinderGeometry args={[1.6, 2.4, 20, 18]} /><Metal c="#0a1220" /></mesh>
        </group>))}
    </group>
  )
}
