import { startTransition } from 'react'
import { memo, useEffect, useLayoutEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import {
  ChevronDown,
  ChevronUp,
  Search,
  TrendingUp,
  Layers,
  CandlestickChart,
  Pause,
  Play,
  RefreshCw,
  Timer,
  Waves,
} from 'lucide-react'
import { apiFetch } from '@/lib/api'
import { useMarketFeed, useIdle } from '@/lib/marketFeed'
import { Card, CardContent, CardHeader, SectionPill } from '@/components/ui/card'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { OrderRowInspector } from './OrderRowInspector'
import { MarketCharts } from './LiveCharts'
import { record, history, restore, refresh, type Snap } from './history'
import { useTabActive } from '@/lib/tabActive'
import { SubTabs, useSub } from '@/components/ui/SubTabs'
import type { InstrumentSearchResponse, MarketSummary, OrderBookData, OrderBookRow } from '@/types/api'

const STATE_KEY = 'marketSimMarketViewState_v1'

interface PersistedState {
  isin: string
  data: OrderBookData | null
  buyLimit: number
  sellLimit: number
}

// the last instrument is also kept in this browser (not only in this tab): a new tab, a new window or a log in opens it again
const ISIN_KEY = 'ms.mv.isin'
const lastIsin = () => { try { return (localStorage.getItem(ISIN_KEY) || '').slice(0, 20) } catch { return '' } }

function loadPersisted(): PersistedState {
  try {
    const raw = sessionStorage.getItem(STATE_KEY)
    if (!raw) return { isin: lastIsin(), data: null, buyLimit: 20, sellLimit: 20 }
    const parsed = JSON.parse(raw)
    return {
      isin: parsed.isin || '',
      data: parsed.data || null,
      buyLimit: parsed.buyLimit || 20,
      sellLimit: parsed.sellLimit || 20,
    }
  } catch {
    return { isin: lastIsin(), data: null, buyLimit: 20, sellLimit: 20 }
  }
}

function savePersisted(state: PersistedState) {
  try { if (state.isin) localStorage.setItem(ISIN_KEY, state.isin) } catch { /* blocked: this tab still remembers it */ }
  try {
    sessionStorage.setItem(STATE_KEY, JSON.stringify(state))
  } catch {
    /* quota or private-mode -- non-fatal, just means a hard refresh won't restore */
  }
}

function fmtPrice(p: number | null | undefined) {
  return p == null ? '—' : Number(p).toLocaleString(undefined, { maximumFractionDigits: 4 })
}
function fmtQty(q: number | string | null | undefined) {
  if (q == null) return '—'
  if (typeof q === 'string' && /^-?\d+$/.test(q)) return BigInt(q).toLocaleString()       // above 2**53 the server sends digits: no rounding
  return Number(q).toLocaleString()
}

function friendlyMarketError(err: unknown): string {
  const msg = err instanceof Error ? err.message : 'unknown error'
  if (msg.includes('No ACTIVE database')) {
    return 'No active DB configuration. Set one active in the Configuration tab to see market data.'
  }
  if (msg.includes('not implemented yet')) {
    return 'Backend not fully wired yet for market data.'
  }
  return msg
}

// Port of market-view.js. `active` gates the 2s polling loop so it only
// runs while this tab is actually the one on screen -- each poll costs
// up to 5 Oracle queries per (user, isin), so polling a tab nobody's
// looking at is pure waste (see the old file's own extensive comment on
// this). AppShell keeps this component mounted once visited (for instant
// switching / preserved state), so pausing the interval via this prop is
// what replaces "don't build the DOM while hidden."
export function MarketViewTab({ active }: { active: boolean }) {
  const [sub, setSub] = useSub<'book' | 'charts'>('marketview', ['book', 'charts'], 'book')
  const queryClient = useQueryClient()
  const persisted = useRef(loadPersisted())

  const [isinInput, setIsinInput] = useState(persisted.current.isin)
  const [confirmedIsin, setConfirmedIsin] = useState(persisted.current.isin)
  const [snaps, setSnaps] = useState<Snap[]>(() => (persisted.current.isin ? history(persisted.current.isin) : []))
  const [orderBook, setOrderBook] = useState<OrderBookData | null>(persisted.current.data)
  const [buyLimit, setBuyLimit] = useState(persisted.current.buyLimit)
  const [sellLimit, setSellLimit] = useState(persisted.current.sellLimit)
  const [live, setLive] = useState(true)
  // how often the server may re-read Oracle for this view (the summary's COUNT(*) queries are heavy, so >= 5 s)
  const [refreshMs, setRefreshMs] = useState<number>(() => { try { return Number(localStorage.getItem('mv_refresh_ms')) || 1000 } catch { return 1000 } })
  const setRefresh = (v: number) => { setRefreshMs(v); try { localStorage.setItem('mv_refresh_ms', String(v)) } catch { /* ignore */ } }
  // Nobody touching the page for 45 s: ask the server for a calmer rate (min 5 s); the first movement snaps back to your choice.
  const idle = useIdle(45000)
  const effMs = idle ? Math.max(refreshMs, 5000) : refreshMs
  const [obLoading, setObLoading] = useState(false)
  const [obError, setObError] = useState<string | null>(null)

  const [suggestions, setSuggestions] = useState<string[]>([])
  const [showSuggestions, setShowSuggestions] = useState(false)
  const suggestTimer = useRef<ReturnType<typeof setTimeout> | null>(null)
  // The suggestion list is drawn in a portal on <body> with fixed coordinates, so no card, tab strip or stacking context below can ever paint over it.
  const inputWrapRef = useRef<HTMLDivElement>(null)
  const [ddRect, setDdRect] = useState<{ left: number; top: number; width: number } | null>(null)
  useLayoutEffect(() => {
    if (!showSuggestions) return
    const place = () => {
      const r = inputWrapRef.current?.getBoundingClientRect()
      if (r) setDdRect({ left: r.left, top: r.bottom + 4, width: r.width })
    }
    place()
    window.addEventListener('scroll', place, true)
    window.addEventListener('resize', place)
    return () => { window.removeEventListener('scroll', place, true); window.removeEventListener('resize', place) }
  }, [showSuggestions, suggestions])

  const asksRef = useRef<HTMLDivElement>(null)
  const bidsRef = useRef<HTMLDivElement>(null)
  // The charts' history is stored on the server (see history.ts): it is loaded when an instrument is shown and survives refresh, log out / in.
  const restored = useRef('')
  useEffect(() => {
    if (!confirmedIsin || restored.current === confirmedIsin) return
    restored.current = confirmedIsin
    let off = false
    void restore(confirmedIsin).then((h) => { if (!off && h.length) setSnaps(h) })
    return () => { off = true; if (restored.current === confirmedIsin) restored.current = '' }
  }, [confirmedIsin])
  // Coming back to this tab (or to the browser tab) fetches only what happened meanwhile, never the whole history again.
  const tabActive = useTabActive()
  useEffect(() => {
    if (!tabActive || !confirmedIsin) return
    let off = false
    void refresh(confirmedIsin).then((h) => { if (!off && h.length) startTransition(() => setSnaps(h)) })
    return () => { off = true }
  }, [tabActive, confirmedIsin])
  useEffect(() => { // what the live feed showed, kept for the charts
    if (!confirmedIsin) setSnaps([])
    else if (orderBook) { const h = record(confirmedIsin, orderBook); startTransition(() => setSnaps(h)) }      // charts repaint at a lower priority: typing and scrolling never wait for them
    else setSnaps(history(confirmedIsin))
  }, [orderBook, confirmedIsin])
  const pendingScrollReset = useRef<'both' | 'buy' | 'sell' | null>(null)

  const {
    data: summary,
    error: summaryError,
  } = useQuery({
    queryKey: ['market', 'summary'],
    queryFn: () => apiFetch<MarketSummary>('/api/market/summary'),
    enabled: active,
    staleTime: Infinity,        // fresh data arrives through the live feed below, not through a timer
  })
  const summaryFeed = useMarketFeed<MarketSummary>({
    enabled: active && live, kind: 'summary', minMs: Math.max(refreshMs, 5000),
    onData: (d) => queryClient.setQueryData(['market', 'summary'], d),
    fetchOnce: () => apiFetch<MarketSummary>('/api/market/summary'), fallbackMs: 15000,
  })

  const fetchOrderBook = async (isin: string, bLimit: number, sLimit: number, opts: { silent: boolean }) => {
    if (!opts.silent) {
      setObLoading(true)
      pendingScrollReset.current = 'both'
    }
    try {
      const data = await apiFetch<OrderBookData>(
        `/api/market/orderbook?isin=${encodeURIComponent(isin)}&buy_limit=${bLimit}&sell_limit=${sLimit}`,
      )
      setObError(null)
      setOrderBook(data)
      setConfirmedIsin(isin)
      savePersisted({ isin, data, buyLimit: bLimit, sellLimit: sLimit })
    } catch (err) {
      if (!opts.silent) setObError(friendlyMarketError(err))
    } finally {
      if (!opts.silent) setObLoading(false)
    }
  }

  // the remembered instrument opens by itself: no need to press Load again after a refresh, a new tab or a log in
  const autoLoaded = useRef(false)
  useEffect(() => {
    if (!active || autoLoaded.current) return
    autoLoaded.current = true
    if (confirmedIsin && !orderBook) void fetchOrderBook(confirmedIsin, buyLimit, sellLimit, { silent: false })
  }, [active]) // eslint-disable-line react-hooks/exhaustive-deps

  const handleLoad = () => {
    const isin = isinInput.trim()
    if (!isin) {
      toast.error('Enter an ISIN first')
      return
    }
    setShowSuggestions(false)
    // A genuinely new instrument resets both sides back to the default
    // 20 rows -- "load more" state belongs to the instrument it was
    // loaded for, not carried over to a different one just searched for.
    const isNew = isin !== confirmedIsin
    const nextBuyLimit = isNew ? 20 : buyLimit
    const nextSellLimit = isNew ? 20 : sellLimit
    if (isNew) {
      setBuyLimit(20)
      setSellLimit(20)
    }
    fetchOrderBook(isin, nextBuyLimit, nextSellLimit, { silent: false })
  }

  // Live order book: the server pushes a new picture only when the book changed (adaptive polling, shared between
  // users); always the last CONFIRMED instrument, never half-typed text from the input box.
  const bookFeed = useMarketFeed<OrderBookData>({
    enabled: active && live && !!confirmedIsin, kind: 'orderbook', minMs: effMs,
    params: { isin: confirmedIsin, buy_limit: buyLimit, sell_limit: sellLimit, include_stops: true },
    onData: (data) => { setObError(null); setOrderBook(data); savePersisted({ isin: confirmedIsin, data, buyLimit, sellLimit }) },
    fetchOnce: () => apiFetch<OrderBookData>(`/api/market/orderbook?isin=${encodeURIComponent(confirmedIsin)}&buy_limit=${buyLimit}&sell_limit=${sellLimit}`),
  })

  // Apply pending scroll resets after the DOM actually reflects the new
  // order book (best ask sits at the bottom of the asks list closest to
  // the spread; best bid sits at the top of the bids list).
  useEffect(() => {
    const mode = pendingScrollReset.current
    if (!mode) return
    if ((mode === 'both' || mode === 'sell') && asksRef.current) {
      asksRef.current.scrollTop = asksRef.current.scrollHeight
    }
    if ((mode === 'both' || mode === 'buy') && bidsRef.current) {
      bidsRef.current.scrollTop = 0
    }
    pendingScrollReset.current = null
  }, [orderBook])

  const loadMore = async (side: 'buy' | 'sell') => {
    if (!confirmedIsin || !orderBook) return
    const newBuyLimit = side === 'buy' ? buyLimit + 100 : buyLimit
    const newSellLimit = side === 'sell' ? sellLimit + 100 : sellLimit
    try {
      const data = await apiFetch<OrderBookData>(
        `/api/market/orderbook?isin=${encodeURIComponent(confirmedIsin)}&buy_limit=${newBuyLimit}&sell_limit=${newSellLimit}&include_stops=false`,
      )
      const merged: OrderBookData = {
        ...orderBook,
        buy_orders: side === 'buy' ? data.buy_orders : orderBook.buy_orders,
        sell_orders: side === 'sell' ? data.sell_orders : orderBook.sell_orders,
        has_client_column: orderBook.has_client_column || data.has_client_column,
      }
      if (side === 'buy') setBuyLimit(newBuyLimit)
      else setSellLimit(newSellLimit)
      pendingScrollReset.current = side
      setOrderBook(merged)
      savePersisted({
        isin: confirmedIsin,
        data: merged,
        buyLimit: side === 'buy' ? newBuyLimit : buyLimit,
        sellLimit: side === 'sell' ? newSellLimit : sellLimit,
      })
    } catch (err) {
      toast.error(`Failed to load more orders: ${err instanceof Error ? err.message : 'unknown error'}`)
    }
  }

  const handleInputChange = (value: string) => {
    setIsinInput(value)
    if (suggestTimer.current) clearTimeout(suggestTimer.current)
    if (value.trim().length < 2) {
      setShowSuggestions(false)
      return
    }
    suggestTimer.current = setTimeout(async () => {
      try {
        const data = await apiFetch<InstrumentSearchResponse>(
          `/api/refdata/instruments?search=${encodeURIComponent(value.trim())}`,
        )
        const items = (data.instruments || [])
          .slice(0, 15)
          .map((i) => (typeof i === 'string' ? i : i.isin))
        setSuggestions(items)
        // only while the person is still typing in the box: a late answer must not pop the list up over a chart (or the full-window view)
        setShowSuggestions(items.length > 0 && (document.activeElement as HTMLElement | null)?.tagName === 'INPUT')
      } catch {
        setShowSuggestions(false)
      }
    }, 250)
  }

  const pickSuggestion = (isin: string) => {
    setIsinInput(isin)
    setShowSuggestions(false)
    setTimeout(handleLoad, 0)
  }

  // Not implemented / no active DB config etc. bubble up from the
  // summary query too -- surface the same friendly text there.
  const topError = obError || (summaryError ? friendlyMarketError(summaryError) : null)

  return (
    <div className="space-y-4">
      <Card className="border-t-4 border-t-cyan-400">
        <CardHeader className="border-none pb-0">
          <SectionPill icon={TrendingUp} color="teal" className="mb-0">
            Market Summary
          </SectionPill>
        </CardHeader>
        <CardContent>
          {topError && (
            <div className="mb-4 rounded-lg bg-danger-light p-3 text-sm text-danger">{topError}</div>
          )}
          <div className="grid grid-cols-2 gap-4 sm:grid-cols-4">
            <SummaryTile label="Buy Orders" value={summary?.buy_count} />
            <SummaryTile label="Sell Orders" value={summary?.sell_count} />
            <SummaryTile label="Trades" value={summary?.trade_count} />
            <SummaryTile label="Stop Orders" value={summary?.stop_order_count} />
          </div>
        </CardContent>
      </Card>

      {/* relative z-30: the suggestion list must paint OVER the Order book / Liquidity cards below, never under them */}
      <Card className="relative z-30 overflow-visible border-t-4 border-t-violet-400">
        <CardContent className="overflow-visible pt-5">
<div className="mb-4 flex flex-wrap items-end gap-3">
    <div ref={inputWrapRef} className="relative min-w-[220px]">
      <label className="mb-1 block text-xs font-semibold text-gray-500">Instrument (ISIN)</label>
      <Input
        placeholder="e.g. IRO1XXXX0001"
        value={isinInput}
        autoComplete="off"
        onChange={(e) => handleInputChange(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === 'Enter') {
            setShowSuggestions(false)
            handleLoad()
          }
        }}
        onBlur={() => setTimeout(() => setShowSuggestions(false), 200)}
      />
      {showSuggestions && ddRect && createPortal(
        <div
          style={{ position: 'fixed', left: ddRect.left, top: ddRect.top, width: Math.max(ddRect.width, 220), zIndex: 1000 }}
          className="max-h-56 overflow-y-auto rounded-lg border border-border bg-surface shadow-xl"
        >
          {suggestions.map((isin) => (
            <div
              key={isin}
              className="cursor-pointer px-3 py-2 text-sm hover:bg-muted"
              onMouseDown={() => pickSuggestion(isin)}
            >
              {isin}
            </div>
          ))}
        </div>,
        document.body,
      )}
    </div>
    <Button onClick={handleLoad} disabled={obLoading}>
      <Search className="h-3.5 w-3.5" /> Load
    </Button>
    {/* ONE compact live control: status chip | pause/resume | refresh now | rate. Descriptions are tooltips. */}
    <div className="ms-auto inline-flex items-center gap-0.5 rounded-full border border-border bg-surface py-0.5 ps-1 pe-0.5 text-gray-600" role="group" aria-label="Live updates">
      <span title={!confirmedIsin ? 'Load an instrument to start live updates.' : bookFeed.mode === 'live' ? `The server pushes changes as they happen. It re-reads Oracle every ${bookFeed.intervalMs ?? '…'} ms (adaptive: slower when the book is quiet or the query is slow; last query ${bookFeed.queryMs ?? '…'} ms).${idle ? ' Calm now: the book is idle.' : ''}${(bookFeed.throttledMs ?? 0) > 400 ? ' Many views share the database, so this one waits its turn.' : ''}` : bookFeed.error ?? ''}
        className={`flex items-center gap-1.5 rounded-full px-2 py-0.5 text-xs font-bold ${!live ? 'bg-slate-200 text-slate-600' : bookFeed.mode === 'live' ? 'bg-emerald-100 text-emerald-700' : bookFeed.mode === 'fallback' ? 'bg-amber-100 text-amber-700' : 'bg-slate-100 text-slate-500'}`}>
        <span className={`h-2 w-2 rounded-full ${!live || !confirmedIsin ? 'bg-slate-400' : bookFeed.mode === 'live' ? 'animate-pulse bg-emerald-500' : 'bg-amber-500'}`} />
        {!live ? 'Paused' : !confirmedIsin ? 'Waiting' : bookFeed.mode === 'live' ? 'LIVE' : bookFeed.mode === 'fallback' ? 'Slow' : 'Connecting'}
      </span>
      <button type="button" onClick={() => setLive(!live)} className="rounded-full p-1.5 hover:bg-muted" aria-label={live ? 'Pause live updates' : 'Resume live updates'} title={live ? 'Pause live updates' : 'Resume live updates'}>
        {live ? <Pause className="h-3.5 w-3.5" /> : <Play className="h-3.5 w-3.5" />}
      </button>
      <button type="button" disabled={!live} onClick={() => { bookFeed.refresh(); summaryFeed.refresh() }} className="rounded-full p-1.5 hover:bg-muted disabled:opacity-40" aria-label="Refresh now" title="Refresh now">
        <RefreshCw className="h-3.5 w-3.5" />
      </button>
      <label className="flex items-center gap-1 rounded-full ps-1 pe-1.5 text-xs hover:bg-muted" title="Fastest the server re-reads Oracle for you. It already slows itself down when the book is quiet or queries are slow. Pick a slower rate to spare the database.">
        <Timer className="h-3.5 w-3.5" aria-hidden />
        <select className="cursor-pointer appearance-none bg-transparent py-1 pe-0.5 text-xs font-semibold outline-none" aria-label="Refresh rate" disabled={!live} value={refreshMs} onChange={(e) => setRefresh(Number(e.target.value))}>
          {[[1000, '1 s'], [2000, '2 s'], [5000, '5 s'], [10000, '10 s'], [30000, '30 s'], [60000, '1 min']].map(([v, l]) => <option key={v} value={v}>{l}</option>)}
        </select>
      </label>
    </div>
  </div>

        </CardContent>
      </Card>

      <SubTabs id="mkt" label="Market views" value={sub} onChange={setSub}
        tabs={[{ id: 'book', label: 'Order book', icon: Layers }, { id: 'charts', label: 'Charts', icon: CandlestickChart }]} />

      {sub === 'book' && (
      <Card className="border-t-4 border-t-violet-400">
        <CardContent className="pt-5">
          {obLoading && !orderBook && (
            <p className="py-8 text-center text-gray-500">Loading order book…</p>
          )}
          {!obLoading && !orderBook && (
            <p className="py-8 text-center text-gray-500">Enter an ISIN and click Load to see the order book.</p>
          )}
          {orderBook && (
            <OrderBookView
              data={orderBook}
              buyLimit={buyLimit}
              sellLimit={sellLimit}
              asksRef={asksRef}
              bidsRef={bidsRef}
              onLoadMoreBuy={() => loadMore('buy')}
              onLoadMoreSell={() => loadMore('sell')}
            />
          )}
        </CardContent>
      </Card>

      )}

      {sub === 'charts' && (
        <Card className="border-t-4 border-t-sky-400">
          <CardContent className="pt-5">
            {orderBook && confirmedIsin ? <MarketCharts snaps={snaps} data={orderBook} isin={confirmedIsin} /> : <p className="py-8 text-center text-gray-500">Load an instrument above to see its charts.</p>}
          </CardContent>
        </Card>
      )}

    </div>
  )
}

