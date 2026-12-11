# ruff: noqa: F401, E402
"""Pipeline diagnostics, hub metrics, pipeline health and the dashboard status.

Split out of main.py without behaviour changes: the same handlers, registered at the same
position in the route order (main.py includes this router where the block used to be)."""
import sys
import os
import time
import json
import asyncio
import logging
import collections
from fastapi import APIRouter
import auth as _auth_mod
import orjson
import concurrent.futures
from datetime import datetime
from typing import Dict, Optional
from pathlib import Path
from fastapi import FastAPI, WebSocket, HTTPException, Depends, WebSocketDisconnect, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.responses import Response
import uvicorn
from sqlalchemy import select
from config import settings
from database import AsyncSessionLocal
import database
import ops_metrics
from models import HubConfig, AuditLog, PasswordHistory, AppConfig
from auth import (
    init_redis, get_current_user,
)
import audit_log
import app_config as app_config_module
from session_manager import TradingSessionManager, INSTANCE_ID as _SM_INSTANCE_ID
from sle_message_parser import (
    get_message_structure,
    parse_message,
    build_message,
    get_message_size_info,
    detect_message_type,
    FieldType
)
from oracle_refdata import (
    ensure_oracle_client,
    test_connection as oracle_test_connection,
)
import cpu_pool
from edge import ApiEdge
import respd_client
import bg
from slot_failover import SlotFailoverMiddleware
import kafka_access as _kafka_access
import grafana_access as _grafana_access
import monitoring_api as _monitoring_api
from scenarios import api as _scenarios_api
from scenarios import evidence as _scn_evidence
from dbcompare import api as _dbc_api
from infra import api as _infra_api
from infra import remote as _remote
from workspace import api as _workspace_api
from workspace import library as _ws_library, chat as _ws_chat, profile as _ws_profile, quota as _ws_quota
from routers import admin as _r_admin, kafkaview as _r_kafkaview, hubconfig as _r_hubconfig, auth as _r_auth, orders as _r_orders, oracle as _r_oracle, session as _r_session, msggen as _r_msggen, hubtools as _r_hubtools, hubdiag as _r_hubdiag
from routers import querybuilder as _r_querybuilder
from routers.oracle import _get_user_oracle_creds, _clean_oracle_error, _require_user_oracle_refdata
from routers.orders import send_order, BatchOrderRequest
from routers.session import _orphan_session_reaper
from fastapi.staticfiles import StaticFiles
from fastapi import File, UploadFile, Query
from bulk_order_service import bulk_order_service
from schemas import (  # split out of main.py
    OrderRequest,
    StructuredOrderRequest,
)
from kafka_manager import (  # split out of main.py
    kafka_manager,
)
from ws_manager import (  # split out of main.py
    websocket_manager,
)
from mmtp_manager import (  # split out of main.py
    mmtp_manager,
)
from deps import require_admin
from prometheus_client import Counter, CONTENT_TYPE_LATEST, REGISTRY, generate_latest
from prometheus_client.core import GaugeMetricFamily
import lab as _labmod
from cache import shared as shared_cache, fingerprint as _fingerprint
import market_feed as _market_feed
import market_history
import trades_history

logger = logging.getLogger("main")


router = APIRouter()


class _MainProxy:
    """Late-bound access to runtime objects owned by main.py (created at startup). Resolved at call time: no import cycle,
    and tests that monkeypatch `main.<name>` keep working."""
    def __getattr__(self, name):
        return getattr(sys.modules["main"], name)


_main = _MainProxy()

# ============================================================================
# PIPELINE DIAGNOSTICS (2026-10): answers "is it the hub/network or is it us?"
# with numbers instead of guesses. Every PIPELINE_DIAG_INTERVAL_S (default 2)
# each active hub session logs ONE line (only while something is moving):
#   send   : orders/s written, window room, kernel send-queue bytes (unsent
#            bytes the hub's TCP window is not accepting), SYNC RTT
#   recv   : responses/s accepted, kernel recv-queue bytes (data the hub sent
#            that WE have not read yet), SYNC-REQs answered + our reply latency
#   us     : response-queue depth, event-loop lag (p99/max of how late a 100 ms
#            timer fires -- anything >> 0 means the loop was blocked)
# Reading it: recv_buf/recv_q ~ 0 while resp/s is low => the HUB (or network)
# is not sending; recv_buf large => we are not reading fast enough; send_q large =>
# the hub is not accepting orders; loop_lag large => this process is stalled.
# Also served as JSON at GET /api/diag/pipeline (admin).
# ============================================================================
_LOOP_LAG = {"samples": collections.deque(maxlen=200)}


