import { useEffect, useRef, useState, type ReactNode, type RefObject } from 'react'
import { useFrame } from '@react-three/fiber'
import { usePersonalize } from '@/store/personalize'
import type { VisualId } from '@/lib/hubLooks'

/** The look the dashboard actually draws. While the Personalise dialog is open the choice is stored at once (the radio updates instantly), but the heavy
 *  3D scene behind the dialog is NOT torn down and rebuilt on every click; the dashboard switches once, when the dialog closes. */
export function useCommittedLook(): VisualId {
  const look = usePersonalize((s) => s.hubLook), open = usePersonalize((s) => s.panelOpen)
  const [shown, setShown] = useState(look)
  useEffect(() => { if (!open && shown !== look) setShown(look) }, [open, look, shown])
  return shown
}

/** True while a 3D scene should render frames: on screen, tab visible, and the Personalise dialog (which covers it) is closed.
 *  The canvas stays mounted when this is false (frameloop 'never'), so scrolling back or closing the dialog costs nothing to rebuild. */
export function useRenderGate(box: RefObject<HTMLElement>): boolean {
  const covered = usePersonalize((s) => s.panelOpen)
  const [vis, setVis] = useState(true), [tab, setTab] = useState(() => typeof document === 'undefined' || document.visibilityState === 'visible')
  useEffect(() => {
    const el = box.current; let io: IntersectionObserver | undefined
    if (el && typeof IntersectionObserver !== 'undefined') { io = new IntersectionObserver(([e]) => setVis(e.isIntersecting), { rootMargin: '80px' }); io.observe(el) }
    const v = () => setTab(document.visibilityState === 'visible'); document.addEventListener('visibilitychange', v)
    return () => { io?.disconnect(); document.removeEventListener('visibilitychange', v) }
  }, [box])
  return vis && tab && !covered
}

/** false for the first moments after mount, then true: heavy post-processing (AO, bloom) is compiled after the first picture is already on screen. */
export function useStaged(ms = 650): boolean {
  const [on, setOn] = useState(false)
  useEffect(() => { const t = window.setTimeout(() => setOn(true), ms); return () => window.clearTimeout(t) }, [ms])
  return on
}


/** Inside a <Canvas>: calls onReady once, after a few real frames have been drawn (and `after` is true), so the picture shown before it can fade out smoothly. */
export function Ready({ after, onReady }: { after: boolean; onReady: () => void }): null {
  const n = useRef(0), done = useRef(false)
  useFrame(() => { if (done.current) return; n.current++; if (n.current >= 4 && after) { done.current = true; onReady() } })
  return null
}

/** The poster (concept art / flat picture) that stays on top of the 3D scene until its first frames are drawn, then fades away: the dashboard is never blank
 *  while the 3D scene is being built, and the hand-over is a cross-fade instead of a pop. */
export function Reveal({ on, children }: { on: boolean; children: ReactNode }) {
  const [gone, setGone] = useState(false)
  useEffect(() => { if (!on) { setGone(false); return } const t = window.setTimeout(() => setGone(true), 450); return () => window.clearTimeout(t) }, [on])
  if (gone) return null
  return <div className="absolute inset-0 z-10 overflow-hidden" style={{ opacity: on ? 0 : 1, transition: 'opacity .35s ease', pointerEvents: on ? 'none' : 'auto' }} aria-hidden>{children}</div>
}
