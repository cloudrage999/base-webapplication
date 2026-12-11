import * as THREE from 'three'
import { buildFar, buildTerrain, heightField, type FarSpec, type TerrainSpec } from './worldGen'
import type { PackedGeo } from './worldWorker'

// Asks a Web Worker to build a world's terrain, remembers the last few results (switching back is instant) and falls back to building on the main
// thread (in an idle moment) where workers are unavailable.
export interface Built { terrain: PackedGeo; far: PackedGeo | null }
const cache = new Map<string, Promise<Built>>()
let worker: Worker | null | undefined, seq = 0
const waiting = new Map<number, { ok: (b: Built) => void; bad: (e: unknown) => void }>()

const getWorker = () => {
  if (worker !== undefined) return worker
  try {
    worker = new Worker(new URL('./worldWorker.ts', import.meta.url), { type: 'module' })
    worker.onmessage = (e: MessageEvent<{ id: number; terrain?: PackedGeo; far?: PackedGeo | null; error?: string }>) => {
      const w = waiting.get(e.data.id); if (!w) return; waiting.delete(e.data.id)
      if (e.data.terrain) w.ok({ terrain: e.data.terrain, far: e.data.far ?? null }); else w.bad(e.data.error)
    }
    worker.onerror = () => { worker = null; waiting.forEach((w) => w.bad('worker')); waiting.clear() }
  } catch { worker = null }
  return worker
}
const packSync = (g: THREE.BufferGeometry): PackedGeo => ({
  attrs: Object.entries(g.attributes).map(([name, a]) => ({ name, array: (a as THREE.BufferAttribute).array as Float32Array, size: (a as THREE.BufferAttribute).itemSize })),
  index: g.index ? (g.index.array as Uint32Array | Uint16Array) : null,
})
const onMain = (spec: TerrainSpec, far: FarSpec | null): Promise<Built> => new Promise((ok) => {
  const run = () => { const hf = heightField(spec); ok({ terrain: packSync(buildTerrain(spec, hf)), far: far ? packSync(buildFar(far, hf)) : null }) }
  const ric = (window as unknown as { requestIdleCallback?: (f: () => void) => void }).requestIdleCallback
  if (ric) ric(run); else setTimeout(run, 30)
})

export function buildWorld(key: string, spec: TerrainSpec, far: FarSpec | null): Promise<Built> {
  const hit = cache.get(key); if (hit) { cache.delete(key); cache.set(key, hit); return hit }
  const w = getWorker()
  const p = w ? new Promise<Built>((ok, bad) => { const id = ++seq; waiting.set(id, { ok, bad }); w.postMessage({ id, spec, far }) }).catch(() => onMain(spec, far)) : onMain(spec, far)
  cache.set(key, p); p.catch(() => cache.delete(key))
  while (cache.size > 3) cache.delete(cache.keys().next().value as string)
  return p
}

/** A fresh BufferGeometry over the (shared, never-mutated) typed arrays: disposing it does not destroy the cached data. */
export function toGeometry(p: PackedGeo): THREE.BufferGeometry {
  const g = new THREE.BufferGeometry()
  for (const a of p.attrs) g.setAttribute(a.name, new THREE.BufferAttribute(a.array, a.size))
  if (p.index) g.setIndex(new THREE.BufferAttribute(p.index, 1))
  g.computeBoundingSphere(); return g
}
