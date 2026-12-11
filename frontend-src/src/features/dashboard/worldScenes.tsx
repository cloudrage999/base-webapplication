import { useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { useFrame, useThree } from '@react-three/fiber'
import * as THREE from 'three'
import { Particles, Clouds } from './worldKit'
import { buildWorld, toGeometry } from './worldBuild'
import { useModel } from './worldModels'
import { Atmosphere } from './worldAtmos'
import { glowTex } from './HubCosmos3D'
import { planetTextures } from './systemsParts'
import { CLIFFS, VOLCANOES, compose, detailNormal, fbm, heightField, lump, mix, rng, scatter, smooth, type FarSpec, type HeightField, type Spot, type TerrainSpec, type WorldId } from './worldGen'
import { GodRays, Liquid, SkyDome, loadHdr, makeSkyMaterial, patchTerrain, type LiquidCfg, type SkyCfg, type TerrainFx, type TerrainTex } from './worldShaders'

// The seven hub worlds as complete 3D environments: procedural terrain, a shader sky, liquids, thousands of instanced props and effects.
// Everything is generated from seeds, so there are no image assets and the camera can fly through 360 degrees.

export interface Ctx { hf: HeightField; spec: TerrainSpec; reduce: boolean; hq: boolean }
export interface WorldDef {
  spec: TerrainSpec; sky: SkyCfg; fog: [string, number]; bg: string
  light: { key: string; ki: number; dir: [number, number, number]; hemi: [string, string]; hi: number; env: number }
  far?: FarSpec; liquid?: LiquidCfg; fx?: TerrainFx; tex?: TerrainTex; rough: number; surfY?: number
  Extras: (c: Ctx) => ReactNode
}

// ------------------------------------------------------------------------------------------------ helpers
const T = (x: number, z: number, s = 1) => ({ x, z, s })
void T
const col = (h: number, s: number, l: number) => new THREE.Color().setHSL(h, s, l)
function useGeo<G extends THREE.BufferGeometry>(make: () => G, deps: unknown[] = []) { // eslint-disable-line react-hooks/exhaustive-deps
  const g = useMemo(make, deps); useEffect(() => () => g.dispose(), [g]); return g
}
const std = (o: THREE.MeshStandardMaterialParameters = {}) => new THREE.MeshStandardMaterial({ vertexColors: true, roughness: 0.9, metalness: 0, ...o })

/** One mesh drawn thousands of times: positions come from `spots`, colour variation from `tint`. */
function Inst({ geo, spots, mat, tint, scale = 1, sink = 0, vscale = 1, shadow = true }: { shadow?: boolean; geo: THREE.BufferGeometry; spots: Spot[]; mat: THREE.Material; tint?: (s: Spot, c: THREE.Color) => void; scale?: number; sink?: number; vscale?: number }) {
  const ref = useRef<THREE.InstancedMesh>(null)
  useLayoutEffect(() => {
    const m = ref.current; if (!m) return
    const o = new THREE.Object3D(), c = new THREE.Color()
    spots.forEach((s, i) => {
      o.position.set(s.x, s.y - sink * s.s, s.z); o.rotation.set(0, s.a, 0); o.scale.set(s.s * scale, s.s * scale * vscale, s.s * scale); o.updateMatrix(); m.setMatrixAt(i, o.matrix)
      if (tint) { tint(s, c); m.setColorAt(i, c) }
    })
    m.count = spots.length; m.instanceMatrix.needsUpdate = true; if (m.instanceColor) m.instanceColor.needsUpdate = true
  }, [spots, tint, scale, sink, vscale])
  return <instancedMesh ref={ref} args={[geo, mat, Math.max(1, spots.length)]} frustumCulled={false} castShadow={shadow} receiveShadow />
}

const cyl = (rt: number, rb: number, h: number, seg = 7) => new THREE.CylinderGeometry(rt, rb, h, seg)
const cone = (r: number, h: number, seg = 7) => new THREE.ConeGeometry(r, h, seg)

// ------------------------------------------------------------------------------------------------ prop geometries (cached per page)
const cache = new Map<string, THREE.BufferGeometry>()
const G = (k: string, make: () => THREE.BufferGeometry) => { let g = cache.get(k); if (!g) { g = make(); cache.set(k, g) } return g }

const pineGeo = (snow: boolean) => G(`pine${snow}`, () => compose([
  { g: cyl(0.22, 0.34, 2.4), c: '#4a3524', p: [0, 1.2, 0] },
  ...[[2.3, 3.4, 2.4], [1.8, 3.0, 4.0], [1.35, 2.6, 5.4], [0.85, 2.2, 6.7]].flatMap(([r, h, y], i) => [
    { g: cone(r, h, 8), c: i % 2 ? '#2f6a4f' : '#285a44', p: [0, y, 0] as [number, number, number] },
    ...(snow ? [{ g: cone(r * 0.93, h * 0.62, 8), c: '#f5fbff', p: [0, y + h * 0.22, 0] as [number, number, number] }] : []),
  ]),
  { g: cone(0.45, 1.6, 6), c: snow ? '#f5fbff' : '#2f6a4f', p: [0, 8.1, 0] },
]))
const crystalGeo = () => G('crystal', () => {
  const r = rng(5), parts: Parameters<typeof compose>[0] = []
  for (let i = 0; i < 6; i++) {
    const h = 2.4 + r() * 3.6 * (i === 0 ? 1.6 : 1), w = 0.38 + r() * 0.38, a = r() * 6.28, d = i === 0 ? 0 : 0.5 + r() * 0.9, tilt = i === 0 ? 0 : 0.25 + r() * 0.4
    parts.push({ g: cyl(w * 0.8, w, h, 6), c: '#bfe9ff', p: [Math.cos(a) * d, h / 2 - 0.2, Math.sin(a) * d], r: [Math.sin(a) * tilt, 0, -Math.cos(a) * tilt] })
    parts.push({ g: cone(w * 0.8, h * 0.38, 6), c: '#e8fbff', p: [Math.cos(a) * d - Math.sin(a) * tilt * h * 0.55, h - 0.2 + h * 0.15, Math.sin(a) * d + Math.cos(a) * 0 * tilt * h * 0.55], r: [Math.sin(a) * tilt, 0, -Math.cos(a) * tilt] })
  }
  return compose(parts)
})
const rockGeo = (seed: number) => G(`rock${seed}`, () => compose([{ g: lump(seed, 3, 0.4, 0.78), c: '#ffffff' }]))
const deadTreeGeo = () => G('dead', () => {
  const r = rng(3), parts: Parameters<typeof compose>[0] = [{ g: cyl(0.12, 0.42, 7, 6), c: '#241d1a', p: [0, 3.5, 0] }]
  for (let i = 0; i < 7; i++) {
    const y = 2.4 + i * 0.7, a = r() * 6.28, L = 2.6 - i * 0.22, t = 0.85 + r() * 0.5
    parts.push({ g: cyl(0.03, 0.12, L, 5), c: '#2b221e', p: [Math.cos(a) * L * 0.4, y + L * 0.3, Math.sin(a) * L * 0.4], r: [Math.sin(a) * t, 0, -Math.cos(a) * t] })
    parts.push({ g: cyl(0.02, 0.06, L * 0.55, 4), c: '#2b221e', p: [Math.cos(a) * L * 0.8, y + L * 0.72, Math.sin(a) * L * 0.8], r: [Math.sin(a + 1.2) * (t + 0.5), 0, -Math.cos(a + 1.2) * (t + 0.5)] })
  }
  parts.push({ g: cone(0.1, 1.4, 5), c: '#241d1a', p: [0, 7.5, 0] })
  return compose(parts)
})
const capGeo = () => G('cap', () => { const g = new THREE.SphereGeometry(1, 16, 8, 0, Math.PI * 2, 0, Math.PI / 2); g.scale(1, 0.55, 1); return compose([{ g, c: '#ffffff', p: [0, 1.5, 0] }]) })
const stemGeo = () => G('stem', () => compose([{ g: cyl(0.16, 0.28, 1.6, 7), c: '#d8e2c0', p: [0, 0.8, 0] }]))
const bigTreeGeo = (seed: number) => G(`big${seed}`, () => {
  const r = rng(seed), parts: Parameters<typeof compose>[0] = [{ g: cyl(1.0, 1.7, 14, 9), c: '#5a4128', p: [0, 7, 0] }, { g: cone(3.0, 4, 9), c: '#4e3822', p: [0, 2, 0] }]
  for (let i = 0; i < 4; i++) { const a = i * 1.57 + r(); parts.push({ g: cyl(0.25, 0.7, 6, 6), c: '#5a4128', p: [Math.cos(a) * 2.2, 13 + i * 0.4, Math.sin(a) * 2.2], r: [Math.sin(a) * 0.9, 0, -Math.cos(a) * 0.9] }) }
  const gr = ['#2f8f3f', '#3da34a', '#2a7d38', '#4bb35a', '#357f35']
  ;[[0, 17, 0, 6.8], [4.6, 14.5, 1, 5.0], [-4.5, 15, -1.2, 5.4], [1.4, 12.5, -4.6, 4.5], [-1.5, 12.8, 4.6, 4.7], [0.5, 22, 0.4, 4.6], [3.5, 19.5, -3, 3.8]].forEach(([x, y, z, s], i) =>
    parts.push({ g: lump(seed + i, 2, 0.26, 0.8), c: gr[i % gr.length], p: [x, y, z], s }))
  return compose(parts)
})
const smallTreeGeo = () => G('small', () => compose([{ g: cyl(0.2, 0.34, 3.4, 6), c: '#6a4a2c', p: [0, 1.7, 0] }, { g: lump(2, 2, 0.28, 0.85), c: '#3f9a45', p: [0, 4.5, 0], s: 2.3 }, { g: lump(4, 2, 0.28, 0.85), c: '#58b857', p: [1.2, 3.6, 0.5], s: 1.5 }]))
const cactusGeo = () => G('cactus', () => compose([
  { g: new THREE.CapsuleGeometry(0.5, 3.4, 4, 10), c: '#4f8a46', p: [0, 2.2, 0] },
  { g: new THREE.CapsuleGeometry(0.3, 1.0, 4, 8), c: '#4f8a46', p: [0.95, 2.6, 0], r: [0, 0, 1.57] }, { g: new THREE.CapsuleGeometry(0.3, 1.5, 4, 8), c: '#58964c', p: [1.45, 3.4, 0] },
  { g: new THREE.CapsuleGeometry(0.28, 0.8, 4, 8), c: '#4f8a46', p: [-0.85, 1.7, 0], r: [0, 0, -1.57] }, { g: new THREE.CapsuleGeometry(0.26, 1.1, 4, 8), c: '#58964c', p: [-1.25, 2.3, 0] },
]))
const spireGeo = () => G('spire', () => compose([
  { g: lump(21, 2, 0.16, 1), c: '#a8643a', p: [0, 2, 0], s: [1.9, 3, 1.9] }, { g: lump(22, 2, 0.16, 1), c: '#c98a52', p: [0, 6.2, 0], s: [1.5, 3.4, 1.5] },
  { g: lump(23, 2, 0.16, 1), c: '#b0703e', p: [0, 10, 0], s: [1.1, 3, 1.1] }, { g: cone(0.9, 4.5, 7), c: '#d19a62', p: [0, 14.8, 0] },
]))
const coralGeo = (v: number) => G(`coral${v}`, () => {
  const r = rng(40 + v), parts: Parameters<typeof compose>[0] = []
  const branch = (x: number, y: number, z: number, dx: number, dy: number, dz: number, len: number, w: number, lvl: number) => {
    const n = new THREE.Vector3(dx, dy, dz).normalize(), q = new THREE.Quaternion().setFromUnitVectors(new THREE.Vector3(0, 1, 0), n), e = new THREE.Euler().setFromQuaternion(q)
    parts.push({ g: cyl(w * 0.6, w, len, 6), c: '#ffffff', p: [x + n.x * len / 2, y + n.y * len / 2, z + n.z * len / 2], r: [e.x, e.y, e.z] })
    const ex = x + n.x * len, ey = y + n.y * len, ez = z + n.z * len
    if (lvl >= 2) { parts.push({ g: new THREE.SphereGeometry(w * 0.9, 6, 5), c: '#ffffff', p: [ex, ey, ez] }); return }
    for (let i = 0; i < 3; i++) branch(ex, ey, ez, n.x + (r() - 0.5) * 1.3, n.y + 0.5 + r() * 0.3, n.z + (r() - 0.5) * 1.3, len * 0.72, w * 0.62, lvl + 1)
  }
  if (v === 0) branch(0, 0, 0, 0, 1, 0, 1.4, 0.26, 0)
  else if (v === 1) { for (let i = 0; i < 6; i++) { const a = i * 1.05; parts.push({ g: cyl(0.2, 0.34, 2.6 + r() * 1.6, 7), c: '#ffffff', p: [Math.cos(a) * 0.7, 1.4, Math.sin(a) * 0.7], r: [Math.sin(a) * 0.22, 0, -Math.cos(a) * 0.22] }); parts.push({ g: new THREE.SphereGeometry(0.24, 7, 6), c: '#ffffff', p: [Math.cos(a) * 0.9, 2.9 + r() * 1.5, Math.sin(a) * 0.9] }) } }
  else parts.push({ g: lump(50 + v, 2, 0.18, 0.62), c: '#ffffff', p: [0, 0.8, 0], s: 1.7 })
  return compose(parts)
})
const kelpGeo = () => G('kelp', () => { const g = new THREE.PlaneGeometry(0.7, 15, 1, 12); g.translate(0, 7.5, 0); const p = g.attributes.position as THREE.BufferAttribute; for (let i = 0; i < p.count; i++) { const y = p.getY(i); p.setX(i, p.getX(i) * (1 - y / 22)) } return compose([{ g, c: '#ffffff' }, { g, c: '#ffffff', r: [0, 1.5, 0] }]) })
const fishGeo = () => G('fish', () => compose([{ g: lump(61, 1, 0.05, 1), c: '#ffffff', s: [0.9, 0.34, 0.2] }, { g: cone(0.22, 0.5, 3), c: '#e8f4ff', p: [-0.95, 0, 0], r: [0, 0, 1.57], s: [1, 1, 0.3] }]))
const batGeo = () => G('bat', () => { const g = new THREE.BufferGeometry(); g.setAttribute('position', new THREE.BufferAttribute(new Float32Array([0, 0, 0.3, -1.4, 0.15, 0, -0.5, 0, -0.2, 0, 0, 0.3, 0.5, 0, -0.2, 1.4, 0.15, 0, 0, 0, 0.3, 0.5, 0, -0.2, -0.5, 0, -0.2]), 3)); g.computeVertexNormals(); return compose([{ g, c: '#14091a' }]) })

// materials
const rockMat = (c = '#ffffff', r = 0.95) => std({ roughness: r, color: c })
const glowMat = (e: string, k: number, o: THREE.MeshStandardMaterialParameters = {}) => std({ emissive: e, emissiveIntensity: k, roughness: 0.25, ...o })

// ------------------------------------------------------------------------------------------------ shared pieces
function Planet({ pos, r, seed, atmo, ringed, tilt = 0.4, reduce }: { pos: [number, number, number]; r: number; seed: number; atmo: string; ringed?: boolean; tilt?: number; reduce: boolean }) {
  const [map] = useMemo(() => planetTextures(seed, false), [seed])
  const g = useRef<THREE.Group>(null)
  useFrame((_, dt) => { if (g.current && !reduce) g.current.rotation.y += dt * 0.012 })
  const fres = useMemo(() => new THREE.ShaderMaterial({ transparent: true, depthWrite: false, blending: THREE.AdditiveBlending, side: THREE.BackSide, toneMapped: false, fog: false, uniforms: { c: { value: new THREE.Color(atmo) } },
    vertexShader: 'varying vec3 n; varying vec3 v; void main(){ n=normalize(normalMatrix*normal); vec4 p=modelViewMatrix*vec4(position,1.); v=normalize(-p.xyz); gl_Position=projectionMatrix*p; }',
    fragmentShader: 'uniform vec3 c; varying vec3 n; varying vec3 v; void main(){ float f=pow(1.0-abs(dot(n,v)),2.4); gl_FragColor=vec4(c*f*2.4,f); }' }), [atmo])
  const ringTex = useMemo(() => { const c = document.createElement('canvas'); c.width = 256; c.height = 4; const x = c.getContext('2d')!, r2 = rng(seed); for (let i = 0; i < 256; i++) { const a = r2() * 0.5 + 0.25; x.fillStyle = `rgba(${200 + r2() * 40},${170 + r2() * 40},${130 + r2() * 40},${smooth(0, 0.1, i / 256) * smooth(1, 0.8, i / 256) * a})`; x.fillRect(i, 0, 1, 4) } const t = new THREE.CanvasTexture(c); return t }, [seed])
  const ringGeo = useMemo(() => { const g = new THREE.RingGeometry(r * 1.35, r * 2.3, 96, 1), p = g.attributes.position as THREE.BufferAttribute, uv = g.attributes.uv as THREE.BufferAttribute; for (let i = 0; i < p.count; i++) uv.setXY(i, (Math.hypot(p.getX(i), p.getY(i)) - r * 1.35) / (r * 0.95), 0.5); return g }, [r])
  return (
    <group position={pos} rotation={[tilt, 0, 0.25]}>
      <group ref={g}><mesh><sphereGeometry args={[r, 64, 48]} /><meshStandardMaterial map={map} roughness={0.85} emissive="#101030" emissiveIntensity={0.4} fog={false} /></mesh></group>
      <mesh material={fres}><sphereGeometry args={[r * 1.08, 48, 36]} /></mesh>
      {ringed && <mesh geometry={ringGeo} rotation={[Math.PI / 2, 0, 0]}><meshBasicMaterial map={ringTex} transparent side={THREE.DoubleSide} depthWrite={false} fog={false} /></mesh>}
    </group>
  )
}

function runeTexture(color: string, seed: number) {
  const S = 1024, c = document.createElement('canvas'); c.width = c.height = S
  const x = c.getContext('2d')!, r = rng(seed); x.translate(S / 2, S / 2); x.strokeStyle = color; x.fillStyle = color; x.lineCap = 'round'; x.shadowColor = color; x.shadowBlur = 14
  for (const [rad, lw] of [[500, 6], [470, 2], [360, 4], [340, 2], [230, 3]] as const) { x.lineWidth = lw; x.beginPath(); x.arc(0, 0, rad, 0, 7); x.stroke() }
  for (let i = 0; i < 36; i++) {                                         // glyphs between the two outer rings
    x.save(); x.rotate((i / 36) * 6.2832); x.translate(0, -415); x.lineWidth = 3; x.beginPath()
    const pts = 2 + Math.floor(r() * 3); for (let k = 0; k < pts; k++) { const px = (r() - 0.5) * 30, py = (r() - 0.5) * 40; if (k === 0) x.moveTo(px, py); else x.lineTo(px, py) }
    x.stroke(); x.restore()
  }
  x.lineWidth = 3; for (let k = 0; k < 2; k++) { x.beginPath(); for (let i = 0; i < 5; i++) { const a = (i * 2 / 5 + k * 0.1) * Math.PI * 2 - Math.PI / 2; x.lineTo(Math.cos(a) * 340, Math.sin(a) * 340) } x.closePath(); x.stroke() }
  for (let i = 0; i < 12; i++) { x.save(); x.rotate((i / 12) * 6.2832); x.beginPath(); x.moveTo(0, -230); x.lineTo(0, -340); x.stroke(); x.restore() }
  const t = new THREE.CanvasTexture(c); t.anisotropy = 8; return t
}
function RuneCircle({ y, r, color, reduce, speed = 0.05, seed = 3, k = 1 }: { y: number; r: number; color: string; reduce: boolean; speed?: number; seed?: number; k?: number }) {
  const tex = useMemo(() => runeTexture(color, seed), [color, seed]), ref = useRef<THREE.Mesh>(null)
  useFrame((_, dt) => { if (ref.current && !reduce) ref.current.rotation.z += dt * speed })
  return <mesh ref={ref} position={[0, y, 0]} rotation={[-Math.PI / 2, 0, 0]}><circleGeometry args={[r, 64]} /><meshBasicMaterial map={tex} transparent blending={THREE.AdditiveBlending} depthWrite={false} toneMapped={false} opacity={0.9 * k} fog={false} /></mesh>
}

function Sprite({ pos, size, color, o = 1 }: { pos: [number, number, number]; size: number; color: string; o?: number }) {
  return <sprite position={pos} scale={[size, size, 1]}><spriteMaterial map={glowTex()} color={color} transparent opacity={o} depthWrite={false} blending={THREE.AdditiveBlending} toneMapped={false} fog={false} /></sprite>
}

// ------------------------------------------------------------------------------------------------ FROZEN
function FrozenExtras({ hf, reduce, hq }: Ctx) {
  const pines = useMemo(() => scatter(hf, 11, hq ? 1100 : 500, 66, 330, (x, z, y, sl) => y > hf.liquid! + 0.6 && y < 52 && sl < 0.75, 0.6, 1.7), [hf, hq])
  const crys = useMemo(() => scatter(hf, 12, hq ? 170 : 80, 44, 300, (x, z, y, sl) => y > hf.liquid! && sl < 0.8, 0.8, 2.6), [hf, hq])
  const rocks = useMemo(() => scatter(hf, 13, 240, 40, 320, (x, z, y) => y > hf.liquid! - 0.5, 0.8, 3.2), [hf])
  const pm = useMemo(() => std({ roughness: 0.85 }), []), cm = useMemo(() => glowMat('#2aa7ff', 0.7, { transparent: true, opacity: 0.92, roughness: 0.12, metalness: 0.1, envMapIntensity: 1.6, vertexColors: true }), []), rm = useMemo(() => rockMat('#ffffff'), [])
  return (
    <>
      <Inst geo={pineGeo(true)} spots={pines} mat={pm} tint={(s, c) => c.setHSL(0.45 + s.k * 0.06, 0.3, 0.75 + s.k * 0.25)} />
      <Inst geo={crystalGeo()} spots={crys} mat={cm} tint={(s, c) => c.setHSL(0.52 + s.k * 0.1, 0.8, 0.75 + s.k * 0.2)} sink={0.2} />
      <Inst geo={rockGeo(5)} spots={rocks} mat={rm} tint={(s, c) => c.setHSL(0.6, 0.15, 0.55 + s.k * 0.3)} sink={0.25} />
      <Particles count={hq ? 1400 : 600} box={[220, 90, 220]} vel={[-3.5, -4, 1]} size={0.35} color="#ffffff" at={[0, 25, 0]} reduce={reduce} seed={4} sway={1.5} opacity={0.85} />
      <Particles count={140} box={[200, 30, 200]} vel={[0.2, 0.4, 0]} size={0.9} color="#8fe3ff" at={[0, 4, 0]} reduce={reduce} seed={5} sway={1} opacity={0.5} />
      <Clouds count={7} color="#bfdcff" y={95} spread={420} speed={1.2} opacity={0.28} scale={260} seed={4} reduce={reduce} z={-260} depth={260} flat={0.35} />
    </>
  )
}

// ------------------------------------------------------------------------------------------------ LAVA
function LavaExtras({ hf, reduce, hq }: Ctx) {
  const rocks = useMemo(() => scatter(hf, 21, hq ? 520 : 240, 44, 330, (x, z, y) => y > hf.liquid! + 0.5, 0.7, 3.6), [hf, hq])
  const cols = useMemo(() => scatter(hf, 22, 130, 56, 300, (x, z, y, sl) => y > hf.liquid! + 1 && sl < 0.7, 0.8, 2.2), [hf])
  const dead = useMemo(() => scatter(hf, 23, 90, 52, 280, (x, z, y, sl) => y > hf.liquid! + 1 && sl < 0.6, 0.7, 1.4), [hf])
  const colGeo = useGeo(() => compose([...Array.from({ length: 5 }, (_, i) => ({ g: cyl(0.7, 0.8, 3 + i * 0.9 + (i % 2) * 2, 6), c: '#2a2220', p: [Math.cos(i * 1.3) * 1.1, (3 + i * 0.9 + (i % 2) * 2) / 2 - 0.4, Math.sin(i * 1.3) * 1.1] as [number, number, number] }))]))
  const rm = useMemo(() => rockMat('#ffffff', 0.85), []), dm = useMemo(() => std({ roughness: 1, emissive: '#ff4a10', emissiveIntensity: 0.08 }), [])
  const plumes = useRef<THREE.Group>(null)
  useFrame(({ clock }) => { if (plumes.current && !reduce) plumes.current.children.forEach((c, i) => { const s = 1 + 0.12 * Math.sin(clock.elapsedTime * 2.2 + i * 2); c.scale.setScalar(s) }) })
  return (
    <>
      <Inst geo={rockGeo(9)} spots={rocks} mat={rm} tint={(s, c) => c.setHSL(0.03 + s.k * 0.03, 0.2, 0.1 + s.k * 0.12)} sink={0.2} />
      <Inst geo={colGeo} spots={cols} mat={rm} tint={(s, c) => c.setHSL(0.02, 0.15, 0.2 + s.k * 0.15)} />
      <Inst geo={deadTreeGeo()} spots={dead} mat={dm} tint={(s, c) => c.setHSL(0.05, 0.2, 0.08 + s.k * 0.08)} />
      <group ref={plumes}>
        {VOLCANOES.map((v, i) => { const y = hf.h(v.x, v.z) + 4; return (
          <group key={i} position={[v.x, y, v.z]}>
            <Sprite pos={[0, 4, 0]} size={v.r * 1.1} color="#ff7a20" o={0.9} /><Sprite pos={[0, 22, 0]} size={v.r * 0.75} color="#ffb040" o={0.5} />
            <mesh position={[0, 16, 0]}><coneGeometry args={[v.r * 0.045, 34, 8, 1, true]} /><meshBasicMaterial color="#ffb347" transparent opacity={0.45} blending={THREE.AdditiveBlending} depthWrite={false} toneMapped={false} side={THREE.DoubleSide} fog={false} /></mesh>
            {hq && <pointLight position={[0, 14, 0]} color="#ff7a20" intensity={2600} distance={260} decay={1.6} />}
          </group>) })}
      </group>
      {hq && <><pointLight position={[-48, -3, -32]} color="#ff6a1a" intensity={900} distance={120} decay={1.7} /><pointLight position={[52, -3, -40]} color="#ff6a1a" intensity={900} distance={120} decay={1.7} /></>}
      <Particles count={hq ? 900 : 400} box={[260, 110, 260]} vel={[1.2, 7, 0.5]} size={0.55} color="#ff9a3c" at={[0, 30, 0]} reduce={reduce} seed={6} sway={2} opacity={0.95} />
      <Particles count={260} box={[300, 90, 300]} vel={[3, -1.4, 1]} size={0.5} color="#6a5a55" at={[0, 40, 0]} reduce={reduce} seed={8} sway={1} opacity={0.5} />
      <Clouds count={11} color="#2c1a18" y={105} spread={440} speed={1.8} opacity={0.75} scale={230} seed={7} reduce={reduce} z={-240} depth={260} flat={0.45} />
      <Clouds count={7} color="#ff7a2a" y={70} spread={440} speed={1.2} opacity={0.18} scale={190} seed={9} reduce={reduce} z={-240} depth={260} flat={0.35} additive />
    </>
  )
}

// ------------------------------------------------------------------------------------------------ POISON
function FloatingCastle({ pos, s = 1, reduce, seed }: { pos: [number, number, number]; s?: number; reduce: boolean; seed: number }) {
  const g = useRef<THREE.Group>(null)
  const { body, win, under } = useMemo(() => {
    const r = rng(seed), parts: Parameters<typeof compose>[0] = [{ g: cyl(3.2, 3.6, 7, 8), c: '#241f2e', p: [0, 3.5, 0] }, { g: cone(4.0, 7, 8), c: '#14101c', p: [0, 10.5, 0] }]
    const wins: Parameters<typeof compose>[0] = [{ g: new THREE.BoxGeometry(0.5, 1.1, 0.2), c: '#d8ff6a', p: [0, 4.5, 3.55] }, { g: new THREE.BoxGeometry(0.5, 1.1, 0.2), c: '#d8ff6a', p: [3.4, 5, 0.9], r: [0, 1.2, 0] }]
    for (let i = 0; i < 5; i++) { const a = i * 1.256 + 0.4, d = 5.3 + r() * 1.2, h = 5 + r() * 5; parts.push({ g: cyl(0.9, 1.1, h, 7), c: '#2a2336', p: [Math.cos(a) * d, h / 2, Math.sin(a) * d] }, { g: cone(1.35, 4.2 + r() * 2, 7), c: '#120e1a', p: [Math.cos(a) * d, h + 2.2, Math.sin(a) * d] }); wins.push({ g: new THREE.BoxGeometry(0.3, 0.8, 0.15), c: '#d8ff6a', p: [Math.cos(a) * (d + 0.95), h * 0.6, Math.sin(a) * (d + 0.95)], r: [0, -a + Math.PI / 2, 0] }) }
    return { body: compose(parts), win: compose(wins), under: compose([{ g: lump(seed + 4, 2, 0.35, 1), c: '#2b2a30', p: [0, -6, 0], s: [8.5, 9, 8.5] }]) }
  }, [seed])
  useFrame(({ clock }) => { if (g.current && !reduce) { g.current.position.y = pos[1] + Math.sin(clock.elapsedTime * 0.3 + seed) * 1.6; g.current.rotation.y = clock.elapsedTime * 0.02 + seed } })
  return <group ref={g} position={pos} scale={s}><mesh geometry={body}><meshStandardMaterial vertexColors roughness={0.8} /></mesh><mesh geometry={under}><meshStandardMaterial vertexColors roughness={1} /></mesh><mesh geometry={win}><meshBasicMaterial vertexColors toneMapped={false} /></mesh></group>
}
function Bats({ reduce, count = 36 }: { reduce: boolean; count?: number }) {
  const ref = useRef<THREE.InstancedMesh>(null)
  const items = useMemo(() => { const r = rng(77); return Array.from({ length: count }, () => ({ R: 30 + r() * 70, y: 14 + r() * 36, sp: 0.1 + r() * 0.2, ph: r() * 6.28, fl: 6 + r() * 5, e: 0.5 + r() })) }, [count])
  const o = useMemo(() => new THREE.Object3D(), [])
  useFrame(({ clock }) => {
    const m = ref.current; if (!m) return; const t = reduce ? 0 : clock.elapsedTime
    items.forEach((b, i) => { const a = t * b.sp + b.ph; o.position.set(Math.cos(a) * b.R, b.y + Math.sin(a * 3) * 2, Math.sin(a * b.e) * b.R * 0.8 - 30); o.rotation.set(0, -a + Math.PI, Math.sin(a * 3) * 0.3); o.scale.set(1.6, 1.3 + Math.sin(t * b.fl + b.ph) * 1.0, 1.6); o.updateMatrix(); m.setMatrixAt(i, o.matrix) })
    m.instanceMatrix.needsUpdate = true
  })
  return <instancedMesh ref={ref} args={[batGeo(), undefined as unknown as THREE.Material, count]} frustumCulled={false}><meshBasicMaterial color="#0c0612" side={THREE.DoubleSide} /></instancedMesh>
}
function PoisonExtras({ hf, reduce, hq }: Ctx) {
  const dead = useMemo(() => scatter(hf, 31, hq ? 300 : 150, 50, 300, (x, z, y, sl) => y > hf.liquid! + 0.4 && sl < 0.8, 0.7, 1.9), [hf, hq])
  const caps = useMemo(() => scatter(hf, 32, hq ? 340 : 160, 40, 260, (x, z, y) => y > hf.liquid! + 0.2, 0.8, 3.2), [hf, hq])
  const caps2 = useMemo(() => scatter(hf, 33, 140, 40, 240, (x, z, y) => y > hf.liquid! + 0.2, 0.8, 3.4), [hf])
  const rocks = useMemo(() => scatter(hf, 34, 200, 40, 300, (x, z, y) => y > hf.liquid! - 0.3, 0.8, 3.0), [hf])
  const dm = useMemo(() => std({ roughness: 1 }), []), rm = useMemo(() => rockMat('#ffffff'), [])
  const cm = useMemo(() => glowMat('#44ff22', 1.4, { roughness: 0.4 }), []), cm2 = useMemo(() => glowMat('#a844ff', 1.4, { roughness: 0.4 }), []), sm2 = useMemo(() => std({ roughness: 0.8 }), [])
  return (
    <>
      <Inst geo={deadTreeGeo()} spots={dead} mat={dm} tint={(s, c) => c.setHSL(0.08, 0.15, 0.55 + s.k * 0.5)} />
      <Inst geo={stemGeo()} spots={caps} mat={sm2} /><Inst geo={capGeo()} spots={caps} mat={cm} tint={(s, c) => c.setHSL(0.27 + s.k * 0.06, 1, 0.5)} />
      <Inst geo={stemGeo()} spots={caps2} mat={sm2} /><Inst geo={capGeo()} spots={caps2} mat={cm2} tint={(s, c) => c.setHSL(0.76 + s.k * 0.06, 1, 0.55)} />
      <Inst geo={rockGeo(2)} spots={rocks} mat={rm} tint={(s, c) => c.setHSL(0.3, 0.1, 0.12 + s.k * 0.14)} sink={0.2} />
      <FloatingCastle pos={[-115, 46, -150]} s={2.4} reduce={reduce} seed={1} /><FloatingCastle pos={[135, 60, -210]} s={3.1} reduce={reduce} seed={2} /><FloatingCastle pos={[10, 82, -300]} s={4} reduce={reduce} seed={3} />
      <Bats reduce={reduce} />
      <Sprite pos={[-310, 190, -560]} size={780} color="#7dff3a" o={0.5} />
      <Particles count={hq ? 520 : 240} box={[220, 40, 220]} vel={[0.3, 0.9, 0.2]} size={0.7} color="#b6ff5a" at={[0, 8, 0]} reduce={reduce} seed={5} sway={1.8} opacity={0.75} />
      <Particles count={200} box={[260, 24, 260]} vel={[0.6, 0.1, 0.3]} size={14} color="#3a7a3a" at={[0, 3, 0]} reduce={reduce} seed={9} sway={1} opacity={0.14} />
      <Clouds count={8} color="#1c3a22" y={80} spread={420} speed={1.4} opacity={0.6} scale={230} seed={5} reduce={reduce} z={-240} depth={250} flat={0.4} />
    </>
  )
}

// ------------------------------------------------------------------------------------------------ MAGIC
function Asteroids({ rocks, reduce }: { rocks: Spot[]; reduce: boolean }) {
  const g = useRef<THREE.Group>(null), rm = useMemo(() => std({ roughness: 0.8, emissive: '#2a1060', emissiveIntensity: 0.35 }), [])
  useFrame((_, dt) => { if (g.current && !reduce) g.current.rotation.y += dt * 0.006 })
  return <group ref={g}><Inst geo={rockGeo(14)} spots={rocks} mat={rm} tint={(s, c) => c.setHSL(0.68 + s.k * 0.12, 0.35, 0.28 + s.k * 0.3)} /></group>
}
function MagicExtras({ hf, reduce, hq }: Ctx) {
  const rocks = useMemo(() => { const r = rng(41); return Array.from({ length: hq ? 220 : 110 }, () => { const a = r() * 6.28, d = 95 + r() * 190; return { x: Math.cos(a) * d, y: -30 + r() * 120, z: Math.sin(a) * d - 40, s: 0.8 + Math.pow(r(), 3) * 9, a: r() * 6.28, k: r() } as Spot }) }, [hq])
  const shards = useMemo(() => { const r = rng(42); return Array.from({ length: 60 }, () => { const a = r() * 6.28, d = 22 + r() * 70; return { x: Math.cos(a) * d, y: hf.h(Math.cos(a) * d, Math.sin(a) * d) + 0.2, z: Math.sin(a) * d, s: 0.5 + r() * 1.7, a: r() * 6.28, k: r() } as Spot }) }, [hf])
  const isl = useMemo(() => { const r = rng(43); return Array.from({ length: 14 }, (_, i) => { const a = r() * 6.28, d = 110 + r() * 150; return { x: Math.cos(a) * d, y: 10 + r() * 90, z: Math.sin(a) * d - 60, s: 3 + r() * 6, a: r() * 6.28, k: i / 14 } as Spot }) }, [])
  const islGeo = useGeo(() => compose([{ g: lump(8, 2, 0.14, 0.34), c: '#4a7a98', p: [0, 0, 0], s: [1, 1, 1] }, { g: lump(9, 2, 0.3, 1), c: '#2a2058', p: [0, -1.1, 0], s: [0.75, 1.4, 0.75] }, { g: cone(0.5, 1.6, 6), c: '#241a4a', p: [0, -3.1, 0], r: [Math.PI, 0, 0] }]))
  const im = useMemo(() => std({ roughness: 0.7 }), []), sm3 = useMemo(() => glowMat('#8a5cff', 0.9, { transparent: true, opacity: 0.88, roughness: 0.1, vertexColors: true }), [])
  const ring = useRef<THREE.Group>(null)
  useFrame(({ clock }) => { if (ring.current && !reduce) ring.current.children.forEach((c, i) => { c.rotation.y = clock.elapsedTime * (0.1 + i * 0.04) * (i % 2 ? -1 : 1); c.position.y = -2.4 + Math.sin(clock.elapsedTime * 0.5 + i) * 0.4 }) })
  return (
    <>
      <Asteroids rocks={rocks} reduce={reduce} />
      <Inst geo={crystalGeo()} spots={shards} mat={sm3} tint={(s, c) => c.setHSL(s.k > 0.5 ? 0.74 : 0.1, 0.9, 0.7)} sink={0.1} scale={0.9} />
      <Inst geo={islGeo} spots={isl} mat={im} tint={(s, c) => c.setHSL(0.62 + s.k * 0.15, 0.4, 0.55)} />
      <Planet pos={[-250, 110, -520]} r={90} seed={21} atmo="#b78bff" ringed reduce={reduce} />
      <Planet pos={[330, 170, -560]} r={52} seed={22} atmo="#ff9ab0" reduce={reduce} tilt={0.2} />
      <Planet pos={[40, 230, -700]} r={160} seed={23} atmo="#6aa8ff" reduce={reduce} tilt={0.5} />
      <RuneCircle y={-4.6} r={46} color="#c4b5fd" reduce={reduce} speed={0.03} seed={3} />
      <RuneCircle y={-4.5} r={26} color="#fcd34d" reduce={reduce} speed={-0.05} seed={5} k={0.8} />
      <group ref={ring} position={[0, 0, 0]}>{[0, 1, 2].map((i) => <mesh key={i} rotation={[Math.PI / 2 + i * 0.12, 0, i * 0.1]} position={[0, -2.4, 0]}><torusGeometry args={[16 + i * 11, 0.14, 8, 128]} /><meshBasicMaterial color={i === 1 ? '#fcd34d' : '#c4b5fd'} toneMapped={false} transparent opacity={0.8} fog={false} /></mesh>)}</group>
      <Particles count={hq ? 800 : 400} box={[260, 140, 260]} vel={[0.4, 1.2, 0.2]} size={0.6} color="#fcd34d" at={[0, 30, 0]} reduce={reduce} seed={3} sway={1.2} opacity={0.9} />
      <Particles count={300} box={[300, 160, 300]} vel={[-0.3, 0.5, 0]} size={0.5} color="#c4b5fd" at={[0, 30, 0]} reduce={reduce} seed={7} sway={1.2} opacity={0.8} />
    </>
  )
}

// ------------------------------------------------------------------------------------------------ DESERT
function DesertExtras({ hf, reduce, hq }: Ctx) {
  const cacti = useMemo(() => scatter(hf, 51, hq ? 90 : 50, 70, 260, (x, z, y, sl) => y < 8 && sl < 0.4, 0.7, 1.7), [hf, hq])
  const spires = useMemo(() => scatter(hf, 52, 110, 70, 340, (x, z, y, sl) => sl < 0.6, 0.6, 1.9), [hf])
  const rocks = useMemo(() => scatter(hf, 53, hq ? 360 : 160, 40, 330, () => true, 0.7, 3.4), [hf, hq])
  const cm = useMemo(() => std({ roughness: 0.9 }), []), rm = useMemo(() => rockMat('#ffffff'), [])
  return (
    <>
      <Inst geo={cactusGeo()} spots={cacti} mat={cm} tint={(s, c) => c.setHSL(0.27 + s.k * 0.05, 0.5, 0.45 + s.k * 0.2)} />
      <Inst geo={spireGeo()} spots={spires} mat={cm} tint={(s, c) => c.setHSL(0.05 + s.k * 0.04, 0.6, 0.55 + s.k * 0.3)} sink={0.5} />
      <Inst geo={rockGeo(12)} spots={rocks} mat={rm} tint={(s, c) => c.setHSL(0.07 + s.k * 0.03, 0.45, 0.4 + s.k * 0.2)} sink={0.3} />
      <Sprite pos={[-330, 230, -880]} size={1100} color="#ffd27a" o={0.6} />
      <Particles count={hq ? 900 : 400} box={[240, 36, 240]} vel={[22, 0.5, 4]} size={0.7} color="#f3c98a" at={[0, 6, 0]} reduce={reduce} seed={4} sway={2} opacity={0.5} />
      <Particles count={120} box={[240, 30, 240]} vel={[8, 0.4, 2]} size={22} color="#ecc690" at={[0, 5, 0]} reduce={reduce} seed={6} sway={2} opacity={0.1} />
      <Clouds count={7} color="#fff1dc" y={120} spread={460} speed={1.4} opacity={0.5} scale={240} seed={3} reduce={reduce} z={-260} depth={260} flat={0.3} />
    </>
  )
}

// ------------------------------------------------------------------------------------------------ FOREST
function Waterfall({ x, y, z, w, h, reduce }: { x: number; y: number; z: number; w: number; h: number; reduce: boolean }) {
  const tex = useMemo(() => { const c = document.createElement('canvas'); c.width = 64; c.height = 256; const g = c.getContext('2d')!, r = rng(5); for (let i = 0; i < 90; i++) { g.fillStyle = `rgba(255,255,255,${0.1 + r() * 0.5})`; g.fillRect(r() * 64, r() * 256, 1 + r() * 3, 20 + r() * 80) } const t = new THREE.CanvasTexture(c); t.wrapS = t.wrapT = THREE.RepeatWrapping; t.repeat.set(1, 2); return t }, [])
  useFrame((_, dt) => { if (!reduce) tex.offset.y -= dt * 0.9 })
  return (
    <group position={[x, y, z]}>
      <mesh rotation={[-0.1, 0, 0]}><planeGeometry args={[w, h]} /><meshBasicMaterial map={tex} color="#e8f6ff" transparent opacity={0.9} depthWrite={false} side={THREE.DoubleSide} toneMapped={false} /></mesh>
      <Sprite pos={[0, -h / 2 + 1, 3]} size={w * 3} color="#ffffff" o={0.55} />
    </group>
  )
}
function ForestExtras({ hf, reduce, hq }: Ctx) {
  const big = useMemo(() => scatter(hf, 61, hq ? 230 : 110, 56, 300, (x, z, y, sl) => y > hf.liquid! + 1.2 && y < 40 && sl < 0.55, 0.8, 1.7), [hf, hq])
  const small = useMemo(() => scatter(hf, 62, hq ? 700 : 300, 46, 320, (x, z, y, sl) => y > hf.liquid! + 0.8 && y < 55 && sl < 0.65, 0.7, 1.7), [hf, hq])
  const rocks = useMemo(() => scatter(hf, 63, 260, 40, 320, (x, z, y) => y > hf.liquid! - 0.5, 0.7, 3.0), [hf])
  const bushes = useMemo(() => scatter(hf, 64, hq ? 600 : 250, 38, 260, (x, z, y, sl) => y > hf.liquid! + 0.5 && sl < 0.6, 0.6, 1.6), [hf, hq])
  const flowers = useMemo(() => scatter(hf, 65, 500, 34, 160, (x, z, y, sl) => y > hf.liquid! + 0.4 && sl < 0.5, 0.5, 1.1), [hf])
  const bm = useMemo(() => std({ roughness: 0.85 }), []), rm = useMemo(() => rockMat('#ffffff'), []), fm = useMemo(() => glowMat('#ffffff', 0.5, { roughness: 0.6 }), [])
  const bush = useGeo(() => compose([{ g: lump(7, 2, 0.3, 0.7), c: '#3a8a3a', s: 1.6, p: [0, 0.8, 0] }, { g: lump(8, 2, 0.3, 0.7), c: '#4fa04a', s: 1.2, p: [1.2, 0.6, 0.4] }]))
  const flo = useGeo(() => compose([{ g: cyl(0.03, 0.04, 0.9, 4), c: '#4a8a3a', p: [0, 0.45, 0] }, { g: new THREE.SphereGeometry(0.22, 8, 6), c: '#ffffff', p: [0, 1.0, 0] }]))
  return (
    <>
      <Inst geo={bigTreeGeo(3)} spots={big} mat={bm} tint={(s, c) => c.setHSL(0.27 + s.k * 0.06, 0.3 + s.k * 0.2, 0.55 + s.k * 0.35)} />
      <Inst geo={smallTreeGeo()} spots={small} mat={bm} tint={(s, c) => c.setHSL(0.24 + s.k * 0.1, 0.35, 0.55 + s.k * 0.4)} />
      <Inst geo={bush} spots={bushes} mat={bm} tint={(s, c) => c.setHSL(0.26 + s.k * 0.08, 0.4, 0.6 + s.k * 0.35)} />
      <Inst geo={flo} spots={flowers} mat={fm} tint={(s, c) => c.setHSL(s.k < 0.33 ? 0.95 : s.k < 0.66 ? 0.13 : 0.75, 0.9, 0.62)} />
      <Inst geo={rockGeo(7)} spots={rocks} mat={rm} tint={(s, c) => c.setHSL(0.2 + s.k * 0.1, 0.18, 0.28 + s.k * 0.18)} sink={0.3} />
      {CLIFFS.map((c, i) => <Waterfall key={i} x={c.x + 0.0} z={c.z + c.r * 0.9} y={hf.h(c.x, c.z + c.r * 0.9) + c.h * 0.45 - 2} w={9 + i * 3} h={c.h * 0.95} reduce={reduce} />)}
      <GodRays color="#fff1c0" count={hq ? 12 : 6} origin={[-40, 90, -60]} spread={90} len={110} width={11} k={0.2} reduce={reduce} tilt={[0.28, 0.32]} seed={3} />
      <Particles count={hq ? 420 : 200} box={[200, 24, 200]} vel={[0.25, 0.3, 0.1]} size={0.7} color="#d8ff7a" at={[0, 4, 0]} reduce={reduce} seed={4} sway={2.2} opacity={0.95} />
      <Particles count={160} box={[220, 60, 220]} vel={[0.8, -0.5, 0.3]} size={0.4} color="#b8e86a" at={[0, 20, 0]} reduce={reduce} seed={7} sway={1.4} opacity={0.7} />
      <Clouds count={8} color="#ffffff" y={110} spread={440} speed={1.3} opacity={0.55} scale={240} seed={6} reduce={reduce} z={-260} depth={250} flat={0.32} />
    </>
  )
}

// ------------------------------------------------------------------------------------------------ SEA
function Fish({ reduce, hq }: { reduce: boolean; hq: boolean }) {
  const ref = useRef<THREE.InstancedMesh>(null), N = hq ? 220 : 110
  const sch = useMemo(() => { const r = rng(91); return Array.from({ length: N }, (_, i) => { const s = i % 7; return { s, R: 40 + s * 13, y: -2 + s * 5 + r() * 6, sp: (0.06 + (s % 3) * 0.03) * (s % 2 ? -1 : 1), off: r() * 0.35, ph: r() * 6.28, z: -50 + s * 14, w: 0.8 + r() * 0.6 } }) }, [N])
  const o = useMemo(() => new THREE.Object3D(), []), cols = useMemo(() => { const r = rng(5), pal = ['#ffb347', '#47d6ff', '#ff6a8a', '#ffe14a', '#a6ff6a', '#d89aff', '#ffffff']; return sch.map((f) => new THREE.Color(pal[f.s]).offsetHSL(0, 0, (r() - 0.5) * 0.1)) }, [sch])
  useLayoutEffect(() => { const m = ref.current; if (m) { cols.forEach((c, i) => m.setColorAt(i, c)); if (m.instanceColor) m.instanceColor.needsUpdate = true } }, [cols])
  useFrame(({ clock }) => {
    const m = ref.current; if (!m) return; const t = reduce ? 0 : clock.elapsedTime
    sch.forEach((f, i) => { const a = t * f.sp + f.off + f.s, x = Math.cos(a) * f.R, z = Math.sin(a) * f.R * 0.7 + f.z; o.position.set(x + Math.sin(t * 2 + f.ph) * 0.8, f.y + Math.sin(t * 0.8 + f.ph) * 1.5, z); o.rotation.set(0, -a + (f.sp > 0 ? 0 : Math.PI) + (f.sp > 0 ? Math.PI : 0) * 0 + Math.PI / 2 * (f.sp > 0 ? -1 : 1) * 0, Math.sin(t * 9 + f.ph) * 0.12); o.rotation.y = -Math.atan2(Math.sin(a) * f.R * 0.7 * (f.sp > 0 ? 1 : -1), -Math.cos(a) * f.R * (f.sp > 0 ? 1 : -1)) * 1 + Math.PI; o.scale.setScalar(f.w * 1.5); o.updateMatrix(); m.setMatrixAt(i, o.matrix) })
    m.instanceMatrix.needsUpdate = true
  })
  const mat = useMemo(() => std({ roughness: 0.35, metalness: 0.2, emissive: '#223344', emissiveIntensity: 0.4 }), [])
  return <instancedMesh ref={ref} args={[fishGeo(), mat, N]} frustumCulled={false} />
}
function Whale({ reduce }: { reduce: boolean }) {
  const g = useRef<THREE.Group>(null), tail = useRef<THREE.Group>(null)
  const { body, fl, fluke } = useMemo(() => ({
    body: compose([{ g: lump(81, 3, 0.04, 1), c: '#5a7390', s: [13, 3.6, 3.8] }, { g: lump(82, 2, 0.04, 1), c: '#c9d6e2', p: [1.5, -1.9, 0], s: [9, 1.4, 2.6] }, { g: new THREE.SphereGeometry(0.3, 8, 6), c: '#101820', p: [8.8, 0.5, 2.3] }, { g: new THREE.SphereGeometry(0.3, 8, 6), c: '#101820', p: [8.8, 0.5, -2.3] }]),
    fl: compose([{ g: lump(83, 2, 0.04, 1), c: '#4a6580', s: [3.2, 0.3, 1.1] }]), fluke: compose([{ g: lump(84, 2, 0.04, 1), c: '#4a6580', s: [1.2, 0.35, 5] }]),
  }), [])
  useFrame(({ clock }) => {
    if (!g.current || reduce) return; const t = clock.elapsedTime * 0.035
    g.current.position.set(Math.cos(t) * 150, 26 + Math.sin(t * 3) * 3, Math.sin(t) * 120 - 40); g.current.rotation.y = -t + Math.PI
    if (tail.current) tail.current.rotation.z = Math.sin(clock.elapsedTime * 0.8) * 0.28
  })
  const m = useMemo(() => std({ roughness: 0.55 }), [])
  return <group ref={g} position={[150, 26, -40]} scale={1.6}><mesh geometry={body} material={m} /><group ref={tail} position={[-11, 0, 0]}><mesh geometry={fluke} material={m} position={[-3, 0, 0]} /><mesh geometry={lump(85, 2, 0.04, 1)} material={m} position={[-1, 0, 0]} scale={[4, 1.2, 1.3]} /></group><mesh geometry={fl} material={m} position={[4, -1.6, 3.7]} rotation={[0.5, 0.3, 0.4]} /><mesh geometry={fl} material={m} position={[4, -1.6, -3.7]} rotation={[-0.5, -0.3, 0.4]} /></group>
}
function Jelly({ x, y, z, s, ph, reduce }: { x: number; y: number; z: number; s: number; ph: number; reduce: boolean }) {
  const g = useRef<THREE.Group>(null)
  useFrame(({ clock }) => { if (!g.current || reduce) return; const t = clock.elapsedTime + ph; g.current.position.y = y + Math.sin(t * 0.6) * 3; g.current.scale.set(s * (1 + Math.sin(t * 1.8) * 0.1), s * (1 - Math.sin(t * 1.8) * 0.1), s * (1 + Math.sin(t * 1.8) * 0.1)) })
  return (
    <group ref={g} position={[x, y, z]}>
      <mesh><sphereGeometry args={[2.2, 24, 12, 0, Math.PI * 2, 0, Math.PI / 2]} /><meshStandardMaterial color="#ff9adf" emissive="#ff4fd0" emissiveIntensity={0.9} transparent opacity={0.55} side={THREE.DoubleSide} roughness={0.2} /></mesh>
      {Array.from({ length: 9 }, (_, i) => { const a = (i / 9) * 6.28; return <mesh key={i} position={[Math.cos(a) * 1.2, -3, Math.sin(a) * 1.2]}><cylinderGeometry args={[0.03, 0.05, 6, 4]} /><meshBasicMaterial color="#ff9adf" transparent opacity={0.55} toneMapped={false} /></mesh> })}
      <Sprite pos={[0, 0, 0]} size={9} color="#ff6ad8" o={0.5} />
    </group>
  )
}
function SeaExtras({ hf, reduce, hq }: Ctx) {
  const coral = [0, 1, 2].map((v) => useMemo(() => scatter(hf, 71 + v, hq ? 260 : 110, 44, 280, (x, z, y, sl) => sl < 0.7, 0.9, 2.4), [hf, hq, v])) // eslint-disable-line react-hooks/rules-of-hooks
  const kelp = useMemo(() => scatter(hf, 75, hq ? 520 : 220, 46, 300, (x, z, y, sl) => sl < 0.6, 0.7, 1.6), [hf, hq])
  const rocks = useMemo(() => scatter(hf, 76, 260, 40, 320, () => true, 0.8, 4), [hf])
  const cm = useMemo(() => std({ roughness: 0.6, emissive: '#331133', emissiveIntensity: 0.25 }), []), rm = useMemo(() => rockMat('#ffffff'), [])
  const t = useRef({ value: 0 }), km = useMemo(() => {
    const m = std({ roughness: 0.6, side: THREE.DoubleSide, emissive: '#0a3a1a', emissiveIntensity: 0.3 })
    m.onBeforeCompile = (sh) => { sh.uniforms.uT = t.current; sh.vertexShader = sh.vertexShader.replace('#include <common>', '#include <common>\nuniform float uT;').replace('#include <begin_vertex>', '#include <begin_vertex>\nfloat sw = pow(max(position.y,0.0)/15.0, 1.4); vec3 ip = vec3(instanceMatrix[3][0], 0.0, instanceMatrix[3][2]); transformed.x += sin(uT*0.9 + ip.x*0.3 + position.y*0.35) * 1.5 * sw; transformed.z += cos(uT*0.7 + ip.z*0.27 + position.y*0.3) * 1.1 * sw;') }
    m.customProgramCacheKey = () => 'kelp'; return m
  }, [])
  useFrame(({ clock }) => { if (!reduce) t.current.value = clock.elapsedTime })
  const jel = useMemo(() => { const r = rng(55); return Array.from({ length: hq ? 16 : 8 }, () => ({ x: (r() - 0.5) * 240, y: -2 + r() * 34, z: (r() - 0.5) * 240 - 20, s: 0.7 + r() * 1.1, ph: r() * 6 })) }, [hq])
  return (
    <>
      {coral.map((sp, v) => <Inst key={v} geo={coralGeo(v)} spots={sp} mat={cm} tint={(s, c) => c.setHSL([0.93, 0.07, 0.78][v] + s.k * 0.06, 0.8, 0.55)} sink={0.15} />)}
      <Inst geo={kelpGeo()} spots={kelp} mat={km} tint={(s, c) => c.setHSL(0.27 + s.k * 0.1, 0.6, 0.35 + s.k * 0.2)} />
      <Inst geo={rockGeo(6)} spots={rocks} mat={rm} tint={(s, c) => c.setHSL(0.55, 0.2, 0.3 + s.k * 0.2)} sink={0.3} />
      <Fish reduce={reduce} hq={hq} /><Whale reduce={reduce} />
      {jel.map((j, i) => <Jelly key={i} {...j} reduce={reduce} />)}
      <GodRays color="#aef4ff" count={hq ? 22 : 12} origin={[-30, 46, -30]} spread={150} len={90} width={13} k={0.26} reduce={reduce} tilt={[0.18, 0.25]} seed={7} />
      <Particles count={hq ? 520 : 240} box={[220, 60, 220]} vel={[0, 3.2, 0]} size={0.6} color="#d8f6ff" at={[0, 14, 0]} reduce={reduce} seed={3} sway={0.6} opacity={0.7} />
      <Particles count={hq ? 900 : 400} box={[260, 70, 260]} vel={[0.3, -0.4, 0.15]} size={0.3} color="#c8f0ff" at={[0, 14, 0]} reduce={reduce} seed={8} sway={0.5} opacity={0.5} />
    </>
  )
}

// ------------------------------------------------------------------------------------------------ definitions
const SUN = (dir: [number, number, number]) => dir
export const WORLDS: Record<WorldId, WorldDef> = {
  frozen: {
    spec: { id: 'frozen', size: 760, seg: 270, seed: 3, flatY: -4.8, flatR: 62, rise: 200, amp: 80, liqY: -7.4, stops: [[-9, '#6f94b8'], [-6, '#bcd4ea'], [14, '#cfe0f0'], [45, '#b4c8de'], [85, '#a4b8d0'], [130, '#e6eef8']], rock: '#7a8ba6', slope: 0.74, tint: 0.12 }, tex: { ground: 'snow', rock: 'rock', sG: 10, sK: 14, nS: 1.0, rough: 1.0 },
    sky: { top: '#02082a', mid: '#2a5a9a', bot: '#9cc8ee', stars: 0.5, cloud: 0, cloudCol: '#c8e0ff', aurora: { a: '#2dffb0', b: '#9a5cff', k: 0.7 }, hdr: { url: 'winter_lake.hdr', yaw: 0.537, k: 1.15, tint: [0.92, 1.0, 1.12] } },
    far: { amp: 330, seed: 3, inner: 330, outer: 1250, stops: [[-30, '#5f7fa6'], [60, '#8fa8c8'], [150, '#d0def0'], [230, '#ffffff'], [400, '#ffffff']], rock: '#566a88', slope: 0.6, sharp: 1.5 }, fog: ['#6fa8d8', 0.0017], bg: '#6fa8d8', light: { key: '#f0f6ff', ki: 3.0, dir: [-80, 38, -22], hemi: ['#8fb4f4', '#d8e8f8'], hi: 0.8, env: 0.8 },
    liquid: { kind: 'ice', y: -7.4, a: '#4a98d0', b: '#bfe8ff', sky: '#6fa8d8', sun: [-0.5, 0.28, -0.8], size: 900 }, rough: 0.55, Extras: FrozenExtras,
  },
  lava: {
    spec: { id: 'lava', size: 800, seg: 280, seed: 7, flatY: -4.8, flatR: 62, rise: 210, amp: 52, liqY: -9.6, stops: [[-12, '#1b1210'], [0, '#2d201c'], [25, '#3c2c27'], [60, '#4b3a33'], [120, '#2c2422']], rock: '#241a18', slope: 0.62, tint: 0.3 }, tex: { ground: 'sandstone', rock: 'rock', sG: 8, sK: 13, nS: 1.3, rough: 1.0 },
    sky: { top: '#140303', mid: '#7a1c08', bot: '#ff7d1e', sun: { dir: SUN([0.35, 0.09, -0.94]), color: '#ff7a28', size: 0.075, glow: 5 }, stars: 0, cloud: 0.35, cloudCol: '#3a1c16', hdr: { url: 'sunset_fire.hdr', yaw: 0.361, k: 1.1, tint: [1.7, 0.62, 0.36], fade: 0.14 } },
    far: { amp: 300, seed: 7, inner: 330, outer: 1250, stops: [[-30, '#1c1210'], [100, '#2e211d'], [260, '#3c2c27'], [420, '#251c1a']], rock: '#1c1412', slope: 0.6, sharp: 1.4, glow: true, cones: [{ a: -2.1, r: 560, h: 330, w: 260, crater: true }, { a: -1.2, r: 620, h: 380, w: 300, crater: true }, { a: -0.5, r: 520, h: 260, w: 220, crater: true }] }, fog: ['#8f3a14', 0.0021], bg: '#8f3a14', light: { key: '#ff9a50', ki: 1.4, dir: [30, 22, 40], hemi: ['#ff8a4a', '#2a0a05'], hi: 0.7, env: 0.45 },
    liquid: { kind: 'lava', y: -9.6, a: '#ff4a05', b: '#ffd060', sky: '#8f3a14', sun: [0.3, 0.1, -0.9] }, fx: { glowCol: '#ff6a10', glowK: 3.2 }, rough: 0.9, Extras: LavaExtras,
  },
  poison: {
    spec: { id: 'poison', size: 780, seg: 270, seed: 5, flatY: -4.8, flatR: 62, rise: 190, amp: 56, liqY: -8.6, stops: [[-10, '#1a2812'], [0, '#2d3d1b'], [30, '#3e4a28'], [70, '#4a4a34'], [120, '#3a3a3a']], rock: '#2a2f2a', slope: 0.66, tint: 0.3 }, tex: { ground: 'forest', rock: 'mossy', sG: 9, sK: 12, nS: 1.2, rough: 1.0 },
    sky: { top: '#030806', mid: '#0e2a18', bot: '#3f9a3a', sun: { dir: SUN([-0.42, 0.34, -0.8]), color: '#9dff7a', size: 0.08, glow: 14 }, stars: 0.4, cloud: 0.45, cloudCol: '#1d4426', hdr: { url: 'night_stars.hdr', yaw: 0.0, k: 3.2, tint: [0.7, 1.2, 0.85], fade: 0.12 } },
    far: { amp: 300, seed: 5, inner: 330, outer: 1250, stops: [[-30, '#14201a'], [100, '#223028'], [220, '#364540'], [380, '#4a5a56']], rock: '#1a241f', slope: 0.55, sharp: 1.8 }, fog: ['#1d5028', 0.0021], bg: '#1d5028', light: { key: '#a8ff80', ki: 0.9, dir: [-30, 40, 30], hemi: ['#6cff6a', '#10200c'], hi: 0.7, env: 0.4 },
    liquid: { kind: 'toxic', y: -8.6, a: '#28b81a', b: '#b6ff3a', sky: '#1d5028', sun: [-0.42, 0.34, -0.8] }, rough: 0.9, Extras: PoisonExtras,
  },
  magic: {
    spec: { id: 'magic', size: 240, seg: 210, seed: 9, flatY: -4.8, flatR: 36, rise: 38, amp: 10, stops: [[-40, '#1b1240'], [-8, '#2a2060'], [-4, '#3f3c90'], [2, '#4f5ab0'], [14, '#7a7ad2']], rock: '#251b52', slope: 0.62, tint: 0.2 }, tex: { ground: 'rock', rock: 'rock', sG: 12, sK: 14, nS: 1.0, rough: 0.8 },
    sky: { top: '#03010c', mid: '#1b0b52', bot: '#5a2a9c', stars: 1.3, cloud: 0, cloudCol: '#ffffff', nebula: { a: '#7a2cff', b: '#ff4fa8', k: 1.1 } },
    fog: ['#2a1664', 0.0016], bg: '#05020f', light: { key: '#d6c8ff', ki: 1.5, dir: [-30, 40, 30], hemi: ['#a58bff', '#2a1060'], hi: 0.9, env: 0.6 }, rough: 0.7, Extras: MagicExtras,
  },
  desert: {
    spec: { id: 'desert', size: 800, seg: 280, seed: 2, flatY: -4.8, flatR: 60, rise: 100, amp: 62, stops: [[-8, '#a9723a'], [0, '#d29a54'], [12, '#e0ae6c'], [30, '#c98a48'], [48, '#a95a30'], [75, '#7c3e24']], rock: '#a05c34', slope: 0.6, tint: 0.14 }, tex: { ground: 'sandstone', rock: 'sandstone', sG: 11, sK: 16, nS: 1.4, rough: 1.0 },
    sky: { top: '#2a6cb0', mid: '#f0c48c', bot: '#ffdca4', sun: { dir: SUN([-0.97, 0.1, -0.24]), color: '#fff0be', size: 0.09, glow: 9 }, stars: 0, cloud: 0.12, cloudCol: '#fff4e6', hdr: { url: 'sunset_fire.hdr', yaw: 0.629, k: 1.25, tint: [1.15, 1.02, 0.78], fade: 0.14 } },
    far: { amp: 240, seed: 2, inner: 330, outer: 1250, stops: [[-30, '#c58a4a'], [60, '#c07a40'], [140, '#a85a32'], [240, '#8a4228'], [360, '#7a3a24']], rock: '#9a5632', slope: 0.5, sharp: 1.1, step: 40 }, fog: ['#efc48e', 0.0015], bg: '#efc48e', light: { key: '#ffcf94', ki: 2.4, dir: [-90, 30, -20], hemi: ['#ffd8a8', '#a86a3a'], hi: 0.45, env: 0.5 }, rough: 0.95, Extras: DesertExtras,
  },
  forest: {
    spec: { id: 'forest', size: 800, seg: 280, seed: 4, flatY: -4.8, flatR: 62, rise: 190, amp: 50, liqY: -8.8, stops: [[-10, '#3d5c2a'], [0, '#4c8c34'], [25, '#418030'], [50, '#5b7d3a'], [85, '#6a6a58']], rock: '#6a604a', slope: 0.66, tint: 0.2 }, tex: { ground: 'grass', rock: 'mossy', sG: 10, sK: 14, nS: 1.0, rough: 1.0 },
    sky: { top: '#2574c4', mid: '#8fd0f0', bot: '#e8f6e0', sun: { dir: SUN([-0.4, 0.55, -0.7]), color: '#fff6d0', size: 0.05, glow: 12 }, stars: 0, cloud: 0.5, cloudCol: '#ffffff' },
    far: { amp: 300, seed: 4, inner: 330, outer: 1250, stops: [[-30, '#3a5a3a'], [80, '#456a4e'], [180, '#7a8e90'], [300, '#d8e4ee'], [420, '#ffffff']], rock: '#4e5a50', slope: 0.58, sharp: 1.5 }, fog: ['#b2dcc2', 0.0018], bg: '#b2dcc2', light: { key: '#fff1cc', ki: 2.2, dir: [-40, 56, 50], hemi: ['#bfe6ff', '#5a8a3a'], hi: 0.9, env: 0.8 },
    liquid: { kind: 'water', y: -8.8, a: '#0f5a6a', b: '#2aa6a0', sky: '#a8d8f0', sun: [-0.4, 0.55, -0.7], size: 900 }, rough: 0.9, Extras: ForestExtras,
  },
  sea: {
    spec: { id: 'sea', size: 760, seg: 270, seed: 6, flatY: -10, flatR: 70, rise: 120, amp: 44, stops: [[-18, '#8a8a62'], [-9, '#cbbd8e'], [8, '#9ba26c'], [30, '#5d6c5c'], [60, '#4a5a62']], rock: '#4a5a62', slope: 0.62, tint: 0.16 }, tex: { ground: 'sandstone', rock: 'rock', sG: 10, sK: 14, nS: 1.0, rough: 0.9 },
    sky: { top: '#0b6296', mid: '#0f82b0', bot: '#052e48', stars: 0, cloud: 0, cloudCol: '#ffffff' },
    fog: ['#0b6c98', 0.0095], bg: '#0b6c98', light: { key: '#bff6ff', ki: 1.6, dir: [-20, 60, 20], hemi: ['#6fd8ff', '#0a4a6a'], hi: 1.0, env: 0.7 }, fx: { caustic: '#baf4ff', causticK: 0.32 },
    surfY: 48, liquid: { kind: 'under', y: 48, a: '#37bde0', b: '#d6ffff', sky: '#0b6c98', sun: [0, 1, 0], size: 1600 }, rough: 0.95, Extras: SeaExtras,
  },
}

/** Terrain + sky + fog + lights + liquid + props of one world. `onField` hands the height function to the camera so it never sinks into the ground. */
/** The terrain spec actually built (denser on capable machines). */
const terrainSpec = (d: WorldDef, hq: boolean): TerrainSpec => (hq ? { ...d.spec, seg: Math.round(d.spec.seg * 1.2) } : d.spec)
/** Starts building a world's terrain in the background (called when you hover or pick it in Personalise), so it is ready when the dialog closes. */
export function prefetchWorld(world: WorldId, hq: boolean) { const d = WORLDS[world]; void buildWorld(`${world}:${hq ? 1 : 0}`, terrainSpec(d, hq), d.far ?? null).catch(() => undefined) }

export function Environment({ world, reduce, hq, ibl, sh, tier, onField }: { world: WorldId; reduce: boolean; hq: boolean; ibl: boolean; sh: number; tier: 'low' | 'mid' | 'high'; onField: (f: HeightField, d: WorldDef) => void }) {
  const d = WORLDS[world], scene = useThree((s) => s.scene)
  const hf = useMemo(() => heightField(d.spec), [d])
  const envModel = useModel(world, 'environment')     // an artist-made environment (public/worlds/models) replaces the procedural terrain
  const [built, setBuilt] = useState<{ geo: THREE.BufferGeometry; far: THREE.BufferGeometry | null } | null>(null)
  useEffect(() => {      // terrain is built in a Web Worker: the page never freezes while a world is made, and a world seen before appears at once
    let on = true, mine: THREE.BufferGeometry[] = []
    void buildWorld(`${world}:${hq ? 1 : 0}`, terrainSpec(d, hq), d.far ?? null).then((b) => {
      if (!on) return
      const g = toGeometry(b.terrain), f = b.far ? toGeometry(b.far) : null; mine = f ? [g, f] : [g]; setBuilt({ geo: g, far: f })
    }).catch(() => undefined)
    return () => { on = false; mine.forEach((m) => m.dispose()); setBuilt(null) }
  }, [d, world, hq])
  const time = useRef({ value: 0 })
  const mat = useMemo(() => {
    const m = new THREE.MeshStandardMaterial({ vertexColors: true, roughness: d.tex ? 1 : d.rough, metalness: 0 })
    patchTerrain(m, d.fx ?? {}, time.current, d.tex); return m
  }, [d])
  const farMat = useMemo(() => { const m = new THREE.MeshStandardMaterial({ vertexColors: true, roughness: 0.95 }); patchTerrain(m, d.far?.glow ? { glowCol: '#ff6a10', glowK: 3 } : {}, time.current); return m }, [d])
  useEffect(() => () => { mat.dispose(); farMat.dispose() }, [mat, farMat])
  // image-based lighting from the world's own sky (so reflections and ambient light match what you see)
  const { gl } = useThree()
  useEffect(() => {
    if (!ibl) return
    let on = true, env: THREE.Texture | null = null
    const build = async () => {
      if (d.sky.hdr) await loadHdr(d.sky.hdr.url).catch(() => undefined)
      if (!on) return
      const m = makeSkyMaterial(d.sky); if (d.sky.hdr) { const t = await loadHdr(d.sky.hdr.url).catch(() => null); if (t) { m.uniforms.hdr.value = t; m.uniforms.hasHdr.value = 1 } }
      const sc = new THREE.Scene(); sc.add(new THREE.Mesh(new THREE.SphereGeometry(1400, 32, 24), m))
      const pm = new THREE.PMREMGenerator(gl); env = pm.fromScene(sc, 0, 1, 3000).texture; pm.dispose(); m.dispose()
      if (on) { scene.environment = env; scene.environmentIntensity = d.light.env }
    }
    void build()
    return () => { on = false; scene.environment = null; env?.dispose() }
  }, [gl, scene, d, ibl])
  useEffect(() => { onField(hf, d) }, [hf, d, onField])
  useEffect(() => { scene.fog = new THREE.FogExp2(d.fog[0], d.fog[1] * 1.4); scene.background = new THREE.Color(d.bg); return () => { scene.fog = null } }, [scene, d])
  useFrame(({ clock }) => { if (!reduce) time.current.value = clock.elapsedTime })
  const L = d.light
  return (
    <>
      <SkyDome cfg={d.sky} reduce={reduce} />
      <hemisphereLight args={[L.hemi[0], L.hemi[1], L.hi]} />
      <directionalLight position={L.dir} intensity={L.ki} color={L.key} castShadow={sh > 0} shadow-mapSize={[sh || 512, sh || 512]} shadow-bias={-0.0004} shadow-normalBias={0.5}><orthographicCamera attach="shadow-camera" args={[-95, 95, 95, -95, 1, 420]} /></directionalLight>
      {envModel ? <primitive object={envModel} /> : <>{built && <mesh geometry={built.geo} material={mat} receiveShadow />}{built?.far && <mesh geometry={built.far} material={farMat} />}</>}
      {d.liquid && <Liquid cfg={{ ...d.liquid, y: d.liquid.y }} reduce={reduce} />}
      <d.Extras hf={hf} spec={d.spec} reduce={reduce} hq={hq} />
      <Atmosphere world={world} hf={hf} flatY={d.spec.flatY} reduce={reduce} hq={hq} tier={tier} />
    </>
  )
}
void mix; void fbm; void col
