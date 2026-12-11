import { useCallback, useEffect, useRef, useState } from 'react'

/** Hover to switch tabs: the highlight follows the mouse at once, and the tab opens when the pointer rests on it for `delay` ms
 *  (so sweeping across a strip does not open every tab on the way). Mouse only: touch and pen keep tap-to-open. */
export const HOVER_SWITCH_MS = 182   // sub-tab default; the person's own setting (Personalise > General) is passed in

export function useHoverSwitch<T extends string>(commit: (id: T) => void, delay = HOVER_SWITCH_MS) {
  const [hover, setHover] = useState<T | null>(null)
  const timer = useRef<number | undefined>(undefined)
  const cref = useRef(commit)
  cref.current = commit
  const clear = () => { if (timer.current !== undefined) { window.clearTimeout(timer.current); timer.current = undefined } }
  useEffect(() => clear, [])
  const enter = useCallback((id: T, e: { pointerType?: string; buttons?: number }) => {
    if (e.pointerType && e.pointerType !== 'mouse') return
    if (e.buttons) return                                     // dragging (e.g. reordering tabs): never switch
    setHover(id)
    clear()
    timer.current = window.setTimeout(() => { timer.current = undefined; cref.current(id) }, delay)
  }, [delay])
  const leaveTab = useCallback(() => clear(), [])
  const leaveBar = useCallback(() => { clear(); setHover(null) }, [])
  return { hover, enter, leaveTab, leaveBar }
}
