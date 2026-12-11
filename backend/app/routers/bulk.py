# ruff: noqa: F401, E402
"""Bulk send, order history, statistics and order-file upload.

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
# BULK SEND (item 16, 2026-08 throughput investigation) -- additive, new
# code path. The existing /api/orders/send_batch endpoint directly above
# this is completely untouched and still fully available; nothing here
# changes its behavior or removes it.
#
# One HTTP request hands off the ENTIRE order list; a background task
# (bulk_send_service.py) then drives sending continuously, paced only by
# MMTP window room -- the same shape as a raw C++ sender's own loop,
# instead of one HTTP round-trip per chunk. Progress arrives over the
# EXISTING WebSocket connection (bulk_send_progress / bulk_send_complete
# message types) rather than the browser polling.
# ============================================================================

@router.post("/api/orders/send_bulk")
async def send_bulk_orders(batch: BatchOrderRequest, current_user: dict = Depends(get_current_user)):
    import bulk_send_service
    user_id = current_user["user_id"]
    hub_name = batch.hub_name

    result = await bulk_send_service.start_bulk_send(user_id, hub_name, batch.messages)

    if "error" in result:
        if result["error"] == "already_running":
            raise HTTPException(status_code=409, detail={
                "message": "A bulk send is already running for this session.",
                "job_id": result["job_id"],
            })
        if result["error"] == "no_active_session":
            raise HTTPException(status_code=400, detail="No active hub session for this user/hub.")
        if result["error"] == "empty":
            raise HTTPException(status_code=400, detail="No messages provided.")
        if result["error"] == "redis_full":
            raise HTTPException(status_code=507, detail=result.get("detail") or "Redis is full.")
        raise HTTPException(status_code=500, detail="Failed to start bulk send.")

    return JSONResponse(status_code=202, content=result)


BULK_BATCH_MAX = int(os.getenv("BULK_BATCH_MAX", "250000"))


@router.post("/api/orders/send_bulk_batch")
async def send_bulk_from_batch(data: dict, current_user: dict = Depends(get_current_user)):
    """Send-by-reference: {hub_name, start, count}. The server reads the lines
    from the stored batch file, so the browser never serialises (or uploads)
    millions of messages again just to press Send."""
    import bulk_send_service
    user_id = current_user["user_id"]
    hub_name = data.get("hub_name")
    if not hub_name:
        raise HTTPException(status_code=400, detail="hub_name required")
    start = max(int(data.get("start") or 0), 0)
    count = int(data.get("count") or 0)
    meta = await _main.session_manager.get_batch_meta(user_id, hub_name)
    if not meta:
        raise HTTPException(status_code=404, detail="No batch file stored for this hub.")
    total = int(meta.get("total_orders", 0))
    if count <= 0 or start + count > total:
        count = max(total - start, 0)
    prefix = max(int(data.get("prefix") or 0), 0)
    # One job holds its messages, ids and order metadata in this process: cap it (the browser sends big files as consecutive segments).
    count = min(count, BULK_BATCH_MAX)
    raw = await _main.session_manager.get_batch_slice(user_id, hub_name, start, count)
    # Same rule the browser applies: drop the admin prefix, skip too-short lines.
    messages = [l[prefix:] for l in raw if len(l) >= prefix] if prefix else raw
    result = await bulk_send_service.start_bulk_send(user_id, hub_name, messages)
    if "error" in result:
        if result["error"] == "already_running":
            raise HTTPException(status_code=409, detail={"message": "A bulk send is already running for this session.", "job_id": result["job_id"]})
        if result["error"] == "no_active_session":
            raise HTTPException(status_code=400, detail="No active hub session for this user/hub.")
        if result["error"] == "empty":
            raise HTTPException(status_code=400, detail="No messages in that range.")
        if result["error"] == "redis_full":
            raise HTTPException(status_code=507, detail=result.get("detail") or "Redis is full.")
        raise HTTPException(status_code=500, detail="Failed to start bulk send.")
    return JSONResponse(status_code=202, content=result)


@router.get("/api/orders/send_bulk/active")
async def get_active_bulk_send(hub_name: str, current_user: dict = Depends(get_current_user)):
    """
    BUG FIX (2026-08, item 3): there was previously no way for the browser
    to discover a bulk-send job that's still running for its hub after
    losing track of the job_id -- which happens on ANY page reload (the
    job_id lives only in a plain JS variable). websocket.js's handler for
    'bulk_send_progress'/'bulk_send_complete' silently drops any message
    whose job_id it doesn't recognize (`msg.job_id !== activeBulkJobId`),
    so a refresh mid-send meant the eventual 'bulk_send_complete' for that
    still-running backend job was thrown away entirely -- reintroducing a
    version of the "Order History doesn't show what was just sent" bug
    (item 5) specifically for this scenario, since the completion signal
    that triggers refreshOrderHistoryFromServer() never got through.
    Called on session restore (see restoreOrdersStateFromRedis()) so the
    frontend can re-attach activeBulkJobId to a job that's still going.
    """
    import bulk_send_service
    user_id = current_user["user_id"]
    job_id = bulk_send_service.get_active_job_id(user_id, hub_name) or await bulk_send_service.job_store.active_id(user_id, hub_name)
    if not job_id:
        return {"active": False}
    job = bulk_send_service.get_job(job_id) or await bulk_send_service.job_store.fetch(job_id)
    if not job or job["user_id"] != user_id:
        return {"active": False}
    return {"active": True, **job}


@router.post("/api/orders/send_bulk/{job_id}/cancel")
async def cancel_bulk_send(job_id: str, current_user: dict = Depends(get_current_user)):
    import bulk_send_service
    job = bulk_send_service.get_job(job_id) or await bulk_send_service.job_store.fetch(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found.")
    if job["user_id"] != current_user["user_id"]:
        raise HTTPException(status_code=403, detail="Not your job.")
    # local job: flag it directly; job owned by another backend: set the shared flag its owner polls
    ok = bulk_send_service.request_cancel(job_id) or await bulk_send_service.job_store.request_cancel(job_id)
    if not ok:
        return {"status": job["status"], "message": "Job is not running (already finished)."}
    return {"status": "cancelling"}


@router.get("/api/orders/send_bulk/{job_id}/status")
async def get_bulk_send_status(job_id: str, current_user: dict = Depends(get_current_user)):
    import bulk_send_service
    job = bulk_send_service.get_job(job_id) or await bulk_send_service.job_store.fetch(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found.")
    if job["user_id"] != current_user["user_id"]:
        raise HTTPException(status_code=403, detail="Not your job.")
    return job


@router.post("/api/orders/send_structured")
async def send_structured_order(order: StructuredOrderRequest, current_user: dict = Depends(get_current_user)):
    try:
        raw_message = build_message(order.message_type, order.fields)
        if not raw_message:
            raise HTTPException(status_code=400, detail=f"Failed to build: {order.message_type}")

        # Delegate to the main send_order logic via OrderRequest
        req = OrderRequest(message=raw_message, hub_name=order.hub_name)
        return await send_order(req, current_user)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@router.get("/api/orders/history")
async def get_order_history(
    hub_name: Optional[str] = None,
    limit: int = Query(100, ge=1, le=1000),
    offset: int = Query(0, ge=0),
    current_user: dict = Depends(get_current_user)
):
    # item 2 (2026-08): added `offset` for "Load More" paging (default
    # limit already 100 -- the frontend used to explicitly override this
    # to 1000 on every load; that override is gone, see orders-state.js).
    orders = await _main.session_manager.get_order_history(current_user["user_id"], hub_name, limit, offset)
    return {"orders": orders, "limit": limit, "offset": offset}


@router.get("/api/orders/history/search")
async def search_order_history(
    order_id: str,
    hub_name: Optional[str] = None,
    current_user: dict = Depends(get_current_user)
):
    """item 2 (2026-08): exact order-ID lookup for the history search box.
    A direct Redis GET (session_manager.get_order_by_id), not a scan over
    whatever page of history happens to be loaded -- finds an order
    regardless of how far back it is or whether it's been paged in yet."""
    order = await _main.session_manager.get_order_by_id(current_user["user_id"], hub_name, order_id.strip())
    if not order:
        raise HTTPException(status_code=404, detail=f"No order found with ID '{order_id}' for this hub")
    return {"order": order}

