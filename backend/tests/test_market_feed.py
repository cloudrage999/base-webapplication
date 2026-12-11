import asyncio, os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
from market_feed import MarketFeeds

CFG = {"MARKET_VIEW_MIN_INTERVAL_MS": "250", "MARKET_VIEW_MAX_INTERVAL_SECONDS": "1", "MARKET_VIEW_LOAD_FACTOR": "1", "MARKET_VIEW_MAX_FEEDS": "2"}


def make(book):
    sent, calls = [], {"n": 0}

    async def send(uid, m): sent.append((uid, m))
    async def cfg(k): return CFG[k]
    async def cached(key, loader, ttl): return await loader()
    async def loader():
        calls["n"] += 1
        return dict(book, as_of=str(calls["n"]))
    return MarketFeeds(send, cfg, cached), sent, calls, loader


def test_push_only_changes_and_share_one_loop():
    async def go():
        book = {"bids": [1]}
        f, sent, calls, loader = make(book)
        assert (await f.subscribe(1, "a", "k", "orderbook", "fp", loader, "ck"))["ok"]
        assert (await f.subscribe(2, "b", "k", "orderbook", "fp", loader, "ck"))["ok"]
        assert len(f.feeds) == 1                                     # two users, ONE loop
        await asyncio.sleep(0.6)
        first = [m for _, m in sent if m.get("data")]
        assert {m["sub"] for m in first} == {"a", "b"} and f.pushed == 1       # unchanged polls were not pushed
        n = len(sent)
        book["bids"] = [1, 2]
        await asyncio.sleep(1.2)
        assert any(m.get("data", {}).get("bids") == [1, 2] for _, m in sent[n:])
        assert f.suppressed >= 1
        f.unsubscribe(1, "a"); assert len(f.feeds) == 1
        f.unsubscribe(2, "b"); assert not f.feeds                     # last watcher gone: loop ends
    asyncio.run(go())


def test_late_joiner_gets_snapshot_and_cap_and_errors():
    async def go():
        f, sent, calls, loader = make({"x": 1})
        await f.subscribe(1, "a", "k1", "orderbook", "fp", loader, "ck")
        await asyncio.sleep(0.3)
        await f.subscribe(2, "b", "k1", "orderbook", "fp", loader, "ck")
        assert any(u == 2 and m.get("snapshot") and m["data"]["x"] == 1 for u, m in sent)
        await f.subscribe(3, "c", "k2", "orderbook", "fp", loader, "ck2")
        busy = await f.subscribe(4, "d", "k3", "orderbook", "fp", loader, "ck3")     # cap = 2 feeds
        assert busy["ok"] is False and busy["reason"] == "busy"
        f.drop_user(1); f.drop_user(2); f.drop_user(3)
        assert not f.feeds

        async def bad():
            raise RuntimeError("oracle down")
        sent.clear()
        await f.subscribe(1, "e", "k4", "orderbook", "fp", bad, "ck4")
        await asyncio.sleep(1.0)
        errs = [m for _, m in sent if m.get("error")]
        assert len(errs) == 1 and "oracle down" in errs[0]["error"]     # reported once, not every retry
        f.drop_user(1)
    asyncio.run(go())


def test_slow_query_stretches_interval():
    async def go():
        sent = []
        async def send(uid, m): sent.append(m)
        async def cfg(k): return CFG[k]
        async def cached(key, loader, ttl): return await loader()
        async def slow():
            await asyncio.sleep(0.2)
            return {"v": 1}
        f = MarketFeeds(send, cfg, cached)
        await f.subscribe(1, "a", "k", "orderbook", "fp", slow, "ck")
        await asyncio.sleep(0.45)
        feed = f.feeds["k"]
        assert feed.interval_s >= 0.2 and feed.last_query_ms >= 190       # never polls faster than it can answer
        f.drop_user(1)
    asyncio.run(go())


def test_db_budget_caps_queries_across_many_feeds_and_poke_wakes():
    """60 users each watching a DIFFERENT instrument on ONE database login must not exceed the per-login query budget."""
    async def go():
        cfg = dict(CFG, MARKET_VIEW_MAX_FEEDS="500", MARKET_VIEW_DB_QPS="5")
        calls = {"n": 0}
        async def send(uid, m): pass
        async def getcfg(k): return cfg[k]
        async def cached(key, loader, ttl): return await loader()
        f = MarketFeeds(send, getcfg, cached)
        async def loader():
            calls["n"] += 1
            return {"v": calls["n"]}
        for i in range(60):
            await f.subscribe(i, "s", f"k{i}", "orderbook", "one-login", loader, f"ck{i}")
        await asyncio.sleep(3.0)
        # budget: burst 10 + 5/s * 3 s  (+ small slack for the loop that was already waiting)
        assert calls["n"] <= 10 + 15 + 6, calls["n"]
        assert calls["n"] >= 10                       # ...but the views are being served, not starved
        assert f.stats()["throttled_ms_total"] > 0
        before = f.pokes
        f.poke(3)
        assert f.pokes == before + 1
        for i in range(60): f.drop_user(i)
        assert not f.feeds
    asyncio.run(go())
