"""HTTP API of Design Scenarios (/api/scenarios/...).  Available to every logged-in user; scenarios are private
to their owner unless shared (then readable and runnable by everyone, editable by the owner and admins)."""
from __future__ import annotations

import asyncio
import base64
import functools
import json
import os
import logging
import secrets
import zlib
from typing import Any, Dict, List, Optional

import numpy as np
from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field

from auth import get_current_user
from . import analysis, dbcheck, engine as E, runner
from . import viewdata as VD
from .fields import DEFAULT_IGNORED, OrderFields, RESPONSE_TYPES, REQ_TYPES, RT_LABEL, canon, display_value, field_catalog, field_span, parse_expected
from .store import DuplicateScenarioName
from .fields import response_fields
from .runner import ScnError, Service

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/scenarios")
# reports are HTML served from the app's own origin: no script may ever run in them, whatever a scenario name contains
_REPORT_CSP = {"Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; img-src data:; font-src data:", "X-Content-Type-Options": "nosniff"}
# The one endpoint here that every open tab polls (twice a second): main.py registers it ahead of everything else,
# so it does not wait behind the other routes (routes are matched in registration order).
hot_router = APIRouter(prefix="/api/scenarios")

_svc: Optional[Service] = None
_history_fn = None          # async (user_id, hub_name, limit, offset) -> list of order records (Redis)
_redis_fn = None            # () -> redis client


def init(service: Service, history_fn=None, redis_fn=None) -> None:
    global _svc, _history_fn, _redis_fn
    _svc, _history_fn, _redis_fn = service, history_fn, redis_fn


def S() -> Service:
    if _svc is None:
        raise HTTPException(503, "Design Scenarios is not available (database not ready)")
    return _svc


from sqlalchemy.exc import DBAPIError as _DBAPIError, DataError as _DataError, OperationalError as _OperationalError, InterfaceError as _InterfaceError


def _wrap(fn):
    @functools.wraps(fn)       # FastAPI reads the wrapped signature (parameters, dependencies)
    async def inner(*a, **k):
        try:
            return await fn(*a, **k)
        except ScnError as e:
            raise HTTPException(e.status, e.detail)
        except KeyError as e:
            raise HTTPException(404, str(e).strip("'\""))
        except ValueError as e:
            raise HTTPException(400, str(e))
        except HTTPException:
            raise
        except _DBAPIError as e:        # out-of-range id / NUL byte = the caller's input (422); a restarting database = 503 via the app handler
            if isinstance(e, (_OperationalError, _InterfaceError)):
                raise
            orig = getattr(e, "orig", None)
            code = str(getattr(orig, "sqlstate", "") or getattr(getattr(orig, "__cause__", None), "sqlstate", "") or "")
            if isinstance(e, _DataError) or code.startswith("22"):
                raise HTTPException(422, "A parameter is out of range or contains characters that cannot be stored.")
            logger.exception("scenario endpoint %s failed", fn.__name__)
            raise HTTPException(500, f"{fn.__name__} failed: database error")
        except Exception as e:          # a bug or odd stored data: keep the cause in the log and in the message
            logger.exception("scenario endpoint %s failed", fn.__name__)
            raise HTTPException(500, f"{fn.__name__} failed: {type(e).__name__}: {str(e)[:300]}")
    return inner


def _strip_times(o):
    """The per-order send times of a timed scenario (options.order_ms_z) are only for the runner: the API tells how many there are instead."""
    if isinstance(o, dict):
        if "order_ms_z" in o:
            o = {k: v for k, v in o.items() if k != "order_ms_z"}
            o["timed_orders"] = True
        return {k: _strip_times(v) for k, v in o.items()}
    if isinstance(o, list):
        return [_strip_times(v) for v in o]
    return o


def _pub(d: dict) -> dict:
    return _strip_times(json.loads(json.dumps(d, default=str)))


# ------------------------------------------------------------------------------------------------ models
class CohortIn(BaseModel):
    name: Optional[str] = None
    messages: Optional[List[str]] = None
    keep_index: Optional[int] = None
    recipe: Optional[dict] = None
    seed: Optional[int] = None
    source: str = "manual"
    notes: str = ""


class DbTryIn(BaseModel):
    query: Optional[str] = None
    table: Optional[str] = None
    column: Optional[str] = None
    key_column: Optional[str] = None
    key_value: Optional[str] = None
    where: Optional[str] = None
    filter: Optional[Dict[str, Any]] = None            # Visual Query Builder conditions (preferred over a typed WHERE)
    where_text: Optional[str] = None


class VersionIn(BaseModel):
    cohorts: List[CohortIn]
    rules: Optional[List[dict]] = None
    policy: Optional[Dict[str, dict]] = None
    options: Optional[dict] = None
    note: str = ""


class ScenarioIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = ""
    shared: bool = False


class ScenarioPatch(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=120)
    description: Optional[str] = None
    shared: Optional[bool] = None
    base_run_id: Optional[str] = None       # "" clears the scenario's default base run


class RunPatch(BaseModel):
    name: Optional[str] = Field(default=None, max_length=160)
    description: Optional[str] = None
    base_run_id: Optional[str] = None       # "" clears


class ExpectedIn(BaseModel):
    default: Optional[str] = None
    cohorts: Dict[str, str] = {}
    ranges: List[list] = []
    # the three below are kept as they are stored when the caller leaves them out (None); an empty value clears them
    types: Optional[Dict[str, dict]] = None
    order_fields: Optional[Dict[str, list]] = None
    db: Optional[List[dict]] = None
    waits: Optional[Dict[str, float]] = None      # seconds to wait after sending an order (position -> seconds), before the database values are read


class RunIn(BaseModel):
    version: Optional[int] = None
    target: str = "sim-clean"
    hub_name: Optional[str] = None
    build_label: str = ""
    purpose: str = "design"
    options: Optional[dict] = None
    name: str = ""
    description: str = ""


class RepeatIn(RunIn):
    count: int = 3
    pause_s: float = 0.0


class ManualIn(BaseModel):
    state: Optional[str] = None      # pass | fail | review | null (clear)
    cohort: Optional[int] = None     # null = the whole run
    note: str = ""


class CaptureIn(BaseModel):
    hub_name: str
    name: str = Field(min_length=1, max_length=120)
    description: str = ""
    max_minutes: Optional[int] = Field(default=None, ge=1, le=1440)     # shorten the admin limit for this recording
    tz_offset_min: Optional[int] = Field(default=None, ge=-840, le=840)  # the browser's UTC offset: captures are labelled in the user's time


class MarkerIn(BaseModel):
    kind: str = Field(pattern="^(file|send|note)$")
    label: str = Field(default="", max_length=200)
    count: Optional[int] = Field(default=None, ge=0, le=100_000_000)


class GroupIn(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=120)
    description: Optional[str] = None
    scenario_ids: Optional[List[int]] = None        # ordered; the order is the run order
    run_ids: Optional[List[str]] = None             # ordered runs (of any scenario); wins over scenario_ids when given
    shared: Optional[bool] = None


class GroupRunIn(BaseModel):
    target: str = "hub"
    hub_name: Optional[str] = None
    build_label: str = ""
    reset_mode: str = "none"
    options: Optional[dict] = None


class BaselineIn(BaseModel):
    run_id: str
    run2_id: Optional[str] = None
    reason: str
    version: Optional[int] = None
    allow_uncertified: bool = False
    known_issue: Optional[dict] = None


class CampaignIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    scenario_ids: List[int]
    run_ids: Optional[List[str]] = None             # when given: one per entry, the run whose version is replayed
    build_label: str = ""
    target: str = "sim-clean"
    hub_name: Optional[str] = None
    reset_mode: str = "manual"
    options: Optional[dict] = None


class PromoteIn(BaseModel):
    hub_name: str
    order_ids: Optional[List[str]] = None
    limit: int = Field(default=1000, ge=1, le=200000)
    name: str = "Promoted from Orders"


class PromoteAdd(BaseModel):
    token: str
    accept: List[str] = []           # proposal ids the user ticked
    name: Optional[str] = None


# ------------------------------------------------------------------------------------------------ meta
@router.get("/status")
@_wrap
async def status(user: dict = Depends(get_current_user)):
    return {"targets": list(runner.TARGETS), "max_orders": runner.MAX_ORDERS, "keep_runs": runner.KEEP_RUNS,
            "quiet_s": runner.DEFAULT_QUIET_S, "reset_hook": bool(runner.RESET_HOOK_URL), "engine": E.ENGINE_VERSION,
            "message_types": ["0172", "0105", "0144", "0147", "0182"], "states": E.STATE_NAMES}


@router.post("/selftest")
@_wrap
async def selftest(user: dict = Depends(get_current_user)):
    """Proves the engine detects exactly the differences a mutated hub introduces (no hub, no database)."""
    from .selftest import run_selftest
    return await asyncio.get_running_loop().run_in_executor(None, run_selftest)


# ------------------------------------------------------------------------------------------------ scenarios
@router.get("")
@_wrap
async def list_scenarios(user: dict = Depends(get_current_user)):
    return {"scenarios": _pub({"x": await S().store.list_scenarios(user["user_id"], user["role"] == "admin")})["x"]}


@router.post("", status_code=201)
@_wrap
async def create_scenario(body: ScenarioIn, user: dict = Depends(get_current_user)):
    try:
        sc = await S().store.create_scenario(user["user_id"], user["username"], body.name.strip(), body.description)
    except DuplicateScenarioName:
        raise ScnError(409, "You already have a scenario with that name")
    if body.shared:
        await S().store.update_scenario(sc["id"], shared=True)
    return _pub(sc)


@router.get("/{sid:int}")
@_wrap
async def get_scenario(sid: int, user: dict = Depends(get_current_user)):
    sc = await S().scenario_for(sid, user)
    out = dict(sc)
    out["can_edit"] = S().can_edit(sc, user)
    out["version"] = await S().store.get_version(sid, sc["current_version"]) if sc["current_version"] else None
    out["baseline"] = await S().store.active_baseline(sid)
    return _pub(out)


@router.patch("/{sid:int}")
@_wrap
async def patch_scenario(sid: int, body: ScenarioPatch, user: dict = Depends(get_current_user)):
    await S().scenario_for(sid, user, edit=True)
    f = {k: v for k, v in body.model_dump().items() if v is not None and k != "base_run_id"}
    if body.base_run_id is not None:
        f["base_run_id"] = await _check_base(body.base_run_id, user, sid)
    if "name" in f:
        f["name"] = f["name"].strip()
    try:
        await S().store.update_scenario(sid, **f)
    except DuplicateScenarioName:
        raise ScnError(409, "You already have a scenario with that name")
    return {"ok": True}


async def _check_base(rid: str, user: dict, sid: Optional[int] = None) -> Optional[str]:
    """A base run must be a finished run the user may see; it may not be the run itself or one of its own descendants."""
    if not rid:
        return None
    b, _ = await _run_for(rid, user)
    if b["status"] != "done":
        raise ScnError(409, "A base run must be a finished run")
    return rid


