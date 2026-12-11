import * as THREE from 'three'
import { mergeGeometries, toCreasedNormals } from 'three/examples/jsm/utils/BufferGeometryUtils.js'

// Procedural world generation for the hub worlds: noise, terrain (height + colour + glow), tileable detail textures, prop geometry and scattering.
// Everything is deterministic from a seed, so a world looks the same on every visit.

export type WorldId = 'frozen' | 'lava' | 'poison' | 'magic' | 'desert' | 'forest' | 'sea'

export const hash2 = (x: number, y: number, s = 0) => { let h = Math.imul(x | 0, 374761393) + Math.imul(y | 0, 668265263) + Math.imul(s | 0, 144665); h = Math.imul(h ^ (h >>> 13), 1274126177); return ((h ^ (h >>> 16)) >>> 0) / 4294967296 }
const sm = (t: number) => t * t * (3 - 2 * t)
export const smooth = (a: number, b: number, x: number) => { const t = Math.min(1, Math.max(0, (x - a) / (b - a))); return t * t * (3 - 2 * t) }
export const mix = (a: number, b: number, t: number) => a + (b - a) * t
export function vnoise(x: number, y: number, s = 0) {
  const xi = Math.floor(x), yi = Math.floor(y), xf = x - xi, yf = y - yi, u = sm(xf), v = sm(yf)
  const a = hash2(xi, yi, s), b = hash2(xi + 1, yi, s), c = hash2(xi, yi + 1, s), d = hash2(xi + 1, yi + 1, s)
  return a + (b - a) * u + (c - a) * v + (a - b - c + d) * u * v
}
export function fbm(x: number, y: number, s = 0, o = 5) { let v = 0, a = 0.5, f = 1, n = 0; for (let i = 0; i < o; i++) { v += a * vnoise(x * f, y * f, s + i * 17); n += a; f *= 2.03; a *= 0.5 } return v / n }
export const ridged = (x: number, y: number, s = 0, o = 4) => { let v = 0, a = 0.5, f = 1, n = 0; for (let i = 0; i < o; i++) { const r = 1 - Math.abs(2 * vnoise(x * f, y * f, s + i * 31) - 1); v += a * r * r; n += a; f *= 2.1; a *= 0.5 } return v / n }
export function rng(seed: number) { let t = seed >>> 0; return () => { t += 0x6d2b79f5; let r = Math.imul(t ^ (t >>> 15), 1 | t); r ^= r + Math.imul(r ^ (r >>> 7), 61 | r); return ((r ^ (r >>> 14)) >>> 0) / 4294967296 } }

// ------------------------------------------------------------------------------------------------ terrain
export interface TerrainSpec {
  id: WorldId; size: number; seg: number; seed: number
  flatY: number; flatR: number; rise: number; amp: number
  liqY?: number                                  // level of lava / water / toxic liquid: channels and ponds are carved to just below it
  stops: [number, string][]                       // height → colour
  rock: string; slope: number                     // colour of steep faces and the normal.y below which it applies
  tint?: number                                   // random per-vertex brightness variation (0..1)
}
export interface Mesa { x: number; z: number; r: number; h: number }
export const MESAS: Mesa[] = [{ x: -150, z: -170, r: 52, h: 62 }, { x: 175, z: -130, r: 44, h: 48 }, { x: 40, z: -300, r: 70, h: 80 }, { x: -260, z: 40, r: 40, h: 40 }, { x: 250, z: 90, r: 36, h: 34 }]
export const VOLCANOES: Mesa[] = [{ x: -130, z: -190, r: 95, h: 110 }, { x: 160, z: -150, r: 80, h: 85 }, { x: 20, z: -310, r: 120, h: 135 }, { x: 280, z: 40, r: 60, h: 55 }]
export const CLIFFS: Mesa[] = [{ x: -105, z: -165, r: 48, h: 46 }, { x: 125, z: -190, r: 52, h: 58 }]

export interface HeightField { h: (x: number, z: number) => number; glow: (x: number, z: number, h: number) => number; liquid: number | null }

