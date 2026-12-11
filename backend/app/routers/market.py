# ruff: noqa: F401, E402
"""Market View: summary, order book, history and candles (REST side of the live feed).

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




def _cred_fp(refdata) -> str:
    c = refdata.creds
    return _fingerprint(c.user, c.password, c.dsn)


async def _market_view_cached(cache_key: str, fetch_fn, ttl_override: Optional[int] = None):
    """Read-through cache shared by all backends (cache.py): one Oracle query per TTL per credential set,
    no matter how many users/backends poll; stale value served if Oracle hiccups."""
    ttl = ttl_override if ttl_override is not None else int(await app_config_module.get_config("MARKET_VIEW_POLL_SECONDS"))
    if _main.session_manager and _main.session_manager.redis and shared_cache.redis is None:
        shared_cache.redis = _main.session_manager.redis
    return await shared_cache.get_or_load(cache_key, fetch_fn, ttl)


# ---- live feed (market_feed.py): fetchers shared by the REST endpoints and the WebSocket feed ----------------------
# the MarketFeeds instance lives on main (main.market_feeds): mmtp_manager pokes it from there


def _summary_loader(refdata):
    async def fetch():
        try:
            data = await refdata.get_market_summary()
        except Exception as e:
            raise HTTPException(status_code=502, detail=f"Market summary query failed: {_clean_oracle_error(e)}")
        data["as_of"] = datetime.utcnow().isoformat()
        return data
    return fetch


def _orderbook_loader(refdata, isin: str, buy_limit: int, sell_limit: int, include_stops: bool):
    async def fetch():
        try:
            data = await refdata.get_order_book(isin, buy_limit, sell_limit, include_stops)
        except Exception as e:
            raise HTTPException(status_code=502, detail=f"Order book query failed: {_clean_oracle_error(e)}")
        data["as_of"] = datetime.utcnow().isoformat()
        trades_history.schedule(refdata.creds, isin)        # real trades of this instrument are copied from NSC_TTRAN in the background (never waits)
        return data
    return fetch


def _get_market_feeds():
    m = sys.modules["main"]
    if m.market_feeds is None:
        if _main.session_manager and _main.session_manager.redis and shared_cache.redis is None:
            shared_cache.redis = _main.session_manager.redis
        m.market_feeds = _market_feed.MarketFeeds(websocket_manager.send_to_user, app_config_module.get_config, shared_cache.get_or_load)
    return m.market_feeds


def _market_feeds_cleanup(user_id: int) -> None:
    feeds = sys.modules["main"].market_feeds
    if feeds is not None and str(user_id) not in websocket_manager.connections:
        feeds.drop_user(user_id)


async def _market_ws_command(user_id: int, msg: dict) -> None:
    """WebSocket commands from the Market View tab: market_subscribe / market_unsubscribe / market_refresh."""
    feeds, typ, sid = _get_market_feeds(), msg.get("type"), str(msg.get("sub") or "")[:64]
    if not sid:
        return
    if typ == "market_unsubscribe":
        feeds.unsubscribe(user_id, sid)
        return
    if typ == "market_refresh":
        feeds.refresh(user_id, sid)
        return
    # a subscription id is owned by exactly one view: re-subscribing with the same id replaces the old one
    feeds.unsubscribe(user_id, sid)
    kind = msg.get("kind")
    try:
        refdata = await _require_user_oracle_refdata(user_id)
        fp = _cred_fp(refdata)
        if kind == "summary":
            key, ck, loader = f"summary|{fp}", f"market_view:summary:{fp}", _summary_loader(refdata)
        elif kind == "orderbook":
            isin = str(msg.get("isin") or "").strip()[:20]
            if not isin:
                raise HTTPException(status_code=400, detail="isin is required")
            bl = max(1, min(int(msg.get("buy_limit") or 20), 1000))
            sl = max(1, min(int(msg.get("sell_limit") or 20), 1000))
            stops = bool(msg.get("include_stops", True))
            key = f"ob|{fp}|{isin}|{bl}|{sl}|{stops}"
            ck = f"market_view:orderbook:{fp}:{isin}:{bl}:{sl}:{stops}"
            loader = _orderbook_loader(refdata, isin, bl, sl, stops)
        else:
            return
        res = await feeds.subscribe(user_id, sid, key, kind, fp, loader, ck, min_ms=msg.get('min_ms'))
        if not res.get("ok"):
            await websocket_manager.send_to_user(user_id, {"type": "market_feed", "sub": sid, "kind": kind, "error": res["message"], "fallback": True})
    except HTTPException as e:
        await websocket_manager.send_to_user(user_id, {"type": "market_feed", "sub": sid, "kind": kind, "error": str(e.detail)})
    except Exception as e:
        logger.warning("market feed subscribe failed for user %s: %s", user_id, e)
        await websocket_manager.send_to_user(user_id, {"type": "market_feed", "sub": sid, "kind": kind, "error": "could not start the live feed"})


@router.get("/api/market/summary")
async def market_summary(current_user: dict = Depends(get_current_user)):
    refdata = await _require_user_oracle_refdata(current_user["user_id"])

    async def fetch():
        try:
            data = await refdata.get_market_summary()
        except Exception as e:
            raise HTTPException(status_code=502, detail=f"Market summary query failed: {_clean_oracle_error(e)}")
        data["as_of"] = datetime.utcnow().isoformat()
        return data

    # PERFORMANCE (2026-09): this endpoint's own get_market_summary() runs
    # 4 COUNT(*) queries against tables confirmed to hold millions of rows
    # each -- see that function's own comment for the full reasoning. Even
    # parallelized, each poll here is inherently much more expensive than
    # a per-instrument order-book lookup, so it gets its OWN, longer cache
    # TTL (MARKET_VIEW_SUMMARY_POLL_SECONDS, default 15s) instead of
    # sharing the order book's fast-moving MARKET_VIEW_POLL_SECONDS (2s) --
    # aggregate market-wide counts don't need sub-5-second freshness to
    # still feel live, and giving Oracle this much breathing room is what
    # actually stops queries from piling up faster than they complete.
    summary_ttl = int(await app_config_module.get_config("MARKET_VIEW_SUMMARY_POLL_SECONDS"))
    return await _market_view_cached(f"market_view:summary:{_cred_fp(refdata)}", fetch, ttl_override=summary_ttl)


@router.get("/api/market/history")
async def market_history_series(isin: str = "", minutes: float = 60, max_points: int = 1500, since_ms: Optional[int] = None, current_user: dict = Depends(get_current_user)):
    """Ticks stored on the server for the charts (last price, best bid / ask, resting quantity, nearest levels), oldest first."""
    if not isin:
        raise HTTPException(status_code=400, detail="isin is required")
    return await market_history.series(isin.strip()[:20], minutes, max_points, since_ms)


@router.get("/api/market/candles")
async def market_history_candles(isin: str = "", period_s: int = 60, limit: int = 300, current_user: dict = Depends(get_current_user)):
    """OHLC candles calculated by the database from the stored ticks."""
    if not isin:
        raise HTTPException(status_code=400, detail="isin is required")
    return await market_history.candles(isin.strip()[:20], period_s, limit)


@router.get("/api/market/trades/schema")
async def market_trades_schema(current_user: dict = Depends(get_current_user)):
    """How NSC_TTRAN was understood (read from the Oracle dictionary): which column is the instrument, the trade time, the price and the quantity, or why not."""
    refdata = await _require_user_oracle_refdata(current_user["user_id"])
    m = await trades_history.mapping(refdata.creds)
    return {"table": trades_history.TABLE, "mapping": {k: m.get(k) for k in ("isin", "time", "price", "qty")}, "error": m.get("error"), "columns": m.get("columns", [])}


@router.delete("/api/market/history")
async def market_history_clear(isin: str = "", current_user: dict = Depends(get_current_user)):
    """Admin only: erase the stored chart history of one instrument (or of all when no isin is given)."""
    if current_user.get("role") != "admin":
        raise HTTPException(status_code=403, detail="Admin only")
    return {"deleted": await market_history.clear(isin.strip()[:20] or None)}


@router.get("/api/market/orderbook")
async def market_orderbook(
    isin: str = "",
    buy_limit: int = 20,
    sell_limit: int = 20,
    include_stops: bool = True,
    current_user: dict = Depends(get_current_user),
):
    if not isin:
        raise HTTPException(status_code=400, detail="isin is required")
    # item 3 (2026-08): buy/sell limits independent now, so a "Load 100
    # more" click on one side doesn't force-refetch the other. Raised the
    # per-side ceiling to 1000 (was a shared 100) to actually allow several
    # "load more" clicks -- see get_order_book()'s own clamp for the
    # matching backend-side ceiling.
    buy_limit = max(1, min(buy_limit, 1000))
    sell_limit = max(1, min(sell_limit, 1000))
    refdata = await _require_user_oracle_refdata(current_user["user_id"])

    async def fetch():
        try:
            data = await refdata.get_order_book(isin, buy_limit, sell_limit, include_stops)
        except Exception as e:
            raise HTTPException(status_code=502, detail=f"Order book query failed: {_clean_oracle_error(e)}")
        data["as_of"] = datetime.utcnow().isoformat()
        return data

    return await _market_view_cached(f"market_view:orderbook:{_cred_fp(refdata)}:{isin}:{buy_limit}:{sell_limit}:{include_stops}", fetch)


@router.get("/api/market/holders")
async def market_book_holders(isin: str = "", current_user: dict = Depends(get_current_user)):
    """Quantity still resting per client over the whole book (not only the rows the page shows), per side."""
    if not isin:
        raise HTTPException(status_code=400, detail="isin is required")
    isin = isin.strip()[:20]
    refdata = await _require_user_oracle_refdata(current_user["user_id"])

    async def fetch():
        try:
            return await refdata.get_book_holders(isin)
        except Exception as e:
            raise HTTPException(status_code=502, detail=f"Book holders query failed: {_clean_oracle_error(e)}")
    return await _market_view_cached(f"market_view:holders:{_cred_fp(refdata)}:{isin}", fetch, ttl_override=5)


@router.get("/api/market/orderrow")
async def market_order_row(
    table: str,
    rid: str,
    current_user: dict = Depends(get_current_user),
):
    """The full DB row behind one order-book line, with per-column metadata (order inspector)."""
    refdata = await _require_user_oracle_refdata(current_user["user_id"])
    try:
        return await refdata.get_order_row(table, rid)
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Order row query failed: {_clean_oracle_error(e)}")


# === WEBSOCKET STATUS ===

@router.get("/api/websocket/status")
async def websocket_status(current_user: dict = Depends(get_current_user)):
    user_id = current_user["user_id"]
    return {
        "user_id": user_id,
        "websocket_connected": str(user_id) in websocket_manager.connections,
        "total_connections": len(websocket_manager.connections)
    }
