#!/usr/bin/env python3
import auth as _auth_mod
import os
import time
import json
import orjson  # PERFORMANCE (2026-09): faster drop-in serializer for the
# per-response WebSocket push hot path (WebSocketManager._flush_user) --
# same reasoning as session_manager.py's own use of it, see that file's
# import comment for the compatibility verification.

def _fast_dumps_str(obj) -> str:
    """orjson with a stdlib fallback (see session_manager._fast_dumps)."""
    try:
        return orjson.dumps(obj, option=orjson.OPT_NON_STR_KEYS).decode()
    except Exception:
        return json.dumps(obj)
import asyncio
import logging
import concurrent.futures
from datetime import datetime
from typing import Optional
from pathlib import Path

from fastapi import FastAPI, WebSocket, Depends, WebSocketDisconnect, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.responses import Response
import uvicorn
from sqlalchemy import select

from config import settings
from database import AsyncSessionLocal
import database
import ops_metrics  # noqa: F401  (registers the certificate-expiry and backup-age gauges)
from models import AuditLog, PasswordHistory, AppConfig
from auth import (
    init_redis,
)
import audit_log
import app_config as app_config_module
from session_manager import TradingSessionManager, INSTANCE_ID as _SM_INSTANCE_ID
from oracle_refdata import (
    ensure_oracle_client,
)
import cpu_pool

try:
    from kafka import KafkaProducer  # noqa: F401  (availability probe)
    HAS_KAFKA = True
except ImportError:
    HAS_KAFKA = False
    logging.warning("Kafka not available")

# force=True: an earlier-imported library may already have installed a root
# handler (level WARNING), which silently turned this call into a no-op and
# hid every application log line in `docker logs` (no "session created", no
# MMTP disconnect reasons, no stale-session reaper warnings).
logging.basicConfig(
    level=getattr(logging, os.environ.get("LOG_LEVEL", "INFO").upper(), logging.INFO),
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    force=True,
)
logger = logging.getLogger(__name__)

# 2026-11 review: while the broker is down, kafka-python logs several lines per reconnect attempt (INFO + 2x ERROR every
# couple of seconds), which floods `docker logs` and rotates real messages out. Keep WARNING+ from the client libs only
# for the connection-level chatter; real application errors are logged by our own loggers.
for _n in ("kafka.conn", "kafka.client", "kafka.cluster"):
    logging.getLogger(_n).setLevel(logging.CRITICAL if os.environ.get("KAFKA_CLIENT_LOG", "quiet") == "quiet" else logging.WARNING)

# item 17-8 (2026-08): fixed dummy bcrypt hash used ONLY to keep login()'s
# response time consistent when the username doesn't exist at all (see the
# comment at that call site). Not a real credential for anything -- it's
# never going to match a real password, it exists purely so a bcrypt
# verify of comparable cost always runs regardless of whether the
# username is real.
_DUMMY_PASSWORD_HASH = "$2b$12$1Cc3Red6h4pyjtBK4wXaEuFC9baXSlWWosDh3zUylt9vhXogSxrN6"

# HARDENING (2026-10): the interactive API docs / OpenAPI schema enumerate every
# endpoint (incl. admin ones) for anyone who can reach the server. Off in production
# unless ENABLE_API_DOCS=1 is set deliberately.
_DOCS_ENABLED = (not settings.is_production) or os.getenv("ENABLE_API_DOCS", "0") == "1"
try:
    from fastapi.responses import ORJSONResponse as _DefaultResponse   # orjson: several times faster than the stdlib encoder on big lists
except Exception:  # pragma: no cover
    from fastapi.responses import JSONResponse as _DefaultResponse
app = FastAPI(
    default_response_class=_DefaultResponse,
    title="Trading System Backend",
    docs_url="/docs" if _DOCS_ENABLED else None,
    redoc_url="/redoc" if _DOCS_ENABLED else None,
    openapi_url="/openapi.json" if _DOCS_ENABLED else None,
)


# ── SELF-HEALING (2026-11): a restarting Postgres / Redis used to surface as a bare "500 Internal Server Error" with a
# traceback in the log, which the browser shows as a generic failure. These are TRANSIENT, so answer 503 + Retry-After
# with a plain message: the UI (and any client) can tell "try again in a few seconds" from a real bug, and the log gets
# one warning line instead of a stack trace per request. Everything else still goes to the normal 500 path.
def _transient_types() -> tuple:
    out: list = [ConnectionRefusedError, ConnectionResetError, ConnectionAbortedError]
    try:
        from sqlalchemy.exc import OperationalError, InterfaceError
        out += [OperationalError, InterfaceError]
    except Exception:  # pragma: no cover
        pass
    try:
        from redis.exceptions import ConnectionError as _RC, TimeoutError as _RT, BusyLoadingError as _RB
        out += [_RC, _RT, _RB]
    except Exception:  # pragma: no cover
        pass
    return tuple(out)


_TRANSIENT = _transient_types()


async def _transient_handler(request: Request, exc: Exception):
    logging.getLogger("app.transient").warning("%s %s: %s unavailable (%s)", request.method, request.url.path, type(exc).__name__, str(exc)[:120])
    return JSONResponse(status_code=503, headers={"Retry-After": "5"},
                        content={"detail": "A required service (database or cache) is restarting or unreachable. Please retry in a few seconds.", "retryable": True})


for _t in _TRANSIENT:
    app.add_exception_handler(_t, _transient_handler)

