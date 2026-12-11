import { useChartBox } from '@/lib/chartBox'
import { buildCandles } from './candles'
import { isGap } from './history'
import { useMemo, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { apiFetch } from '@/lib/api'
import type { OrderBookData } from '@/types/api'
import type { Snap } from './history'
import { ChartFrame, Bars3D, BookSurface3D, Candles3D, PriceRibbon3D } from '@/components/charts3d/ChartFrame'
import { LiquidityChart } from './LiquidityChart'
import { ProChart } from './pro/ProChart'
import { PressureChart, SpreadChart, VolumeAtPrice } from './TrendCharts'
import { ChartCard, DOWN, SERIES, UP, compact, fmtClock, fmtPrice, niceTicks, timeTicks, useNow, useZoomPan } from './chartKit'

const W0 = 900, H0 = 300, L = 12, R = 66, T = 12, B = 26
const GRID = 'var(--border)'
const lbl = 'fill-current text-gray-500'

type Cursor = number | null
interface Shared { cursor: Cursor; setCursor: (t: Cursor) => void }

function Tag({ x, y, text, color }: { x: number; y: number; text: string; color: string }) {
  return <g><rect x={x} y={y - 9} width={R - 8} height={18} rx={4} fill={color} /><text x={x + (R - 8) / 2} y={y + 4} textAnchor="middle" fontSize="11" fontWeight="700" fill="#fff">{text}</text></g>
}
function Tip({ x, y, lines, W, H }: { x: number; y: number; lines: [string, string, string?][]; W: number; H: number }) {
  const w = 196, h = 12 + lines.length * 17, left = x > W * 0.55
  return (
    <g transform={`translate(${left ? x - w - 10 : x + 10} ${Math.max(T, Math.min(H - B - h, y - h / 2))})`} pointerEvents="none">
      <rect width={w} height={h} rx={9} style={{ fill: 'rgb(var(--surface-raised))', stroke: GRID }} />
      {lines.map(([k, v, c], i) => <text key={i} x={10} y={20 + i * 17} fontSize="12" className={lbl}>{k} <tspan fontWeight="700" style={{ fill: c ?? 'currentColor' }} className={c ? '' : 'fill-current text-gray-900'}>{v}</tspan></text>)}
    </g>
  )
}
function Empty({ children }: { children: React.ReactNode }) { return <p className="grid h-48 place-items-center text-center text-xs text-gray-500">{children}</p> }

/** Last price, best bid and best ask over time as steps: the wheel zooms at the mouse, a drag pans (it follows the newest again when dragged back or
 *  on a double click), the crosshair is shared with the other charts. */
export function PriceChart({ snaps, cursor, setCursor }: { snaps: Snap[] } & Shared) {
  const { W, H } = useChartBox(W0, H0); const PW = W - L - R, PH = H - T - B
  const [span, setSpan] = useState(5 * 60_000)
  const [end, setEnd] = useState(0)
  const [follow, setFollow] = useState(true)
  const [hide, setHide] = useState<Record<string, boolean>>({})
  const now = useNow(follow)
  const max = Math.max(now, snaps[snaps.length - 1]?.t ?? 0)
  const e = follow ? max : end, t0 = e - span
  const ref = useZoomPan({ min: 0, max, follow, setFollow, span, setSpan, end: e, setEnd, minSpan: 5_000, maxSpan: 6 * 3600_000, plot: { l: L, r: W - R, w: W } })
  const S = [{ k: 'last', name: 'Last price', c: SERIES[0] }, { k: 'bid', name: 'Best bid', c: UP }, { k: 'ask', name: 'Best ask', c: DOWN }] as const
  const vis = useMemo(() => {
    let i = snaps.findIndex((s) => s.t >= t0); if (i < 0) i = snaps.length
    return snaps.slice(Math.max(0, i - 1)).filter((s) => s.t <= e)
  }, [snaps, t0, e])
  if (snaps.length < 1) return <Empty>Waiting for the first look at the book. Keep live updates on.</Empty>
  const vals = vis.flatMap((s) => S.filter((x) => !hide[x.k]).map((x) => s[x.k])).filter((v): v is number => v != null)
  let lo = Math.min(...vals), hi = Math.max(...vals)
  if (!vals.length) { lo = 0; hi = 1 }
  const pad = (hi - lo) * 0.1 || Math.abs(hi) * 0.01 || 1; lo -= pad; hi += pad
  const X = (t: number) => L + ((t - t0) / span) * PW, Y = (v: number) => T + (1 - (v - lo) / (hi - lo)) * PH
  // steps; broken where nobody watched (isGap) instead of a flat line invented across the hole
  const path = (k: 'last' | 'bid' | 'ask') => {
    let d = '', py: number | null = null, ps: Snap | null = null
    for (const s of vis) {
      const v = s[k]; if (v == null) continue
      const x = Math.max(L, X(s.t)), y = Y(v)
      if (py !== null && ps && isGap(ps, s)) { d += `L${Math.max(L, X(ps.t + 2000))},${py}M${x},${y}` }
      else d += py === null ? `M${x},${y}` : `L${x},${py}L${x},${y}`
      py = y; ps = s
    }
    return py === null ? '' : d + `L${L + PW},${py}`
  }
  const holes = vis.flatMap((s, i) => (i > 0 && isGap(vis[i - 1], s) ? [[vis[i - 1].t + 2000, s.t] as const] : []))
  const at = cursor != null && cursor >= t0 && cursor <= e ? [...vis].reverse().find((s) => s.t <= cursor) : undefined
  const lastS = vis[vis.length - 1]
  return (
    <>
      <svg ref={ref} viewBox={`0 0 ${W} ${H}`} className="w-full cursor-crosshair touch-none select-none" role="img" aria-label="Price over time"
        onPointerMove={(ev) => { const r = ev.currentTarget.getBoundingClientRect(); const x = ((ev.clientX - r.left) / r.width) * W; setCursor(x >= L && x <= L + PW ? t0 + ((x - L) / PW) * span : null) }} onPointerLeave={() => setCursor(null)}>
        {niceTicks(lo, hi, 5).map((v) => <g key={v}><line x1={L} x2={L + PW} y1={Y(v)} y2={Y(v)} stroke={GRID} strokeDasharray="3 4" /><text x={L + PW + 6} y={Y(v) + 4} fontSize="11" className={lbl}>{fmtPrice(v)}</text></g>)}
        {timeTicks(t0, e, 6).map((t) => <g key={t}><line x1={X(t)} x2={X(t)} y1={T} y2={T + PH} stroke={GRID} strokeOpacity=".5" /><text x={X(t)} y={H - 8} fontSize="11" textAnchor="middle" className={lbl}>{fmtClock(t, span < 3600_000)}</text></g>)}
        {holes.map(([a, b]) => <g key={a}><rect x={Math.max(L, X(a))} y={T} width={Math.max(1, Math.min(L + PW, X(b)) - Math.max(L, X(a)))} height={PH} className="fill-current text-gray-400" fillOpacity=".08" /><title>No data: the book was not watched</title></g>)}
        {S.filter((x) => !hide[x.k]).map((x) => <path key={x.k} d={path(x.k)} fill="none" stroke={x.c} strokeWidth={x.k === 'last' ? 2.4 : 1.6} strokeLinejoin="round" />)}
        {S.filter((x) => !hide[x.k]).map((x) => { const v = lastS?.[x.k]; return v == null ? null : <Tag key={x.k} x={L + PW + 4} y={Y(v)} text={fmtPrice(v)} color={x.c} /> })}
        {cursor != null && cursor >= t0 && cursor <= e && <line x1={X(cursor)} x2={X(cursor)} y1={T} y2={T + PH} stroke="currentColor" strokeOpacity=".35" strokeDasharray="4 3" className="text-gray-700" />}
        {at && S.filter((x) => !hide[x.k] && at[x.k] != null).map((x) => <circle key={x.k} cx={X(cursor!)} cy={Y(at[x.k] as number)} r={4} fill={x.c} stroke="rgb(var(--surface))" strokeWidth="2" />)}
        {at && cursor != null && <Tip W={W} H={H} x={X(cursor)} y={T + PH / 2} lines={[['Time', fmtClock(cursor)], ...S.filter((x) => at[x.k] != null).map((x): [string, string, string] => [x.name, fmtPrice(at[x.k] as number), x.c]), ['Spread', at.bid != null && at.ask != null ? fmtPrice(at.ask - at.bid) : '—']]} />}
      </svg>
      <div className="mt-1 flex flex-wrap items-center gap-3 text-xs">
        {S.map((x) => <button key={x.k} type="button" aria-pressed={!hide[x.k]} onClick={() => setHide({ ...hide, [x.k]: !hide[x.k] })} className={`flex items-center gap-1 font-semibold ${hide[x.k] ? 'opacity-40' : ''}`}><i className="h-2.5 w-2.5 rounded-sm" style={{ background: x.c }} />{x.name}</button>)}
        <span className="ms-auto flex items-center gap-1">{[['1 min', 60_000], ['5 min', 300_000], ['30 min', 1_800_000], ['2 h', 7_200_000]].map(([l, v]) => <button key={l} type="button" onClick={() => setSpan(v as number)} className={`rounded-md px-2 py-0.5 font-bold ${span === v ? 'bg-primary/15 text-primary' : 'text-gray-600 hover:bg-muted'}`}>{l}</button>)}
          <button type="button" onClick={() => setFollow(true)} disabled={follow} className="rounded-md px-2 py-0.5 font-bold text-primary disabled:opacity-40" title="Follow the newest again">● live</button></span>
      </div>
    </>
  )
}

/** Where the quantity rested over the last minutes: a column for each moment, a row for each price band, green on the buy side and red on the sell
 *  side, brighter for more. The last price runs across it. */
export function BookHeatMap({ snaps, cursor, setCursor }: { snaps: Snap[] } & Shared) {
  const { W, H } = useChartBox(W0, H0); const PW = W - L - R, PH = H - T - B
  const [mins, setMins] = useState(4)
  const now = useNow()
  const COLS = 120, ROWS = 36
  const m = useMemo(() => {
    const t1 = Math.max(now, snaps[snaps.length - 1]?.t ?? 0), t0 = t1 - mins * 60_000, dt = (t1 - t0) / COLS
    const inWin = snaps.filter((s) => s.t >= t0 - 60_000)
    const prices = inWin.flatMap((s) => s.lv.map((x) => x[0])).sort((a, b) => a - b)
    if (!prices.length) return null
    const q = (f: number) => prices[Math.min(prices.length - 1, Math.floor(prices.length * f))]
    let lo = q(0.02), hi = q(0.98); if (hi <= lo) { lo -= 1; hi += 1 }
    const cells = new Float64Array(COLS * ROWS), buy = new Float64Array(COLS * ROWS)
    let si = 0, cur: Snap | undefined, max = 1
    const lastLine: (number | null)[] = []
    for (let c = 0; c < COLS; c++) {
      const te = t0 + (c + 1) * dt
      while (si < snaps.length && snaps[si].t <= te) cur = snaps[si++]
      lastLine.push(cur?.last ?? null)
      if (!cur || cur.t < t0 - 60_000) continue
      for (const [p, v] of cur.lv) { const r = Math.floor(((p - lo) / (hi - lo)) * ROWS); if (r < 0 || r >= ROWS) continue; cells[c * ROWS + r] += Math.abs(v); if (v > 0) buy[c * ROWS + r] += v }
    }
    for (const v of cells) max = Math.max(max, v)
    return { t0, t1, dt, lo, hi, cells, buy, max, lastLine }
  }, [snaps, mins, now])
  if (!m) return <Empty>The map fills as the book is seen. Load an instrument and keep live updates on.</Empty>
  const cw = PW / COLS, rh = PH / ROWS
  const Yp = (p: number) => T + (1 - (p - m.lo) / (m.hi - m.lo)) * PH
  const hc = cursor != null && cursor >= m.t0 && cursor <= m.t1 ? Math.min(COLS - 1, Math.floor((cursor - m.t0) / m.dt)) : -1
  let line = ''; m.lastLine.forEach((v, c) => { if (v != null && v >= m.lo && v <= m.hi) line += `${line ? 'L' : 'M'}${L + (c + 0.5) * cw},${Yp(v)}` })
  const colQty = hc >= 0 ? Array.from({ length: ROWS }, (_, r) => ({ r, q: m.cells[hc * ROWS + r], b: m.buy[hc * ROWS + r] })).filter((x) => x.q > 0).sort((a, b) => b.q - a.q)[0] : undefined
  return (
    <>
      <svg viewBox={`0 0 ${W} ${H}`} className="w-full cursor-crosshair select-none" role="img" aria-label="Liquidity heat map"
        onPointerMove={(ev) => { const r = ev.currentTarget.getBoundingClientRect(); const x = ((ev.clientX - r.left) / r.width) * W; setCursor(x >= L && x <= L + PW ? m.t0 + ((x - L) / PW) * (m.t1 - m.t0) : null) }} onPointerLeave={() => setCursor(null)}>
        <rect x={L} y={T} width={PW} height={PH} rx={6} className="fill-current text-gray-100" />
        {Array.from({ length: COLS * ROWS }, (_, i) => { const v = m.cells[i]; if (v <= 0) return null; const c = Math.floor(i / ROWS), r = i % ROWS
          return <rect key={i} x={L + c * cw} y={T + PH - (r + 1) * rh} width={cw + 0.4} height={rh + 0.4} fill={m.buy[i] >= v / 2 ? UP : DOWN} fillOpacity={0.12 + 0.88 * (Math.log1p(v) / Math.log1p(m.max))} /> })}
        {line && <path d={line} fill="none" stroke="#111827" strokeWidth="2" strokeOpacity=".85" />}
        {niceTicks(m.lo, m.hi, 5).map((v) => <text key={v} x={L + PW + 6} y={Yp(v) + 4} fontSize="11" className={lbl}>{fmtPrice(v)}</text>)}
        {timeTicks(m.t0, m.t1, 6).map((t) => <text key={t} x={L + ((t - m.t0) / (m.t1 - m.t0)) * PW} y={H - 8} fontSize="11" textAnchor="middle" className={lbl}>{fmtClock(t, mins <= 10)}</text>)}
        {hc >= 0 && <line x1={L + (hc + 0.5) * cw} x2={L + (hc + 0.5) * cw} y1={T} y2={T + PH} stroke="currentColor" strokeOpacity=".4" strokeDasharray="4 3" className="text-gray-800" />}
        {hc >= 0 && colQty && <Tip W={W} H={H} x={L + (hc + 0.5) * cw} y={T + PH / 2} lines={[['Time', fmtClock(cursor!)], ['Densest band', `${fmtPrice(m.lo + (colQty.r / ROWS) * (m.hi - m.lo))}…${fmtPrice(m.lo + ((colQty.r + 1) / ROWS) * (m.hi - m.lo))}`], ['Quantity', compact(colQty.q), colQty.b >= colQty.q / 2 ? UP : DOWN], ['Side', colQty.b >= colQty.q / 2 ? 'buy' : 'sell']]} />}
      </svg>
      <div className="mt-1 flex items-center gap-3 text-xs"><span className="flex items-center gap-1"><i className="h-2.5 w-2.5 rounded-sm" style={{ background: UP }} />buy side</span><span className="flex items-center gap-1"><i className="h-2.5 w-2.5 rounded-sm" style={{ background: DOWN }} />sell side</span><span className="flex items-center gap-1"><i className="h-0.5 w-4 bg-gray-900" />last price</span>
        <span className="ms-auto flex items-center gap-1">{[1, 4, 15, 60].map((v) => <button key={v} type="button" onClick={() => setMins(v)} className={`rounded-md px-2 py-0.5 font-bold ${mins === v ? 'bg-primary/15 text-primary' : 'text-gray-600 hover:bg-muted'}`}>{v >= 60 ? '1 h' : `${v} min`}</button>)}</span></div>
    </>
  )
}

interface Tile { name: string; v: number; x: number; y: number; w: number; h: number }
/** Squarified: tiles as close to squares as the sizes allow. */
function squarify(items: { name: string; v: number }[], x: number, y: number, w: number, h: number): Tile[] {
  const out: Tile[] = [], total = items.reduce((s, i) => s + i.v, 0)
  if (!total) return out
  const sc = (w * h) / total, rest = items.map((i) => ({ ...i, a: i.v * sc }))
  const worst = (row: typeof rest, side: number) => { const s = row.reduce((t, r) => t + r.a, 0); let mx = 0; for (const r of row) mx = Math.max(mx, Math.max((side * side * r.a) / (s * s), (s * s) / (side * side * r.a))); return mx }
  while (rest.length) {
    const side = Math.min(w, h), row = [rest.shift()!]
    while (rest.length && worst([...row, rest[0]], side) <= worst(row, side)) row.push(rest.shift()!)
    const s = row.reduce((t, r) => t + r.a, 0)
    if (w >= h) { const cw = s / h; let yy = y; for (const r of row) { const rh = r.a / cw; out.push({ name: r.name, v: r.v, x, y: yy, w: cw, h: rh }); yy += rh } x += cw; w -= cw }
    else { const rh = s / w; let xx = x; for (const r of row) { const cw = r.a / rh; out.push({ name: r.name, v: r.v, x: xx, y, w: cw, h: rh }); xx += cw } y += rh; h -= rh }
  }
  return out
}

/** Who holds the resting quantity (or, when the book has no client column, which price levels do): tiles sized by quantity. */
interface HolderSide { total: number; clients: number; top: { client: string; qty: number; orders: number }[]; rest: { qty: number; clients: number; orders: number } }
interface Holders { buy: HolderSide; sell: HolderSide }
/** The resting quantity per client over the WHOLE book (server side), not only the rows this page loaded: shares are of everything resting. */
function useHolders(isin: string | undefined, on: boolean) {
  return useQuery({ queryKey: ['mv-holders', isin], enabled: on && !!isin, refetchInterval: 10_000, staleTime: 5_000, retry: false,
    queryFn: () => apiFetch<Holders>(`/api/market/holders?isin=${encodeURIComponent(isin ?? '')}`) })
}
/** Clients of one or both sides, biggest first; past `top` they are summed into one "N more" tile. */
function holderItems(h: Holders, side: 'both' | 'buy' | 'sell', top: number): { name: string; v: number }[] {
  const m = new Map<string, number>()
  let restQ = 0, restN = 0
  for (const s of side === 'both' ? [h.buy, h.sell] : [h[side]]) {
    for (const c of s.top) m.set(c.client, (m.get(c.client) ?? 0) + c.qty)
    restQ += s.rest.qty; restN += s.rest.clients
  }
  const all = [...m.entries()].map(([name, v]) => ({ name, v })).sort((a, b) => b.v - a.v)
  const head = all.slice(0, top)
  restQ += all.slice(top).reduce((a, i) => a + i.v, 0); restN += Math.max(0, all.length - top)
  return restQ > 0 ? [...head, { name: `${restN} more`, v: restQ }] : head
}

export function BookTreemap({ data, isin }: { data: OrderBookData; isin?: string }) {
  const { W, H } = useChartBox(W0, H0); const PW = W - L - R, PH = H - T - B
  const [side, setSide] = useState<'both' | 'buy' | 'sell'>('both')
  const [hot, setHot] = useState<string | null>(null)
  const byClient = !!data.has_client_column
  const whole = useHolders(isin, byClient)
  const items = useMemo(() => {
    if (byClient && whole.data) return holderItems(whole.data, side, 24)
    const m = new Map<string, number>()
    const add = (rs: OrderBookData['buy_orders'] | undefined) => rs?.forEach((r) => { const q = Number(r.quantity); if (!Number.isFinite(q) || q <= 0) return; const k = byClient ? (r.client || '—') : (r.price == null ? 'market' : fmtPrice(Number(r.price))); m.set(k, (m.get(k) ?? 0) + q) })
    if (side !== 'sell') add(data.buy_orders)
    if (side !== 'buy') add(data.sell_orders)
    const all = [...m.entries()].map(([name, v]) => ({ name, v })).sort((a, b) => b.v - a.v)
    const top = all.slice(0, 24), rest = all.slice(24).reduce((s, i) => s + i.v, 0)
    return rest > 0 ? [...top, { name: `${all.length - 24} more`, v: rest }] : top
  }, [data, side, byClient, whole.data])
  if (!items.length) return <Empty>Nothing rests in the book.</Empty>
  const tiles = squarify(items, 0, 0, W, H - 20)
  const total = items.reduce((s, i) => s + i.v, 0)
  return (
    <>
      <svg viewBox={`0 0 ${W} ${H - 20}`} className="w-full select-none" role="img" aria-label="Quantity in the book">
        {tiles.map((t, i) => <g key={t.name} onPointerEnter={() => setHot(t.name)} onPointerLeave={() => setHot(null)} opacity={hot && hot !== t.name ? 0.55 : 1}>
          <rect x={t.x + 1.5} y={t.y + 1.5} width={Math.max(0, t.w - 3)} height={Math.max(0, t.h - 3)} rx={8} fill={SERIES[i % SERIES.length]} fillOpacity=".88" />
          {t.w > 70 && t.h > 36 && <><text x={t.x + 10} y={t.y + 22} fontSize="13" fontWeight="700" fill="#fff">{t.name.length > t.w / 8 ? `${t.name.slice(0, Math.max(3, Math.floor(t.w / 8)))}…` : t.name}</text><text x={t.x + 10} y={t.y + 40} fontSize="12" fill="#fff" fillOpacity=".9">{compact(t.v)} · {((t.v / total) * 100).toFixed(1)}%</text></>}
          <title>{`${t.name}: ${t.v.toLocaleString()} (${((t.v / total) * 100).toFixed(1)}%)`}</title></g>)}
      </svg>
      <div className="mt-1 flex items-center gap-2 text-xs"><span className="text-gray-500">{byClient ? (whole.data ? 'by client, whole book' : 'by client, rows shown') : 'by price level'}</span>
        <span className="ms-auto flex items-center gap-1">{(['both', 'buy', 'sell'] as const).map((s) => <button key={s} type="button" onClick={() => setSide(s)} className={`rounded-md px-2 py-0.5 font-bold ${side === s ? 'bg-primary/15 text-primary' : 'text-gray-600 hover:bg-muted'}`}>{s}</button>)}</span></div>
    </>
  )
}

/** Half-circle gauge (from the GLWidgets chart catalogue): needle and filled arc for a value between 0 and 1. */
function Gauge({ value, label, left, right, color }: { value: number | null; label: string; left: string; right: string; color: string }) {
  const v = value == null ? 0.5 : Math.min(1, Math.max(0, value)), a = Math.PI * (1 - v)
  const cx = 60, cy = 56, r = 44
  const pt = (t: number, rr = r) => `${cx + rr * Math.cos(t)},${cy - rr * Math.sin(t)}`
  return (
    <svg viewBox="0 0 120 74" className="h-20 w-full" role="img" aria-label={`${label}: ${value == null ? 'unknown' : `${Math.round(v * 100)}%`}`}>
      <path d={`M${pt(Math.PI)} A${r},${r} 0 0 1 ${pt(0)}`} fill="none" stroke="var(--border)" strokeWidth="9" strokeLinecap="round" />
      {value != null && <path d={`M${pt(Math.PI)} A${r},${r} 0 0 1 ${pt(a)}`} fill="none" stroke={color} strokeWidth="9" strokeLinecap="round" />}
      {value != null && <line x1={cx} y1={cy} x2={cx + (r - 8) * Math.cos(a)} y2={cy - (r - 8) * Math.sin(a)} stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" />}
      <circle cx={cx} cy={cy} r="3.4" fill="currentColor" />
      <text x="8" y="70" fontSize="8" className={lbl}>{left}</text><text x="112" y="70" fontSize="8" textAnchor="end" className={lbl}>{right}</text>
    </svg>
  )
}

function Spark({ vals, color, tall }: { vals: number[]; color: string; tall?: boolean }) {
  const h = tall ? 'h-16' : 'h-10'
  if (vals.length < 2) return <div className={h} />
  const lo = Math.min(...vals), hi = Math.max(...vals), sp = hi - lo || 1
  const d = vals.map((v, i) => `${i ? 'L' : 'M'}${(i / (vals.length - 1)) * 120},${34 - ((v - lo) / sp) * 30}`).join('')
  return <svg viewBox="0 0 120 38" className={`${h} w-full`} preserveAspectRatio="none" aria-hidden><path d={`${d} L120,38 L0,38 Z`} fill={color} fillOpacity=".14" /><path d={d} fill="none" stroke={color} strokeWidth="1.8" vectorEffect="non-scaling-stroke" /></svg>
}

function Kpi({ title, value, sub, children }: { title: string; value: string; sub?: string; children: React.ReactNode }) {
  return (
    <div className="min-w-0 rounded-2xl border border-border bg-surface p-3 shadow-card">
      <div className="text-[11px] font-bold uppercase tracking-wide text-gray-500">{title}</div>
      <div className="text-xl font-extrabold tabular-nums">{value}</div>
      {sub && <div className="text-[11px] text-gray-500">{sub}</div>}
      {children}
    </div>
  )
}

/** Fixed-period candles for the 3D view (the 2D chart has its own period buttons). */
function autoCandles(snaps: Snap[]): { t: number; o: number; h: number; l: number; c: number }[] {
  const pts = snaps.filter((s) => (s.px ?? s.last) != null)
  if (pts.length < 1) return []
  const span = pts[pts.length - 1].t - pts[0].t, p = Math.max(5000, Math.ceil(span / 50 / 5000) * 5000)
  return buildCandles([], snaps, null, p, pts[pts.length - 1].t, 120).slice(-60)       // the same rules as the 2D chart: continuous time, open = previous close
}

/** The charts of the Market view tab: a row of gauges, then every chart in 2D with a 3D twin where 3D says more. They are drawn from
 *  what the live feed delivered since the instrument was loaded. */
export function MarketCharts({ snaps, data, isin }: { snaps: Snap[]; data: OrderBookData; isin?: string }) {
  const [cursor, setCursor] = useState<Cursor>(null)
  const sh = { cursor, setCursor }
  const cand3 = useMemo(() => autoCandles(snaps), [snaps])
  const last = snaps[snaps.length - 1]
  const lasts = useMemo(() => snaps.map((x) => x.last).filter((v): v is number => v != null).slice(-120), [snaps])
  const tot = last ? last.bq + last.aq : 0
  const imb = last && tot > 0 ? last.bq / tot : null
  const spread = last && last.bid != null && last.ask != null ? last.ask - last.bid : null
  const spreadBps = spread != null && last?.bid != null && last?.ask != null && last.bid + last.ask > 0 ? (spread / ((last.bid + last.ask) / 2)) * 10000 : null
  const first = lasts[0], chg = lasts.length > 1 ? lasts[lasts.length - 1] - first : null
  const wholeQ = useHolders(isin, !!data.has_client_column)
  const holders = useMemo(() => {
    if (data.has_client_column && wholeQ.data) return holderItems(wholeQ.data, 'both', 13).map((x, i) => ({ label: x.name, value: x.v, color: SERIES[i % SERIES.length] }))
    const m = new Map<string, number>(), byClient = !!data.has_client_column
    for (const rs of [data.buy_orders, data.sell_orders]) rs?.forEach((r) => { const q = Number(r.quantity); if (!Number.isFinite(q) || q <= 0) return; const k = byClient ? String((r as unknown as Record<string, unknown>).client ?? '—') : String(r.price ?? '—'); m.set(k, (m.get(k) ?? 0) + q) })
    return [...m.entries()].sort((a, b) => b[1] - a[1]).slice(0, 14).map(([label, value], i) => ({ label, value, color: SERIES[i % SERIES.length] }))
  }, [data, wholeQ.data])
  // open / high / low of everything seen: from the last prices; while nothing has traded, from the middle price instead
  const pxs = useMemo(() => { const l = snaps.map((x) => x.last).filter((v): v is number => v != null); return l.length ? l : snaps.map((x) => x.px).filter((v): v is number => v != null) }, [snaps])
  const hi = pxs.length ? Math.max(...pxs) : null, lo = pxs.length ? Math.min(...pxs) : null, open = pxs.length ? pxs[0] : null
  const bq = last?.bq ?? 0, aq = last?.aq ?? 0
  const stat = (k: string, v: number | null) => <div className="min-w-0"><div className="text-[10px] font-bold uppercase text-gray-500">{k}</div><div className="truncate text-sm font-bold tabular-nums">{v != null ? fmtPrice(v) : '—'}</div></div>
  return (
    <div className="space-y-3">
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <Kpi title="Last price" value={last?.last != null ? fmtPrice(last.last) : '—'} sub={chg != null ? `${chg >= 0 ? '+' : ''}${fmtPrice(chg)} since loaded` : undefined}>
          <Spark vals={lasts} color={chg != null && chg < 0 ? DOWN : UP} tall />
          <div className="mt-1 grid grid-cols-3 gap-2">{stat('Open', open)}{stat('High', hi)}{stat('Low', lo)}</div>
        </Kpi>
        <Kpi title="Book balance" value={imb != null ? `${Math.round(imb * 100)}% bids` : '—'} sub="share of resting quantity on the buy side"><Gauge value={imb} label="Book balance" left="all asks" right="all bids" color={imb != null && imb < 0.5 ? DOWN : UP} /></Kpi>
        <Kpi title="Spread" value={spread != null ? fmtPrice(spread) : '—'} sub={spreadBps != null ? `${spreadBps.toFixed(1)} bps` : 'one side of the book is empty'}><Gauge value={spreadBps != null ? Math.min(1, spreadBps / 100) : null} label="Spread" left="tight" right="wide" color="#7c3aed" /></Kpi>
        <Kpi title="Resting quantity" value={tot ? compact(tot) : '—'} sub={last ? `bids ${compact(bq)} · asks ${compact(aq)}` : undefined}>
          <Spark vals={snaps.map((x) => x.bq + x.aq).slice(-120)} color="#7c3aed" tall />
          <div className="mt-1 flex h-2 overflow-hidden rounded-full bg-black/10" role="img" aria-label="Bids against asks"><i style={{ width: `${tot ? (100 * bq) / tot : 50}%`, background: UP }} /><i className="flex-1" style={{ background: DOWN }} /></div>
          <div className="mt-1 flex justify-between text-[10px] font-bold tabular-nums text-gray-600"><span>bids {compact(bq)}</span><span>asks {compact(aq)}</span></div>
        </Kpi>
      </div>
      {/* two per row, four rows; every chart can fill the window */}
      <div className="grid gap-3 md:grid-cols-2">
        <ChartCard title="Chart" hint="Candles, indicators and drawing tools">
          <ChartFrame id="mv:candles" label="Chart" two={<ProChart snaps={snaps} isin={isin} />} three={() => <Candles3D candles={cand3} />} />
        </ChartCard>
        <ChartCard title="Market depth" hint="Quantity up to each price">
          <LiquidityChart data={data} />
        </ChartCard>
        <ChartCard title="Volume at price" hint="Levels near the middle">
          <VolumeAtPrice snaps={snaps} />
        </ChartCard>
        <ChartCard title="Liquidity map" hint="Resting quantity by time">
          <ChartFrame id="mv:heat" label="Liquidity map" two={<BookHeatMap snaps={snaps} {...sh} />} three={() => <BookSurface3D snaps={snaps} />} />
        </ChartCard>
        <ChartCard title="Price over time" hint="Wheel zooms, drag pans">
          <ChartFrame id="mv:price" label="Price chart" two={<PriceChart snaps={snaps} {...sh} />} three={() => <PriceRibbon3D points={snaps} />} />
        </ChartCard>
        <ChartCard title="Who holds the book" hint="Size = quantity">
          <ChartFrame id="mv:holders" label="Who holds the book" two={<BookTreemap data={data} isin={isin} />} three={() => holders.length ? <Bars3D slices={holders} /> : <Empty>Nothing rests in the book.</Empty>} />
        </ChartCard>
        <ChartCard title="Bids and asks over time" hint="Quantity on each side">
          <PressureChart snaps={snaps} />
        </ChartCard>
        <ChartCard title="Spread over time" hint="Ask minus bid, in bps">
          <SpreadChart snaps={snaps} />
        </ChartCard>
      </div>
    </div>
  )
}
