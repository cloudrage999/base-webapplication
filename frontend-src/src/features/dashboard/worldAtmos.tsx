import { useEffect, useLayoutEffect, useMemo, useRef } from 'react'
import { useFrame } from '@react-three/fiber'
import * as THREE from 'three'
import { compose, lump, scatter, type HeightField, type Mat4Part, type Spot, type WorldId } from './worldGen'

// What makes a place feel like a place, not a diorama: layers of drifting ground mist that thicken the distance, and big ruined structures (pillars,
// arches, walls, spires, obelisks) standing at different depths, each a bit hazier than the one in front. Both are cheap (a few planes, a few
// instanced meshes) and are added to every world with the world's own colours.

const MIST_V = 'varying vec3 vW; varying vec2 vP; void main(){ vec4 w = modelMatrix*vec4(position,1.0); vW = w.xyz; vP = position.xy; gl_Position = projectionMatrix*viewMatrix*w; }'
const MIST_F = /* glsl */ `
  varying vec3 vW; varying vec2 vP; uniform float t, op, R, seed; uniform vec3 col;
  float h(vec2 p){ return fract(sin(dot(p, vec2(127.1, 311.7)) + seed) * 43758.5453); }
  float n(vec2 p){ vec2 i = floor(p), f = fract(p); f = f*f*(3.0 - 2.0*f); return mix(mix(h(i), h(i + vec2(1.,0.)), f.x), mix(h(i + vec2(0.,1.)), h(i + vec2(1.,1.)), f.x), f.y); }
  float fbm(vec2 p){ return 0.5*n(p) + 0.25*n(p*2.03 + 7.0) + 0.125*n(p*4.1 + 3.0) + 0.0625*n(p*8.3 + 1.0); }
  void main(){
    vec2 p = vP * 0.011 + vec2(t * 0.012, t * 0.007);
    float m = smoothstep(0.32, 0.92, fbm(p) * 1.55);
    float d = length(vP) / R;
    float edge = smoothstep(1.0, 0.45, d) * smoothstep(0.02, 0.12, d);
    float near = smoothstep(10.0, 46.0, distance(vW, cameraPosition));           // never a wall of fog in front of the lens
    gl_FragColor = vec4(col, m * op * edge * near);
  }`

export function Mist({ y, color, opacity, reduce, seed = 1, R = 330, speed = 1 }: { y: number; color: string; opacity: number; reduce: boolean; seed?: number; R?: number; speed?: number }) {
  const mat = useMemo(() => new THREE.ShaderMaterial({ transparent: true, depthWrite: false, fog: false, vertexShader: MIST_V, fragmentShader: MIST_F, side: THREE.DoubleSide, uniforms: { t: { value: seed * 40 }, op: { value: opacity }, R: { value: R }, seed: { value: seed * 3.7 }, col: { value: new THREE.Color(color) } } }), [color, opacity, R, seed])
  useEffect(() => () => mat.dispose(), [mat])
  useFrame((_, dt) => { if (!reduce) mat.uniforms.t.value += dt * speed })
  return <mesh position={[0, y, 0]} rotation={[-Math.PI / 2, 0, 0]} material={mat} renderOrder={5}><planeGeometry args={[R * 2, R * 2, 1, 1]} /></mesh>
}

// ---------------------------------------------------------------------------------------------------- ruins
const shade = (base: THREE.Color, k: number, hh = 0) => new THREE.Color().copy(base).offsetHSL(hh, 0, k)
const box = (w: number, h: number, d: number) => new THREE.BoxGeometry(w, h, d)
const cyl = (a: number, b: number, h: number, n = 10) => new THREE.CylinderGeometry(a, b, h, n)