# BAD INPUT THAT REACHES THE DATABASE (2026-11): an id outside int4/int8 range ("/api/scenarios/99999999999") or a NUL byte in a
# text value made Postgres raise a data-exception (SQLSTATE class 22), which surfaced as a 500 + stack trace. That is the
# caller's mistake, not a server fault: answer 422 with a plain message. Any other database error keeps the normal 500 path.
try:
    from sqlalchemy.exc import DBAPIError as _DBAPIError, DataError as _DataError

    async def _bad_input_handler(request: Request, exc: Exception):
        orig = getattr(exc, "orig", None)
        code = str(getattr(orig, "sqlstate", "") or getattr(getattr(orig, "__cause__", None), "sqlstate", "") or "")
        if isinstance(exc, _DataError) or code.startswith("22"):
            return JSONResponse(status_code=422, content={"detail": "A parameter is out of range or contains characters that cannot be stored."})
        logging.getLogger("app.db").exception("%s %s: database error", request.method, request.url.path)
        return JSONResponse(status_code=500, content={"detail": "Internal Server Error"})

    app.add_exception_handler(_DBAPIError, _bad_input_handler)
except Exception:  # pragma: no cover
    pass

# CORS: the SPA and the API share one origin behind nginx, so production sends NO Access-Control-Allow-Origin header at all
# (a foreign site cannot read any response). The permissive form exists only for `npm run dev` against a local backend.
if not settings.is_production:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )


# One pure-ASGI layer for every /api response: no-store caching headers, and the change audit (who changed what, result,
# time) -- see edge.py. (It replaced two @app.middleware("http") layers whose per-request overhead showed up in load tests.)
from edge import ApiEdge
app.add_middleware(ApiEdge, ip_of=_auth_mod.request_ip)

import respd_client
import bg
from slot_failover import SlotFailoverMiddleware
app.add_middleware(SlotFailoverMiddleware)   # self-heal when a backend slot dies (nginx @slot_failover, see slot_failover.py)
import kafka_access as _kafka_access
_DEFERRED_ROUTERS: list = []   # included at the end of this file, see there
_DEFERRED_ROUTERS.append(_kafka_access.router)
import grafana_access as _grafana_access
_DEFERRED_ROUTERS.append(_grafana_access.router)
import monitoring_api as _monitoring_api
app.include_router(_monitoring_api.router)   # one route, polled by every open Monitoring tab: matched first
from scenarios import api as _scenarios_api
app.include_router(_scenarios_api.hot_router)   # polled by every open tab: matched first (see the end of this file)
from scenarios import evidence as _scn_evidence  # noqa: F401  (also read by name from other modules)
_DEFERRED_ROUTERS.append(_scenarios_api.router)
from dbcompare import api as _dbc_api
_DEFERRED_ROUTERS.append(_dbc_api.router)
from infra import api as _infra_api   # Infrastructure Center (Monitoring tab): servers over SSH, processes, services, alerts
_DEFERRED_ROUTERS.append(_infra_api.router)
from infra import remote as _remote   # Remote Access: SSH terminals, SFTP files, RDP / VNC desktops (guacd), access grants
_DEFERRED_ROUTERS.append(_remote.router)
_DEFERRED_ROUTERS.append(_remote.admin_router)
app.include_router(_remote.ws_router)
from workspace import api as _workspace_api
_DEFERRED_ROUTERS.append(_workspace_api.router)
from workspace import library as _ws_library, chat as _ws_chat, profile as _ws_profile, quota as _ws_quota
_DEFERRED_ROUTERS.append(_ws_library.router)
_DEFERRED_ROUTERS.append(_ws_profile.router)
_DEFERRED_ROUTERS.append(_ws_quota.router)
_DEFERRED_ROUTERS.append(_ws_chat.router)
from routers import admin as _r_admin, kafkaview as _r_kafkaview, hubconfig as _r_hubconfig, auth as _r_auth, orders as _r_orders, oracle as _r_oracle, session as _r_session, msggen as _r_msggen, hubtools as _r_hubtools, hubdiag as _r_hubdiag   # split out of main.py
from routers import querybuilder as _r_querybuilder   # Visual Oracle Query Builder (read-only, structured queries only)
# Explicit imports for the names main.py itself uses (they used to be reachable only through the runtime globals() copy below,
# which static analysis cannot see: ruff reported 14 F821 here and the lint gate had to exempt this file).
from routers.oracle import _get_user_oracle_creds
from routers.session import _orphan_session_reaper
# Names that used to live in this file (helpers, request models, handlers) stay reachable as main.<name>: the rest of
# main.py and the tests reach for them. Only names main does not already define are re-exported.
for _mod in (_r_auth, _r_session, _r_oracle, _r_hubconfig, _r_orders, _r_admin, _r_kafkaview):
    for _k, _v in vars(_mod).items():
        if not _k.startswith("__") and _k not in globals():
            globals()[_k] = _v
for _r in (_r_auth, _r_session, _r_oracle, _r_hubconfig, _r_orders, _r_admin, _r_kafkaview, _r_msggen, _r_hubtools, _r_hubdiag, _r_querybuilder):
    _DEFERRED_ROUTERS.append(_r.router)

from fastapi.staticfiles import StaticFiles
os.makedirs("static", exist_ok=True)   # a fresh clone has no (empty) static folder; tests and local runs must still start
app.mount("/static", StaticFiles(directory="static"), name="static")

from fastapi import Query
from bulk_order_service import bulk_order_service



from kafka_manager import (  # split out of main.py
    kafka_manager,
)

from ws_manager import (  # split out of main.py
    websocket_manager,
)

# === IN-MEMORY ORDER COUNTER ===

# Counter management is handled entirely by session_manager.get_next_counter()
# which uses atomic Redis INCR — no local lock or DB writes needed per order.


from mmtp_manager import (  # split out of main.py
    mmtp_manager,
)

# === HELPERS ===

from deps import require_admin  # noqa: E402  (moved to deps.py so routers/ can import it)

# Module-level reference, populated at startup
session_manager: Optional[TradingSessionManager] = None


# === STARTUP / SHUTDOWN ===

