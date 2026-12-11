import { createContext, useContext } from 'react'

// Graphics quality. The 3D scenes are drawn by the browser on the GPU of the computer that opens the app (the server needs no GPU), so what the scene
// may spend is decided PER COMPUTER: a machine with only software rendering (no GPU, e.g. a Linux box or a remote desktop) gets the flat 2D picture,
// integrated graphics get the balanced scene, a real graphics card gets the richest one. The person can override it in Personalise.

export type Quality = 'auto' | 'high' | 'medium' | 'low' | 'flat'
export type Tier = 'flat' | 'low' | 'mid' | 'high'
export type GpuKind = 'none' | 'software' | 'integrated' | 'dedicated' | 'unknown'
export interface GpuInfo { kind: GpuKind; renderer: string; cores: number }

export const QUALITIES: { id: Quality; label: string; hint: string }[] = [
  { id: 'auto', label: 'Auto', hint: 'Chosen from this computer\'s graphics hardware (recommended)' },
  { id: 'high', label: 'High', hint: 'Richest scene: full resolution, dense scenery, shadows, ambient occlusion, bloom. Needs a graphics card' },
  { id: 'medium', label: 'Medium', hint: 'Balanced: shadows and bloom, normal scenery. Fine on integrated graphics' },
  { id: 'low', label: 'Low', hint: '3D without shadows or post effects, sparse scenery' },
  { id: 'flat', label: '2D', hint: 'Flat picture, no 3D at all. Always fast, even without a graphics card' },
]
export const isQuality = (v: unknown): v is Quality => QUALITIES.some((q) => q.id === v)

const SOFTWARE = /swiftshader|llvmpipe|softpipe|lavapipe|software|basic render|mesa offscreen|microsoft basic|vmware|svga3d|virtualbox|parallels|virgl|llvm/i
const DEDICATED = /nvidia|geforce|quadro|\brtx\b|\bgtx\b|titan|radeon (rx|pro|vii|r9)|\brx ?\d{3,4}|arc\(tm\)|intel\(r\) arc|arc a\d|apple m\d|apple gpu|m[1-9] (pro|max|ultra)/i
const INTEGRATED = /intel|uhd|iris|hd graphics|radeon\(tm\) graphics|radeon graphics|vega|adreno|mali|powervr|videocore|apple/i

let cached: GpuInfo | null = null
/** What this computer can draw with (read once). `software` = the browser draws on the CPU, which is far too slow for the 3D scenes. */
export function gpuInfo(): GpuInfo {
  if (cached) return cached
  const cores = typeof navigator === 'undefined' ? 8 : (navigator.hardwareConcurrency ?? 8)
  const out: GpuInfo = { kind: 'none', renderer: '', cores }
  try {
    const c = document.createElement('canvas')
    const strict = c.getContext('webgl2', { failIfMajorPerformanceCaveat: true }) || c.getContext('webgl', { failIfMajorPerformanceCaveat: true })
    const gl = (strict || document.createElement('canvas').getContext('webgl2') || document.createElement('canvas').getContext('webgl')) as WebGLRenderingContext | null
    if (gl) {
      const ext = gl.getExtension('WEBGL_debug_renderer_info')
      out.renderer = String(ext ? gl.getParameter(ext.UNMASKED_RENDERER_WEBGL) : gl.getParameter(gl.RENDERER) ?? '')
      out.kind = !strict || SOFTWARE.test(out.renderer) ? 'software' : DEDICATED.test(out.renderer) ? 'dedicated' : INTEGRATED.test(out.renderer) ? 'integrated' : 'unknown'
    }
  } catch { /* no WebGL */ }
  cached = out; return out
}

const weak = () => { const n = navigator as Navigator & { deviceMemory?: number; connection?: { saveData?: boolean } }; return (n.hardwareConcurrency ?? 8) <= 2 || (n.deviceMemory ?? 8) <= 2 || !!n.connection?.saveData }

/** The tier actually used. Without WebGL it is always flat, whatever was chosen. */
export function resolveTier(q: Quality): Tier {
  const g = gpuInfo()
  if (g.kind === 'none') return 'flat'
  if (q === 'flat') return 'flat'
  if (q === 'high') return 'high'
  if (q === 'medium') return 'mid'
  if (q === 'low') return 'low'
  if (g.kind === 'software' || weak()) return 'flat'
  if (g.cores < 4) return 'low'
  return g.kind === 'dedicated' ? 'high' : 'mid'
}

/** Inside a <Canvas> (React context does not cross it, so the scene root provides it). */
export const TierCtx = createContext<Tier>('mid')
export const useSceneTier = () => useContext(TierCtx)