@router.get("/{sid:int}/details")
@_wrap
async def scenario_details(sid: int, user: dict = Depends(get_current_user)):
    """Everything the Details dialog shows: counts, hub it was captured on, versions, base and who uses it as a base."""
    sc = await S().scenario_for(sid, user)
    facts = await S().store.scenario_facts(sid)
    ver = await S().store.get_version(sid, sc["current_version"]) if sc["current_version"] else None
    spec = (ver or {}).get("spec") or {}
    cohorts = [{"name": c.get("name"), "count": c.get("count"), "source": c.get("source")} for c in spec.get("cohorts") or []]
    base = None
    if sc.get("base_run_id"):
        br = await S().store.get_run(sc["base_run_id"])
        if br:
            bs = await S().store.get_scenario(br["scenario_id"])
            base = {"run_id": br["id"], "run_name": br["name"], "scenario_id": br["scenario_id"], "scenario_name": bs["name"] if bs else "?", "hub": br["hub_name"]}
    exp = await S().store.get_expected(sid, sc["current_version"]) if sc["current_version"] else None
    out = {"id": sid, "name": sc["name"], "description": sc["description"], "owner": sc["owner_name"], "shared": sc["shared"],
           "created_at": sc["created_at"], "updated_at": sc["updated_at"], "version": sc["current_version"],
           "orders": (ver or {}).get("order_count"), "cohorts": cohorts, "rules": len(spec.get("rules") or []), "base": base,
           "expected": bool(exp), **facts}
    z = (spec.get("options") or {}).get("order_ms_z")
    if z:                                    # a loaded file with its own order times: it can be replayed live, at its own pace
        try:
            tt = VD.unpack_times(z)
            gap = float((spec.get("options") or {}).get("max_gap_s", 60)) * 1000.0
            out["live_seconds"] = round(float(np.minimum(np.diff(tt, prepend=tt[0]), gap).sum()) / 1000.0, 1)
        except Exception:
            pass
    return _pub(out)


def _exp_ctx_n(ver: dict) -> tuple:
    spec = ver["spec"]
    return int(ver["order_count"]), len(spec.get("cohorts") or [])


@router.get("/{sid:int}/expected")
@_wrap
async def get_expected(sid: int, user: dict = Depends(get_current_user)):
    sc = await S().scenario_for(sid, user)
    if not sc["current_version"]:
        return {"version": 0, "expected": None, "counts": None, "orders": 0, "cohorts": []}
    d = await S().store.get_expected(sid, sc["current_version"])
    ctx = await analysis.load_ctx(S().store, sid, sc["current_version"])
    arr = E.expected_array(d, ctx.table)
    tc = {rt: int((ctx.table.mtype == E.RT_CODE[rt]).sum()) for rt in E.REQ_TYPES}
    return {"version": sc["current_version"], "expected": d, "counts": E.expected_counts(arr), "orders": ctx.table.n, "type_counts": tc,
            "cohorts": [{"name": c.get("name"), "count": c.get("count")} for c in ctx.spec.get("cohorts") or []]}


@router.put("/{sid:int}/expected")
@_wrap
async def put_expected(sid: int, body: ExpectedIn, user: dict = Depends(get_current_user)):
    """Set what each order is expected to do: default / per cohort / ranges of positions, pass (0172) or fail (0144/0147)."""
    sc = await S().scenario_for(sid, user, edit=True)
    ver = await S().store.get_version(sid, sc["current_version"])
    n, nc = _exp_ctx_n(ver)
    old = await S().store.get_expected(sid, sc["current_version"]) or {}
    raw = body.model_dump()
    for k in ("default", "cohorts", "ranges"):         # whatever the caller leaves out stays as stored (the Extras tab saves only its own part)
        if k not in body.model_fields_set:
            raw[k] = old.get(k) or ({} if k == "cohorts" else [] if k == "ranges" else None)
    for k in ("types", "order_fields", "db", "waits"):
        if raw.get(k) is None:
            raw[k] = old.get(k)
    try:
        d = E.validate_expected(raw, n, nc)
    except (ValueError, TypeError, IndexError, KeyError) as e:
        raise ScnError(400, str(e))
    await S().store.put_expected(sid, sc["current_version"], d, user["username"])
    ctx = await analysis.load_ctx(S().store, sid, sc["current_version"])
    return {"expected": d, "counts": E.expected_counts(E.expected_array(d, ctx.table))}


@router.post("/{sid:int}/expected/from-run/{run_id}")
@_wrap
async def expected_from_run(sid: int, run_id: str, user: dict = Depends(get_current_user)):
    """Adopt what one finished run did as the expectation (accepted -> pass, rejected -> fail); the user then edits the exceptions."""
    sc = await S().scenario_for(sid, user, edit=True)
    run, ctx, grade = await _grade_ctx(run_id, user)
    if run["scenario_id"] != sid or run["version"] != sc["current_version"]:
        raise ScnError(409, "Pick a run of the current version of this scenario")
    old = await S().store.get_expected(sid, sc["current_version"]) or {}
    act = E.actual_pass_fail(grade, ctx.table, old.get("types"))
    ranges, start = [], 0
    for i in range(1, grade.n + 1):
        if i == grade.n or act[i] != act[start]:
            if act[start] != 0:
                ranges.append([start, i - 1, "pass" if act[start] == E.EXP_PASS else "fail"])
            start = i
    d = E.validate_expected({"default": None, "cohorts": {}, "ranges": ranges, "types": {k: {**v, "outcome": None} for k, v in (old.get("types") or {}).items()},
                             "order_fields": old.get("order_fields"), "db": old.get("db"), "waits": old.get("waits")}, grade.n, len(ctx.spec.get("cohorts") or []))
    await S().store.put_expected(sid, sc["current_version"], d, user["username"])
    return {"expected": d, "counts": E.expected_counts(E.expected_array(d, ctx.table))}


@router.get("/runs/{run_id}/expected-check")
@_wrap
async def expected_check(run_id: str, limit: int = Query(40, ge=1, le=200), user: dict = Depends(get_current_user)):
    """Live comparison of a run with the expectations set by hand (works for runs analysed before they were set)."""
    run, ctx, grade = await _grade_ctx(run_id, user)
    d = await S().store.get_expected(run["scenario_id"], run["version"])
    if not d:
        return {"set": False}
    exp = E.expected_array(d, ctx.table)
    res = E.evaluate_expected(grade, ctx.table, exp, d.get("types"))
    act = E.actual_pass_fail(grade, ctx.table, d.get("types"))
    bad = np.flatnonzero((exp != 0) & (act != exp))
    names = {0: "none", 1: "pass", 2: "fail"}
    rows = [{"position": int(p), "cohort": int(ctx.table.cohort[p]), "expected": names[int(exp[p])], "got": {0: "no response", 1: "accepted (0172)", 2: f"rejected ({int(grade.code[p]):04d})"}[int(act[p])]} for p in bad[:limit]]
    per_cohort = []
    for ci in range(len(ctx.table.cohort_sizes)):
        m = (ctx.table.cohort == ci) & (exp != 0)
        per_cohort.append({"index": ci, "checked": int(m.sum()), "violations": int((m & (act != exp)).sum())})
    fc = await analysis.check_fields(S().store, run_id, ctx, d, limit)
    fc.pop("bad", None)
    return {"set": True, "result": res, "counts": E.expected_counts(exp), "mismatches": rows, "per_cohort": per_cohort, "field_checks": fc if fc["checked"] else None}


@router.get("/response-fields")
@_wrap
async def response_field_catalog(user: dict = Depends(get_current_user)):
    """Every response field that can be compared, per response message; date and time fields are flagged (they are left out by default)."""
    return {"order_types": [{"code": c, "name": RT_LABEL[c]} for c in REQ_TYPES],
            "messages": [{"msg": m, "fields": field_catalog(m)} for m in RESPONSE_TYPES if field_catalog(m)]}


@router.get("/{sid:int}/orders/{pos:int}/responses")
@_wrap
async def order_responses(sid: int, pos: int, run: str = Query(...), user: dict = Depends(get_current_user)):
    """The responses one order really got in a run, field by field (to fill in the expected values of the order)."""
    await S().scenario_for(sid, user)
    r, _sc = await _run_for(run, user)
    if r["scenario_id"] != sid:
        raise ScnError(409, "That run belongs to another scenario")
    rows = await analysis.collect_rows(S().store, run, {pos})
    out = []
    for mt, data in rows.get(pos, []):
        fields = []
        for c in field_catalog(mt):
            sp = field_span(mt, c["name"])
            fields.append({"name": c["name"], "description": c["description"], "datetime": c["datetime"], "kind": c["kind"],
                           "value": display_value(sp[2], canon(sp[2], data[sp[0]:sp[1]]))})
        out.append({"msg": mt, "fields": fields})
    return {"position": pos, "responses": out}


async def _oracle(user: dict):
    from routers.oracle import _get_user_oracle_creds
    from oracle_refdata import _execute_query
    creds = await _get_user_oracle_creds(user["user_id"])
    if creds is None:
        raise ScnError(400, "No ACTIVE database configuration for your account: add one in the Configuration tab and mark it active.")
    return creds, _execute_query


@router.get("/db/tables")
@_wrap
async def db_tables(q: str = Query("", max_length=80), user: dict = Depends(get_current_user)):
    """Find tables / views of the user's own Oracle connection by part of the name (for Expected DB Values)."""
    creds, ex = await _oracle(user)
    try:
        return {"tables": await dbcheck.find_tables(creds, q, ex)}
    except ValueError:
        raise
    except Exception as e:
        raise ScnError(502, (str(e).splitlines() or [""])[0].strip() or e.__class__.__name__)


@router.get("/db/columns")
@_wrap
async def db_columns(table: str = Query(..., max_length=130), user: dict = Depends(get_current_user)):
    creds, ex = await _oracle(user)
    try:
        return {"columns": await dbcheck.find_columns(creds, table, ex)}
    except ValueError:
        raise
    except Exception as e:
        raise ScnError(502, (str(e).splitlines() or [""])[0].strip() or e.__class__.__name__)


@router.post("/db/try")
@_wrap
async def db_try(body: DbTryIn, user: dict = Depends(get_current_user)):
    """Run one query (or table + column) now and show what it returns, so the expected value can be typed from the real one."""
    creds, ex = await _oracle(user)
    try:
        entry = E.validate_db([{**body.model_dump(), "expected": ""}])[0]
    except ValueError as e:
        raise ScnError(400, str(e))
    return await dbcheck.check_one(creds, entry, ex)


@router.post("/runs/{run_id}/db-check")
@_wrap
async def db_check(run_id: str, user: dict = Depends(get_current_user)):
    """Read the configured database values from Oracle (with the caller's own active connection) and compare them with the expected ones."""
    run, _sc = await _run_for(run_id, user)
    d = await S().store.get_expected(run["scenario_id"], run["version"])
    entries = (d or {}).get("db") or []
    if not entries:
        raise ScnError(400, "No expected database values are set for this scenario (Runs, Extras)")
    res = await dbcheck.run_checks(user["user_id"], entries)
    if res.get("error"):
        raise ScnError(400, res["error"])
    import datetime as _dt
    res["at"] = _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")
    res["by"] = user["username"]
    await S().store.update_run(run_id, manual={**(run.get("manual") or {}), "db_check": res})
    return res


@router.get("/runs/{run_id}/db-check")
@_wrap
async def get_db_check(run_id: str, user: dict = Depends(get_current_user)):
    run, _sc = await _run_for(run_id, user)
    return (run.get("manual") or {}).get("db_check") or {"checked": False}


_ACT_NAME = {0: "no response", 1: "accepted", 2: "rejected"}


