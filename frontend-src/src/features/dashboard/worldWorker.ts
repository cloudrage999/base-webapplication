/// <reference lib="webworker" />
import type * as THREE from 'three'
import { buildFar, buildTerrain, heightField, type FarSpec, type TerrainSpec } from './worldGen'

// Builds the big terrain meshes (hundreds of thousands of noise samples) OFF the main thread, so the page never freezes while a world is being made.
export interface PackedGeo { attrs: { name: string; array: Float32Array; size: number }[]; index: Uint32Array | Uint16Array | null }
const pack = (g: THREE.BufferGeometry): PackedGeo => ({
  attrs: Object.entries(g.attributes).map(([name, a]) => ({ name, array: (a as THREE.BufferAttribute).array as Float32Array, size: (a as THREE.BufferAttribute).itemSize })),
  index: g.index ? (g.index.array as Uint32Array | Uint16Array) : null,
})
self.onmessage = (e: MessageEvent<{ id: number; spec: TerrainSpec; far: FarSpec | null }>) => {
  const { id, spec, far } = e.data
  try {
    const hf = heightField(spec), t = pack(buildTerrain(spec, hf)), f = far ? pack(buildFar(far, hf)) : null
    const tr: ArrayBuffer[] = [...t.attrs.map((a) => a.array.buffer as ArrayBuffer), ...(t.index ? [t.index.buffer as ArrayBuffer] : []), ...(f ? [...f.attrs.map((a) => a.array.buffer as ArrayBuffer), ...(f.index ? [f.index.buffer as ArrayBuffer] : [])] : [])]
    ;(self as unknown as Worker).postMessage({ id, terrain: t, far: f }, tr)
  } catch (err) { (self as unknown as Worker).postMessage({ id, error: String(err) }) }
}
