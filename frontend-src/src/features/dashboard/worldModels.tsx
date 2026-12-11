import { useEffect, useState, type ReactNode } from 'react'
import * as THREE from 'three'
import type { WorldId } from './worldGen'

// Artist-made models. The scenes are procedural by default, but any piece can be replaced by a hand-modelled .glb dropped into public/worlds/models/
// and listed in manifest.json (see README.md there). Nothing is downloaded and nothing changes while the manifest is empty. No CDN is used
// (Draco is not supported on an offline server): export plain glTF binary, optionally with meshopt compression.

export type Role = 'sender' | 'hub' | 'receiver' | 'environment'
interface Entry { url: string; scale?: number; y?: number; rot?: number }
type Manifest = Partial<Record<WorldId, Partial<Record<Role, string | Entry>>>>

const BASE = `${import.meta.env.BASE_URL}worlds/models/`
let mp: Promise<Manifest> | null = null
const manifest = () => (mp ??= fetch(`${BASE}manifest.json`, { cache: 'no-cache' }).then((r) => (r.ok ? (r.json() as Promise<Manifest>) : ({} as Manifest))).catch(() => ({} as Manifest)))
const files = new Map<string, Promise<THREE.Object3D>>()
const loadGlb = (url: string) => {
  let p = files.get(url)
  if (!p) {
    p = Promise.all([import('three/examples/jsm/loaders/GLTFLoader.js'), import('three/examples/jsm/libs/meshopt_decoder.module.js')])
      .then(([{ GLTFLoader }, { MeshoptDecoder }]) => { const l = new GLTFLoader(); l.setMeshoptDecoder(MeshoptDecoder); return l.loadAsync(url) })
      .then((g) => g.scene)
    p.catch(() => files.delete(url)); files.set(url, p)
  }
  return p
}

/** The model for a role of a world, or null (none listed, not loaded yet, or failed to load: the procedural piece is used). */
export function useModel(world: WorldId, role: Role): THREE.Object3D | null {
  const [obj, setObj] = useState<THREE.Object3D | null>(null)
  useEffect(() => {
    let on = true
    void manifest().then((m) => {
      const e = m[world]?.[role]; if (!e) return null
      const ent: Entry = typeof e === 'string' ? { url: e } : e
      return loadGlb(BASE + ent.url).then((src) => {
        if (!on) return
        const root = src.clone(true), box = new THREE.Box3().setFromObject(root), size = box.getSize(new THREE.Vector3()), mid = box.getCenter(new THREE.Vector3())
        const wrap = new THREE.Group(), k = ent.scale ?? 1
        if (role === 'environment') { wrap.add(root); wrap.scale.setScalar(k); wrap.position.y = ent.y ?? 0 }
        else {                                   // stations: widest horizontal radius = 1 unit (the scene scales it), authored height kept, centred sideways
          const r = Math.max(size.x, size.z) / 2 || 1
          root.position.set(-mid.x, 0, -mid.z); wrap.add(root); wrap.scale.setScalar(k / r); wrap.position.y = ent.y ?? 0
        }
        if (ent.rot) wrap.rotation.y = ent.rot
        wrap.traverse((o) => { const m2 = o as THREE.Mesh; if (m2.isMesh) { m2.castShadow = true; m2.receiveShadow = true } })
        setObj(wrap)
      })
    }).catch(() => undefined)
    return () => { on = false; setObj(null) }
  }, [world, role])
  return obj
}

/** Draws the model of a station if the manifest lists one, otherwise the procedural children. */
export function StationOrModel({ world, role, scale, children }: { world: WorldId; role: 'sender' | 'hub' | 'receiver'; scale: number; children: ReactNode }) {
  const m = useModel(world, role)
  return m ? <group scale={scale}><primitive object={m} /></group> : <>{children}</>
}
