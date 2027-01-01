"""Backend entry point: the FastAPI app, its middleware, startup / shutdown, health, metrics and the per-user WebSocket.

Features are self-contained packages, each wired here in one place:
  routers/auth.py, routers/admin.py   sign-in (password, captcha, MFA, remembered devices), users, tab access, System Configuration, Logs
  routers/home.py                     the Home tab summary
  workspace/                          Team Workspace: chat, files and libraries, profiles, storage quotas
  monitoring_api.py, grafana_access   the Monitoring tab's live snapshot and the Grafana single sign-on
A feature whose tables cannot be prepared at startup is retried in the background; it never stops the backend.
"""
import asyncio
import collections
import concurrent.futures
import json
import logging
import os
import time
from datetime import datetime
from pathlib import Path
from typing import Optional

import uvicorn
from fastapi import Depends, FastAPI, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from sqlalchemy import select

import app_config as app_config_module
import audit_log
import auth as _auth_mod
import bg
import database
import ops_metrics  # noqa: F401  (registers the certificate-expiry and backup-age gauges)
from auth import init_redis
from cache import shared as shared_cache
from config import settings
from database import AsyncSessionLocal
from deps import require_admin
from models import AppConfig, AuditLog, PasswordHistory
from ws_manager import websocket_manager

logging.basicConfig(
    level=getattr(logging, os.environ.get("LOG_LEVEL", "INFO").upper(), logging.INFO),
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    force=True,   # an earlier-imported library may already have installed a root handler that would hide every app log line
)
logger = logging.getLogger(__name__)

INSTANCE_ID = os.environ.get("HOSTNAME") or __import__("socket").gethostname()

# Used ONLY to keep login()'s response time the same when the user name does not exist (a bcrypt verify of the same cost
# always runs). Not a credential for anything.
_DUMMY_PASSWORD_HASH = "$2b$12$1Cc3Red6h4pyjtBK4wXaEuFC9baXSlWWosDh3zUylt9vhXogSxrN6"

# The interactive API docs list every endpoint: off in production unless ENABLE_API_DOCS=1.
_DOCS_ENABLED = (not settings.is_production) or os.getenv("ENABLE_API_DOCS", "0") == "1"
try:
    from fastapi.responses import ORJSONResponse as _DefaultResponse
except Exception:  # pragma: no cover
    from fastapi.responses import JSONResponse as _DefaultResponse
app = FastAPI(
    default_response_class=_DefaultResponse,
    title=os.getenv("APP_TITLE", "App Base"),
    docs_url="/docs" if _DOCS_ENABLED else None,
    redoc_url="/redoc" if _DOCS_ENABLED else None,
    openapi_url="/openapi.json" if _DOCS_ENABLED else None,
)


# A restarting Postgres / Redis is TRANSIENT: answer 503 + Retry-After with a plain message instead of a 500 with a traceback.
def _transient_types() -> tuple:
    out: list = [ConnectionRefusedError, ConnectionResetError, ConnectionAbortedError]
    try:
        from sqlalchemy.exc import InterfaceError, OperationalError
        out += [OperationalError, InterfaceError]
    except Exception:  # pragma: no cover
        pass
    try:
        from redis.exceptions import BusyLoadingError as _RB, ConnectionError as _RC, TimeoutError as _RT
        out += [_RC, _RT, _RB]
    except Exception:  # pragma: no cover
        pass
    return tuple(out)


async def _transient_handler(request: Request, exc: Exception):
    logging.getLogger("app.transient").warning("%s %s: %s unavailable (%s)", request.method, request.url.path, type(exc).__name__, str(exc)[:120])
    return JSONResponse(status_code=503, headers={"Retry-After": "5"},
                        content={"detail": "A required service (database or cache) is restarting or unreachable. Please retry in a few seconds.", "retryable": True})


for _t in _transient_types():
    app.add_exception_handler(_t, _transient_handler)

# Bad input that reaches the database (an id out of range, a NUL byte) is the caller's mistake: 422, not a 500.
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