export function heightField(sp: TerrainSpec): HeightField {
  const { id, flatY, flatR, rise, amp, seed } = sp
  const liq = sp.liqY ?? null
  const base = (x: number, z: number) => {
    const r = Math.hypot(x, z), t = smooth(flatR, flatR + rise, r)
    const flat = flatY + (fbm(x / 22, z / 22, seed) - 0.5) * 0.9 * (1 - t)
    let h = 0
    switch (id) {
      case 'frozen': {
        h = amp * (0.28 * fbm(x / 95, z / 95, seed) + 0.72 * Math.pow(ridged(x / 150, z / 150, seed + 3), 1.4)) + 6 * fbm(x / 28, z / 28, seed + 9) * (0.5 + t)
        h = flatY + t * h
        if (liq !== null) { const lk = smooth(0.58, 0.46, fbm(x / 120 + 5, z / 120 - 3, seed + 21)) * smooth(flatR + 18, flatR + 60, r); h = mix(h, liq - 1.2, lk) }   // frozen lakes
        break
      }
      case 'lava': {
        h = amp * (0.3 * fbm(x / 70, z / 70, seed) + 0.5 * ridged(x / 110, z / 110, seed + 2)) + 4 * fbm(x / 20, z / 20, seed + 5)
        h = flatY + t * h
        for (const v of VOLCANOES) {
          const d = Math.hypot(x - v.x, z - v.z), k = Math.max(0, 1 - d / v.r)
          h += v.h * Math.pow(k, 1.55) * (0.88 + 0.2 * fbm(x / 18, z / 18, seed + 7)) - (d < v.r * 0.13 ? v.h * 0.13 * (1 - d / (v.r * 0.13)) : 0)
        }
        if (liq !== null) {
          const w = Math.abs(fbm(x / 130 + 2.0 * (fbm(x / 60, z / 60, seed + 4) - 0.5), z / 130, seed + 12) - 0.5)
          const ch = (1 - smooth(0.008, 0.052, w)) * smooth(flatR + 14, flatR + 55, r)
          h = mix(h, liq - 2.5, Math.pow(ch, 0.7))
          const rz = -84 + 16 * Math.sin(x / 45), dd = Math.abs(z - rz), c2 = (1 - smooth(6, 17, dd)) * smooth(52, 72, r)      // a river that always crosses behind the hub
          h = mix(h, liq - 2.5, c2)
        }
        break
      }
      case 'poison': {
        h = amp * (0.3 * fbm(x / 80, z / 80, seed) + 0.45 * Math.pow(ridged(x / 100, z / 100, seed + 1), 2)) + 3 * fbm(x / 16, z / 16, seed + 6)
        h = flatY + t * h
        if (liq !== null) { const p = smooth(0.52, 0.4, fbm(x / 70 + 8, z / 70 + 2, seed + 11)) * smooth(flatR + 10, flatR + 40, r); h = mix(h, liq - 1.8, p) }
        break
      }
      case 'magic': {
        const rr = Math.hypot(x, z)
        h = flatY + 4 * fbm(x / 30, z / 30, seed) * smooth(30, 70, rr) + 9 * Math.pow(ridged(x / 45, z / 45, seed + 2), 2) * smooth(48, 76, rr)
        const e = smooth(flatR + rise, flatR + rise + 18, rr + (fbm(x / 14, z / 14, seed + 3) - 0.5) * 22)
        return mix(h, flatY - 260, Math.pow(e, 0.55))
      }
      case 'desert': {
        const a = 0.55, u = (x * Math.cos(a) + z * Math.sin(a)) / 46 + 3 * fbm(x / 140, z / 140, seed), du = Math.pow(Math.abs(Math.sin(u)), 0.65)
        const u2 = (x * Math.cos(-0.9) + z * Math.sin(-0.9)) / 21 + 2 * fbm(x / 60, z / 60, seed + 4)
        h = flatY + t * (amp * (0.5 * du + 0.35 * fbm(x / 120, z / 120, seed + 2)) + 1.6 * Math.pow(Math.abs(Math.sin(u2)), 0.9) + 0.3 * fbm(x / 3, z / 3, seed))
        for (const m of MESAS) {
          const d = Math.hypot(x - m.x, z - m.z) + (fbm(x / 20, z / 20, seed + 9) - 0.5) * 9, k = 1 - smooth(m.r * 0.78, m.r, d)
          if (k > 0) h = Math.max(h, mix(h, flatY + m.h + (fbm(x / 8, z / 8, seed + 3) - 0.5) * 1.6, Math.pow(k, 0.45)))
        }
        break
      }
      case 'forest': {
        h = amp * (0.5 * fbm(x / 90, z / 90, seed) + 0.5 * Math.pow(ridged(x / 130, z / 130, seed + 1), 1.8)) + 3.5 * fbm(x / 22, z / 22, seed + 4)
        h = flatY + t * h
        for (const c of CLIFFS) {
          const d = Math.hypot(x - c.x, z - c.z) + (fbm(x / 14, z / 14, seed + 9) - 0.5) * 8, k = 1 - smooth(c.r * 0.8, c.r, d)
          if (k > 0) h = Math.max(h, mix(h, flatY + c.h + (fbm(x / 9, z / 9, seed + 3) - 0.5) * 2.4, Math.pow(k, 0.5)))
        }
        if (liq !== null) {
          const w = Math.abs(fbm(x / 150 + 1.6 * (fbm(x / 70, z / 70, seed + 4) - 0.5), z / 150, seed + 12) - 0.5)
          h = mix(h, liq - 2.2, (1 - smooth(0.012, 0.075, w)) * smooth(flatR + 8, flatR + 36, r))
          const rz = -88 + 14 * Math.sin(x / 50 + 1), dd = Math.abs(z - rz); h = mix(h, liq - 2.2, (1 - smooth(7, 20, dd)) * smooth(52, 72, r))
        }
        break
      }
      case 'sea': {
        h = flatY + t * (amp * (0.55 * Math.pow(ridged(x / 80, z / 80, seed), 1.5) + 0.3 * fbm(x / 60, z / 60, seed + 2)) + 2.2 * Math.abs(Math.sin(x / 9 + 3 * fbm(x / 40, z / 40, seed)))) + 0.7 * fbm(x / 6, z / 6, seed + 5)
        break
      }
    }
    return h + (flat - flatY) * (1 - t)
  }
  const glow = (x: number, z: number, h: number) => {
    if (id !== 'lava') return 0
    let g = 0
    for (const v of VOLCANOES) { const d = Math.hypot(x - v.x, z - v.z); if (d < v.r * 0.14) g = Math.max(g, 1 - smooth(v.r * 0.07, v.r * 0.14, d)); if (d < v.r && d > v.r * 0.14) { const fis = ridged(x / 9, z / 9, 5, 3); g = Math.max(g, smooth(0.9, 0.97, fis) * 0.9 * smooth(v.r * 0.75, v.r * 0.15, d)) } }
    if (liq !== null && h < liq + 1.2) g = Math.max(g, 0.55 * smooth(liq + 1.2, liq - 0.5, h))        // glowing banks of the lava rivers
    const r = Math.hypot(x, z); const cr = ridged(x / 12, z / 12, 3, 3)
    if (r > flatR + 20) g = Math.max(g, smooth(0.93, 0.985, cr) * 0.55 * smooth(0, 1, 1 - h / 70))      // fissures in the basalt
    return g
  }
  return { h: base, glow, liquid: liq }
}

