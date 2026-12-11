"""Supervised background tasks.

`asyncio.create_task(loop())` with no reference and no done-callback means that if the loop ever raises, it just
stops -- archiving, stale-session reaping or lock sweeps can quietly die while /health stays green (found by the
architecture review). supervised() keeps a strong reference, restarts the coroutine with capped exponential backoff,
logs the exception, and exports metrics so an alert can watch them.
"""
import asyncio
import logging
import time
from typing import Awaitable, Callable, Dict, Set

from prometheus_client import Counter, Gauge

logger = logging.getLogger(__name__)

BG_UP = Gauge("marketsim_bg_task_up", "1 while the supervised background task is running", ["name"])
BG_RESTARTS = Counter("marketsim_bg_task_restarts_total", "Times a supervised background task crashed and was restarted", ["name"])

_tasks: Dict[str, "asyncio.Task"] = {}
_strong: Set["asyncio.Task"] = set()


def supervised(name: str, factory: Callable[[], Awaitable[None]], *, max_backoff: float = 60.0) -> "asyncio.Task":
    async def runner() -> None:
        delay = 1.0
        while True:
            started = time.monotonic()
            BG_UP.labels(name).set(1)
            try:
                await factory()
                BG_UP.labels(name).set(0)
                return                                   # the loop ended normally (e.g. disabled by config)
            except asyncio.CancelledError:
                BG_UP.labels(name).set(0)
                raise
            except Exception:
                BG_UP.labels(name).set(0)
                BG_RESTARTS.labels(name).inc()
                logger.exception("background task %r crashed; restarting in %.0fs", name, delay)
                await asyncio.sleep(delay)
                # a task that ran for a while before failing starts over at the minimum delay
                delay = 1.0 if time.monotonic() - started > 300 else min(delay * 2, max_backoff)

    t = asyncio.get_running_loop().create_task(runner(), name=f"bg:{name}")
    _tasks[name] = t
    _strong.add(t)
    t.add_done_callback(_strong.discard)
    return t


def status() -> Dict[str, bool]:
    return {n: not t.done() for n, t in _tasks.items()}
