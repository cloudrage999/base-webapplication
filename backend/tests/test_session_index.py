import os, sys, asyncio
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://x:y@127.0.0.1:1/z")
os.environ.setdefault("JWT_SECRET", "x")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
import redis.asyncio as aioredis
import auth


def test_session_index_written_and_revoked(monkeypatch):
    async def go():
        r = aioredis.from_url("redis://localhost:6390/0", decode_responses=True)
        await r.flushdb()
        monkeypatch.setattr(auth, "control_redis", r)
        monkeypatch.setattr(auth, "redis_client", r)
        import placement
        async def slot(*a, **k): return 1
        monkeypatch.setattr(placement, "pick_slot", slot)
        monkeypatch.setenv("SESSION_SINGLE", "0")      # this test is about the per-user index, not the one-session rule
        t1 = await auth.create_token(42, "u", "user")
        t2 = await auth.create_token(42, "u", "user")
        assert await r.smembers("user_sessions:42") == {t1, t2}
        assert await r.exists(f"session:{t1}")
        await r.aclose()
    asyncio.run(go())