# CORS: the SPA and the API share one origin behind nginx, so production sends no CORS header at all. Dev only.
if not settings.is_production:
    app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_credentials=False, allow_methods=["*"], allow_headers=["*"])

from edge import ApiEdge  # noqa: E402
# Tabs an administrator turned off for a person are refused by the server too, not only hidden in the app (tab_access.py).
# Added before ApiEdge, so it runs inside it: a refused request still gets its correlation id and no-store headers.
from tab_access import TabGuard  # noqa: E402
app.add_middleware(TabGuard)
app.add_middleware(ApiEdge, ip_of=_auth_mod.request_ip)       # no-store headers and the change audit for every /api response
from slot_failover import SlotFailoverMiddleware  # noqa: E402
app.add_middleware(SlotFailoverMiddleware)                     # self-heal when a backend slot dies (see slot_failover.py)

# ── routers ──────────────────────────────────────────────────────────────────────────────────────────────────────────
import grafana_access as _grafana_access  # noqa: E402
import monitoring_api as _monitoring_api  # noqa: E402
from routers import admin as _r_admin, auth as _r_auth, home as _r_home  # noqa: E402
from workspace import api as _workspace_api, chat as _ws_chat, library as _ws_library, profile as _ws_profile, quota as _ws_quota  # noqa: E402

app.include_router(_monitoring_api.router)      # polled by every open Monitoring tab: matched first
for _router in (_r_auth.router, _r_admin.router, _r_home.router, _grafana_access.router, _workspace_api.router, _ws_library.router, _ws_profile.router, _ws_quota.router, _ws_chat.router):
    app.include_router(_router)

os.makedirs("static", exist_ok=True)   # a fresh clone has no static folder; tests and local runs must still start
class _AppStatic(StaticFiles):
    """The built front end. The page (index.html) is revalidated on every load, and the content-hashed code files are kept for a
    year: a page kept from before an update would ask for code files that no longer exist. nginx sets the same headers."""
    async def get_response(self, path, scope):
        resp = await super().get_response(path, scope)
        if path == "index.html":
            resp.headers["Cache-Control"] = "no-cache"
        elif path.startswith("assets/") and resp.status_code == 200:
            resp.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return resp


app.mount("/static", _AppStatic(directory="static", html=False), name="static")

# ── event-loop lag (Monitoring, health) ─────────────────────────────────────────────────────────────────────────────
_LOOP_LAG = {"samples": collections.deque(maxlen=600)}


async def _loop_lag_sampler():
    while True:
        t0 = time.monotonic()
        await asyncio.sleep(0.1)
        _LOOP_LAG["samples"].append(max(0.0, (time.monotonic() - t0 - 0.1) * 1000.0))


_STARTED = time.monotonic()


def _loop_lag_stats() -> dict:
    s = sorted(_LOOP_LAG["samples"])
    if not s:
        return {"p99_ms": 0.0, "max_ms": 0.0}
    return {"p99_ms": round(s[int(len(s) * 0.99) - 1 if len(s) > 1 else 0], 1), "max_ms": round(s[-1], 1)}


def _placement_stats() -> dict:
    """What this backend reports in its placement heartbeat (see placement.py)."""
    return {"sessions": 0, "uids": sorted(websocket_manager.connections.keys()),
            "ws": sum(len(v) for v in websocket_manager.connections.values()),
            "lag_ms": _loop_lag_stats().get("p99_ms", 0.0), "host": INSTANCE_ID}


