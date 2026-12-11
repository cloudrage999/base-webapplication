// Tabs stay mounted (hidden) after their first visit. SVG <animate> (SMIL) keeps its clock running inside a hidden panel and makes the
// browser schedule frames anyway: the Dashboard's link diagram alone kept ~12% of the main thread busy on every other tab (far more on
// a computer without graphics acceleration). A hidden panel's SVG animations are paused, also those added while it is hidden, and resume
// where they were when the tab shows again.

const watchers = new Map<Element, MutationObserver>()

function setPaused(root: ParentNode, paused: boolean) {
  const list: SVGSVGElement[] = root instanceof SVGSVGElement ? [root] : Array.from(root.querySelectorAll('svg'))
  for (const s of list) {
    try { if (paused) s.pauseAnimations?.(); else s.unpauseAnimations?.() } catch { /* not an SVG document fragment root: nothing to do */ }
  }
}

export function syncPanelAnimations(panel: HTMLElement, visible: boolean): void {
  watchers.get(panel)?.disconnect()
  watchers.delete(panel)
  setPaused(panel, !visible)
  if (visible || typeof MutationObserver === 'undefined') return
  const mo = new MutationObserver((records) => {
    for (const r of records) for (const n of Array.from(r.addedNodes)) if (n instanceof Element) setPaused(n, true)
  })
  mo.observe(panel, { childList: true, subtree: true })
  watchers.set(panel, mo)
}

/** Call after the active tab changed (the panels' `hidden` attributes are already up to date). */
export function syncAllPanelAnimations(): void {
  document.querySelectorAll<HTMLElement>('[role="tabpanel"][id^="panel-"]').forEach((p) => syncPanelAnimations(p, !p.hidden))
}

// Low-power computers (no graphics acceleration, or measured slow frames: html[data-ambient-auto='off']; or Flat effects): SVG animations in
// the visible tab are stepped ~15 times a second instead of every frame. Everything still moves; the browser draws a quarter of the frames.
const STEP_MS = 66
let stepTimer = 0
let last = 0

const lowPower = () => { const d = document.documentElement.dataset; return d.ambientAuto === 'off' || d.fx === 'off' }
const activePanel = () => document.querySelector<HTMLElement>('[role="tabpanel"][id^="panel-"]:not([hidden])')

function step() {
  const now = performance.now()
  const dt = Math.min((now - last) / 1000, 0.25)
  last = now
  if (document.hidden) return
  const panel = activePanel()
  if (!panel) return
  panel.querySelectorAll('svg').forEach((s) => {
    if (s.ownerSVGElement) return                       // nested <svg> shares its root's clock
    try {
      if (!s.animationsPaused()) s.pauseAnimations()
      s.setCurrentTime(s.getCurrentTime() + dt)
    } catch { /* ignore */ }
  })
}

function updateStepping() {
  const on = lowPower()
  if (on && !stepTimer) { last = performance.now(); stepTimer = window.setInterval(step, STEP_MS) }
  else if (!on && stepTimer) { window.clearInterval(stepTimer); stepTimer = 0; const p = activePanel(); if (p) setPaused(p, false) }
}

let started = false
/** Once at start: follows the low-power signal (it can switch on a few seconds after start, when frameGuard has measured). */
export function initSvgStepping(): void {
  if (started || typeof window === 'undefined') return
  started = true
  updateStepping()
  new MutationObserver(updateStepping).observe(document.documentElement, { attributes: true, attributeFilter: ['data-ambient-auto', 'data-fx'] })
}
