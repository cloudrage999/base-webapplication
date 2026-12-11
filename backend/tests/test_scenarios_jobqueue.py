"""Grading through the Redis job queue (real Redis on :6390 + real Postgres), incl. fallback when no worker is alive."""
import asyncio, os, sys
import pytest

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
os.environ.setdefault("ENVIRONMENT", "development")
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://x:y@127.0.0.1:1/z")

from pg_helper import TempPg
from scenarios.runner import Service, Deps
from scenarios.store import Store
from scenarios import jobqueue
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

_pg = TempPg()
pytestmark = pytest.mark.skipif(not _pg.url, reason="no PostgreSQL available")
USER = {"user_id": 1, "username": "alice", "role": "user"}


def teardown_module(_):
    _pg.stop()


def _redis():
    import redis.asyncio as aioredis
    return aioredis.from_url("redis://127.0.0.1:6390/2", decode_responses=True)


def test_grade_via_worker_and_fallback(monkeypatch):
    async def go():
        r = _redis()
        try:
            await r.ping()
        except Exception:
            pytest.skip("no redis on 6390")
        await r.flushdb()
        monkeypatch.setenv("SCN_GRADE_MODE", "queue")
        eng = create_async_engine(_pg.url, poolclass=NullPool)
        st = Store(eng)
        await st.ensure_schema()
        svc = Service(st, Deps(db_url=_pg.url, redis_fn=lambda: r))
        from test_scenarios_service import cohorts, RULES
        sc = await st.create_scenario(1, "alice", "q")
        await svc.create_version(sc, USER, cohorts(), RULES, None, None, "first")
        sid = sc["id"]
        # 1) no worker -> local fallback still grades
        out = await svc.start_run(USER, await st.get_scenario(sid), None, "sim-clean", None, "", await_done=True)
        assert (await st.get_run(out["run_id"]))["status"] == "done"
        assert await jobqueue.workers_alive(r) == 0
        # 2) with a worker -> job goes through the stream
        stop = asyncio.Event()
        w = asyncio.create_task(jobqueue.worker_main(r, _pg.url, procs=1, stop=stop, name="t1"))
        for _ in range(50):
            if await jobqueue.workers_alive(r):
                break
            await asyncio.sleep(.1)
        assert await jobqueue.workers_alive(r) == 1
        out = await svc.start_run(USER, await st.get_scenario(sid), None, "sim-clean", None, "", await_done=True)
        run = await st.get_run(out["run_id"])
        assert run["status"] == "done"
        info = await r.xinfo_groups(jobqueue.STREAM)
        assert info[0]["pending"] == 0 and info[0]["entries-read"] >= 1
        stop.set()
        await asyncio.wait_for(w, 20)
        await r.aclose()
    asyncio.run(go())
