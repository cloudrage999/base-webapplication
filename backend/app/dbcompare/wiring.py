"""Connects the Database Compare to the running app: tables, API, scheduler."""
from __future__ import annotations

import asyncio
import logging
from typing import Optional

from . import api
from .scheduler import Scheduler
from .store import Store

logger = logging.getLogger(__name__)
store: Optional[Store] = None
scheduler: Optional[Scheduler] = None


async def setup(engine, audit_log) -> bool:
    """Called at startup. Never raises: a database that is not ready only disables the tab (retry_until_ready brings it back)."""
    global store, scheduler
    try:
        s = Store(engine)
        await s.ensure_schema()
    except Exception as e:
        logger.error("Database Compare disabled: could not prepare its tables (%s)", e)
        return False
    store = s
    api.configure(s, audit_log)
    scheduler = Scheduler(s)
    return True


async def retry_until_ready(engine, audit_log, every: float = 10.0) -> None:
    while store is None:
        await asyncio.sleep(every)
        if await setup(engine, audit_log):
            logger.info("Database Compare recovered after a delayed database")
            return


async def scheduler_loop(engine, audit_log) -> None:
    while scheduler is None:
        await asyncio.sleep(5)
    await scheduler.loop()