@app.on_event("startup")
async def startup():
    global session_manager
    logger.info("Starting Trading System Backend...")
    try:   # every Redis reply is parsed by this; the pure-Python parser costs ~a third of the CPU of a bulk send
        from redis.utils import HIREDIS_AVAILABLE
        if HIREDIS_AVAILABLE:
            logger.info("Redis reply parser: hiredis (C)")
        else:
            logger.warning("Redis reply parser: pure Python (hiredis missing or older than redis-py accepts) -- much slower; see backend/requirements.txt")
    except Exception:
        logger.debug("could not tell which Redis parser is in use", exc_info=True)

    # HARDENING (2026-09, multi-user architectural audit): every
    # run_in_executor(None, ...) / asyncio.to_thread(...) call anywhere in
    # this app (bcrypt hashing/verification in auth.py, every Kafka admin/
    # producer call in KafkaManager) shares Python's DEFAULT thread pool --
    # previously never explicitly sized, just left at whatever
    # ThreadPoolExecutor's own default happens to compute
    # (min(32, os.cpu_count() + 4), and os.cpu_count() reads the HOST's
    # total cores, not this container's cgroup cpus limit, so it silently
    # drifts every time the container's CPU allocation changes without
    # anyone touching this file). Not a bug by itself at this app's
    # current scale, but an ACCIDENTAL default is the wrong way to size a
    # shared resource multiple unrelated subsystems depend on -- sizing it
    # explicitly here makes it a deliberate, documented, easily-adjusted
    # capacity decision instead of interpreter trivia. 20 gives headroom
    # for bcrypt (one login at a time is normal, but nothing stops several
    # overlapping) plus Kafka's admin/producer calls without over-
    # allocating OS threads on an 8-core box.
    # pg_stat_statements: the library is preloaded by the postgres container (docker-compose); the extension just has to exist in
    # this database. Best effort -- an external Postgres without the library simply skips it.
    try:
        from sqlalchemy import text as _t
        async with database.engine.begin() as _c:
            await _c.execute(_t("CREATE EXTENSION IF NOT EXISTS pg_stat_statements"))
    except Exception as _e:
        logger.info("pg_stat_statements not enabled (%s)", str(_e).splitlines()[0][:120])

    # Bring an existing database up to this release's schema (forward-only, locked, idempotent) before anything reads it.
    from auto_migrate import run_pending as _auto_migrate
    await _auto_migrate()

    loop = asyncio.get_event_loop()
    loop.set_default_executor(concurrent.futures.ThreadPoolExecutor(
        max_workers=20, thread_name_prefix="default-pool"
    ))

    # PERFORMANCE (2026-09, multi-user investigation): separate PROCESS pool
    # for genuinely CPU-bound work (order generation's per-order encoding
    # loop) -- see cpu_pool.py's own header for why this is a different
    # pool from the ThreadPoolExecutor above (threads don't parallelize
    # CPU-bound Python due to the GIL; only processes do). Started once
    # here and reused for the life of the app; workers are forked up front
    # so the first request after startup doesn't pay fork cost.
    cpu_pool.init_pool()

    await init_redis()
    await kafka_manager.init()
    bg.supervised('kafka_flush', kafka_manager._periodic_flush_loop)
    bg.supervised('kafka_drain', kafka_manager._drain_loop)
    # PERF (2026-10): make the event-loop / HTTP implementation visible in the
    # logs (uvicorn picks uvloop + httptools automatically when installed via
    # uvicorn[standard]; this confirms it really did, on the deployed image).
    try:
        logger.info("event loop implementation: %s.%s",
                    type(asyncio.get_running_loop()).__module__,
                    type(asyncio.get_running_loop()).__name__)
    except Exception:
        logger.debug("suppressed error in %s", __name__, exc_info=True)
    # PERF (2026-10): garbage-collector tuning for a long-lived, allocation-heavy
    # asyncio service. Every response creates a few short-lived dicts/lists;
    # with CPython's default gen-0 threshold (700) the cyclic GC fired
    # constantly, and with a large live heap its older-generation passes
    # scale with the number of tracked objects. gc.freeze() moves everything
    # alive right now (imports, routes, config) out of the collector's view
    # for good, and a higher gen-0 threshold makes collections ~70x rarer.
    # Measured on the receive pipeline: ~+4-5% throughput, and it removes the
    # old-generation pauses on a big heap. Disable with GC_TUNE=0; override the
    # thresholds with GC_THRESHOLDS="50000,20,20".
    if os.getenv("GC_TUNE", "1") != "0":
        try:
            import gc
            gc.collect()
            gc.freeze()
            _th = tuple(int(x) for x in os.getenv("GC_THRESHOLDS", "50000,20,20").split(","))
            gc.set_threshold(*_th)
            logger.info("GC tuned: frozen=%d objects, thresholds=%s", gc.get_freeze_count(), _th)
        except Exception as _e:
            logger.warning("GC tuning skipped: %s", _e)
    if os.getenv("PIPELINE_DIAG", "1") != "0":
        bg.supervised('loop_lag_sampler', _loop_lag_sampler)
        bg.supervised('pipeline_diag', _pipeline_diag_loop)

    from auth import redis_client
    session_manager = TradingSessionManager(redis_client)
    shared_cache.redis = redis_client
    # every backend applies System Configuration changes made on ANY backend within ~1 s (see app_config.watch)
    app_config_module.attach_redis(_auth_mod.ctl())      # config-change sync is control traffic

    async def _on_config_change(changed):
        if any(k in ("KAFKA_BOOTSTRAP_SERVERS", "KAFKA_SASL_USERNAME", "KAFKA_SASL_PASSWORD") for k in changed):
            logger.info("config changed (%s): reconnecting Kafka", ", ".join(changed))
            await kafka_manager.init()
    app_config_module.on_change(_on_config_change)
    globals()["_config_watch_task"] = asyncio.get_running_loop().create_task(app_config_module.watch())

    # Oracle reference-data bridge (Generate Orders tab) is per-user now --
    # each user configures and queries their OWN DB independently (see
    # UserDbConfig in models.py), with no shared pool or cache of any kind.
    # There's nothing global to load/configure at startup any more. The
    # only process-wide, credential-independent piece is Thick-mode
    # initialization, which we can warm up now so the very first query any
    # user makes doesn't pay that one-time cost.
    ensure_oracle_client()      # decides Thick / Thin once, at startup (cannot change later)

    # Inject websocket_manager into session_manager (breaks circular import)
    from session_manager import set_websocket_manager
    set_websocket_manager(websocket_manager)

    from bulk_order_service import set_session_manager
    set_session_manager(session_manager)

    # item 16 throughput investigation (2026-08): new, additive bulk-send
    # background task service -- see bulk_send_service.py's own header for
    # why this exists and exactly what it does/doesn't touch.
    import bulk_send_service
    bulk_send_service.set_dependencies(session_manager, mmtp_manager, bulk_order_service, websocket_manager, kafka_manager)

    # Design Scenarios (scenarios/): tables are created idempotently here; failure only disables the tab.
    from scenarios import wiring as _scn_wiring
    from database import engine as _scn_engine

    async def _oracle_identity(uid):
        c = await _get_user_oracle_creds(uid)
        return f"{c.dsn}/{c.user}/{c.auth_mode}" if c else None
    await _scn_wiring.setup(engine=_scn_engine, db_url=settings.DATABASE_URL, mmtp_manager=mmtp_manager, bulk_send_service=bulk_send_service,
                            audit_log=audit_log, session_manager=session_manager, redis_fn=lambda: session_manager.redis,   # DATA Redis: it holds the order records and the scenario job queue (not the control instance)
                            oracle_identity=_oracle_identity, server_sample=lambda: {"loop_lag_p99_ms": _loop_lag_stats()["p99_ms"]},
                            cpu_pool=cpu_pool.get_pool() if os.getenv("SCN_GRADE_MODE", "process") in ("process", "queue") else None)

    if _scn_wiring.service is None:
        bg.supervised('scenarios_retry', _scn_wiring.retry_until_ready)

    # Database Compare (dbcompare/): tables are created idempotently here; failure only disables the tab.
    # Its scheduler starts comparison workers (separate processes) and resumes runs whose worker was lost.
    from dbcompare import wiring as _dbc_wiring
    if not await _dbc_wiring.setup(_scn_engine, audit_log):
        bg.supervised('dbcompare_retry', lambda: _dbc_wiring.retry_until_ready(_scn_engine, audit_log))
    bg.supervised('dbcompare_scheduler', lambda: _dbc_wiring.scheduler_loop(_scn_engine, audit_log))

    # Infrastructure Center (infra/): tables idempotent; one collector per backend, only the Redis lease holder polls servers.
    from infra import wiring as _infra_wiring
    if not await _infra_wiring.setup(_scn_engine, audit_log, _auth_mod.ctl):
        bg.supervised('infra_retry', lambda: _infra_wiring.retry_until_ready(_scn_engine, audit_log, _auth_mod.ctl))
    bg.supervised('infra_collector', _infra_wiring.collector_loop)

    # Team Workspace (workspace/): tables are created idempotently here; failure only disables the tab.
    from workspace import wiring as _ws_wiring
    await _ws_wiring.setup(engine=_scn_engine, push_local=websocket_manager.send_to_user, redis_fn=lambda: _auth_mod.ctl())
    bg.supervised('ws_chat_subscriber', _ws_chat.subscriber)

    # PERFORMANCE (item 4): periodic sweep of idle per-order asyncio.Lock
    # entries -- see session_manager._order_locks comment.
    bg.supervised('order_lock_sweep', session_manager.start_order_lock_sweep)

    # SECURITY: sanity-check the new tables exist. If this is an EXISTING
    # database (not a fresh volume), the schema needs a migration applied.
    # This just makes the failure mode loud and actionable instead of a
    # confusing 500 on first login.
    try:
        async with AsyncSessionLocal() as db:
            await db.execute(select(AuditLog).limit(1))
            await db.execute(select(AppConfig).limit(1))
            await db.execute(select(PasswordHistory).limit(1))
    except Exception as e:
        logger.error(
            "❌ New security tables (audit_log / app_config / password_history) "
            "are missing or unreadable. If this is an EXISTING database, run the "
            "migration script -- underlying error: "
            f"{e}"
        )

    bg.supervised('audit_cleanup', _periodic_audit_log_cleanup)
    bg.supervised('batch_cleanup', _periodic_batch_cleanup)
    bg.supervised('orphan_reaper', _orphan_session_reaper)

    # PLACEMENT heartbeat (2026-10): publish this backend's load so login can place new
    # users on the least-loaded live backend (see placement.py).
    import placement as _placement
    _slot = _placement.my_slot()
    # hubd receivers checkpoint their response cursor here, so a backend that takes a session over resumes where it stopped
    from mmtp_service import hubd_client as _hubd_cp
    _hubd_cp.set_checkpoint_store(_auth_mod.ctl())
    if _slot and session_manager and session_manager.redis:
        app.state.placement_task = asyncio.create_task(
            _placement.heartbeat_loop(_auth_mod.ctl(), _slot, _placement_stats))

    logger.info("✅ Backend started successfully")