function pillarGeo(base: THREE.Color, seed: number) {
  const P: Mat4Part[] = [{ g: box(3.4, 1.2, 3.4), c: shade(base, -0.05), p: [0, 0.6, 0] }, { g: box(2.7, 0.7, 2.7), c: shade(base, -0.02), p: [0, 1.55, 0] }]
  for (let i = 0; i < 3; i++) P.push({ g: cyl(1.05 - i * 0.05, 1.15 - i * 0.05, 3.3, 12), c: shade(base, 0.02 * i), p: [0, 3.5 + i * 3.35, 0], r: [0, i * 0.4, 0] })
  P.push({ g: lump(seed, 2, 0.5, 0.55), c: shade(base, 0.05), p: [0, 13.4, 0], s: [1.2, 1.5, 1.2] }, { g: lump(seed + 3, 1, 0.5, 0.7), c: shade(base, -0.06), p: [2.4, 0.7, 1.6], s: [1.1, 0.7, 1] })
  return compose(P)
}
function archGeo(base: THREE.Color, seed: number) {
  const P: Mat4Part[] = []
  for (const sx of [-1, 1]) {
    P.push({ g: box(2.8, 1, 2.8), c: shade(base, -0.05), p: [sx * 4.6, 0.5, 0] }, { g: box(2.0, 8.2, 2.0), c: base, p: [sx * 4.6, 5.1, 0] })
  }
  const n = 11
  for (let i = 0; i <= n; i++) {
    if (i === 4 || i === 5 || (i === 8 && seed % 2)) continue                        // a broken arch: missing stones
    const a = Math.PI * (i / n), x = Math.cos(a) * 4.6, y = 9.2 + Math.sin(a) * 4.2
    P.push({ g: box(2.0, 2.3, 2.1), c: shade(base, ((i * 7 + seed) % 5) * 0.012 - 0.02), p: [x, y, 0], r: [0, 0, a - Math.PI / 2] })
  }
  P.push({ g: lump(seed + 5, 1, 0.5, 0.6), c: shade(base, -0.05), p: [0.4, 0.6, 1.8], s: [1.6, 0.8, 1.2] }, { g: lump(seed + 8, 1, 0.5, 0.6), c: shade(base, -0.03), p: [-1.2, 0.5, -1.4], s: [1.1, 0.6, 1] })
  return compose(P)
}
function wallGeo(base: THREE.Color, seed: number) {
  const P: Mat4Part[] = []
  P.push({ g: box(20, 1.1, 3.4), c: shade(base, -0.06), p: [0, 0.55, 0] })                                    // foundation
  for (let i = 0; i < 9; i++) {                                                                            // a ruined wall: smoothly varying height, crumbled top, leaning blocks
    const x = (i - 4) * 2.2, h = 4.5 + Math.sin(i * 0.9 + seed) * 2.1 + Math.cos(i * 2.3 + seed * 2) * 1.2, w = 2.2 + ((i * 7 + seed) % 3) * 0.12
    P.push({ g: box(w, h, 2.1), c: shade(base, ((i + seed) % 4) * 0.014 - 0.02), p: [x, 1.1 + h / 2, 0], r: [0, 0, Math.sin(i * 1.7 + seed) * 0.03] })
    P.push({ g: lump(seed + i, 1, 0.5, 0.45), c: shade(base, 0.02), p: [x, 1.1 + h, 0], s: [w * 0.62, 0.8, 1.2] })
  }
  P.push({ g: box(2.2, 11, 2.6), c: shade(base, -0.02), p: [-10, 6.6, 0] }, { g: lump(seed + 40, 2, 0.55, 0.5), c: shade(base, 0.04), p: [-10, 12.6, 0], s: [1.6, 1.4, 1.6] }, { g: lump(seed + 41, 1, 0.5, 0.6), c: shade(base, -0.05), p: [3, 0.9, 3.4], s: [2, 1, 1.4] })
  return compose(P)
}
function spireGeo(base: THREE.Color, seed: number, glow: THREE.Color) {
  const P: Mat4Part[] = [{ g: cyl(3.4, 4.4, 3, 14), c: shade(base, -0.06), p: [0, 1.5, 0] }, { g: cyl(2.3, 3.2, 12, 14), c: base, p: [0, 9, 0] }]
  for (const y of [5, 10.5, 16]) P.push({ g: cyl(3.1 - (y - 5) * 0.06, 3.1 - (y - 5) * 0.06, 0.7, 14), c: shade(base, 0.04), p: [0, y, 0] })
  P.push({ g: cyl(1.4, 2.3, 10, 12), c: shade(base, 0.02), p: [0.3, 20, 0], r: [0, 0, 0.05] }, { g: lump(seed, 2, 0.55, 0.7), c: shade(base, 0.04), p: [0.8, 25.4, 0], s: [1.5, 1.8, 1.5] })
  for (let i = 0; i < 5; i++) { const a = i * 1.26 + seed; P.push({ g: box(0.7, 1.6, 0.3), c: glow, p: [Math.cos(a) * 2.7, 6 + (i % 3) * 3.4, Math.sin(a) * 2.7], r: [0, -a, 0] }) }
  return compose(P)
}
function obeliskGeo(base: THREE.Color, seed: number) {
  const tip = new THREE.ConeGeometry(1.5, 3.4, 4); tip.rotateY(Math.PI / 4)
  const shaft = new THREE.CylinderGeometry(1.7, 2.6, 22, 4, 1); shaft.rotateY(Math.PI / 4)
  return compose([{ g: box(6.4, 1.4, 6.4), c: shade(base, -0.06), p: [0, 0.7, 0] }, { g: shaft, c: base, p: [0, 12.4, 0], r: [0, 0, seed % 3 === 0 ? 0.08 : 0] }, { g: tip, c: shade(base, 0.05), p: [0, 25.9, 0] }, { g: lump(seed, 1, 0.5, 0.6), c: shade(base, -0.04), p: [3.6, 0.9, 2], s: [1.6, 1, 1.3] }])
}

