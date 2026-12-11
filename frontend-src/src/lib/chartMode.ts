import { create } from 'zustand'
import { usePersonalize } from '@/store/personalize'

// Per-chart 2D / 3D choice. 3D is a view of the SAME data: the 2D Chart.js chart stays the default and the fallback.
// Remembered per chart id in this browser only.
const KEY = 'marketSimChartMode_v1'
type Mode = '2d' | '3d'

function load(): Record<string, Mode> {
  try { return JSON.parse(localStorage.getItem(KEY) || '{}') } catch { return {} }
}

interface S { modes: Record<string, Mode>; set: (id: string, m: Mode) => void }
export const useChartModes = create<S>((set, get) => ({
  modes: load(),
  set: (id, m) => {
    const modes = { ...get().modes, [id]: m }
    try { localStorage.setItem(KEY, JSON.stringify(modes)) } catch { /* private mode */ }
    set({ modes })
  },
}))

let glOk: boolean | null = null
/** True when this browser can create a WebGL context (checked once). */
export function webglAvailable(): boolean {
  if (glOk !== null) return glOk
  try {
    const c = document.createElement('canvas')
    glOk = !!(c.getContext('webgl2') || c.getContext('webgl'))
  } catch { glOk = false }
  return glOk
}

/** [is3d, setMode, blockedReason]. "Effects: off" and a browser without WebGL force 2D (with the reason as the button tooltip). */
export function useChartMode(id: string): [boolean, (m: Mode) => void, string | null] {
  const mode = useChartModes((s) => s.modes[id] ?? '2d')
  const set = useChartModes((s) => s.set)
  const fx = usePersonalize((s) => s.fx)
  const blocked = fx === 'off' ? 'Visual effects are off (Personalize), so charts stay 2D.' : !webglAvailable() ? 'This browser has no WebGL, so charts stay 2D.' : null
  return [mode === '3d' && !blocked, (m) => set(id, m), blocked]
}
