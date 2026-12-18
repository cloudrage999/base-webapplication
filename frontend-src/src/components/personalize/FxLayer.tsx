import { useEffect } from 'react'
import { usePersonalize } from '@/store/personalize'

/** Card spotlight: one pointermove listener (rAF-throttled) writes --mx/--my on the card under the pointer; CSS does the rest.
 *  Only active for the Rich effects level on devices with a real pointer. */
export function FxLayer() {
  const fx = usePersonalize((s) => s.fx)
  useEffect(() => {
    if (fx !== 'rich' || window.matchMedia?.('(pointer: coarse)').matches) return
    let raf = 0, ex = 0, ey = 0, tgt: Element | null = null
    const apply = () => {
      raf = 0
      const card = (tgt as Element | null)?.closest?.('.card-neo') as HTMLElement | null
      if (!card) return
      const r = card.getBoundingClientRect()
      card.style.setProperty('--mx', `${ex - r.left}px`)
      card.style.setProperty('--my', `${ey - r.top}px`)
    }
    const move = (e: PointerEvent) => { ex = e.clientX; ey = e.clientY; tgt = e.target as Element; if (!raf) raf = requestAnimationFrame(apply) }
    window.addEventListener('pointermove', move, { passive: true, capture: true })
    return () => { window.removeEventListener('pointermove', move, { capture: true }); cancelAnimationFrame(raf) }
  }, [fx])
  return null
}
