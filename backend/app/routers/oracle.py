# ruff: noqa: F401
import os
import shutil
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
import re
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

from ws_manager import websocket_manager

router = APIRouter()


class _MainProxy:
    """Late-bound access to runtime objects owned by main.py (created at startup). Resolved at call time: no import cycle,
    and tests that monkeypatch `main.<name>` keep working."""
    def __getattr__(self, name):
        return getattr(sys.modules["main"], name)


_main = _MainProxy()

# ============================================================================
# GENERATE ORDERS TAB — Oracle reference data + batch order generation
# ============================================================================

# ============================================================================
# GENERATE ORDERS TAB — Oracle reference data (per-user, no shared state) +
# batch order generation
# ============================================================================

async def _get_user_oracle_creds(user_id: int) -> Optional[UserOracleCredentials]:
    """Loads this user's ACTIVE DB config (models.UserDbConfig, multi-set --
    a user can save several, exactly one marked active) and decrypts the
    password. Returns None if the user has no active config."""
    async with AsyncSessionLocal() as db:
        result = await db.execute(
            select(UserDbConfig).where(UserDbConfig.user_id == user_id, UserDbConfig.is_active == True)
        )
        cfg = result.scalar_one_or_none()
    if not cfg:
        return None
    try:
        password = settings.decrypt_password(cfg.db_password_encrypted)
    except Exception:
        password = ""
    try:
        from routers.hubconfig import _creds_from_fields   # lazy: hubconfig imports this module
        return _creds_from_fields(cfg, password)
    except ValueError as e:
        logger.warning(f"user {user_id}: active DB config is invalid: {e}")
        return None


def _clean_oracle_error(e: Exception) -> str:
    """
    python-oracledb's DatabaseError.__str__() renders as two lines, e.g.:
        ORA-28000: the account is locked
        Help: https://docs.oracle.com/error-help/db/ora-28000/
    The "Help:" line is a doc link meant for a developer reading a
    traceback, not something a trading-desk user needs inside an inline
    UI error banner. This keeps only the first line (the actual ORA-code
    and message) for anything shown to the user, while the full
    exception (Help line included) still goes to the server log via the
    normal `except Exception as e: logger.error(...)` pattern at each
    call site -- nothing is lost, it's just not duplicated into the API
    response.
    """
    return str(e).splitlines()[0].strip() if str(e) else str(e)


async def _require_user_oracle_refdata(user_id: int) -> BoundOracleRefData:
    creds = await _get_user_oracle_creds(user_id)
    if not creds:
        raise HTTPException(
            status_code=400,
            detail="No ACTIVE database configuration for your account — go to the "
                   "Configuration tab, add a Database Configuration, and mark it active."
        )
    return BoundOracleRefData(creds)


@router.get("/api/refdata/instruments")
async def refdata_search_instruments(search: str = "", current_user: dict = Depends(get_current_user)):
    refdata = await _require_user_oracle_refdata(current_user["user_id"])
    try:
        return {"instruments": await refdata.search_instruments(search)}
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Oracle query failed: {_clean_oracle_error(e)}")

@router.get("/api/refdata/instruments/{isin}")
async def refdata_get_instrument(isin: str, current_user: dict = Depends(get_current_user)):
    refdata = await _require_user_oracle_refdata(current_user["user_id"])
    try:
        instrument = await refdata.get_instrument(isin)
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Oracle query failed: {_clean_oracle_error(e)}")
    if not instrument:
        raise HTTPException(status_code=404, detail=f"Instrument {isin} not found")
    return instrument

@router.get("/api/refdata/brokers")
async def refdata_search_brokers(search: str = "", current_user: dict = Depends(get_current_user)):
    refdata = await _require_user_oracle_refdata(current_user["user_id"])
    try:
        return {"brokers": await refdata.search_brokers(search)}
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Oracle query failed: {_clean_oracle_error(e)}")

@router.get("/api/refdata/accounts")
async def refdata_search_accounts(search: str = "", current_user: dict = Depends(get_current_user)):
    refdata = await _require_user_oracle_refdata(current_user["user_id"])
    try:
        return {"accounts": await refdata.search_accounts(search)}
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Oracle query failed: {_clean_oracle_error(e)}")

@router.get("/api/refdata/instruments/full/all")
async def refdata_instruments_full(current_user: dict = Depends(get_current_user)):
    """Full instrument list, queried live with this user's own credentials
    -- there's no shared cache any more, so this is a direct Oracle query
    every time, scoped to whichever DB this user configured."""
    refdata = await _require_user_oracle_refdata(current_user["user_id"])
    try:
        return {"instruments": await refdata.search_instruments("", limit=0)}
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Oracle query failed: {_clean_oracle_error(e)}")

