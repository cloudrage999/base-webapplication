# ruff: noqa: F401
import os
import time
import threading
import sys
import collections
import ipaddress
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
import socket
import logging
import concurrent.futures
from datetime import datetime
from typing import Dict, Optional
from pathlib import Path

from fastapi import FastAPI, WebSocket, HTTPException, Depends, WebSocketDisconnect, status, Request
from fastapi.security import HTTPAuthorizationCredentials
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.responses import Response
from pydantic import BaseModel, validator, Field
import uvicorn
from sqlalchemy import select

from config import settings, kafka_api_version
from database import AsyncSessionLocal
from models import User, HubConfig, OrderCounter, UserDbConfig, AuditLog, PasswordHistory, AppConfig
import auth
from auth import (
    init_redis, create_token, get_current_user, revoke_token,
    security, hash_password, verify_password,
    record_password_history, is_password_reused,
)
from security_utils import (
    validate_password_strength, validate_username, PasswordPolicyError,
    check_login_gate, note_login_failure, note_login_success,
    verify_captcha,
    generate_simple_captcha, verify_simple_captcha,
)
import audit_log
import app_config as app_config_module
from mmtp_service.dynamic_sender import DynamicMMTPSender
from mmtp_service.dynamic_receiver import DynamicMMTPReceiver
from mmtp_service import hubd_client as _hubd_client
from session_manager import TradingSessionManager, session_manager as global_session_manager
from sle_message_parser import (
    get_message_structure,
    parse_message,
    build_message,
    get_message_size_info,
    detect_message_type,
    MESSAGE_REGISTRY,
    FieldType
)
from oracle_refdata import (
    UserOracleCredentials, BoundOracleRefData, ensure_thick_mode, ensure_oracle_client,
    client_info as oracle_client_info,
    test_connection as oracle_test_connection,
)
from order_generator import generate_orders as generate_orders_impl, DISTRIBUTION_INFO
import cpu_pool
from fastapi.responses import PlainTextResponse
from io import StringIO

try:
    from kafka import KafkaProducer
    HAS_KAFKA = True
except ImportError:
    HAS_KAFKA = False
    logging.warning("Kafka not available")

logger = logging.getLogger("main")   # same logger name as before the split, so log filters keep working

from fastapi import APIRouter
from deps import require_admin

from schemas import OrderRequest
from bulk_order_service import bulk_order_service
from kafka_manager import kafka_manager
from mmtp_manager import mmtp_manager

router = APIRouter()


class _MainProxy:
    """Late-bound access to runtime objects owned by main.py (created at startup). Resolved at call time: no import cycle,
    and tests that monkeypatch `main.<name>` keep working."""
    def __getattr__(self, name):
        return getattr(sys.modules["main"], name)


_main = _MainProxy()

# === ORDER ROUTES ===

@router.post("/api/orders/send")
async def send_order(order: OrderRequest, current_user: dict = Depends(get_current_user)):
    try:
        user_id = current_user["user_id"]

        session = await _main.session_manager.get_session_info(user_id, order.hub_name)
        if not session:
            raise HTTPException(status_code=400, detail="No active session for this hub")
        if session["status"] != "active":  # BUG-4 FIX: clearing_backlog removed
            raise HTTPException(status_code=400, detail=f"Session not ready: {session['status']}")

        idem_key = f"idem:{user_id}:{order.hub_name}:{order.request_id}" if order.request_id else None
        if idem_key:
            claimed = await _main.session_manager.redis.set(idem_key, "pending", nx=True, ex=600)
            if not claimed:
                prior = await _main.session_manager.redis.get(idem_key)
                prior = prior.decode() if isinstance(prior, bytes) else prior
                if prior and prior != "pending":
                    return {**json.loads(prior), "duplicate": True}      # the retry gets the original answer
                raise HTTPException(status_code=409, detail="This request_id is already being processed")

        internal_order_id = await _main.session_manager.get_next_counter(user_id, order.hub_name)
        if not internal_order_id:
            if idem_key: await _main.session_manager.redis.delete(idem_key)
            raise HTTPException(status_code=500, detail="Failed to get counter")

        message_type = order.message[16:20].strip() if len(order.message) >= 20 else "0000"

        await _main.session_manager.store_order(
            user_id=user_id,
            hub_name=order.hub_name,
            order_id=internal_order_id,
            order_data=order.message,
            message_type=message_type
        )

        bulk_order_service.save_order_to_history(
            user_id=user_id,
            hub_name=order.hub_name,
            order_id=internal_order_id,
            raw_message=order.message,
            message_type=message_type,
            direction='sent'
        )

        success, broker = await mmtp_manager.send_order_with_counter(
            user_id, order.hub_name, internal_order_id, order.message
        )
        if not success:
            if idem_key: await _main.session_manager.redis.delete(idem_key)     # a failed send may be retried with the same id
            raise HTTPException(status_code=500, detail="Failed to send order to hub")

        # item 6/13 (2026-08) BUG FIX: same issue as the received-side fix
        # -- literal "sent" collapsed every order type into one generic
        # topic instead of per-type topics. message_type was already
        # right here, just never used for this.
        asyncio.create_task(kafka_manager.publish(user_id, order.hub_name, message_type, {
            "internal_order_id": internal_order_id,
            "message": order.message,
            "message_type": message_type,
            "broker": broker
        }))

        return {"status": "sent", "msg_id": internal_order_id, "message_type": message_type}

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"❌ Send order failed: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))

class BatchOrderRequest(BaseModel):
    messages: list
    hub_name: str

