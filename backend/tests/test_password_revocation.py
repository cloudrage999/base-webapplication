"""A password change/reset must end every session and remembered device of that user (and only that user)."""
import asyncio, os, sys
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
os.environ.setdefault("JWT_SECRET", "x")
os.environ.setdefault("ENVIRONMENT", "development")
import redis.asyncio as aioredis

import auth


@pytest.fixture
def r():
    c = aioredis.from_url(os.environ.get("REDIS_URL", "redis://127.0.0.1:6390/0"), decode_responses=True)
    old = (auth.redis_client, auth.control_redis)
    auth.redis_client, auth.control_redis = c, None
    yield c
    auth.redis_client, auth.control_redis = old


def test_revoke_all_user_access_only_hits_that_user(r):
    async def go():
        await r.flushdb()
        for u, tok in ((7, "7.a"), (7, "7.b"), (8, "8.a")):
            await r.set(f"session:{tok}", "{}", ex=600); await r.sadd(f"user_sessions:{u}", tok)
        import remember_device as rd
        await r.set(rd.P + "h1", '{"uid":7}'); await r.zadd(rd.S + "7", {"h1": 1})
        out = await auth.revoke_all_user_access(7)
        assert out == {"sessions": 2, "devices": 1}
        assert await r.exists("session:7.a", "session:7.b") == 0
        assert await r.exists(rd.P + "h1") == 0
        assert await r.exists("session:8.a") == 1          # another user is untouched
        assert await auth.revoke_all_user_access(7) == {"sessions": 0, "devices": 0}   # idempotent
        await r.aclose()
    asyncio.run(go())
