"""Market View history, kept on the server (Postgres) so charts survive a refresh, a log out / log in, another browser, another user.

What is stored: one row per instrument per second at most -- the last price (NSC_TVALDYN.PAVTDRCOTVAL as delivered with the order book),
best bid / best ask, the resting quantity on each side, and every ~5 s the nearest price levels (for the liquidity map / volume at price).
It is recorded from the SAME order-book feed the viewers already watch (market_feed.MarketFeeds), so it adds no Oracle query: history exists
for the periods somebody was watching the instrument.  Rows older than MARKET_HISTORY_DAYS (default 3) are deleted once an hour.

Writes are buffered and flushed in one INSERT every 2 s (Postgres is not a hot path in this app); the unique (isin, ts) key makes the
several backend processes harmless: the same second from two processes is stored once.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import text

logger = logging.getLogger(__name__)

RETAIN_DAYS = float(os.getenv("MARKET_HISTORY_DAYS", "3"))
LEVELS = 40                     # nearest price levels kept with a tick
LEVELS_EVERY_S = 5.0
FLUSH_S = 2.0

_DDL = [
    """CREATE TABLE IF NOT EXISTS mv_ticks (
        isin TEXT NOT NULL, ts TIMESTAMPTZ NOT NULL,
        last DOUBLE PRECISION, bid DOUBLE PRECISION, ask DOUBLE PRECISION,
        bq DOUBLE PRECISION NOT NULL DEFAULT 0, aq DOUBLE PRECISION NOT NULL DEFAULT 0,
        lv JSONB, PRIMARY KEY (isin, ts))""",
]

_ready = False
_version = int(time.time())       # changes when history is erased (clear): clients holding a cache compare it
_buf: List[tuple] = []
_last: Dict[str, tuple] = {}            # isin -> (epoch second, signature, epoch of last lv)
_task: Optional[asyncio.Task] = None
_pruned_at = 0.0


def _session():
    from database import AsyncSessionLocal
    return AsyncSessionLocal()


async def ensure() -> None:
    global _ready
    if _ready:
        return
    async with _session() as db:
        for ddl in _DDL:
            await db.execute(text(ddl))
        await db.commit()
    _ready = True


def _num(v: Any) -> Optional[float]:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f == f and f not in (float("inf"), float("-inf")) else None


def snapshot(data: Dict[str, Any]) -> Optional[dict]:
    """The numbers a chart needs from one order-book payload (same rules the browser used: rows without a price are not on the ladder)."""
    buys: Dict[float, float] = {}
    sells: Dict[float, float] = {}
    for rows, side in ((data.get("buy_orders") or [], buys), (data.get("sell_orders") or [], sells)):
        for r in rows:
            p, q = _num(r.get("price")), _num(r.get("quantity"))
            if p is None or p <= 0 or q is None:
                continue
            side[p] = side.get(p, 0.0) + q
    bid = max(buys) if buys else None
    ask = min(sells) if sells else None
    last = _num(data.get("last_price"))
    if last is None and bid is None and ask is None:
        return None
    px = last if last is not None else ((bid + ask) / 2 if bid is not None and ask is not None else (bid if bid is not None else ask))
    mid = (bid + ask) / 2 if bid is not None and ask is not None else (px or 0.0)
    lv = sorted([(p, q) for p, q in buys.items()] + [(p, -q) for p, q in sells.items()], key=lambda x: abs(x[0] - mid))[:LEVELS]
    return {"last": last, "bid": bid, "ask": ask, "bq": sum(buys.values()), "aq": sum(sells.values()), "lv": [[p, q] for p, q in lv], "px": px}


def record(isin: str, data: Any) -> None:
    """Called by the feed for every order book it loads. Never raises, never waits."""
    try:
        if not isin or not isinstance(data, dict):
            return
        s = snapshot(data)
        if s is None:
            return
        now = time.time()
        sec = int(now)
        sig = (s["last"], s["bid"], s["ask"], s["bq"], s["aq"], tuple(map(tuple, s["lv"][:6])))
        prev = _last.get(isin)
        if prev and (prev[0] == sec or (prev[1] == sig and sec - prev[0] < 30)):
            return                                   # the same second, or nothing changed (a row is still written every 30 s as a heartbeat)
        with_lv = (not prev) or now - prev[2] >= LEVELS_EVERY_S
        _last[isin] = (sec, sig, now if with_lv else (prev[2] if prev else now))
        _buf.append((isin, datetime.fromtimestamp(sec, timezone.utc), s["last"], s["bid"], s["ask"], s["bq"], s["aq"], json.dumps(s["lv"]) if with_lv else None))
        _start()
    except Exception:
        logger.exception("market history: record failed")


def _start() -> None:
    global _task
    if _task is None or _task.done():
        try:
            _task = asyncio.get_running_loop().create_task(_flusher())
        except RuntimeError:
            pass


async def flush() -> int:
    global _buf
    if not _buf:
        return 0
    rows, _buf = _buf, []
    try:
        await ensure()
        async with _session() as db:
            await db.execute(text("""INSERT INTO mv_ticks (isin, ts, last, bid, ask, bq, aq, lv)
                VALUES (:isin, :ts, :last, :bid, :ask, :bq, :aq, CAST(:lv AS JSONB)) ON CONFLICT (isin, ts) DO NOTHING"""),
                [dict(isin=r[0], ts=r[1], last=r[2], bid=r[3], ask=r[4], bq=r[5], aq=r[6], lv=r[7]) for r in rows])
            await db.commit()
        return len(rows)
    except Exception:
        logger.exception("market history: flush failed (%d rows dropped)", len(rows))
        return 0


async def _prune() -> None:
    global _pruned_at
    if time.time() - _pruned_at < 3600:
        return
    _pruned_at = time.time()
    try:
        async with _session() as db:
            await db.execute(text("DELETE FROM mv_ticks WHERE ts < now() - make_interval(secs => :s)"), {"s": RETAIN_DAYS * 86400})
            await db.commit()
        import trades_history
        await trades_history.prune()
    except Exception:
        logger.exception("market history: prune failed")


async def _flusher() -> None:
    try:
        while True:
            await asyncio.sleep(FLUSH_S)
            await flush()
            await _prune()
            if not _buf and not any(time.time() - v[0] < 120 for v in _last.values()):
                return                                # idle: the task ends, the next record() starts it again
    except asyncio.CancelledError:
        await flush()


# ---- reading ---------------------------------------------------------------------------------------------------------------------------
async def series(isin: str, minutes: float = 60, max_points: int = 1500, since_ms: Optional[int] = None) -> Dict[str, Any]:
    """Ticks of the last `minutes`, thinned to at most `max_points` (the last tick of each time bucket), oldest first. Rows carry the levels when stored.
    With `since_ms` only the ticks stored AFTER that moment are returned, unthinned (an incremental refresh: a client that already holds the past asks
    only for what is new). `version` changes whenever the stored history is erased, so a client can drop a cache that is no longer true."""
    await flush()
    await ensure()
    if since_ms is not None:
        async with _session() as db:
            r = await db.execute(text("""SELECT extract(epoch FROM ts) * 1000 AS t, last, bid, ask, bq, aq, lv FROM mv_ticks
                WHERE isin = :i AND ts > to_timestamp(:s / 1000.0) ORDER BY ts LIMIT 5000"""), {"i": isin, "s": int(since_ms)})
            rows = r.mappings().all()
        return {"isin": isin, "since": int(since_ms), "ticks": [_tick(x) for x in rows], "version": _version, "retain_days": RETAIN_DAYS}
    minutes = max(1.0, min(float(minutes), RETAIN_DAYS * 1440))
    bucket = max(1, int(minutes * 60 / max(50, min(int(max_points), 5000))))
    async with _session() as db:
        r = await db.execute(text("""
            SELECT DISTINCT ON (b) extract(epoch FROM ts) * 1000 AS t, last, bid, ask, bq, aq, lv FROM (
              SELECT *, floor(extract(epoch FROM ts) / :bk) AS b FROM mv_ticks WHERE isin = :i AND ts >= now() - make_interval(mins => :m)) x
            ORDER BY b, ts DESC"""), {"i": isin, "m": minutes, "bk": bucket})
        rows = r.mappings().all()
    return {"isin": isin, "minutes": minutes, "bucket_s": bucket, "ticks": [_tick(x) for x in rows], "version": _version, "retain_days": RETAIN_DAYS}


def _tick(x) -> dict:
    lv = x["lv"]
    if isinstance(lv, str):
        lv = json.loads(lv)
    last, bid, ask = x["last"], x["bid"], x["ask"]
    px = last if last is not None else ((bid + ask) / 2 if bid is not None and ask is not None else (bid if bid is not None else ask))
    return {"t": int(x["t"]), "last": last, "bid": bid, "ask": ask, "bq": x["bq"], "aq": x["aq"], "lv": lv or [], "px": px}


async def candles(isin: str, period_s: int = 60, limit: int = 300) -> Dict[str, Any]:
    """OHLC candles computed by Postgres over the stored ticks (price = last price, or the middle while nothing has traded)."""
    await flush()
    await ensure()
    period_s = max(1, min(int(period_s), 86400))
    limit = max(1, min(int(limit), 2000))
    try:                                           # real trades (NSC_TTRAN) when they are available: OHLC and volume; else the recorded order-book ticks
        import trades_history
        real = await trades_history.candles(isin, period_s, limit)
        if real:
            return {"isin": isin, "period_s": period_s, "source": "trades", "candles": real}
    except Exception:
        logger.exception("market history: trades candles failed, using ticks")
    async with _session() as db:
        r = await db.execute(text("""
            WITH g AS (
              SELECT floor(extract(epoch FROM ts) / :p) AS b, (array_agg(px ORDER BY ts))[1] AS f, max(px) AS hi, min(px) AS lo,
                     (array_agg(px ORDER BY ts DESC))[1] AS c, count(*) AS n
              FROM (SELECT ts, coalesce(last, (bid + ask) / 2, bid, ask) AS px FROM mv_ticks WHERE isin = :i AND ts >= now() - make_interval(secs => :span)) x
              WHERE px IS NOT NULL GROUP BY 1),
            k AS (SELECT *, coalesce(lag(c) OVER (ORDER BY b), f) AS o FROM g)
            -- a candle opens where the one before it closed (the price was already there when the period began), then follows the samples
            SELECT b * :p * 1000 AS t, o, greatest(hi, o) AS h, least(lo, o) AS l, c, n FROM k ORDER BY b DESC LIMIT :l"""),
            {"i": isin, "p": period_s, "span": min(RETAIN_DAYS * 86400, period_s * limit * 1.0), "l": limit})
        rows = list(reversed(r.mappings().all()))
    return {"isin": isin, "period_s": period_s, "source": "ticks", "candles": [{"t": int(x["t"]), "o": x["o"], "h": x["h"], "l": x["l"], "c": x["c"], "n": x["n"]} for x in rows]}


async def clear(isin: Optional[str] = None) -> int:
    await flush()
    await ensure()
    async with _session() as db:
        r = await db.execute(text("DELETE FROM mv_ticks" + (" WHERE isin = :i" if isin else "")), {"i": isin} if isin else {})
        try:
            await db.execute(text("DELETE FROM mv_trades" + (" WHERE isin = :i" if isin else "")), {"i": isin} if isin else {})
        except Exception:
            pass                                        # the table is created on first use
        await db.commit()
        _last.pop(isin, None) if isin else _last.clear()
        global _version
        _version = int(time.time() * 1000)
        return r.rowcount or 0