async def _outcome_matrix(runs: list, user: dict, only: str = "all", cohort: Optional[int] = None, offset: int = 0, limit: int = 50) -> dict:
    """Orders side by side: what was expected (pass = 0172, fail = 0144/0147) and what each run really got.

    The runs must hold the same number of orders (same scenario version, or another capture of the same orders).  The expected
    result is the one set on the scenario of the first run, for the version that run used.  ``only='diff'`` keeps the orders where a
    run missed its expectation or the runs disagree with each other."""
    if not runs:
        raise ScnError(400, "give at least one run")
    first = runs[0]
    graded = []
    for r in runs:
        run, ctx, grade = await _grade_ctx(r["id"], user)
        graded.append((run, ctx, grade))
    n = graded[0][2].n
    if any(g.n != n for _, _, g in graded):
        raise ScnError(409, "The runs hold a different number of orders, so they cannot be shown order by order")
    ctx0 = graded[0][1]
    d = await S().store.get_expected(first["scenario_id"], first["version"])
    exp = E.expected_array(d, ctx0.table) if d else np.zeros(n, np.uint8)
    types = (d or {}).get("types")
    acts = [E.actual_pass_fail(g, c.table, types) for _, c, g in graded]
    states = [g.state(c.table) for _, c, g in graded]
    mismatch = np.zeros((len(graded), n), bool)
    for i, a in enumerate(acts):
        mismatch[i] = (exp != 0) & (a != exp)
    # expected values of response fields (per order type, and per single order): a missed value counts like a missed pass / fail
    fchecks = [await analysis.check_fields(S().store, r["id"], c, d, 0) for r, (_, c, _) in zip(runs, graded)] if d else [None] * len(graded)
    fbad = [fc["bad"] if fc and fc["checked"] and fc["bad"].shape[0] == n else None for fc in fchecks]
    for i, fb in enumerate(fbad):
        if fb is not None:
            mismatch[i] |= fb
    # expected database values read after an order (after_order is 1-based; empty = at the end of the run): they belong to that order
    dbmap: List[Dict[int, list]] = []
    dbbad = np.zeros((len(graded), n), bool)
    end_db: List[list] = []
    for i, (run, _c, _g) in enumerate(graded):
        mp: Dict[int, list] = {}
        tail: list = []
        for x in _db_results(run):
            k = x.get("after_order")
            if isinstance(k, int) and 1 <= k <= n:
                mp.setdefault(k - 1, []).append(x)
                if x.get("result") != "pass":
                    dbbad[i, k - 1] = True
            else:
                tail.append(x)
        dbmap.append(mp)
        end_db.append(tail)
        mismatch[i] |= dbbad[i]
    # which orders carry any expectation at all (outcome, a response field value, a database value)
    has_exp = exp != 0
    by_type_f, per_order_f = analysis.field_rules(d)
    for code in by_type_f:
        has_exp |= ctx0.table.mtype == code
    for p_ in per_order_f:
        if 0 <= p_ < n:
            has_exp[p_] = True
    for mp in dbmap:
        for p_ in mp:
            has_exp[p_] = True
    disagree = np.zeros(n, bool)
    for a in acts[1:]:
        disagree |= a != acts[0]
    for i in range(1, len(graded)):
        disagree |= graded[i][2].code != graded[0][2].code
        if graded[i][1].policy.hash() == graded[0][1].policy.hash():       # the fingerprint only compares what the person chose to compare
            disagree |= graded[i][2].fp != graded[0][2].fp
    flagged = mismatch.any(axis=0) | disagree
    m = ctx0.table.mask(None, cohort)
    if only == "diff":
        m &= flagged
    elif only == "bad":
        m &= mismatch.any(axis=0)
    elif only == "judged":                  # every order with an expectation, plus the ones where the runs disagree
        m &= has_exp | flagged
    idx = np.flatnonzero(m)
    page = [int(i) for i in idx[offset: offset + limit]]
    names = {0: "none", 1: "pass", 2: "fail"}
    out = []
    pageset = set(page)
    rows_by_run = [await analysis.collect_rows(S().store, r["id"], pageset) for r in runs] if page and d else [{} for _ in runs]
    for p in page:
        f = OrderFields(ctx0.messages[p])
        rt = E.RT_NAME[int(ctx0.table.mtype[p])]
        want_map = {(x["msg"], x["field"]): x.get("expected") for x in (((types or {}).get(rt) or {}).get("compare") or {}).get("fields", [])} if rt else {}
        want_map.update({(x["msg"], x["field"]): x["value"] for x in ((d or {}).get("order_fields") or {}).get(str(p), [])})   # an edit of this order wins
        wanted = [(m, f, v) for (m, f), v in want_map.items()]
        cells = []
        for i, (run, ctx, grade) in enumerate(graded):
            a = int(acts[i][p])
            fl = []
            for msg, field, want in wanted:
                sp = field_span(msg, field)
                resp = next((dt for mt, dt in rows_by_run[i].get(p, []) if mt == msg), None)
                if sp is None:
                    continue
                act_v = None if resp is None else display_value(sp[2], canon(sp[2], resp[sp[0]:sp[1]]))
                fl.append({"msg": msg, "field": field, "actual": act_v, "expected": want if want not in (None, "") else None,
                           "ok": None if want in (None, "") else bool(act_v is not None and canon(sp[2], resp[sp[0]:sp[1]]) == parse_expected(sp[2], want))})
            dbl = [{"label": x.get("label"), "table": x.get("table"), "column": x.get("column"), "key": x.get("key_value"), "where": x.get("where_text"),
                    "query": bool(x.get("query")), "expected": x.get("expected"), "actual": x.get("error") or (", ".join(map(str, x.get("actual") or [])) or "no rows"),
                    "ok": x.get("result") == "pass"} for x in dbmap[i].get(p, [])]
            judged = int(exp[p]) != 0 or any(x["ok"] is not None for x in fl) or bool(dbl)
            outcome_ok = None if int(exp[p]) == 0 else a == int(exp[p])
            fields_ok = not (fbad[i] is not None and fbad[i][p])
            cells.append({"kind": _ACT_NAME[a], "code": int(grade.code[p]) if int(grade.code[p]) else None, "state": E.STATE_NAMES[int(states[i][p])],
                          "match": bool(outcome_ok is not False and fields_ok and not dbbad[i, p]) if judged else None,
                          "outcome_ok": outcome_ok, "fields": fl, "db": dbl})
        out.append({"position": p, "cohort": int(ctx0.table.cohort[p]), "order_type": rt or None, "order_type_label": RT_LABEL.get(rt or "", ""), "expected": names[int(exp[p])],
                    "order": {"isin": f.isin, "side": f.side, "qty": f.qty, "otype": f.otype, "price": None if f.price < 0 else f.price / 1e6},
                    "request": _order_fields(ctx0.messages[p]), "cells": cells, "runs_differ": bool(disagree[p])})
    summaries = []
    for i, (run, ctx, grade) in enumerate(graded):
        a, setm = acts[i], exp != 0
        summaries.append({"run_id": run["id"], "name": run.get("name"), "scenario_id": run["scenario_id"], "hub": run.get("hub_name"), "started_at": run.get("started_at"),
                          "checked": int(setm.sum()), "mismatched": int(mismatch[i].sum()),
                          "expected_pass_got_fail": int((setm & (exp == 1) & (a == 2)).sum()), "expected_fail_got_pass": int((setm & (exp == 2) & (a == 1)).sum()),
                          "field_mismatched_orders": int(fbad[i].sum()) if fbad[i] is not None else 0,
                          "judged": int(has_exp.sum()), "as_expected": int((has_exp & ~mismatch[i]).sum()), "not_as_expected": int((has_exp & mismatch[i]).sum()),
                          "db_checked": sum(len(v) for v in dbmap[i].values()), "db_failed": int(dbbad[i].sum()),
                          "end_db": [{"label": x.get("label"), "table": x.get("table"), "column": x.get("column"), "key": x.get("key_value"), "expected": x.get("expected"),
                                      "actual": x.get("error") or (", ".join(map(str, x.get("actual") or [])) or "no rows"), "ok": x.get("result") == "pass"} for x in end_db[i]],
                          "field_stats": fchecks[i]["fields"] if fchecks[i] else [], "field_orders": (fchecks[i]["orders"][:40] if fchecks[i] else []), "no_response": int((setm & (a == 0)).sum()), "accepted": int((a == 1).sum()), "rejected": int((a == 2).sum()), "silent": int((a == 0).sum())})
    cs = ctx0.spec.get("cohorts") or []
    cohorts = [{"index": ci, "name": (cs[ci].get("name") if ci < len(cs) else None), "orders": int(sz)} for ci, sz in enumerate(ctx0.table.cohort_sizes)]
    return {"total": int(idx.size), "orders_total": int(n), "flagged": int(flagged.sum()), "expected_set": bool(d), "offset": offset, "runs": summaries, "cohorts": cohorts, "orders": out}



def _order_fields(msg: str, limit: int = 40) -> List[dict]:
    """The named, non-blank fields of an order message, as the Orders tab lists them (never raises)."""
    try:
        from sle_message_parser import parse_message
        vals = parse_message(msg[16:20], msg)
        if not vals:
            return []
        return [{"name": str(k), "value": str(v).strip()} for k, v in vals.items() if str(v).strip() and not str(k).startswith("_")][:limit]
    except Exception:  # noqa: BLE001 - a field display must never break a report
        return []


@router.get("/{sid:int}/outcomes")

@_wrap
async def outcomes(sid: int, runs: str = Query(..., description="comma separated run ids (1-6)"), only: str = Query("all", pattern="^(all|diff|bad|judged)$"),
                   cohort: Optional[int] = None, offset: int = Query(0, ge=0), limit: int = Query(40, ge=1, le=200), user: dict = Depends(get_current_user)):
    """Order by order: expected result (pass/fail) next to what each chosen run got."""
    await S().scenario_for(sid, user)
    ids = [x for x in runs.split(",") if x]
    if not 1 <= len(ids) <= 6:
        raise ScnError(400, "give between 1 and 6 run ids")
    rows = [(await _run_for(i, user))[0] for i in ids]
    return _pub(await _outcome_matrix(rows, user, only, cohort, offset, limit))


@router.delete("/{sid:int}")
@_wrap
async def delete_scenario(sid: int, user: dict = Depends(get_current_user)):
    await S().scenario_for(sid, user, edit=True)
    await S().store.delete_scenario(sid)
    analysis.forget_ctx(sid)
    return {"ok": True}


@router.put("/{sid:int}/draft")
@_wrap
async def put_draft(sid: int, body: dict, user: dict = Depends(get_current_user)):
    """Autosave of the designer: leaving the tab never loses work."""
    await S().scenario_for(sid, user, edit=True)
    if len(json.dumps(body)) > 4_000_000:
        raise ScnError(413, "Draft too large")
    await S().store.update_scenario(sid, draft=body)
    return {"ok": True}


# ------------------------------------------------------------------------------------------------ versions
@router.get("/{sid:int}/versions")
@_wrap
async def versions(sid: int, user: dict = Depends(get_current_user)):
    await S().scenario_for(sid, user)
    return _pub({"versions": await S().store.list_versions(sid)})


@router.post("/{sid:int}/versions", status_code=201)
@_wrap
async def new_version(sid: int, body: VersionIn, user: dict = Depends(get_current_user)):
    sc = await S().scenario_for(sid, user, edit=True)
    v = await S().create_version(sc, user, [c.model_dump() for c in body.cohorts], body.rules, body.policy, body.options, body.note)
    await S().store.update_scenario(sid, draft=None)
    return {"version": v}


@router.get("/{sid:int}/versions/{v}")
@_wrap
async def get_version(sid: int, v: int, user: dict = Depends(get_current_user)):
    await S().scenario_for(sid, user)
    ver = await S().store.get_version(sid, v)
    if ver is None:
        raise ScnError(404, "No such version")
    return _pub(ver)


