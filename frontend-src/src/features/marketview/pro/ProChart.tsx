import { useQuery } from '@tanstack/react-query'
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import {
  Camera, ChevronsRight, Crosshair, Eraser, Layers, Magnet, Minus, MousePointer2, MoveUpRight, RectangleHorizontal, Rows3, Ruler,
  SeparatorVertical, Trash2, TrendingUp,
} from 'lucide-react'
import { apiFetch } from '@/lib/api'
import { useChartBox } from '@/lib/chartBox'
import { buildCandles, type Candle } from '../candles'
import { useNow } from '../chartKit'
import { liveSince, type Snap } from '../history'
import { ANCHORS, DRAW_COLORS, type Anchor, type Drawing, type DrawingKind, type Hit, type Tool, hitTest, indexToTime, loadDrawings, moved, newId, saveDrawings, timeToIndex } from './drawings'
import { bollinger, ema, heikinAshi, macd, rsi, sma, vwap } from './indicators'
import { type ChartType, type Frame, type Indicators, type Pane, type PaneId, type Resolved, type Theme, paneYToPrice, render } from './render'
import { DEFAULT_RIGHT_OFFSET, DEFAULT_SPACING, type PriceRange, type TimeView, atLiveEdge, clampOffset, panBy, stretch, xToIndex, zoomAt, indexToX } from './scale'

// A TradingView-style chart: candles (or bars, line, area, Heikin-Ashi) with volume, overlays and indicator panes, a crosshair,
// drawing tools, and the gestures traders expect: wheel to zoom at the pointer, drag to pan, drag the price axis to stretch it
// vertically, drag the time axis to stretch it horizontally, double-click either axis to reset it. Drawn on one canvas, and only the
// candles that are on screen.

export const PERIODS: [string, number][] = [['1s', 1], ['5s', 5], ['15s', 15], ['30s', 30], ['1m', 60], ['5m', 300], ['15m', 900], ['30m', 1800], ['1h', 3600]]
const TYPES: [ChartType, string][] = [['candles', 'Candles'], ['hollow', 'Hollow candles'], ['bars', 'Bars'], ['line', 'Line'], ['area', 'Area'], ['heikin', 'Heikin-Ashi']]
const STUDIES: [string, string][] = [['volume', 'Volume'], ['sma20', 'SMA 20'], ['ema50', 'EMA 50'], ['bb', 'Bollinger 20, 2'], ['vwap', 'VWAP'], ['rsi', 'RSI 14 (pane)'], ['macd', 'MACD 12 26 9 (pane)']]
const TOOLS: { id: Tool; label: string; key?: string; Icon: typeof Crosshair }[] = [
  { id: 'cursor', label: 'Cursor: select, move and pan', key: 'Esc', Icon: MousePointer2 },
  { id: 'trend', label: 'Trend line', key: 'Alt+T', Icon: TrendingUp },
  { id: 'ray', label: 'Ray', key: 'Alt+Y', Icon: MoveUpRight },
  { id: 'hline', label: 'Horizontal line', key: 'Alt+H', Icon: Minus },
  { id: 'vline', label: 'Vertical line', key: 'Alt+V', Icon: SeparatorVertical },
  { id: 'rect', label: 'Rectangle', key: 'Alt+R', Icon: RectangleHorizontal },
  { id: 'fib', label: 'Fibonacci retracement', key: 'Alt+F', Icon: Rows3 },
  { id: 'measure', label: 'Measure: price change, % and time between two points', key: 'Alt+M', Icon: Ruler },
]
const TOOL_KEYS: Record<string, Tool> = { t: 'trend', y: 'ray', h: 'hline', v: 'vline', r: 'rect', f: 'fib', m: 'measure' }
const AXIS_W = 72, AXIS_H = 26, H_NORMAL = 470
const MAX_LIMIT = 2000

type Drag =
  | { kind: 'pan'; x: number; y: number; view: TimeView; pane: PaneId; range: PriceRange; vertical: boolean }
  | { kind: 'yscale'; y: number; pane: PaneId; range: PriceRange }
  | { kind: 'xscale'; x: number; view: TimeView }
  | { kind: 'resize'; y: number; pane: PaneId; h0: number; prevH0: number; prev: PaneId | null }
  | { kind: 'move'; hit: Hit; start: Anchor; orig: Drawing; moved: boolean }
  | { kind: 'draw'; x: number; y: number }
  | { kind: 'measure' }
  | { kind: 'pinch'; dist: number; view: TimeView; cx: number }

/** A chart preference kept in this browser (like TradingView's layout): read once, validated, written on change. */
function usePref<T>(key: string, initial: T, ok: (v: unknown) => boolean) {
  const [v, setV] = useState<T>(() => {
    try { const raw = localStorage.getItem(key); if (raw != null) { const x: unknown = JSON.parse(raw); if (ok(x)) return x as T } } catch { /* blocked or malformed */ }
    return initial
  })
  useEffect(() => { try { localStorage.setItem(key, JSON.stringify(v)) } catch { /* full or blocked: kept for this visit */ } }, [key, v])
  return [v, setV] as const
}
const isNum = (lo: number, hi: number) => (v: unknown) => typeof v === 'number' && Number.isInteger(v) && v >= lo && v <= hi
const isBool = (v: unknown) => typeof v === 'boolean'

