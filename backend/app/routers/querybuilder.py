"""HTTP API of the Visual Oracle Query Builder (see query_builder.py for the engine).

Every route uses the caller's own ACTIVE database configuration (the read-only Oracle account set in the Configuration tab) and a
server-side profile that decides which tables, columns and joins the calling module may use. The browser never sends SQL.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

import query_builder as Q
from auth import get_current_user

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/qb", tags=["query-builder"])

_running: Dict[int, int] = {}
MAX_CONCURRENT_PER_USER = 3


async def _creds(user: dict):
    from routers.oracle import _get_user_oracle_creds
    c = await _get_user_oracle_creds(user["user_id"])
    if c is None:
        raise HTTPException(400, "No ACTIVE database configuration for your account: add one in the Configuration tab and mark it active.")
    return c


def _err(e: Exception) -> HTTPException:
    if isinstance(e, HTTPException):
        return e
    if isinstance(e, Q.QbError):
        return HTTPException(400, str(e))
    msg = (str(e).splitlines() or [""])[0].strip() or e.__class__.__name__
    if "DPY-4024" in msg or "ORA-03156" in msg or "call timeout" in msg.lower():
        return HTTPException(504, "The query took too long and was cancelled. Add a condition that narrows it down, or lower the row limit.")
    try:
        from routers.oracle import _clean_oracle_error
        msg = _clean_oracle_error(e) or msg
    except Exception:
        pass
    return HTTPException(502, f"Oracle: {msg}")


def _profile(name: Optional[str]) -> Q.Profile:
    try:
        return Q.profile(name)
    except Q.QbError as e:
        raise HTTPException(400, str(e))


@router.get("/profile")
async def get_profile(profile: str = Query("general", max_length=40), user=Depends(get_current_user)):
    p = _profile(profile)
    return {"name": p.name, "tables": list(p.tables) if p.tables else None, "multi_table": p.multi_table, "joins": p.joins,
            "max_rows": min(p.max_rows, Q.HARD_ROW_CAP),
            "operators": {k: Q.operators_for(k) for k in ("number", "text", "date", "datetime", "other")}}


@router.get("/tables")
async def tables(q: str = Query("", max_length=80), profile: str = Query("general", max_length=40), user=Depends(get_current_user)):
    p = _profile(profile)
    if p.tables is None and len(q.strip()) < 2:
        raise HTTPException(400, "type at least 2 characters of the table name")
    try:
        return {"tables": await Q.find_tables(await _creds(user), q, p)}
    except Exception as e:
        raise _err(e)


@router.get("/columns")
async def columns(table: str = Query(..., max_length=130), profile: str = Query("general", max_length=40), user=Depends(get_current_user)):
    p = _profile(profile)
    try:
        t = await Q.table_meta(await _creds(user), table)
        if not p.allows_table(t):
            raise Q.QbError(f"table {t.name} is not available")
        cols = [{"name": c.name, "type": c.data_type, "kind": c.kind, "nullable": c.nullable, "comment": c.comment, "operators": Q.operators_for(c.kind)}
                for c in t.columns.values() if p.allows_column(t, c.name)]
        return {"owner": t.owner, "name": t.name, "full": t.full, "columns": cols}
    except Exception as e:
        raise _err(e)


@router.get("/relations")
async def relations(tables: str = Query(..., max_length=800), profile: str = Query("general", max_length=40), user=Depends(get_current_user)):
    """Relationships the builder may join along, between the given tables (comma-separated)."""
    p = _profile(profile)
    if not p.joins:
        return {"relations": []}
    try:
        creds = await _creds(user)
        tabs = [await Q.table_meta(creds, n) for n in [x for x in tables.split(",") if x.strip()][:Q.MAX_TABLES]]
        rels = await Q.relations_for(creds, tabs)
        return {"relations": [{"name": r.name, "left": r.left, "left_columns": list(r.left_cols), "right": r.right, "right_columns": list(r.right_cols),
                               "source": r.source} for r in rels]}
    except Exception as e:
        raise _err(e)


@router.get("/values")
async def values(table: str = Query(..., max_length=130), column: str = Query(..., max_length=128), q: str = Query("", max_length=60),
                 profile: str = Query("general", max_length=40), user=Depends(get_current_user)):
    p = _profile(profile)
    try:
        return {"values": await Q.distinct_values(await _creds(user), table, column, p, q.strip())}
    except Exception as e:
        raise _err(e)


class ExecuteIn(BaseModel):
    profile: str = Field("general", max_length=40)
    definition: Dict[str, Any]
    count: bool = False
    timeout_ms: Optional[int] = Field(default=None, ge=1000, le=120000)


@router.post("/execute")
async def execute(body: ExecuteIn, user=Depends(get_current_user)):
    p = _profile(body.profile)
    uid = user["user_id"]
    if _running.get(uid, 0) >= MAX_CONCURRENT_PER_USER:
        raise HTTPException(429, "Too many queries running at once: wait for one to finish")
    _running[uid] = _running.get(uid, 0) + 1
    try:
        res = await Q.execute(await _creds(user), body.definition, p, want_count=body.count, timeout_ms=body.timeout_ms)
        logger.info("qb execute user=%s profile=%s %s rows=%s %.0fms", user.get("username"), p.name, Q.describe(body.definition), res["row_count"], res["duration_ms"])
        return res
    except asyncio.CancelledError:          # the browser went away (Cancel): nothing to answer
        raise
    except Exception as e:
        raise _err(e)
    finally:
        _running[uid] = max(0, _running.get(uid, 1) - 1)


@router.post("/preview")
async def preview(body: ExecuteIn, user=Depends(get_current_user)):
    """The SQL the definition becomes (with :p1 placeholders and their values), without running it."""
    p = _profile(body.profile)
    try:
        creds = await _creds(user)
        cat = await Q.catalog_for(creds, body.definition)
        tabs = list({id(t): t for t in cat.values()}.values())
        rels = await Q.relations_for(creds, tabs) if len(tabs) > 1 else []
        b = Q.build_select(body.definition, cat, rels, p)
        return {"sql": b.sql, "binds": {k: Q._json(v) for k, v in b.binds.items()}, "columns": b.columns}
    except Exception as e:
        raise _err(e)
