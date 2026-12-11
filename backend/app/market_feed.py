"""Market View live feed: the server pushes order-book / summary changes over the user's existing WebSocket.

Why not a fixed browser timer: N browsers x a 2 s timer = N x 0.5 queries/s for data that mostly does not change.  Here

* ONE poll loop exists per distinct view (credentials fingerprint + instrument + limits), however many users watch it;
  across backends the Oracle query itself is deduplicated by cache.SharedCache (Redis lock), so the database sees one
  query per interval for the whole cluster.
* The interval ADAPTS: it never drops below MARKET_VIEW_MIN_INTERVAL_MS, grows when queries are slow (a query that takes
  200 ms is not repeated more often than every 200 ms x MARKET_VIEW_LOAD_FACTOR, so a slow Oracle is never hammered) and
  stretches towards MARKET_VIEW_MAX_INTERVAL_SECONDS while nothing changes; the first change snaps it back to the minimum.
* Only CHANGES are sent (hash of the payload without its timestamp) plus a small heartbeat, so a quiet book costs the
  network almost nothing.
* A loop exists only while somebody watches: the browser unsubscribes when the tab is hidden / the instrument changes /
  the socket closes, and the loop ends with its last subscriber.
* Errors back off exponentially (to 30 s) and are reported once per change, not every cycle.
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import time
from typing import Any, Awaitable, Callable, Dict, Optional, Set, Tuple

import orjson

import market_history

logger = logging.getLogger(__name__)

HEARTBEAT_S = 20.0
MAX_ERR_BACKOFF_S = 30.0


def _digest(data: Any) -> str:
    """Hash of the payload without its volatile fields (as_of, stale)."""
    if isinstance(data, dict):
        data = {k: v for k, v in data.items() if k not in ("as_of", "stale")}
    return hashlib.blake2b(orjson.dumps(data, option=orjson.OPT_SORT_KEYS), digest_size=12).hexdigest()


class Budget:
    """Token bucket per database login: `rate` queries/second summed over ALL feeds of that login (burst = 2 s worth).
    Feeds waiting for a token are served in arrival order, so a crowded login degrades every view a little instead of
    starving some and flooding Oracle."""

    def __init__(self):
        self.tokens, self.t = 4.0, time.monotonic()
        self.lock = asyncio.Lock()
        self.waited_ms = 0.0

    async def take(self, rate: float) -> float:
        t0 = time.monotonic()
        async with self.lock:                      # the lock IS the fair queue (asyncio.Lock is FIFO)
            while True:
                now = time.monotonic()
                self.tokens = min(rate * 2.0, self.tokens + (now - self.t) * rate)
                self.t = now
                if self.tokens >= 1.0:
                    self.tokens -= 1.0
                    break
                await asyncio.sleep((1.0 - self.tokens) / rate)
        w = (time.monotonic() - t0) * 1000.0
        self.waited_ms += w
        return w


class Feed:
    def __init__(self, key: str, kind: str, fp: str, loader: Callable[[], Awaitable[Any]], cache_key: str):
        self.key, self.kind, self.fp, self.loader, self.cache_key = key, kind, fp, loader, cache_key
        self.subs: Dict[int, Set[str]] = {}            # user_id -> subscription ids
        self.task: Optional[asyncio.Task] = None
        self.wake = asyncio.Event()
        self.last_data: Any = None
        self.digest = ""
        self.unchanged = 0
        self.errors = 0
        self.last_error = ""
        self.last_push = 0.0
        self.seq = 0
        self.interval_s = 0.0
        self.last_query_ms = 0.0
        self.throttled_ms = 0.0
        self.want: Dict[Tuple[int, str], float] = {}   # (user, sub) -> the refresh interval that viewer asked for (s)


class MarketFeeds:
    """send(user_id, message) delivers a frame to the user's sockets; cfg(key) -> str reads System Configuration;
    load_cached(cache_key, loader, ttl_s) is SharedCache.get_or_load."""

    def __init__(self, send: Callable[[int, dict], Awaitable[Any]], cfg: Callable[[str], Awaitable[str]],
                 load_cached: Callable[[str, Callable[[], Awaitable[Any]], float], Awaitable[Any]]):
        self.send, self.cfg, self.load_cached = send, cfg, load_cached
        self.feeds: Dict[str, Feed] = {}
        self._sems: Dict[str, asyncio.Semaphore] = {}
        self._budgets: Dict[str, Budget] = {}
        self.pokes = 0
        self.pushed = self.suppressed = self.queries = 0

    # ---- settings (read at every cycle, so a change in System Configuration applies without a restart) ------
    async def _f(self, key: str, default: float) -> float:
        try:
            return float(await self.cfg(key))
        except Exception:
            return default

    async def settings(self) -> Tuple[float, float, float, int]:
        mn = max(0.25, (await self._f("MARKET_VIEW_MIN_INTERVAL_MS", 1000)) / 1000.0)
        mx = max(mn, await self._f("MARKET_VIEW_MAX_INTERVAL_SECONDS", 10))
        fac = max(1.0, await self._f("MARKET_VIEW_LOAD_FACTOR", 5))
        cap = int(await self._f("MARKET_VIEW_MAX_FEEDS", 200))
        return mn, mx, fac, cap

    # ---- public API ------------------------------------------------------------------------------------------
    async def subscribe(self, user_id: int, sub_id: str, key: str, kind: str, fp: str, loader, cache_key: str, min_ms: Optional[float] = None) -> dict:
        _, _, _, cap = await self.settings()
        f = self.feeds.get(key)
        if f is None:
            if len(self.feeds) >= cap:
                return {"ok": False, "reason": "busy", "message": f"Too many live market views on this server ({cap}); falling back to slow refresh."}
            f = self.feeds[key] = Feed(key, kind, fp, loader, cache_key)
        f.subs.setdefault(user_id, set()).add(sub_id)
        if min_ms:
            f.want[(user_id, sub_id)] = max(0.25, min(float(min_ms), 300000.0) / 1000.0)
        else:
            f.want.pop((user_id, sub_id), None)
        if f.last_data is not None:                           # a late joiner gets the current picture at once
            await self._deliver(f, [(user_id, sub_id)], f.last_data, snapshot=True)
        f.wake.set()
        if f.task is None or f.task.done():
            f.task = asyncio.get_running_loop().create_task(self._run(f))
        return {"ok": True}

    def unsubscribe(self, user_id: int, sub_id: Optional[str] = None) -> None:
        for key in list(self.feeds):
            f = self.feeds[key]
            ids = f.subs.get(user_id)
            if ids is None:
                continue
            if sub_id is None:
                for x in ids:
                    f.want.pop((user_id, x), None)
                ids.clear()
            else:
                ids.discard(sub_id)
                f.want.pop((user_id, sub_id), None)
            if not ids:
                f.subs.pop(user_id, None)
            if not f.subs:
                self._stop(key)

    def drop_user(self, user_id: int) -> None:
        self.unsubscribe(user_id, None)

    def poke(self, user_id: int) -> None:
        """The user's own trading activity (a fill / response arrived) probably changed the book: look soon rather than
        waiting out a stretched quiet-book interval. Still never sooner than the minimum interval, still one shared query."""
        for f in self.feeds.values():
            if user_id in f.subs and f.kind == "orderbook":
                f.unchanged = 0
                f.wake.set()
                self.pokes += 1

    def refresh(self, user_id: int, sub_id: str) -> None:
        for f in self.feeds.values():
            if sub_id in f.subs.get(user_id, ()):
                f.wake.set()

    def stats(self) -> dict:
        return {"feeds": len(self.feeds), "subscribers": sum(len(f.subs) for f in self.feeds.values()),
                "pushed": self.pushed, "suppressed_unchanged": self.suppressed, "queries": self.queries,
                "pokes": self.pokes, "throttled_ms_total": int(sum(b.waited_ms for b in self._budgets.values()))}

    # ---- internals --------------------------------------------------------------------------------------------
    def _stop(self, key: str) -> None:
        f = self.feeds.pop(key, None)
        if f and f.task and not f.task.done():
            f.task.cancel()

    async def _deliver(self, f: Feed, targets, data: Any, snapshot: bool = False, heartbeat: bool = False, error: str = "") -> None:
        for uid, sid in targets:
            msg: Dict[str, Any] = {"type": "market_feed", "sub": sid, "kind": f.kind, "seq": f.seq, "interval_ms": int(f.interval_s * 1000),
                                   "query_ms": int(f.last_query_ms), "throttled_ms": int(f.throttled_ms)}
            if error:
                msg["error"] = error
            elif heartbeat:
                msg["heartbeat"] = True
                msg["as_of"] = (data or {}).get("as_of") if isinstance(data, dict) else None
            else:
                msg["data"] = data
                msg["snapshot"] = snapshot
            try:
                await self.send(uid, msg)
            except Exception:
                logger.debug("market feed send failed", exc_info=True)

    def _targets(self, f: Feed):
        return [(u, s) for u, ids in f.subs.items() for s in ids]

    def _budget(self, fp: str) -> Budget:
        b = self._budgets.get(fp)
        if b is None:
            b = self._budgets[fp] = Budget()
        return b

    def _sem(self, fp: str) -> asyncio.Semaphore:
        s = self._sems.get(fp)
        if s is None:
            s = self._sems[fp] = asyncio.Semaphore(2)         # at most 2 concurrent market queries per database login
        return s

    def _metered(self, f: Feed, qps: float, loader):
        async def go():
            f.throttled_ms = await self._budget(f.fp).take(qps)
            return await loader()
        return go

    async def _run(self, f: Feed) -> None:
        try:
            while f.subs:
                mn, mx, fac, _ = await self.settings()
                if f.want:                                   # viewers may ask for a SLOWER refresh (never faster than the server minimum)
                    mn = max(mn, min(f.want.values()))
                    mx = max(mx, mn)
                t0 = time.monotonic()
                try:
                    qps = max(1.0, await self._f("MARKET_VIEW_DB_QPS", 6))
                    # the Redis single-flight cache usually answers without touching Oracle; a token is only spent when
                    # this view really has to ask (cache older than the minimum interval)
                    async with self._sem(f.fp):
                        data = await self.load_cached(f.cache_key, self._metered(f, qps, f.loader), mn)
                    f.last_query_ms = (time.monotonic() - t0) * 1000.0
                    self.queries += 1
                    f.errors, f.last_error = 0, ""
                    if f.kind == "orderbook" and isinstance(data, dict):
                        market_history.record(str(data.get("isin") or ""), data)       # server-side chart history (never raises, never waits)
                    d = _digest(data)
                    if d != f.digest:
                        f.digest, f.unchanged, f.last_data = d, 0, data
                        f.seq += 1
                        self.pushed += 1
                        await self._deliver(f, self._targets(f), data)
                        f.last_push = time.monotonic()
                    else:
                        f.unchanged += 1
                        f.last_data = data
                        self.suppressed += 1
                        if time.monotonic() - f.last_push >= HEARTBEAT_S:
                            await self._deliver(f, self._targets(f), data, heartbeat=True)
                            f.last_push = time.monotonic()
                    delay = max(mn, f.last_query_ms / 1000.0 * fac)
                    if f.unchanged >= 3:                       # quiet book: stretch the interval, up to the maximum
                        delay *= min(8.0, 1.0 + 0.5 * (f.unchanged - 2))
                except asyncio.CancelledError:
                    raise
                except Exception as e:
                    f.errors += 1
                    msg = getattr(e, "detail", None) or str(e) or e.__class__.__name__
                    if msg != f.last_error:
                        f.last_error = msg
                        await self._deliver(f, self._targets(f), None, error=str(msg)[:300])
                    delay = min(MAX_ERR_BACKOFF_S, mn * (2 ** min(f.errors, 6)))
                f.interval_s = min(mx if f.errors == 0 else MAX_ERR_BACKOFF_S, delay)
                f.wake.clear()
                try:
                    await asyncio.wait_for(f.wake.wait(), timeout=f.interval_s)
                    await asyncio.sleep(mn if f.interval_s > mn else 0)   # a manual refresh / new subscriber never beats the minimum
                except asyncio.TimeoutError:
                    pass
        except asyncio.CancelledError:
            pass
        finally:
            if self.feeds.get(f.key) is f and not f.subs:
                self.feeds.pop(f.key, None)