# ── startup / shutdown ──────────────────────────────────────────────────────────────────────────────────────────────
@app.on_event("startup")
async def startup():
    logger.info("Starting backend %s ...", INSTANCE_ID)
    # pg_stat_statements: the library is preloaded by the postgres container; the extension just has to exist. Best effort.
    try:
        from sqlalchemy import text as _t
        async with database.engine.begin() as _c:
            await _c.execute(_t("CREATE EXTENSION IF NOT EXISTS pg_stat_statements"))
    except Exception as _e:
        logger.info("pg_stat_statements not enabled (%s)", str(_e).splitlines()[0][:120])

    # Bring an existing database up to this release's schema (forward-only, locked, idempotent) before anything reads it.
    from auto_migrate import run_pending as _auto_migrate
    await _auto_migrate()

    # A deliberate size for the default thread pool (bcrypt, SSH, file work), not the host's core count.
    asyncio.get_event_loop().set_default_executor(concurrent.futures.ThreadPoolExecutor(max_workers=20, thread_name_prefix="default-pool"))
    await init_redis()

    # Long-lived asyncio service: freeze what is alive now and make gen-0 collections much rarer. GC_TUNE=0 turns it off.
    if os.getenv("GC_TUNE", "1") != "0":
        try:
            import gc
            gc.collect(); gc.freeze()
            _th = tuple(int(x) for x in os.getenv("GC_THRESHOLDS", "50000,20,20").split(","))
            gc.set_threshold(*_th)
        except Exception as _e:
            logger.warning("GC tuning skipped: %s", _e)
    bg.supervised('loop_lag_sampler', _loop_lag_sampler)

    shared_cache.redis = _auth_mod.ctl()
    # every backend applies System Configuration changes made on ANY backend within ~1 s (see app_config.watch)
    app_config_module.attach_redis(_auth_mod.ctl())
    globals()["_config_watch_task"] = asyncio.get_running_loop().create_task(app_config_module.watch())

    from database import engine as _engine
    # Team Workspace (workspace/): tables idempotent; a failure only disables the tab.
    from workspace import wiring as _ws_wiring
    await _ws_wiring.setup(engine=_engine, push_local=websocket_manager.send_to_user, redis_fn=lambda: _auth_mod.ctl())
    bg.supervised('ws_chat_subscriber', _ws_chat.subscriber)

    # Make a missing core table loud and actionable instead of a confusing 500 at the first sign-in.
    try:
        async with AsyncSessionLocal() as db:
            await db.execute(select(AuditLog).limit(1))
            await db.execute(select(AppConfig).limit(1))
            await db.execute(select(PasswordHistory).limit(1))
    except Exception as e:
        logger.error("Core tables (audit_log / app_config / password_history) are missing or unreadable: %s", e)

    bg.supervised('audit_cleanup', _periodic_audit_log_cleanup)
    bg.supervised('audit_spool', _audit_spool_replayer)

    # Placement heartbeat: publish this backend's load so sign-in can place new users on the least-loaded live backend.
    import placement as _placement
    _slot = _placement.my_slot()
    if _slot and _auth_mod.ctl():
        app.state.placement_task = asyncio.create_task(_placement.heartbeat_loop(_auth_mod.ctl(), _slot, _placement_stats))
    logger.info("Backend started")


async def _audit_spool_replayer():
    """Moves audit events that were spooled while PostgreSQL did not answer into the database (audit_log.replay_spool)."""
    while True:
        try:
            n = await audit_log.replay_spool()
            if n:
                logger.info("audit spool: %d event(s) moved into the database", n)
        except Exception as e:  # noqa: BLE001 - tried again on the next round
            logger.warning("audit spool replay failed: %s", e)
        AUDIT_SPOOL_PENDING.set(max(0, audit_log.spool_pending()))
        for where, key in (("db", "db_writes"), ("spool", "spooled"), ("replayed", "replayed"), ("lost", "lost")):
            AUDIT_EVENTS.labels(where).set(audit_log.health[key])
        await asyncio.sleep(10)


async def _periodic_audit_log_cleanup():
    """Retention sweep for audit_log, once a day."""
    while True:
        await asyncio.sleep(24 * 60 * 60)
        try:
            retention_days = int(await app_config_module.get_config("AUDIT_LOG_RETENTION_DAYS"))
            removed = await audit_log.cleanup_old_audit_logs(retention_days)
            if removed:
                logger.info("audit log retention: removed %d rows older than %d days", removed, retention_days)
        except Exception as e:
            logger.error("Audit log cleanup failed: %s", e)


