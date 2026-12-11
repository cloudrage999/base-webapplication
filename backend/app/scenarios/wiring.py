"""Connects Design Scenarios to the running app (bulk sender, hub sessions, audit log, order history)."""
from __future__ import annotations

import hashlib
import logging
from typing import Optional

from . import api as scn_api
from .runner import Deps, Service
from .store import Store

logger = logging.getLogger(__name__)
service: Optional[Service] = None


_args: dict = {}


async def retry_until_ready(every: float = 10.0) -> None:
    """Self-healing: if the tables could not be prepared at startup (Postgres still starting / restarting), keep trying in the
    background so the tab comes back by itself instead of staying "not available" until the backend is restarted."""
    import asyncio
    while service is None and _args:
        await asyncio.sleep(every)
        try:
            if await setup(**_args) is not None:
                logger.info("Design Scenarios recovered after a delayed database")
                return
        except Exception as e:  # setup never raises, but never let the loop die
            logger.warning("Design Scenarios retry failed: %s", e)


async def setup(*, engine, db_url: str, mmtp_manager, bulk_send_service, audit_log, session_manager, redis_fn,
                oracle_identity, cpu_pool=None, server_sample=None) -> Optional[Service]:
    """Called once at startup.  Never raises: a database that is not ready only disables the tab."""
    global service
    _args.clear(); _args.update(engine=engine, db_url=db_url, mmtp_manager=mmtp_manager, bulk_send_service=bulk_send_service, audit_log=audit_log,
                                session_manager=session_manager, redis_fn=redis_fn, oracle_identity=oracle_identity, cpu_pool=cpu_pool, server_sample=server_sample)
    try:
        store = Store(engine)
        await store.ensure_schema()
    except Exception as e:
        logger.error("Design Scenarios disabled: could not prepare its tables (%s)", e)
        return None

    def sess(u, h):
        return mmtp_manager.sessions.get(f"{u}_{h}")

    def ready(u, h):
        s = sess(u, h)
        return bool(s and s["sender"].ready_to_send)

    async def pause_push(u, h, paused):
        s = sess(u, h)
        rcv = s and s.get("receiver")
        if rcv is not None and hasattr(rcv, "set_push_paused"):
            await rcv.set_push_paused(paused)

    def hub_addr(u, h):
        s = sess(u, h)
        c = s and s.get("config")
        return f"{c.server_ip}:{c.sender_port}/{c.receiver_port}" if c else None

    async def refdata(u):
        ident = await oracle_identity(u)
        return hashlib.sha1(ident.encode(), usedforsecurity=False).hexdigest()[:12] if ident else None

    def audit(user, event, detail):
        audit_log.write_audit_background(user["user_id"], user["username"], event, detail)

    import lab as _lab

    def add_tap(uid, tap):
        a = _lab.accumulator(uid)
        if tap not in a.taps:
            a.taps.append(tap)

    def remove_tap(uid, tap):
        a = _lab.accumulator(uid)
        if tap in a.taps:
            a.taps.remove(tap)

    async def order_records(uid, hub, ids):
        """Raw 0001 order messages of already sent orders (the raw-order store), by order id."""
        import order_store
        out = {}
        r = redis_fn()
        for i in range(0, len(ids), 20000):
            raws = await order_store.get_many(r, uid, hub, ids[i:i + 20000])
            for oid, m in raws.items():
                if isinstance(m, str) and m[16:20] == "0001" and len(m) >= 227:
                    out[oid] = m
        return out

    deps = Deps(add_tap=add_tap, remove_tap=remove_tap, order_records=order_records, server_sample=server_sample, send_bulk=bulk_send_service.start_bulk_send, job_status=bulk_send_service.get_job, cancel_job=bulk_send_service.request_cancel,
                session_ready=ready, pause_push=pause_push, audit=audit, refdata_hash=refdata, hub_addr=hub_addr, db_url=db_url,
                pool=cpu_pool, redis_fn=redis_fn)
    service = Service(store, deps)
    swept = await service.sweep_interrupted()
    if swept:
        logger.warning("Design Scenarios: marked %d run(s)/campaign(s) interrupted by a restart", swept)
    scn_api.init(service, session_manager.get_order_history, redis_fn)
    scn_api.SM = session_manager
    logger.info("Design Scenarios ready")
    return service