function Spots({ geo, spots, mat }: { geo: THREE.BufferGeometry; spots: Spot[]; mat: THREE.Material }) {
  const ref = useRef<THREE.InstancedMesh>(null)
  useLayoutEffect(() => {
    const m = ref.current; if (!m) return; const o = new THREE.Object3D(), c = new THREE.Color()
    spots.forEach((s, i) => { o.position.set(s.x, s.y - 0.5 * s.s, s.z); o.rotation.set(0, s.a, (s.k - 0.5) * 0.06); o.scale.setScalar(s.s); o.updateMatrix(); m.setMatrixAt(i, o.matrix); c.setScalar(0.82 + s.k * 0.3); m.setColorAt(i, c) })
    m.count = spots.length; m.instanceMatrix.needsUpdate = true; if (m.instanceColor) m.instanceColor.needsUpdate = true
  }, [spots])
  return <instancedMesh ref={ref} args={[geo, mat, Math.max(1, spots.length)]} frustumCulled={false} castShadow receiveShadow />
}

export interface AtmosCfg { sat: number; con: number; stone: string; glow: string; mist: string; mistK: number; ruins: number; kinds: ('pillar' | 'arch' | 'wall' | 'spire' | 'obelisk')[]; rough?: number; metal?: number }
export const ATMOS: Record<WorldId, AtmosCfg> = {
  frozen: { sat: -0.12, con: 0.14, stone: '#8da2bd', glow: '#7fd8ff', mist: '#cfe6ff', mistK: 0.34, ruins: 26, kinds: ['pillar', 'arch', 'wall', 'spire'] },
  lava: { sat: 0.02, con: 0.16, stone: '#3a2a26', glow: '#ff7a2a', mist: '#ff7a3a', mistK: 0.2, ruins: 30, kinds: ['spire', 'pillar', 'wall', 'obelisk'] },
  poison: { sat: -0.12, con: 0.14, stone: '#4a5646', glow: '#b6ff5a', mist: '#a8e060', mistK: 0.3, ruins: 26, kinds: ['pillar', 'wall', 'arch', 'spire'] },
  magic: { sat: 0.04, con: 0.12, stone: '#6b5aa6', glow: '#d8b4fe', mist: '#b48cff', mistK: 0.26, ruins: 26, kinds: ['obelisk', 'arch', 'spire', 'pillar'] },
  desert: { sat: -0.3, con: 0.16, stone: '#b38a5a', glow: '#ffd28a', mist: '#f0c58a', mistK: 0.26, ruins: 34, kinds: ['pillar', 'obelisk', 'arch', 'wall'] },
  forest: { sat: -0.16, con: 0.14, stone: '#6a7662', glow: '#bff58a', mist: '#d4ecc0', mistK: 0.34, ruins: 28, kinds: ['arch', 'wall', 'pillar', 'spire'] },
  sea: { sat: -0.02, con: 0.12, stone: '#4d7f8e', glow: '#8ff0ff', mist: '#6fd0ee', mistK: 0.2, ruins: 24, kinds: ['pillar', 'arch', 'spire', 'wall'] },
}

export function Atmosphere({ world, hf, flatY, reduce, hq, tier }: { world: WorldId; hf: HeightField; flatY: number; reduce: boolean; hq: boolean; tier: 'low' | 'mid' | 'high' }) {
  const cfg = ATMOS[world]
  const seedN = world.length * 13
  const base = useMemo(() => new THREE.Color(cfg.stone), [cfg])
  const geos = useMemo(() => ({ pillar: pillarGeo(base, seedN + 1), arch: archGeo(base, seedN + 2), wall: wallGeo(base, seedN + 3), spire: spireGeo(base, seedN + 4, new THREE.Color(cfg.glow).multiplyScalar(3)), obelisk: obeliskGeo(base, seedN + 5) }), [base, cfg, seedN])
  useEffect(() => () => Object.values(geos).forEach((g) => g.dispose()), [geos])
  const mat = useMemo(() => new THREE.MeshStandardMaterial({ vertexColors: true, roughness: cfg.rough ?? 0.92, metalness: cfg.metal ?? 0.02 }), [cfg])
  useEffect(() => () => mat.dispose(), [mat])
  const spots = useMemo(() => {
    const n = Math.round(cfg.ruins * (hq ? 1.4 : tier === 'low' ? 0.5 : 1)), out: Partial<Record<string, Spot[]>> = {}
    cfg.kinds.forEach((k, i) => { out[k] = scatter(hf, 900 + seedN + i * 7, Math.max(2, Math.round(n * [0.34, 0.26, 0.22, 0.18][i])), 78 + i * 12, 300, (x, z, y, sl) => sl < 0.5 && y > (hf.liquid ?? -999) + 0.4, 0.9, 1.9) })
    return out
  }, [hf, cfg, hq, tier, seedN])
  const mists: [number, number, number][] = tier === 'low' ? [] : tier === 'mid' ? [[flatY + 1.6, 0.55, 1]] : [[flatY + 0.9, 0.7, 1], [flatY + 3.4, 0.5, 2], [flatY + 7.5, 0.34, 3]]
  return (
    <>
      {cfg.kinds.map((k) => spots[k] && <Spots key={k} geo={geos[k]} spots={spots[k]!} mat={mat} />)}
      {mists.map(([y, k, s]) => <Mist key={s} y={y} color={cfg.mist} opacity={cfg.mistK * 1.2 * k} reduce={reduce} seed={s + seedN} speed={0.7 + s * 0.35} />)}
    </>
  )
}
