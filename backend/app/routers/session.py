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
import placement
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

from bulk_order_service import bulk_order_service
from mmtp_manager import mmtp_manager
from ws_manager import websocket_manager

router = APIRouter()


class _MainProxy:
    """Late-bound access to runtime objects owned by main.py (created at startup). Resolved at call time: no import cycle,
    and tests that monkeypatch `main.<name>` keep working."""
    def __getattr__(self, name):
        return getattr(sys.modules["main"], name)


_main = _MainProxy()

# === SESSION MANAGEMENT ===

@router.post("/api/sessions/create")
async def create_session(data: dict, current_user: dict = Depends(get_current_user)):
    hub_name = data.get("hub_name")
    if not hub_name:
        raise HTTPException(status_code=400, detail="hub_name required")

    user_id = current_user["user_id"]
    session_key = f"trading_session:{user_id}:{hub_name}"

    logger.info(f"🎯 CREATE SESSION: user={user_id}, hub={hub_name}")

    try:
        existing_redis = await _main.session_manager.redis.get(session_key)
        if existing_redis and await _reap_if_stale(user_id, json.loads(existing_redis)):
            existing_redis = None    # left over from before a backend restart: this backend owns it but holds no connection -> connect anew
        if existing_redis:
            existing_data = json.loads(existing_redis)
            created_at_str = existing_data.get('created_at')
            if created_at_str:
                age = (datetime.utcnow() - datetime.fromisoformat(created_at_str)).total_seconds()
                if age > 120 and existing_data.get('status') in ['connecting', 'clearing_backlog']:
                    await _main.session_manager.redis.delete(session_key)
                    mmtp_key = f"{user_id}_{hub_name}"
                    if mmtp_key in mmtp_manager.sessions:
                        await mmtp_manager.disconnect_session(user_id, hub_name)
                elif existing_data.get('status') == 'active':
                    return {
                        "status": "already_active",
                        "session_id": existing_data["session_id"],
                        "hub_name": hub_name
                    }
                else:
                    raise HTTPException(status_code=400,
                        detail=f"Session exists: {existing_data.get('status')}. Refresh page.")
    except json.JSONDecodeError:
        await _main.session_manager.redis.delete(session_key)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Session check error: {e}")

    async with AsyncSessionLocal() as db:
        result = await db.execute(
            select(HubConfig).where(
                HubConfig.user_id == user_id,
                HubConfig.hub_name == hub_name
            )
        )
        config = result.scalar_one_or_none()
        if not config:
            raise HTTPException(status_code=404, detail="Hub config not found")

    try:
        session_data = await _main.session_manager.create_session(user_id, hub_name, config)
        if "error" in session_data:
            raise HTTPException(status_code=400, detail=session_data["error"])

        await mmtp_manager.create_session(user_id, hub_name, config,
                                           connecting_username=current_user.get("username", ""))

        # NOTE: connecting to a hub no longer touches Oracle configuration
        # at all -- the DB is a single global, shared resource (same
        # credentials for every user, regardless of hub), configured once
        # via the Database Configuration section and never reconfigured by
        # hub connect/disconnect activity. This removes any race between
        # concurrent users connected to different hubs.

        return {"status": "created", "session_id": session_data["session_id"], "hub_name": hub_name}

    except Exception as e:
        logger.error(f"❌ Session creation failed: {e}", exc_info=True)
        try:
            await _main.session_manager.redis.delete(session_key)
            if f"{user_id}_{hub_name}" in mmtp_manager.sessions:
                await mmtp_manager.disconnect_session(user_id, hub_name)
        except Exception:
            logger.debug("suppressed error in %s", __name__, exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))

@router.post("/api/sessions/end")
async def end_session(data: dict, current_user: dict = Depends(get_current_user)):
    hub_name = data.get("hub_name")
    if not hub_name:
        raise HTTPException(status_code=400, detail="hub_name required")
    try:
        await mmtp_manager.disconnect_session(current_user["user_id"], hub_name)
        result = await _main.session_manager.end_session(current_user["user_id"], hub_name, reason="user_action", defer_purge=True)
        return result
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


