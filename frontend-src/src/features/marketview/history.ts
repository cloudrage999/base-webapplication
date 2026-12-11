import type { OrderBookData } from '@/types/api'
import { apiFetch } from '@/lib/api'

/** One look at the book: what the live feed delivered at time `t` (ms). `lv` is the resting quantity per price (sold = negative).
 *  `px` is the price the price charts follow: the last price, or the middle of best bid/ask while no trade has happened yet. */
export interface Snap { t: number; last: number | null; bid: number | null; ask: number | null; bq: number; aq: number; lv: [number, number][]; px?: number | null; srv?: boolean }

/** Nobody watched the instrument between a and b, so nothing is known about that time. The server writes a heartbeat row every 30 s while
 *  the book is watched (backend market_history.record), so a longer silence in the SERVER history is a real hole. Snapshots taken live by
 *  this page drop unchanged books, so their silences only mean "quiet": the last value really held, the step line stays continuous. */
export const GAP_MS = 75_000
export const isGap = (a: Snap, b: Snap) => b.t - a.t > GAP_MS && (!!a.srv || !!b.srv)

const MAX = 4000
const LV = 60
const store = new Map<string, Snap[]>()      // per instrument, most recently used last
const liveFrom = new Map<string, number>()   // when this page first saw the live feed of an instrument (older ticks come from the server, thinned)
export const liveSince = (isin: string): number | null => liveFrom.get(isin) ?? null
const MAX_INSTRUMENTS = 6                    // the cache is bounded: the least recently used instrument is dropped first
let serverVersion: number | null = null      // changes when the server's history is erased: a cache from before that is no longer true
const touch = (isin: string, h: Snap[]) => { store.delete(isin); store.set(isin, h); while (store.size > MAX_INSTRUMENTS) store.delete(store.keys().next().value as string) }

/** Keeps what the live feed showed for an instrument, so the charts have a past to draw. It is kept in memory while you switch tabs and in this
 *  browser (IndexedDB, per user) so a refresh or a log out / log in brings it back; it is erased when the hub disconnects. */
export function record(isin: string, d: OrderBookData, t = Date.now()): Snap[] {
  const rows = (rs: OrderBookData['buy_orders'] | undefined, sign: 1 | -1, m: Map<number, number>) => rs?.forEach((r) => {
    const p = Number(r.price), q = Number(r.quantity)
    if (r.price == null || !Number.isFinite(p) || p <= 0 || !Number.isFinite(q)) return
    m.set(p, (m.get(p) ?? 0) + sign * q)
  })
  const b = new Map<number, number>(), a = new Map<number, number>()
  rows(d.buy_orders, 1, b); rows(d.sell_orders, -1, a)
  let bid: number | null = null, ask: number | null = null
  for (const k of b.keys()) if (bid === null || k > bid) bid = k
  for (const k of a.keys()) if (ask === null || k < ask) ask = k
  const sum = (m: Map<number, number>) => { let s = 0; for (const v of m.values()) s += Math.abs(v); return s }
  const last = d.last_price ?? null
  const px = last ?? (bid != null && ask != null ? (bid + ask) / 2 : bid ?? ask)
  // the levels kept are the ones NEAREST the middle (what the depth, the volume-at-price and the liquidity map draw), not the biggest: a small level
  // next to the best price must never be dropped for a large one far away
  const mid = bid != null && ask != null ? (bid + ask) / 2 : (px ?? 0)
  const lv: [number, number][] = [...b.entries(), ...a.entries()].sort((x, y) => Math.abs(x[0] - mid) - Math.abs(y[0] - mid)).slice(0, LV)
  const s: Snap = { t, last, bid, ask, bq: sum(b), aq: sum(a), lv, px }
  if (!liveFrom.has(isin)) liveFrom.set(isin, t)
  const h = store.get(isin) ?? []
  const p = h[h.length - 1]
  // identical to the previous look (same prices, same totals, same levels): nothing to add
  if (p && p.last === s.last && p.bid === s.bid && p.ask === s.ask && p.bq === s.bq && p.aq === s.aq && p.lv.length === s.lv.length && p.lv.every((x, i) => x[0] === s.lv[i][0] && x[1] === s.lv[i][1])) return h
  const n = h.length >= MAX ? h.slice(h.length - MAX + 1) : h.slice()
  n.push(s); touch(isin, n)
  return n
}
export const history = (isin: string) => store.get(isin) ?? []

// ── history kept by the server ─────────────────────────────────────────────────────────────────────────────────────────────────────────
// The backend records every order book its live feed loads (Postgres table mv_ticks), so the past is the same in every browser, survives a
// refresh / log out / log in, and does not depend on this page having been open.
export function setHistoryOwner(_name: string | null | undefined) { /* history is stored on the server, not per browser user */ }

interface ServerTick { t: number; last: number | null; bid: number | null; ask: number | null; bq: number; aq: number; lv: [number, number][]; px: number | null }
const toSnaps = (ticks: ServerTick[], carry: [number, number][] = []): Snap[] => ticks.map((x) => {
  if (x.lv?.length) carry = x.lv                 // ticks stored without levels take the levels of the tick before: no holes in the liquidity map
  return { t: x.t, last: x.last, bid: x.bid, ask: x.ask, bq: x.bq, aq: x.aq, lv: x.lv?.length ? x.lv : carry, px: x.px, srv: true }
})

/** Loads the stored past of an instrument (merged in front of anything already seen on this page). Returns the full history. */
export async function restore(isin: string, minutes = 240): Promise<Snap[]> {
  if (!isin) return history(isin)
  try {
    const r = await apiFetch<{ ticks: ServerTick[]; version?: number }>(`/api/market/history?isin=${encodeURIComponent(isin)}&minutes=${minutes}&max_points=1500`)
    if (r.version != null) {
      if (serverVersion != null && r.version !== serverVersion) store.clear()        // the server erased its history since this page cached anything
      serverVersion = r.version
    }
    const saved = toSnaps(r.ticks ?? [])
    if (saved.length) {
      const cur = store.get(isin) ?? []
      const from = cur.length ? cur[0].t : Infinity
      touch(isin, [...saved.filter((s) => s.t < from), ...cur].slice(-MAX))
    }
  } catch { /* the server could not answer: the charts start from what this page sees */ }
  return history(isin)
}

/** Brings the cache up to date by asking only for what is NEW since its last tick (a tab coming back to the front, a reconnect). */
export async function refresh(isin: string): Promise<Snap[]> {
  const cur = store.get(isin) ?? []
  if (!isin || !cur.length) return restore(isin)
  try {
    const r = await apiFetch<{ ticks: ServerTick[]; version?: number }>(`/api/market/history?isin=${encodeURIComponent(isin)}&since_ms=${cur[cur.length - 1].t}`)
    if (r.version != null && serverVersion != null && r.version !== serverVersion) { store.delete(isin); serverVersion = r.version; return restore(isin) }
    const fresh = toSnaps((r.ticks ?? []).filter((x) => x.t > cur[cur.length - 1].t), cur[cur.length - 1].lv)
    if (fresh.length) touch(isin, [...cur, ...fresh].slice(-MAX))
  } catch { /* keep what is cached */ }
  return history(isin)
}

/** Forget what this page holds (the server keeps its record). */
export function clearAll() { store.clear(); liveFrom.clear(); serverVersion = null }
