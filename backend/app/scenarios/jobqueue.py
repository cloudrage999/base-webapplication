"""Job distribution for CPU-heavy scenario work (grading a run).

Backends put a job on a Redis stream; any number of worker processes -- on this host or others -- take jobs through
a consumer group (each job goes to exactly one worker, unacknowledged jobs of a dead worker are reclaimed) and push the
result back on a per-job list.  The backend uses the queue only when workers are alive (heartbeat keys) and falls
back to its own process pool otherwise, so nothing depends on the workers being deployed.

  worker:   python -m scenarios.jobqueue            (compose service `worker`, profile `workers`, --scale worker=N)
  backend:  SCN_GRADE_MODE=queue                    (default stays `process`)
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import socket
import time
import uuid
from concurrent.futures import ProcessPoolExecutor
from typing import Optional

logger = logging.getLogger(__name__)

STREAM = "scn:jobs"
GROUP = "scn-workers"
HEARTBEAT = "scn:worker:"            # + worker id, TTL
HB_TTL = 15
RESULT_TTL = 600
RECLAIM_IDLE_MS = int(os.getenv("SCN_JOB_RECLAIM_MS", "180000"))


async def workers_alive(r) -> int:
    n = 0
    async for _ in r.scan_iter(match=f"{HEARTBEAT}*", count=100):
        n += 1
    return n


async def submit(r, kind: str, payload: dict, timeout: float = 900.0) -> str:
    """Enqueue and wait for the result string.  Raises TimeoutError / RuntimeError."""
    job = uuid.uuid4().hex
    await r.xadd(STREAM, {"job": job, "kind": kind, "payload": json.dumps(payload)}, maxlen=10000, approximate=True)
    got = await r.blpop(f"scn:res:{job}", timeout=timeout)
    if not got:
        raise TimeoutError(f"no worker answered job {job} within {timeout:.0f}s")
    res = json.loads(got[1])
    if "error" in res:
        raise RuntimeError(res["error"])
    return res["result"]


def _run_job(kind: str, payload: dict) -> str:
    if kind == "grade":
        from . import analysis
        return analysis._analyze_in_process(payload["db_url"], payload["run_id"])
    raise ValueError(f"unknown job kind {kind}")


async def worker_main(r, db_url: str, procs: int = 2, stop: Optional[asyncio.Event] = None, name: str = "") -> None:
    wid = name or f"{socket.gethostname()}-{os.getpid()}"
    try:
        await r.xgroup_create(STREAM, GROUP, id="$", mkstream=True)
    except Exception as e:
        if "BUSYGROUP" not in str(e):
            raise
    pool = ProcessPoolExecutor(procs)
    loop = asyncio.get_running_loop()
    stop = stop or asyncio.Event()
    sem = asyncio.Semaphore(procs)

    async def beat():
        while not stop.is_set():
            await r.set(f"{HEARTBEAT}{wid}", int(time.time()), ex=HB_TTL)
            await asyncio.sleep(HB_TTL / 3)

    async def handle(mid, f):
        try:
            res = {"result": await loop.run_in_executor(pool, _run_job, f["kind"], json.loads(f["payload"]))}
        except Exception as e:
            logger.exception("job %s failed", f.get("job"))
            res = {"error": f"{type(e).__name__}: {e}"[:500]}
        await r.rpush(f"scn:res:{f['job']}", json.dumps(res))
        await r.expire(f"scn:res:{f['job']}", RESULT_TTL)
        await r.xack(STREAM, GROUP, mid)
        sem.release()

    hb = asyncio.create_task(beat())
    tasks = set()
    logger.info("worker %s ready (%d processes)", wid, procs)
    try:
        while not stop.is_set():
            await sem.acquire()
            # jobs left unacknowledged by a dead worker first, then new ones
            try:
                claimed = await r.xautoclaim(STREAM, GROUP, wid, min_idle_time=RECLAIM_IDLE_MS, start_id="0-0", count=1)
                entries = claimed[1] if claimed else []
            except Exception:
                entries = []
            if not entries:
                got = await r.xreadgroup(GROUP, wid, {STREAM: ">"}, count=1, block=2000)
                entries = got[0][1] if got else []
            if not entries:
                sem.release()
                continue
            mid, f = entries[0]
            t = asyncio.create_task(handle(mid, f))
            tasks.add(t)
            t.add_done_callback(tasks.discard)
    finally:
        hb.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        await r.delete(f"{HEARTBEAT}{wid}")
        pool.shutdown(wait=False)


def main() -> None:
    import redis.asyncio as aioredis
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    from config import settings
    r = aioredis.from_url(settings.REDIS_URL, decode_responses=True)
    asyncio.run(worker_main(r, settings.DATABASE_URL, int(os.getenv("SCN_WORKER_PROCS", "2"))))


if __name__ == "__main__":
    main()