function SummaryTile({ label, value }: { label: string; value: number | undefined }) {
  const tones: Record<string, string> = {
    'Buy Orders': 'from-emerald-100 to-teal-50 border-emerald-200 text-emerald-700',
    'Sell Orders': 'from-rose-100 to-pink-50 border-rose-200 text-rose-700',
    Trades: 'from-sky-100 to-indigo-50 border-sky-200 text-sky-700',
    'Stop Orders': 'from-amber-100 to-orange-50 border-amber-200 text-amber-700',
  }
  return (
    <div className={`rounded-2xl border-2 bg-gradient-to-br p-4 text-center shadow-sm transition-all duration-200 hover:shadow-card-hover ${tones[label] || ''}`}>
      <div className="text-2xl font-extrabold">{value ?? '—'}</div>
      <div className="mt-1 text-xs font-bold uppercase tracking-wide opacity-80">{label}</div>
    </div>
  )
}

function withCumulative(orders: OrderBookRow[]) {
  let cum = 0
  const rows = orders.map((o) => {
    cum += Number(o.quantity) || 0
    return { ...o, cum }
  })
  return { rows, total: cum }
}

interface OrderBookViewProps {
  data: OrderBookData
  buyLimit: number
  sellLimit: number
  asksRef: React.RefObject<HTMLDivElement>
  bidsRef: React.RefObject<HTMLDivElement>
  onLoadMoreBuy: () => void
  onLoadMoreSell: () => void
}