@router.get("/api/orders/statistics")
async def get_order_statistics(hub_name: str, current_user: dict = Depends(get_current_user)):
    stats = await _main.session_manager.get_statistics(current_user["user_id"], hub_name)
    return stats

@router.post("/api/analytics/reset")
async def reset_statistics(hub_name: Optional[str] = None, current_user: dict = Depends(get_current_user)):
    # BUG FIX (2026-07): this previously ONLY reset bulk_order_service's
    # separate, UI-disconnected in-memory counters. The actual numbers shown
    # in the Orders tab (and returned by /api/orders/statistics) come from
    # session_manager's Redis-backed session_stats, which this never touched
    # — so "resetting" analytics did nothing visible, and old counts kept
    # silently accumulating underneath whatever the client displayed next.
    # Now resets both. hub_name is required to reset the real (per-hub)
    # session stats; if omitted, only the legacy per-user counters reset.
    bulk_order_service.reset_statistics(current_user["user_id"])
    if hub_name:
        await _main.session_manager.reset_statistics(current_user["user_id"], hub_name)
    return {"message": "Statistics reset successfully"}

@router.delete("/api/orders/history")
async def clear_order_history(current_user: dict = Depends(get_current_user)):
    bulk_order_service.clear_order_history(current_user["user_id"])
    return {"message": "Order history cleared successfully"}


# === BULK ORDER ENDPOINTS ===

@router.post("/api/orders/upload")
async def upload_order_file(file: UploadFile = File(...), current_user: dict = Depends(get_current_user)):
    try:
        result = await bulk_order_service.parse_order_file(file, current_user["user_id"])
        return result
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@router.get("/api/orders/batch/{batch_id}/order/{index}")
async def get_order_from_batch(batch_id: str, index: int, current_user: dict = Depends(get_current_user)):
    batch = bulk_order_service.get_batch_info(batch_id)
    if not batch or batch['user_id'] != current_user["user_id"]:
        raise HTTPException(status_code=404, detail="Batch not found")
    order = bulk_order_service.get_order_from_batch(batch_id, index)
    if order is None:
        raise HTTPException(status_code=404, detail="Order index out of range")
    return {'index': index, 'total': batch['total'], 'order': order}

# Restore returns at most this many lines to the browser; the full file stays
# server-side and is addressed by index (see /api/batch/slice, send_bulk_batch).
RESTORE_MAX_ORDERS = 20000

BATCH_MAX_BYTES = int(os.getenv("BATCH_MAX_BYTES", str(64 * 1024 ** 3)))
