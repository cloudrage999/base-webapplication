import asyncio, os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
os.environ.setdefault("ENVIRONMENT", "development")
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://x:y@127.0.0.1:1/z")
import pytest
import redis.asyncio as aioredis
import app_config as C

URL = os.getenv("TEST_REDIS_URL", "redis://127.0.0.1:6390/0")


def test_change_on_one_backend_reaches_the_others_and_runs_hooks():
    async def go():
        r = aioredis.from_url(URL, decode_responses=True)
        try:
            await r.ping()
        except Exception:
            pytest.skip("no redis")
        await r.delete(C._VERSION_KEY, C._KEYVER_KEY, C._SEEN_PREFIX + "tA", C._SEEN_PREFIX + "tB")
        C.attach_redis(r); C._hooks.clear()
        got = []
        async def hook(keys): got.append(sorted(keys))
        C.on_change(hook)
        # backend B: starts from the current state
        C._instance = "tB"; await C._baseline()
        assert await C.sync_once() == []
        # backend A saves a key: bumps the shared version (the DB write itself is not needed for this check)
        await C._publish_change("SESSION_TIMEOUT_MINUTES")
        C._instance = "tB"
        # B notices within one watch tick, runs its hooks, reports the same version/digest
        assert await C.sync_once() == ["SESSION_TIMEOUT_MINUTES"] and got == [["SESSION_TIMEOUT_MINUTES"]]
        assert await C.sync_once() == []                                  # nothing more to do
        rep = await C.seen_report()
        assert rep["all_ok"] and rep["backends"][0]["instance"] == "tB"
        # a stale backend (never synced) is flagged
        await r.hset(C._SEEN_PREFIX + "tA", mapping={"version": "0", "digest": "old", "at": "1"})
        rep = await C.seen_report()
        assert not rep["all_ok"] and {b["instance"]: b["ok"] for b in rep["backends"]} == {"tA": False, "tB": True}
        await r.delete(C._VERSION_KEY, C._KEYVER_KEY, C._SEEN_PREFIX + "tA", C._SEEN_PREFIX + "tB")
        await r.aclose()
        C.attach_redis(None); C._hooks.clear()
    asyncio.run(go())