async def _periodic_batch_cleanup():
    """
    RESOURCE LEAK FIX (2026-09, resource-usage audit): bulk_order_service's
    own cleanup_old_data() -- which removes active_batches entries older
    than max_age_hours -- was fully implemented but never actually
    SCHEDULED anywhere, unlike _periodic_audit_log_cleanup() right below
    (which IS scheduled). active_batches holds the complete parsed order
    list for every file anyone has ever loaded via "Load Order File" (see
    bulk_order_service.parse_order_file) -- for a large file that's a
    genuinely large amount of RAM, and with nothing ever removing old
    entries, that memory was never freed for the lifetime of the backend
    process, growing with every file load across every user, forever.
    Runs hourly (finer-grained than the daily audit-log sweep below, since
    a stuck/abandoned batch here is pure wasted RAM, not something anyone
    is relying on being retrievable later).
    """
    while True:
        await asyncio.sleep(60 * 60)
        try:
            before = len(bulk_order_service.active_batches)
            bulk_order_service.cleanup_old_data(max_age_hours=24)
            after = len(bulk_order_service.active_batches)
            if before != after:
                logger.info(f"Batch cleanup sweep: freed {before - after} stale batch(es) ({after} still active)")
        except Exception as e:
            logger.error(f"Batch cleanup sweep failed: {e}")