@router.get("/{sid:int}/versions/{v}/orders")
@_wrap
async def version_orders(sid: int, v: int, cohort: Optional[int] = None, offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=500),
                         user: dict = Depends(get_current_user)):
    """Lazy paging: big scenarios are never shipped to the browser whole."""
    await S().scenario_for(sid, user)
    ctx = await analysis.load_ctx(S().store, sid, v)
    lo, hi = 0, len(ctx.messages)
    if cohort is not None:
        sizes = [int(c["count"]) for c in ctx.spec["cohorts"]]
        if not 0 <= cohort < len(sizes):
            raise ScnError(404, "No such cohort")
        lo = sum(sizes[:cohort]); hi = lo + sizes[cohort]
    rows = ctx.messages[lo + offset: min(lo + offset + limit, hi)]
    out = []
    for i, m in enumerate(rows):
        f = OrderFields(m)
        out.append({"position": lo + offset + i, "message": m, "isin": f.isin, "side": f.side, "qty": f.qty, "otype": f.otype,
                    "price": None if f.price < 0 else f.price / 1e6})
    return {"total": hi - lo, "offset": offset, "orders": out}


class FieldEdit(BaseModel):
    offset: int = Field(ge=0, le=2000)
    length: int = Field(ge=1, le=500)
    value: str = Field(max_length=500)


class OrderEditIn(BaseModel):
    position: int = Field(ge=0)
    edits: List[FieldEdit] = Field(min_length=1, max_length=200)
    scope: str = "one"                       # one: this order | type: every order of the same type (0001 / 0002 / 0003) in the scenario
    note: str = ""


def _patch_message(m: str, edits: List[FieldEdit]) -> str:
    """Write each value into its fixed-width field: numbers right-aligned with zeros (when the field held digits), text left-aligned with spaces."""
    out = m
    for e in edits:
        if e.offset + e.length > len(out):
            raise ScnError(400, f"The field at {e.offset} (width {e.length}) lies outside the order ({len(out)} characters)")
        v = e.value
        if len(v) > e.length:
            raise ScnError(400, f"'{v}' is longer than the field ({e.length} characters)")
        if "\n" in v or "\r" in v:
            raise ScnError(400, "A value cannot contain a line break")
        old = out[e.offset:e.offset + e.length]
        digits = old.strip().isdigit() or (old.strip() == "" and v.strip().isdigit())
        out = out[:e.offset] + (v.strip().rjust(e.length, "0") if digits and v.strip().isdigit() else v.ljust(e.length)) + out[e.offset + e.length:]
    return out


@router.put("/{sid:int}/orders/edit")
@_wrap
async def edit_order(sid: int, body: OrderEditIn, user: dict = Depends(get_current_user)):
    """Change fields of one order (or of every order of its type) and save the result as a new version: the old version, its runs and
    its results stay as they were.  Positions of the orders do not move, so expected results keep pointing at the same orders."""
    sc = await S().scenario_for(sid, user, edit=True)
    if not sc["current_version"]:
        raise ScnError(400, "This scenario has no version yet")
    ctx = await analysis.load_ctx(S().store, sid, sc["current_version"])
    msgs = list(ctx.messages)
    if body.position >= len(msgs):
        raise ScnError(404, "No such order")
    if body.scope not in ("one", "type"):
        raise ScnError(400, "scope must be one or type")
    typ = msgs[body.position][16:20]
    targets = [body.position] if body.scope == "one" else [i for i, m in enumerate(msgs) if m[16:20] == typ]
    changed = 0
    for i in targets:
        new = _patch_message(msgs[i], body.edits)
        if new != msgs[i]:
            msgs[i] = new; changed += 1
    if not changed:
        return {"version": sc["current_version"], "changed": 0}
    sizes = [int(c["count"]) for c in ctx.spec["cohorts"]]
    cohorts, lo = [], 0
    for i, c in enumerate(ctx.spec["cohorts"]):
        part = msgs[lo:lo + sizes[i]]
        was = ctx.messages[lo:lo + sizes[i]]
        cohorts.append({"name": c["name"], "notes": c.get("notes", ""), "recipe": c.get("recipe"), "seed": c.get("seed"), "source": c.get("source", "manual"),
                        "messages": part if part != was else None, "keep_index": i})
        lo += sizes[i]
    note = body.note or (f"edited {len(body.edits)} field(s) of order {body.position + 1}" if body.scope == "one" else f"edited {len(body.edits)} field(s) of {changed:,} {typ} orders")
    v = await S().create_version(sc, user, cohorts, None, None, None, note)
    await S().store.update_scenario(sid, draft=None)
    return {"version": v, "changed": changed}


# ------------------------------------------------------------------------------------------------ runs
@router.post("/{sid:int}/runs", status_code=202)
@_wrap
async def start_run(sid: int, body: RunIn, user: dict = Depends(get_current_user)):
    sc = await S().scenario_for(sid, user)
    return await S().start_run(user, sc, body.version, body.target, body.hub_name, body.build_label, body.purpose, body.options,
                                 name=body.name, description=body.description)


@router.get("/{sid:int}/runs")
@_wrap
async def list_runs(sid: int, limit: int = Query(50, ge=1, le=200), user: dict = Depends(get_current_user)):
    await S().scenario_for(sid, user)
    return _pub({"runs": await S().store.list_runs(sid, limit=limit)})


async def _run_for(run_id: str, user: dict, edit: bool = False):
    run = await S().store.get_run(run_id)
    if run is None:
        raise ScnError(404, "No such run")
    sc = await S().scenario_for(run["scenario_id"], user, edit=edit)
    return run, sc


@router.patch("/runs/{run_id}")
@_wrap
async def patch_run(run_id: str, body: RunPatch, user: dict = Depends(get_current_user)):
    """Rename a run, edit its note, or (re)assign the run it is compared against."""
    run, _ = await _run_for(run_id, user, edit=True)
    f: Dict[str, Any] = {}
    if body.name is not None:
        f["name"] = body.name.strip()[:160]
    if body.description is not None:
        f["description"] = body.description
    if body.base_run_id is not None:
        if body.base_run_id == run_id:
            raise ScnError(400, "A run cannot be its own base")
        f["base_run_id"] = await _check_base(body.base_run_id, user)
    if f:
        await S().store.update_run(run_id, **f)
    return {"ok": True}


@router.get("/runs/{run_id}")
@_wrap
async def get_run(run_id: str, user: dict = Depends(get_current_user)):
    run, sc = await _run_for(run_id, user)
    run["live"] = None
    from .evidence import ACTIVE
    for k, rec in ACTIVE.items():
        if rec.run_id == run_id:
            run["live"] = {"responses": rec.count}
    run["scenario_name"] = sc["name"]
    return _pub(run)


async def _report_matrix(rows: list, user: dict) -> Optional[dict]:
    """The order-by-order section of a report; never fails the report (unfinished runs, other order counts ...)."""
    rows = [r for r in rows if r and r.get("status") == "done"]
    if not rows:
        return None
    try:
        return await _outcome_matrix(rows[:6], user, "judged", None, 0, 1000)
    except Exception:                # the matrix is an extra: a problem here must never take the report down
        logger.exception("report matrix skipped")
        return None


def _db_rows(run: dict) -> list:
    man = run.get("manual")
    if isinstance(man, str):
        try:
            man = json.loads(man)
        except ValueError:
            man = None
    chk = man.get("db_check") if isinstance(man, dict) else None
    return [{"run": run.get("name") or run["id"], **chk}] if isinstance(chk, dict) else []


@router.get("/runs/{run_id}/report")
@_wrap
async def run_report(run_id: str, format: str = "html", user: dict = Depends(get_current_user)):
    """A readable test report of one run: html (print / share) or json."""
    from . import report
    run, sc = await _run_for(run_id, user)
    rep = report.build(run, sc["name"])
    rep["matrix"] = await _report_matrix([run], user)
    rep["db"] = _db_rows(run)
    rep["tl"] = {"a": await S().store.get_timeline(run_id)}
    if format == "json":
        return _pub(rep)
    if format != "html":
        raise ScnError(400, "format must be html or json")
    return Response(report.render_html(rep), media_type="text/html; charset=utf-8", headers={**_REPORT_CSP, "Content-Disposition": f'inline; filename="report-{run_id[:8]}.html"'})


def _db_results(run: dict) -> list:
    rows = _db_rows(run)
    return list(rows[0].get("results") or []) if rows else []


@router.get("/runs/{a}/compare/{b}/options")
@_wrap
async def compare_options(a: str, b: str, user: dict = Depends(get_current_user)):
    """The response fields that differ between two runs and the database values either one has: what a comparison report can be limited to."""
    from . import report
    ra, _ = await _run_for(a, user)
    rb, _ = await _run_for(b, user)
    cmp = runner._slim_cmp(await _cmp_runs(ra, rb)) if ra["order_count"] == rb["order_count"] else None
    return report.compare_options(cmp, _db_results(ra), _db_results(rb))


@router.get("/runs/{a}/compare/{b}/report")
@_wrap
async def compare_report(a: str, b: str, format: str = "html", fields: Optional[str] = None, db: Optional[str] = None, user: dict = Depends(get_current_user)):
    """``fields`` (MSG.FIELD, comma separated) and ``db`` (keys from /options) limit what is compared; absent = everything."""
    from . import report
    ra, sc = await _run_for(a, user)
    rb, _ = await _run_for(b, user)
    cmp = None
    if ra["order_count"] == rb["order_count"]:
        cmp = runner._slim_cmp(await _cmp_runs(ra, rb))
    pick = lambda v: None if v is None else {x for x in v.split(",") if x}
    rep = report.build_comparison(ra, rb, cmp, sc["name"], pick(fields), _db_results(ra), _db_results(rb), None if db is None else {x for x in db.split("~") if x})
    rep["matrix"] = await _report_matrix([ra, rb], user)
    rep["tl"] = {"a": await S().store.get_timeline(a), "b": await S().store.get_timeline(b)}
    if format == "json":
        return _pub(rep)
    if format != "html":
        raise ScnError(400, "format must be html or json")
    return Response(report.render_html(rep), media_type="text/html; charset=utf-8", headers={**_REPORT_CSP, "Content-Disposition": f'inline; filename="comparison-{a[:8]}-{b[:8]}.html"'})


@router.post("/{sid:int}/repeat", status_code=202)
@_wrap
async def repeat(sid: int, body: RepeatIn, user: dict = Depends(get_current_user)):
    """Run the same scenario version N times back to back; /repeat/{group} tells whether the results are stable."""
    sc = await S().scenario_for(sid, user)
    return await S().start_repeat(user, sc, body.version, body.count, body.target, body.hub_name, body.build_label, body.options,
                                  pause_s=body.pause_s, name=body.name, purpose=body.purpose)


@router.get("/{sid:int}/repeat/{group}")
@_wrap
async def repeat_status(sid: int, group: str, user: dict = Depends(get_current_user)):
    await S().scenario_for(sid, user)
    return _pub(await S().repeat_summary(sid, group))


@router.post("/{sid:int}/repeat/{group}/cancel")
@_wrap
async def repeat_cancel(sid: int, group: str, user: dict = Depends(get_current_user)):
    await S().scenario_for(sid, user, edit=True)
    if not await S().cancel_repeat(group):
        raise ScnError(409, "This repeat is not running on this backend")
    return {"ok": True}


@router.get("/{sid:int}/compare")
@_wrap
async def compare_runs(sid: int, runs: str = Query(..., description="comma separated run ids (2-8)"), user: dict = Depends(get_current_user)):
    await S().scenario_for(sid, user)
    ids = [x for x in runs.split(",") if x]
    if not 1 <= len(ids) <= 8:
        raise ScnError(400, "give between 1 and 8 run ids")
    for i in ids:
        await _run_for(i, user)
    return _pub(await S().compare_many(sid, ids))


