"""Several systems per user (default) and role changes that apply at once."""
import os, sys, asyncio, json
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://x:y@127.0.0.1:1/z")
os.environ.setdefault("JWT_SECRET", "x")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
import redis.asyncio as aioredis
import auth


def _setup(monkeypatch, r):
    monkeypatch.setattr(auth, "control_redis", r)
    monkeypatch.setattr(auth, "redis_client", r)
    import placement
    async def slot(*a, **k): return 1
    monkeypatch.setattr(placement, "pick_slot", slot)


def test_default_allows_many_sessions_and_lists_them(monkeypatch):
    async def go():
        r = aioredis.from_url("redis://localhost:6390/0", decode_responses=True)
        await r.flushdb(); _setup(monkeypatch, r)
        monkeypatch.delenv("SESSION_SINGLE", raising=False)
        assert auth.session_single() is False
        t1 = await auth.create_token(7, "u", "user", ip="10.0.0.1")
        assert await auth.active_sessions(7) == [{"ip": "10.0.0.1", "created_at": json.loads(await r.get(f"session:{t1}"))["created_at"]}]
        t2 = await auth.create_token(7, "u", "user", ip="10.0.0.2")
        assert await r.exists(f"session:{t1}") and await r.exists(f"session:{t2}")
        assert sorted(s["ip"] for s in await auth.active_sessions(7)) == ["10.0.0.1", "10.0.0.2"]
        await r.aclose()
    asyncio.run(go())


def test_single_session_can_still_be_switched_on(monkeypatch):
    async def go():
        r = aioredis.from_url("redis://localhost:6390/0", decode_responses=True)
        await r.flushdb(); _setup(monkeypatch, r)
        monkeypatch.setenv("SESSION_SINGLE", "1")
        t1 = await auth.create_token(8, "u", "user")
        await auth.create_token(8, "u", "user")
        assert not await r.exists(f"session:{t1}")
        await r.aclose()
    asyncio.run(go())


def test_role_change_rewrites_every_live_session_and_keeps_ttl(monkeypatch):
    async def go():
        r = aioredis.from_url("redis://localhost:6390/0", decode_responses=True)
        await r.flushdb(); _setup(monkeypatch, r)
        monkeypatch.setenv("SESSION_SINGLE", "0")
        ts = [await auth.create_token(9, "u", "user") for _ in range(2)]
        assert await auth.apply_role_to_sessions(9, "admin") == 2
        for t in ts:
            assert json.loads(await r.get(f"session:{t}"))["role"] == "admin"
            assert 0 < await r.ttl(f"session:{t}") <= 86400
        await auth.apply_role_to_sessions(9, "user")
        assert json.loads(await r.get(f"session:{ts[0]}"))["role"] == "user"
        await r.aclose()
    asyncio.run(go())
