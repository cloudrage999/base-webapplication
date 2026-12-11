import { useCallback, useEffect, useRef, useState } from 'react'

/**
 * Elastic drag-to-reorder for a one-axis list. Design notes (the earlier prototype failed to reorder on drop):
 *  - the new order is computed from ONE source of truth (rects measured at drag start + pointer position) and committed
 *    synchronously in pointerup / pointercancel / lostpointercapture / blur — whichever fires first — exactly once;
 *  - every transform, the dragging flag and the captured pointer are cleared in a single `finish()`, so nothing stays lifted;
 *  - items move by transform only (spring easing comes from CSS), so layout is never fought mid-drag;
 *  - a drag never produces a click; keyboard: Alt+Arrow moves the focused item and announces it via onAnnounce.
 */
export function useSortable(opts: {
  ids: string[]
  axis?: 'x' | 'y'
  onReorder: (order: string[]) => void
  onAnnounce?: (msg: string) => void
  label?: (id: string) => string
  threshold?: number
  /** only start a drag from an element marked data-drag-handle (use for large blocks that hold text/buttons) */
  handle?: boolean
}) {
  const { axis = 'x', threshold = 7 } = opts
  const optsRef = useRef(opts)
  optsRef.current = opts
  const els = useRef(new Map<string, HTMLElement>())
  const [dragId, setDragId] = useState<string | null>(null)
  const st = useRef<{
    id: string; pid: number; start: number; startOther: number; rects: Map<string, DOMRect>; ids: string[]
    dragging: boolean; target: HTMLElement; to: number; from: number
  } | null>(null)
  const justDragged = useRef(false)

  const register = useCallback((id: string) => (el: HTMLElement | null) => {
    if (el) els.current.set(id, el); else els.current.delete(id)
  }, [])

  const clearStyles = () => {
    els.current.forEach((el) => {
      el.style.transform = ''
      el.removeAttribute('data-dragging'); el.removeAttribute('data-settling')
    })
  }

  const finish = useCallback((commit: boolean) => {
    const s = st.current
    if (!s) return
    st.current = null                       // clear FIRST so re-entrant events (lostpointercapture after up) are no-ops
    try { s.target.releasePointerCapture(s.pid) } catch { /* already released */ }
    window.removeEventListener('blur', onBlur)
    if (s.dragging) {
      justDragged.current = true
      setTimeout(() => { justDragged.current = false }, 0)
      if (commit && s.to !== s.from) {
        const next = s.ids.slice()
        const [m] = next.splice(s.from, 1)
        next.splice(s.to, 0, m)
        // settle: drop transforms with the spring transition ON so the list glides into the committed order
        els.current.forEach((el) => el.setAttribute('data-settling', 'true'))
        optsRef.current.onReorder(next)
        optsRef.current.onAnnounce?.(`${optsRef.current.label?.(s.id) ?? s.id} moved to position ${s.to + 1} of ${next.length}`)
      }
    }
    clearStyles()
    setDragId(null)
    // eslint-disable-next-line @typescript-eslint/no-use-before-define
  }, [])
  const onBlur = useCallback(() => finish(false), [finish])

  const onPointerDown = (id: string) => (e: React.PointerEvent<HTMLElement>) => {
    if (e.button !== 0 && e.pointerType === 'mouse') return
    const tgt = e.target as HTMLElement
    if (tgt.closest('[data-no-drag]')) return
    if (optsRef.current.handle && !tgt.closest('[data-drag-handle]')) return
    if (!optsRef.current.handle && tgt.closest('input,select,textarea,a[href]')) return
    const ids = optsRef.current.ids
    const rects = new Map<string, DOMRect>()
    ids.forEach((i) => { const el = els.current.get(i); if (el) rects.set(i, el.getBoundingClientRect()) })
    st.current = {
      id, pid: e.pointerId, start: axis === 'x' ? e.clientX : e.clientY, startOther: axis === 'x' ? e.clientY : e.clientX,
      rects, ids: ids.slice(), dragging: false, target: e.currentTarget, to: ids.indexOf(id), from: ids.indexOf(id),
    }
  }

  const onPointerMove = (e: React.PointerEvent<HTMLElement>) => {
    const s = st.current
    if (!s || e.pointerId !== s.pid) return
    const pos = axis === 'x' ? e.clientX : e.clientY
    const d = pos - s.start
    if (!s.dragging) {
      if (Math.abs(d) < threshold) return
      s.dragging = true
      try { s.target.setPointerCapture(s.pid) } catch { /* ignore */ }
      window.addEventListener('blur', onBlur)
      setDragId(s.id)
    }
    const me = s.rects.get(s.id)
    if (!me) return
    const size = axis === 'x' ? me.width : me.height
    const myStart = axis === 'x' ? me.left : me.top
    const centre = myStart + size / 2 + d
    // target index = how many of the OTHER items have their centre before the dragged centre
    let to = 0
    s.ids.forEach((i) => {
      if (i === s.id) return
      const r = s.rects.get(i); if (!r) return
      const c = axis === 'x' ? r.left + r.width / 2 : r.top + r.height / 2
      if (c < centre) to++
    })
    s.to = to
    s.ids.forEach((i, idx) => {
      const el = els.current.get(i); if (!el) return
      if (i === s.id) {
        const tilt = axis === 'x' ? Math.max(-6, Math.min(6, d / 24)) : 0
        el.setAttribute('data-dragging', 'true')
        el.style.transform = axis === 'x' ? `translate3d(${d}px,0,0) rotate(${tilt}deg) scale(1.04)` : `translate3d(0,${d}px,0) scale(1.02)`
        return
      }
      let shift = 0
      if (idx > s.from && idx <= to) shift = -size
      else if (idx < s.from && idx >= to) shift = size
      el.style.transform = shift ? (axis === 'x' ? `translate3d(${shift}px,0,0)` : `translate3d(0,${shift}px,0)`) : ''
    })
  }

  const handlers = (id: string) => ({
    ref: register(id),
    onPointerDown: onPointerDown(id),
    onPointerMove,
    onPointerUp: () => finish(true),
    onPointerCancel: () => finish(false),
    onLostPointerCapture: () => finish(true),
    onClickCapture: (e: React.MouseEvent) => { if (justDragged.current) { e.preventDefault(); e.stopPropagation() } },
    onKeyDownCapture: (e: React.KeyboardEvent) => {
      if (!e.altKey) return
      const back = axis === 'x' ? 'ArrowLeft' : 'ArrowUp', fwd = axis === 'x' ? 'ArrowRight' : 'ArrowDown'
      if (e.key !== back && e.key !== fwd) return
      const ids = optsRef.current.ids, from = ids.indexOf(id), to = e.key === back ? from - 1 : from + 1
      if (to < 0 || to >= ids.length) return
      e.preventDefault(); e.stopPropagation()
      const next = ids.slice(); const [m] = next.splice(from, 1); next.splice(to, 0, m)
      optsRef.current.onReorder(next)
      optsRef.current.onAnnounce?.(`${optsRef.current.label?.(id) ?? id} moved to position ${to + 1} of ${next.length}`)
      requestAnimationFrame(() => { const el = els.current.get(id); ((el?.querySelector('[data-drag-handle]') as HTMLElement | null) ?? el)?.focus() })
    },
    'data-sortable': 'true',
    className: optsRef.current.handle ? 'sortable-block' : 'sortable-item',
  })

  useEffect(() => () => { st.current = null; window.removeEventListener('blur', onBlur) }, [onBlur])
  return { handlers, dragId }
}