async def _orphan_session_reaper():
    """Optional (HUB_ORPHAN_DISCONNECT_MINUTES > 0): closing the browser only drops the websocket; the hub session
    deliberately stays up so a refresh / reopened tab re-attaches to it. This ends sessions whose owner has had no
    browser connected for the configured time -- unless a bulk send, a capture or a scenario run is using it."""
    while True:
        await asyncio.sleep(30)
        try:
            minutes = int(await app_config_module.get_config("HUB_ORPHAN_DISCONNECT_MINUTES") or 0)
            if minutes <= 0 or not mmtp_manager:
                continue
            now = time.monotonic()
            for key in list(mmtp_manager.sessions.keys()):
                uid_s, _, hub = key.partition("_")
                try:
                    uid = int(uid_s)
                except ValueError:
                    continue
                if str(uid) in websocket_manager.connections:
                    continue
                since = websocket_manager.gone_at.setdefault(uid, now)      # backend restarted: count from now
                if now - since < minutes * 60:
                    continue
                from scenarios import evidence as _ev
                from scenarios import api as _scn_api
                import bulk_send_service as _bss
                busy = _bss.get_active_job_id(uid, hub) or key in _ev.ACTIVE
                try:
                    busy = busy or _scn_api.S().capture.get(uid) is not None
                except Exception:
                    logger.debug("suppressed error in %s", __name__, exc_info=True)
                if busy:
                    continue
                logger.warning(f"Orphaned hub session {key}: no browser for {minutes} min -- disconnecting")
                try:
                    await mmtp_manager.disconnect_session(uid, hub)
                    await _main.session_manager.end_session(uid, hub, reason="orphaned_no_browser")
                except Exception as e:
                    logger.error(f"orphan reaper: {key}: {e}")
                audit_log.write_audit_background(uid, None, "session_disconnect",
                                                 detail=f"hub '{hub}' disconnected: no browser connected for {minutes} min", severity="warning")
        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.error(f"orphan session reaper: {e}")


async def _is_stale_session(user_id: int, sd: dict) -> bool:
    """A Redis session that claims to be live but has no MMTP connection in
    THIS process is a ghost: the backend restarted, the hub dropped while
    nobody was watching, or the user was routed to another process. Redis
    alone cannot tell, which is how the UI ended up showing "connected"
    after logging back in. A short grace period covers the few hundred ms
    between START-ACK (status -> active) and the MMTP session being
    registered."""
    if sd.get("status") not in ("active", "clearing_backlog"):
        return False
    if f"{user_id}_{sd.get('hub_name')}" in mmtp_manager.sessions:
        return False
    # Only the OWNING backend may call a session a ghost. A request that
    # reached another backend (nginx failover under load) must never end a
    # session whose sockets live elsewhere -- that was the "second user
    # disconnected during receiving" bug. Sessions without an owner (written
    # before this field existed) are never reaped by absence alone.
    # Exception (2026-11): the owner's backend is GONE (its heartbeat expired) -- slot failover moved the user here and
    # nobody else will ever clean the session up, so it used to show "connected" while no backend held it. This
    # backend then takes it over (hubd still holds the hub connection) or ends it so the user can reconnect.
    from session_manager import INSTANCE_ID
    owner = sd.get("owner")
    try:
        age = (datetime.utcnow() - datetime.fromisoformat(sd.get("created_at"))).total_seconds()
    except Exception:
        age = 1e9
    if owner != INSTANCE_ID:
        if not owner:
            return False
        if await placement.owner_alive(auth.ctl(), owner) is not False:   # alive, or cannot tell: hands off
            return False
    elif age <= 15:
        return False             # just created: START-ACK may not have registered the MMTP session yet
    # The owner is gone (or is this backend before a restart): keep the hub session if hubd still holds it.
    if await mmtp_manager.reattach_session(user_id, sd["hub_name"]):
        sd["owner"] = INSTANCE_ID        # the caller returns this dict: show the new owner right away
        return False
    return age > 15


async def _reap_if_stale(user_id: int, sd: dict) -> bool:
    if await _is_stale_session(user_id, sd):
        logger.warning(f"Reaping stale session {user_id}:{sd.get('hub_name')} -- Redis says "
                       f"'{sd.get('status')}' but this backend holds no hub connection for it")
        try:
            await _main.session_manager.end_session(user_id, sd["hub_name"], reason="stale_no_connection")
        except Exception as e:
            logger.error(f"stale session cleanup failed: {e}")
        return True
    return False


@router.get("/api/sessions/list")
async def list_sessions(current_user: dict = Depends(get_current_user)):
    sessions = await _main.session_manager.list_sessions(current_user["user_id"])
    live = [sd for sd in sessions if not await _reap_if_stale(current_user["user_id"], sd)]
    return {"sessions": live}

