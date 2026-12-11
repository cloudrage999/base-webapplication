"""Real trade history for the charts, from NSC_TTRAN.

The application does not hard-code the NSC_TTRAN layout: the column list (with types and comments) is read from Oracle's own data dictionary
(oracle_refdata.get_column_meta) and the columns that matter are recognised from it:  the instrument, the trade time (a DATE / TIMESTAMP column),
the price and the quantity.  The recognised mapping is shown by GET /api/market/trades/schema and can be set explicitly with the environment variable
MV_TTRAN_MAP='{"isin":"CVAL","time":"HTRAN","price":"PTRAN","qty":"QNGTRAN"}' when the names are not recognised.

The real NSC_TTRAN layout (confirmed from the schema, 2026-11) is recognised first: CVAL instrument, HTRAN TIMESTAMP(6) trade time, PTRAN price,
QNGTRAN quantity, IANU cancellation flag.  DTRAN is only the trade DATE: using it as the time put a whole day into one candle, so a TIMESTAMP column
always wins over a DATE.  Cancelled trades (IANU set, see MV_TTRAN_CANCELLED) are kept out of the candles, and the last few minutes are re-read on every
sync so a trade cancelled after it was copied drops out too.

While somebody watches an instrument, the trades after the last one already copied are read from Oracle (at most every few seconds, an indexed range on
the time column) and stored in Postgres (mv_trades, keyed by the Oracle ROWID so a trade is never counted twice).  Candles are then calculated by Postgres
from those rows: open / high / low / close AND volume, for any timeframe, with no Oracle query per candle.  With no usable TTRAN (no time column, no
access), charts fall back to the ticks recorded from the order book (market_history).
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional

from sqlalchemy import text

logger = logging.getLogger(__name__)

TABLE = "NSC_TTRAN"
SYNC_EVERY_S = float(os.getenv("MV_TRADES_SYNC_S", "3"))
BACKFILL_HOURS = float(os.getenv("MV_TRADES_BACKFILL_H", "24"))
BATCH = 20000
REVISIT_S = float(os.getenv("MV_TRADES_REVISIT_S", "600"))          # how far back a revisit reads, to pick up late cancellations
REVISIT_EVERY_S = float(os.getenv("MV_TRADES_REVISIT_EVERY_S", "60"))  # how often: the 3-second syncs in between read only new trades
_last_revisit: Dict[str, float] = {}
# NSC_TTRAN.IANU: 'A' = cancelled (annulé), 'X' = executed -- confirmed for the production schema (2026-11). Only cancelled trades are left out
# of the candles; executed and blank flags are real trades.  Override with MV_TTRAN_CANCELLED="A,..." if another code appears.
CANCELLED = frozenset(v.strip().upper() for v in os.getenv("MV_TTRAN_CANCELLED", "A").split(",") if v.strip())
KNOWN = {"isin": "CVAL", "time": "HTRAN", "price": "PTRAN", "qty": "QNGTRAN", "cancel": "IANU"}
RETAIN_DAYS = float(os.getenv("MARKET_HISTORY_DAYS", "3"))

_DDL = ["""CREATE TABLE IF NOT EXISTS mv_trades (
    isin TEXT NOT NULL, rid TEXT NOT NULL, ts TIMESTAMPTZ NOT NULL, price DOUBLE PRECISION NOT NULL, qty DOUBLE PRECISION NOT NULL DEFAULT 0,
    PRIMARY KEY (isin, rid))""",
        "ALTER TABLE mv_trades ADD COLUMN IF NOT EXISTS cancelled BOOLEAN NOT NULL DEFAULT false",
        "CREATE INDEX IF NOT EXISTS mv_trades_ts ON mv_trades (isin, ts)"]
_ready = False
_maps: Dict[str, dict] = {}                      # credential fingerprint -> detected mapping (or a reason it failed)
_last_sync: Dict[str, float] = {}
_running: set = set()
_tz: Dict[str, timezone] = {}                    # credential fingerprint -> the database server's UTC offset


async def db_tz(creds) -> timezone:
    """NSC_TTRAN.HTRAN is a TIMESTAMP without a zone, written in the database server's local time (Tehran on the real system). Read that
    offset once (SYSTIMESTAMP) so trades are stored as real instants: otherwise candles were shifted by the offset (3h30) on the chart.
    MV_ORACLE_UTC_OFFSET="+03:30" overrides it; anything unreadable means UTC (the simulator writes UTC)."""
    import oracle_refdata as ora
    from cache import fingerprint
    fp = fingerprint(creds.user, creds.password, creds.dsn)
    if fp in _tz:
        return _tz[fp]
    raw = os.getenv("MV_ORACLE_UTC_OFFSET", "").strip()
    if not raw:
        try:
            rows = await ora._execute_query(creds, "SELECT TO_CHAR(SYSTIMESTAMP, 'TZH:TZM') AS tzoff FROM DUAL")
            raw = str(rows[0][0]).strip() if rows and rows[0] else ""
        except Exception as e:
            logger.info("database time zone unavailable (%s): trade times are taken as UTC", e)
    tz = timezone.utc
    m = re.match(r"^([+-])(\d{1,2}):?(\d{2})$", raw or "")
    if m:
        mins = int(m.group(2)) * 60 + int(m.group(3))
        tz = timezone(timedelta(minutes=mins if m.group(1) == "+" else -mins))
    _tz[fp] = tz
    return tz


# ---- recognising the columns ----------------------------------------------------------------------------------------------------------
_ISIN = re.compile(r"^(CVAL|CISIN|CVALISIN|CODE_?VAL|ISIN|CINSTR)", re.I)
_TIME = re.compile(r"(DATE|DAT|HEURE|HEU|TIME|HMS|TS|STAMP)", re.I)
_PRICE = re.compile(r"(PRICE|PRIX|COURS|^P[A-Z]*TRAN|^PTRAN|^PRI|^P[A-Z]{0,3}$)", re.I)
_QTY = re.compile(r"(QTY|QTE|QTIT|QUANT|QMT|^Q[A-Z]*TRAN|^QT)", re.I)


def detect(meta: Dict[str, Dict]) -> dict:
    """meta: {COLUMN: {type, comment, ...}} -> {'isin','time','price','qty'} or {'error': why, 'columns': [...]}.  Prefers the dictionary comment when it says what a column is."""
    cols = list(meta.items())
    if not cols:
        return {"error": "the column list of NSC_TTRAN could not be read", "columns": []}
    upper = {n.upper() for n, _ in cols}
    cols_out = [{"name": n, "type": m.get("type"), "comment": m.get("comment")} for n, m in cols]
    if all(KNOWN[k] in upper for k in ("isin", "time", "price", "qty")):
        out = {k: v for k, v in KNOWN.items() if v in upper}
        return {**out, "columns": cols_out, "layout": "NSC_TTRAN (known)"}

    def pick(rx_name, types=None, words=(), only_one=False):
        best = None
        typed = [n for n, m in cols if types and any(str(m.get('type') or '').upper().startswith(x) for x in types)]
        for name, m in cols:
            t = str(m.get("type") or "").upper()
            if types and not any(t.startswith(x) for x in types):
                continue
            c = str(m.get("comment") or "").lower()
            score = (2 if any(w in c for w in words) else 0) + (1 if rx_name.search(name) else 0)
            if score and t.startswith("TIMESTAMP"):
                score += 2                             # a TIMESTAMP carries the time of day; a DATE column is often just the day
            if score and (best is None or score > best[0]):
                best = (score, name)
        if best is None and only_one and len(typed) == 1:
            return typed[0]                        # the table's only date/time column is the trade time whatever it is called
        return best[1] if best else None

    num = ("NUMBER", "FLOAT", "BINARY", "INTEGER")
    out = {
        "isin": pick(_ISIN, ("VARCHAR", "CHAR", "NVARCHAR"), ("isin", "instrument", "security", "valeur")),
        "time": pick(_TIME, ("TIMESTAMP", "DATE"), ("time", "date", "heure"), only_one=True),
        "price": pick(_PRICE, num, ("price", "prix", "cours")),
        "qty": pick(_QTY, num, ("quantity", "quantit", "volume")),
    }
    if out["price"] and out["price"] == out["qty"]:
        out["qty"] = None
    missing = [k for k, v in out.items() if not v]
    cancel = next((n for n, m in cols if n.upper() == "IANU" or "cancel" in str(m.get("comment") or "").lower()), None)
    if cancel:
        out["cancel"] = cancel
    if missing:
        return {"error": f"could not recognise: {', '.join(missing)} (a trade time needs a DATE or TIMESTAMP column)", "columns": cols_out, **{k: v for k, v in out.items() if v}}
    return {**out, "columns": cols_out}


def _override() -> Optional[dict]:
    raw = os.getenv("MV_TTRAN_MAP", "").strip()
    if not raw:
        return None
    try:
        m = json.loads(raw)
        if all(re.match(r"^[A-Za-z][A-Za-z0-9_$#]*$", str(m.get(k, ""))) for k in ("isin", "time", "price", "qty")):
            return {k: str(m[k]).upper() for k in ("isin", "time", "price", "qty")}
    except ValueError:
        pass
    logger.warning("MV_TTRAN_MAP is not valid JSON with isin / time / price / qty: ignored")
    return None


async def mapping(creds) -> dict:
    import oracle_refdata as ora
    from cache import fingerprint
    fp = fingerprint(creds.user, creds.password, creds.dsn) if callable(fingerprint) else str(id(creds))
    hit = _maps.get(fp)
    if hit is not None and not hit.get("error"):
        return hit
    ov = _override()
    meta = {}
    try:
        meta = await ora.get_column_meta(creds, TABLE)
    except Exception as e:                           # the dictionary is not readable: an explicit mapping may still work
        logger.info("NSC_TTRAN columns unavailable: %s", e)
    m = {**detect(meta), **(ov or {})}
    if ov and all(m.get(k) for k in ("isin", "time", "price", "qty")):
        m.pop("error", None)
    _maps[fp] = m
    return m


# ---- storage ------------------------------------------------------------------------------------------------------------------------------
def _session():
    from database import AsyncSessionLocal
    return AsyncSessionLocal()


async def ensure() -> None:
    global _ready
    if _ready:
        return
    async with _session() as db:
        for d in _DDL:
            await db.execute(text(d))
        await db.commit()
    _ready = True


def _safe(name: str) -> str:
    if not re.match(r"^[A-Za-z][A-Za-z0-9_$#]*$", name or ""):
        raise ValueError(f"unsafe column name {name!r}")
    return name


async def cursor(isin: str) -> Optional[datetime]:
    await ensure()
    async with _session() as db:
        r = await db.execute(text("SELECT max(ts) FROM mv_trades WHERE isin = :i"), {"i": isin})
        return r.scalar()


async def sync(creds, isin: str) -> int:
    """Copies the trades of `isin` that are newer than the last one already stored (and re-reads the last REVISIT_S seconds, so a trade cancelled
    after it was copied is marked).  Returns how many rows were written."""
    import oracle_refdata as ora
    m = await mapping(creds)
    if m.get("error"):
        return 0
    tz = await db_tz(creds)
    last = await cursor(isin)
    # Oracle compares in its own local time: express the bound in the database's zone, without a zone attached
    # every REVISIT_EVERY_S the last REVISIT_S seconds are read again (late cancellations); the syncs in between start at the newest stored
    # trade, so a busy instrument is not re-read and re-upserted every 3 seconds
    now_m = time.monotonic()
    revisit = bool(last) and now_m - _last_revisit.get(isin, 0.0) >= REVISIT_EVERY_S
    back = timedelta(seconds=REVISIT_S if revisit else 0)
    ref = last.astimezone(tz) if last else datetime.now(tz) - timedelta(hours=BACKFILL_HOURS)
    since = (ref - back).replace(tzinfo=None)
    if revisit or not last:
        _last_revisit[isin] = now_m
    t, p, q, i = _safe(m["time"]), _safe(m["price"]), _safe(m["qty"]), _safe(m["isin"])
    c = _safe(m["cancel"]) if m.get("cancel") else None
    flag = f"NVL(TRIM({c}), ' ')" if c else "' '"
    # an indexed range on the time column; rows already stored are updated in place by the ROWID key (late cancellations)
    sql = (f"SELECT * FROM (SELECT ROWIDTOCHAR(ROWID), {t}, {p}, {q}, {flag} FROM {TABLE} WHERE {i} = :i AND {t} >= :s ORDER BY {t}) "
           f"WHERE ROWNUM <= {BATCH}")
    rows = await ora._execute_query(creds, sql, {"i": isin, "s": since})
    if not rows:
        return 0
    data = []
    for rid, ts, price, qty, fl in rows:
        if ts is None or price is None:
            continue
        if isinstance(ts, str):
            ts = datetime.fromisoformat(ts.replace("T", " ")[:26])
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=tz)                     # a real instant: Postgres stores it correctly whatever its own zone
        data.append({"i": isin, "r": str(rid), "t": ts, "p": float(price), "q": float(qty or 0),
                     "x": str(fl or "").strip().upper() in CANCELLED})
    if not data:
        return 0
    await ensure()
    async with _session() as db:
        res = await db.execute(text(
            "INSERT INTO mv_trades (isin, rid, ts, price, qty, cancelled) VALUES (:i, :r, :t, :p, :q, :x) "
            "ON CONFLICT (isin, rid) DO UPDATE SET cancelled = EXCLUDED.cancelled WHERE mv_trades.cancelled IS DISTINCT FROM EXCLUDED.cancelled"), data)
        await db.commit()
        n = res.rowcount if res.rowcount is not None and res.rowcount >= 0 else len(data)
    return n


def schedule(creds, isin: str) -> None:
    """Called by the live feed for every order book it loads: starts one background sync per instrument, at most every SYNC_EVERY_S. Never raises or waits."""
    try:
        now = time.monotonic()
        if not isin or isin in _running or now - _last_sync.get(isin, 0) < SYNC_EVERY_S:
            return
        _last_sync[isin] = now
        _running.add(isin)

        async def go():
            try:
                await sync(creds, isin)
            except Exception as e:
                logger.info("trades sync for %s skipped: %s", isin, e)
            finally:
                _running.discard(isin)
        asyncio.get_running_loop().create_task(go())
    except Exception:
        logger.exception("trades history: schedule failed")


async def count(isin: str) -> int:
    await ensure()
    async with _session() as db:
        return int((await db.execute(text("SELECT count(*) FROM mv_trades WHERE isin = :i AND NOT cancelled"), {"i": isin})).scalar() or 0)


async def candles(isin: str, period_s: int, limit: int) -> Optional[List[dict]]:
    """OHLC + volume from the stored trades; None when there are none for this instrument (the caller falls back to ticks)."""
    await ensure()
    period_s = max(1, min(int(period_s), 86400))
    limit = max(1, min(int(limit), 2000))
    async with _session() as db:
        r = await db.execute(text("""
            WITH g AS (
              SELECT floor(extract(epoch FROM ts) / :p) AS b, (array_agg(price ORDER BY ts, rid))[1] AS f, max(price) AS hi, min(price) AS lo,
                     (array_agg(price ORDER BY ts DESC, rid DESC))[1] AS c, sum(qty) AS v, count(*) AS n
              FROM mv_trades WHERE isin = :i AND NOT cancelled AND ts >= now() - make_interval(secs => :span) GROUP BY 1),
            k AS (SELECT *, coalesce(lag(c) OVER (ORDER BY b), f) AS o FROM g)
            SELECT b * :p * 1000 AS t, o, greatest(hi, o) AS h, least(lo, o) AS l, c, n, v FROM k ORDER BY b DESC LIMIT :l"""),
            # the whole kept history (the newest `limit` periods that had trades): a quiet instrument still shows its last real candles,
            # the chart continues them flat up to now, instead of falling back to order-book samples (no wicks, no real volume)
            {"i": isin, "p": period_s, "span": RETAIN_DAYS * 86400, "l": limit})
        rows = list(reversed(r.mappings().all()))
    if not rows:
        return None
    return [{"t": int(x["t"]), "o": x["o"], "h": x["h"], "l": x["l"], "c": x["c"], "n": x["n"], "v": x["v"]} for x in rows]


async def prune() -> None:
    try:
        async with _session() as db:
            await db.execute(text("DELETE FROM mv_trades WHERE ts < now() - make_interval(secs => :s)"), {"s": RETAIN_DAYS * 86400})
            await db.commit()
    except Exception:
        logger.exception("trades history: prune failed")
