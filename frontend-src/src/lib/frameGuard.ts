/** Keeps the app smooth on computers without graphics acceleration (remote desktops, virtual machines, old laptops).
 *  Where the browser has no graphics acceleration the ambient animation is off from the start. Otherwise, a few seconds after start it measures how fast frames really come; if the median frame takes longer than ~28 ms (under 36 fps) while the
 *  ambient background animation runs, that animation is switched off for this visit (html[data-ambient-auto='off'] — the user's own
 *  Personalise setting is never touched). It checks again later in case the first look was taken while the page was still loading. */
const SAMPLE = 70, SLOW_MS = 28

function measure(): Promise<number | null> {
  return new Promise((resolve) => {
    const gaps: number[] = []
    let last = 0
    const tick = (t: number) => {
      if (document.hidden) { resolve(null); return }
      if (last) gaps.push(t - last)
      last = t
      if (gaps.length >= SAMPLE) { gaps.sort((a, b) => a - b); resolve(gaps[Math.floor(gaps.length / 2)]); return }
      requestAnimationFrame(tick)
    }
    requestAnimationFrame(tick)
  })
}

/** True when the browser draws with the CPU (no graphics acceleration): remote desktop, virtual machine, blocklisted driver. */
function softwareRendering(): boolean {
  try {
    const gl = (document.createElement('canvas').getContext('webgl') || document.createElement('canvas').getContext('experimental-webgl')) as WebGLRenderingContext | null
    if (!gl) return true
    const ext = gl.getExtension('WEBGL_debug_renderer_info')
    const name = String(ext ? gl.getParameter(ext.UNMASKED_RENDERER_WEBGL) : gl.getParameter(gl.RENDERER))
    return /swiftshader|llvmpipe|softpipe|software|basic render|microsoft basic/i.test(name)
  } catch { return false }
}

export function initFrameGuard(): void {
  if (typeof window === 'undefined') return
  const root = document.documentElement
  if (softwareRendering()) root.dataset.ambientAuto = 'off'          // no GPU: the drifting background would be painted by the CPU on every frame
  const check = async () => {
    if (root.dataset.ambientAuto === 'off' || root.dataset.ambient === 'off') return
    const med = await measure()
    if (med != null && med > SLOW_MS) root.dataset.ambientAuto = 'off'
  }
  window.addEventListener('load', () => { setTimeout(() => void check(), 4000); setTimeout(() => void check(), 25000) }, { once: true })
}