function readTheme(el: HTMLElement): Theme {
  const cs = getComputedStyle(el), v = (n: string) => cs.getPropertyValue(n).trim()
  const rgb = (n: string, fb: string) => (v(n) ? `rgb(${v(n).split(/[ ,]+/).join(',')})` : fb)
  return {
    up: rgb('--st-accepted', '#089981'), down: rgb('--st-rejected', '#f23645'), text: v('--foreground') || cs.color, muted: v('--chart-text') || '#64748b',
    grid: v('--chart-grid') || 'rgba(100,116,139,.18)', border: v('--border') || '#d6dcfa', accent: rgb('--fill-primary', '#2962ff'), surface: rgb('--surface', '#ffffff'),
    font: cs.fontFamily || 'system-ui, sans-serif',
  }
}

function layoutPanes(H: number, studies: readonly string[], heights: Record<string, number>): Pane[] {
  const avail = H - AXIS_H
  const subs = (['rsi', 'macd'] as PaneId[]).filter((s) => studies.includes(s))
  const sizes = subs.map((s) => Math.max(60, Math.min(avail * 0.4, heights[s] ?? avail * 0.2)))
  const priceH = Math.max(120, avail - sizes.reduce((a, b) => a + b, 0))
  const panes: Pane[] = [{ id: 'price', top: 0, h: priceH }]
  let top = priceH
  subs.forEach((s, i) => { panes.push({ id: s, top, h: sizes[i] }); top += sizes[i] })
  return panes
}