@router.get("/compare-report")
@_wrap
async def multi_report(runs: str, base: Optional[str] = None, format: str = "html", user: dict = Depends(get_current_user)):
    """Report of several runs against one common base run (html to print / share, or json)."""
    from . import report
    ids = [x for x in runs.split(",") if x][:8]
    if not ids:
        raise ScnError(400, "give at least one run id")
    rows = [(await _run_for(i, user))[0] for i in ids]
    b = (await _run_for(base, user))[0] if base else None
    names: Dict[int, str] = {}
    for r in rows + ([b] if b else []):
        if r["scenario_id"] not in names:
            names[r["scenario_id"]] = (await S().store.get_scenario(r["scenario_id"]))["name"]
    cmps: Dict[str, Optional[dict]] = {}
    for r in rows:
        try:
            cmps[r["id"]] = runner._slim_cmp(await _cmp_runs(b, r)) if b and r["status"] == "done" else None
        except ScnError:
            cmps[r["id"]] = None
    rep = report.build_multi(b, rows, names, cmps)
    rep["matrix"] = await _report_matrix(([b] if b else []) + rows, user)
    if format == "json":
        return _pub(rep)
    return Response(report.render_html(rep), media_type="text/html; charset=utf-8", headers={**_REPORT_CSP, "Content-Disposition": 'inline; filename="comparison-report.html"'})


@router.put("/runs/{run_id}/manual")
@_wrap
async def manual_verdict(run_id: str, body: ManualIn, user: dict = Depends(get_current_user)):
    """A person's pass / fail / review mark for the whole run or one burst; kept next to the automatic verdict."""
    run, _sc = await _run_for(run_id, user, edit=True)
    manual = await S().set_manual(user, run, body.cohort, body.state, body.note)
    run["manual"] = manual
    return {"manual": manual, "effective": S().effective_state(run)}


@router.post("/runs/{run_id}/cancel")
@_wrap
async def cancel_run(run_id: str, user: dict = Depends(get_current_user)):
    await _run_for(run_id, user)
    if not await S().cancel_run(run_id):
        raise ScnError(409, "This run is not running on this backend")
    return {"ok": True}


@router.delete("/runs/{run_id}")
@_wrap
async def delete_run(run_id: str, user: dict = Depends(get_current_user)):
    run, _ = await _run_for(run_id, user, edit=True)
    b = [x for x in await S().store.list_baselines(run["scenario_id"]) if run_id in (x["run_id"], x["run2_id"])]
    if b:
        raise ScnError(409, "This run is the evidence of a baseline")
    if run["status"] in ("queued", "running"):
        raise ScnError(409, "Cancel the run first")
    await S().store.delete_run(run_id)
    return {"ok": True}


@router.post("/runs/{run_id}/reanalyze")
@_wrap
async def reanalyze(run_id: str, user: dict = Depends(get_current_user)):
    await _run_for(run_id, user, edit=True)
    res = await S().reanalyze(run_id)
    return {"verdict": res["verdict"]}


async def _grade_ctx(run_id: str, user: dict):
    run, sc = await _run_for(run_id, user)
    if run["status"] != "done":
        raise ScnError(409, "The run has not finished")
    ctx = await analysis.load_ctx(S().store, run["scenario_id"], run["version"])
    grade = await analysis.get_grade(S().store, run_id, ctx)
    return run, ctx, grade


@router.get("/runs/{run_id}/explore")
@_wrap
async def explore(run_id: str, dim: str = "qty", cohort: Optional[int] = None, edges: Optional[str] = None,
                  side: Optional[str] = None, user: dict = Depends(get_current_user)):
    """Outcome explorer: any order field against outcome."""
    run, ctx, grade = await _grade_ctx(run_id, user)
    e = [float(x) for x in edges.split(",")] if edges else None
    sel = {"side": side} if side else None
    return await asyncio.get_running_loop().run_in_executor(None, lambda: E.explore(grade, ctx.table, dim, e, sel, cohort))


@router.get("/runs/{run_id}/orders")
@_wrap
async def run_orders(run_id: str, state: Optional[str] = None, code: Optional[str] = None, cohort: Optional[int] = None,
                     diff_class: Optional[str] = None, offset: int = Query(0, ge=0), limit: int = Query(25, ge=1, le=100),
                     user: dict = Depends(get_current_user)):
    """Browse orders with their captured responses; filter by outcome, reject code, cohort or difference class."""
    run, ctx, grade = await _grade_ctx(run_id, user)
    t = ctx.table
    m = t.mask(None, cohort)
    if state:
        if state not in E.STATE_BY_NAME:
            raise ScnError(400, f"state must be one of {', '.join(E.STATE_NAMES)}")
        m &= grade.state(t) == E.STATE_BY_NAME[state]
    if code:
        m &= grade.code == int(code)
    if diff_class:
        cls = [c for c in (((run.get("verdict") or {}).get("comparison") or {}).get("classes") or []) if c["key"] == diff_class]
        if not cls:
            raise ScnError(404, "No such difference class on this run")
        pm = np.zeros(t.n, bool)
        pm[np.asarray(cls[0]["positions"], int)] = True
        m &= pm
    idx = np.flatnonzero(m)
    page = [int(i) for i in idx[offset: offset + limit]]
    rows = await analysis.collect_rows(S().store, run_id, set(page))
    st = grade.state(t)
    out = []
    for p in page:
        f = OrderFields(ctx.messages[p])
        out.append({"position": p, "cohort": int(t.cohort[p]), "state": E.STATE_NAMES[int(st[p])], "signature": grade.sig_names[int(grade.sig[p])],
                    "order": {"isin": f.isin, "side": f.side, "qty": f.qty, "otype": f.otype, "price": None if f.price < 0 else f.price / 1e6},
                    "message": ctx.messages[p],
                    "responses": [{"type": mt, "data": d, "fields": response_fields(mt, d)} for mt, d in rows.get(p, [])]})
    return {"total": int(idx.size), "offset": offset, "orders": out}


@router.get("/runs/{run_id}/proposals")
@_wrap
async def proposals(run_id: str, user: dict = Depends(get_current_user)):
    """Learn-from-run: expectations suggested by what was observed (nothing is applied automatically)."""
    run, ctx, grade = await _grade_ctx(run_id, user)
    return {"rules": await asyncio.get_running_loop().run_in_executor(None, analysis.propose_rules, grade, ctx.table)}


@router.get("/runs/{a}/compare/{b}")
@_wrap
async def compare(a: str, b: str, user: dict = Depends(get_current_user)):
    ra, sc = await _run_for(a, user)
    rb, _ = await _run_for(b, user)
    return _pub(runner._slim_cmp(await _cmp_runs(ra, rb)))


@router.get("/runs/{run_id}/vs-file")
@_wrap
async def vs_file(run_id: str, skip: str = "", user: dict = Depends(get_current_user)):
    """How a run's answers differ from the answers found in the message file this scenario was made from, order by order.
    `skip` = comma-separated `<message type>.<field>` that are left out of the comparison on top of the scenario's own rules (a preview:
    nothing is saved).  Dates and times are left out by default.  Times of arrival are never compared."""
    import copy
    rb, sc = await _run_for(run_id, user)
    fr = next((r for r in await S().store.list_runs(sid=rb["scenario_id"], limit=500) if r.get("from_file") and r["status"] == "done"), None)
    if fr is None:
        raise ScnError(404, "This scenario was not made from a message file with answers, so there is nothing to compare with.")
    if fr["id"] == rb["id"]:
        raise ScnError(409, "This is the file's own run.")
    ra = await S().store.get_run(fr["id"])
    if ra["order_count"] != rb["order_count"]:
        raise ScnError(409, f"The file's answers cover {ra['order_count']} orders, this run {rb['order_count']}: they cannot be compared order by order")
    ctx = await analysis.load_ctx(S().store, rb["scenario_id"], rb["version"])
    skips = [x.strip() for x in skip.split(",") if x.strip() and "." in x]
    ctx2 = copy.copy(ctx)
    spec = {k: dict(v) for k, v in ((ctx.spec.get("policy") or {}).items())}
    for k in skips:
        spec[k] = {"mode": "ignore"}
    prof = {rt: {"mode": "selected", "fields": [f for f in p["fields"] if f not in skips]} for rt, p in ctx.policy.profiles.items()}
    ctx2.policy = E.Policy(spec, prof)
    ga = await analysis.get_grade(S().store, ra["id"], ctx2)
    gb = await analysis.get_grade(S().store, rb["id"], ctx2)
    cmp = await analysis.compare_runs(S().store, ctx2, ra["id"], rb["id"], ga, gb)
    out = runner._slim_cmp(cmp)
    out.update(file_run_id=ra["id"], orders=int(rb["order_count"]), skipped=skips, ignored_by_default=sorted(DEFAULT_IGNORED))
    return _pub(out)


async def _cmp_runs(ra: dict, rb: dict) -> dict:
    """Compare run b against base a by order position.  Runs of different scenarios are fine when both hold the same
    number of orders (a scenario captured on another hub is the usual base); each run is graded under its own scenario."""
    if ra["order_count"] != rb["order_count"]:
        raise ScnError(409, f"The runs hold a different number of orders ({ra['order_count']} vs {rb['order_count']}), so they cannot be compared order by order")
    ctxa = await analysis.load_ctx(S().store, ra["scenario_id"], ra["version"])
    ctxb = await analysis.load_ctx(S().store, rb["scenario_id"], rb["version"])
    ga = await analysis.get_grade(S().store, ra["id"], ctxa)
    gb = await analysis.get_grade(S().store, rb["id"], ctxb)
    return await analysis.compare_runs(S().store, ctxb, ra["id"], rb["id"], ga, gb)


# ------------------------------------------------------------------------------------------------ certification / baselines
@router.post("/{sid:int}/certify", status_code=202)
@_wrap
async def certify(sid: int, body: RunIn, user: dict = Depends(get_current_user)):
    sc = await S().scenario_for(sid, user, edit=True)
    return await S().start_certification(user, sc, body.version, body.target, body.hub_name, body.build_label, body.options)


@router.get("/{sid:int}/certifications/{group}")
@_wrap
async def certification(sid: int, group: str, user: dict = Depends(get_current_user)):
    await S().scenario_for(sid, user)
    return _pub(await S().certification(sid, group, user))


@router.post("/gates/{gate}/confirm")
@_wrap
async def confirm_gate(gate: str, user: dict = Depends(get_current_user)):
    """The hub has been reset to a clean state: let the waiting certification / campaign continue."""
    if not S().confirm_reset(gate):
        raise ScnError(409, "Nothing is waiting for a reset on this backend (it may belong to another backend instance)")
    return {"ok": True}


@router.get("/{sid:int}/baselines")
@_wrap
async def baselines(sid: int, user: dict = Depends(get_current_user)):
    await S().scenario_for(sid, user)
    return _pub({"baselines": await S().store.list_baselines(sid)})


@router.post("/{sid:int}/baselines", status_code=201)
@_wrap
async def approve(sid: int, body: BaselineIn, user: dict = Depends(get_current_user)):
    sc = await S().scenario_for(sid, user, edit=True)
    return await S().approve_baseline(user, sc, body.run_id, body.run2_id, body.reason, body.allow_uncertified, body.known_issue, body.version)


@router.post("/baselines/{bid:int}/retire")
@_wrap
async def retire(bid: int, user: dict = Depends(get_current_user)):
    b = await S().store.get_baseline(bid)
    if b is None:
        raise ScnError(404, "No such baseline")
    await S().scenario_for(b["scenario_id"], user, edit=True)
    await S().store.retire_baseline(bid)
    S()._audit(user, "scenario_baseline_retired", f"baseline #{bid} of scenario {b['scenario_id']}")
    return {"ok": True}