export function buildTerrain(sp: TerrainSpec, hf: HeightField) {
  const g = new THREE.PlaneGeometry(sp.size, sp.size, sp.seg, sp.seg); g.rotateX(-Math.PI / 2)
  const p = g.attributes.position as THREE.BufferAttribute, n = p.count
  for (let i = 0; i < n; i++) p.setY(i, hf.h(p.getX(i), p.getZ(i)))
  g.computeVertexNormals()
  const nor = g.attributes.normal as THREE.BufferAttribute, col = new Float32Array(n * 3), glow = new Float32Array(n), c0 = new THREE.Color(), c1 = new THREE.Color(), cr = new THREE.Color(sp.rock)
  const stops = sp.stops.map(([h, c]) => [h, new THREE.Color(c)] as [number, THREE.Color])
  for (let i = 0; i < n; i++) {
    const x = p.getX(i), y = p.getY(i), z = p.getZ(i)
    let k = 0; while (k < stops.length - 1 && y > stops[k + 1][0]) k++
    const a = stops[k], b = stops[Math.min(k + 1, stops.length - 1)], t = a === b ? 0 : smooth(a[0], b[0], y)
    c0.copy(a[1]).lerp(b[1], t)
    const sl = nor.getY(i)
    const m = smooth(sp.slope + 0.1, sp.slope - 0.08, sl)
    c1.copy(cr).multiplyScalar(0.8 + 0.5 * fbm(x / 7, z / 7, 2))
    c0.lerp(c1, m)
    const v = 1 + ((sp.tint ?? 0.25) * (fbm(x / 11, z / 11, 4) - 0.5) * 2) + (hash2(Math.round(x), Math.round(z), 8) - 0.5) * 0.06
    col[i * 3] = c0.r * v; col[i * 3 + 1] = c0.g * v; col[i * 3 + 2] = c0.b * v
    glow[i] = hf.glow(x, z, y)
  }
  g.setAttribute('color', new THREE.BufferAttribute(col, 3)); g.setAttribute('glow', new THREE.BufferAttribute(glow, 1))
  return g
}

