// Canvas time-series chart for the Infrastructure Center: thousands of points at 60 fps, crosshair + tooltip, one y axis,
// fixed categorical colours (validated palette, separate light and dark steps), direct legend with the latest value.
import { useEffect, useMemo, useRef, useState } from 'react'
import { cn } from '@/lib/utils'

export const SERIES = {
  blue: { light: '#257de0', dark: '#338ced' },
  orange: { light: '#f47230', dark: '#e76624' },
  aqua: { light: '#00b894', dark: '#00a888' },
}
export type SeriesColor = keyof typeof SERIES
export interface Series { name: string; color: SeriesColor; values: (number | null)[]; fill?: boolean }

export function useDark(): boolean {
  const get = () => typeof document !== 'undefined' && document.documentElement.classList.contains('dark')
  const [dark, setDark] = useState(get)
  useEffect(() => {
    const mo = new MutationObserver(() => setDark(get()))
    mo.observe(document.documentElement, { attributes: true, attributeFilter: ['class'] })
    return () => mo.disconnect()
  }, [])
  return dark
}

function useWidth<T extends HTMLElement>(): [React.RefObject<T>, number] {
  const ref = useRef<T>(null)
  const [w, setW] = useState(0)
  useEffect(() => {
    const el = ref.current
    if (!el) return
    const ro = new ResizeObserver((e) => setW(Math.floor(e[0].contentRect.width)))
    ro.observe(el)
    setW(Math.floor(el.getBoundingClientRect().width))
    return () => ro.disconnect()
  }, [])
  return [ref, w]
}

const pad = { l: 52, r: 10, t: 10, b: 22 }
let measurer: CanvasRenderingContext2D | null = null
function labelWidth(texts: string[]): number {
  if (!measurer) { measurer = document.createElement('canvas').getContext('2d'); if (measurer) measurer.font = '11px ui-sans-serif, system-ui, sans-serif' }
  return measurer ? Math.max(...texts.map((s) => measurer!.measureText(s).width)) : 48
}

