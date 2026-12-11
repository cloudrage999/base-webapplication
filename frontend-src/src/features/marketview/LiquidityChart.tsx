import { useChartBox } from '@/lib/chartBox'
import { useMemo, useRef, useState } from 'react'
import type { OrderBookData, OrderBookRow } from '@/types/api'
import { ChartFrame, Depth3D } from '@/components/charts3d/ChartFrame'

interface Level { price: number; qty: number; cum: number }
const BID = 'rgb(var(--st-accepted))'
const ASK = 'rgb(var(--st-rejected))'
const num = (v: number) => v.toLocaleString(undefined, { maximumFractionDigits: 4 })
const compact = (v: number) => (v >= 1e9 ? `${(v / 1e9).toFixed(1)}B` : v >= 1e6 ? `${(v / 1e6).toFixed(1)}M` : v >= 1e3 ? `${(v / 1e3).toFixed(0)}k` : String(Math.round(v)))

/** Merge rows of the same price and accumulate from the best price outward. */
function levels(rows: OrderBookRow[], bestFirst: 'desc' | 'asc'): Level[] {
  const m = new Map<number, number>()
  // Same rows as the order book; market orders / rows without a price have no level on a price ladder, so they are skipped
  // (they used to become a level at price 0 and stretch the whole chart).
  rows.forEach((r) => {
    const p = Number(r.price), q = Number(r.quantity)
    if (r.price == null || !Number.isFinite(p) || p <= 0 || !Number.isFinite(q)) return
    m.set(p, (m.get(p) ?? 0) + q)
  })
  const sorted = [...m.entries()].sort((a, b) => (bestFirst === 'desc' ? b[0] - a[0] : a[0] - b[0]))
  let cum = 0
  return sorted.map(([price, qty]) => ({ price, qty, cum: (cum += qty) }))
}

/** Liquidity chart: cumulative market depth. Bids build up to the left of the middle price, asks to the right; the height at a
 *  price is the quantity you could trade up to that price. Hover for the exact price, quantity and distance from the middle. */
export function LiquidityChart({ data }: { data: OrderBookData }) {
  const lv = useMemo(() => ({ bids: levels(data.buy_orders ?? [], 'desc'), asks: levels(data.sell_orders ?? [], 'asc') }), [data])
  const bb = lv.bids[0]?.price, ba = lv.asks[0]?.price
  const mid = bb !== undefined && ba !== undefined ? (bb + ba) / 2 : (data.last_price ?? bb ?? ba ?? 0)
  if (!lv.bids.length && !lv.asks.length) return <p className="grid h-48 place-items-center text-center text-xs text-gray-500">Nothing rests in the book.</p>
  return (
    <ChartFrame
      id="marketview:liquidity"
      label="liquidity"
      two={<LiquidityChart2D data={data} />}
      three={() => <Depth3D bids={lv.bids.map((l) => ({ price: l.price, cum: l.cum }))} asks={lv.asks.map((l) => ({ price: l.price, cum: l.cum }))} mid={mid} />}
    />
  )
}