@app.on_event("shutdown")
async def shutdown():
    logger.info("Shutting down...")
    try:   # leave the placement pool first so no new sign-in is routed to a backend that is stopping
        import placement as _placement
        _t = getattr(app.state, "placement_task", None)
        if _t:
            _t.cancel()
        if _placement.my_slot() and _auth_mod.ctl():
            await _auth_mod.ctl().delete(_placement.hb_key(_placement.my_slot()))
    except Exception:
        logger.debug("suppressed error in %s", __name__, exc_info=True)


# ── root, health ────────────────────────────────────────────────────────────────────────────────────────────────────
@app.get("/", response_class=HTMLResponse)
async def read_root():
    for p in (Path(__file__).parent / "static" / "index.html", Path("/app/static/index.html")):
        if p.exists():
            return HTMLResponse(content=p.read_text(encoding="utf-8"), headers={"Cache-Control": "no-cache"})   # see _AppStatic
    return HTMLResponse(content="<h1>Backend Running</h1>")


_HEALTH_CACHE: list = [0.0, None]


async def _redis_ok() -> bool:
    try:
        r = _auth_mod.ctl()
        if r is None:
            return False
        await asyncio.wait_for(r.ping(), timeout=2)
        return True
    except Exception:
        return False


@app.get("/health", include_in_schema=False)
async def health():
    """PUBLIC liveness/readiness probe (Docker HEALTHCHECK, nginx): only ok / degraded. Details: GET /api/admin/health."""
    _now = time.monotonic()
    if _now - _HEALTH_CACHE[0] < 1.0 and _HEALTH_CACHE[1] is not None:
        return _HEALTH_CACHE[1]
    redis_ok = await _redis_ok()
    db_ok = False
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
    redis_status, redis_latency_ms = "disconnected", None
    try:
        t0 = time.monotonic()
        if await _redis_ok():
            redis_latency_ms = round((time.monotonic() - t0) * 1000, 2)
            redis_status = "connected"
    except Exception as e:
        redis_status = f"error: {e}"
    db_status, db_latency_ms = "disconnected", None
    try:
        t0 = time.monotonic()
        async with AsyncSessionLocal() as db:
            await db.execute(select(1))
        db_latency_ms = round((time.monotonic() - t0) * 1000, 2)
        db_status = "connected"
    except Exception as e:
        db_status = f"error: {e}"
    return {
        "status": "healthy" if db_status == "connected" and redis_status == "connected" else "degraded",
        "timestamp": datetime.utcnow().isoformat(),
        "database": db_status, "database_latency_ms": db_latency_ms,
        "redis": redis_status, "redis_latency_ms": redis_latency_ms,
        "websocket_connections": len(websocket_manager.connections),
        "loop_lag": _loop_lag_stats(), "instance": INSTANCE_ID,
        "environment": settings.ENVIRONMENT,
        "uptime_s": round(time.monotonic() - _STARTED),
        "ws_send_queue": sum(len(b) for b in websocket_manager._buffers.values()),
    }


# ── Prometheus metrics: scraped on the Docker network (backend_N:8000/metrics); nginx does not route /metrics ────────
from prometheus_client import CONTENT_TYPE_LATEST, REGISTRY, Counter, Gauge, generate_latest  # noqa: E402
from prometheus_client.core import CounterMetricFamily, GaugeMetricFamily  # noqa: E402

LOGIN_RESULTS = Counter("appbase_login_total", "Login attempts by outcome", ["outcome"])
AUDIT_SPOOL_PENDING = Gauge("appbase_audit_spool_pending", "Audit events waiting in the spool because PostgreSQL did not answer")
AUDIT_EVENTS = Gauge("appbase_audit_events", "Audit events written by this backend since it started, by where they went "
                     "(db, spool, replayed from the spool, lost)", ["where"])


