import { useSyncExternalStore } from 'react'

// Low-power computer: no graphics acceleration or measured slow frames (frameGuard sets html[data-ambient-auto='off']), or the person chose
// Flat effects. Decorative motion (drifting particles, blinking LEDs, glows) stays still there; motion that carries meaning (data flowing on
// a link, a status light) keeps moving.
const read = () => typeof document !== 'undefined' && (document.documentElement.dataset.ambientAuto === 'off' || document.documentElement.dataset.fx === 'off')

function subscribe(cb: () => void) {
  if (typeof MutationObserver === 'undefined') return () => {}
  const mo = new MutationObserver(cb)
  mo.observe(document.documentElement, { attributes: true, attributeFilter: ['data-ambient-auto', 'data-fx'] })
  return () => mo.disconnect()
}

export const useLowPower = (): boolean => useSyncExternalStore(subscribe, read, () => false)