// Binance-style spot order book: asks stacked above the spread in red
// (furthest price at top, best ask closest to the spread line), bids
// below in green (best bid closest to the spread), each row's own
// cumulative-depth bar. Resting stop orders (not live matchable
// liquidity) render in a visually distinct darker shade, outside the
// depth ladder.
function OrderBookView({ data, buyLimit, sellLimit, asksRef, bidsRef, onLoadMoreBuy, onLoadMoreSell }: OrderBookViewProps) {
  const buys = data.buy_orders || []
  const sells = data.sell_orders || []
  // Rows that are new or whose quantity changed since the previous picture flash briefly, so a live book is easy to read.
  const prevRef = useRef<Map<string, number>>(new Map())
  const prev = prevRef.current
  const flashOf = (side: string, r: OrderBookRow) => {
    if (prev.size === 0) return ''
    const q = prev.get(`${side}|${r.price}|${r.client ?? ''}`)
    return q === undefined ? 'flash-new' : q !== Number(r.quantity) ? 'flash-chg' : ''
  }
  useEffect(() => {
    const m = new Map<string, number>()
    buys.forEach((r) => m.set(`bid|${r.price}|${r.client ?? ''}`, Number(r.quantity)))
    sells.forEach((r) => m.set(`ask|${r.price}|${r.client ?? ''}`, Number(r.quantity)))
    prevRef.current = m
  })
  const [openKey, setOpenKey] = useState<string | null>(null)
  const toggle = (r: OrderBookRow) => {
    if (r.rid && r.table) setOpenKey((k) => (k === `${r.table}|${r.rid}` ? null : `${r.table}|${r.rid}`))
  }
  const isOpen = (r: OrderBookRow) => !!r.rid && openKey === `${r.table}|${r.rid}`
  const buyStops = data.buy_stop_orders || []
  const sellStops = data.sell_stop_orders || []

  if (buys.length === 0 && sells.length === 0 && buyStops.length === 0 && sellStops.length === 0) {
    return <p className="py-8 text-center text-gray-500">No open orders for this instrument.</p>
  }

  const { rows: bidsByProximity, total: maxBidCum } = withCumulative(buys)
  const { rows: asksByProximity, total: maxAskCum } = withCumulative(sells)
  const asksDisplay = [...asksByProximity].reverse()

  const bestBid = buys[0]?.price
  const bestAsk = sells[0]?.price
  const hasSpread = bestBid != null && bestAsk != null
  const spread = hasSpread ? bestAsk - bestBid : null
  const spreadPct = hasSpread && bestAsk ? ((spread as number) / bestAsk) * 100 : null

  const anyClient = [...buys, ...sells].some((o) => o.client)
  const hasCurrentPrice = data.last_price != null

  return (
    <div className="font-mono-nums">
      {hasCurrentPrice && (
        <div className="flex items-baseline justify-center gap-2 pb-1">
          <span className="text-[10.5px] font-bold uppercase text-gray-500">Current Price</span>
          <span className="text-[15px] font-extrabold text-gray-900">{fmtPrice(data.last_price)}</span>
        </div>
      )}

      <div className="grid grid-cols-3 border-b border-border px-3.5 py-1.5 text-[11px] font-bold uppercase tracking-wide text-gray-500">
        <span>Price</span>
        <span className="text-end">Amount</span>
        <span className="text-end">Client</span>
      </div>

      <div ref={asksRef} className="max-h-64 overflow-y-auto">
        {sells.length >= sellLimit && sells.length > 0 && (
          <button
            className="block w-full border-t border-border bg-muted py-1.5 text-center text-[11px] font-semibold text-gray-500 hover:bg-muted/70 hover:text-gray-900"
            onClick={onLoadMoreSell}
          >
            <ChevronUp className="me-1 inline h-3 w-3" /> Load 100 more sell orders
          </button>
        )}
        {sellStops.length > 0 && (
          <>
            <div className="px-3.5 pb-0.5 pt-1.5 text-[10.5px] font-bold uppercase tracking-wide text-gray-500">
              Sell Stops (trigger price) — {sellStops.length}
            </div>
            {sellStops.map((o, i) => (
              <StopRow key={`sstop-${i}`} row={o} side="sell" open={isOpen(o)} onToggle={() => toggle(o)} />
            ))}
          </>
        )}
        {asksDisplay.length > 0 ? (
          asksDisplay.map((o, i) => <BookRow key={`ask-${i}`} row={o} side="ask" maxCum={maxAskCum} flash={flashOf('ask', o)} open={isOpen(o)} onToggle={() => toggle(o)} />)
        ) : (
          <div className="p-4 text-center text-xs text-gray-400">No sell orders</div>
        )}
      </div>

      <div className="flex items-center justify-center gap-2 border-y border-border bg-gradient-to-r from-muted via-surface to-muted px-3.5 py-2.5">
        <span className="text-[11px] font-semibold text-gray-500">
          {hasSpread ? `Spread: ${fmtPrice(spread)} (${spreadPct?.toFixed(2)}%)` : 'Spread unavailable — one side is empty'}
        </span>
      </div>

      <div ref={bidsRef} className="max-h-64 overflow-y-auto">
        {bidsByProximity.length > 0 ? (
          bidsByProximity.map((o, i) => <BookRow key={`bid-${i}`} row={o} side="bid" maxCum={maxBidCum} flash={flashOf('bid', o)} open={isOpen(o)} onToggle={() => toggle(o)} />)
        ) : (
          <div className="p-4 text-center text-xs text-gray-400">No buy orders</div>
        )}
        {buyStops.length > 0 && (
          <>
            <div className="px-3.5 pb-0.5 pt-1.5 text-[10.5px] font-bold uppercase tracking-wide text-gray-500">
              Buy Stops (trigger price) — {buyStops.length}
            </div>
            {buyStops.map((o, i) => (
              <StopRow key={`bstop-${i}`} row={o} side="buy" open={isOpen(o)} onToggle={() => toggle(o)} />
            ))}
          </>
        )}
        {buys.length >= buyLimit && buys.length > 0 && (
          <button
            className="block w-full border-t border-border bg-muted py-1.5 text-center text-[11px] font-semibold text-gray-500 hover:bg-muted/70 hover:text-gray-900"
            onClick={onLoadMoreBuy}
          >
            <ChevronDown className="me-1 inline h-3 w-3" /> Load 100 more buy orders
          </button>
        )}
      </div>

      {!anyClient && (
        <p className="border-t border-border px-3.5 pb-1 pt-2 text-[11px] text-gray-500">
          Client column not available for this schema.
        </p>
      )}
    </div>
  )
}

