"""Connects the Infrastructure Center to the running app: tables, API, collector."""
from __future__ import annotations

import asyncio
import logging
from typing import Optional

from . import api
from . import engine as E
from .store import Store

logger = logging.getLogger(__name__)
store: Optional[Store] = None


async def setup(engine, audit_log, redis_fn) -> bool:
    """Called at startup. Never raises: a database that is not ready only disables the view until retry_until_ready succeeds."""
    global store
    try:
        s = Store(engine)
        await s.ensure_schema()
    except Exception as e:
        logger.error("Infrastructure Center disabled: could not prepare its tables (%s)", e)
        return False
    store = s
    api.configure(s, audit_log, redis_fn)
    E.engine = E.Engine(s, redis_fn, audit_log)
    return True


async def retry_until_ready(engine, audit_log, redis_fn, every: float = 10.0) -> None:
    while store is None:
        await asyncio.sleep(every)
        if await setup(engine, audit_log, redis_fn):
            logger.info("Infrastructure Center recovered after a delayed database")
            return


async def collector_loop() -> None:
    while E.engine is None:
        await asyncio.sleep(5)
    await E.engine.loop()