class _AppCollector:
    def collect(self):
        try:
            import placement as _pl
            info = GaugeMetricFamily("appbase_backend_info", "Backend identity", labels=["instance", "slot"])
            info.add_metric([str(INSTANCE_ID), str(_pl.my_slot() or 0)], 1); yield info
            g = GaugeMetricFamily("appbase_ws_connections", "Open browser WebSockets on this backend")
            g.add_metric([], sum(len(v) for v in websocket_manager.connections.values())); yield g
            g = GaugeMetricFamily("appbase_ws_users", "Users with at least one WebSocket on this backend")
            g.add_metric([], len(websocket_manager.connections)); yield g
            c = CounterMetricFamily("appbase_ws_dropped_messages", "WebSocket frames shed because a browser was too slow")
            c.add_metric([], websocket_manager.dropped_total); yield c
            lag = _loop_lag_stats()
            g = GaugeMetricFamily("appbase_event_loop_lag_ms", "Event-loop scheduling lag", labels=["stat"])
            g.add_metric(["p99"], lag.get("p99_ms", 0.0)); g.add_metric(["max"], lag.get("max_ms", 0.0)); yield g
            cs = shared_cache.stats()
            cc = CounterMetricFamily("appbase_cache", "Shared read-through cache events", labels=["event"])
            for ev, k in (("hit_l1", "l1_hits"), ("hit_l2", "l2_hits"), ("miss", "misses"), ("stale_served", "stale_served"), ("waited_for_peer", "waited_for_peer")):
                cc.add_metric([ev], cs[k])
            yield cc
            try:
                g = GaugeMetricFamily("appbase_db_pool_checked_out", "Postgres connections in use by this backend")
                g.add_metric([], database.engine.pool.checkedout()); yield g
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
        "enabled": _pl.my_slot() is not None, "draining": draining,
        "slots": {str(s): {"users": len(hb.get("uids", [])), "ws": hb.get("ws"), "lag_ms": hb.get("lag_ms"),
                           "age_s": round(time.time() - hb.get("ts", 0), 1)} for s, hb in sorted(live.items())},
    }


# ── the per-user WebSocket: live notices (chat, tab and role changes, admin events) ──────────────────────────────────
@app.websocket("/ws/{user_id}")
async def websocket_endpoint(websocket: WebSocket, user_id: int, token: Optional[str] = Query(None), ticket: Optional[str] = Query(None)):
    # Browsers cannot set headers on a WebSocket handshake: a one-time ticket (ws_ticket.py) or, unless WS_REQUIRE_TICKET=1,
    # the session token in the query. The user in the URL must be the user of that session.
    import ws_ticket as _wt
    redis_client = _auth_mod.ctl()
    session = None
    session_json = None
    if ticket:
        session = await _wt.redeem(redis_client, ticket)
        session_json = "x" if session else None
    elif token and os.getenv("WS_REQUIRE_TICKET", "0") != "1":
        session_json = await redis_client.get(f"session:{token}") if redis_client else None
    if not session_json:
        await websocket.close(code=1008)
        return
    try:
        if session is None:
            session = json.loads(session_json)
        token_user_id = int(session.get("user_id", -1))
    except (json.JSONDecodeError, TypeError, ValueError):
        await websocket.close(code=1008)
        return
    if token_user_id != user_id or session.get("must_change_password") or session.get("mfa_enroll"):
        await websocket.close(code=1008)
        return
    try:
        await websocket_manager.connect(user_id, websocket)
        while True:
            data = await websocket.receive_text()
            logger.debug("WS recv user %s: %s", user_id, data[:200])
    except WebSocketDisconnect:
        websocket_manager.disconnect(user_id, websocket)
    except Exception as e:
        logger.error("WebSocket error user %s: %s", user_id, e)
        websocket_manager.disconnect(user_id, websocket)


if __name__ == "__main__":
    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=False)

# Route-match cache (routecache.py): every route is registered now.
import routecache as _routecache  # noqa: E402
_routecache.install(app)
