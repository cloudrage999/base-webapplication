"""Market day simulation: send the stored file's lines to the hub at the time differences they had in the file (the first line goes out
at once, every other line follows after the same pause, divided by the speed), so the hub is flooded the way it was on the real day.

One job per (user, hub). The file is streamed (session_manager.iter_timed), so any size works; lines due within COALESCE_S of each
other leave as one bulk send; a pause longer than max_gap_s (as played, before the speed) is shortened to it. The speed can be changed
while it runs."""
import asyncio
import logging
import time
import uuid
from typing import Dict, Optional

import bulk_send_service as BS

logger = logging.getLogger(__name__)
COALESCE_S = 0.015
BATCH_MAX = 500
_jobs: Dict[str, dict] = {}


def _key(user_id: int, hub: str) -> str:
    return f"{user_id}_{hub}"


def info(meta: Optional[dict]) -> dict:
    """What the file offers for a replay (from the stored metadata, no scan)."""
    if not meta or not meta.get("typed"):
        return {"timed": False, "lines": int(meta.get("total_orders", 0)) if meta else 0, "span_s": 0}
    sel = meta.get("sel")
    if sel:
        return {"timed": bool(sel.get("timed")), "lines": int(sel["count"]), "span_s": round(sel.get("span_ms", 0) / 1000, 1)}
    t = meta.get("times")
    return {"timed": bool(t), "lines": int(meta["total_orders"]), "span_s": round(max(0, (t["last_ms"] - t["first_ms"])) / 1000, 1) if t else 0}


def status(user_id: int, hub: str) -> Optional[dict]:
    j = _jobs.get(_key(user_id, hub))
    return None if j is None else {k: v for k, v in j.items() if not k.startswith("_")}


async def start(sm, user_id: int, hub: str, speed: float = 1.0, max_gap_s: float = 60.0, prefix: int = 0) -> dict:
    k = _key(user_id, hub)
    cur = _jobs.get(k)
    if cur and cur["status"] == "running":
        return {"error": "already_running", "job_id": cur["id"]}
    meta = await sm.get_batch_meta(user_id, hub, raw=True)
    if not meta:
        return {"error": "no_file"}
    inf = info(meta)
    # a file whose orders carry no time has no pauses to copy: it is sent the way Send All sends it (everything at once, in order)
    job = {"untimed": not inf["timed"], **{"id": uuid.uuid4().hex[:12], "status": "running", "sent": 0, "total": inf["lines"], "speed": float(speed) if speed > 0 else 1.0,
           "max_gap_s": float(max_gap_s), "span_s": inf["span_s"], "failed": 0, "lag_ms": 0, "max_lag_ms": 0, "elapsed_s": 0.0, "error": None,
           "_cancel": False, "_t0": time.monotonic()}}
    _jobs[k] = job
    asyncio.create_task(_run(sm, job, user_id, hub, prefix))
    return {"job_id": job["id"], "total": job["total"], "span_s": job["span_s"]}


def set_speed(user_id: int, hub: str, speed: float) -> bool:
    j = _jobs.get(_key(user_id, hub))
    if not j or j["status"] != "running" or speed <= 0:
        return False
    j["speed"] = float(speed)
    return True


def stop(user_id: int, hub: str) -> bool:
    j = _jobs.get(_key(user_id, hub))
    if not j or j["status"] != "running":
        return False
    j["_cancel"] = True
    if j.get("_bulk"):
        BS.request_cancel(j["_bulk"])
    return True


class _Stop(Exception):
    pass


async def _untimed_blocks(sm, user_id: int, hub: str, total: int):
    """The file as it is (or the selected types), in order, every line at time 0: no pauses at all."""
    import numpy as np
    i = 0
    while i < total:
        n = min(2000, total - i)
        lines = await sm.get_batch_slice(user_id, hub, i, n)
        if not lines:
            return
        yield lines, np.zeros(len(lines), np.int64)
        i += n


async def _run(sm, job: dict, user_id: int, hub: str, prefix: int):
    """Replays on a FILE clock: `due` is the moment of a line in file time (the pauses of the file, a pause over max_gap_s shortened), `vt` is how much
    file time has passed. The clock advances at the CURRENT speed, so changing the speed while it runs takes effect at once (even for the
    pause being waited on), instead of only for the lines read afterwards."""
    pend: list = []
    pend_due = 0.0
    vt = 0.0
    last_wall = time.monotonic()

    def tick() -> float:
        nonlocal vt, last_wall
        now = time.monotonic()
        vt += (now - last_wall) * job["speed"]
        last_wall = now
        return vt

    async def flush():
        nonlocal pend
        if not pend:
            return
        while True:                                          # wait for the moment of the first line of this batch
            left = pend_due - tick()
            if job["_cancel"]:
                raise _Stop()
            if left <= 0:
                break
            await asyncio.sleep(min(0.25, max(0.002, left / job["speed"])))
        lag = max(0.0, tick() - pend_due) / job["speed"] * 1000
        job["lag_ms"] = int(lag)
        job["max_lag_ms"] = max(job["max_lag_ms"], int(lag))
        msgs, pend = pend, []
        res = await BS.start_bulk_send(user_id, hub, msgs)
        if "error" in res:
            raise RuntimeError({"already_running": "Another bulk send is running for this hub.", "no_active_session": "No active hub session.",
                                "redis_full": res.get("detail") or "Redis is full."}.get(res["error"], res["error"]))
        job["_bulk"] = res["job_id"]
        while True:
            jb = BS.get_job(res["job_id"]) or {}
            if job["_cancel"]:
                BS.request_cancel(res["job_id"])
                raise _Stop()
            if jb.get("status") in ("done", "error", "cancelled"):
                if jb.get("status") != "done":
                    raise RuntimeError(f"sending ended: {jb.get('status')} {jb.get('error') or ''}")
                break
            await asyncio.sleep(0.002)
        jb = BS.get_job(res["job_id"]) or {}
        job["sent"] += int(jb.get("sent", len(msgs)))          # what really left (a line the session refused is not "sent")
        job["failed"] = job.get("failed", 0) + int(jb.get("failed", 0))
        job["elapsed_s"] = round(time.monotonic() - job["_t0"], 1)

    try:
        due = 0.0
        prev_t = None
        source = _untimed_blocks(sm, user_id, hub, job["total"]) if job.get("untimed") else sm.iter_timed(user_id, hub)
        async for lines, ms in source:
            for line, t in zip(lines, ms.tolist()):
                if prefix:
                    if len(line) < prefix:
                        continue
                    line = line[prefix:]
                if prev_t is not None:
                    due += min(max(t - prev_t, 0), job["max_gap_s"] * 1000.0) / 1000.0
                prev_t = t
                if pend and ((due - pend_due) / job["speed"] > COALESCE_S or len(pend) >= BATCH_MAX):
                    await flush()
                if not pend:
                    pend_due = due
                pend.append(line)
            if job["_cancel"]:
                raise _Stop()
        await flush()
        job["status"] = "done"
    except _Stop:
        job["status"] = "stopped"
    except Exception as e:
        logger.exception("market day simulation failed")
        job["status"], job["error"] = "error", str(e)
    finally:
        job["elapsed_s"] = round(time.monotonic() - job["_t0"], 1)
