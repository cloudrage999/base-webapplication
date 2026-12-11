// Canvas renderer of the pro chart. One call draws a whole frame from plain data; it touches only the candles on screen, draws them in a
// handful of batched paths (one per colour and part), and aligns 1-px lines to the device pixel grid so they stay sharp at any zoom.
import type { Candle } from '../candles'
import { FIB_LEVELS, type Anchor, type Drawing, timeToIndex } from './drawings'
import { type Series, volumeOf } from './indicators'
import { type PriceRange, type TimeView, decimalsFor, fitRange, indexToX, priceTicks, priceToY, timeLabelStepMs, visibleRange } from './scale'

export type ChartType = 'candles' | 'hollow' | 'bars' | 'line' | 'area' | 'heikin'
export type PaneId = 'price' | 'rsi' | 'macd'
export interface Pane { id: PaneId; top: number; h: number }
export interface Theme { up: string; down: string; text: string; muted: string; grid: string; border: string; accent: string; surface: string; font: string }
export interface Indicators { sma20?: Series; ema50?: Series; bb?: { mid: Series; up: Series; lo: Series }; vwap?: Series; rsi?: Series; macd?: { line: Series; signal: Series; hist: Series } }
export interface Frame {
  W: number; H: number; dpr: number; plotW: number; axisH: number; theme: Theme
  candles: readonly Candle[]; raw: readonly Candle[]; ind: Indicators; volume: boolean; type: ChartType
  view: TimeView; panes: readonly Pane[]; manual: Partial<Record<PaneId, PriceRange | null>>; log: boolean
  drawings: readonly Drawing[]; selected: string | null; preview: Drawing | null; measure: { a: Anchor; b: Anchor } | null
  cross: { x: number; y: number } | null; periodMs: number; title: string
}
/** What the frame resolved, for the pointer code: each pane's price range and the candle under the crosshair. */
export interface Resolved { ranges: Partial<Record<PaneId, PriceRange>>; hover: number | null; decimals: number }

export const SMA_COLOR = '#f59e0b', EMA_COLOR = '#2962ff', BB_COLOR = '#9c27b0', VWAP_COLOR = '#ec4899', MACD_COLOR = '#2962ff', SIGNAL_COLOR = '#ff6d00', RSI_COLOR = '#7e57c2'

const fmtCache = new Map<number, Intl.NumberFormat>()
export function fmtNum(v: number, dec: number): string {
  let f = fmtCache.get(dec)
  if (!f) { f = new Intl.NumberFormat(undefined, { minimumFractionDigits: dec, maximumFractionDigits: dec }); fmtCache.set(dec, f) }
  return f.format(v)
}
const compactNum = (v: number) => (v >= 1e9 ? `${(v / 1e9).toFixed(2)}B` : v >= 1e6 ? `${(v / 1e6).toFixed(2)}M` : v >= 1e3 ? `${(v / 1e3).toFixed(1)}K` : `${Math.round(v)}`)
const pad2 = (n: number) => String(n).padStart(2, '0')
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']
const DAYS = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat']
export function fmtTime(t: number, periodMs: number, full = false): string {
  const d = new Date(t), hm = `${pad2(d.getHours())}:${pad2(d.getMinutes())}`, s = periodMs < 60_000 ? `:${pad2(d.getSeconds())}` : ''
  if (full) return `${DAYS[d.getDay()]} ${d.getDate()} ${MONTHS[d.getMonth()]} ${hm}${s}`
  if (periodMs >= 86_400_000) return `${d.getDate()} ${MONTHS[d.getMonth()]}`
  return hm + s
}

