# cpu_pool.py
"""
Process pool for genuinely CPU-bound work.

WHY THIS EXISTS (2026-09, multi-user performance investigation):
This app's I/O (Redis, the hub TCP session, Oracle) is already async or
offloaded to a ThreadPoolExecutor (see oracle_refdata.py, auth.py's
default executor). That's correct for I/O -- Python threads release the
GIL during a blocking syscall, so a ThreadPoolExecutor genuinely lets
multiple I/O waits overlap.

It does NOT help pure-Python CPU work (loops, string building, math) --
the GIL means only one thread runs Python bytecode at a time no matter
how many threads exist. order_generator.py's per-order SLE-message-
encoding loop is exactly this: real CPU work, no I/O, that used to run
inline on the single asyncio event loop thread. With two users
generating/encoding large batches at the same time, they didn't run in
parallel -- they took turns on the one core the event loop runs on,
and every OTHER user's WebSocket pings, hub responses, and small
requests shared that same thread and queued up behind it. That's the
"second user does a bunch of orders and everything stalls" symptom,
independent of how many uvicorn workers are configured (each worker is
itself single-threaded for its own event loop).

The fix: run that CPU work in separate OS processes via
ProcessPoolExecutor, which sidesteps the GIL entirely -- each process
has its own interpreter and can genuinely execute on its own core. The
main event loop stays free the whole time to service everyone else.

Sized conservatively by default to leave headroom on an 8-core box for
Postgres/Redis/Redpanda containers plus the app's own event loop thread.
Tune via CPU_POOL_WORKERS if profiling under real multi-user load shows
room to grow (or a need to shrink, if it's starving the other
containers).
"""
import concurrent.futures
import logging
import os
import random
from typing import Optional

logger = logging.getLogger(__name__)

_CPU_POOL_WORKERS = int(os.getenv("CPU_POOL_WORKERS", "4"))

_pool: Optional[concurrent.futures.ProcessPoolExecutor] = None


def _worker_init():
    """Runs once in each forked worker process at pool startup.

    ProcessPoolExecutor forks all its workers up front, before any of
    them have executed a task. On Linux, fork() means every worker
    inherits the PARENT's exact `random` module state at that instant --
    without reseeding, the very first job handed to each freshly-forked
    worker would draw the SAME "random" sequence (same simulated
    prices/quantities/account picks) as every other worker's first job,
    which defeats the point of randomized test-data generation. Each
    worker seeds itself independently from OS entropy so their sequences
    diverge immediately, not just after each worker happens to have
    processed something.
    """
    random.seed(os.urandom(16))


def init_pool() -> concurrent.futures.ProcessPoolExecutor:
    """Call once at app startup. Idempotent."""
    global _pool
    if _pool is None:
        _pool = concurrent.futures.ProcessPoolExecutor(
            max_workers=_CPU_POOL_WORKERS,
            initializer=_worker_init,
        )
        logger.info(f"✅ CPU process pool started ({_CPU_POOL_WORKERS} workers)")
    return _pool


def get_pool() -> concurrent.futures.ProcessPoolExecutor:
    """Any caller that needs the pool. Lazily initializes as a safety net
    if somehow called before startup() has run, so a missed wiring spot
    fails soft (slightly slower cold start) rather than crashing."""
    if _pool is None:
        return init_pool()
    return _pool


def shutdown_pool():
    global _pool
    if _pool is not None:
        _pool.shutdown(wait=True, cancel_futures=True)
        _pool = None
        logger.info("CPU process pool shut down")