/** A round step for 4 grid lines (in powers of 1024 for byte charts, so the labels read 2 MB, 4 MB, not 1.9 MB, 3.8 MB). */
function niceStep(v: number, binary: boolean): number {
  if (v <= 0) return 0.25
  const unit = binary && v >= 1024 ? Math.pow(1024, Math.floor(Math.log(v) / Math.log(1024))) : 1
  const r = v / unit
  const p = Math.pow(10, Math.floor(Math.log10(r)))
  for (const m of [1, 2, 2.5, 5, 10]) if (m * p >= r) return m * p * unit
  return 10 * p * unit
}
const hhmm = (t: number, withSec: boolean) => new Date(t * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', ...(withSec ? { second: '2-digit' } : {}) })

export function TimeChart({ t, series, max, fmt, height = 170, className, empty = 'Collecting data…', binary = false }: {
  t: number[]; series: Series[]; max?: number; fmt: (v: number) => string; height?: number; className?: string; empty?: string; binary?: boolean
}) {
  const dark = useDark()
  const [wrap, width] = useWidth<HTMLDivElement>()
  const canvas = useRef<HTMLCanvasElement>(null)
  const [hover, setHover] = useState<number | null>(null)

  const geo = useMemo(() => {
    const n = t.length
    if (n < 2 || width < 60) return null
    let top = max ?? 0
    if (max == null) for (const s of series) for (const v of s.values) if (v != null && v > top) top = v
    top = max ?? niceStep((top * 1.05) / 4, binary) * 4
    const t0 = t[0], t1 = t[n - 1]
    const left = Math.max(34, Math.ceil(labelWidth([0, 1, 2, 3, 4].map((i) => fmt((top * i) / 4)))) + 12)   // room for the widest y label
    const pw = width - left - pad.r, ph = height - pad.t - pad.b
    const x = (tt: number) => left + ((tt - t0) / Math.max(1, t1 - t0)) * pw
    const y = (v: number) => pad.t + ph - (Math.min(v, top) / top) * ph
    const dts = t.slice(1).map((v, i) => v - t[i]).sort((a, b) => a - b)
    const gap = Math.max(3 * (dts[Math.floor(dts.length / 2)] || 1), 30)     // a hole in the data breaks the line instead of bridging it
    return { n, top, t0, t1, pw, ph, x, y, gap, left }
  }, [t, series, max, width, height, fmt, binary])

  useEffect(() => {
    const cv = canvas.current
    if (!cv || !width) return
    const dpr = window.devicePixelRatio || 1
    cv.width = width * dpr
    cv.height = height * dpr
    const g = cv.getContext('2d')
    if (!g) return
    g.setTransform(dpr, 0, 0, dpr, 0, 0)
    g.clearRect(0, 0, width, height)
    const ink2 = dark ? '#9c9c9c' : '#666666'
    const grid = dark ? 'rgba(255,255,255,0.07)' : 'rgba(0,0,0,0.07)'
    const surface = dark ? '#191919' : '#ffffff'
    g.font = '11px ui-sans-serif, system-ui, sans-serif'
    if (!geo) return
    const { top, t0, t1, pw, x, y, gap, ph, left } = geo
    // grid + y labels (recessive)
    g.textAlign = 'right'
    g.textBaseline = 'middle'
    for (let i = 0; i <= 4; i++) {
      const v = (top * i) / 4
      const yy = Math.round(y(v)) + 0.5
      g.strokeStyle = grid
      g.lineWidth = 1
      g.beginPath(); g.moveTo(left, yy); g.lineTo(left + pw, yy); g.stroke()
      g.fillStyle = ink2
      g.fillText(fmt(v), left - 6, yy)
    }
    // time labels
    g.textAlign = 'center'
    g.textBaseline = 'top'
    const span = t1 - t0
    const ticks = Math.max(2, Math.min(6, Math.floor(pw / 90)))
    for (let i = 0; i <= ticks; i++) {
      const tt = t0 + (span * i) / ticks
      const xx = x(tt)
      g.fillStyle = ink2
      g.textAlign = i === 0 ? 'left' : i === ticks ? 'right' : 'center'
      g.fillText(hhmm(tt, span < 600), xx, pad.t + ph + 6)
    }
    // series: area (first only, soft) then 2 px lines
    series.forEach((s, si) => {
      const col = SERIES[s.color][dark ? 'dark' : 'light']
      const segs: [number, number][][] = []
      let cur: [number, number][] = []
      for (let i = 0; i < geo.n; i++) {
        const v = s.values[i]
        if (v == null || (i > 0 && t[i] - t[i - 1] > gap)) { if (cur.length) segs.push(cur); cur = [] }
        if (v != null) cur.push([x(t[i]), y(v)])
      }
      if (cur.length) segs.push(cur)
      if (s.fill ?? si === 0) {
        const grd = g.createLinearGradient(0, pad.t, 0, pad.t + ph)
        grd.addColorStop(0, col + (dark ? '40' : '30'))
        grd.addColorStop(1, col + '00')
        g.fillStyle = grd
        for (const sg of segs) {
          if (sg.length < 2) continue
          g.beginPath(); g.moveTo(sg[0][0], pad.t + ph)
          for (const [px, py] of sg) g.lineTo(px, py)
          g.lineTo(sg[sg.length - 1][0], pad.t + ph); g.closePath(); g.fill()
        }
      }
      g.strokeStyle = col
      g.lineWidth = 2
      g.lineJoin = 'round'
      g.lineCap = 'round'
      for (const sg of segs) {
        g.beginPath()
        sg.forEach(([px, py], i) => (i ? g.lineTo(px, py) : g.moveTo(px, py)))
        g.stroke()
      }
    })
    // crosshair
    if (hover != null && hover < geo.n) {
      const xx = Math.round(x(t[hover])) + 0.5
      g.strokeStyle = dark ? 'rgba(255,255,255,0.35)' : 'rgba(0,0,0,0.3)'
      g.lineWidth = 1
      g.beginPath(); g.moveTo(xx, pad.t); g.lineTo(xx, pad.t + ph); g.stroke()
      for (const s of series) {
        const v = s.values[hover]
        if (v == null) continue
        g.fillStyle = SERIES[s.color][dark ? 'dark' : 'light']
        g.strokeStyle = surface
        g.lineWidth = 2
        g.beginPath(); g.arc(xx, y(v), 4.5, 0, Math.PI * 2); g.fill(); g.stroke()
      }
    }
  }, [geo, series, t, dark, hover, width, height, fmt])

  const onMove = (e: React.MouseEvent) => {
    if (!geo) return
    const r = (e.currentTarget as HTMLElement).getBoundingClientRect()
    const tt = geo.t0 + ((e.clientX - r.left - geo.left) / geo.pw) * (geo.t1 - geo.t0)
    let lo = 0, hi = geo.n - 1
    while (hi - lo > 1) { const m = (lo + hi) >> 1; if (t[m] < tt) lo = m; else hi = m }
    setHover(Math.abs(t[lo] - tt) < Math.abs(t[hi] - tt) ? lo : hi)
  }
  const last = (s: Series) => { for (let i = s.values.length - 1; i >= 0; i--) if (s.values[i] != null) return s.values[i] as number; return null }
  const tipLeft = geo && hover != null ? geo.x(t[hover]) : 0

  return (
    <div className={cn('min-w-0', className)}>
      {series.length > 1 && (
        <div className="mb-1 flex flex-wrap items-center gap-x-4 gap-y-1 text-[11px] text-gray-600">
          {series.map((s) => {
            const v = last(s)
            return (
              <span key={s.name} className="inline-flex items-center gap-1.5">
                <span aria-hidden className="inline-block h-2 w-3 rounded-sm" style={{ background: SERIES[s.color][dark ? 'dark' : 'light'] }} />
                {s.name}<b className="tabular-nums text-gray-900">{v == null ? '–' : fmt(v)}</b>
              </span>
            )
          })}
        </div>
      )}
      <div ref={wrap} className="relative" style={{ height }} onMouseMove={onMove} onMouseLeave={() => setHover(null)}>
        <canvas ref={canvas} style={{ width: '100%', height }} role="img"
          aria-label={`${series.map((s) => s.name).join(', ')}: latest ${series.map((s) => { const v = last(s); return v == null ? 'none' : fmt(v) }).join(', ')}`} />
        {!geo && <div className="absolute inset-0 grid place-items-center text-xs text-gray-400">{empty}</div>}
        {geo && hover != null && (
          <div className="pointer-events-none absolute top-1 z-10 min-w-[8.5rem] rounded-lg border border-border bg-surface/95 px-2.5 py-1.5 text-[11px] shadow-card backdrop-blur"
            style={tipLeft > width / 2 ? { right: width - tipLeft + 12 } : { left: tipLeft + 12 }}>
            <div className="mb-0.5 font-semibold text-gray-500">{new Date(t[hover] * 1000).toLocaleTimeString()}</div>
            {series.map((s) => (
              <div key={s.name} className="flex items-center gap-1.5 whitespace-nowrap">
                <span aria-hidden className="inline-block h-2 w-2 rounded-full" style={{ background: SERIES[s.color][dark ? 'dark' : 'light'] }} />
                <span className="text-gray-600">{s.name}</span>
                <b className="ms-auto ps-3 tabular-nums text-gray-900">{s.values[hover] == null ? '–' : fmt(s.values[hover] as number)}</b>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  )
}

/** Tiny trend line for cards: one series, soft fill, no axes. */
export function Spark({ values, color = 'blue', max, height = 34, className }: { values: (number | null)[]; color?: SeriesColor; max?: number; height?: number; className?: string }) {
  const dark = useDark()
  const [wrap, width] = useWidth<HTMLDivElement>()
  const canvas = useRef<HTMLCanvasElement>(null)
  useEffect(() => {
    const cv = canvas.current
    if (!cv || !width) return
    const dpr = window.devicePixelRatio || 1
    cv.width = width * dpr
    cv.height = height * dpr
    const g = cv.getContext('2d')
    if (!g) return
    g.setTransform(dpr, 0, 0, dpr, 0, 0)
    g.clearRect(0, 0, width, height)
    const vs = values.filter((v): v is number => v != null)
    if (vs.length < 2) return
    const top = max ?? (Math.max(...vs) * 1.15 || 1)
    const col = SERIES[color][dark ? 'dark' : 'light']
    const step = width / Math.max(1, values.length - 1)
    const pts: [number, number][] = []
    values.forEach((v, i) => { if (v != null) pts.push([i * step, height - 2 - (Math.min(v, top) / top) * (height - 4)]) })
    const grd = g.createLinearGradient(0, 0, 0, height)
    grd.addColorStop(0, col + '38')
    grd.addColorStop(1, col + '00')
    g.fillStyle = grd
    g.beginPath(); g.moveTo(pts[0][0], height)
    for (const [x, y] of pts) g.lineTo(x, y)
    g.lineTo(pts[pts.length - 1][0], height); g.closePath(); g.fill()
    g.strokeStyle = col
    g.lineWidth = 1.75
    g.lineJoin = 'round'
    g.beginPath()
    pts.forEach(([x, y], i) => (i ? g.lineTo(x, y) : g.moveTo(x, y)))
    g.stroke()
  }, [values, width, height, dark, color, max])
  return <div ref={wrap} className={cn('min-w-0', className)} style={{ height }}><canvas ref={canvas} aria-hidden style={{ width: '100%', height }} /></div>
}

/** Radial gauge for a percentage: status colour (with the number beside it, never colour alone). */
export function Ring({ value, label, sub, size = 74, warn = 75, crit = 90 }: { value: number | null | undefined; label: string; sub?: string; size?: number; warn?: number; crit?: number }) {
  const dark = useDark()
  const v = value == null ? null : Math.max(0, Math.min(100, value))
  const col = v == null ? '#9ca3af' : v >= crit ? '#dc3c3d' : v >= warn ? '#e09c00' : (dark ? '#338ced' : '#257de0')
  const r = size / 2 - 6, c = 2 * Math.PI * r
  return (
    <div className="flex min-w-0 flex-col items-center">
      <svg width={size} height={size} viewBox={`0 0 ${size} ${size}`} role="img" aria-label={`${label} ${v == null ? 'not available' : `${v.toFixed(0)} percent`}`}>
        <circle cx={size / 2} cy={size / 2} r={r} fill="none" stroke="currentColor" className="text-gray-200" strokeWidth={7} />
        {v != null && (
          <circle cx={size / 2} cy={size / 2} r={r} fill="none" stroke={col} strokeWidth={7} strokeLinecap="round"
            strokeDasharray={`${(v / 100) * c} ${c}`} transform={`rotate(-90 ${size / 2} ${size / 2})`} style={{ transition: 'stroke-dasharray .6s ease' }} />
        )}
        <text x="50%" y="50%" dominantBaseline="central" textAnchor="middle" className="fill-gray-900 text-[15px] font-extrabold tabular-nums">{v == null ? '–' : `${v.toFixed(0)}%`}</text>
      </svg>
      <div className="mt-0.5 text-[11px] font-bold uppercase tracking-wide text-gray-500">{label}</div>
      {sub && <div className="max-w-full truncate text-[10px] text-gray-400">{sub}</div>}
    </div>
  )
}