// Memoised: a pushed book changes a few rows; the other hundreds keep their DOM. (onToggle is deliberately left out of the comparison:
// it only calls a functional state update with this row's own key, so an older closure behaves identically.)
const BookRow = memo(BookRowImpl, (a, b) =>
  a.side === b.side && a.maxCum === b.maxCum && a.flash === b.flash && a.open === b.open &&
  a.row.price === b.row.price && a.row.quantity === b.row.quantity && a.row.client === b.row.client && a.row.cum === b.row.cum && a.row.rid === b.row.rid)

function BookRowImpl({ row, side, maxCum, flash = '', open, onToggle }: { row: OrderBookRow & { cum: number }; side: 'ask' | 'bid'; maxCum: number; flash?: string; open: boolean; onToggle: () => void }) {
  const pct = maxCum > 0 ? Math.min(100, (row.cum / maxCum) * 100) : 0
  return (
    <>
    <div
      className={`relative grid grid-cols-3 px-3.5 py-[3px] text-[12.5px] font-semibold ${row.rid ? 'cursor-pointer hover:bg-muted/60' : ''} ${flash}`}
      onClick={onToggle}
      title={row.rid ? 'Click to inspect the database row' : undefined}
    >
      {/* BUG FIX: Tailwind's `/opacity` modifier (e.g. bg-danger/10) needs
          the underlying color to be defined in an rgb()-tuple or
          color-mix()-compatible form. This project's tokens are raw CSS
          custom properties (`--danger: #ef4444` referenced as
          `var(--danger)`), which the modifier doesn't reliably resolve
          against -- it silently produced no background at all instead of
          erroring, so the depth bars were invisible. Explicit rgba()
          values (matching the legacy CSS's own .mv-row-ask/.mv-row-bid
          .mv-depth rules exactly) sidestep the color-token format
          entirely and always work. */}
      <div
        className="absolute inset-y-0 end-0 z-0"
        style={{ width: `${pct}%`, backgroundColor: side === 'ask' ? 'rgba(239, 68, 68, 0.14)' : 'rgba(74, 222, 128, 0.16)' }}
      />
      <span className={`relative z-10 ${side === 'ask' ? 'text-danger' : 'text-success'}`}>{fmtPrice(row.price)}</span>
      <span className="relative z-10 text-end text-gray-700">{fmtQty(row.quantity)}</span>
      <span className="relative z-10 text-end text-[11.5px] font-medium text-gray-500">{row.client || '—'}</span>
    </div>
    {open && row.rid && row.table && <OrderRowInspector table={row.table} rid={row.rid} />}
    </>
  )
}