async def _periodic_audit_log_cleanup():
    """Retention sweep for audit_log -- runs once a day, keeps the table
    from growing unbounded."""
    while True:
        await asyncio.sleep(24 * 60 * 60)
        try:
            retention_days = int(await app_config_module.get_config("AUDIT_LOG_RETENTION_DAYS"))
            removed = await audit_log.cleanup_old_audit_logs(retention_days)
            if removed:
                logger.info(f"🧹 Audit log retention sweep: removed {removed} rows older than {retention_days} days")
        except Exception as e:
            logger.error(f"Audit log cleanup failed: {e}")

@app.on_event("shutdown")
async def shutdown():
    logger.info("Shutting down...")
    # Leave the placement pool first so no new login is routed to a backend that is stopping.
    try:
        import placement as _placement
        _t = getattr(app.state, "placement_task", None)
        if _t:
            _t.cancel()
        if _placement.my_slot() and _auth_mod.ctl():
            await _auth_mod.ctl().delete(_placement.hb_key(_placement.my_slot()))
    except Exception:
        logger.debug("suppressed error in %s", __name__, exc_info=True)
    for key in list(mmtp_manager.sessions.keys()):
        parts = key.split("_", 1)
        if len(parts) == 2:
            await mmtp_manager.disconnect_session(int(parts[0]), parts[1])
    # Flush any Kafka archive records still sitting in the publish queue
    # (see KafkaManager's class comment) so a clean stop doesn't lose the
    # last <=20ms worth of them.
    try:
        if kafka_manager.producer and kafka_manager._queue:
            leftover = list(kafka_manager._queue)
            kafka_manager._queue.clear()
            if kafka_manager._arch_cfg is not None and kafka_manager._archiver_alive():
                if leftover:
                    kafka_manager._submit_to_archiver(leftover)
                for _ in range(40):  # let the writer thread empty its frame queue (<= 2 s)
                    if not kafka_manager._arch_frames:
                        break
                    await asyncio.sleep(0.05)
                try:
                    kafka_manager._arch_proc.stdin.close()  # EOF -> child flushes and exits
                    kafka_manager._arch_proc.wait(timeout=8)
                except Exception:
                    logger.debug("suppressed error in %s", __name__, exc_info=True)
            else:
                kafka_manager._send_batch_blocking(leftover)
                kafka_manager.producer.flush(timeout=2)
    except Exception as e:
        logger.warning(f"Kafka shutdown drain failed: {e}")
    # Wait for any in-flight generation chunks to finish rather than
    # killing worker processes mid-encode.
    cpu_pool.shutdown_pool()


# === ROUTES ===

@app.get("/", response_class=HTMLResponse)
async def read_root():
    paths = [
        Path(__file__).parent / "static" / "index.html",
        Path("/app/static/index.html"),
    ]
    for p in paths:
        if p.exists():
            return HTMLResponse(content=p.read_text(encoding="utf-8"))
    return HTMLResponse(content="<h1>Backend Running</h1><p><a href='/docs'>API Docs</a></p>")

_HEALTH_CACHE: list = [0.0, None]


@app.get("/health", include_in_schema=False)
async def health():
    """PUBLIC liveness/readiness probe (used by the Docker HEALTHCHECK and nginx).

    HARDENING (2026-10): this used to return per-session MMTP details (keys contain
    user ids and hub names), raw DB/Redis exception text and the environment name to
    ANYONE who could reach the server. It now answers only ok/degraded; the full
    picture moved behind admin authentication at GET /api/admin/health.
    """
    # PERFORMANCE (2026-11): nginx, the Docker HEALTHCHECK, the dashboard and monitoring all poll this; every call cost a Postgres
    # round trip + a Redis ping. The answer is now shared for 1 s (an outage is still reported within a second).
    _now = time.monotonic()
    if _now - _HEALTH_CACHE[0] < 1.0 and _HEALTH_CACHE[1] is not None:
        return _HEALTH_CACHE[1]
    redis_ok = db_ok = False
    try:
        if session_manager and session_manager.redis:
            await asyncio.wait_for(session_manager.redis.ping(), timeout=2)
            redis_ok = True
    except Exception:
        logger.debug("suppressed error in %s", __name__, exc_info=True)
    try:
        async with AsyncSessionLocal() as db:
            await asyncio.wait_for(db.execute(select(1)), timeout=3)
        db_ok = True
    except Exception:
        logger.debug("suppressed error in %s", __name__, exc_info=True)
    _res = {"status": "healthy" if (redis_ok and db_ok) else "degraded"}
    _HEALTH_CACHE[0] = time.monotonic(); _HEALTH_CACHE[1] = _res
    return _res