@router.get("/{sid:int}/history")
@_wrap
async def history(sid: int, limit: int = Query(40, ge=1, le=200), user: dict = Depends(get_current_user)):
    """Trend data: verdicts, builds and differences of the latest runs, oldest first."""
    await S().scenario_for(sid, user)
    runs = [r for r in await S().store.list_runs(sid, limit=limit) if r["status"] == "done"]
    runs.reverse()
    return _pub({"points": [{"run_id": r["id"], "at": r["started_at"], "build": r["build_label"], "purpose": r["purpose"], "target": r["target"],
                             "state": (r["verdict"] or {}).get("state"), "diff_orders": (r["verdict"] or {}).get("diff_orders"),
                             "responses": r["responses"], "orders": r["order_count"], "campaign_id": r["campaign_id"]} for r in runs]})


# ------------------------------------------------------------------------------------------------ campaigns
@router.post("/campaigns", status_code=202)
@_wrap
async def start_campaign(body: CampaignIn, user: dict = Depends(get_current_user)):
    ids, pins = body.scenario_ids, None
    if body.run_ids:
        items = await _run_items(user, body.run_ids)
        ids, pins = [i["scenario_id"] for i in items], [i["version"] for i in items]
    return _pub(await S().start_campaign(user, body.name, ids, body.build_label, body.target, body.hub_name, body.reset_mode, body.options, pins))


@router.get("/campaigns")
@_wrap
async def list_campaigns(user: dict = Depends(get_current_user)):
    return _pub({"campaigns": await S().store.list_campaigns(user["user_id"], user["role"] == "admin")})


async def _camp(cid: int, user: dict) -> dict:
    c = await S().store.get_campaign(cid)
    if c is None or (c["owner_id"] != user["user_id"] and user["role"] != "admin"):
        raise ScnError(404, "No such campaign")
    return c


@router.get("/campaigns/compare")
@_wrap
async def compare_campaigns(a: int, b: int, user: dict = Depends(get_current_user)):
    """Build matrix: the same suite on two builds, scenario by scenario."""
    return _pub(await S().compare_campaigns(await _camp(a, user), await _camp(b, user)))


@router.get("/campaigns/{cid:int}")
@_wrap
async def get_campaign(cid: int, user: dict = Depends(get_current_user)):
    c = await _camp(cid, user)
    c["awaiting_reset"] = f"c{cid}" in S()._gates
    return _pub(c)


@router.post("/campaigns/{cid:int}/cancel")
@_wrap
async def cancel_campaign(cid: int, user: dict = Depends(get_current_user)):
    await _camp(cid, user)
    if not await S().cancel_campaign(cid):
        raise ScnError(409, "This campaign is not running on this backend")
    return {"ok": True}


@router.get("/campaigns/{cid:int}/report")
@_wrap
async def campaign_report(cid: int, format: str = "json", strict: bool = True, user: dict = Depends(get_current_user)):
    """CI output.  json: the whole campaign; junit: one test case per scenario (strict: a difference from the baseline fails)."""
    c = await _camp(cid, user)
    if format == "junit":
        return Response(runner.junit_xml(c, strict_review=strict), media_type="application/xml")
    if format == "html":
        from . import report as _report
        return Response(_report.render_campaign_html(c), media_type="text/html; charset=utf-8")
    if format != "json":
        raise ScnError(400, "format must be json, junit or html")
    s = c.get("summary") or {}
    c["ok"] = c["status"] == "done" and bool(s.get("total")) and all(
        r["state"] == "pass" or (r["state"] == "review" and not strict) or r["state"] == "no_baseline" for r in c["results"])
    return _pub(c)


# ------------------------------------------------------------------------------------------------ export / import
class ViewdataIn(BaseModel):
    text: str
    name: str = ""
    description: str = ""
    dry_run: bool = False


async def _store_viewdata(user: dict, name: str, desc: str, p: dict, cohorts: list, options: dict, env: dict, progress=None) -> dict:
    """Orders -> a scenario, answers -> a finished run (graded), both from `p` = {orders, sends (ms), rows [(order index, ms, type, data)]}."""
    from .evidence import RunRecorder, encode_chunk
    from .runner import validate_messages
    import uuid as _uuid
    validate_messages(p["orders"])
    base, n = name, 1
    while True:
        try:
            sc = await S().store.create_scenario(user["user_id"], user["username"], name, desc)
            break
        except DuplicateScenarioName:
            n += 1
            name = f"{base} ({n})"[:120]
    rid = None
    try:
        await S().create_version(sc, user, cohorts, [], None, options, "viewdata")
        if not p["rows"]:
            return {"saved": True, "scenario_id": sc["id"], "scenario_name": name, "run_id": None}
        rid = str(_uuid.uuid4())
        await S().store.create_run({"id": rid, "scenario_id": sc["id"], "version": 1, "user_id": user["user_id"], "username": user["username"], "hub_name": None,
                                    "target": "hub", "build_label": "", "purpose": "design", "status": "running", "phase": "saving", "order_count": len(p["orders"]),
                                    "options": {"imported": True, "viewdata": True}, "env": env, "name": name, "description": "From a message file", "kind": "capture"})
        rec = RunRecorder(rid, None)
        rec.add_block(1, len(p["orders"]), 0)
        rows, loop = p["rows"], asyncio.get_running_loop()
        nbytes = chunks = 0
        for seq, i in enumerate(range(0, len(rows), 20000)):
            blob = await loop.run_in_executor(None, encode_chunk, rows[i:i + 20000])
            await S().store.put_chunk(rid, "responses", seq, 0, blob); nbytes += len(blob); chunks += 1
        sends = [(i, ms, "SEND", "") for i, ms in enumerate(p["sends"])]
        for seq, i in enumerate(range(0, len(sends), 20000)):
            part = sends[i:i + 20000]
            await S().store.put_chunk(rid, "sends", seq, len(part), await loop.run_in_executor(None, encode_chunk, part))
        await S().store.update_run(rid, sent=len(p["orders"]), responses=len(rows), blocks=[list(b) for b in rec.blocks], evidence_bytes=nbytes, evidence_chunks=chunks, phase="analyzing")
        try:
            res = await S()._analyze(rid)
            from .runner import _slim_cmp
            await S().store.update_run(rid, status="done", phase="done", summary=res["summary"], rule_results=res["rule_results"],
                                       verdict={**res["verdict"], "comparison": _slim_cmp(res.get("comparison"))}, finished_at=True)
        except Exception as e:
            logger.error("viewdata analysis failed: %s", e, exc_info=True)
            await S().store.update_run(rid, status="done", phase="done", error=f"Saved, but grading failed: {type(e).__name__}: {e}"[:500], finished_at=True)
    except Exception:
        try:
            await S().store.delete_scenario(sc["id"])
        except Exception:
            logger.exception("could not remove the half-imported scenario %s", sc["id"])
        raise
    return {"saved": True, "scenario_id": sc["id"], "scenario_name": name, "run_id": rid}


@router.post("/import-viewdata", status_code=201)
@_wrap
async def import_viewdata(body: ViewdataIn, user: dict = Depends(get_current_user)):
    """A message file (every message in and out, one per line), sent as text: for files up to ~200 MB.  Bigger files are loaded in the
    Orders tab (stored on the server, typed, selected) and turned into a scenario from there."""
    from . import viewdata as VD
    if len(body.text) > 200_000_000:
        raise ScnError(413, "The file is larger than 200 MB: load it in the Orders tab (Message types) and make the scenario from there.")
    p = await asyncio.get_running_loop().run_in_executor(None, VD.parse, body.text)
    info = VD.summary(p)
    if body.dry_run:
        return _pub({"saved": False, **info, "sample": [m[:60].rstrip() for m in p["orders"][:5]]})
    if not p["orders"]:
        raise ScnError(400, "No order message (0001 / 0002 / 0003 / 0065) was found in the file. " + (f"{info['unreadable_lines']} lines were not readable as messages." if info["unreadable_lines"] else ""))
    segs = VD.segments_from(p["sends"]) if info["has_times"] else []
    if len(segs) > 1:
        cohorts, off = [], 0
        for sg in segs:
            cohorts.append({"name": VD.burst_name(sg["start_ms"], sg["count"]), "messages": p["orders"][off:off + sg["count"]], "source": "viewdata", "notes": ""})
            off += sg["count"]
        options = {"segments": [{k: v for k, v in sg.items()} for sg in segs], "max_gap_s": 60, "quiet_s": 5, "order_ms_z": VD.pack_times(p["sends"])}
    else:
        cohorts = [{"name": "Orders", "messages": p["orders"], "source": "viewdata", "notes": f"{len(p['orders']):,} orders read from the file"}]
        options = {"max_gap_s": 60, "quiet_s": 5, "order_ms_z": VD.pack_times(p["sends"])} if info["has_times"] and len(p["sends"]) > 1 else {}
    name = (body.name or "Message file").strip()[:100]
    r = await _store_viewdata(user, name, (body.description + "\n" if body.description else "") + "Made from a message file.", p, cohorts, options, {"viewdata": True})
    return _pub({**r, **info})


# ------------------------------------------------------------------------------------------------ a stored message file -> scenario
SM = None                                   # the session manager (set by wiring): it holds the stored, typed file
_file_jobs: Dict[tuple, dict] = {}
FILE_MAX_ORDERS = int(os.getenv("VIEWDATA_SCENARIO_MAX_ORDERS", "500000"))


class FromFileIn(BaseModel):
    hub_name: str
    name: str = ""
    max_gap_s: float = Field(60, ge=1, le=3600)


