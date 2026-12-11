// Time and price scales of the pro chart, TradingView-style.
//
// Time is indexed by candle ("logical index"), so a gap in trading takes no room. The view is two numbers: `spacing` (pixels per
// candle) and `rightOffset` (how many candle widths of empty space sit right of the newest candle; negative = the newest candle is
// off-screen to the right). Following the live edge means keeping rightOffset where it was while new candles arrive.
// Each pane has its own price scale: automatic (fit what is visible) or manual (a [lo, hi] the user stretched or dragged).

export interface TimeView { spacing: number; rightOffset: number }
export interface PriceRange { lo: number; hi: number }

export const MIN_SPACING = 1.5
export const MAX_SPACING = 60
export const DEFAULT_SPACING = 8
export const DEFAULT_RIGHT_OFFSET = 4

/** x (CSS px, plot-relative) of the centre of candle `i`, for `n` candles in a plot `w` wide. */
export const indexToX = (i: number, n: number, w: number, v: TimeView): number => w - (n - 1 - i + v.rightOffset + 0.5) * v.spacing

/** The (fractional) candle index under x. */
export const xToIndex = (x: number, n: number, w: number, v: TimeView): number => n - 1 + v.rightOffset + 0.5 - (w - x) / v.spacing

/** First and last candle index with any part inside the plot (clamped to the data), or null when none is. */
export function visibleRange(n: number, w: number, v: TimeView): { from: number; to: number } | null {
  if (n === 0) return null
  const from = Math.max(0, Math.floor(xToIndex(0, n, w, v)) - 1)
  const to = Math.min(n - 1, Math.ceil(xToIndex(w, n, w, v)) + 1)
  return from > to ? null : { from, to }
}

export const clampSpacing = (s: number): number => Math.min(MAX_SPACING, Math.max(MIN_SPACING, s))

/** Keep at least a few candles on screen whatever the scroll: the user can never lose the chart entirely. */
export function clampOffset(v: TimeView, n: number, w: number): TimeView {
  const keep = Math.min(5, Math.max(1, n))
  const maxOff = w / v.spacing - keep          // newest candle still `keep` candles in from the left edge
  const minOff = -(n - keep)                    // oldest candle still `keep` candles in from the right edge
  return { spacing: v.spacing, rightOffset: Math.min(maxOff, Math.max(minOff, v.rightOffset)) }
}

/** Zoom the time scale by `k` keeping the candle under `x` where it is (wheel / pinch / keyboard). */
export function zoomAt(v: TimeView, k: number, x: number, n: number, w: number): TimeView {
  const spacing = clampSpacing(v.spacing * k)
  if (spacing === v.spacing) return v
  const anchor = xToIndex(x, n, w, v)
  // solve indexToX(anchor) == x for rightOffset with the new spacing
  const rightOffset = (w - x) / spacing - (n - 1 - anchor) - 0.5
  return clampOffset({ spacing, rightOffset }, n, w)
}

/** Pan by `dx` pixels (positive = drag to the right = look further back). */
export const panBy = (v: TimeView, dx: number, n: number, w: number): TimeView => clampOffset({ spacing: v.spacing, rightOffset: v.rightOffset - dx / v.spacing }, n, w)

/** Whether the newest candle is on screen: then new candles keep the chart at the live edge. */
export const atLiveEdge = (v: TimeView, w: number): boolean => v.rightOffset >= -0.5 && v.rightOffset <= w / v.spacing

// ---- price ---------------------------------------------------------------------------------------------------------------------

export const priceToY = (p: number, r: PriceRange, top: number, h: number, log = false): number => {
  if (log && r.lo > 0 && p > 0) { const a = Math.log(r.lo), b = Math.log(r.hi); return top + h - ((Math.log(p) - a) / (b - a || 1)) * h }
  return top + h - ((p - r.lo) / (r.hi - r.lo || 1)) * h
}
export const yToPrice = (y: number, r: PriceRange, top: number, h: number, log = false): number => {
  const f = (top + h - y) / (h || 1)
  if (log && r.lo > 0) { const a = Math.log(r.lo), b = Math.log(r.hi); return Math.exp(a + f * (b - a)) }
  return r.lo + f * (r.hi - r.lo)
}

/** Fit a range around values with a margin, never zero-height (a flat price still gets a sensible band). */
export function fitRange(lo: number, hi: number, margin = 0.08): PriceRange | null {
  if (!Number.isFinite(lo) || !Number.isFinite(hi)) return null
  if (hi - lo < Math.abs(hi) * 1e-9 || hi === lo) { const pad = Math.abs(hi) * 0.005 || 1; return { lo: lo - pad, hi: hi + pad } }
  const pad = (hi - lo) * margin
  return { lo: lo - pad, hi: hi + pad }
}

/** Stretch a range around its middle by `k` (>1 = zoom out): dragging the price axis. */
export function stretch(r: PriceRange, k: number): PriceRange {
  const mid = (r.lo + r.hi) / 2, half = ((r.hi - r.lo) / 2) * Math.min(20, Math.max(0.05, k))
  return { lo: mid - half, hi: mid + half }
}

/** "Nice" tick values (1-2-5 steps) inside [lo, hi], about `px / spacingPx` of them. */
export function priceTicks(r: PriceRange, px: number, spacingPx = 48): number[] {
  const n = Math.max(2, Math.floor(px / spacingPx))
  const raw = (r.hi - r.lo) / n
  if (!(raw > 0) || !Number.isFinite(raw)) return []
  const mag = 10 ** Math.floor(Math.log10(raw)), f = raw / mag
  const step = (f <= 1 ? 1 : f <= 2 ? 2 : f <= 5 ? 5 : 10) * mag
  const out: number[] = []
  for (let v = Math.ceil(r.lo / step) * step; v <= r.hi + step * 1e-9 && out.length < 200; v += step) out.push(Math.abs(v) < step * 1e-9 ? 0 : v)
  return out
}

/** Decimals that show the tick step without noise. */
export function decimalsFor(step: number): number {
  if (!(step > 0)) return 2
  return Math.min(8, Math.max(0, -Math.floor(Math.log10(step) + 1e-9)))
}

const LABEL_STEPS_S = [1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600, 7200, 10800, 14400, 21600, 43200, 86400, 172800, 604800]

/** Time between time-axis labels: the smallest round clock step (1 s … 1 week) that is a whole number of candles and leaves
 *  labels at least `minPx` apart. Labels then fall on round times (07:00, 07:05 …), as on TradingView. */
export function timeLabelStepMs(periodMs: number, spacing: number, minPx = 90): number {
  for (const s of LABEL_STEPS_S) {
    const ms = s * 1000
    if (ms < periodMs || ms % periodMs !== 0) continue
    if ((ms / periodMs) * spacing >= minPx) return ms
  }
  return Math.max(periodMs, Math.ceil(minPx / spacing) * periodMs)
}
