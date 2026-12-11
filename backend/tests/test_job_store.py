import os
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://x:y@127.0.0.1:1/z")
os.environ.setdefault("JWT_SECRET", "x")
import os, sys, asyncio
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
import redis.asyncio as aioredis
import job_store, auth


def run(coro):
    return asyncio.run(coro)


def _job(status="running"):
    return {"job_id": "j1", "user_id": 7, "hub_name": "h", "total": 10, "sent": 3, "failed": 0, "status": status,
            "phase": "sending", "prepared": 10, "error": None, "cancel_requested": False, "started_at": 1.0, "finished_at": None}


def test_cross_backend_status_and_cancel(monkeypatch):
    async def go():
        r = aioredis.from_url("redis://localhost:6390/0", decode_responses=True)
        await r.flushdb()
        monkeypatch.setattr(auth, "control_redis", r)
        await job_store.publish(_job())
        assert (await job_store.fetch("j1"))["sent"] == 3
        assert await job_store.active_id(7, "h") == "j1"
        assert not await job_store.cancel_flag("j1")
        assert await job_store.request_cancel("j1")           # another backend asks for the stop
        assert await job_store.cancel_flag("j1")              # the owner sees it
        await job_store.publish(_job("done"))
        assert await job_store.active_id(7, "h") is None      # finished job is no longer "active"
        assert not await job_store.request_cancel("j1")
        await r.aclose()
    run(go())