async def _file_to_scenario(user: dict, hub: str, name: str, max_gap_s: float, job: dict) -> dict:
    """The order lines of the selected message types, in file order, with the time each would go out; every answer line (0172, 0105, ...)
    of the file attached to the order whose reference it echoes.  Only chunks that hold such lines are read; the types and times come
    from the arrays written at upload."""
    import numpy as np
    import msgindex as X
    from order_store import _binary
    from . import viewdata as VD
    from .fields import RESPONSE_TYPES
    sm, uid = SM, user["user_id"]
    meta = await sm.get_batch_meta(uid, hub, raw=True)
    if not meta or meta.get("layout") != 2:
        raise ScnError(404, "No file is stored for this hub")
    if not meta.get("typed"):
        raise ScnError(409, "This file was stored before message types were counted: load it again.")
    lay = X.Layout.from_doc(meta.get("vlayout"))
    sel = set(meta["sel"]["ids"]) if meta.get("sel") else None
    want_o, want_a = np.zeros(256, bool), np.zeros(256, bool)
    n_orders = 0
    for it in meta["types"]:
        if it["family"] != "SLE":
            continue
        if it["code"] in REQ_TYPES and (sel is None or it["id"] in sel):
            want_o[it["id"]] = True; n_orders += int(it["count"])
        elif it["code"] in RESPONSE_TYPES:
            want_a[it["id"]] = True
    if not n_orders:
        raise ScnError(400, "The selected message types contain no order (0001 / 0002 / 0003 / 0065).")
    if n_orders > FILE_MAX_ORDERS:
        raise ScnError(413, f"{n_orders:,} orders is more than one scenario holds ({FILE_MAX_ORDERS:,}, VIEWDATA_SCENARIO_MAX_ORDERS). "
                            "Choose fewer message types, or load a smaller part of the file.")
    nch = int(meta["chunks"])
    binr = _binary(sm.redis)
    orders: List[str] = []
    otimes: List[int] = []
    index: Dict[str, int] = {}
    rows: List[tuple] = []
    unmatched = 0
    carry, last = (-1, 0), -1
    job.update(total=nch, done=0, phase="reading the file")
    for c in range(nch):
        blob = await binr.get(sm._bk(uid, hub, f":t{c}"))
        if blob is None:
            raise ScnError(409, f"The stored file is incomplete (part {c + 1} of {nch} is missing): load it again.")
        ids_a, t = await asyncio.to_thread(sm._unpack_aux, blob)
        tt, carry = X.day_unwrap(t, carry)
        filled, last = X.fill_forward(tt, last)
        mo, ma = want_o[ids_a], want_a[ids_a]
        loc = np.flatnonzero(mo | ma)
        if len(loc):
            raw = await sm.redis.get(sm._bk(uid, hub, f":c{c}"))
            if raw is None:
                raise ScnError(409, f"The stored file is incomplete (part {c + 1} of {nch} is missing): load it again.")
            lines = await asyncio.to_thread(sm._unpack_chunk, raw)
            for j in loc:
                j = int(j)
                fam, code, p, _t = X.classify(lines[j], lay)
                if not fam:
                    continue
                msg = lines[j][p:]
                if mo[j]:
                    index[msg[:16]] = len(orders); orders.append(msg); otimes.append(int(filled[j]))
                else:
                    i = index.get(msg[:16])
                    if i is None:
                        unmatched += 1
                    else:
                        rows.append((i, int(filled[j]), code, msg))
        job["done"] = c + 1
        if c % 20 == 0:
            await asyncio.sleep(0)
    job.update(phase="saving the scenario")
    ot = np.asarray(otimes, dtype=np.int64)
    timed = bool((ot >= 0).any())
    if timed:
        t0 = int(ot[ot >= 0][0])
        send = np.maximum.accumulate(np.where(ot >= 0, ot - t0, 0))
        sends = [int(x) for x in send]
        rows = [(i, max(int(sends[i]), (ms - t0) if ms >= 0 else sends[i]), code, msg) for i, ms, code, msg in rows]
    else:
        sends = list(range(len(orders)))
        rows = [(i, sends[i], code, msg) for i, _ms, code, msg in rows]
    p = {"orders": orders, "sends": sends, "rows": rows}
    segs = VD.segments_from(sends) if timed else []
    if len(segs) > 1:
        cohorts, off = [], 0
        for sg in segs:
            cohorts.append({"name": VD.burst_name(sg["start_ms"], sg["count"]), "messages": orders[off:off + sg["count"]], "source": "viewdata", "notes": ""})
            off += sg["count"]
        options = {"segments": segs, "max_gap_s": float(max_gap_s), "quiet_s": 5, "order_ms_z": VD.pack_times(sends)}
    else:
        cohorts = [{"name": "Orders", "messages": orders, "source": "viewdata", "notes": f"{len(orders):,} orders from the file"}]
        options = {"max_gap_s": float(max_gap_s), "quiet_s": 5, "order_ms_z": VD.pack_times(sends)} if timed and len(sends) > 1 else {}
    src = (meta.get("times") or {}).get("source") or "none"
    env = {"viewdata": True, "timing": src if timed else "none", "unmatched_answers": unmatched}
    nm = (name or meta.get("filename") or "Message file").rsplit(".", 1)[0].strip()[:100] or "Message file"
    r = await _store_viewdata(user, nm, f"Made from {meta.get('filename') or 'a message file'}.", p, cohorts, options, env)
    return {**r, "orders": len(orders), "responses": len(rows), "unmatched_answers": unmatched, "bursts": max(1, len(segs)), "timed": timed,
            "span_ms": int(sends[-1]) if sends else 0}


@router.post("/from-file", status_code=202)
@_wrap
async def from_file(body: FromFileIn, user: dict = Depends(get_current_user)):
    """Make a scenario (orders in time order, bursts that keep the file's pauses) plus a finished run from the file stored for a hub.
    Runs in the background: poll /from-file/status."""
    if SM is None:
        raise ScnError(503, "Not available yet")
    key = (user["user_id"], body.hub_name)
    cur = _file_jobs.get(key)
    if cur and cur["status"] == "running":
        raise ScnError(409, "A scenario is already being made from this file")
    if not await SM.get_batch_meta(user["user_id"], body.hub_name, raw=True):
        raise ScnError(404, "No file is stored for this hub")
    job = {"status": "running", "done": 0, "total": 0, "phase": "starting", "result": None, "error": None}
    _file_jobs[key] = job

    async def run():
        try:
            job["result"] = await _file_to_scenario(user, body.hub_name, body.name, body.max_gap_s, job)
            job["status"] = "done"
        except ScnError as e:
            job["status"], job["error"] = "error", str(e.detail)
        except Exception as e:
            logger.exception("making a scenario from the stored file failed")
            job["status"], job["error"] = "error", f"{type(e).__name__}: {e}"[:300]
    asyncio.create_task(run())
    return {"started": True}


@router.get("/from-file/status")
@_wrap
async def from_file_status(hub_name: str, user: dict = Depends(get_current_user)):
    return _pub(_file_jobs.get((user["user_id"], hub_name)) or {"status": "none"})


@router.get("/{sid:int}/export")
@_wrap
async def export(sid: int, version: Optional[int] = None, user: dict = Depends(get_current_user)):
    """Scenario as one JSON document (orders compressed): for git, review, or moving to an offline server."""
    sc = await S().scenario_for(sid, user)
    v = version or sc["current_version"]
    ver = await S().store.get_version(sid, v)
    if ver is None:
        raise ScnError(404, "No such version")
    msgs = await S().store.load_orders(sid, v)
    blob = zlib.compress("\n".join(msgs).encode("latin-1", "replace"), 6)
    return _pub({"format": "marketsim-scenario", "format_version": 1, "name": sc["name"], "description": sc["description"], "version": v,
                 "spec": ver["spec"], "orders_hash": ver["orders_hash"], "order_count": ver["order_count"],
                 "expected": await S().store.get_expected(sid, v),
                 "orders_zlib_b64": base64.b64encode(blob).decode()})


@router.post("/import", status_code=201)
@_wrap
async def import_scenario(doc: dict, user: dict = Depends(get_current_user)):
    if doc.get("format") != "marketsim-scenario" or doc.get("format_version") != 1:
        raise ScnError(400, "Not a marketsim scenario export")
    try:
        msgs = zlib.decompress(base64.b64decode(doc["orders_zlib_b64"])).decode("latin-1").split("\n")
    except Exception:
        raise ScnError(400, "The orders block is damaged")
    spec = doc.get("spec") or {}
    cohorts, off = [], 0
    for c in spec.get("cohorts", []):
        n = int(c["count"])
        cohorts.append({"name": c.get("name"), "messages": msgs[off:off + n], "recipe": c.get("recipe"), "seed": c.get("seed"), "source": c.get("source", "import"),
                        "notes": c.get("notes", "")})
        off += n
    if off != len(msgs):
        raise ScnError(400, "Cohort sizes do not match the orders")
    base = (doc.get("name") or "Imported").strip()[:100]
    name, n = base, 1
    while True:
        try:
            sc = await S().store.create_scenario(user["user_id"], user["username"], name, doc.get("description", ""))
            break
        except DuplicateScenarioName:
            n += 1
            name = f"{base} ({n})"
    v = await S().create_version(sc, user, cohorts, spec.get("rules"), spec.get("policy"), spec.get("options"), "imported")
    if doc.get("orders_hash") and (await S().store.get_version(sc["id"], v))["orders_hash"] != doc["orders_hash"]:
        logger.warning("imported scenario %s: orders hash differs from the export (order ids are normalised)", sc["id"])
    if isinstance(doc.get("expected"), dict) and doc["expected"]:        # what each order is expected to do travels with the scenario
        try:
            n_all = sum(len(c["messages"]) for c in cohorts)
            await S().store.put_expected(sc["id"], v, E.validate_expected(doc["expected"], n_all, len(cohorts)), user["username"])
        except Exception:  # noqa: BLE001 - a stale expectation block must not stop the import
            logger.warning("imported scenario %s: its expected results could not be restored", sc["id"], exc_info=True)
    imported = []
    for pk in doc.get("runs") or []:
        try:
            imported.append(await _import_run(sc, user, v, pk))
        except Exception:
            logger.exception("importing a run of '%s' failed", name)
    return {"id": sc["id"], "name": name, "version": v, "runs_imported": len(imported), "run_ids": imported}


# ------------------------------------------------------------------------------------------------ promote existing orders
@router.post("/promote/preview")
@_wrap
async def promote_preview(body: PromoteIn, user: dict = Depends(get_current_user)):
    """Orders tab -> cohort: take already sent orders and what the hub answered, propose expectations from it."""
    if _history_fn is None or _redis_fn is None:
        raise ScnError(503, "Order history is not available")
    recs: List[dict] = []
    if body.order_ids:
        r = _redis_fn()
        pipe = r.pipeline()
        for oid in body.order_ids[:200000]:
            pipe.get(f"order_data:{user['user_id']}:{body.hub_name}:{oid}")
        recs = [json.loads(x) for x in await pipe.execute() if x]
        import order_store
        raws = await order_store.get_many(_redis_fn(), user["user_id"], body.hub_name, [r.get("order_id") for r in recs if "raw_order_data" not in r])
        for r in recs:
            r.setdefault("raw_order_data", raws.get(r.get("order_id")))
    else:
        off = 0
        while len(recs) < body.limit:
            page = await _history_fn(user["user_id"], body.hub_name, min(2000, body.limit - len(recs)), off)
            if not page:
                break
            recs.extend(page)
            off += len(page)
    recs = [r for r in recs if isinstance(r.get("raw_order_data"), str) and r["raw_order_data"][16:20] == "0001" and len(r["raw_order_data"]) >= 227]
    if not recs:
        raise ScnError(404, "No 0001 orders found for that selection")
    recs.sort(key=lambda r: str(r.get("order_id")))
    msgs = [r["raw_order_data"] for r in recs]
    table = E.OrderTable.from_messages(msgs, [len(msgs)])
    rows = [(i, resp.get("type", ""), resp.get("data", "")) for i, r in enumerate(recs) for resp in (r.get("responses") or [])]
    grade = E.grade_rows(table, rows)
    props = analysis.propose_rules(grade, table)
    token = secrets.token_urlsafe(16)
    payload = zlib.compress(json.dumps({"name": body.name, "messages": msgs, "rules": props}).encode("latin-1", "replace"), 3)
    await _redis_fn().set(f"scn_promote:{user['user_id']}:{token}", payload, ex=3600)
    return {"token": token, "orders": len(msgs), "summary": E.summarize(grade, table), "proposals": props,
            "note": "Responses are those recorded in the order history; a response the history discarded as a duplicate is not part of this."}


@router.post("/{sid:int}/promote")
@_wrap
async def promote_add(sid: int, body: PromoteAdd, user: dict = Depends(get_current_user)):
    sc = await S().scenario_for(sid, user, edit=True)
    raw = await _redis_fn().get(f"scn_promote:{user['user_id']}:{body.token}")
    if not raw:
        raise ScnError(404, "The promotion expired; preview again")
    d = json.loads(zlib.decompress(raw if isinstance(raw, bytes) else raw.encode("latin-1")).decode("latin-1"))
    cur = await S().store.get_version(sid, sc["current_version"]) if sc["current_version"] else None
    cohorts = [{"keep_index": i, "name": c["name"], "notes": c.get("notes", "")} for i, c in enumerate(cur["spec"]["cohorts"])] if cur else []
    cohorts.append({"name": body.name or d["name"], "messages": d["messages"], "source": "promote"})
    ci = len(cohorts) - 1
    rules = list(cur["spec"].get("rules", [])) if cur else []
    n = len(rules)
    for p in d["rules"]:
        if p["id"] in body.accept:
            r = {k: v for k, v in p.items() if k not in ("evidence", "recommended")}
            if r.get("cohort") is not None:
                r["cohort"] = ci
            r["id"] = f"r{n + 1}"
            n += 1
            rules.append(r)
    v = await S().create_version(sc, user, cohorts, rules, None, None, f"promoted {len(d['messages'])} orders from Orders")
    return {"version": v, "rules_added": len(rules) - (len(cur["spec"].get("rules", [])) if cur else 0)}