function LiquidityChart2D({ data }: { data: OrderBookData }) {
  const { bids, asks } = useMemo(() => ({ bids: levels(data.buy_orders ?? [], 'desc'), asks: levels(data.sell_orders ?? [], 'asc') }), [data])
  const ref = useRef<SVGSVGElement>(null)
  const [hover, setHover] = useState<{ p: number; cum: number; side: 'bid' | 'ask' } | null>(null)
  const { W, H } = useChartBox(1280, 460)
  if (!bids.length && !asks.length) return null

  const bestBid = bids[0]?.price
  const bestAsk = asks[0]?.price
  const mid = bestBid !== undefined && bestAsk !== undefined ? (bestBid + bestAsk) / 2 : (data.last_price ?? bestBid ?? bestAsk)!
  const lo = bids.length ? bids[bids.length - 1].price : mid
  const hi = asks.length ? asks[asks.length - 1].price : mid
  const xmin = Math.min(lo, mid), xmax = Math.max(hi, mid)
  const span = xmax - xmin || 1
  const bidTotal = bids.length ? bids[bids.length - 1].cum : 0
  const askTotal = asks.length ? asks[asks.length - 1].cum : 0
  const ymax = Math.max(bidTotal, askTotal, 1)

  const L = 64, R = 20, T = 16, B = 38
  const sx = (p: number) => L + ((p - xmin) / span) * (W - L - R)
  const sy = (c: number) => H - B - (c / ymax) * (H - T - B)
  const base = sy(0)

  const stepPath = (ls: Level[]) => {
    if (!ls.length) return ''
    let d = `M${sx(ls[0].price)},${base} V${sy(ls[0].cum)}`
    for (let i = 1; i < ls.length; i++) d += ` H${sx(ls[i].price)} V${sy(ls[i].cum)}`
    return d
  }
  const line = (ls: Level[]) => (ls.length ? stepPath(ls).replace(/^M[^V]*V/, 'M' + sx(ls[0].price) + ',') : '')   // a one-sided book has no line on the empty side
  const area = (ls: Level[]) => (ls.length ? `${stepPath(ls)} V${base} Z` : '')

  const onMove = (e: React.MouseEvent<SVGSVGElement>) => {
    const r = ref.current?.getBoundingClientRect()
    if (!r) return
    const p = xmin + ((((e.clientX - r.left) / r.width) * W - L) / (W - L - R)) * span
    if (p < xmin || p > xmax) { setHover(null); return }
    if (p <= mid) setHover({ p, side: 'bid', cum: bids.filter((b) => b.price >= p).reduce((a, b) => Math.max(a, b.cum), 0) })
    else setHover({ p, side: 'ask', cum: asks.filter((a) => a.price <= p).reduce((a, b) => Math.max(a, b.cum), 0) })
  }

  const spread = bestBid !== undefined && bestAsk !== undefined ? bestAsk - bestBid : null
  const imbalance = bidTotal + askTotal > 0 ? ((bidTotal - askTotal) / (bidTotal + askTotal)) * 100 : 0
  const ticks = [0, 0.25, 0.5, 0.75, 1].map((f) => xmin + f * span)
  const hx = hover ? sx(hover.p) : 0
  const hy = hover ? sy(hover.cum) : 0
  const tipLeft = hx > W * 0.66

  return (
    <div className="w-full space-y-3">
      <div className="flex flex-wrap gap-2 text-xs font-semibold">
        {bestBid !== undefined && <span className="rounded-full border border-border bg-muted/50 px-3 py-1">Best bid <b className="tabular-nums" style={{ color: BID }}>{num(bestBid)}</b></span>}
        {bestAsk !== undefined && <span className="rounded-full border border-border bg-muted/50 px-3 py-1">Best ask <b className="tabular-nums" style={{ color: ASK }}>{num(bestAsk)}</b></span>}
        <span className="rounded-full border border-border bg-muted/50 px-3 py-1"><span style={{ color: BID }}>●</span> Bid depth <b className="tabular-nums">{bidTotal.toLocaleString()}</b></span>
        <span className="rounded-full border border-border bg-muted/50 px-3 py-1"><span style={{ color: ASK }}>●</span> Ask depth <b className="tabular-nums">{askTotal.toLocaleString()}</b></span>
        {spread !== null && <span className="rounded-full border border-border bg-muted/50 px-3 py-1">Spread <b className="tabular-nums">{num(spread)}</b></span>}
        <span className="rounded-full border border-border bg-muted/50 px-3 py-1" title="Positive = more quantity on the bid side">Imbalance <b className="tabular-nums">{imbalance >= 0 ? '+' : ''}{imbalance.toFixed(0)}%</b></span>
      </div>
      <svg ref={ref} viewBox={`0 0 ${W} ${H}`} className="h-auto min-h-[300px] w-full cursor-crosshair" role="img" onMouseMove={onMove} onMouseLeave={() => setHover(null)}
        aria-label={`Liquidity chart. Bid depth ${bidTotal.toLocaleString()}, ask depth ${askTotal.toLocaleString()}, middle price ${num(mid)}.`}>
        <defs>
          <linearGradient id="liq-bid" x1="0" y1="0" x2="0" y2="1"><stop offset="0" style={{ stopColor: BID, stopOpacity: 0.55 }} /><stop offset="1" style={{ stopColor: BID, stopOpacity: 0.04 }} /></linearGradient>
          <linearGradient id="liq-ask" x1="0" y1="0" x2="0" y2="1"><stop offset="0" style={{ stopColor: ASK, stopOpacity: 0.55 }} /><stop offset="1" style={{ stopColor: ASK, stopOpacity: 0.04 }} /></linearGradient>
        </defs>
        {[0, 1, 2, 3].map((i) => {
          const c = (ymax * i) / 3
          return <g key={i}><line x1={L} x2={W - R} y1={sy(c)} y2={sy(c)} style={{ stroke: 'var(--chart-grid)' }} /><text x={L - 8} y={sy(c) + 4} textAnchor="end" fontSize="12" className="fill-current text-gray-500">{compact(c)}</text></g>
        })}
        {ticks.map((p, i) => <text key={i} x={sx(p)} y={H - 12} textAnchor={i === 0 ? 'start' : i === 4 ? 'end' : 'middle'} fontSize="12" className="fill-current text-gray-500">{num(Math.round(p * 100) / 100)}</text>)}
        <path d={area(bids)} fill="url(#liq-bid)" />
        <path d={area(asks)} fill="url(#liq-ask)" />
        <path d={line(bids)} fill="none" strokeWidth="2.5" strokeLinejoin="round" style={{ stroke: BID, filter: `drop-shadow(0 0 5px ${BID})` }} />
        <path d={line(asks)} fill="none" strokeWidth="2.5" strokeLinejoin="round" style={{ stroke: ASK, filter: `drop-shadow(0 0 5px ${ASK})` }} />
        <line x1={sx(mid)} x2={sx(mid)} y1={T} y2={base} strokeDasharray="4 5" style={{ stroke: 'var(--primary)', strokeOpacity: 0.8 }} />
        <text x={sx(mid)} y={T + 10} textAnchor="middle" fontSize="12" fontWeight="700" style={{ fill: 'var(--primary)' }}>{num(mid)}</text>
        {hover && (
          <g pointerEvents="none">
            <line x1={hx} x2={hx} y1={T} y2={base} className="text-gray-500" style={{ stroke: 'currentColor', strokeOpacity: 0.5 }} />
            <circle cx={hx} cy={hy} r="5" style={{ fill: hover.side === 'bid' ? BID : ASK, stroke: 'rgb(var(--surface))' }} strokeWidth="2" />
            <g transform={`translate(${tipLeft ? hx - 150 : hx + 12} ${Math.max(T, hy - 48)})`}>
              <rect width="138" height="46" rx="9" style={{ fill: 'rgb(var(--surface-raised))', stroke: 'var(--border)' }} />
              <text x="10" y="18" fontSize="12" className="fill-current text-gray-500">Price <tspan fontWeight="700" className="fill-current text-gray-900">{num(Math.round(hover.p * 100) / 100)}</tspan></text>
              <text x="10" y="35" fontSize="12" className="fill-current text-gray-500">{hover.side === 'bid' ? 'Can sell' : 'Can buy'} <tspan fontWeight="700" className="fill-current text-gray-900">{hover.cum.toLocaleString()}</tspan></text>
            </g>
          </g>
        )}
      </svg>
    </div>
  )
}