@app.get("/api/admin/health")
async def health_details(current_user: dict = Depends(require_admin)):
    # ── Redis check ──────────────────────────────────────────────────────────
    redis_status = "disconnected"
    redis_latency_ms = None
    try:
        if session_manager and session_manager.redis:
            t0 = datetime.utcnow()
            await session_manager.redis.ping()
            redis_latency_ms = round((datetime.utcnow() - t0).total_seconds() * 1000, 2)
            redis_status = "connected"
    except Exception as e:
        redis_status = f"error: {e}"

    # ── Kafka check ──────────────────────────────────────────────────────────
    # the producer object exists even with the broker down: ask whether the broker answers (cached 10 s)
    kafka_status = "connected" if await kafka_manager.broker_reachable() else "disconnected"

    # ── Postgres check ────────────────────────────────────────────────────────
    # A real SELECT 1 against a fresh session, not just "did the engine
    # object get constructed" -- a hung connection would otherwise still
    # report "connected" and mislead the dashboard.
    db_status = "disconnected"
    db_latency_ms = None
    try:
        t0 = datetime.utcnow()
        async with AsyncSessionLocal() as db:
            await db.execute(select(1))
        db_latency_ms = round((datetime.utcnow() - t0).total_seconds() * 1000, 2)
        db_status = "connected"
    except Exception as e:
        db_status = f"error: {e}"

    # NOTE: no Oracle tile here on purpose -- Oracle config is per-user now
    # with no shared connection/pool at all, so there's no single "is
    # Oracle OK" answer for an unauthenticated, user-less endpoint. See
    # /api/dashboard/status for the genuinely per-user Oracle check.

    # ── MMTP session details ─────────────────────────────────────────────────
    mmtp_details = {}
    for key, sess in mmtp_manager.sessions.items():
        sender = sess.get("sender")
        if sender:
            mmtp_details[key] = {
                "ready_to_send": sender.ready_to_send,
                "physically_connected": sender.session.is_physically_connected,
                "logically_connected": sender.session.is_logically_connected,
                "last_seq": sender.session.last_sequence_number,
                "last_synced": sender.session.last_synced_seq_nb,
                "window_available": sender.session.allowed_next_batch_size,
            }

    return {
        "status": "healthy" if db_status == "connected" and redis_status == "connected" else "degraded",
        "timestamp": datetime.utcnow().isoformat(),
        "database": db_status,
        "database_latency_ms": db_latency_ms,
        "redis": redis_status,
        "redis_latency_ms": redis_latency_ms,
        "kafka": kafka_status,
        "mmtp_sessions": len(mmtp_manager.sessions),
        "mmtp_details": mmtp_details,
        "websocket_connections": len(websocket_manager.connections),
        "environment": settings.ENVIRONMENT
    }


# === PROMETHEUS METRICS (2026-10) ============================================
# Scraped by Prometheus directly on the Docker network (backend_N:8000/metrics).
# nginx does NOT route /metrics (see nginx.conf), so it is not reachable from the LAN.
# Everything is computed at scrape time from state that already exists -> zero cost on
# the order-flow hot path. Login outcomes are the only counters incremented inline.
from prometheus_client import Counter, CONTENT_TYPE_LATEST, REGISTRY, generate_latest
from prometheus_client.core import GaugeMetricFamily

LOGIN_RESULTS = Counter("marketsim_login_total", "Login attempts by outcome", ["outcome"])


def _placement_stats() -> dict:
    """What this backend reports in its placement heartbeat (see placement.py)."""
    uids = set()
    for key in list(mmtp_manager.sessions.keys()):
        head = key.split("_", 1)[0]
        if head.isdigit():
            uids.add(int(head))
    return {
        "sessions": len(mmtp_manager.sessions),
        "uids": sorted(uids),
        "ws": sum(len(v) for v in websocket_manager.connections.values()),
        "lag_ms": _loop_lag_stats().get("p99_ms", 0.0),
        "host": _SM_INSTANCE_ID,
    }


_SEQ_SEEN: dict = {}     # (session key, role) -> last sequence number seen at the previous scrape
_SEQ_TOTAL: dict = {}    # (direction, user) -> monotonic message total

