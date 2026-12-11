"""Differential test: the hand-packed RESP pipelines in session_manager
(RAW_REDIS_PIPELINE=1, the default) must leave Redis in EXACTLY the state the
plain redis-py pipeline path leaves it in -- same keys, same values, same
zset scores, same stat hashes, same TTLs -- for the same inputs.

Needs a Redis on 127.0.0.1:6390 (redis-server --port 6390 --daemonize yes --save "")."""
import os, sys, asyncio, json
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://x:x@127.0.0.1/x")
os.environ.setdefault("JWT_SECRET", "x" * 40)
from cryptography.fernet import Fernet
os.environ.setdefault("ENCRYPTION_KEY", Fernet.generate_key().decode())
os.environ.setdefault("ENVIRONMENT", "development")
import datetime as _dt
import redis.asyncio as aioredis
import session_manager as SM

class _FrozenDT(_dt.datetime):
    @classmethod
    def utcnow(cls):
        return cls(2026, 10, 5, 12, 0, 0, 123456)

async def _snapshot(r):
    snap = {}
    async for k in r.scan_iter(match="*", count=1000):
        t = await r.type(k)
        if t == "string" and k.startswith("ordraw:"):       # binary blob: this decoding client cannot GET it, compare its size
            snap[k] = ("blob", await r.strlen(k), min(await r.ttl(k), 28800) // 5)
        elif t == "string":
            snap[k] = ("string", await r.get(k), min(await r.ttl(k), 28800) // 5)
        elif t == "zset":
            snap[k] = ("zset", await r.zrange(k, 0, -1, withscores=True), await r.ttl(k) // 5)
        elif t == "hash":
            snap[k] = ("hash", await r.hgetall(k), await r.ttl(k) // 5)
        else:
            snap[k] = (t,)
    return snap

async def _scenario(raw: bool, db: int):
    r = aioredis.Redis(host="127.0.0.1", port=6390, db=db, decode_responses=True)
    await r.flushdb()
    sm = SM.TradingSessionManager(r)
    sm.__class__._RAW_PIPELINE_ENABLED = raw
    SM.datetime = _FrozenDT
    try:
        u, hub = 9, "hubX"
        msg = "0" * 16 + "0101" + "x" * 180 + ' "quote" é中'   # non-ASCII + quotes must survive packing
        ids = [f"{i:016d}" for i in range(1, 61)]
        await sm.store_orders_batch(u, hub, [{"order_id": i, "order_data": msg, "message_type": "0101"} for i in ids])
        sm._start_counter_cache[f"{u}_{hub}"] = 1
        resp = lambda t: "0" * 16 + t + "y" * 100 + "é"
        items = []
        for k, i in enumerate(ids):
            if k % 4 == 0:   items += [(i, resp("0172"), "0172"), (i, resp("0105"), "0105"), (i, resp("0105"), "0105")]
            elif k % 4 == 1: items += [(i, resp("0144"), "0144"), (i, resp("0147"), "0147")]
            elif k % 4 == 2: items += [(i, resp("0182"), "0182"), (i, resp("0182"), "0182")]   # duplicate
            else:            items += [(i, resp("0103"), "0103")]
        items.append(("99999", resp("0172"), "0172"))   # not our order
        out = []
        for s in range(0, len(items), 17):               # odd batch size on purpose
            out += await sm.process_responses_batch(u, hub, items[s:s + 17])
        snap = await _snapshot(r)
        await r.flushdb(); await r.aclose()
        return out, snap
    finally:
        SM.datetime = _dt.datetime

def test_raw_and_plain_pipelines_leave_identical_redis_state():
    out_a, snap_a = asyncio.run(_scenario(False, 6))
    out_b, snap_b = asyncio.run(_scenario(True, 7))
    assert out_a == out_b
    assert snap_a.keys() == snap_b.keys()
    for k in snap_a:
        assert snap_a[k] == snap_b[k], k
    assert len(snap_a) >= 62   # 60 orders + zset + stats

def test_error_reply_does_not_desync_the_connection():
    async def go():
        r = aioredis.Redis(host="127.0.0.1", port=6390, db=8, decode_responses=True)
        await r.flushdb()
        sm = SM.TradingSessionManager(r)
        await r.hset("h", "f", "notanumber")                     # HINCRBY on a non-integer -> error reply
        blob = SM._resp_setex(b"k1", b"100", b"v1") + SM._resp_hincrby(b"h", b"f", 1) + SM._resp_setex(b"k2", b"100", b"v2")
        try:
            await sm._exec_raw(blob, 3)
            raised = False
        except SM._RedisResponseError:
            raised = True
        assert raised
        # remaining replies were drained: both SETEXes applied, connection reusable and in sync
        assert await r.get("k1") == "v1" and await r.get("k2") == "v2"
        assert await r.ping() is True
        assert await r.get("k1") == "v1"
        await r.flushdb(); await r.aclose()
    asyncio.run(go())