# ------------------------------------------------------------------------------------------------ capture (record / stop)
@router.post("/capture/start")
@_wrap
async def capture_start(body: CaptureIn, user: dict = Depends(get_current_user)):
    return await S().capture.start(user, body.hub_name, body.name, body.description, body.max_minutes, body.tz_offset_min)


@router.post("/capture/marker")
@_wrap
async def capture_marker(body: MarkerIn, user: dict = Depends(get_current_user)):
    """The browser tells a running recording what the operator did (file loaded / send pressed) so the replay can show it."""
    return S().capture.marker(user["user_id"], body.kind, body.label, body.count)


@hot_router.get("/capture/status")
@_wrap
async def capture_status(user: dict = Depends(get_current_user)):
    out = S().capture.status(user["user_id"])
    if not out["active"]:
        out["last"] = S().capture.last(user["user_id"])
    return _pub(out)


@router.get("/capture/live")
@_wrap
async def capture_live(user: dict = Depends(get_current_user)):
    c = S().capture.get(user["user_id"])
    return _pub({"active": bool(c), "timeline": c.tl.to_doc(live=True) if c else None, "status": S().capture.status(user["user_id"])})


@router.post("/capture/stop")
@_wrap
async def capture_stop(user: dict = Depends(get_current_user)):
    return _pub(await S().capture.stop(user, "stopped by user"))


# ------------------------------------------------------------------------------------------------ timelines, trend, run packages
@router.get("/runs/{run_id}/timeline")
@_wrap
async def run_timeline(run_id: str, user: dict = Depends(get_current_user)):
    run, _ = await _run_for(run_id, user)
    tl = S().live_tl.get(run_id)
    if tl is not None:
        return _pub({"live": True, "run": {"id": run_id, "name": run["name"], "status": run["status"]}, "timeline": tl.to_doc(live=True)})
    doc = await S().store.get_timeline(run_id)
    return _pub({"live": False, "run": {"id": run_id, "name": run["name"], "status": run["status"], "started_at": run["started_at"]}, "timeline": doc})


@router.get("/{sid:int}/trend")
@_wrap
async def trend(sid: int, months: int = Query(12, ge=1, le=120), target: Optional[str] = None, user: dict = Depends(get_current_user)):
    """Latency / throughput of every finished run of this scenario, oldest first (e.g. one run a month for a year)."""
    await S().scenario_for(sid, user)
    import datetime as _dt
    cut = _dt.datetime.now(_dt.timezone.utc) - _dt.timedelta(days=31 * months)
    runs = [r for r in await S().store.list_runs(sid, limit=500) if r["status"] == "done" and r["started_at"] >= cut and (not target or r["target"] == target)]
    runs.reverse()
    pts = []
    for r in runs:
        st = r.get("tl_stats") or {}
        lat = st.get("latency_ms") or {}
        pts.append({"run_id": r["id"], "name": r["name"], "at": r["started_at"], "kind": r["kind"], "target": r["target"], "hub": r["hub_name"],
                    "build": r["build_label"], "orders": r["order_count"], "responses": r["responses"],
                    "p50": lat.get("p50"), "p99": lat.get("p99"), "max": lat.get("max"), "mean": lat.get("mean"),
                    "recv_avg": st.get("recv_per_s_avg"), "recv_peak": st.get("recv_per_s_peak"), "sent_avg": st.get("sent_per_s_avg"),
                    "duration_s": st.get("duration_s"), "unanswered": st.get("unanswered"),
                    "state": (r["verdict"] or {}).get("state"), "diff_orders": (r["verdict"] or {}).get("diff_orders")})
    return _pub({"points": pts})


async def _run_package(run_id: str) -> dict:
    run = await S().store.get_run(run_id)
    ev = {}
    for kind in ("responses", "sends"):
        ev[kind] = [base64.b64encode(await S().store.get_chunk(run_id, kind, q)).decode() for q in await S().store.chunk_seqs(run_id, kind)]
    keep = ("name", "description", "kind", "target", "hub_name", "build_label", "purpose", "version", "order_count", "sent", "responses",
            "blocks", "env", "summary", "rule_results", "verdict", "timeline", "evidence_bytes", "evidence_chunks", "started_at", "manual")
    return {"run": {k: run.get(k) for k in keep}, "evidence": ev}


@router.get("/runs/{run_id}/package")
@_wrap
async def run_package(run_id: str, user: dict = Depends(get_current_user)):
    await _run_for(run_id, user)
    return _pub({"format": "marketsim-run", "format_version": 1, **await _run_package(run_id)})


async def _import_run(sc: dict, user: dict, version: int, pk: dict) -> str:
    import datetime as _dt
    import uuid as _uuid
    r = pk["run"]
    rid = str(_uuid.uuid4())
    await S().store.create_run({"id": rid, "scenario_id": sc["id"], "version": version, "user_id": user["user_id"], "username": user["username"],
                                "hub_name": r.get("hub_name"), "target": r.get("target") or "hub", "build_label": r.get("build_label") or "",
                                "purpose": r.get("purpose") or "design", "status": "running", "phase": "importing", "order_count": r.get("order_count") or 0,
                                "options": {"imported": True}, "env": r.get("env"), "name": r.get("name") or "Imported run",
                                "description": r.get("description") or "", "kind": r.get("kind") or "run"})
    n = 0
    for kind, chunks in (pk.get("evidence") or {}).items():
        if kind not in ("responses", "sends"):
            continue
        for q, b in enumerate(chunks):
            await S().store.put_chunk(rid, kind, q, 0, base64.b64decode(b))
            n += 1
    await S().store.update_run(rid, status="done", phase="done", sent=r.get("sent") or 0, responses=r.get("responses") or 0, blocks=r.get("blocks"),
                               summary=r.get("summary"), rule_results=r.get("rule_results"), verdict=r.get("verdict"), timeline=r.get("timeline"), manual=r.get("manual") or {},
                               evidence_bytes=r.get("evidence_bytes") or 0, evidence_chunks=r.get("evidence_chunks") or 0, finished_at=True)
    try:
        st = r.get("started_at")
        if st:
            await S().store.set_run_times(rid, _dt.datetime.fromisoformat(str(st).replace("Z", "+00:00")).timestamp())
    except Exception:
        logger.warning("imported run: could not restore its start time")
    return rid


@router.get("/{sid:int}/package")
@_wrap
async def scenario_package(sid: int, run_ids: Optional[str] = None, user: dict = Depends(get_current_user)):
    """Scenario + the chosen runs (default: all finished runs) as ONE document: orders, responses, timelines, results.
    Another user imports it and can replay every run and run the scenario again to compare."""
    await S().scenario_for(sid, user)                 # access check
    doc = await export(sid, None, user)
    want = set(run_ids.split(",")) if run_ids else None
    runs = [r for r in await S().store.list_runs(sid, limit=500) if r["status"] == "done" and (want is None or r["id"] in want)]
    runs.reverse()
    doc["format"] = "marketsim-scenario"
    doc["runs"] = [await _run_package(r["id"]) for r in runs]
    return _pub(doc)


class CopyIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)


@router.post("/{sid:int}/copy", status_code=201)
@_wrap
async def copy_scenario(sid: int, body: CopyIn, user: dict = Depends(get_current_user)):
    """A new scenario made of this one: the same orders, bursts, rules and expected results (response fields, database values, waits) under a new name.
    Runs are NOT copied: a copy starts with no history, and its own expected results are judged against its own runs."""
    await S().scenario_for(sid, user)
    doc = await export(sid, None, user)
    doc["format"] = "marketsim-scenario"
    name = body.name.strip()
    doc["name"] = name
    mine = [x for x in (await S().store.list_scenarios(user["user_id"], False)) if str(x["name"]).strip().lower() == name.lower()]
    if mine:
        raise ScnError(409, "You already have a scenario with that name")
    return await import_scenario(doc, user)


# ------------------------------------------------------------------------------------------------ groups (ordered suites)
async def _group_for(gid: int, user: dict, edit: bool = False) -> dict:
    g = await S().store.get_group(gid)
    if g is None or not (user["role"] == "admin" or g["owner_id"] == user["user_id"] or (g["shared"] and not edit)):
        raise ScnError(404, "No such scenario group")
    return g


async def _run_items(user: dict, run_ids: List[str]) -> list:
    """A run group entry: the run (so its exact version is replayed) with the names shown in lists."""
    out = []
    for rid in run_ids:
        run, sc = await _run_for(rid, user)
        out.append({"scenario_id": sc["id"], "name": sc["name"], "run_id": rid, "run_name": run.get("name") or rid[:8], "version": run["version"]})
    return out


async def _group_items(user: dict, ids: List[int]) -> list:
    out = []
    for i in ids:
        sc = await S().scenario_for(i, user)
        out.append({"scenario_id": i, "name": sc["name"]})
    return out


@router.get("/groups")
@_wrap
async def list_groups(user: dict = Depends(get_current_user)):
    return _pub({"groups": await S().store.list_groups(user["user_id"], user["role"] == "admin")})


@router.post("/groups", status_code=201)
@_wrap
async def create_group(body: GroupIn, user: dict = Depends(get_current_user)):
    if not body.name:
        raise ScnError(400, "A group needs a name")
    items = await (_run_items(user, body.run_ids) if body.run_ids is not None else _group_items(user, body.scenario_ids or []))
    try:
        g = await S().store.create_group(user["user_id"], user["username"], body.name, body.description or "", items, bool(body.shared))
    except Exception as e:
        if "scn_groups_owner_name_unique" in str(e):
            raise ScnError(409, "You already have a group with that name")
        raise
    return _pub(g)


@router.put("/groups/{gid:int}")
@_wrap
async def update_group(gid: int, body: GroupIn, user: dict = Depends(get_current_user)):
    await _group_for(gid, user, edit=True)
    items = await _run_items(user, body.run_ids) if body.run_ids is not None else (await _group_items(user, body.scenario_ids) if body.scenario_ids is not None else None)
    await S().store.update_group(gid, name=body.name, description=body.description, items=items, shared=body.shared)
    return _pub(await S().store.get_group(gid))


@router.delete("/groups/{gid:int}")
@_wrap
async def delete_group(gid: int, user: dict = Depends(get_current_user)):
    await _group_for(gid, user, edit=True)
    await S().store.delete_group(gid)
    return {"ok": True}


@router.post("/groups/{gid:int}/run", status_code=202)
@_wrap
async def run_group(gid: int, body: GroupRunIn, user: dict = Depends(get_current_user)):
    """Run the group's scenarios one after another (a campaign: results per scenario, optional reset gates in between)."""
    g = await _group_for(gid, user)
    ids = [i["scenario_id"] for i in g["items"]]
    pins = [i.get("version") for i in g["items"]]
    return _pub(await S().start_campaign(user, f"{g['name']} · {__import__('datetime').datetime.now().strftime('%Y-%m-%d %H:%M')}", ids, body.build_label,
                                         body.target, body.hub_name, body.reset_mode, body.options, pins, [i.get("run_name") for i in g["items"]], gid))