@router.post("/api/orders/send_batch")
async def send_batch_orders(batch: BatchOrderRequest, current_user: dict = Depends(get_current_user)):
    """
    PATCH-2: Backpressure-aware batch send.
    Returns HTTP 429 with retry_after_ms when the MMTP window is full so
    the frontend backs off instead of hammering the hub to disconnection.
    Clamps the batch to the available window so sequence numbers are never
    over-allocated relative to what the hub will accept.
    """
    try:
        user_id  = current_user["user_id"]
        hub_name = batch.hub_name

        session = await _main.session_manager.get_session_info(user_id, hub_name)
        if not session:
            raise HTTPException(status_code=400, detail="No active session for this hub")
        if session["status"] != "active":  # BUG-4 FIX: clearing_backlog removed
            raise HTTPException(status_code=400, detail=f"Session not ready: {session['status']}")

        messages     = list(batch.messages)
        n            = len(messages)

        # ── Backpressure gate ─────────────────────────────────────────────
        key         = f"{user_id}_{hub_name}"
        sess_obj    = mmtp_manager.sessions.get(key)
        window_avail = n  # default: assume unlimited
        if sess_obj:
            sender       = sess_obj["sender"]
            window_avail = getattr(sender.session, "allowed_next_batch_size", n)
            if window_avail < 1:
                # DIAGNOSTIC (2026-07): logged at INFO so it's visible without
                # enabling debug logging — if this fires constantly during a
                # bulk send, the window (not this app's request handling) is
                # the throughput bottleneck: the hub isn't ACKing fast enough
                # to open room, regardless of how large window_size is.
                logger.info(
                    f"⏳ MMTP window full for {key} — 0 slots available, "
                    f"client will back off and retry"
                )
                return JSONResponse(
                    status_code=429,
                    content={
                        "detail":           "MMTP window full",
                        "retry_after_ms":   100,
                        "window_available": 0
                    }
                )
            # Clamp batch to window so we never overflow sequence space
            if n > window_avail:
                logger.info(
                    f"⏳ MMTP window clamp for {key}: requested {n}, "
                    f"only {window_avail} slots available — remainder will "
                    f"be retried by the client, not dropped"
                )
                messages = messages[:window_avail]
                n        = window_avail
        # ─────────────────────────────────────────────────────────────────

        # Allocate ALL counters in ONE Redis call
        order_ids = await _main.session_manager.get_next_counters_batch(user_id, hub_name, n)

        order_meta = []
        for i, message in enumerate(messages):
            mt = message[16:20].strip() if len(message) >= 20 else "0000"
            order_meta.append({"idx": i, "id": order_ids[i], "msg": message, "mt": mt})
            bulk_order_service.save_order_to_history(
                user_id=user_id, hub_name=hub_name,
                order_id=order_ids[i], raw_message=message,
                message_type=mt, direction="sent"
            )

        # FIX-F: AWAIT store before send — orders MUST be in Redis before the hub
        # responds to them. Fire-and-forget caused "Order not found" on fast responses,
        # making orders stay pending forever (accepted only after page refresh).
        await _main.session_manager.store_orders_batch(
            user_id=user_id, hub_name=hub_name,
            orders=[{"order_id": m["id"], "order_data": m["msg"], "message_type": m["mt"]}
                    for m in order_meta]
        )

        # PERFORMANCE FIX (item 4): no longer wrapped in the old global
        # _batch_send_semaphore -- see its removal comment above.
        # sess["send_lock"] inside send_orders_batch already provides all
        # the per-session serialization this needs, and now different
        # users'/hubs' sessions can send concurrently instead of queueing
        # behind one process-wide gate.
        raw_results = await mmtp_manager.send_orders_batch(
            user_id, hub_name,
            [m["id"] for m in order_meta],
            [m["msg"] for m in order_meta]
        )

        results = []
        for i, meta in enumerate(order_meta):
            ok = raw_results[i][0] if i < len(raw_results) else False
            results.append({
                "index":        meta["idx"],
                "msg_id":       meta["id"],
                "status":       "sent" if ok else "failed",
                "message_type": meta["mt"],
            })

        # item 6/13 (2026-08) BUG FIX: this endpoint never published to
        # Kafka at all -- only the single-order /api/orders/send endpoint
        # did. Every batch/bulk-sent order was invisible to "My Kafka
        # Activity" while its eventual response (published individually
        # per response, on the receive side) still counted -- producing a
        # severe sent/received mismatch for exactly the send path real
        # volume goes through.
        #
        # PERF FIX (2026-09): the claim in this comment's earlier version
        # ("awaiting it per order doesn't meaningfully affect throughput")
        # was wrong -- confirmed against the identical pattern in
        # bulk_send_service.py, which measurably capped send throughput
        # at roughly the rate `chunk_size / (per-publish scheduling
        # overhead)` works out to. Fire-and-forget via create_task, same
        # as the response-handling path already does, so a batch here
        # can't be throttled by Kafka bookkeeping either.
        for i, meta in enumerate(order_meta):
            if results[i]["status"] == "sent":
                asyncio.create_task(kafka_manager.publish(user_id, hub_name, meta["mt"], {
                    "internal_order_id": meta["id"],
                    "message": meta["msg"],
                    "message_type": meta["mt"],
                }))

        # BUG-8 FIX: remove window-full failures from Redis so they don't ghost as pending
        failed_ids = [r["msg_id"] for r in results if r["status"] == "failed"]
        if failed_ids:
            asyncio.create_task(
                _main.session_manager.cancel_failed_orders(user_id, hub_name, failed_ids)
            )

        actually_sent = sum(1 for r in results if r["status"] == "sent")
        return {
            "results":          results,
            "sent":             actually_sent,
            "total":            len(batch.messages),   # original requested count
            "window_available": window_avail,
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"❌ Batch send failed: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