function StopRow({ row, side, open, onToggle }: { row: OrderBookRow; side: 'buy' | 'sell'; open: boolean; onToggle: () => void }) {
  // Stops are deliberately a DARKER green/red than the live book (which uses
  // the light success/danger tokens), with a solid left rail and a stronger
  // tint, so they read as a different class of order at a glance. Explicit
  // rgba/hex (not Tailwind /opacity tokens) for the same reason as BookRow.
  const buy = side === 'buy'
  return (
    <>
    <div
      onClick={onToggle}
      title={row.rid ? 'Click to inspect the database row' : undefined}
      className={`grid grid-cols-3 border-s-4 px-3.5 py-[3px] text-[12.5px] font-bold ${row.rid ? 'cursor-pointer' : ''} ${
        buy ? 'border-fill-success bg-fill-success/15' : 'border-fill-danger bg-fill-danger/15'
      }`}
    >
      <span className={`mono-num ${buy ? 'text-success' : 'text-danger'}`}>{fmtPrice(row.price)}</span>
      <span className="mono-num text-end text-gray-800">{fmtQty(row.quantity)}</span>
      <span className="text-end text-[11.5px] font-medium text-gray-600">{row.client || '—'}</span>
    </div>
    {open && row.rid && row.table && <OrderRowInspector table={row.table} rid={row.rid} />}
    </>
  )
}
