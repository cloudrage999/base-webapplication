// Drawings on the pro chart. Anchors are stored as (time in ms, price), not as pixels or candle numbers, so a drawing stays on the
// same moment and price when the timeframe changes, the chart scrolls, or the page reloads. Saved per instrument in this browser.
import type { Candle } from '../candles'

export type Tool = 'cursor' | 'trend' | 'ray' | 'hline' | 'vline' | 'rect' | 'fib' | 'measure'
export type DrawingKind = Exclude<Tool, 'cursor' | 'measure'>
export interface Anchor { t: number; p: number }
export interface Drawing { id: string; kind: DrawingKind; a: Anchor; b: Anchor; color: string }

/** How many anchors each tool takes (one click for lines across the chart, two for the rest). */
export const ANCHORS: Record<Exclude<Tool, 'cursor'>, 1 | 2> = { trend: 2, ray: 2, hline: 1, vline: 1, rect: 2, fib: 2, measure: 2 }
export const FIB_LEVELS = [0, 0.236, 0.382, 0.5, 0.618, 0.786, 1]
export const DRAW_COLORS = ['#2962ff', '#f23645', '#089981', '#ff9800', '#9c27b0', '#787b86']

/** Fractional candle index of time `t`: exact on a candle, interpolated between two, extrapolated by `periodMs` past either end. */
export function timeToIndex(t: number, c: readonly Candle[], periodMs: number): number {
  const n = c.length
  if (n === 0) return 0
  if (t <= c[0].t) return (t - c[0].t) / periodMs
  if (t >= c[n - 1].t) return n - 1 + (t - c[n - 1].t) / periodMs
  let lo = 0, hi = n - 1
  while (hi - lo > 1) { const m = (lo + hi) >> 1; if (c[m].t <= t) lo = m; else hi = m }
  const span = c[hi].t - c[lo].t
  return lo + (span > 0 ? (t - c[lo].t) / span : 0)
}

/** Time of a fractional candle index (the inverse of timeToIndex). */
export function indexToTime(i: number, c: readonly Candle[], periodMs: number): number {
  const n = c.length
  if (n === 0) return Date.now()
  if (i <= 0) return c[0].t + i * periodMs
  if (i >= n - 1) return c[n - 1].t + (i - (n - 1)) * periodMs
  const lo = Math.floor(i), f = i - lo
  return c[lo].t + f * (c[lo + 1].t - c[lo].t)
}

const dist2 = (ax: number, ay: number, bx: number, by: number) => (ax - bx) ** 2 + (ay - by) ** 2

/** Distance from (px, py) to the segment a-b; `ray` extends it past b. */
export function distToSegment(px: number, py: number, ax: number, ay: number, bx: number, by: number, ray = false): number {
  const dx = bx - ax, dy = by - ay, len2 = dx * dx + dy * dy
  if (len2 === 0) return Math.sqrt(dist2(px, py, ax, ay))
  let t = ((px - ax) * dx + (py - ay) * dy) / len2
  t = ray ? Math.max(0, t) : Math.min(1, Math.max(0, t))
  return Math.sqrt(dist2(px, py, ax + t * dx, ay + t * dy))
}

export interface Projected { ax: number; ay: number; bx: number; by: number }
export type Hit = { id: string; part: 'a' | 'b' | 'body' }

/** What the pointer at (x, y) is on: an anchor handle first (to reshape), then the drawing itself (to move). */
export function hitTest(ds: readonly Drawing[], project: (d: Drawing) => Projected, x: number, y: number, w: number, tol = 6): Hit | null {
  for (let k = ds.length - 1; k >= 0; k--) {                 // newest on top
    const d = ds[k], q = project(d)
    if (d.kind !== 'vline' && d.kind !== 'hline') {
      if (dist2(x, y, q.ax, q.ay) <= (tol + 2) ** 2) return { id: d.id, part: 'a' }
      if (dist2(x, y, q.bx, q.by) <= (tol + 2) ** 2) return { id: d.id, part: 'b' }
    }
    let on = false
    switch (d.kind) {
      case 'trend': on = distToSegment(x, y, q.ax, q.ay, q.bx, q.by) <= tol; break
      case 'ray': on = distToSegment(x, y, q.ax, q.ay, q.bx, q.by, true) <= tol; break
      case 'hline': on = Math.abs(y - q.ay) <= tol && x >= 0 && x <= w; break
      case 'vline': on = Math.abs(x - q.ax) <= tol; break
      case 'rect': {
        const x0 = Math.min(q.ax, q.bx), x1 = Math.max(q.ax, q.bx), y0 = Math.min(q.ay, q.by), y1 = Math.max(q.ay, q.by)
        on = x >= x0 - tol && x <= x1 + tol && y >= y0 - tol && y <= y1 + tol
        break
      }
      case 'fib': {
        const x0 = Math.min(q.ax, q.bx), x1 = Math.max(q.ax, q.bx, x0 + 40)
        on = x >= x0 - tol && x <= x1 + tol && FIB_LEVELS.some((f) => Math.abs(y - (q.by + (q.ay - q.by) * f)) <= tol)
        break
      }
    }
    if (on) return { id: d.id, part: 'body' }
  }
  return null
}

/** Move a whole drawing by (dt ms, dp price). */
export const moved = (d: Drawing, dt: number, dp: number): Drawing => ({ ...d, a: { t: d.a.t + dt, p: d.a.p + dp }, b: { t: d.b.t + dt, p: d.b.p + dp } })

// ---- persistence -----------------------------------------------------------------------------------------------------------------

const KEY = 'ms.prochart.drawings.v1:'
const MAX_PER_INSTRUMENT = 200

function valid(d: unknown): d is Drawing {
  if (!d || typeof d !== 'object') return false
  const x = d as Drawing
  const ok = (a: Anchor) => a && Number.isFinite(a.t) && Number.isFinite(a.p)
  return typeof x.id === 'string' && ['trend', 'ray', 'hline', 'vline', 'rect', 'fib'].includes(x.kind) && ok(x.a) && ok(x.b) && typeof x.color === 'string' && /^#[0-9a-f]{6}$/i.test(x.color)
}

/** Drawings saved for `isin` in this browser; anything malformed (an old version, a hand edit) is dropped, never thrown. */
export function loadDrawings(isin: string | undefined): Drawing[] {
  if (!isin) return []
  try {
    const raw = localStorage.getItem(KEY + isin)
    const arr: unknown = raw ? JSON.parse(raw) : []
    return Array.isArray(arr) ? arr.filter(valid).slice(-MAX_PER_INSTRUMENT) : []
  } catch { return [] }
}

export function saveDrawings(isin: string | undefined, ds: readonly Drawing[]): void {
  if (!isin) return
  try {
    if (ds.length) localStorage.setItem(KEY + isin, JSON.stringify(ds.slice(-MAX_PER_INSTRUMENT)))
    else localStorage.removeItem(KEY + isin)
  } catch { /* storage full or blocked: drawings stay for this visit only */ }
}

export const newId = (): string => Math.random().toString(36).slice(2, 10) + Date.now().toString(36).slice(-4)