async def _loop_lag_sampler():
    while True:
        t0 = time.monotonic()
        await asyncio.sleep(0.1)
        _LOOP_LAG["samples"].append(max(0.0, (time.monotonic() - t0 - 0.1) * 1000.0))


def _loop_lag_stats() -> dict:
    s = sorted(_LOOP_LAG["samples"])
    if not s:
        return {"p99_ms": 0.0, "max_ms": 0.0}
    return {"p99_ms": round(s[int(len(s) * 0.99) - 1 if len(s) > 1 else 0], 1), "max_ms": round(s[-1], 1)}


def _sock_queue_bytes(session) -> tuple:
    """(kernel recv-queue bytes, kernel send-queue bytes) for a session's TCP socket."""
    try:
        import fcntl, termios, struct as _st
        sock = session.writer.get_extra_info("socket")
        fd = sock.fileno()
        inq = _st.unpack("i", fcntl.ioctl(fd, termios.FIONREAD, _st.pack("i", 0)))[0]
        outq = _st.unpack("i", fcntl.ioctl(fd, termios.TIOCOUTQ, _st.pack("i", 0)))[0]
        return inq, outq
    except Exception:
        return -1, -1


def pipeline_snapshot(prev: dict = None) -> list:
    out = []
    now = time.monotonic()
    for key, sess in list(mmtp_manager.sessions.items()):
        snd = sess.get("sender"); rcv = sess.get("receiver")
        if not snd or not rcv:
            continue
        ss, rs = snd.session, rcv.session
        s_inq, s_outq = _sock_queue_bytes(ss)
        r_inq, r_outq = _sock_queue_bytes(rs)
        row = {
            "session": key,
            "sent_total": ss.last_sequence_number,
            "recv_total": rs.last_sequence_number,
            "window_size": ss.session_config.window_size,
            "window_room": ss.allowed_next_batch_size,
            "send_q_bytes": s_outq,
            "recv_q_bytes": r_inq,
            # asyncio drains the kernel queue eagerly into its own StreamReader buffer,
            # so recv_q only grows once that buffer is full (~128 KB behind). This is
            # the earlier, more sensitive "we are not keeping up" signal.
            "recv_buf_bytes": (len(getattr(rs.reader, "_buffer", b"")) + len(getattr(rs, "_input_buffer", b""))) if rs.reader else 0,
            "sync_rtt_last_ms": round(ss.sync_rtt_last_ms, 1),
            "sync_rtt_avg_ms": round(ss.sync_rtt_sum_ms / ss.sync_rtt_count, 1) if ss.sync_rtt_count else 0.0,
            "sync_rtt_max_ms": round(ss.sync_rtt_max_ms, 1),
            "sync_req_answered": rs.sync_req_received,
            "sync_reply_max_ms": round(rs.sync_reply_max_ms, 2),
            "resp_queue_depth": len(mmtp_manager._resp_queues.get(key, ())),
            "ws_buffer_depth": len(websocket_manager._buffers.get(key.split("_", 1)[0], ())),
            "t": now,
        }
        if prev and key in prev:
            p = prev[key]; dt = max(1e-6, now - p["t"])
            row["send_per_s"] = round((row["sent_total"] - p["sent_total"]) / dt)
            row["recv_per_s"] = round((row["recv_total"] - p["recv_total"]) / dt)
        out.append(row)
    return out