class _AppCollector:
    def collect(self):
        try:
            import placement as _pl
            from session_manager import INSTANCE_ID
            info = GaugeMetricFamily("marketsim_backend_info", "Backend identity", labels=["instance", "slot"])
            info.add_metric([str(INSTANCE_ID), str(_pl.my_slot() or 0)], 1)
            yield info

            st = _placement_stats()
            g = GaugeMetricFamily("marketsim_hub_sessions", "Live hub (MMTP) sessions owned by this backend")
            g.add_metric([], st["sessions"]); yield g
            g = GaugeMetricFamily("marketsim_ws_connections", "Open browser WebSockets on this backend")
            g.add_metric([], st["ws"]); yield g
            g = GaugeMetricFamily("marketsim_ws_users", "Users with at least one WebSocket on this backend")
            g.add_metric([], len(websocket_manager.connections)); yield g

            from prometheus_client.core import CounterMetricFamily
            c = CounterMetricFamily("marketsim_ws_dropped_messages", "order_response frames shed because a browser was too slow")
            c.add_metric([], websocket_manager.dropped_total); yield c

            try:
                c = CounterMetricFamily("marketsim_kafka_dropped", "Feed records shed because the in-memory Kafka queue was full")
                c.add_metric([], getattr(kafka_manager, "dropped_total", 0)); yield c
                import kafka_manager as _km
                c = CounterMetricFamily("marketsim_kafka_capped_dropped", "Feed records not archived because their Kafka topic is over KAFKA_MAX_TOPICS")
                c.add_metric([], _km.capped_dropped_total); yield c
            except Exception:
                logger.debug("suppressed error in %s", __name__, exc_info=True)

            lag = _loop_lag_stats()
            g = GaugeMetricFamily("marketsim_event_loop_lag_ms", "Event-loop scheduling lag", labels=["stat"])
            g.add_metric(["p99"], lag.get("p99_ms", 0.0)); g.add_metric(["max"], lag.get("max_ms", 0.0)); yield g

            # MMTP window usage: in_flight = sent but not yet acknowledged. If this sits at the
            # window size during a send, throughput is bounded by window / hub-ack-latency
            # (Little's law), NOT by this server's CPU.
            in_flight, free = [], []
            for sess in list(mmtp_manager.sessions.values()):
                sender = sess.get("sender")
                if sender and getattr(sender, "session", None):
                    in_flight.append(max(0, sender.session.last_sequence_number - sender.session.last_synced_seq_nb))
                    free.append(sender.session.allowed_next_batch_size)
            if in_flight:  # no sessions -> no sample (a 0 would read as "window exhausted")
                g = GaugeMetricFamily("marketsim_mmtp_window_in_flight_max", "Max un-acked messages across this backend's sessions")
                g.add_metric([], max(in_flight)); yield g
                g = GaugeMetricFamily("marketsim_mmtp_window_free_min", "Min remaining send window across this backend's sessions")
                g.add_metric([], min(free)); yield g

            # ---- throughput / latency per user: monotonic message counters + sync RTT ----
            from prometheus_client.core import CounterMetricFamily as _CMF
            sent_c = _CMF("marketsim_mmtp_messages", "MMTP DATA messages per direction", labels=["direction", "user"])
            rtt_g = GaugeMetricFamily("marketsim_mmtp_sync_rtt_ms", "SYNC-REQ -> SYNC-ACK round trip (hub ack latency)", labels=["user", "stat"])
            for key, sess in list(mmtp_manager.sessions.items()):
                uid = key.split("_", 1)[0]
                for role, direction in (("sender", "sent"), ("receiver", "received")):
                    obj = sess.get(role)
                    ms = getattr(obj, "session", None) if obj else None
                    if ms is None:
                        continue
                    sid = (key, role)
                    cur = int(ms.last_sequence_number)
                    prev = _SEQ_SEEN.get(sid, 0)
                    # a reconnect restarts the sequence at 0: count the new messages, never go backwards
                    _SEQ_TOTAL[(direction, uid)] = _SEQ_TOTAL.get((direction, uid), 0) + (cur - prev if cur >= prev else cur)
                    _SEQ_SEEN[sid] = cur
                    if role == "sender" and ms.sync_rtt_count:
                        pct = getattr(ms, "rtt_percentiles", None)      # hubd-owned session: percentiles come from hubd
                        samples = sorted(ms.sync_rtt_samples)
                        if pct:
                            rtt_g.add_metric([uid, "p50"], pct[0])
                            rtt_g.add_metric([uid, "p99"], pct[1])
                        elif samples:
                            rtt_g.add_metric([uid, "p50"], samples[len(samples) // 2])
                            rtt_g.add_metric([uid, "p99"], samples[min(len(samples) - 1, int(len(samples) * 0.99))])
                        rtt_g.add_metric([uid, "max"], ms.sync_rtt_max_ms)
                        rtt_g.add_metric([uid, "avg"], ms.sync_rtt_sum_ms / ms.sync_rtt_count)
            for (direction, uid), v in _SEQ_TOTAL.items():
                sent_c.add_metric([direction, uid], v)
            yield sent_c
            yield rtt_g
            cs = shared_cache.stats()
            cc = _CMF("marketsim_cache", "Shared read-through cache events", labels=["event"])
            for ev, k in (("hit_l1", "l1_hits"), ("hit_l2", "l2_hits"), ("miss", "misses"), ("stale_served", "stale_served"), ("waited_for_peer", "waited_for_peer")):
                cc.add_metric([ev], cs[k])
            yield cc
            _rc = respd_client.get_client()
            # Always emitted (0 when the Go worker is not enabled) so the Grafana
            # panel shows a flat line instead of "No data".
            rg = _CMF("marketsim_respd_client", "Calls to / fallbacks from the Go response worker", labels=["event"])
            rg.add_metric(["calls"], _rc.calls if _rc is not None else 0)
            rg.add_metric(["fallbacks"], _rc.fallbacks if _rc is not None else 0)
            yield rg
            depth = [len(q) for q in mmtp_manager._resp_queues.values()]
            g = GaugeMetricFamily("marketsim_resp_queue_depth", "Hub responses waiting for the Redis state machine", labels=["stat"])
            g.add_metric(["sum"], sum(depth)); g.add_metric(["max"], max(depth) if depth else 0); yield g

            try:
                from database import engine as _engine
                pool = _engine.pool
                g = GaugeMetricFamily("marketsim_db_pool_checked_out", "Postgres connections in use by this backend")
                g.add_metric([], pool.checkedout()); yield g
            except Exception:
                logger.debug("suppressed error in %s", __name__, exc_info=True)
        except Exception:  # a scrape must never raise
            return


REGISTRY.register(_AppCollector())


@app.get("/metrics", include_in_schema=False)
async def metrics_endpoint():
    return Response(generate_latest(REGISTRY), media_type=CONTENT_TYPE_LATEST)


@app.get("/api/admin/placement")
async def placement_overview(current_user: dict = Depends(require_admin)):
    """Admin view of backend slots: heartbeat, load, draining flag."""
    import placement as _pl
    r = _auth_mod.ctl()
    live = await _pl.live_slots(r)
    draining = sorted(int(x) for x in (await r.smembers(_pl.DRAIN_KEY) or ()))
    return {
        "enabled": _pl.my_slot() is not None,
        "draining": draining,
        "slots": {str(s): {"sessions": hb.get("sessions"), "users": len(hb.get("uids", [])),
                           "ws": hb.get("ws"), "lag_ms": hb.get("lag_ms"), "age_s": round(time.time() - hb.get("ts", 0), 1)}
                  for s, hb in sorted(live.items())},
    }

from routers import messages as _r_messages   # split out of main.py: same handlers, same place in the route order
app.include_router(_r_messages.router)
globals().update({_k: _v for _k, _v in vars(_r_messages).items() if not _k.startswith("__") and _k not in globals() and _k not in ("router", "_main", "_MainProxy")})
from routers import bulk as _r_bulk   # split out of main.py: same handlers, same place in the route order
app.include_router(_r_bulk.router)
globals().update({_k: _v for _k, _v in vars(_r_bulk).items() if not _k.startswith("__") and _k not in globals() and _k not in ("router", "_main", "_MainProxy")})
from routers.bulk import RESTORE_MAX_ORDERS, BATCH_MAX_BYTES  # noqa: F401  (tunable on main: read as _main.<name> by routers/batch.py and session.py)
from routers import batch as _r_batch   # split out of main.py: same handlers, same place in the route order
app.include_router(_r_batch.router)
globals().update({_k: _v for _k, _v in vars(_r_batch).items() if not _k.startswith("__") and _k not in globals() and _k not in ("router", "_main", "_MainProxy")})
@app.websocket("/ws/{user_id}")
async def websocket_endpoint(websocket: WebSocket, user_id: int, token: Optional[str] = Query(None), ticket: Optional[str] = Query(None)):
    # AUTH FIX (2026-09, multi-process routing work): this endpoint used
    # to accept `user_id` straight from the URL with NO verification at
    # all -- anyone who could guess/enumerate a user_id could open that
    # user's live WebSocket and receive every order response meant for
    # them. Now validated the same way HTTP requests already are (opaque
    # session token looked up in Redis via auth.py's own session store) --
    # passed as a query param rather than a header because browsers'
    # native WebSocket API cannot set custom headers on the handshake.
    # This SAME token is what nginx now hashes on (see nginx.conf) to
    # route a user's HTTP requests and this WebSocket to the same backend
    # process -- required because that process is where this user's live
    # hub TCP session and websocket_manager entry actually live. A user
    # with no valid session, or a token that doesn't actually belong to
    # the user_id in the URL, is refused before any connection is
    # accepted.
    from auth import ctl as _ctl
    redis_client = _ctl()
    import ws_ticket as _wt
    # One-time ticket (preferred, see ws_ticket.py) or, for browsers still running the previous frontend, the session
    # token itself. WS_REQUIRE_TICKET=1 turns the old form off.
    if ticket:
        session = await _wt.redeem(redis_client, ticket)
        session_json = "x" if session else None
    elif token and os.getenv("WS_REQUIRE_TICKET", "0") != "1":
        session_json = await redis_client.get(f"session:{token}") if redis_client else None
        session = None
    else:
        session_json = None
        session = None
    if not session_json:
        await websocket.close(code=1008)  # policy violation
        return
    try:
        if session is None:
            session = json.loads(session_json)
        token_user_id = int(session.get("user_id", -1))
    except (json.JSONDecodeError, TypeError, ValueError):
        await websocket.close(code=1008)
        return
    if token_user_id != user_id:
        logger.warning(f"WS auth: token for user {token_user_id} attempted to open user {user_id}'s socket -- refused")
        await websocket.close(code=1008)
        return
    # A user who still owes a forced password change may only use the
    # change-password / logout endpoints over HTTP (auth.get_current_user);
    # the live order stream must not bypass that.
    if session.get("must_change_password") or session.get("mfa_enroll"):
        await websocket.close(code=1008)
        return
    logger.info(f"🔌 WebSocket connection: user {user_id}")
    try:
        await websocket_manager.connect(user_id, websocket)
        # BUG3 FIX: Do NOT flush immediately — wait for frontend "ready_for_flush"
        # signal which is sent AFTER restore populates the DOM. Flushing before
        # the DOM is ready silently drops all buffered responses (3-retry exhausted).
        while True:
            data = await websocket.receive_text()
            try:
                msg = json.loads(data)
                if msg.get("type") == "ready_for_flush":
                    logger.info(f"📤 Frontend ready — flushing buffered responses for user {user_id}")
                    await mmtp_manager.flush_buffered_responses(user_id)
                elif msg.get("type") in ("market_subscribe", "market_unsubscribe", "market_refresh"):
                    await _market_ws_command(user_id, msg)
                else:
                    logger.debug(f"WS recv user {user_id}: {data}")
            except json.JSONDecodeError:
                logger.debug(f"WS recv user {user_id} (non-JSON): {data}")
    except WebSocketDisconnect:
        websocket_manager.disconnect(user_id, websocket)
        _market_feeds_cleanup(user_id)
    except Exception as e:
        logger.error(f"❌ WebSocket error user {user_id}: {e}")
        websocket_manager.disconnect(user_id, websocket)
        _market_feeds_cleanup(user_id)


# === FLEXIBLE DASHBOARD STATUS ===

from routers import dashboard as _r_dashboard   # split out of main.py: same handlers, same place in the route order
app.include_router(_r_dashboard.router)
globals().update({_k: _v for _k, _v in vars(_r_dashboard).items() if not _k.startswith("__") and _k not in globals() and _k not in ("router", "_main", "_MainProxy")})
from routers.dashboard import _loop_lag_sampler, _pipeline_diag_loop, _loop_lag_stats   # started / read by startup and health below
market_feeds = None   # the Market View live feeds (routers/market.py creates them on first use; mmtp_manager pokes them)
from routers import market as _r_market   # split out of main.py: same handlers, same place in the route order
app.include_router(_r_market.router)
globals().update({_k: _v for _k, _v in vars(_r_market).items() if not _k.startswith("__") and _k not in globals() and _k not in ("router", "_main", "_MainProxy")})
from routers.market import _market_ws_command, _market_feeds_cleanup   # used by the WebSocket endpoint above
from cache import shared as shared_cache

# PERF (2026-11): routes are matched in registration order and every check costs a little (this FastAPI saves and restores
# request context around each one). The routes defined in this file include the most polled ones (hubmetrics/live,
# dashboard/status, health/pipeline, send_bulk/active), so they are registered first and the routers after them.
for _router in _DEFERRED_ROUTERS:
    app.include_router(_router)

if __name__ == "__main__":
    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=False)


# Route-match cache (routecache.py): every route above is registered now. Measured ~15% of a slot's CPU went into matching.
import routecache as _routecache
_routecache.install(app)
