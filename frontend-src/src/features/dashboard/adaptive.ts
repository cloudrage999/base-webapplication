import { useCallback, useEffect, useRef, useState } from 'react'

/** Frame-rate governor shared by the 3D hub looks: the picture is rendered at a lower pixel ratio while the camera is being dragged (so dragging is
 *  smooth), full sharpness returns a moment after you let go, and a machine that cannot hold the frame rate drops to the lite profile (no
 *  post-processing, 1x pixels) for the rest of the browser session. */
export function useAdaptive(full: number) {
  const [lite, setLite] = useState(() => { try { return sessionStorage.getItem('hubLite') === '1' } catch { return false } })
  const [moving, setMoving] = useState(false)
  const t = useRef<number | undefined>(undefined)
  useEffect(() => () => window.clearTimeout(t.current), [])
  const onStart = useCallback(() => { window.clearTimeout(t.current); setMoving(true) }, [])
  const onEnd = useCallback(() => { window.clearTimeout(t.current); t.current = window.setTimeout(() => setMoving(false), 260) }, [])
  const decline = useCallback(() => { setLite(true); try { sessionStorage.setItem('hubLite', '1') } catch { /* private mode */ } }, [])
  const dpr = lite ? 1 : moving ? Math.min(full, 1.1) : full
  return { dpr, lite, onStart, onEnd, decline }
}
