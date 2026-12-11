"""Connects Team Workspace to the running app."""
from __future__ import annotations

import logging
from typing import Optional

from . import api, chat, defaults
from .store import Store

logger = logging.getLogger(__name__)
store: Optional[Store] = None
last_error: str = ""
_args: dict = {}
_retry_at = 0.0
_retry_lock = None


async def setup(*, engine, push_local=None, redis_fn=None) -> Optional[Store]:
    """Called once at startup.  Never raises: a database that is not ready only disables the tab -- and the first
    request after the database comes up retries (see ensure_ready), so a slow Postgres start no longer needs a restart."""
    global store, last_error
    _args.update(engine=engine, push_local=push_local, redis_fn=redis_fn)
    try:
        st = Store(engine)
        await st.ensure_schema()
    except Exception as e:
        last_error = f"{type(e).__name__}: {str(e)[:300]}"
        logger.error("Team Workspace disabled: could not prepare its tables (%s)", e)
        return None
    last_error = ""
    store = st
    api.init(st)
    defaults.init(engine)
    try:
        logger.info("default team groups: %s", await defaults.sync_all())
    except Exception as e:      # the users table may not exist yet in a test database
        logger.warning("default team groups not synced: %s", e)
    chat.configure(push_local, redis_fn or (lambda: None))
    logger.info("Team Workspace ready")
    return st


async def ensure_ready() -> Optional[Store]:
    """Retry the one-time setup when it failed at startup (e.g. Postgres was still starting). At most one attempt per 10 s."""
    global _retry_at, _retry_lock
    import asyncio, time
    if store is not None or not _args:
        return store
    if _retry_lock is None:
        _retry_lock = asyncio.Lock()
    async with _retry_lock:
        if store is not None or time.monotonic() < _retry_at:
            return store
        _retry_at = time.monotonic() + 10
        return await setup(**_args)