@router.get("/api/refdata/brokers/full/all")
async def refdata_brokers_full(current_user: dict = Depends(get_current_user)):
    """Full broker list, live, same rationale as instruments/full/all."""
    refdata = await _require_user_oracle_refdata(current_user["user_id"])
    try:
        return {"brokers": await refdata.search_brokers("", limit=0)}
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Oracle query failed: {_clean_oracle_error(e)}")

@router.get("/api/refdata/positions/search")
async def refdata_search_positions(search: str = "", current_user: dict = Depends(get_current_user)):
    """
    item 10 (2026-09): lightweight type-ahead search over NSC_TCCPOSITIONS
    (CISIN or NCPTEOMSB via LIKE) -- same debounced-search-box pattern as
    /api/refdata/instruments, added so Generate Orders' positions lookup
    can use the identical UI/logic as Market View's instrument search
    instead of its previous "load everything, filter client-side / type a
    raw WHERE clause" approach. That older approach (query_positions,
    just below) is left in place for the "Load from NSC_TCCPOSITIONS"
    power-user path -- this is purely additive.
    """
    refdata = await _require_user_oracle_refdata(current_user["user_id"])
    try:
        return {"positions": await refdata.search_positions(search)}
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Oracle query failed: {_clean_oracle_error(e)}")

@router.post("/api/refdata/positions/query")
async def refdata_query_positions(data: dict, current_user: dict = Depends(get_current_user)):
    """
    Unified NSC_TCCPOSITIONS query used by the Generate Orders "Positions &
    Accounts" panel, run with the CALLING USER's own Oracle credentials.
    Body: { "where_clause": "<user-typed WHERE fragment, or empty>",
    "limit": <int, optional, 0 or omitted = the server ceiling POSITIONS_MAX_LIMIT> }.
    `total_matching` is the number of rows returned, or, when the ceiling was hit (`capped`: true), a separate
    COUNT(*) of the filter. NSC_TCCPOSITIONS is live, so a manual count can differ slightly.
    """
    refdata = await _require_user_oracle_refdata(current_user["user_id"])
    where_clause = data.get("where_clause", "")
    filter_def = data.get("filter") if isinstance(data.get("filter"), dict) else None      # Visual Query Builder (preferred)
    limit = int(data.get("limit", 0) or 0)
    try:
        columnar = data.get("format") == "rows"
        query_result = await refdata.query_positions(where_clause, limit=limit, columnar=columnar, filter_def=filter_def)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Oracle query failed: {_clean_oracle_error(e)}")
    positions = query_result["rows"]
    # Millions of rows: build the JSON in a worker thread (orjson) and return the bytes as-is, instead of
    # FastAPI walking every dict with jsonable_encoder on the event loop (seconds of frozen WebSockets).
    body = await asyncio.to_thread(orjson.dumps, {
        ("rows" if columnar else "positions"): positions,
        "count": len(positions),
        "total_matching": query_result["total_matching"],
        "capped": bool(query_result.get("capped")),
    })
    return Response(content=body, media_type="application/json")

@router.get("/api/order-generator/distributions")
async def get_distribution_info(current_user: dict = Depends(get_current_user)):
    """Param names + tooltips per distribution, for the frontend to render
    the right inputs without hardcoding this list in JS."""
    return {"distributions": DISTRIBUTION_INFO}

def _spool_gc(max_age_s: int = 3600) -> None:
    """Remove spool files a crashed request left behind (called once when the module loads, i.e. at start-up)."""
    d = os.getenv("GEN_SPOOL_DIR", "")
    try:
        now = time.time()
        for n in os.listdir(d) if d and os.path.isdir(d) else []:
            p = os.path.join(d, n)
            if n.startswith("gen-") and now - os.path.getmtime(p) > max_age_s:
                os.unlink(p)
    except OSError:
        pass


_spool_gc()


