"""end_session(defer_purge=True): returns before the big wipe, and a reconnect is never hit by the background cleanup."""
import os, sys, asyncio, json
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://x:y@127.0.0.1:1/z")
os.environ.setdefault("JWT_SECRET", "x")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
import fakeredis.aioredis as fr
import session_manager as SM


def test_deferred_purge_is_complete_and_isolated_from_new_session():
    async def go():
        r = fr.FakeRedis(decode_responses=True)
        sm = SM.TradingSessionManager(r)
        u, h = 7, "H1"
        await r.set(f"trading_session:{u}:{h}", json.dumps({"session_id": "s", "status": "active"}))
        for i in range(2500):
            await r.zadd(f"orders:{u}:{h}", {str(i): i})
            await r.set(f"order_data:{u}:{h}:{i}", "x")
        res = await sm.end_session(u, h, defer_purge=True)
        assert res["status"] == "ended"
        # the live key names are free immediately: a reconnect starts clean ...
        assert await r.exists(f"orders:{u}:{h}") == 0
        await r.zadd(f"orders:{u}:{h}", {"new1": 1}); await r.set(f"order_data:{u}:{h}:new1", "y")
        await asyncio.gather(*list(sm._purge_tasks))
        # ... and the background purge removed all old data but nothing of the new session
        assert [k async for k in r.scan_iter(match=f"order_data:{u}:{h}:*")] == [f"order_data:{u}:{h}:new1"]
        assert await r.zrange(f"orders:{u}:{h}", 0, -1) == ["new1"]
        assert [k async for k in r.scan_iter(match="purge:*")] == []
    asyncio.run(go())


def test_deferred_end_session_removes_chunked_batch_file():
    """Regression (hotfix-20 analysis A): chunk keys must not outlive a deferred-purge disconnect."""
    async def go():
        r = fr.FakeRedis(decode_responses=True)
        sm = SM.TradingSessionManager(r)
        sm.BATCH_CHUNK = 5
        u, h = 9, "H2"
        await r.set(f"trading_session:{u}:{h}", json.dumps({"session_id": "s", "status": "active"}))
        await sm.store_batch_file(u, h, "f.txt", [f"L{i}" for i in range(23)])
        assert len([k async for k in r.scan_iter(match=f"batch_file:{u}:{h}*")]) == 6
        await sm.end_session(u, h, defer_purge=True)
        await asyncio.gather(*list(sm._purge_tasks))
        assert [k async for k in r.scan_iter(match=f"batch_file:{u}:{h}*")] == []
    asyncio.run(go())
