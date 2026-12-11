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

# === WEBSOCKET MANAGER ===

class WebSocketManager:
    # PERFORMANCE (2026-08, item 4 follow-up -- CORRECTED after your bug
    # report): the frontend already has a fully-built queue processor
    # (websocket.js: responseQueue, processResponseQueue, with adaptive
    # batch sizing and yielding) that correctly handles
    # `{type: 'batch', messages: [...]}` -- but this backend was never
    # actually sending that message shape, only ever one order_response
    # per WebSocket frame. At high response rates (hub confirmed capable
    # of ~25k/sec) that meant one full json.dumps() + one TCP frame + one
    # browser onmessage dispatch + one JSON.parse PER RESPONSE, all pure
    # per-message overhead independent of whatever the frontend does with
    # the data afterward.
    #
    # REDESIGNED AGAIN (2026-09, real 2-user 25k/side load test -- receive
    # throughput measured at 400-1400/s against a 6000-9000/s send rate,
    # explicitly asked to make batching "smart"/time-based rather than a
    # fixed count): the previous version's rule -- "flush immediately if
    # the buffer was empty when this message arrived" -- was itself part
    # of the problem under sustained load. Every flush clears the buffer
    # BEFORE its network write completes, so the very next single message
    # to arrive also sees an empty buffer and ALSO flushes immediately,
    # racing the first flush for the connection lock rather than actually
    # accumulating with it. Real batching only happened by the accident of
    # how that lock contention shook out -- not a designed, predictable
    # window.
    #
    # Replaced with a plain debounce: the FIRST message to land in an
    # empty buffer schedules exactly one flush, _MICRO_BATCH_WINDOW_S
    # later; every message that arrives before that timer fires just gets
    # appended, and ALL of them go out together in the single flush that
    # timer triggers. No fixed count threshold anywhere in this -- an
    # isolated single order still only ever waits one window
    # (_MICRO_BATCH_WINDOW_S, default 15ms -- an order of magnitude below
    # what a human perceives as delay) before going out alone; a real
    # flood of thousands/sec naturally fills each window with however many
    # arrived, which is exactly the adaptive behavior asked for. This also
    # means every message is flushed within a bounded, known time
    # (_MICRO_BATCH_WINDOW_S) with no separate periodic safety-net loop
    # needed -- the debounce IS the guarantee, so that loop is gone too.
    # The per-connection asyncio.Lock is kept: a flush can still overlap
    # with connection teardown, and it stays cheap since there's now only
    # ever at most one flush in flight per user at a time by construction.
    _MICRO_BATCH_WINDOW_S = float(os.getenv("WS_BATCH_WINDOW_MS", "15")) / 1000.0

    # BACKPRESSURE (2026-10): the per-user buffer used to be unbounded. A stalled or very
    # slow browser (awaiting TCP backpressure inside the flush) let it grow without limit
    # while a bulk send kept producing responses -> memory growth in the process that
    # also owns that user's hub sockets. Above _MAX_BUFFER (+25% slack so we trim in one
    # pass instead of on every append) the OLDEST order_response frames are shed. Nothing
    # authoritative is lost: counters/statistics live in Redis and the UI re-syncs from
    # the polling endpoints; only the live animation of the shed frames is skipped.
    _MAX_BUFFER = int(os.getenv("WS_MAX_BUFFER", "20000"))

    def __init__(self):
        self.dropped_total = 0
        # user key -> every live socket of that user (same account open in two
        # browsers/tabs). 2026-10 fix: this used to be ONE socket per user, so a
        # second login silently orphaned the first (it kept looking connected but
        # received nothing) and closing EITHER one deleted the survivor's entry,
        # after which its live updates stopped until a manual refresh.
        self.connections: Dict[str, list] = {}
        self._buffers: Dict[str, list] = {}
        self._locks: Dict[str, asyncio.Lock] = {}
        self._flush_pending: Dict[str, bool] = {}
        self.gone_at: Dict[int, float] = {}        # user_id -> monotonic time the LAST browser socket closed

    async def connect(self, user_id: int, websocket: WebSocket):
        await websocket.accept()
        key = str(user_id)
        self.connections.setdefault(key, []).append(websocket)
        self.gone_at.pop(int(user_id), None)
        self._buffers.setdefault(key, [])
        self._locks.setdefault(key, asyncio.Lock())
        logger.info(f"\U0001F50C WebSocket connected: user {user_id} ({len(self.connections[key])} open)")

    def disconnect(self, user_id: int, websocket: Optional[WebSocket] = None):
        """Drop ONE socket (identity match) or, with websocket=None, all of the
        user's sockets. Per-user buffers/locks are released only when the last
        socket is gone."""
        key = str(user_id)
        socks = self.connections.get(key)
        if socks is not None:
            if websocket is None:
                socks.clear()
            else:
                try:
                    socks.remove(websocket)
                except ValueError:
                    pass  # already removed (send error + endpoint exit both call us)
            if socks:
                logger.info(f"\U0001F50C WebSocket closed: user {user_id} ({len(socks)} still open)")
                return
            self.connections.pop(key, None)
        try:
            self.gone_at[int(user_id)] = time.monotonic()
        except (TypeError, ValueError):
            pass
        self._buffers.pop(key, None)
        self._locks.pop(key, None)
        self._flush_pending.pop(key, None)
        logger.info(f"\U0001F50C WebSocket disconnected: user {user_id}")

    async def send_to_user(self, user_id: int, message: dict):
        key = str(user_id)
        if key not in self.connections:
            logger.debug(f"No WebSocket for user {user_id}")
            return False
        buf = self._buffers.setdefault(key, [])
        buf.append(message)
        if len(buf) > self._MAX_BUFFER + self._MAX_BUFFER // 4:
            excess = len(buf) - self._MAX_BUFFER
            kept, shed = [], 0
            for m in buf:
                if shed < excess and m.get("type") == "order_response":
                    shed += 1
                    continue
                kept.append(m)
            buf[:] = kept
            self.dropped_total += shed
            logger.warning(f"WebSocket backpressure: user {key} browser too slow, shed {shed} oldest order_response frames")
        if message.get("type") != "order_response":
            # BUG FIX (2026-09): only order_response messages may ever be
            # micro-batched. The frontend's `batch` handler (websocket.js)
            # treats everything inside a batch as an order response --
            # de-duping on msg_id/message_type -- so a bulk_send_progress /
            # hub_connected / session_ended / etc. message that got folded
            # into a batch was silently dropped or misrouted (visible as the
            # "sent" counter not updating live during a bulk send). Control
            # messages therefore go out IMMEDIATELY (no debounce wait, so
            # progress stays snappy), and _flush_user emits them as their
            # own plain frames, in their original order relative to any
            # responses queued ahead of them.
            await self._flush_user(key)
            return True
        if not self._flush_pending.get(key):
            self._flush_pending[key] = True
            asyncio.create_task(self._debounced_flush(key))
        return True

    def send_many_to_user(self, user_id: int, messages: list) -> bool:
        """Queue a run of order_response messages for one user in a single
        call (one buffer extend, at most one flush timer) instead of one
        send_to_user() coroutine per message. Only valid for order_response
        messages -- control messages must keep using send_to_user(), which
        flushes immediately. Returns False when the user has no live
        WebSocket (caller buffers for the reconnect flush)."""
        key = str(user_id)
        if key not in self.connections:
            return False
        self._buffers.setdefault(key, []).extend(messages)
        if not self._flush_pending.get(key):
            self._flush_pending[key] = True
            asyncio.create_task(self._debounced_flush(key))
        return True

    async def _debounced_flush(self, key: str):
        try:
            await asyncio.sleep(self._MICRO_BATCH_WINDOW_S)
            await self._flush_user(key)
        finally:
            self._flush_pending[key] = False

    async def _flush_user(self, key: str):
        lock = self._locks.setdefault(key, asyncio.Lock())
        async with lock:
            buf = self._buffers.get(key)
            if not buf:
                return
            socks = list(self.connections.get(key) or ())
            if not socks:
                self._buffers[key] = []
                return
            batch = buf
            self._buffers[key] = []
            # Serialise each frame ONCE, then write it to every socket of this user.
            frames = []
            run = []

            def _close_run():
                if not run:
                    return
                if len(run) == 1:
                    frames.append(_fast_dumps_str(run[0]))
                else:
                    frames.append(_fast_dumps_str({"type": "batch", "messages": list(run)}))
                logger.debug(f"sent {len(run)} order_response msg(s) to user {key}")
                run.clear()

            # Original order is preserved: a run of consecutive order_response
            # messages is ONE batch frame (or a bare message if just one);
            # every other message type is its own plain frame, never wrapped
            # in a batch (see send_to_user's comment).
            try:
                for m in batch:
                    if m.get("type") == "order_response":
                        run.append(m)
                    else:
                        _close_run()
                        frames.append(_fast_dumps_str(m))
                _close_run()
            except Exception as e:  # unserialisable payload: log it, don't kill the flush task
                logger.error(f"\u274C WebSocket serialise error for user {key}: {e}")

            for ws in socks:
                try:
                    for f in frames:
                        await ws.send_text(f)
                except Exception as e:
                    logger.error(f"\u274C WebSocket send error for user {key}: {e}")
                    self.disconnect(int(key), ws)

websocket_manager = WebSocketManager()


