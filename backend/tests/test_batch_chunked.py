import asyncio, sys, os
import pytest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
import redis.asyncio as redis
from session_manager import TradingSessionManager


def run(c):
    return asyncio.run(c)


async def _mk():
    r = redis.Redis(port=6390, decode_responses=True)
    await r.flushdb()
    return r, TradingSessionManager(r)


def test_chunk_roundtrip_and_slice():
    async def go():
        r, sm = await _mk()
        sm.BATCH_CHUNK = 7
        lines = [f"L{i:05d}" for i in range(50)]
        await sm.store_batch_file(1, "h", "f.txt", lines)
        meta = await sm.get_batch_meta(1, "h")
        assert meta["total_orders"] == 50 and meta["chunks"] == 8
        assert await sm.get_batch_slice(1, "h", 5, 10) == lines[5:15]
        assert await sm.get_batch_slice(1, "h", 45, 100) == lines[45:]
        full = await sm.get_batch_file(1, "h")
        assert full["orders"] == lines
        cap = await sm.get_batch_file(1, "h", max_orders=9)
        assert cap["orders"] == lines[:9] and cap["total_orders"] == 50
        await sm.update_batch_index(1, "h", 33)
        assert (await sm.get_batch_meta(1, "h"))["current_index"] == 33
        await sm.clear_batch_file(1, "h")
        assert await r.keys("batch_file:1:h*") == []
        await r.aclose()
    run(go())


def test_replace_clears_old_chunks():
    async def go():
        r, sm = await _mk()
        sm.BATCH_CHUNK = 5
        await sm.store_batch_file(1, "h", "a", [str(i) for i in range(40)])
        await sm.store_batch_file(1, "h", "b", ["x", "y"])
        assert len(await r.keys("batch_file:1:h*")) == 2
        await r.aclose()
    run(go())
