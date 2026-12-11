# ruff: noqa: F401, E402
"""Message structure (parse / build / types) and hub connect / disconnect.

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


# === MESSAGE STRUCTURE ===

@router.get("/api/messages/types")
async def get_message_types(current_user: dict = Depends(get_current_user)):
    return {
        "nsc_messages": {
            "0001": "Order Entry", "0002": "Order Modification", "0003": "Order Cancellation",
            "0065": "Global Order Cancellation", "0100": "Trade Cancellation Notice",
            "0101": "Group State Change Notice", "0102": "Group Interruption Notice",
            "0103": "Trade Creation Notice", "0105": "Execution Notice",
            "0106": "Instrument State Change", "0138": "Order Elimination",
            "0144": "Error Message after Request", "0182": "Error Message without Request",
            "0147": "Error Message for PAM Supervisor", "0172": "Confirmation of Order",
            "0175": "Confirmation of Global Cancellation",
            "0181": "Confirmation of Global Cancellation from Broker"
        }
    }

_STRUCT_CACHE: dict = {}


@router.get("/api/messages/structure/{message_type}")
async def get_structure(message_type: str, length: Optional[int] = None, current_user: dict = Depends(get_current_user)):
    # length (raw message length, if known) lets 0001/0002 conditionally
    # include the cross-order sell-side fields — only relevant if the
    # caller is asking about a specific message it already has in hand
    # (e.g. rendering an edit form for a real order), not a generic lookup.
    # PERFORMANCE (2026-11): the structure of a message type never changes at runtime, so the serialised answer is built once per
    # (type, length) and reused (it used to be rebuilt field by field on every call: ~3x slower under load).
    _ck = (message_type, length)
    _hit = _STRUCT_CACHE.get(_ck)
    if _hit is not None:
        return _hit
    fields = get_message_structure(message_type, raw_length=length)
    if not fields:
        raise HTTPException(status_code=404, detail=f"Unknown message type: {message_type}")

    size_info = get_message_size_info(message_type)

    def serialize_field(field):
        result = {
            "name": field.name,
            "offset": field.offset,
            "length": field.length,
            "type": "alphanumeric" if field.field_type == FieldType.ALPHANUMERIC else "numeric",
            "description": field.description,
            "is_aggregate": field.is_aggregate,
            "max_occurrences": getattr(field, 'max_occurrences', 1)
        }
        if field.is_aggregate and field.aggregate_fields:
            result["aggregate_fields"] = [serialize_field(sf) for sf in field.aggregate_fields]
        else:
            result["aggregate_fields"] = None
        return result

    _res = {"message_type": message_type, "size_info": size_info, "fields": [serialize_field(f) for f in fields]}
    if len(_STRUCT_CACHE) < 256:          # bounded: callers can pass arbitrary lengths
        _STRUCT_CACHE[_ck] = _res
    return _res

@router.post("/api/messages/parse")
async def parse_raw_message(data: dict, current_user: dict = Depends(get_current_user)):
    raw_message = data.get("raw_message", "")
    message_type = data.get("message_type")
    if not message_type:
        message_type = detect_message_type(raw_message)
        if not message_type:
            raise HTTPException(status_code=400, detail="Could not detect message type")
    parsed = parse_message(message_type, raw_message)
    if not parsed:
        raise HTTPException(status_code=400, detail=f"Failed to parse: {message_type}")
    return {"message_type": message_type, "fields": parsed}

@router.post("/api/messages/build")
async def build_from_fields(data: dict, current_user: dict = Depends(get_current_user)):
    message_type = data.get("message_type")
    fields = data.get("fields", {})
    if not message_type:
        raise HTTPException(status_code=400, detail="message_type required")
    raw_message = build_message(message_type, fields)
    if not raw_message:
        raise HTTPException(status_code=400, detail=f"Failed to build: {message_type}")
    return {"message_type": message_type, "raw_message": raw_message, "length": len(raw_message)}


# === HUB CONNECT / DISCONNECT ===

@router.post("/api/hub/connect")
async def connect_hub(data: dict, current_user: dict = Depends(get_current_user)):
    hub_name = data.get("hub_name")
    async with AsyncSessionLocal() as db:
        result = await db.execute(
            select(HubConfig).where(
                HubConfig.user_id == current_user["user_id"],
                HubConfig.hub_name == hub_name
            )
        )
        config = result.scalar_one_or_none()
        if not config:
            raise HTTPException(status_code=404, detail="Hub config not found")

    try:
        await mmtp_manager.create_session(current_user["user_id"], hub_name, config)
        return {"status": "connected", "hub_name": hub_name}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@router.post("/api/hub/disconnect")
async def disconnect_hub(data: dict, current_user: dict = Depends(get_current_user)):
    hub_name = data.get("hub_name")
    await mmtp_manager.disconnect_session(current_user["user_id"], hub_name)
    return {"status": "disconnected", "hub_name": hub_name}
