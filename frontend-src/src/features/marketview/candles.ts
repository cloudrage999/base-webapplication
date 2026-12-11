import type { Snap } from './history'

export interface Candle { t: number; o: number; h: number; l: number; c: number; n: number; v?: number }

/** Candles the way a charting platform (TradingView) draws a price series:
 *  - time is continuous: a period with no change still gets its candle (flat, at the previous close) and the newest candle is always the
 *    current period, so the chart moves every second even when the price does not;
 *  - a candle opens where the previous one closed (the price was already there when the period began), then follows every price seen in it;
 *  - past candles come from the database (exact for every timeframe); from the moment this page started watching, the live feed builds them,
 *    so the last candle moves with every update.
 *  `db` and the live ticks are never mixed inside one candle: for the period the page started in, the database's candle is kept. */
export function buildCandles(db: Candle[], snaps: Snap[], liveFrom: number | null, p: number, now: number, fillBuckets = 800): Candle[] {
  const liveB = liveFrom == null ? Infinity : Math.floor(liveFrom / p) * p
  const byT = new Map<number, Candle>()
  for (const c of db) if (c.t <= liveB) byT.set(c.t, { ...c })
  const local: Candle[] = []
  for (const s of snaps) {
    if (liveFrom != null && s.t < liveFrom) continue
    const v = s.px ?? s.last
    if (v == null) continue
    const b = Math.floor(s.t / p) * p, c = local[local.length - 1]
    if (c && c.t === b) { c.h = Math.max(c.h, v); c.l = Math.min(c.l, v); c.c = v; c.n++ } else local.push({ t: b, o: v, h: v, l: v, c: v, n: 1 })
  }
  if (liveFrom == null) for (const c of local) byT.set(c.t, c)      // no live feed yet on this page: whatever the snapshots hold
  else for (const c of local) if (c.t > liveB || !byT.has(c.t)) byT.set(c.t, c)
  const out = [...byT.values()].sort((a, b) => a.t - b.t)
  if (!out.length) return out
  const nowB = Math.floor(now / p) * p
  // time continuity: flat candles for the quiet periods, up to the current one (only the recent stretch, so a long history stays cheap)
  const from = Math.max(out[0].t, nowB - fillBuckets * p)
  const filled: Candle[] = out.filter((c) => c.t < from)
  let prev: Candle | undefined = filled[filled.length - 1]
  const at = new Map(out.map((c) => [c.t, c]))
  for (let t = from; t <= Math.max(nowB, out[out.length - 1].t); t += p) {
    let c = at.get(t)
    if (!c) { if (!prev) { prev = undefined; continue } c = { t, o: prev.c, h: prev.c, l: prev.c, c: prev.c, n: 0 } }
    filled.push(c); prev = c
  }
  // continuity: open = previous close
  for (let i = 1; i < filled.length; i++) { const q = filled[i], pc = filled[i - 1].c; if (q.n > 0 || q.o !== pc) { q.o = pc; q.h = Math.max(q.h, pc); q.l = Math.min(q.l, pc) } }
  return filled
}
