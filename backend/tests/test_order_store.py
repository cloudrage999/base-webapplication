import os, sys, asyncio, json
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://x:y@127.0.0.1:1/z")
os.environ.setdefault("JWT_SECRET", "x")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
import redis.asyncio as aioredis
import order_store as OS


def run(c): return asyncio.run(c)


def test_roundtrip_runs_gaps_and_newlines():
    async def go():
        r = aioredis.Redis(host="127.0.0.1", port=6390, db=8, decode_responses=True)   # decoding client, like the app
        await r.flushdb()
        pairs = [(f"{i:016d}", f"RAW{i} é中 ") for i in list(range(100, 130)) + list(range(500, 503))]
        pairs.append(("0000000000000900", "multi\nline"))
        await OS.put(r, 1, "h", pairs, 600)
        got = await OS.get_many(r, 1, "h", [p[0] for p in pairs] + ["0000000000000777", "junk"])
        assert got == dict(pairs)                                   # gaps and unknown ids are simply absent
        assert await r.ttl("ordrawx:1:h") > 0
        # 33 orders in 4 runs: far fewer keys than orders
        assert len([k async for k in r.scan_iter(match="ordraw:*")]) <= 5
        await OS.delete_all(r, 1, "h")
        assert [k async for k in r.scan_iter(match="ordraw*")] == []
        assert await OS.get_many(r, 1, "h", ["0000000000000100"]) == {}
        await r.flushdb(); await r.aclose()
    run(go())


def test_memory_per_order_is_a_fraction_of_the_old_record():
    async def go():
        r = aioredis.Redis(host="127.0.0.1", port=6390, db=9, decode_responses=True)
        await r.flushdb()
        n = 4000
        frame = lambda i: (f"{i:016d}0001IRO1FOLD0001 {i * 7919 % 99991:012d}A" + " " * 400)[:362]
        pairs = [(f"{i:016d}", frame(i)) for i in range(n)]
        before = (await r.info("memory"))["used_memory"]
        await OS.put(r, 1, "h", pairs, 600)
        per = ((await r.info("memory"))["used_memory"] - before) / n
        assert per < 120, per        # the old per-order record carried 362 B of raw order plus ~430 B of key and overhead
        await r.flushdb(); await r.aclose()
    run(go())