export function ProChart({ snaps, isin }: { snaps: Snap[]; isin?: string }) {
  const box = useChartBox(900, H_NORMAL)
  const wrapRef = useRef<HTMLDivElement>(null)
  const canvasRef = useRef<HTMLCanvasElement>(null)
  const [width, setWidth] = useState(900)
  const W = Math.max(320, width)
  const plotW = W - AXIS_W

  const [pi, setPi] = usePref('ms.prochart.period', 2, isNum(0, PERIODS.length - 1))
  const [type, setType] = usePref<ChartType>('ms.prochart.type', 'candles', (v) => TYPES.some((t) => t[0] === v))
  const [studies, setStudies] = usePref<string[]>('ms.prochart.studies', ['volume', 'sma20'], (v) => Array.isArray(v) && v.every((x) => STUDIES.some((q) => q[0] === x)))
  const [log, setLog] = usePref('ms.prochart.log', false, isBool)
  const [magnet, setMagnet] = usePref('ms.prochart.magnet', true, isBool)
  const [paneH, setPaneH] = usePref<Record<string, number>>('ms.prochart.paneHeights', {}, (v) => !!v && typeof v === 'object' && Object.values(v as object).every((x) => typeof x === 'number' && x > 0 && x < 5000))
  const [tool, setTool] = useState<Tool>('cursor')
  const [color, setColor] = usePref('ms.prochart.color', DRAW_COLORS[0], (v) => DRAW_COLORS.includes(v as string))
  const [drawings, setDrawings] = useState<Drawing[]>(() => loadDrawings(isin))
  const [selected, setSelected] = useState<string | null>(null)
  const [menu, setMenu] = useState(false)
  const [confirmClear, setConfirmClear] = useState(false)
  const [live, setLive] = useState(true)
  const [limit, setLimit] = useState(500)
  const nSub = studies.filter((x) => x === 'rsi' || x === 'macd').length
  const H = box.full ? Math.max(320, box.H - 40) : H_NORMAL + nSub * 120
  const safePi = Math.min(PERIODS.length - 1, Math.max(0, Number(pi) || 0))
  const periodS = PERIODS[safePi][1], p = periodS * 1000

  // ---- data ----------------------------------------------------------------------------------------------------------------------
  const server = useQuery({
    queryKey: ['mv-candles', isin, periodS, limit], enabled: !!isin, staleTime: 0, placeholderData: (prev) => prev,
    refetchInterval: periodS <= 5 ? 1000 : periodS <= 15 ? 2000 : 5000,
    queryFn: () => apiFetch<{ candles: Candle[]; source?: string }>(`/api/market/candles?isin=${encodeURIComponent(isin ?? '')}&period_s=${periodS}&limit=${limit}`),
  })
  const now = useNow()
  const fromTrades = server.data?.source === 'trades'
  const raw = useMemo(() => (fromTrades
    ? buildCandles(server.data?.candles ?? [], [], null, p, now, MAX_LIMIT)
    : buildCandles(server.data?.candles ?? [], snaps, isin ? liveSince(isin) : null, p, now, MAX_LIMIT)), [snaps, p, server.data, now, isin, fromTrades])
  const candles = useMemo(() => (type === 'heikin' ? heikinAshi(raw) : raw), [raw, type])
  const ind = useMemo<Indicators>(() => ({
    sma20: studies.includes('sma20') ? sma(raw, 20) : undefined,
    ema50: studies.includes('ema50') ? ema(raw, 50) : undefined,
    bb: studies.includes('bb') ? bollinger(raw, 20, 2) : undefined,
    vwap: studies.includes('vwap') ? vwap(raw) : undefined,
    rsi: studies.includes('rsi') ? rsi(raw, 14) : undefined,
    macd: studies.includes('macd') ? macd(raw) : undefined,
  }), [raw, studies])
  const panes = useMemo(() => layoutPanes(H, studies, paneH), [H, studies, paneH])

  // ---- view state (refs: changes every pointer move, never re-renders React) ---------------------------------------------------
  const view = useRef<TimeView>({ spacing: DEFAULT_SPACING, rightOffset: DEFAULT_RIGHT_OFFSET })
  const manual = useRef<Partial<Record<PaneId, PriceRange | null>>>({})
  const resolved = useRef<Resolved>({ ranges: {}, hover: null, decimals: 2 })
  const cross = useRef<{ x: number; y: number } | null>(null)
  const drag = useRef<Drag | null>(null)
  const pending = useRef<Anchor | null>(null)          // first anchor of a two-click drawing
  const preview = useRef<Drawing | null>(null)
  const measure = useRef<{ a: Anchor; b: Anchor } | null>(null)
  const pointers = useRef(new Map<number, { x: number; y: number }>())
  const theme = useRef<Theme | null>(null)
  const raf = useRef(0)
  const newest = useRef<{ t: number; n: number }>({ t: 0, n: 0 })
  const loadMore = useRef<() => void>(() => {})

  const st = useRef({ candles, raw, ind, panes, W, H, plotW, type, studies, log, drawings, selected, tool, magnet, p, color, isin })
  st.current = { candles, raw, ind, panes, W, H, plotW, type, studies, log, drawings, selected, tool, magnet, p, color, isin }

  const draw = useCallback(() => {
    raf.current = 0
    const cv = canvasRef.current, s = st.current
    if (!cv) return
    const ctx = cv.getContext('2d'); if (!ctx) return
    const dpr = Math.min(3, window.devicePixelRatio || 1)
    const pw = Math.round(s.W * dpr), ph = Math.round(s.H * dpr)
    if (cv.width !== pw || cv.height !== ph) { cv.width = pw; cv.height = ph }
    if (!theme.current) theme.current = readTheme(cv)
    const tf = PERIODS.find((x) => x[1] * 1000 === s.p)?.[0] ?? ''
    const f: Frame = {
      W: s.W, H: s.H, dpr, plotW: s.plotW, axisH: AXIS_H, theme: theme.current, candles: s.candles, raw: s.raw, ind: s.ind,
      volume: s.studies.includes('volume'), type: s.type, view: view.current, panes: s.panes, manual: manual.current, log: s.log,
      drawings: s.drawings, selected: s.selected, preview: preview.current, measure: measure.current, cross: cross.current, periodMs: s.p,
      title: `${s.isin ?? ''} · ${tf}`,
    }
    resolved.current = render(ctx, f)
  }, [])
  const invalidate = useCallback(() => { if (!raf.current) raf.current = requestAnimationFrame(draw) }, [draw])
  useEffect(() => () => { cancelAnimationFrame(raf.current); raf.current = 0 }, [])   // clear the handle too, or a remount (StrictMode) never draws again
  const syncLive = useCallback(() => { const l = atLiveEdge(view.current, st.current.plotW); setLive((x) => (x === l ? x : l)) }, [])

  // width follows the card; theme follows light/dark switches
  useLayoutEffect(() => {
    const el = wrapRef.current; if (!el) return
    const ro = new ResizeObserver(() => setWidth(Math.round(el.clientWidth)))
    ro.observe(el); setWidth(Math.round(el.clientWidth))
    const mo = new MutationObserver(() => { theme.current = null; invalidate() })
    mo.observe(document.documentElement, { attributes: true, attributeFilter: ['class', 'data-theme', 'style'] })
    return () => { ro.disconnect(); mo.disconnect() }
  }, [invalidate])

  // new instrument or timeframe: fresh view, auto price scale, drawings of that instrument
  useEffect(() => {
    view.current = { spacing: DEFAULT_SPACING, rightOffset: DEFAULT_RIGHT_OFFSET }; manual.current = {}; newest.current = { t: 0, n: 0 }
    setLimit(500); setLive(true); pending.current = null; preview.current = null; measure.current = null
  }, [isin, periodS])
  useEffect(() => { setDrawings(loadDrawings(isin)); setSelected(null) }, [isin])
  useEffect(() => { saveDrawings(isin, drawings) }, [isin, drawings])

  // new candles: at the live edge the chart follows them; scrolled back, the candles you are looking at stay where they are
  useEffect(() => {
    const n = raw.length, t = n ? raw[n - 1].t : 0, prev = newest.current
    if (prev.n && t > prev.t && !atLiveEdge(view.current, plotW)) {
      let added = 0
      for (let i = n - 1; i >= 0 && raw[i].t > prev.t; i--) added++
      view.current = clampOffset({ ...view.current, rightOffset: view.current.rightOffset - added }, n, plotW)
    }
    newest.current = { t, n }
    loadMore.current()          // still at the oldest candle after a batch arrived: fetch the next one
    invalidate()
  }, [raw, plotW, invalidate])
  useEffect(() => { invalidate() }, [candles, ind, panes, W, H, type, log, drawings, selected, studies, invalidate])

  // scrolled to the oldest loaded candle: ask the server for more history (up to its 2,000-candle limit)
  const maybeLoadMore = useCallback(() => {
    const s = st.current
    if (limit >= MAX_LIMIT || server.isFetching || (server.data?.candles?.length ?? 0) < limit) return
    if (xToIndex(0, s.candles.length, s.plotW, view.current) < 10) setLimit((l) => Math.min(MAX_LIMIT, l * 2))
  }, [limit, server.isFetching, server.data])
  loadMore.current = maybeLoadMore

  // ---- pointer helpers -----------------------------------------------------------------------------------------------------------
  const paneAt = (y: number): Pane => { const ps = st.current.panes; return ps.find((q) => y >= q.top && y < q.top + q.h) ?? ps[ps.length - 1] }
  const toAnchor = useCallback((x: number, y: number, snap: boolean): Anchor => {
    const s = st.current, pane = s.panes[0], r = resolved.current.ranges.price ?? { lo: 0, hi: 1 }
    let idx = xToIndex(x, s.candles.length, s.plotW, view.current)
    let price = paneYToPrice(y, r, pane.top, pane.h, s.log)
    if (snap && s.candles.length) {
      idx = Math.round(idx)
      const k = s.candles[Math.min(s.candles.length - 1, Math.max(0, idx))]
      if (k && idx >= 0 && idx < s.candles.length) {
        const best = [k.o, k.h, k.l, k.c].reduce((a, b) => (Math.abs(b - price) < Math.abs(a - price) ? b : a))
        const yb = paneYToPrice(y + 14, r, pane.top, pane.h, s.log)            // snap only when within ~14 px
        if (Math.abs(best - price) <= Math.abs(price - yb)) price = best
      }
    }
    return { t: indexToTime(idx, s.candles, s.p), p: price }
  }, [])
  const project = useCallback((d: Drawing) => {
    const s = st.current, pane = s.panes[0], r = resolved.current.ranges.price ?? { lo: 0, hi: 1 }
    const X = (a: Anchor) => indexToX(timeToIndex(a.t, s.candles, s.p), s.candles.length, s.plotW, view.current)
    const Y = (a: Anchor) => pane.top + 4 + (pane.h - 8) - ((s.log && r.lo > 0 ? (Math.log(a.p) - Math.log(r.lo)) / (Math.log(r.hi) - Math.log(r.lo) || 1) : (a.p - r.lo) / (r.hi - r.lo || 1)) * (pane.h - 8))
    return { ax: X(d.a), ay: Y(d.a), bx: X(d.b), by: Y(d.b) }
  }, [])
  const finishDrawing = useCallback((a: Anchor, b: Anchor, kind: DrawingKind) => {
    const d: Drawing = { id: newId(), kind, a, b, color: st.current.color }
    setDrawings((ds) => [...ds, d]); setSelected(d.id); setTool('cursor')
    pending.current = null; preview.current = null
  }, [])

  // ---- pointer + wheel + keyboard ------------------------------------------------------------------------------------------------
  useEffect(() => {
    const cv = canvasRef.current; if (!cv) return
    const pos = (e: { clientX: number; clientY: number }) => { const r = cv.getBoundingClientRect(); return { x: e.clientX - r.left, y: e.clientY - r.top } }
    const region = (x: number, y: number) => (y >= st.current.H - AXIS_H ? (x >= st.current.plotW ? 'corner' : 'time') : x >= st.current.plotW ? 'price' : 'plot')
    const sepAt = (y: number) => st.current.panes.find((q) => q.top > 0 && Math.abs(y - q.top) <= 4) ?? null
    const rangeOf = (id: PaneId) => manual.current[id] ?? resolved.current.ranges[id] ?? { lo: 0, hi: 1 }
    const setCursor = (c: string) => { if (cv.style.cursor !== c) cv.style.cursor = c }

    const hover = (x: number, y: number) => {
      const s = st.current, reg = region(x, y)
      if (drag.current) return
      if (reg === 'price') return setCursor('ns-resize')
      if (reg === 'time') return setCursor('ew-resize')
      if (reg === 'plot' && sepAt(y)) return setCursor('row-resize')
      if (s.tool !== 'cursor') return setCursor('crosshair')
      const h = reg === 'plot' && paneAt(y).id === 'price' ? hitTest(s.drawings, project, x, y, s.plotW) : null
      setCursor(h ? (h.part === 'body' ? 'move' : 'grab') : 'crosshair')
    }

    const down = (e: PointerEvent) => {
      if (e.button !== 0 && e.pointerType === 'mouse') return
      cv.focus({ preventScroll: true })
      const { x, y } = pos(e), s = st.current, reg = region(x, y)
      pointers.current.set(e.pointerId, { x, y })
      cv.setPointerCapture(e.pointerId)
      if (pointers.current.size === 2) {                           // two fingers: pinch to zoom
        const [a, b] = [...pointers.current.values()]
        drag.current = { kind: 'pinch', dist: Math.hypot(a.x - b.x, a.y - b.y), view: view.current, cx: (a.x + b.x) / 2 }
        return
      }
      if (reg === 'price') { const pane = paneAt(y); drag.current = { kind: 'yscale', y, pane: pane.id, range: rangeOf(pane.id) }; return }
      if (reg === 'time') { drag.current = { kind: 'xscale', x, view: view.current }; return }
      if (reg === 'corner') return
      const sep = sepAt(y)
      if (sep) {
        const i = s.panes.indexOf(sep), prev = i > 1 ? s.panes[i - 1] : null
        drag.current = { kind: 'resize', y, pane: sep.id, h0: sep.h, prevH0: prev?.h ?? 0, prev: prev?.id ?? null }
        return
      }
      const pane = paneAt(y)
      if (s.tool !== 'cursor' && pane.id === 'price') {
        const a = toAnchor(x, y, s.magnet)
        if (s.tool === 'measure') { measure.current = { a, b: a }; drag.current = { kind: 'measure' }; invalidate(); return }
        const kind = s.tool as DrawingKind
        if (ANCHORS[kind] === 1) { finishDrawing(a, a, kind); return }
        if (pending.current) { finishDrawing(pending.current, a, kind); return }   // second click of click-click drawing
        pending.current = a
        preview.current = { id: '__preview', kind, a, b: a, color: s.color }
        drag.current = { kind: 'draw', x, y }
        invalidate(); return
      }
      if (pane.id === 'price') {
        const h = hitTest(s.drawings, project, x, y, s.plotW)
        if (h) {
          const d = s.drawings.find((q) => q.id === h.id)!
          setSelected(h.id)
          drag.current = { kind: 'move', hit: h, start: toAnchor(x, y, false), orig: d, moved: false }
          return
        }
      }
      if (s.selected) setSelected(null)
      if (measure.current) { measure.current = null; invalidate() }
      drag.current = { kind: 'pan', x, y, view: view.current, pane: pane.id, range: rangeOf(pane.id), vertical: false }
      setCursor('grabbing')
    }

    const move = (e: PointerEvent) => {
      const { x, y } = pos(e), s = st.current, d = drag.current
      if (pointers.current.has(e.pointerId)) pointers.current.set(e.pointerId, { x, y })
      cross.current = region(x, y) === 'plot' ? { x, y } : null
      if (!d) { hover(x, y); if (pending.current && preview.current) preview.current = { ...preview.current, b: toAnchor(x, y, s.magnet) }; invalidate(); return }
      const n = s.candles.length
      switch (d.kind) {
        case 'pinch': {
          if (pointers.current.size < 2) break
          const [a, b] = [...pointers.current.values()], dist = Math.hypot(a.x - b.x, a.y - b.y)
          if (d.dist > 0) view.current = zoomAt(d.view, dist / d.dist, d.cx, n, s.plotW)
          break
        }
        case 'pan': {
          view.current = panBy(d.view, x - d.x, n, s.plotW)
          // dragging the chart up or down turns the automatic price scale off for that pane (TradingView behaviour)
          const pane = s.panes.find((q) => q.id === d.pane)!
          if (!d.vertical && Math.abs(y - d.y) > 12 && Math.abs(y - d.y) > Math.abs(x - d.x) * 0.6) d.vertical = true
          if (d.vertical || manual.current[d.pane]) {
            const span = d.range.hi - d.range.lo, dp = ((y - d.y) / Math.max(1, pane.h - 8)) * span
            manual.current[d.pane] = { lo: d.range.lo + dp, hi: d.range.hi + dp }
          }
          maybeLoadMore()
          break
        }
        case 'yscale': {
          const k = Math.exp((y - d.y) / 120)              // drag down = squeeze candles, up = stretch them
          manual.current[d.pane] = stretch(d.range, k)
          break
        }
        case 'xscale': {
          view.current = zoomAt(d.view, Math.exp((x - d.x) / 150), s.plotW, n, s.plotW)   // anchored at the right edge
          maybeLoadMore()
          break
        }
        case 'resize': {
          const dy = y - d.y, h = Math.max(60, Math.min(s.H * 0.45, d.h0 - dy))
          setPaneH((ph) => {
            const out = { ...ph, [d.pane]: h }
            if (d.prev) out[d.prev] = Math.max(60, d.prevH0 + (d.h0 - h))
            return out
          })
          break
        }
        case 'move': {
          const a = toAnchor(x, y, false), dt = a.t - d.start.t, dp = a.p - d.start.p
          d.moved = true
          const next = d.hit.part === 'body' ? moved(d.orig, dt, dp)
            : { ...d.orig, [d.hit.part]: toAnchor(x, y, s.magnet) }
          setDrawings((ds) => ds.map((q) => (q.id === d.orig.id ? next : q)))
          break
        }
        case 'draw': {
          if (preview.current) preview.current = { ...preview.current, b: toAnchor(x, y, s.magnet) }
          break
        }
        case 'measure': {
          if (measure.current) measure.current = { ...measure.current, b: toAnchor(x, y, s.magnet) }
          break
        }
      }
      invalidate()
    }

    const up = (e: PointerEvent) => {
      const { x, y } = pos(e), d = drag.current
      pointers.current.delete(e.pointerId)
      if (cv.hasPointerCapture(e.pointerId)) cv.releasePointerCapture(e.pointerId)
      if (d?.kind === 'draw' && preview.current && Math.hypot(x - d.x, y - d.y) > 5) finishDrawing(pending.current!, preview.current.b, preview.current.kind)
      if (d?.kind === 'measure') setTool('cursor')                       // the measure stays until the next click
      drag.current = pointers.current.size ? drag.current : null
      if (d?.kind === 'pinch' && pointers.current.size === 1) drag.current = null
      hover(x, y); syncLive(); invalidate()
    }

    const leave = () => { cross.current = null; invalidate() }

    const wheel = (e: WheelEvent) => {
      e.preventDefault()
      const { x, y } = pos(e), s = st.current, reg = region(x, y), n = s.candles.length
      const dy = e.deltaMode === 1 ? e.deltaY * 16 : e.deltaY, dx = e.deltaMode === 1 ? e.deltaX * 16 : e.deltaX
      if (reg === 'price') { const pane = paneAt(y); manual.current[pane.id] = stretch(rangeOf(pane.id), Math.exp(dy * 0.002)) }
      else if (Math.abs(dx) > Math.abs(dy) || e.shiftKey) view.current = panBy(view.current, -(Math.abs(dx) > Math.abs(dy) ? dx : dy), n, s.plotW)
      else {
        // following live prices the newest candle stays put (zoom around the right edge); scrolled back, zoom around the pointer
        const k = Math.exp(-dy * 0.0025)
        if (reg !== 'time' && !atLiveEdge(view.current, s.plotW)) view.current = zoomAt(view.current, k, x, n, s.plotW)
        else { const sp = Math.min(60, Math.max(1.5, view.current.spacing * k)); view.current = clampOffset({ spacing: sp, rightOffset: view.current.rightOffset * (view.current.spacing / sp) }, n, s.plotW) }
      }
      maybeLoadMore(); syncLive(); invalidate()
    }

    const dbl = (e: MouseEvent) => {
      const { x, y } = pos(e), reg = region(x, y)
      if (reg === 'price') { manual.current[paneAt(y).id] = null }                                     // auto-fit that pane again
      else if (reg === 'time' || reg === 'corner') { view.current = clampOffset({ spacing: DEFAULT_SPACING, rightOffset: DEFAULT_RIGHT_OFFSET }, st.current.candles.length, st.current.plotW) }
      syncLive(); invalidate()
    }

    const key = (e: KeyboardEvent) => {
      const s = st.current, n = s.candles.length
      if (e.altKey && TOOL_KEYS[e.key.toLowerCase()]) { e.preventDefault(); setTool(TOOL_KEYS[e.key.toLowerCase()]); return }
      switch (e.key) {
        case 'Escape': pending.current = null; preview.current = null; measure.current = null; setTool('cursor'); setSelected(null); break
        case 'Delete': case 'Backspace': if (s.selected) { e.preventDefault(); setDrawings((ds) => ds.filter((q) => q.id !== s.selected)); setSelected(null) } break
        case 'ArrowLeft': e.preventDefault(); view.current = panBy(view.current, view.current.spacing * (e.shiftKey ? 20 : 3), n, s.plotW); maybeLoadMore(); break
        case 'ArrowRight': e.preventDefault(); view.current = panBy(view.current, -view.current.spacing * (e.shiftKey ? 20 : 3), n, s.plotW); break
        case '+': case '=': case 'ArrowUp': e.preventDefault(); view.current = zoomAt(view.current, 1.25, s.plotW, n, s.plotW); break
        case '-': case '_': case 'ArrowDown': e.preventDefault(); view.current = zoomAt(view.current, 0.8, s.plotW, n, s.plotW); break
        case 'Home': case 'End': e.preventDefault(); view.current = clampOffset({ spacing: view.current.spacing, rightOffset: DEFAULT_RIGHT_OFFSET }, n, s.plotW); break
        default: return
      }
      syncLive(); invalidate()
    }

    cv.addEventListener('pointerdown', down); cv.addEventListener('pointermove', move); cv.addEventListener('pointerup', up); cv.addEventListener('pointercancel', up)
    cv.addEventListener('pointerleave', leave); cv.addEventListener('wheel', wheel, { passive: false }); cv.addEventListener('dblclick', dbl); cv.addEventListener('keydown', key)
    return () => {
      cv.removeEventListener('pointerdown', down); cv.removeEventListener('pointermove', move); cv.removeEventListener('pointerup', up); cv.removeEventListener('pointercancel', up)
      cv.removeEventListener('pointerleave', leave); cv.removeEventListener('wheel', wheel); cv.removeEventListener('dblclick', dbl); cv.removeEventListener('keydown', key)
    }
  }, [invalidate, toAnchor, project, finishDrawing, maybeLoadMore, syncLive, setPaneH])

  // leaving a drawing tool cancels a half-made drawing
  useEffect(() => { if (tool === 'cursor' || !ANCHORS[tool as Exclude<Tool, 'cursor'>]) { pending.current = null; preview.current = null; invalidate() } }, [tool, invalidate])
  useEffect(() => { if (!confirmClear) return; const t = setTimeout(() => setConfirmClear(false), 3000); return () => clearTimeout(t) }, [confirmClear])

  const goLive = () => { view.current = clampOffset({ spacing: view.current.spacing, rightOffset: DEFAULT_RIGHT_OFFSET }, candles.length, plotW); setLive(true); invalidate() }
  const autoFit = () => { manual.current = {}; view.current = clampOffset({ spacing: DEFAULT_SPACING, rightOffset: DEFAULT_RIGHT_OFFSET }, candles.length, plotW); setLive(true); invalidate() }
  const toggleStudy = (id: string) => setStudies((s) => (s.includes(id) ? s.filter((x) => x !== id) : [...s, id]))
  const screenshot = () => {
    const cv = canvasRef.current; if (!cv) return
    const out = document.createElement('canvas'); out.width = cv.width; out.height = cv.height
    const c = out.getContext('2d'); if (!c) return
    c.fillStyle = theme.current?.surface ?? '#fff'; c.fillRect(0, 0, out.width, out.height); c.drawImage(cv, 0, 0)
    out.toBlob((b) => {
      if (!b) return
      const url = URL.createObjectURL(b), a = document.createElement('a')
      a.href = url; a.download = `${isin ?? 'chart'}-${PERIODS[safePi][0]}-${new Date().toISOString().slice(0, 19).replace(/[:T]/g, '')}.png`
      document.body.appendChild(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(url), 5000)
    }, 'image/png')
  }
  const sel = drawings.find((d) => d.id === selected)
  const btn = 'inline-flex h-7 items-center gap-1 rounded-md px-2 text-[11px] font-bold transition-colors'
  const on = 'bg-fill-primary text-white', off = 'text-gray-600 hover:bg-muted hover:text-gray-900 dark:text-gray-300'

  return (
    <div className="min-w-0">
      {/* top toolbar: timeframe, chart type, indicators, scale */}
      <div className="mb-1.5 flex flex-wrap items-center gap-1">
        <div role="group" aria-label="Timeframe" className="inline-flex rounded-lg border border-border bg-surface p-0.5">
          {PERIODS.map(([label], i) => (
            <button key={label} type="button" aria-pressed={i === safePi} onClick={() => setPi(i)} className={`${btn} h-6 px-1.5 ${i === safePi ? on : off}`}>{label}</button>
          ))}
        </div>
        <label className="sr-only" htmlFor="prochart-type">Chart type</label>
        <select id="prochart-type" value={type} onChange={(e) => setType(e.target.value as ChartType)}
          className="h-7 rounded-lg border border-border bg-surface px-2 text-[11px] font-bold text-gray-700 dark:text-gray-200">
          {TYPES.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
        </select>
        <div className="relative">
          <button type="button" aria-expanded={menu} aria-haspopup="true" onClick={() => setMenu((m) => !m)} className={`${btn} border border-border bg-surface ${off}`}>
            <Layers className="h-3.5 w-3.5" aria-hidden /> Indicators{studies.length ? ` (${studies.length})` : ''}
          </button>
          {menu && (
            <>
              <button type="button" aria-label="Close indicators" className="fixed inset-0 z-10 cursor-default" onClick={() => setMenu(false)} />
              <div role="menu" onKeyDown={(e) => { if (e.key === 'Escape') setMenu(false) }} className="absolute start-0 top-8 z-20 w-56 rounded-xl border border-border bg-surface p-1 shadow-xl">
                {STUDIES.map(([id, label]) => (
                  <label key={id} role="menuitemcheckbox" aria-checked={studies.includes(id)} className="flex cursor-pointer items-center gap-2 rounded-lg px-2 py-1.5 text-xs font-semibold hover:bg-muted">
                    <input type="checkbox" checked={studies.includes(id)} onChange={() => toggleStudy(id)} className="accent-[rgb(var(--fill-primary))]" /> {label}
                  </label>
                ))}
              </div>
            </>
          )}
        </div>
        <button type="button" aria-pressed={log} onClick={() => { setLog((l) => !l); manual.current.price = null }} className={`${btn} border border-border ${log ? on : `bg-surface ${off}`}`} title="Logarithmic price scale">Log</button>
        <button type="button" onClick={autoFit} className={`${btn} border border-border bg-surface ${off}`} title="Fit the price scale and reset the zoom (or double-click an axis)">Auto</button>
        <button type="button" onClick={screenshot} className={`${btn} border border-border bg-surface ${off}`} title="Save the chart as a PNG picture" aria-label="Save the chart as a picture"><Camera className="h-3.5 w-3.5" aria-hidden /></button>
        <span className="ms-auto hidden text-[10px] text-gray-500 xl:inline">Wheel: zoom · drag: pan · drag an axis: stretch · double-click an axis: reset</span>
      </div>
      <div className="flex gap-1.5">
        {/* left toolbar: drawing tools */}
        <div role="toolbar" aria-label="Drawing tools" aria-orientation="vertical" className="flex flex-col gap-0.5 rounded-lg border border-border bg-surface p-0.5">
          {TOOLS.map(({ id, label, key, Icon }) => (
            <button key={id} type="button" aria-pressed={tool === id} onClick={() => setTool(id)} title={key ? `${label} (${key})` : label} aria-label={label}
              className={`grid h-7 w-7 place-items-center rounded-md ${tool === id ? on : off}`}><Icon className="h-4 w-4" aria-hidden /></button>
          ))}
          <span className="my-0.5 h-px bg-border" aria-hidden />
          <button type="button" aria-pressed={magnet} onClick={() => setMagnet((m) => !m)} title="Magnet: drawings snap to open, high, low and close" aria-label="Magnet"
            className={`grid h-7 w-7 place-items-center rounded-md ${magnet ? on : off}`}><Magnet className="h-4 w-4" aria-hidden /></button>
          <div className="grid grid-cols-1 gap-0.5 py-0.5" role="radiogroup" aria-label="Drawing colour">
            {DRAW_COLORS.map((c) => (
              <button key={c} type="button" role="radio" aria-checked={color === c} aria-label={`Colour ${c}`} title="Colour of new drawings (and the selected one)"
                onClick={() => { setColor(c); if (selected) setDrawings((ds) => ds.map((d) => (d.id === selected ? { ...d, color: c } : d))) }}
                className={`mx-auto h-3.5 w-3.5 rounded-full ring-offset-1 ring-offset-surface ${color === c ? 'ring-2 ring-gray-500' : ''}`} style={{ background: c }} />
            ))}
          </div>
          <button type="button" disabled={!sel} onClick={() => { setDrawings((ds) => ds.filter((d) => d.id !== selected)); setSelected(null) }} title="Delete the selected drawing (Delete)" aria-label="Delete the selected drawing"
            className={`grid h-7 w-7 place-items-center rounded-md ${off} disabled:opacity-30`}><Trash2 className="h-4 w-4" aria-hidden /></button>
          <button type="button" disabled={!drawings.length} onClick={() => { if (confirmClear) { setDrawings([]); setSelected(null); setConfirmClear(false) } else setConfirmClear(true) }}
            title={confirmClear ? 'Click again to remove every drawing on this instrument' : 'Remove all drawings'} aria-label={confirmClear ? 'Confirm: remove all drawings' : 'Remove all drawings'}
            className={`grid h-7 w-7 place-items-center rounded-md ${confirmClear ? 'bg-red-600 text-white' : off} disabled:opacity-30`}><Eraser className="h-4 w-4" aria-hidden /></button>
        </div>
        <div ref={wrapRef} className="relative min-w-0 flex-1">
          <canvas ref={canvasRef} tabIndex={0} role="application"
            aria-label={`Price chart for ${isin ?? 'the instrument'}, ${PERIODS[safePi][0]} candles. Arrow keys pan, plus and minus zoom, Home goes to the latest candle, Alt+T draws a trend line, Delete removes the selected drawing, Escape cancels.`}
            className="block touch-none select-none rounded-lg outline-none focus-visible:ring-2 focus-visible:ring-[rgb(var(--fill-primary))]"
            style={{ width: W, height: H }} />
          {!live && (
            <button type="button" onClick={goLive} title="Scroll to the newest candle (Home)" aria-label="Scroll to the newest candle"
              className="absolute bottom-9 grid h-7 w-7 place-items-center rounded-full border border-border bg-surface text-gray-700 shadow-md hover:bg-muted" style={{ right: AXIS_W + 8 }}>
              <ChevronsRight className="h-4 w-4" aria-hidden />
            </button>
          )}
          {server.isError && <p className="absolute start-2 top-8 rounded bg-amber-100 px-2 py-0.5 text-[11px] text-amber-900">History unavailable: showing what this page has seen live.</p>}
        </div>
      </div>
    </div>
  )
}
