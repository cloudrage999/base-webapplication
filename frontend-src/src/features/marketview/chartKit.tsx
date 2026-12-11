import { useCallback, useEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { ChartBoxContext } from '@/lib/chartBox'
import { Maximize2, Minimize2 } from 'lucide-react'

export const UP = 'rgb(var(--st-accepted))'
export const DOWN = 'rgb(var(--st-rejected))'
export const SERIES = ['#7c3aed', '#0891b2', '#f59e0b', '#db2777', '#16a34a', '#2563eb', '#ea580c', '#64748b']

/** Round tick values (1, 2 or 5 times a power of ten) that fit `n` ticks in [lo, hi]. */
export function niceTicks(lo: number, hi: number, n: number): number[] {
  if (!(hi > lo)) return [lo]
  const raw = (hi - lo) / Math.max(1, n), p = 10 ** Math.floor(Math.log10(raw)), f = raw / p
  const step = (f <= 1 ? 1 : f <= 2 ? 2 : f <= 5 ? 5 : 10) * p
  const out: number[] = []
  for (let v = Math.ceil(lo / step) * step; v <= hi + step * 1e-9; v += step) out.push(Math.round(v / step) * step)
  return out
}
const T_STEPS = [1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600, 7200, 14400, 43200, 86400]
/** Round clock times (every 5 s, a quarter of an hour, ...) for a span of ms. */
export function timeTicks(t0: number, t1: number, n: number): number[] {
  const want = (t1 - t0) / 1000 / Math.max(1, n)
  const step = (T_STEPS.find((s) => s >= want) ?? 86400) * 1000
  const off = -new Date(t0).getTimezoneOffset() * 60000
  const out: number[] = []
  for (let v = Math.ceil((t0 + off) / step) * step - off; v <= t1; v += step) out.push(v)
  return out
}
export const fmtClock = (t: number, withSec = true) => new Date(t).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', ...(withSec ? { second: '2-digit' } : {}), hour12: false })
export const fmtPrice = (v: number) => v.toLocaleString(undefined, { maximumFractionDigits: v >= 1000 ? 0 : v >= 10 ? 2 : 4 })
export const compact = (v: number) => (v >= 1e9 ? `${(v / 1e9).toFixed(1)}B` : v >= 1e6 ? `${(v / 1e6).toFixed(1)}M` : v >= 1e3 ? `${(v / 1e3).toFixed(v >= 1e4 ? 0 : 1)}k` : String(Math.round(v)))

/** Wheel zooms at the mouse, a drag pans, a double click goes back: the way GLWidgets' charts are worked. `span` and `end` are in the x unit. */
export function useZoomPan(opts: { min: number; max: number; follow: boolean; setFollow: (f: boolean) => void; span: number; setSpan: (s: number) => void; end: number; setEnd: (e: number) => void; minSpan: number; maxSpan: number; plot: { l: number; r: number; w: number } }) {
  const [el, setEl] = useState<SVGSVGElement | null>(null)
  const ref = useCallback((n: SVGSVGElement | null) => setEl(n), [])
  const o = useRef(opts); o.current = opts
  const drag = useRef<{ x: number; end: number } | null>(null)
  useEffect(() => {
    if (!el) return
    const frac = (clientX: number) => { const r = el.getBoundingClientRect(); const x = ((clientX - r.left) / r.width) * o.current.plot.w; return Math.min(1, Math.max(0, (x - o.current.plot.l) / (o.current.plot.r - o.current.plot.l))) }
    const wheel = (e: WheelEvent) => {
      e.preventDefault()
      const c = o.current, k = e.deltaY > 0 ? 1.2 : 1 / 1.2
      const span = Math.min(c.maxSpan, Math.max(c.minSpan, c.span * k)), f = frac(e.clientX)
      const anchor = c.end - c.span * (1 - f)
      c.setSpan(span)
      if (!c.follow) c.setEnd(anchor + span * (1 - f))
    }
    const down = (e: PointerEvent) => { drag.current = { x: e.clientX, end: o.current.end }; el.setPointerCapture(e.pointerId) }
    const move = (e: PointerEvent) => {
      const d = drag.current; if (!d) return
      const c = o.current, r = el.getBoundingClientRect()
      const dx = ((e.clientX - d.x) / r.width) * c.plot.w / (c.plot.r - c.plot.l) * c.span
      if (Math.abs(e.clientX - d.x) > 3) { c.setFollow(false); c.setEnd(Math.min(c.max, d.end - dx)) }
    }
    const up = () => { const c = o.current; drag.current = null; if (c.end >= c.max - c.span * 0.01) c.setFollow(true) }
    const dbl = () => { o.current.setFollow(true) }
    el.addEventListener('wheel', wheel, { passive: false }); el.addEventListener('pointerdown', down); el.addEventListener('pointermove', move); el.addEventListener('pointerup', up); el.addEventListener('dblclick', dbl)
    return () => { el.removeEventListener('wheel', wheel); el.removeEventListener('pointerdown', down); el.removeEventListener('pointermove', move); el.removeEventListener('pointerup', up); el.removeEventListener('dblclick', dbl) }
  }, [el])
  return ref
}

/** Re-render once a second so a live chart keeps moving even when nothing arrives. */
export function useNow(on = true) {
  const [n, setN] = useState(() => Date.now())
  useEffect(() => { if (!on) return; const t = setInterval(() => { if (document.hidden || document.getElementById('panel-marketView')?.hidden) return; setN(Date.now()) }, 1000); return () => clearInterval(t) }, [on])   // no repainting while the browser tab or this app tab is out of sight
  return n
}

/** A chart panel with a title, a short hint and a button that makes it fill the whole window (Esc or the same button brings it back). */
export function ChartCard({ title, hint, right, wide, children }: { title: string; hint?: string; right?: React.ReactNode; wide?: boolean; children: React.ReactNode }) {
  const [full, setFull] = useState(false)
  useEffect(() => {
    if (!full) return
    const key = (e: KeyboardEvent) => { if (e.key === 'Escape') setFull(false) }
    const prev = document.body.style.overflow
    document.body.style.overflow = 'hidden'
    window.addEventListener('keydown', key)
    return () => { window.removeEventListener('keydown', key); document.body.style.overflow = prev }
  }, [full])
  const area = useRef<HTMLDivElement>(null)
  const [box, setBox] = useState<{ w: number; h: number } | null>(null)
  useEffect(() => {
    const el = area.current
    if (!full || !el) { setBox(null); return }
    const ro = new ResizeObserver(() => setBox({ w: el.clientWidth, h: el.clientHeight }))
    ro.observe(el); setBox({ w: el.clientWidth, h: el.clientHeight })
    return () => ro.disconnect()
  }, [full])
  const head = (
    <div className="mb-1 flex flex-wrap items-center gap-2">
      <h3 className={full ? 'text-lg font-extrabold' : 'text-sm font-extrabold'}>{title}</h3>
      {hint && <span className="hidden text-[11px] text-gray-500 md:inline">{hint}</span>}
      <span className="ms-auto flex items-center gap-1.5">
        {right}
        <button type="button" onClick={() => { (document.activeElement as HTMLElement | null)?.blur?.(); setFull((f) => !f) }} aria-label={full ? `Back to normal size: ${title}` : `Full window: ${title}`} aria-pressed={full}
          className="rounded-md p-1 text-gray-500 hover:bg-muted hover:text-gray-900">
          {full ? <Minimize2 className="h-4 w-4" aria-hidden /> : <Maximize2 className="h-4 w-4" aria-hidden />}
        </button>
      </span>
    </div>
  )
  if (full) {
    return createPortal(
      <div role="dialog" aria-modal="true" aria-label={title} className="fixed inset-0 z-[120] flex flex-col overflow-hidden bg-surface p-3">
        {head}
        {/* everything left of the window: the chart is drawn at this exact size (see useChartBox), 2D and 3D alike */}
        <div ref={area} className="relative min-h-0 flex-1 overflow-hidden">
          {box && <ChartBoxContext.Provider value={{ w: box.w, h: Math.max(200, box.h - 64) }}>{children}</ChartBoxContext.Provider>}
        </div>
      </div>,
      document.body,
    )
  }
  return (
    <section className={`min-w-0 rounded-2xl border border-border bg-surface p-3 shadow-card ${wide ? 'md:col-span-2' : ''}`}>
      {head}
      {children}
    </section>
  )
}