async def _pipeline_diag_loop():
    interval = float(os.getenv("PIPELINE_DIAG_INTERVAL_S", "2"))
    prev: dict = {}
    while True:
        await asyncio.sleep(interval)
        try:
            rows = pipeline_snapshot(prev)
            lag = _loop_lag_stats()
            for r in rows:
                moving = r.get("send_per_s", 0) or r.get("recv_per_s", 0) or r["resp_queue_depth"] or r["recv_buf_bytes"] > 0 or r["recv_q_bytes"] > 0 or r["send_q_bytes"] > 0
                if moving:
                    logger.info(
                        f"[pipeline {r['session']}] send={r.get('send_per_s', 0)}/s room={r['window_room']}/{r['window_size']} "
                        f"send_q={r['send_q_bytes']}B sync_rtt={r['sync_rtt_last_ms']}/{r['sync_rtt_avg_ms']}/{r['sync_rtt_max_ms']}ms(last/avg/max) | "
                        f"recv={r.get('recv_per_s', 0)}/s recv_buf={r['recv_buf_bytes']}B recv_q={r['recv_q_bytes']}B sync_answered={r['sync_req_answered']} "
                        f"reply_max={r['sync_reply_max_ms']}ms | resp_queue={r['resp_queue_depth']} ws_buf={r['ws_buffer_depth']} "
                        f"loop_lag_p99={lag['p99_ms']}ms max={lag['max_ms']}ms")
            prev = {r["session"]: r for r in rows}
        except Exception as e:
            logger.debug(f"pipeline diag error: {e}")


@router.get("/api/diag/pipeline")
async def diag_pipeline(current_user: dict = Depends(require_admin)):
    rows = pipeline_snapshot()
    for r in rows:
        r.pop("t", None)
    return {"instance": __import__("session_manager").INSTANCE_ID, "loop_lag": _loop_lag_stats(), "sessions": rows}


# ============================================================================
# Hub Lab: runs, latency percentiles, assertions (see lab.py) and a
# user-scoped pipeline health summary.
# ============================================================================


def _user_session_pair(user_id: int):
    prefix = f"{user_id}_"
    for key, sess in mmtp_manager.sessions.items():
        if key.startswith(prefix):
            return key, key[len(prefix):], sess
    return None, None, None


def _sync_samples(user_id: int, since_count: int) -> list:
    _, _, sess = _user_session_pair(user_id)
    if not sess or not sess.get("sender"):
        return []
    ss = sess["sender"].session
    n = max(0, ss.sync_rtt_count - since_count)
    return list(ss.sync_rtt_samples)[-n:] if n else []


def _sync_count(user_id: int) -> int:
    _, _, sess = _user_session_pair(user_id)
    return sess["sender"].session.sync_rtt_count if sess and sess.get("sender") else 0


@router.get("/api/hubmetrics/live")
async def hubmetrics_live(since: int = 0, current_user: dict = Depends(get_current_user)):
    """Live hub round-trip metrics of the caller's session (latency percentiles, throughput webapp<->hub, per-second
    series).  Same measurement Hub Lab used (wire write -> socket read); now shown in Monitoring and recorded by
    Design Scenarios captures/runs."""
    uid = current_user["user_id"]
    acc = _labmod.accumulator(uid)
    _, hub, _s = _user_session_pair(uid)
    snap = acc.snapshot(_sync_samples(uid, acc.sync_base))
    return {"enabled": _labmod.ENABLED, "hub": hub, "now": int(time.time()), "metrics": snap, "series": acc.series(since) if _labmod.ENABLED else []}


@router.post("/api/hubmetrics/reset")
async def hubmetrics_reset(current_user: dict = Depends(get_current_user)):
    uid = current_user["user_id"]
    acc = _labmod.accumulator(uid)
    acc.reset()
    acc.sync_base = _sync_count(uid)
    return {"ok": True}


_START_MONO = time.monotonic()


