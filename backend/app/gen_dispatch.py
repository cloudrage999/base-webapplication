"""Job distributor for order generation: Redis Streams + Go workers (tools/genworker), with a local fallback.

Why: the per-order SLE encoding is the CPU hot spot of "Generate Orders". The Python process pool (cpu_pool.py) already
keeps it off the event loop, but it is capped by the cores of the backend containers and costs ~45 us/order. The Go
worker is byte-identical (tools/genworker has a differential test against order_generator._build_order_lines) and does
~250 k orders/s per core, and any number of workers can join the consumer group.

Contract (see tools/genworker/main.go for the worker half):
  genjob:<job>        JSON job metadata (same for every chunk)
  genjobs (stream)    one entry per chunk: job, chunk, data
  <SPOOL>/<job>.<n>.part   finished chunk written by the worker onto the shared spool volume
  genq:<job> (list)   one JSON result per finished chunk

Safety: used only when GEN_WORKERS != "off", a control Redis exists, GEN_SPOOL_DIR is a writable directory shared with
the workers, and at least one worker heartbeat is live. A chunk that errors in the worker or does not come back within
GEN_CHUNK_TIMEOUT_S is computed locally, so the result is always complete and in order.
"""
import glob
import json
import logging
import os
import time
import uuid
from typing import Awaitable, Callable, List, Optional

logger = logging.getLogger(__name__)

STREAM = "genjobs"
HB_PATTERN = "genworker:hb:*"
CHUNK_TIMEOUT_S = float(os.getenv("GEN_CHUNK_TIMEOUT_S", "45"))
_alive_cache = (0.0, 0)


def mode() -> str:
    return os.getenv("GEN_WORKERS", "auto").strip().lower()


async def live_capacity(ctl) -> int:
    """Total concurrency of the workers whose heartbeat is live (0 = none). Cached for 5 s."""
    global _alive_cache
    now = time.time()
    if now - _alive_cache[0] < 5:
        return _alive_cache[1]
    total = 0
    try:
        async for key in ctl.scan_iter(match=HB_PATTERN, count=100):
            try:
                total += int(json.loads(await ctl.get(key) or "{}").get("concurrency", 1))
            except (ValueError, TypeError):
                total += 1
    except Exception:
        logger.debug("worker heartbeat scan failed", exc_info=True)
        total = 0
    _alive_cache = (now, total)
    return total


def normalise_overrides(overrides: dict) -> dict:
    out = {}
    for k, v in (overrides or {}).items():
        if v is None and k in ("AdonCompOmAplKL_CBIC_CVilMbr", "AdonCompOmAplKL_CBIC_CSec"):
            continue                          # the Python encoder treats None as "not provided" for these two
        out[k] = str(v)
    return out


async def enabled(ctl, spool_dir: Optional[str]) -> int:
    """Returns the worker capacity if the distributed path can be used right now, else 0."""
    if mode() == "off" or ctl is None or not spool_dir or not os.path.isdir(spool_dir) or not os.access(spool_dir, os.W_OK):
        return 0
    return await live_capacity(ctl)


async def run_chunks(ctl, spool_dir: str, meta: dict, nchunks: int, chunk_payload: Callable[[int], dict],
                     local_chunk: Callable[[int], Awaitable[tuple]], capacity: int,
                     on_progress: Optional[Callable[[], None]] = None):
    """Async generator: yields (index, kind, value, warnings) strictly in chunk order.
    kind == "file": value is a path of a finished part file; kind == "lines": value is a list of lines (local fallback).
    chunk_payload(i) -> {"sides","qty","price","stop","counter_offset"};  local_chunk(i) -> (lines, warnings)."""
    job = uuid.uuid4().hex
    window = max(2, min(64, capacity * 3))
    results: dict = {}
    sent_at: dict = {}
    next_send = next_yield = 0
    try:
        await ctl.set(f"genjob:{job}", json.dumps(meta), ex=3600)
        while next_yield < nchunks:
            while next_send < nchunks and next_send - next_yield < window:
                await ctl.xadd(STREAM, {"job": job, "chunk": str(next_send), "data": json.dumps(chunk_payload(next_send))},
                               maxlen=20000, approximate=True)
                sent_at[next_send] = time.time()
                next_send += 1
            got = await ctl.blpop(f"genq:{job}", timeout=1)
            if got:
                try:
                    r = json.loads(got[1])
                    if r.get("err"):
                        logger.warning("genworker chunk %s failed (%s) - computing it locally", r.get("chunk"), r["err"])
                        results[r["chunk"]] = ("local", None, [])
                    else:
                        results[r["chunk"]] = ("file", os.path.join(spool_dir, f"{job}.{r['chunk']}.part"), r.get("warnings") or [])
                except (ValueError, KeyError):
                    logger.warning("unreadable genworker result: %r", got)
            now = time.time()
            for i in range(next_yield, next_send):                         # missing too long -> do it ourselves
                if i not in results and now - sent_at[i] > CHUNK_TIMEOUT_S:
                    logger.warning("genworker chunk %d timed out - computing it locally", i)
                    results[i] = ("local", None, [])
            while next_yield in results:
                kind, val, warns = results.pop(next_yield)
                if kind == "local":
                    lines, warns = await local_chunk(next_yield)
                    yield next_yield, "lines", lines, warns
                else:
                    yield next_yield, "file", val, warns
                next_yield += 1
                if on_progress:
                    on_progress()
    finally:
        try:
            await ctl.delete(f"genjob:{job}", f"genq:{job}")
        except Exception:
            logger.debug("genjob cleanup failed", exc_info=True)
        for p in glob.glob(os.path.join(spool_dir, f"{job}.*.part*")):    # late/abandoned parts
            try:
                os.unlink(p)
            except OSError:
                pass


def read_lines(path: str) -> List[str]:
    with open(path, "r", encoding="utf-8") as f:
        data = f.read()
    return data.split("\n")[:-1] if data.endswith("\n") else data.split("\n")