// ------------------------------------------------------------------------------------------------ textures
/** Tileable fractal-noise normal map (the fine grain of snow, sand, rock, soil). */
export function detailNormal(seed: number, strength = 2.2, size = 256, freq = 5) {
  const c = document.createElement('canvas'); c.width = c.height = size
  const h = new Float32Array(size * size)
  const tile = (x: number, y: number, f: number, s: number) => { // periodic value noise so the texture tiles
    const P = f, xi = Math.floor(x * P), yi = Math.floor(y * P), xf = x * P - xi, yf = y * P - yi, u = sm(xf), v = sm(yf)
    const m = (a: number) => ((a % P) + P) % P
    const a = hash2(m(xi), m(yi), s), b = hash2(m(xi + 1), m(yi), s), cc = hash2(m(xi), m(yi + 1), s), d = hash2(m(xi + 1), m(yi + 1), s)
    return a + (b - a) * u + (cc - a) * v + (a - b - cc + d) * u * v
  }
  for (let y = 0; y < size; y++) for (let x = 0; x < size; x++) { let v = 0, a = 0.5, f = freq; for (let o = 0; o < 5; o++) { v += a * tile(x / size, y / size, f, seed + o); f *= 2; a *= 0.5 } h[y * size + x] = v }
  const ctx = c.getContext('2d')!, im = ctx.createImageData(size, size)
  for (let y = 0; y < size; y++) for (let x = 0; x < size; x++) {
    const l = h[y * size + ((x - 1 + size) % size)], r = h[y * size + ((x + 1) % size)], u = h[((y - 1 + size) % size) * size + x], d = h[((y + 1) % size) * size + x]
    let nx = (l - r) * strength, ny = (u - d) * strength; const nz = 1, len = Math.hypot(nx, ny, nz); nx /= len; ny /= len
    const i = (y * size + x) * 4; im.data[i] = (nx * 0.5 + 0.5) * 255; im.data[i + 1] = (ny * 0.5 + 0.5) * 255; im.data[i + 2] = (nz / len * 0.5 + 0.5) * 255; im.data[i + 3] = 255
  }
  ctx.putImageData(im, 0, 0)
  const t = new THREE.CanvasTexture(c); t.wrapS = t.wrapT = THREE.RepeatWrapping; t.anisotropy = 8; t.needsUpdate = true; return t
}