@router.get("/api/health/pipeline")
async def health_pipeline(current_user: dict = Depends(get_current_user)):
    """Compact, non-sensitive pipeline health for the CURRENT user's session
    (the full /api/diag/pipeline stays admin-only)."""
    uid = current_user["user_id"]
    key, hub, sess = _user_session_pair(uid)
    t0 = time.monotonic()
    try:
        await _main.session_manager.redis.ping()
        redis_ms = round((time.monotonic() - t0) * 1000.0, 2)
    except Exception:
        redis_ms = None
    lag = _loop_lag_stats()
    row = None
    if key:
        try:
            rows = [r for r in pipeline_snapshot() if r["session"] == key]
            row = rows[0] if rows else None
        except Exception:
            # a diagnostics hiccup must never turn into "Backend unreachable" in every user's status bar
            logger.exception("pipeline_snapshot failed")
            row = {"resp_queue_depth": 0, "ws_buffer_depth": 0, "window_room": 0, "window_size": 0,
                   "recv_buf_bytes": 0, "send_q_bytes": 0, "sync_rtt_last_ms": 0.0}
    kafka_ok = await kafka_manager.broker_reachable()
    status_ = "ok"
    if redis_ms is None:
        status_ = "down"
    elif lag["p99_ms"] > 250 or (row and row["resp_queue_depth"] > 5000) or redis_ms > 100:
        status_ = "degraded"
    return {
        "status": status_, "backend_id": __import__("session_manager").INSTANCE_ID,
        "hub": hub, "hub_connected": bool(row),
        "response_queue_depth": row["resp_queue_depth"] if row else 0,
        "ws_send_queue": row["ws_buffer_depth"] if row else 0,
        "kafka": {"connected": kafka_ok},
        "redis_ms": redis_ms, "loop_lag_ms": lag["p99_ms"],
        "mmtp": ({"window_room": row["window_room"], "window_size": row["window_size"],
                  "recv_buf_bytes": row["recv_buf_bytes"], "send_q_bytes": row["send_q_bytes"],
                  "sync_rtt_ms": row["sync_rtt_last_ms"]} if row else None),
        "uptime_s": int(time.monotonic() - _START_MONO),
    }

async def _infra_status() -> dict:
    redis_status, redis_ms = "disconnected", None
    try:
        if _main.session_manager and _main.session_manager.redis:
            t0 = time.monotonic()
            await asyncio.wait_for(_main.session_manager.redis.ping(), timeout=2)
            redis_ms = round((time.monotonic() - t0) * 1000, 2)
            redis_status = "connected"
    except Exception:
        redis_status = "error"

    db_status, db_ms = "disconnected", None
    try:
        t0 = time.monotonic()
        async with AsyncSessionLocal() as db:
            await asyncio.wait_for(db.execute(select(1)), timeout=3)
        db_ms = round((time.monotonic() - t0) * 1000, 2)
        db_status = "connected"
    except Exception:
        db_status = "error"

    return {
        "database": db_status, "database_latency_ms": db_ms,
        "redis": redis_status, "redis_latency_ms": redis_ms,
        "kafka": "connected" if await kafka_manager.broker_reachable() else "disconnected",
    }

# PERF (2026-11): the infra checks are the same for every user, but each Dashboard poll (every user, every few
# seconds) ran them again and took a Postgres connection. One result is shared for _INFRA_TTL_S; concurrent polls
# wait for the check in flight.
_INFRA_TTL_S = 2.0
_INFRA_CACHE: dict = {"t": 0.0, "v": None, "task": None}


async def _infra_status_shared() -> dict:
    c = _INFRA_CACHE
    if c["v"] is not None and time.monotonic() - c["t"] < _INFRA_TTL_S:
        return c["v"]
    if c["task"] is None or c["task"].done():
        c["task"] = asyncio.ensure_future(_infra_status())
    v = await asyncio.shield(c["task"])
    c["v"], c["t"] = v, time.monotonic()
    return v


_ORACLE_STATUS: dict = {}          # user_id -> (monotonic ts, status, latency_ms)
_ORACLE_STATUS_TTL_S = 15.0
_ORACLE_INFLIGHT: dict = {}        # user_id -> asyncio.Task (one probe per user at a time)