/** Range that fits everything a pane shows in the visible candles. */
function autoRange(f: Frame, pane: PaneId, from: number, to: number): PriceRange | null {
  let lo = Infinity, hi = -Infinity
  const take = (v: number) => { if (Number.isFinite(v)) { if (v < lo) lo = v; if (v > hi) hi = v } }
  if (pane === 'price') {
    for (let i = from; i <= to; i++) {
      const k = f.candles[i]
      if (f.type === 'line' || f.type === 'area') take(k.c); else { take(k.h); take(k.l) }
      if (f.ind.sma20) take(f.ind.sma20[i])
      if (f.ind.ema50) take(f.ind.ema50[i])
      if (f.ind.vwap) take(f.ind.vwap[i])
      if (f.ind.bb) { take(f.ind.bb.up[i]); take(f.ind.bb.lo[i]) }
    }
    return fitRange(lo, hi, 0.08)
  }
  if (pane === 'rsi') return { lo: 0, hi: 100 }
  const m = f.ind.macd
  if (!m) return null
  for (let i = from; i <= to; i++) { take(m.line[i]); take(m.signal[i]); take(m.hist[i]) }
  if (lo === Infinity) return { lo: -1, hi: 1 }
  const a = Math.max(Math.abs(lo), Math.abs(hi)) || 1
  return { lo: -a * 1.1, hi: a * 1.1 }
}