// ------------------------------------------------------------------------------------------------ props
export type Mat4Part = { g: THREE.BufferGeometry; c: string | THREE.Color; p?: [number, number, number]; r?: [number, number, number]; s?: [number, number, number] | number }
/** Merges coloured parts into one geometry with vertex colours (so a whole tree is one draw call, and thousands of them are one instanced mesh). */
export function compose(parts: Mat4Part[]) {
  const out: THREE.BufferGeometry[] = []
  for (const q of parts) {
    let g = q.g.index ? q.g.toNonIndexed() : q.g.clone()
    g.deleteAttribute('uv')
    const m = new THREE.Matrix4(), sc = typeof q.s === 'number' ? [q.s, q.s, q.s] : q.s ?? [1, 1, 1]
    m.compose(new THREE.Vector3(...(q.p ?? [0, 0, 0])), new THREE.Quaternion().setFromEuler(new THREE.Euler(...(q.r ?? [0, 0, 0]))), new THREE.Vector3(...sc))
    g.applyMatrix4(m)
    const n = g.attributes.position.count, c = new THREE.Color(q.c), arr = new Float32Array(n * 3)
    for (let i = 0; i < n; i++) { arr[i * 3] = c.r; arr[i * 3 + 1] = c.g; arr[i * 3 + 2] = c.b }
    g.setAttribute('color', new THREE.BufferAttribute(arr, 3)); out.push(g)
  }
  const merged = mergeGeometries(out, false)!
  return toCreasedNormals(merged, 0.75)            // round shapes (rocks, canopies, coral) shade smoothly, hard edges (crystals, roofs, trunks) stay crisp
}
/** A lumpy rock / blob / asteroid: icosahedron with fractal displacement. */
export function lump(seed: number, detail = 3, rough = 0.35, squash = 1) {
  const g = new THREE.IcosahedronGeometry(1, detail), p = g.attributes.position as THREE.BufferAttribute, v = new THREE.Vector3()
  for (let i = 0; i < p.count; i++) { v.fromBufferAttribute(p, i).normalize(); const k = 1 + (fbm(v.x * 2.2 + 7, v.y * 2.2 + v.z * 1.7 + 3, seed) - 0.5) * 2 * rough + (hash2(Math.round(v.x * 40), Math.round(v.z * 40), seed) - 0.5) * 0.04; p.setXYZ(i, v.x * k, v.y * k * squash, v.z * k) }
  g.deleteAttribute('uv'); const ng = mergeGeometries([g.toNonIndexed()], false)!; ng.computeVertexNormals(); return ng
}

export interface Spot { x: number; y: number; z: number; s: number; a: number; k: number }
/** Places things on the terrain: random positions in a ring, kept only where the filter accepts (height, slope, distance from liquid ...). */
export function scatter(hf: HeightField, seed: number, count: number, rMin: number, rMax: number, ok: (x: number, z: number, y: number, slope: number) => boolean = () => true, sMin = 0.7, sMax = 1.3, tries = 12): Spot[] {
  const r = rng(seed), out: Spot[] = []
  let guard = 0
  while (out.length < count && guard++ < count * tries) {
    const a = r() * Math.PI * 2, d = Math.sqrt(mix(rMin * rMin, rMax * rMax, r())), x = Math.cos(a) * d, z = Math.sin(a) * d, y = hf.h(x, z)
    const e = 1.5, sl = Math.hypot(hf.h(x + e, z) - hf.h(x - e, z), hf.h(x, z + e) - hf.h(x, z - e)) / (2 * e)
    if (!ok(x, z, y, sl)) continue
    out.push({ x, y, z, s: mix(sMin, sMax, r()), a: r() * Math.PI * 2, k: r() })
  }
  return out
}

