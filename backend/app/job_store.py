"""Shared, best-effort view of bulk-send jobs (stateless-backend prototype, 2026-10).

The job itself still RUNS inside one backend (it owns the hub session and the sender), but its public state lives in the
control Redis, so ANY backend can answer status / "active job" queries and can cancel it: cancel sets a flag the owner polls.
Everything here is best-effort: a Redis hiccup never stops a send; the local dict stays the owner's source of truth.
Keys (all expire): bulkjob:{id} JSON snapshot | bulkjob_active:{user}_{hub} -> id | bulkjob_cancel:{id}.
"""
import json
import logging
import time
from typing import Optional

logger = logging.getLogger(__name__)
_TTL = 86400
_PUBLIC = ("job_id", "user_id", "hub_name", "total", "sent", "failed", "status", "phase", "prepared", "error",
           "cancel_requested", "started_at", "finished_at")


def _c():
    import auth
    return auth.ctl()


async def publish(job: dict) -> None:
    c = _c()
    if c is None:
        return
    try:
        snap = {k: job.get(k) for k in _PUBLIC}
        snap["updated_at"] = time.time()
        pipe = c.pipeline()
        pipe.set(f"bulkjob:{job['job_id']}", json.dumps(snap), ex=_TTL)
        akey = f"bulkjob_active:{job['user_id']}_{job['hub_name']}"
        if job.get("status") == "running":
            pipe.set(akey, job["job_id"], ex=_TTL)
        else:
            pipe.delete(akey)
        await pipe.execute()
    except Exception as e:  # pragma: no cover - best effort
        logger.debug(f"job_store.publish failed: {e}")


async def fetch(job_id: str) -> Optional[dict]:
    c = _c()
    if c is None:
        return None
    try:
        raw = await c.get(f"bulkjob:{job_id}")
        return json.loads(raw) if raw else None
    except Exception:
        return None


async def active_id(user_id: int, hub_name: str) -> Optional[str]:
    c = _c()
    if c is None:
        return None
    try:
        v = await c.get(f"bulkjob_active:{user_id}_{hub_name}")
        return v.decode() if isinstance(v, bytes) else v
    except Exception:
        return None


async def request_cancel(job_id: str) -> bool:
    """Ask the owning backend (whichever it is) to stop. True if the job is known and still running."""
    snap = await fetch(job_id)
    if not snap or snap.get("status") != "running":
        return False
    try:
        await _c().set(f"bulkjob_cancel:{job_id}", "1", ex=3600)
        return True
    except Exception:
        return False


async def cancel_flag(job_id: str) -> bool:
    c = _c()
    if c is None:
        return False
    try:
        return bool(await c.exists(f"bulkjob_cancel:{job_id}"))
    except Exception:
        return False