async def _oracle_status(user_id: int):
    """(status, latency_ms) of the user's Oracle config, cached for a few seconds, one probe in flight per user."""
    hit = _ORACLE_STATUS.get(user_id)
    if hit and time.monotonic() - hit[0] < _ORACLE_STATUS_TTL_S:
        return hit[1], hit[2]
    running = _ORACLE_INFLIGHT.get(user_id)
    if running and not running.done():
        return await asyncio.shield(running)

    async def _probe():
        probe_status, ms = "not_configured", None
        creds = await _get_user_oracle_creds(user_id)
        if creds:
            t0 = datetime.utcnow()
            try:
                result = await oracle_test_connection(creds)
                ms = round((datetime.utcnow() - t0).total_seconds() * 1000, 2)
                probe_status = "connected" if result.get("status") == "ok" else "error"
            except Exception:
                probe_status = "error"
        _ORACLE_STATUS[user_id] = (time.monotonic(), probe_status, ms)
        return probe_status, ms

    task = asyncio.ensure_future(_probe())
    _ORACLE_INFLIGHT[user_id] = task
    return await asyncio.shield(task)


@router.get("/api/dashboard/status")
async def dashboard_status(current_user: dict = Depends(get_current_user)):
    """
    Status for the user's CURRENT active hub session, not a static global
    snapshot. Oracle is checked against THIS user's own ACTIVE DB config
    with a fresh one-off connection (oracle_test_connection) -- since
    oracle_refdata.py has no shared pool at all any more, this is
    genuinely, simply per-user with no concurrency caveat to flag.
    """
    user_id = current_user["user_id"]

    active_hub_name = None
    active_key = None
    for key in mmtp_manager.sessions.keys():
        if key.startswith(f"{user_id}_"):
            active_key = key
            active_hub_name = key[len(f"{user_id}_"):]
            break

    sender_status = "not_connected"
    receiver_status = "not_connected"
    if active_key:
        sess = mmtp_manager.sessions.get(active_key, {})
        sender = sess.get("sender")
        receiver = sess.get("receiver")
        if sender:
            sender_status = "connected" if (
                sender.session.is_physically_connected and sender.session.is_logically_connected
            ) else "connecting"
        if receiver:
            receiver_status = "connected" if (
                receiver.session.is_physically_connected and receiver.session.is_logically_connected
            ) else "connecting"

    # Oracle can take many seconds to answer the very first time (cold connect). It used to be awaited inline,
    # so the whole dashboard answered late and showed everything "down" for up to a minute after login.
    # Now: infra checks and the Oracle check run concurrently, Oracle gets a short budget, and a slow answer
    # is reported as "checking" while the result lands in a per-user cache for the next poll.
    oracle_task = asyncio.ensure_future(_oracle_status(user_id))
    health_data = dict(await _infra_status_shared())
    try:
        oracle_status, oracle_latency_ms = await asyncio.wait_for(asyncio.shield(oracle_task), timeout=2.5)
    except asyncio.TimeoutError:
        oracle_status, oracle_latency_ms = "checking", None

    # Ports shown under the sender/receiver planets come from the hub CONFIG (the live session's own hub, otherwise the
    # user's active config), so they are visible even before anything is connected.
    sender_port = receiver_port = None
    try:
        async with AsyncSessionLocal() as _db:
            _q = select(HubConfig).where(HubConfig.user_id == user_id)
            _q = _q.where(HubConfig.hub_name == active_hub_name) if active_hub_name else _q.where(HubConfig.is_active.is_(True))
            _hc = (await _db.execute(_q.limit(1))).scalars().first()
            if _hc is not None:
                sender_port, receiver_port = _hc.sender_port, _hc.receiver_port
    except Exception:
        logger.debug("dashboard: hub ports lookup failed", exc_info=True)

    return {
        "active_hub_name": active_hub_name or "None",
        "has_active_session": active_key is not None,
        "sender_port": sender_port,
        "receiver_port": receiver_port,
        "sender": sender_status,
        "receiver": receiver_status,
        "oracle_refdata": oracle_status,
        "oracle_latency_ms": oracle_latency_ms,
        "database": health_data["database"],
        "database_latency_ms": health_data["database_latency_ms"],
        "redis": health_data["redis"],
        "redis_latency_ms": health_data["redis_latency_ms"],
        "kafka": health_data["kafka"],
        "websocket_connected": str(user_id) in websocket_manager.connections,
    }


# === MARKET VIEW ===
# Buy/sell/trade counts + order book, using each user's own active DB
# config (same per-request-credential pattern as every refdata endpoint
# above). Cached in Redis a few seconds (MARKET_VIEW_POLL_SECONDS) since
# "a few seconds delay is fine" per your requirement.