// ------------------------------------------------------------------------------------------------ far mountains
export interface FarSpec { amp: number; seed: number; inner: number; outer: number; stops: [number, string][]; rock: string; slope: number; sharp?: number; step?: number; glow?: boolean; cones?: { a: number; r: number; h: number; w: number; crater?: boolean }[] }
/** A ring of huge mountains / volcanoes / mesas around the playable area (polar grid, fades into the real terrain at its inner edge). */
export function buildFar(f: FarSpec, hf: HeightField) {
  const RS = 84, AS = 440, pos = new Float32Array((RS + 1) * AS * 3), col = new Float32Array((RS + 1) * AS * 3), glow = new Float32Array((RS + 1) * AS), idx: number[] = []
  const stops = f.stops.map(([h, c]) => [h, new THREE.Color(c)] as [number, THREE.Color]), rock = new THREE.Color(f.rock), c0 = new THREE.Color(), c1 = new THREE.Color()
  const hAt = (x: number, z: number, r: number) => {
    const t = smooth(f.inner, f.inner + 170, r)
    let h = f.amp * (0.62 * Math.pow(ridged(x / 330, z / 330, f.seed, 5), f.sharp ?? 1.35) + 0.22 * fbm(x / 150, z / 150, f.seed + 4) + 0.16 * ridged(x / 90, z / 90, f.seed + 9, 3)) * t
    for (const c of f.cones ?? []) {
      const cx = Math.cos(c.a) * c.r, cz = Math.sin(c.a) * c.r, d = Math.hypot(x - cx, z - cz), k = Math.max(0, 1 - d / c.w)
      h += c.h * Math.pow(k, 1.45) * (0.9 + 0.2 * fbm(x / 40, z / 40, f.seed + 7)) - (c.crater && d < c.w * 0.1 ? c.h * 0.1 * (1 - d / (c.w * 0.1)) : 0)
    }
    if (f.step) h = Math.round(h / f.step) * f.step * 0.35 + h * 0.65
    return mix(hf.h(x, z), h - 6, smooth(f.inner - 10, f.inner + 90, r))
  }
  for (let i = 0; i <= RS; i++) {
    const u = i / RS, r = f.inner + (f.outer - f.inner) * Math.pow(u, 1.6)
    for (let j = 0; j < AS; j++) {
      const a = (j / AS) * Math.PI * 2, x = Math.cos(a) * r, z = Math.sin(a) * r, y = hAt(x, z, r), k = i * AS + j
      pos[k * 3] = x; pos[k * 3 + 1] = y; pos[k * 3 + 2] = z
      let m = 0; while (m < stops.length - 1 && y > stops[m + 1][0]) m++
      const A = stops[m], B = stops[Math.min(m + 1, stops.length - 1)]
      c0.copy(A[1]).lerp(B[1], A === B ? 0 : smooth(A[0], B[0], y))
      const gx = hAt(x + 6, z, r) - hAt(x - 6, z, r), gz = hAt(x, z + 6, r) - hAt(x, z - 6, r), sl = 1 / Math.hypot(1, gx / 12, gz / 12)   // surface normal y
      c1.copy(rock).multiplyScalar(0.75 + 0.5 * fbm(x / 30, z / 30, 3))
      c0.lerp(c1, smooth(f.slope + 0.12, f.slope - 0.1, sl))
      const v = 0.85 + 0.3 * fbm(x / 60, z / 60, 6); col[k * 3] = c0.r * v; col[k * 3 + 1] = c0.g * v; col[k * 3 + 2] = c0.b * v
      if (f.glow) { const st = ridged(x / 38, z / 38, 5, 3); glow[k] = Math.max(smooth(0.9, 0.97, st) * smooth(0.18 * f.amp, 0.5 * f.amp, y) * 0.9, (f.cones ?? []).some((c) => c.crater && Math.hypot(x - Math.cos(c.a) * c.r, z - Math.sin(c.a) * c.r) < c.w * 0.07) ? 1 : 0) }
    }
  }
  for (let i = 0; i < RS; i++) for (let j = 0; j < AS; j++) { const a = i * AS + j, b = i * AS + ((j + 1) % AS), c = (i + 1) * AS + j, d = (i + 1) * AS + ((j + 1) % AS); idx.push(a, c, b, b, c, d) }
  const g = new THREE.BufferGeometry(); g.setAttribute('position', new THREE.BufferAttribute(pos, 3)); g.setAttribute('color', new THREE.BufferAttribute(col, 3)); g.setAttribute('glow', new THREE.BufferAttribute(glow, 1)); g.setIndex(idx); g.computeVertexNormals(); return g
}
