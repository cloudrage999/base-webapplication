import { useCallback, useRef } from 'react'
import type { KeyboardEvent, PointerEvent as ReactPointerEvent } from 'react'

interface RangeSliderProps {
  /** Lowest value the track can represent (e.g. the instrument's min price). NOT the current selection. */
  min: number
  /** Highest value the track can represent. */
  max: number
  step: number
  lo: number
  hi: number
  onChange: (lo: number, hi: number) => void
}

type Thumb = 'lo' | 'hi'

// Number of decimals needed to represent `step` (0.01 -> 2, 1 -> 0), used to
// keep values free of float noise such as 0.30000000000000004.
function stepDecimals(step: number): number {
  if (!isFinite(step) || step <= 0) return 0
  const s = String(step)
  if (s.includes('e-')) return parseInt(s.split('e-')[1], 10)
  const dot = s.indexOf('.')
  return dot === -1 ? 0 : s.length - dot - 1
}

// A genuine two-thumb range slider, driven by pointer events on ONE track
// instead of two stacked native <input type="range"> elements.
//
// Why this replaced the stacked-inputs version (Generate Orders bug report:
// "end-to-left drag is broken, the slider does not move"):
//   1. The old component's min/max were computed from the current lo/hi by the
//      caller, so the thumbs always sat on the track's two ends and any drag
//      immediately redefined the track -- the thumb you were dragging snapped
//      back. The track range is now an explicit prop (the instrument's bounds),
//      independent of the selected sub-range.
//   2. With two stacked inputs, when both thumbs sit on the same value only the
//      top one can be grabbed, and it was clamped against the other, so it
//      could not move one way at all. Here the thumb to move is chosen from
//      the pointer: the nearest one, and when they overlap, by the direction
//      you start dragging (left -> low thumb, right -> high thumb).
export function RangeSlider({ min, max, step, lo, hi, onChange }: RangeSliderProps) {
  const trackRef = useRef<HTMLDivElement>(null)
  const active = useRef<Thumb | null>(null)
  const startX = useRef(0)
  const dragging = useRef(false)
  const range = max - min || 1
  const decimals = stepDecimals(step)

  const clamp = (v: number, a: number, b: number) => Math.max(a, Math.min(b, v))
  const loC = clamp(lo, min, max)
  const hiC = clamp(hi, min, max)
  const pct = (v: number) => clamp(((v - min) / range) * 100, 0, 100)

  // Latest props for the pointer handlers (they run between renders).
  const latest = useRef({ loC, hiC, min, max, step, decimals, onChange })
  latest.current = { loC, hiC, min, max, step, decimals, onChange }

  const snap = useCallback((v: number) => {
    const { min: mn, max: mx, step: st, decimals: dp } = latest.current
    const snapped = mn + Math.round((v - mn) / st) * st
    return Number(clamp(snapped, mn, mx).toFixed(dp))
  }, [])

  const valueAt = (clientX: number) => {
    const r = trackRef.current?.getBoundingClientRect()
    if (!r || r.width === 0) return latest.current.min
    const frac = clamp((clientX - r.left) / r.width, 0, 1)
    return latest.current.min + frac * (latest.current.max - latest.current.min)
  }

  const move = (thumb: Thumb, raw: number) => {
    const { loC: l, hiC: h, onChange: emit } = latest.current
    if (thumb === 'lo') {
      const v = Math.min(snap(raw), h)
      if (v !== l) emit(v, h)
    } else {
      const v = Math.max(snap(raw), l)
      if (v !== h) emit(l, v)
    }
  }

  const onPointerDown = (e: ReactPointerEvent<HTMLDivElement>) => {
    if (e.button !== undefined && e.button !== 0) return
    const v = valueAt(e.clientX)
    const { loC: l, hiC: h } = latest.current
    startX.current = e.clientX
    if (l === h) {
      // Overlapping: decide on the first movement (see move handler). A plain click
      // (no movement) is resolved on pointerup.
      active.current = null
    } else {
      active.current = Math.abs(v - l) <= Math.abs(v - h) ? 'lo' : 'hi'
      move(active.current, v)
    }
    try {
      e.currentTarget.setPointerCapture?.(e.pointerId)
    } catch {
      /* not capturable (synthetic event) -- window-level moves still reach us via the track */
    }
    dragging.current = true
  }

  const onPointerMove = (e: ReactPointerEvent<HTMLDivElement>) => {
    if (!dragging.current) return
    const v = valueAt(e.clientX)
    const { loC: l, hiC: h } = latest.current
    if (active.current === null) {
      if (l !== h) {
        active.current = Math.abs(v - l) <= Math.abs(v - h) ? 'lo' : 'hi'
      } else {
        const dx = e.clientX - startX.current
        if (Math.abs(dx) < 2) return // not a real drag yet
        active.current = dx < 0 ? 'lo' : 'hi'
      }
    }
    move(active.current, v)
  }

  const onPointerUp = (e: ReactPointerEvent<HTMLDivElement>) => {
    if (!dragging.current) return
    dragging.current = false
    const v = valueAt(e.clientX)
    const { loC: l, hiC: h } = latest.current
    // Click without a drag while overlapped: send the nearer-side thumb to the click.
    if (active.current === null && l === h) move(v < l ? 'lo' : 'hi', v)
    active.current = null
    try {
      e.currentTarget.releasePointerCapture?.(e.pointerId)
    } catch {
      /* ignore */
    }
  }

  const onKey = (thumb: Thumb) => (e: KeyboardEvent<HTMLDivElement>) => {
    const big = step * 10
    const delta =
      e.key === 'ArrowRight' || e.key === 'ArrowUp' ? step
      : e.key === 'ArrowLeft' || e.key === 'ArrowDown' ? -step
      : e.key === 'PageUp' ? big
      : e.key === 'PageDown' ? -big
      : 0
    if (e.key === 'Home') {
      e.preventDefault()
      move(thumb, min)
      return
    }
    if (e.key === 'End') {
      e.preventDefault()
      move(thumb, max)
      return
    }
    if (!delta) return
    e.preventDefault()
    move(thumb, (thumb === 'lo' ? loC : hiC) + delta)
  }

  const thumbCls =
    'absolute top-1/2 h-[18px] w-[18px] -translate-x-1/2 -translate-y-1/2 cursor-grab rounded-full border-2 border-white ' +
    'bg-gradient-to-br from-indigo-500 to-violet-500 shadow-[0_2px_6px_rgba(99,102,241,.45)] outline-none ' +
    'focus-visible:ring-2 focus-visible:ring-violet-400 active:cursor-grabbing'

  return (
    <div
      ref={trackRef}
      data-testid="range-slider"
      className="relative mx-1 my-3.5 h-[7px] cursor-pointer touch-none select-none rounded-full bg-gray-200"
      onPointerDown={onPointerDown}
      onPointerMove={onPointerMove}
      onPointerUp={onPointerUp}
      onPointerCancel={onPointerUp}
    >
      <div
        className="pointer-events-none absolute h-full rounded-full bg-gradient-to-r from-indigo-500 to-pink-500"
        style={{ left: `${pct(loC)}%`, width: `${Math.max(0, pct(hiC) - pct(loC))}%` }}
      />
      <div
        role="slider"
        tabIndex={0}
        aria-label="Lower bound"
        aria-valuemin={min}
        aria-valuemax={max}
        aria-valuenow={loC}
        data-thumb="lo"
        className={thumbCls}
        // When both thumbs are at the far right the low one must stay on top, or it could never be reached.
        style={{ left: `${pct(loC)}%`, zIndex: pct(loC) > 90 ? 5 : 3 }}
        onKeyDown={onKey('lo')}
      />
      <div
        role="slider"
        tabIndex={0}
        aria-label="Upper bound"
        aria-valuemin={min}
        aria-valuemax={max}
        aria-valuenow={hiC}
        data-thumb="hi"
        className={thumbCls}
        style={{ left: `${pct(hiC)}%`, zIndex: 4 }}
        onKeyDown={onKey('hi')}
      />
    </div>
  )
}