@router.get("/api/sessions/{hub_name}/info")
async def get_session_info(hub_name: str, current_user: dict = Depends(get_current_user)):
    session = await _main.session_manager.get_session_info(current_user["user_id"], hub_name)
    if not session or await _reap_if_stale(current_user["user_id"], session):
        raise HTTPException(status_code=404, detail="Session not found")
    return session



@router.get("/api/sessions/{hub_name}/stats")
async def get_session_stats(hub_name: str, current_user: dict = Depends(get_current_user)):
    """
    PATCH-1: Live stats endpoint — O(1) Redis hash read.
    Used by the frontend stats-sync poll (every 3 s) and as the
    authoritative source when session_ended fires, so the final
    numbers shown are always accurate.
    """
    stats = await _main.session_manager.get_statistics(current_user["user_id"], hub_name)
    return stats

@router.post("/api/sessions/restore")
async def restore_session(request: dict, current_user: dict = Depends(get_current_user)):
    hub_name = request.get("hub_name")
    user_id = current_user['user_id']

    try:
        session_info = await _main.session_manager.get_session_info(user_id, hub_name)
        if not session_info:
            return {"error": "Session not found", "status": "no_session"}

        # BUG-3 FIX: Only restore active/clearing_backlog sessions.
        # A stale/disconnected session key left by a crash would otherwise
        # show fake stats from the dead session.
        session_status = session_info.get("status", "")
        if session_status not in ("active", "connecting"):  # BUG-4 FIX
            return {"error": "Session ended", "status": "no_session"}

        stats = await _main.session_manager.get_statistics(user_id, hub_name)
        # item 1/2 fix (2026-08): lowered from 1000 to 100 to match the
        # frontend's actual page size (ORDER_HISTORY_PAGE_SIZE) -- this is
        # now page 1 of a paginated view, with "Load More" (via
        # /api/orders/history?offset=...) fetching the rest, rather than
        # dumping up to 1000 orders in one restore call.
        orders = await _main.session_manager.get_order_history(user_id, hub_name, limit=100)
        batch_file = await _main.session_manager.get_batch_file(user_id, hub_name, max_orders=_main.RESTORE_MAX_ORDERS)

        cache_key = f"{user_id}_{hub_name}"
        bulk_order_service.stats_sent[cache_key] = stats['sent']
        bulk_order_service.stats_accepted[cache_key] = stats['accepted']
        bulk_order_service.stats_rejected[cache_key] = stats['rejected']
        # executed = simple count of 0105 messages received (no trade-pairing
        # math). Stored as a raw count in Redis, read back as-is here — same
        # contract used live by _main.session_manager.py and orders.js.
        bulk_order_service.stats_executed[cache_key] = stats['executed']
        bulk_order_service.stats_pending[cache_key] = stats['pending']

        # BUG FIX (2026-08): this used to call bulk_order_service.order_history
        # .clear() unconditionally -- order_history is a single deque SHARED
        # by every user/hub in this process, so restoring YOUR session (e.g.
        # on every page refresh) silently wiped every OTHER currently-active
        # user's in-memory order history and broke their update_order_status()
        # lookups (their responses would simply stop being found) until they
        # sent something new. Scoped to just this user's own entries, same as
        # the "Clear Order History" button's own bulk_order_service.
        # clear_order_history(user_id) already correctly does.
        bulk_order_service.clear_order_history(user_id)
        for order in orders:
            entry = {
                'u': order['user_id'],
                'h': order['hub_name'],
                'i': order['order_id'],
                'm': order['message_type'],
                's': order['status'],
                'r': order.get('response_type'),
                't': datetime.fromisoformat(order['sent_at'])
            }
            bulk_order_service._append_order_history_entry(entry)

        if batch_file:
            batch_id = f"{user_id}_{hub_name}_restored"
            bulk_order_service.active_batches[batch_id] = {
                'user_id': user_id,
                'orders': batch_file.get('orders', []),
                'total': batch_file.get('total_orders', 0),
                'sent': batch_file.get('current_index', 0),
                'current_index': batch_file.get('current_index', 0),
                'created_at': datetime.fromisoformat(batch_file.get('created_at', datetime.utcnow().isoformat())),
                'filename': batch_file.get('filename', 'restored.txt')
            }

        return {
            "status": "restored",
            "session_info": session_info,
            "stats": stats,
            "orders_count": len(orders),
            "orders": orders,
            "batch_file": batch_file
        }
    except Exception as e:
        logger.error(f"❌ Restoration failed: {e}", exc_info=True)
        return {"error": str(e), "status": "error"}