export function render(ctx: CanvasRenderingContext2D, f: Frame): Resolved {
  const { W, H, dpr, plotW, axisH, theme: T } = f
  const crisp = (v: number) => (Math.round(v * dpr) + 0.5) / dpr
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
  ctx.clearRect(0, 0, W, H)
  ctx.font = `11px ${T.font}`
  ctx.textBaseline = 'middle'
  const n = f.candles.length
  const vr = visibleRange(n, plotW, f.view)
  const out: Resolved = { ranges: {}, hover: null, decimals: 2 }
  const X = (i: number) => indexToX(i, n, plotW, f.view)

  // hover candle (crosshair, else the newest) drives the legend
  if (f.cross && n) {
    const i = Math.round(n - 1 + f.view.rightOffset + 0.5 - (plotW - f.cross.x) / f.view.spacing)
    out.hover = Math.min(n - 1, Math.max(0, i))
  }

  // ---- time grid + axis labels -------------------------------------------------------------------------------------------------
  ctx.strokeStyle = T.grid; ctx.lineWidth = 1 / dpr
  // labels on round local clock times: 07:00, 07:05 … (a day step starts at local midnight)
  const stepMs = timeLabelStepMs(f.periodMs, f.view.spacing)
  const labels: { x: number; t: number }[] = []
  if (vr) {
    ctx.beginPath()
    for (let i = vr.from; i <= vr.to; i++) {
      const k = f.candles[i], local = k.t - new Date(k.t).getTimezoneOffset() * 60_000
      if (local % stepMs !== 0) continue
      const x = crisp(X(i)); if (x < 0 || x > plotW) continue
      ctx.moveTo(x, 0); ctx.lineTo(x, H - axisH); labels.push({ x, t: k.t })
    }
    ctx.stroke()
  }

  // ---- panes ---------------------------------------------------------------------------------------------------------------------
  for (const pane of f.panes) {
    const man = f.manual[pane.id]
    const range = man ?? (vr ? autoRange(f, pane.id, vr.from, vr.to) : null) ?? { lo: 0, hi: 1 }
    out.ranges[pane.id] = range
    const top = pane.top, h = pane.h, log = pane.id === 'price' && f.log
    const Y = (p: number) => priceToY(p, range, top + 4, h - 8, log)
    const ticks = priceTicks(range, h, pane.id === 'price' ? 52 : 34)
    const step = ticks.length > 1 ? ticks[1] - ticks[0] : (range.hi - range.lo) / 4
    const dec = decimalsFor(step)
    if (pane.id === 'price') out.decimals = Math.max(dec, decimalsFor((range.hi - range.lo) / 400))

    ctx.save()
    ctx.beginPath(); ctx.rect(0, top, plotW, h); ctx.clip()
    // horizontal grid
    ctx.strokeStyle = T.grid; ctx.lineWidth = 1 / dpr; ctx.beginPath()
    for (const v of ticks) { const y = crisp(Y(v)); ctx.moveTo(0, y); ctx.lineTo(plotW, y) }
    ctx.stroke()
    if (vr) {
      if (pane.id === 'price') drawPrice(ctx, f, vr.from, vr.to, X, Y, crisp, top, h)
      else if (pane.id === 'rsi') drawRsi(ctx, f, vr.from, vr.to, X, Y, crisp)
      else drawMacd(ctx, f, vr.from, vr.to, X, Y, crisp)
    }
    if (pane.id === 'price') drawDrawings(ctx, f, X, Y, range, top, h)
    ctx.restore()

    // price axis
    ctx.fillStyle = T.muted; ctx.textAlign = 'left'
    const tagY = pane.id === 'price' && n ? Y(f.raw[n - 1]?.c ?? f.candles[n - 1].c) : pane.id === 'rsi' && f.ind.rsi && n ? Y(f.ind.rsi[n - 1]) : NaN
    for (const v of ticks) { const y = Y(v); if (y > top + 6 && y < top + h - 6 && !(Math.abs(y - tagY) < 14)) ctx.fillText(fmtNum(v, dec), plotW + 6, y) }
    // last value tag
    if (pane.id === 'price' && n) {
      const k = f.candles[n - 1], up = k.c >= k.o, y = Y(f.raw[n - 1]?.c ?? k.c)
      if (y >= top && y <= top + h) {
        ctx.strokeStyle = up ? T.up : T.down; ctx.setLineDash([2, 3]); ctx.beginPath(); ctx.moveTo(0, crisp(y)); ctx.lineTo(plotW, crisp(y)); ctx.stroke(); ctx.setLineDash([])
        tag(ctx, plotW, y, fmtNum(f.raw[n - 1]?.c ?? k.c, out.decimals), up ? T.up : T.down, '#fff', W - plotW)
      }
    }
    if (pane.id === 'rsi' && f.ind.rsi && n) { const v = f.ind.rsi[n - 1]; if (Number.isFinite(v)) tag(ctx, plotW, Y(v), v.toFixed(1), RSI_COLOR, '#fff', W - plotW) }
    // separator above a sub-pane
    if (pane.top > 0) { ctx.strokeStyle = T.border; ctx.lineWidth = 1; ctx.beginPath(); ctx.moveTo(0, crisp(top)); ctx.lineTo(W, crisp(top)); ctx.stroke() }
    legend(ctx, f, pane, out.hover ?? n - 1, out.decimals)
    // crosshair price label
    if (f.cross && f.cross.y >= top && f.cross.y < top + h) {
      const p = yPrice(f.cross.y, range, top, h, log)
      tag(ctx, plotW, f.cross.y, fmtNum(p, pane.id === 'price' ? out.decimals : 2), T.text, T.surface, W - plotW)
    }
  }

  // axis borders
  ctx.strokeStyle = T.border; ctx.lineWidth = 1 / dpr; ctx.beginPath()
  ctx.moveTo(crisp(plotW), 0); ctx.lineTo(crisp(plotW), H); ctx.moveTo(0, crisp(H - axisH)); ctx.lineTo(W, crisp(H - axisH)); ctx.stroke()
  // time labels: skip any that would overlap the previous one
  ctx.fillStyle = T.muted; ctx.textAlign = 'center'
  let lastRight = -Infinity, lastDay = -1
  for (const l of labels) {
    const d = new Date(l.t), day = d.getDate()
    const text = f.periodMs < 86_400_000 && lastDay !== -1 && day !== lastDay ? `${day} ${MONTHS[d.getMonth()]}` : fmtTime(l.t, stepMs)   // a label step of a minute or more needs no seconds
    const w = ctx.measureText(text).width
    if (l.x - w / 2 < lastRight + 8 || l.x + w / 2 > plotW) continue
    ctx.fillText(text, l.x, H - axisH / 2); lastRight = l.x + w / 2; lastDay = day
  }

  // crosshair
  if (f.cross && f.cross.x <= plotW && f.cross.y < H - axisH) {
    const cx = out.hover != null ? X(out.hover) : f.cross.x
    ctx.strokeStyle = T.muted; ctx.lineWidth = 1 / dpr; ctx.setLineDash([4, 4]); ctx.beginPath()
    ctx.moveTo(crisp(cx), 0); ctx.lineTo(crisp(cx), H - axisH); ctx.moveTo(0, crisp(f.cross.y)); ctx.lineTo(plotW, crisp(f.cross.y)); ctx.stroke(); ctx.setLineDash([])
    if (out.hover != null) {
      const text = fmtTime(f.candles[out.hover].t, f.periodMs, true), w = ctx.measureText(text).width + 12
      const x0 = Math.min(plotW - w, Math.max(0, cx - w / 2))
      ctx.fillStyle = T.text; roundRect(ctx, x0, H - axisH + 3, w, axisH - 6, 3); ctx.fill()
      ctx.fillStyle = T.surface; ctx.textAlign = 'center'; ctx.fillText(text, x0 + w / 2, H - axisH / 2)
    }
  }
  if (!n) { ctx.fillStyle = T.muted; ctx.textAlign = 'center'; ctx.font = `13px ${T.font}`; ctx.fillText('Candles appear once a price has been seen. Keep live updates on.', plotW / 2, (H - axisH) / 2) }
  return out
}

