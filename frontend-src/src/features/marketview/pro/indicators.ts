// Technical indicators for the pro chart. Pure functions over candle arrays: each returns one value per candle (NaN where the
// indicator is not defined yet), so the chart can index them by candle and draw only the visible stretch.
import type { Candle } from '../candles'

export type Series = Float64Array

const nanArray = (n: number) => new Float64Array(n).fill(NaN)

/** Simple moving average of closes over `len` candles. */
export function sma(c: readonly Candle[], len: number, src: (k: Candle) => number = (k) => k.c): Series {
  const out = nanArray(c.length)
  let sum = 0
  for (let i = 0; i < c.length; i++) {
    sum += src(c[i])
    if (i >= len) sum -= src(c[i - len])
    if (i >= len - 1) out[i] = sum / len
  }
  return out
}

/** Exponential moving average of closes; seeded with the SMA of the first `len` candles (TradingView's convention). */
export function ema(c: readonly Candle[], len: number, src: (k: Candle) => number = (k) => k.c): Series {
  return emaOf(Float64Array.from(c, src), len)
}

function emaOf(v: ArrayLike<number>, len: number): Series {
  const out = nanArray(v.length), k = 2 / (len + 1)
  let seed = 0, seen = 0, prev = NaN
  for (let i = 0; i < v.length; i++) {
    const x = v[i]
    if (Number.isNaN(x)) continue
    if (seen < len) {
      seed += x; seen++
      if (seen === len) { prev = seed / len; out[i] = prev }
      continue
    }
    prev = x * k + prev * (1 - k)
    out[i] = prev
  }
  return out
}

/** Bollinger bands: middle = SMA(len), upper/lower = middle ± mult × population standard deviation. */
export function bollinger(c: readonly Candle[], len = 20, mult = 2): { mid: Series; up: Series; lo: Series } {
  const mid = sma(c, len), up = nanArray(c.length), lo = nanArray(c.length)
  for (let i = len - 1; i < c.length; i++) {
    let s = 0
    for (let j = i - len + 1; j <= i; j++) { const d = c[j].c - mid[i]; s += d * d }
    const sd = Math.sqrt(s / len)
    up[i] = mid[i] + mult * sd; lo[i] = mid[i] - mult * sd
  }
  return { mid, up, lo }
}

/** Volume-weighted average price of the typical price, over everything loaded. Candles without volume weigh by trade count,
 *  and with neither (a flat filler candle) they do not move it. */
export function vwap(c: readonly Candle[]): Series {
  const out = nanArray(c.length)
  let pv = 0, vol = 0
  for (let i = 0; i < c.length; i++) {
    const k = c[i], w = volumeOf(k)
    if (w > 0) { pv += ((k.h + k.l + k.c) / 3) * w; vol += w }
    if (vol > 0) out[i] = pv / vol
  }
  return out
}

// traded quantity only (NSC_TTRAN.QNGTRAN summed per candle): a candle built from order-book samples has no volume, and counting its
// samples instead drew every bar the same height
export const volumeOf = (k: Candle): number => (k.v != null && Number.isFinite(Number(k.v)) ? Number(k.v) : 0)

/** Wilder's RSI of closes (0..100). */
export function rsi(c: readonly Candle[], len = 14): Series {
  const out = nanArray(c.length)
  let g = 0, l = 0
  for (let i = 1; i < c.length; i++) {
    const d = c[i].c - c[i - 1].c, up = d > 0 ? d : 0, dn = d < 0 ? -d : 0
    if (i <= len) {
      g += up; l += dn
      if (i === len) { g /= len; l /= len; out[i] = l === 0 ? (g === 0 ? 50 : 100) : 100 - 100 / (1 + g / l) }
      continue
    }
    g = (g * (len - 1) + up) / len; l = (l * (len - 1) + dn) / len
    out[i] = l === 0 ? (g === 0 ? 50 : 100) : 100 - 100 / (1 + g / l)
  }
  return out
}

/** MACD(fast, slow, signal): line = EMA(fast) − EMA(slow), signal = EMA(signal) of the line, histogram = line − signal. */
export function macd(c: readonly Candle[], fast = 12, slow = 26, signal = 9): { line: Series; signal: Series; hist: Series } {
  const f = ema(c, fast), s = ema(c, slow), line = nanArray(c.length)
  for (let i = 0; i < c.length; i++) line[i] = f[i] - s[i]
  const sig = emaOf(line, signal), hist = nanArray(c.length)
  for (let i = 0; i < c.length; i++) hist[i] = line[i] - sig[i]
  return { line, signal: sig, hist }
}

/** Heikin-Ashi candles: smoothed bodies that make the trend easier to see. */
export function heikinAshi(c: readonly Candle[]): Candle[] {
  const out: Candle[] = []
  for (let i = 0; i < c.length; i++) {
    const k = c[i], close = (k.o + k.h + k.l + k.c) / 4
    const open = i === 0 ? (k.o + k.c) / 2 : (out[i - 1].o + out[i - 1].c) / 2
    out.push({ ...k, o: open, c: close, h: Math.max(k.h, open, close), l: Math.min(k.l, open, close) })
  }
  return out
}
