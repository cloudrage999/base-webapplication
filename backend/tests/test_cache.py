import asyncio, os, sys, time
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://x:y@127.0.0.1:1/z")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
import redis.asyncio as aioredis
from cache import SharedCache, fingerprint


async def _rc():
    rc = aioredis.from_url("redis://127.0.0.1:6390/1", decode_responses=True)
    await rc.flushdb()
    return rc


def test_single_flight_one_load_for_many_callers():
    async def t():
        c = SharedCache(); c.redis = await _rc(); n = 0
        async def loader():
            nonlocal n; n += 1; await asyncio.sleep(0.1); return {"v": 1}
        res = await asyncio.gather(*[c.get_or_load("k", loader, 5) for _ in range(50)])
        assert n == 1 and all(r == {"v": 1} for r in res)
    asyncio.run(t())


def test_two_backends_share_via_redis_and_lock():
    async def t():
        rc = await _rc(); a = SharedCache(); b = SharedCache(); a.redis = b.redis = rc; n = 0
        async def loader():
            nonlocal n; n += 1; await asyncio.sleep(0.2); return {"v": n}
        ra, rb = await asyncio.gather(a.get_or_load("k", loader, 5), b.get_or_load("k", loader, 5))
        assert n == 1 and ra == rb
        assert b.waited + a.waited == 1
    asyncio.run(t())


def test_stale_served_when_loader_fails():
    async def t():
        c = SharedCache(); c.redis = await _rc()
        async def ok(): return {"v": 1}
        async def bad(): raise RuntimeError("oracle down")
        await c.get_or_load("k", ok, 1)
        await c.redis.delete("c:k"); c._l1.clear()        # fresh copy expired, stale copy remains
        r = await c.get_or_load("k", bad, 1)
        assert r == {"v": 1, "stale": True} and c.stale_served == 1
        c._l1.clear(); await c.redis.delete("c:stale:k")
        try:
            await c.get_or_load("k", bad, 1); assert False
        except RuntimeError:
            pass
    asyncio.run(t())


def test_works_without_redis_and_fingerprint_separates_credentials():
    async def t():
        c = SharedCache()
        async def ok(): return [1]
        assert await c.get_or_load("k", ok, 1) == [1]
    asyncio.run(t())
    assert fingerprint("u", "p", "d1") != fingerprint("u", "p", "d2") != fingerprint("u2", "p", "d1")


def test_lock_release_is_owner_only():
    """A waiter that times out and loads directly must not delete the lock now held by another loader."""
    import asyncio, redis.asyncio as aioredis
    async def go():
        r = aioredis.from_url("redis://127.0.0.1:6390/0")
        await r.set("c:lock:k", "someone-else", px=5000)
        from app.cache import _RELEASE_LUA
        assert await r.eval(_RELEASE_LUA, 1, "c:lock:k", "not-me") == 0
        assert await r.get("c:lock:k") == b"someone-else"
        assert await r.eval(_RELEASE_LUA, 1, "c:lock:k", "someone-else") == 1
        await r.aclose()
    asyncio.run(go())