function yPrice(y: number, r: PriceRange, top: number, h: number, log: boolean): number {
  const f = (top + 4 + h - 8 - y) / (h - 8 || 1)
  if (log && r.lo > 0) { const a = Math.log(r.lo), b = Math.log(r.hi); return Math.exp(a + f * (b - a)) }
  return r.lo + f * (r.hi - r.lo)
}
export { yPrice as paneYToPrice }

function roundRect(ctx: CanvasRenderingContext2D, x: number, y: number, w: number, h: number, r: number) {
  ctx.beginPath(); ctx.moveTo(x + r, y); ctx.arcTo(x + w, y, x + w, y + h, r); ctx.arcTo(x + w, y + h, x, y + h, r); ctx.arcTo(x, y + h, x, y, r); ctx.arcTo(x, y, x + w, y, r); ctx.closePath()
}
/** Text colour that reads on `bg`: dark on a light tag (light greens in dark mode), white on a dark one. */
export function inkOn(bg: string, light = '#ffffff', dark = '#0b1020'): string {
  const m = /^rgba?\(([\d.]+)[ ,]+([\d.]+)[ ,]+([\d.]+)/.exec(bg) ?? (/^#([0-9a-f]{6})$/i.exec(bg) ? null : null)
  let r: number, g: number, b: number
  if (m) { r = +m[1]; g = +m[2]; b = +m[3] } else { const h = /^#([0-9a-f]{6})$/i.exec(bg); if (!h) return light; const v = parseInt(h[1], 16); r = v >> 16; g = (v >> 8) & 255; b = v & 255 }
  const lin = (c: number) => { c /= 255; return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4 }
  const L = 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b)
  return L > 0.4 ? dark : light
}
function tag(ctx: CanvasRenderingContext2D, x: number, y: number, text: string, bg: string, fg: string, w: number) {
  ctx.fillStyle = bg; roundRect(ctx, x + 1, y - 9, w - 3, 18, 3); ctx.fill()
  ctx.fillStyle = fg === '#fff' ? inkOn(bg) : fg; ctx.textAlign = 'left'; ctx.fillText(text, x + 6, y)
}

function line(ctx: CanvasRenderingContext2D, s: Series, from: number, to: number, X: (i: number) => number, Y: (v: number) => number, color: string, width = 1.5) {
  ctx.strokeStyle = color; ctx.lineWidth = width; ctx.beginPath()
  let pen = false
  for (let i = from; i <= to; i++) {
    const v = s[i]
    if (!Number.isFinite(v)) { pen = false; continue }
    if (pen) ctx.lineTo(X(i), Y(v)); else { ctx.moveTo(X(i), Y(v)); pen = true }
  }
  ctx.stroke()
}

function drawPrice(ctx: CanvasRenderingContext2D, f: Frame, from: number, to: number, X: (i: number) => number, Y: (v: number) => number, crisp: (v: number) => number, top: number, h: number) {
  const T = f.theme, sp = f.view.spacing, c = f.candles
  // volume: the bottom fifth of the price pane, scaled to the biggest visible bar
  if (f.volume) {
    let vmax = 0
    for (let i = from; i <= to; i++) vmax = Math.max(vmax, volumeOf(f.raw[i] ?? c[i]))
    if (vmax > 0) {
      const vh = h * 0.2, bw = Math.max(1, sp * 0.7)
      for (const up of [true, false]) {
        ctx.fillStyle = up ? T.up : T.down; ctx.globalAlpha = 0.28; ctx.beginPath()
        for (let i = from; i <= to; i++) {
          const k = c[i]; if ((k.c >= k.o) !== up) continue
          const v = volumeOf(f.raw[i] ?? k); if (v <= 0) continue
          const bh = Math.max(1, (v / vmax) * vh); ctx.rect(X(i) - bw / 2, top + h - bh, bw, bh)
        }
        ctx.fill()
      }
      ctx.globalAlpha = 1
    }
  }
  if (f.ind.bb) {
    const b = f.ind.bb
    ctx.fillStyle = BB_COLOR; ctx.globalAlpha = 0.07; ctx.beginPath()
    let started = false
    for (let i = from; i <= to; i++) if (Number.isFinite(b.up[i])) { if (started) ctx.lineTo(X(i), Y(b.up[i])); else { ctx.moveTo(X(i), Y(b.up[i])); started = true } }
    for (let i = to; i >= from; i--) if (Number.isFinite(b.lo[i])) ctx.lineTo(X(i), Y(b.lo[i]))
    if (started) ctx.fill()
    ctx.globalAlpha = 1
    line(ctx, b.up, from, to, X, Y, BB_COLOR, 1); line(ctx, b.lo, from, to, X, Y, BB_COLOR, 1); line(ctx, b.mid, from, to, X, Y, BB_COLOR, 1)
  }

  if (f.type === 'line' || f.type === 'area') {
    const color = T.accent
    if (f.type === 'area') {
      const g = ctx.createLinearGradient(0, top, 0, top + h); g.addColorStop(0, hexA(color, 0.35)); g.addColorStop(1, hexA(color, 0.02))
      ctx.fillStyle = g; ctx.beginPath(); ctx.moveTo(X(from), top + h)
      for (let i = from; i <= to; i++) ctx.lineTo(X(i), Y(c[i].c))
      ctx.lineTo(X(to), top + h); ctx.closePath(); ctx.fill()
    }
    ctx.strokeStyle = color; ctx.lineWidth = 2; ctx.lineJoin = 'round'; ctx.beginPath()
    for (let i = from; i <= to; i++) { if (i === from) ctx.moveTo(X(i), Y(c[i].c)); else ctx.lineTo(X(i), Y(c[i].c)) }
    ctx.stroke()
  } else if (f.type === 'bars') {
    const tick = Math.max(1, Math.min(6, sp * 0.35))
    ctx.lineWidth = Math.max(1, Math.min(2, sp / 8))
    for (const up of [true, false]) {
      ctx.strokeStyle = up ? T.up : T.down; ctx.beginPath()
      for (let i = from; i <= to; i++) {
        const k = c[i]; if ((k.c >= k.o) !== up) continue
        const x = crisp(X(i)); ctx.moveTo(x, Y(k.h)); ctx.lineTo(x, Y(k.l)); ctx.moveTo(x - tick, Y(k.o)); ctx.lineTo(x, Y(k.o)); ctx.moveTo(x, Y(k.c)); ctx.lineTo(x + tick, Y(k.c))
      }
      ctx.stroke()
    }
  } else {
    const bw = Math.max(1, Math.round(sp * 0.72)), hollow = f.type === 'hollow'
    for (const up of [true, false]) {
      const col = up ? T.up : T.down
      // wicks
      ctx.strokeStyle = col; ctx.lineWidth = 1; ctx.beginPath()
      for (let i = from; i <= to; i++) { const k = c[i]; if ((k.c >= k.o) !== up) continue; const x = crisp(X(i)); ctx.moveTo(x, Y(k.h)); ctx.lineTo(x, Y(k.l)) }
      ctx.stroke()
      // bodies (at least 1 px tall so a doji is visible)
      ctx.beginPath()
      for (let i = from; i <= to; i++) {
        const k = c[i]; if ((k.c >= k.o) !== up) continue
        const y0 = Y(Math.max(k.o, k.c)), y1 = Y(Math.min(k.o, k.c)), x = Math.round(X(i) - bw / 2)
        ctx.rect(x, Math.round(y0), bw, Math.max(1, Math.round(y1 - y0)))
      }
      if (hollow && up && bw > 2) { ctx.fillStyle = T.surface; ctx.fill(); ctx.stroke() } else { ctx.fillStyle = col; ctx.fill() }
    }
  }
  if (f.ind.vwap) line(ctx, f.ind.vwap, from, to, X, Y, VWAP_COLOR, 1.5)
  if (f.ind.sma20) line(ctx, f.ind.sma20, from, to, X, Y, SMA_COLOR, 1.5)
  if (f.ind.ema50) line(ctx, f.ind.ema50, from, to, X, Y, EMA_COLOR, 1.5)
}

function drawRsi(ctx: CanvasRenderingContext2D, f: Frame, from: number, to: number, X: (i: number) => number, Y: (v: number) => number, crisp: (v: number) => number) {
  const s = f.ind.rsi; if (!s) return
  const T = f.theme
  ctx.fillStyle = hexA(RSI_COLOR, 0.08); ctx.fillRect(0, Y(70), 100000, Y(30) - Y(70))
  ctx.strokeStyle = T.muted; ctx.lineWidth = 1; ctx.setLineDash([3, 3]); ctx.beginPath()
  for (const v of [30, 70]) { ctx.moveTo(0, crisp(Y(v))); ctx.lineTo(100000, crisp(Y(v))) }
  ctx.stroke(); ctx.setLineDash([])
  line(ctx, s, from, to, X, Y, RSI_COLOR, 1.5)
}

function drawMacd(ctx: CanvasRenderingContext2D, f: Frame, from: number, to: number, X: (i: number) => number, Y: (v: number) => number, crisp: (v: number) => number) {
  const m = f.ind.macd; if (!m) return
  const T = f.theme, bw = Math.max(1, f.view.spacing * 0.6), y0 = Y(0)
  for (const up of [true, false]) {
    ctx.fillStyle = up ? T.up : T.down; ctx.globalAlpha = 0.55; ctx.beginPath()
    for (let i = from; i <= to; i++) { const v = m.hist[i]; if (!Number.isFinite(v) || (v >= 0) !== up) continue; const y = Y(v); ctx.rect(X(i) - bw / 2, Math.min(y, y0), bw, Math.max(1, Math.abs(y - y0))) }
    ctx.fill()
  }
  ctx.globalAlpha = 1
  ctx.strokeStyle = T.grid; ctx.beginPath(); ctx.moveTo(0, crisp(y0)); ctx.lineTo(100000, crisp(y0)); ctx.stroke()
  line(ctx, m.line, from, to, X, Y, MACD_COLOR, 1.5); line(ctx, m.signal, from, to, X, Y, SIGNAL_COLOR, 1.5)
}

function drawDrawings(ctx: CanvasRenderingContext2D, f: Frame, X: (i: number) => number, Y: (v: number) => number, range: PriceRange, top: number, h: number) {
  const n = f.candles.length
  const px = (a: Anchor) => ({ x: X(timeToIndex(a.t, f.candles, f.periodMs)), y: Y(a.p) })
  const all = f.preview ? [...f.drawings, f.preview] : f.drawings
  const dec = decimalsFor((range.hi - range.lo) / 400)
  ctx.lineWidth = 1.5
  for (const d of all) {
    const A = px(d.a), B = px(d.b), sel = d.id === f.selected || d === f.preview
    ctx.strokeStyle = d.color; ctx.fillStyle = d.color; ctx.lineWidth = sel ? 2 : 1.5
    ctx.beginPath()
    switch (d.kind) {
      case 'trend': ctx.moveTo(A.x, A.y); ctx.lineTo(B.x, B.y); ctx.stroke(); break
      case 'ray': {
        const dx = B.x - A.x, dy = B.y - A.y, k = dx === 0 && dy === 0 ? 0 : 100000 / Math.hypot(dx, dy)
        ctx.moveTo(A.x, A.y); ctx.lineTo(A.x + dx * k, A.y + dy * k); ctx.stroke(); break
      }
      case 'hline': {
        ctx.moveTo(0, A.y); ctx.lineTo(f.plotW, A.y); ctx.stroke()
        const t = fmtNum(d.a.p, dec), w = ctx.measureText(t).width + 10
        ctx.globalAlpha = 0.9; roundRect(ctx, f.plotW - w - 4, A.y - 9, w, 18, 3); ctx.fill(); ctx.globalAlpha = 1
        ctx.fillStyle = inkOn(d.color); ctx.textAlign = 'left'; ctx.fillText(t, f.plotW - w + 1, A.y); break
      }
      case 'vline': ctx.moveTo(A.x, top); ctx.lineTo(A.x, top + h); ctx.stroke(); break
      case 'rect': {
        ctx.globalAlpha = 0.12; ctx.fillRect(Math.min(A.x, B.x), Math.min(A.y, B.y), Math.abs(B.x - A.x), Math.abs(B.y - A.y)); ctx.globalAlpha = 1
        ctx.strokeRect(Math.min(A.x, B.x), Math.min(A.y, B.y), Math.abs(B.x - A.x), Math.abs(B.y - A.y)); break
      }
      case 'fib': {
        const x0 = Math.min(A.x, B.x), x1 = Math.max(A.x, B.x, x0 + 40)
        ctx.textAlign = 'left'
        FIB_LEVELS.forEach((lv, i) => {
          const p = d.b.p + (d.a.p - d.b.p) * lv, y = Y(p)
          if (i > 0) { const yp = Y(d.b.p + (d.a.p - d.b.p) * FIB_LEVELS[i - 1]); ctx.globalAlpha = 0.06 + (i % 2) * 0.04; ctx.fillRect(x0, Math.min(y, yp), x1 - x0, Math.abs(y - yp)); ctx.globalAlpha = 1 }
          ctx.beginPath(); ctx.moveTo(x0, y); ctx.lineTo(x1, y); ctx.stroke()
          ctx.fillText(`${lv} (${fmtNum(p, dec)})`, x0 + 4, y - 7)
        })
        ctx.setLineDash([3, 3]); ctx.beginPath(); ctx.moveTo(A.x, A.y); ctx.lineTo(B.x, B.y); ctx.stroke(); ctx.setLineDash([])
        break
      }
    }
    if (sel && d.kind !== 'hline' && d.kind !== 'vline') for (const q of [A, B]) { ctx.fillStyle = f.theme.surface; ctx.beginPath(); ctx.arc(q.x, q.y, 4.5, 0, Math.PI * 2); ctx.fill(); ctx.stroke() }
    if (sel && (d.kind === 'hline' || d.kind === 'vline')) { const q = d.kind === 'hline' ? { x: f.plotW / 2, y: A.y } : { x: A.x, y: top + h / 2 }; ctx.fillStyle = f.theme.surface; ctx.beginPath(); ctx.arc(q.x, q.y, 4.5, 0, Math.PI * 2); ctx.fill(); ctx.stroke() }
  }
  // measure: change, percent, candles and time between two points
  if (f.measure && n) {
    const A = px(f.measure.a), B = px(f.measure.b), dp = f.measure.b.p - f.measure.a.p, up = dp >= 0
    const col = up ? f.theme.up : f.theme.down
    ctx.fillStyle = col; ctx.globalAlpha = 0.14; ctx.fillRect(Math.min(A.x, B.x), Math.min(A.y, B.y), Math.abs(B.x - A.x), Math.abs(B.y - A.y)); ctx.globalAlpha = 1
    ctx.strokeStyle = col; ctx.lineWidth = 1; ctx.beginPath(); ctx.moveTo(A.x, A.y); ctx.lineTo(B.x, B.y); ctx.stroke()
    const bars = Math.round(timeToIndex(f.measure.b.t, f.candles, f.periodMs) - timeToIndex(f.measure.a.t, f.candles, f.periodMs))
    const ms = Math.abs(f.measure.b.t - f.measure.a.t), dur = ms >= 3_600_000 ? `${(ms / 3_600_000).toFixed(1)} h` : ms >= 60_000 ? `${Math.round(ms / 60_000)} min` : `${Math.round(ms / 1000)} s`
    const pct = f.measure.a.p !== 0 ? (dp / f.measure.a.p) * 100 : 0
    const l1 = `${up ? '+' : ''}${fmtNum(dp, dec)} (${up ? '+' : ''}${pct.toFixed(2)}%)`, l2 = `${bars} candles · ${dur}`
    const w = Math.max(ctx.measureText(l1).width, ctx.measureText(l2).width) + 16, bx = (A.x + B.x) / 2 - w / 2, by = up ? Math.min(A.y, B.y) - 44 : Math.max(A.y, B.y) + 6
    ctx.fillStyle = col; roundRect(ctx, bx, by, w, 38, 4); ctx.fill()
    ctx.fillStyle = inkOn(col); ctx.textAlign = 'center'; ctx.fillText(l1, bx + w / 2, by + 12); ctx.fillText(l2, bx + w / 2, by + 27)
  }
}

function legend(ctx: CanvasRenderingContext2D, f: Frame, pane: Pane, i: number, dec: number) {
  if (i < 0 || !f.candles.length) return
  const T = f.theme, y = pane.top + 12
  let x = 8
  const put = (text: string, color: string, bold = false) => { ctx.font = `${bold ? '600 ' : ''}11px ${T.font}`; ctx.fillStyle = color; ctx.textAlign = 'left'; ctx.fillText(text, x, y + rowY); x += ctx.measureText(text).width + 6 }
  let rowY = 0
  const backdrop = (w: number) => { ctx.fillStyle = T.surface; ctx.globalAlpha = 0.75; ctx.fillRect(4, y + rowY - 8, w, 16); ctx.globalAlpha = 1 }
  if (pane.id === 'price') {
    const k = f.candles[i], r = f.raw[i] ?? k, prev = f.raw[i - 1], col = k.c >= k.o ? T.up : T.down
    const chg = prev ? r.c - prev.c : 0, pct = prev && prev.c ? (chg / prev.c) * 100 : 0
    backdrop(Math.min(f.plotW - 8, 560))
    put(f.title, T.text, true)
    put('O', T.muted); put(fmtNum(k.o, dec), col); put('H', T.muted); put(fmtNum(k.h, dec), col); put('L', T.muted); put(fmtNum(k.l, dec), col); put('C', T.muted); put(fmtNum(k.c, dec), col)
    if (prev) put(`${chg >= 0 ? '+' : ''}${fmtNum(chg, dec)} (${chg >= 0 ? '+' : ''}${pct.toFixed(2)}%)`, chg >= 0 ? T.up : T.down)
    if (f.volume) { const v = volumeOf(r); if (v > 0) { put('Vol', T.muted); put(compactNum(v), T.text) } }
    rowY = 16; x = 8
    const parts: [string, Series | undefined, string][] = [['SMA 20', f.ind.sma20, SMA_COLOR], ['EMA 50', f.ind.ema50, EMA_COLOR], ['VWAP', f.ind.vwap, VWAP_COLOR], ['BB 20 2', f.ind.bb?.mid, BB_COLOR]]
    const shown = parts.filter((p) => p[1])
    if (shown.length) { backdrop(Math.min(f.plotW - 8, 120 * shown.length)); for (const [name, s, color] of shown) { const v = s![i]; put(name, color, true); put(Number.isFinite(v) ? fmtNum(v, dec) : '–', color) } }
  } else if (pane.id === 'rsi' && f.ind.rsi) {
    const v = f.ind.rsi[i]; backdrop(110); put('RSI 14', RSI_COLOR, true); put(Number.isFinite(v) ? v.toFixed(2) : '–', RSI_COLOR)
  } else if (pane.id === 'macd' && f.ind.macd) {
    const m = f.ind.macd, d = Math.max(2, dec)
    backdrop(260); put('MACD 12 26 9', T.text, true)
    for (const [s, c] of [[m.line, MACD_COLOR], [m.signal, SIGNAL_COLOR], [m.hist, m.hist[i] >= 0 ? T.up : T.down]] as [Series, string][]) put(Number.isFinite(s[i]) ? fmtNum(s[i], d) : '–', c)
  }
}

function hexA(color: string, a: number): string {
  const m = /^#([0-9a-f]{6})$/i.exec(color)
  if (m) { const v = parseInt(m[1], 16); return `rgba(${v >> 16},${(v >> 8) & 255},${v & 255},${a})` }
  const r = /^rgb\(([\d.]+)[ ,]+([\d.]+)[ ,]+([\d.]+)\)$/.exec(color)
  return r ? `rgba(${r[1]},${r[2]},${r[3]},${a})` : color
}