@router.post("/api/order-generator/generate")
async def generate_orders_endpoint(spec: dict, current_user: dict = Depends(get_current_user)):
    """
    Generates a batch of SLE-0001 order messages per `spec` (see
    order_generator.generate_orders() docstring for the exact shape) and
    returns them as a downloadable text file — one order per line, each
    line = 362-byte admin data + the SLE app data.
    """
    refdata = await _require_user_oracle_refdata(current_user["user_id"])
    user_id = current_user["user_id"]

    # PERFORMANCE (2026-09, multi-user investigation): live progress over
    # the user's existing WebSocket while a large generation runs across
    # cpu_pool chunks (see order_generator.py's generate_orders() and
    # cpu_pool.py) -- purely a UI convenience mirroring the existing
    # bulk_send_progress pattern (see bulk_send_service.py); a failure to
    # deliver it must never fail the generation itself.
    async def _push_gen_progress(done: int, total: int):
        await websocket_manager.send_to_user(user_id, {
            "type": "order_generation_progress",
            "done": done,
            "total": total,
        })

    import tempfile
    from starlette.background import BackgroundTask
    from starlette.responses import StreamingResponse
    spool_dir = os.getenv("GEN_SPOOL_DIR", "")
    if not (spool_dir and os.path.isdir(spool_dir) and os.access(spool_dir, os.W_OK)):
        if spool_dir:
            logger.error("GEN_SPOOL_DIR=%s is not writable by the app user; falling back to the system temp dir "
                         "(in Docker that is a small in-memory /tmp). Fix the volume ownership (docker compose up -d spool-init).", spool_dir)
        spool_dir = None                      # dev / tests: fall back to the system temp dir
    # Pre-flight: refuse early, with the real numbers, instead of dying half-way with a bare "Errno 28".
    try:
        n_wanted = int(spec.get("n") or spec.get("count") or spec.get("num_orders") or 0)
    except (TypeError, ValueError):
        n_wanted = 0
    target = spool_dir or tempfile.gettempdir()
    try:
        free = shutil.disk_usage(target).free
        need = int(n_wanted * 700 * 1.1)      # ~600-700 bytes per order line + margin
        if n_wanted and need > free:
            raise HTTPException(status_code=507, detail=(
                f"Not enough space to build {n_wanted:,} orders: about {need // 2**20:,} MB are needed but only "
                f"{free // 2**20:,} MB are free in {target}. "
                + ("That folder is the in-memory temp area - the spool volume is not writable (run: docker compose up -d spool-init)." if not spool_dir else
                   "Free space on the Docker data disk or generate fewer orders.")))
    except OSError:
        pass
    fd, spool_path = tempfile.mkstemp(prefix="gen-", suffix=".txt", dir=spool_dir)
    out = os.fdopen(fd, "wb", buffering=1 << 20)
    produced = [0]

    def _write(chunk_lines):
        out.write(("\n".join(chunk_lines) + "\n").encode())
        produced[0] += len(chunk_lines)

    async def _sink(chunk_lines):             # disk write off the event loop; memory stays at one chunk
        await asyncio.to_thread(_write, chunk_lines)

    def _append_file(path):                   # a chunk the Go workers already encoded: append it as is
        n = 0
        with open(path, "rb") as src:
            while True:
                buf = src.read(1 << 20)
                if not buf:
                    break
                n += buf.count(b"\n")
                out.write(buf)
        os.unlink(path)
        produced[0] += n
        return n

    async def _file_sink(path):
        return await asyncio.to_thread(_append_file, path)

    def _drop():
        try:
            os.unlink(spool_path)
        except OSError:
            pass

    try:
        try:
            _lines, warnings = await generate_orders_impl(spec, refdata, progress_cb=_push_gen_progress, line_sink=_sink, file_sink=_file_sink)
        finally:
            out.close()
    except Exception as e:
        _drop()
        logger.error(f"Order generation failed: {e}", exc_info=True)
        raise HTTPException(status_code=400, detail=f"Generation failed: {e}")

    filename_base = re.sub(r'[^\w.\- ]+', '_', (spec.get("filename", "generated_orders") or "").strip()) or "generated_orders"
    timestamp = datetime.utcnow().strftime("%Y%m%d_%H%M%S")
    filename = f"{filename_base}_{timestamp}.txt"
    size = os.path.getsize(spool_path)

    def _chunks():
        with open(spool_path, "rb") as f:
            while True:
                b = f.read(1 << 20)
                if not b:
                    break
                yield b

    # the warnings header is capped: a very large header is itself a reason nginx answers 502 ("upstream sent too big header")
    warn_json = json.dumps([str(w)[:300] for w in warnings[:20]])
    response = StreamingResponse(_chunks(), media_type="text/plain", background=BackgroundTask(_drop))
    response.headers["Content-Length"] = str(size)
    from workspace.store import disposition
    response.headers["Content-Disposition"] = disposition("attachment", filename)      # a Persian file name must not turn into a 500
    response.headers["X-Generation-Warnings"] = warn_json.encode("ascii", "backslashreplace").decode()
    response.headers["X-Generated-Count"] = str(produced[0])
    return response


