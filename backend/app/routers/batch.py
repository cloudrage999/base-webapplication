# ruff: noqa: F401, E402
"""Batch files (upload, restamp, slice, select) and the market-day replay.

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

async def _ingest_batch(user_id: int, hub_name: str, filename: str, blocks) -> dict:
    """Streaming, chunked ingest shared by both upload endpoints. `blocks` is an async iterator of byte blocks. Lines are split
    incrementally and written to Redis in BATCH_CHUNK-line chunks (compressed, see session_manager), yielding to the event loop
    between blocks -- a multi-million-line file never freezes this process (which also hosts every hub session) and never sits in
    memory or in a temp file as a whole."""
    import numpy as np
    import msgindex as X
    sm = _main.session_manager
    await sm.begin_batch_file(user_id, hub_name)
    cs = sm.BATCH_CHUNK
    buf: list = []
    ids_buf = np.zeros(0, np.uint8)          # type id / time of day of the lines in `buf` (see msgindex.py)
    ts_buf = np.zeros(0, np.uint32)
    lay = None
    table = X.TypeTable()
    table.unknown = 0
    t_first = t_last = None
    nchunks = 0
    total = 0
    received = 0
    tail = b""

    async def flush(force=False):
        nonlocal buf, ids_buf, ts_buf, nchunks
        while len(buf) >= cs or (force and buf):
            part, buf = buf[:cs], buf[cs:]
            n = len(part)
            aux = sm.pack_aux(ids_buf[:n], ts_buf[:n])
            ids_buf, ts_buf = ids_buf[n:], ts_buf[n:]
            await sm.append_batch_chunk(user_id, hub_name, nchunks, part, aux)
            nchunks += 1

    async def classify(lines):
        """Type and time every new line off the event loop; the arrays stay aligned with `buf`."""
        nonlocal lay, ids_buf, ts_buf, t_first, t_last
        if lay is None:
            lay = X.detect_layout(lines[:600])
        ids, ts = await asyncio.to_thread(X.process_block, lines, lay, table)
        ids_buf = np.concatenate((ids_buf, ids)); ts_buf = np.concatenate((ts_buf, ts))
        ok = ts[ts != X.NONE_T]
        if len(ok):
            if t_first is None:
                t_first = int(ok[0])
            t_last = int(ok[-1])

    async def abandon():
        try:
            await sm.redis.delete(*[sm._bk(user_id, hub_name, f":c{i}") for i in range(nchunks)] or [sm._bk(user_id, hub_name, ":c0")])
            await sm.redis.delete(*[sm._bk(user_id, hub_name, f":t{i}") for i in range(nchunks)] or [sm._bk(user_id, hub_name, ":t0")])
        except Exception:
            pass

    try:
        async for block in blocks:
            if not block:
                continue
            received += len(block)
            if received > _main.BATCH_MAX_BYTES:
                raise HTTPException(status_code=413, detail=f"File is larger than BATCH_MAX_BYTES ({_main.BATCH_MAX_BYTES // 1024 ** 3} GB).")
            # Normalize line endings only -- do NOT strip() line content (the 362-char admin prefix uses significant leading spaces).
            data = (tail + block).replace(b"\r\n", b"\n").replace(b"\r", b"\n")
            parts = data.split(b"\n")
            tail = parts.pop()
            lines = [p.decode("utf-8") for p in parts if p]
            total += len(lines)
            if lines:
                await classify(lines)
            buf.extend(lines)
            await flush()
            await asyncio.sleep(0)
        if tail:
            t = tail.replace(b"\r", b"")
            if t:
                one = [t.decode("utf-8")]
                await classify(one)
                buf.append(one[0]); total += 1
        await flush(force=True)
        times = None
        if t_first is not None:
            times = {"first_ms": t_first, "last_ms": t_last, "source": "line stamp" if (lay and lay.stamp) else "message times"}
        await sm.finish_batch_file(user_id, hub_name, filename, total, nchunks, 0,
                                   {"typed": 1, "types": table.items, "unknown": table.unknown, "vlayout": lay.doc() if lay else None, "times": times})
    except HTTPException:
        await abandon()
        raise
    except UnicodeDecodeError:
        await abandon()
        raise HTTPException(status_code=400, detail="The file is not valid UTF-8 text.")
    except Exception as e:
        await abandon()
        if "OOM" in str(e) or "maxmemory" in str(e).lower():
            raise HTTPException(status_code=507, detail="Redis is full: this file does not fit in REDIS_MAXMEMORY (docker/.env). Raise it, or load a smaller file.")
        raise
    return {"success": True, "filename": filename, "total_orders": total, "bytes": received}


async def _multipart_blocks(file: UploadFile):
    while True:
        block = await file.read(1 << 20)
        if not block:
            return
        yield block


@router.post("/api/batch/upload")
async def upload_batch_file(file: UploadFile, hub_name: str, current_user: dict = Depends(get_current_user)):
    """Multipart upload (small/medium files). Big files use /api/batch/upload_raw, which needs no temp file."""
    return await _ingest_batch(current_user["user_id"], hub_name, file.filename, _multipart_blocks(file))


@router.post("/api/batch/upload_raw")
async def upload_batch_raw(request: Request, hub_name: str, filename: str = "orders.txt", current_user: dict = Depends(get_current_user)):
    """Raw-body upload for very large files: the browser sends the File itself as the request body (streamed from disk, no
    FormData, no multipart parsing, no spool file on this server)."""
    async def blocks():
        pend, size = [], 0                       # the ASGI server hands over ~64 KB pieces; work in ~1 MiB blocks
        async for b in request.stream():
            pend.append(b); size += len(b)
            if size >= (1 << 20):
                yield b"".join(pend); pend, size = [], 0
        if pend:
            yield b"".join(pend)
    return await _ingest_batch(current_user["user_id"], hub_name, filename[:255], blocks())


_restamp_jobs: Dict[tuple, dict] = {}


@router.post("/api/batch/restamp")
async def restamp_batch_start(data: dict, current_user: dict = Depends(get_current_user)):
    """Re-stamp every 0001/0002 line of the STORED file (for files too big for the browser). Body: {hub_name, date: YYYYMMDD, datetime: YYYYMMDDHHMMSS}.
    Runs in the background; poll /api/batch/restamp/status."""
    import re as _re
    hub_name = data.get("hub_name")
    date_s, dt_s = str(data.get("date") or ""), str(data.get("datetime") or "")
    if not hub_name or not _re.fullmatch(r"\d{8}", date_s) or not _re.fullmatch(r"\d{14}", dt_s):
        raise HTTPException(status_code=400, detail="hub_name, date (YYYYMMDD) and datetime (YYYYMMDDHHMMSS) required")
    uid = current_user["user_id"]
    key = (uid, hub_name)
    cur = _restamp_jobs.get(key)
    if cur and cur["status"] == "running":
        raise HTTPException(status_code=409, detail="A re-stamp is already running for this file.")
    if not await _main.session_manager.get_batch_meta(uid, hub_name):
        raise HTTPException(status_code=404, detail="No batch file stored for this hub.")
    job = {"status": "running", "done": 0, "total": 0, "patched": 0, "skipped": 0, "error": None}
    _restamp_jobs[key] = job

    def prog(done, total):
        job["done"], job["total"] = done, total

    async def run():
        try:
            r = await _main.session_manager.restamp_batch(uid, hub_name, date_s, dt_s, prog, bool(data.get("preserve")))
            job.update(r); job["status"] = "done"
        except Exception as e:   # noqa: BLE001
            job["status"] = "error"; job["error"] = str(e)
    asyncio.create_task(run())
    return {"started": True}


@router.get("/api/batch/restamp/status")
async def restamp_batch_status(hub_name: str, current_user: dict = Depends(get_current_user)):
    return _restamp_jobs.get((current_user["user_id"], hub_name)) or {"status": "none"}

@router.get("/api/batch/slice")
async def batch_slice(hub_name: str, start: int = 0, count: int = 200, current_user: dict = Depends(get_current_user)):
    count = max(0, min(count, 5000))
    start = max(0, min(start, 2 ** 53))            # a value beyond 64 bits made the Redis call raise (500)
    lines = await _main.session_manager.get_batch_slice(current_user["user_id"], hub_name, start, count)
    return {"start": start, "orders": lines}

@router.get("/api/batch/types")
async def batch_types(hub_name: str, current_user: dict = Depends(get_current_user)):
    """Which kinds of message the stored file holds (SLE 0001, RLC M1, unknown, ...), how many of each, and which are selected now."""
    r = await _main.session_manager.batch_types(current_user["user_id"], hub_name)
    if r is None:
        raise HTTPException(status_code=404, detail="No batch file stored for this hub.")
    return r


@router.post("/api/batch/select")
async def batch_select(data: dict, current_user: dict = Depends(get_current_user)):
    """Body {hub_name, ids: [type ids] | null}. From now on the file is the selected message types only: its line count, slices,
    index, resets and sends all work on those lines. null = the whole file again."""
    hub_name, ids = data.get("hub_name"), data.get("ids")
    if not hub_name or (ids is not None and not isinstance(ids, list)):
        raise HTTPException(status_code=400, detail="hub_name and ids (a list, or null) required")
    if ids is not None and not ids:
        raise HTTPException(status_code=400, detail="Choose at least one message type.")
    try:
        return await _main.session_manager.select_batch_types(current_user["user_id"], hub_name, ids)
    except ValueError as e:
        raise HTTPException(status_code=409, detail=str(e))


@router.post("/api/batch/rebind")
async def batch_rebind(data: dict, current_user: dict = Depends(get_current_user)):
    """Body {from_hub, to_hub}: a file loaded before a hub was connected is kept under a staging name; this moves it to the hub."""
    a, b = data.get("from_hub"), data.get("to_hub")
    if not a or not b:
        raise HTTPException(status_code=400, detail="from_hub and to_hub required")
    ok = await _main.session_manager.rebind_batch(current_user["user_id"], a, b)
    if not ok:
        raise HTTPException(status_code=404, detail="No batch file stored under that name.")
    return {"status": "moved"}


@router.get("/api/market-day/info")
async def market_day_info(hub_name: str, current_user: dict = Depends(get_current_user)):
    import marketday
    meta = await _main.session_manager.get_batch_meta(current_user["user_id"], hub_name, raw=True)
    return {**marketday.info(meta), "job": marketday.status(current_user["user_id"], hub_name)}


@router.post("/api/market-day/start")
async def market_day_start(data: dict, current_user: dict = Depends(get_current_user)):
    """Body {hub_name, speed (default 1), max_gap_s (default 60), prefix}. Sends the stored file (or its selected message types) to the hub
    at the time differences the lines have in the file."""
    import marketday
    hub = data.get("hub_name")
    if not hub:
        raise HTTPException(status_code=400, detail="hub_name required")
    r = await marketday.start(_main.session_manager, current_user["user_id"], hub, float(data.get("speed") or 1), float(data.get("max_gap_s") or 60), max(int(data.get("prefix") or 0), 0))
    if "error" in r:
        code = {"already_running": 409, "no_file": 404, "no_times": 400}.get(r["error"], 400)
        msg = {"no_times": "No order times were found in this file, so there is nothing to pace the replay by.", "no_file": "No file stored for this hub."}.get(r["error"], r["error"])
        raise HTTPException(status_code=code, detail=msg)
    return r


@router.get("/api/market-day/status")
async def market_day_status(hub_name: str, current_user: dict = Depends(get_current_user)):
    import marketday
    return {"job": marketday.status(current_user["user_id"], hub_name)}


@router.post("/api/market-day/speed")
async def market_day_speed(data: dict, current_user: dict = Depends(get_current_user)):
    import marketday
    return {"ok": marketday.set_speed(current_user["user_id"], data.get("hub_name") or "", float(data.get("speed") or 0))}


@router.post("/api/market-day/stop")
async def market_day_stop(data: dict, current_user: dict = Depends(get_current_user)):
    import marketday
    return {"ok": marketday.stop(current_user["user_id"], data.get("hub_name") or "")}


@router.get("/api/batch/meta")
async def batch_meta(hub_name: str, current_user: dict = Depends(get_current_user)):
    m = await _main.session_manager.get_batch_meta(current_user["user_id"], hub_name)
    if not m:
        return {"error": "No batch file found"}
    m.pop("orders", None)
    return m

@router.post("/api/batch/update-index")
async def update_batch_index(data: dict, current_user: dict = Depends(get_current_user)):
    hub_name = data.get("hub_name")
    new_index = data.get("index")
    if not hub_name or new_index is None:
        raise HTTPException(status_code=400, detail="hub_name and index required")
    await _main.session_manager.update_batch_index(current_user["user_id"], hub_name, new_index)
    return {"success": True}

@router.get("/api/batch/restore")
async def restore_batch_file(hub_name: str, current_user: dict = Depends(get_current_user)):
    batch_data = await _main.session_manager.get_batch_file(current_user["user_id"], hub_name, max_orders=_main.RESTORE_MAX_ORDERS)
    if not batch_data:
        return {"error": "No batch file found"}
    return batch_data


# === WEBSOCKET ===
