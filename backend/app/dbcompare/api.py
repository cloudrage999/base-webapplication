"""HTTP API of the Database Compare: /api/dbcompare/...

Every route checks the caller's role in the project (owner / editor / viewer; administrators see everything) on the
server. Stored passwords never leave the backend. Errors carry a stable code in the X-Error-Code header.
"""
from __future__ import annotations

import asyncio
import csv
import hashlib
import io
import json
import time
from typing import Any, Dict, List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from auth import get_current_user

from . import canon as C
from . import history, reports, suggest
from .adapters import AdapterError, clean_params, make
from .filters import FilterError, col_ref, dataset_from, describe
from .store import DEFAULT_POLICIES, Store, js

router = APIRouter(prefix="/api/dbcompare", tags=["database-comparison"])
_store: Optional[Store] = None
_audit = None
ENVIRONMENTS = ("production", "staging", "test", "development")
ACTIVE = ("queued", "running", "pause_requested", "resume_requested", "cancel_requested")
FINISHED = ("completed", "completed_with_warnings", "partially_completed", "failed", "cancelled", "invalidated")


def configure(store: Store, audit_log) -> None:
    global _store, _audit
    _store, _audit = store, audit_log


def S() -> Store:
    if _store is None:
        raise err(503, "unavailable", "Database Compare is not available: its tables could not be prepared (database not ready?). It retries by itself.")
    return _store


def err(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status, detail=message, headers={"X-Error-Code": code})


def audit(user: Dict[str, Any], event: str, detail: str, severity: str = "info") -> None:
    if _audit is not None:
        try:
            _audit.write_audit_background(user["user_id"], user.get("username"), event, detail[:900], None, severity)
        except Exception:
            pass


def _secret(pw: str) -> str:
    from config import settings
    return settings.encrypt_password(pw) if pw else ""


def _plain(secret: str) -> str:
    from config import settings
    return settings.decrypt_password(secret) if secret else ""


# ==================================================================================================================================
# authorization
RANK = {"viewer": 1, "editor": 2, "owner": 3}


async def project_role(user: Dict[str, Any], pid: int) -> Optional[str]:
    p = await S().one("SELECT owner_id FROM dbc_projects WHERE id = :p", p=pid)
    if not p:
        return None
    if user.get("role") == "admin" or p["owner_id"] == user["user_id"]:
        return "owner"
    r = await S().val("SELECT role FROM dbc_project_members WHERE project_id = :p AND user_id = :u", p=pid, u=user["user_id"])
    return r


async def need(user: Dict[str, Any], pid: int, level: str = "viewer") -> str:
    r = await project_role(user, pid)
    if r is None:
        raise err(404, "not_found", "Project not found")             # never reveal projects the caller cannot see
    if RANK[r] < RANK[level]:
        raise err(403, "forbidden", f"This needs the {level} role in the project (you are {r}).")
    return r


async def _conn(cid: int) -> Dict[str, Any]:
    c = await S().one("SELECT * FROM dbc_connections WHERE id = :c", c=cid)
    if not c:
        raise err(404, "not_found", "Connection not found")
    return c


def public_conn(c: Dict[str, Any]) -> Dict[str, Any]:
    d = {k: v for k, v in c.items() if k != "secret"}
    d["has_password"] = bool(c.get("secret"))
    return d


# ==================================================================================================================================
# overview
@router.get("/overview")
async def overview(user=Depends(get_current_user)):
    s = S()
    admin = user.get("role") == "admin"
    vis = "TRUE" if admin else "(p.owner_id = :u OR EXISTS (SELECT 1 FROM dbc_project_members m WHERE m.project_id = p.id AND m.user_id = :u))"
    projects = await s.all(f"SELECT p.id, p.name, p.status, p.updated_at, (SELECT COUNT(*) FROM dbc_connections c WHERE c.project_id = p.id AND NOT c.archived) AS connections, "
                           f"(SELECT COUNT(*) FROM dbc_mappings m WHERE m.project_id = p.id AND NOT m.archived) AS mappings, "
                           f"(SELECT COUNT(*) FROM dbc_runs r WHERE r.project_id = p.id) AS runs FROM dbc_projects p WHERE {vis} ORDER BY p.updated_at DESC", u=user["user_id"])
    ids = [p["id"] for p in projects] or [0]
    recent = await s.all("SELECT r.id, r.project_id, r.name, r.status, r.phase, r.progress, r.summary, r.created_at, r.finished_at, p.name AS project "
                         "FROM dbc_runs r JOIN dbc_projects p ON p.id = r.project_id WHERE r.project_id = ANY(:ids) ORDER BY r.id DESC LIMIT 12", ids=ids)
    tot = await s.one("SELECT COUNT(*) FILTER (WHERE status = ANY(:act)) AS active, COUNT(*) FILTER (WHERE status IN ('completed','completed_with_warnings')) AS ok, "
                      "COUNT(*) FILTER (WHERE status IN ('failed','partially_completed')) AS failed, COALESCE(SUM((summary->>'differences')::bigint), 0) AS differences, "
                      "COALESCE(SUM((summary->>'rows_source')::bigint + (summary->>'rows_target')::bigint), 0) AS rows FROM dbc_runs WHERE project_id = ANY(:ids)",
                      ids=ids, act=list(ACTIVE))
    pol = await s.policies()
    return {"projects": projects, "recent_runs": recent, "totals": tot, "kill_switch": pol["kill_switch"], "is_admin": admin}


# ==================================================================================================================================
# projects
class ProjectIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=120)
    description: str = Field("", max_length=4000)
    tags: List[str] = Field(default_factory=list, max_length=20)


class ProjectPatch(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    version: int
    name: Optional[str] = Field(None, min_length=1, max_length=120)
    description: Optional[str] = Field(None, max_length=4000)
    tags: Optional[List[str]] = Field(None, max_length=20)
    status: Optional[Literal["active", "archived"]] = None
    default_source_id: Optional[int] = None
    default_target_id: Optional[int] = None


@router.get("/projects")
async def list_projects(include_archived: bool = False, user=Depends(get_current_user)):
    admin = user.get("role") == "admin"
    vis = "TRUE" if admin else "(p.owner_id = :u OR EXISTS (SELECT 1 FROM dbc_project_members m WHERE m.project_id = p.id AND m.user_id = :u))"
    st = "" if include_archived else " AND p.status = 'active'"
    rows = await S().all(f"SELECT p.*, u.username AS owner_name, (SELECT COUNT(*) FROM dbc_connections c WHERE c.project_id = p.id AND NOT c.archived) AS connections, "
                         f"(SELECT COUNT(*) FROM dbc_mappings m WHERE m.project_id = p.id AND NOT m.archived) AS mappings, "
                         f"(SELECT COUNT(*) FROM dbc_runs r WHERE r.project_id = p.id) AS runs, "
                         f"(SELECT r.status FROM dbc_runs r WHERE r.project_id = p.id ORDER BY r.id DESC LIMIT 1) AS last_run_status "
                         f"FROM dbc_projects p LEFT JOIN users u ON u.id = p.owner_id WHERE {vis}{st} ORDER BY p.updated_at DESC", u=user["user_id"])
    for r in rows:
        r["my_role"] = await project_role(user, r["id"])
    return {"projects": rows}


@router.post("/projects", status_code=201)
async def create_project(body: ProjectIn, user=Depends(get_current_user)):
    tags = sorted({t.strip()[:30] for t in body.tags if t.strip()})
    try:
        p = await S().returning("INSERT INTO dbc_projects (name, description, owner_id, tags) VALUES (:n, :d, :o, CAST(:t AS JSONB)) RETURNING *",
                                n=body.name, d=body.description, o=user["user_id"], t=js(tags))
    except Exception as e:
        if "dbc_projects_name" in str(e):
            raise err(409, "duplicate", f"You already have an active project named {body.name!r}")
        raise
    await S().exec("INSERT INTO dbc_project_members (project_id, user_id, role) VALUES (:p, :u, 'owner') ON CONFLICT DO NOTHING", p=p["id"], u=user["user_id"])
    audit(user, "dbc_project_created", f"project #{p['id']} {body.name!r}")
    return p


@router.get("/projects/{pid}")
async def get_project(pid: int, user=Depends(get_current_user)):
    role = await need(user, pid)
    p = await S().one("SELECT p.*, u.username AS owner_name FROM dbc_projects p LEFT JOIN users u ON u.id = p.owner_id WHERE p.id = :p", p=pid)
    p["members"] = await S().all("SELECT m.user_id, m.role, m.added_at, u.username FROM dbc_project_members m LEFT JOIN users u ON u.id = m.user_id WHERE m.project_id = :p ORDER BY m.added_at", p=pid)
    p["my_role"] = role
    return p


@router.patch("/projects/{pid}")
async def patch_project(pid: int, body: ProjectPatch, user=Depends(get_current_user)):
    await need(user, pid, "owner" if body.status is not None else "editor")
    sets, prm = [], {"p": pid, "v": body.version}
    for f in ("name", "description", "status", "default_source_id", "default_target_id"):
        v = getattr(body, f)
        if v is not None:
            sets.append(f"{f} = :{f}"); prm[f] = v
    if body.tags is not None:
        sets.append("tags = CAST(:tags AS JSONB)"); prm["tags"] = js(sorted({t.strip()[:30] for t in body.tags if t.strip()}))
    for f in ("default_source_id", "default_target_id"):
        if getattr(body, f) is not None and (await _conn(getattr(body, f)))["project_id"] != pid:
            raise err(400, "invalid", "The default connection must belong to this project")
    if not sets:
        return await get_project(pid, user)
    r = await S().returning(f"UPDATE dbc_projects SET {', '.join(sets)}, version = version + 1, updated_at = now() WHERE id = :p AND version = :v RETURNING id", **prm)
    if not r:
        raise err(409, "conflict", "Someone changed this project meanwhile: reload it and try again")
    audit(user, "dbc_project_updated", f"project #{pid}: {', '.join(s.split(' =')[0] for s in sets)}")
    return await get_project(pid, user)


class MemberIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    username: str = Field(min_length=1, max_length=100)
    role: Literal["owner", "editor", "viewer"]


@router.post("/projects/{pid}/members")
async def add_member(pid: int, body: MemberIn, user=Depends(get_current_user)):
    await need(user, pid, "owner")
    u = await S().one("SELECT id, username FROM users WHERE lower(username) = lower(:n) AND COALESCE(is_active, TRUE)", n=body.username.strip())
    if not u:
        raise err(404, "not_found", f"No active user named {body.username!r}")
    await S().exec("INSERT INTO dbc_project_members (project_id, user_id, role) VALUES (:p, :u, :r) ON CONFLICT (project_id, user_id) DO UPDATE SET role = :r",
                   p=pid, u=u["id"], r=body.role)
    audit(user, "dbc_member_changed", f"project #{pid}: {u['username']} is now {body.role}")
    return await get_project(pid, user)


@router.delete("/projects/{pid}/members/{uid}")
async def remove_member(pid: int, uid: int, user=Depends(get_current_user)):
    await need(user, pid, "owner")
    owner = await S().val("SELECT owner_id FROM dbc_projects WHERE id = :p", p=pid)
    if uid == owner:
        raise err(400, "invalid", "The project owner cannot be removed")
    await S().exec("DELETE FROM dbc_project_members WHERE project_id = :p AND user_id = :u", p=pid, u=uid)
    audit(user, "dbc_member_changed", f"project #{pid}: user #{uid} removed")
    return await get_project(pid, user)


# ==================================================================================================================================
# connections
class ConnIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=120)
    engine: Literal["postgres", "oracle"]
    environment: Literal["production", "staging", "test", "development"]
    params: Dict[str, Any]
    password: str = Field("", max_length=512)


class ConnPatch(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    version: int
    name: Optional[str] = Field(None, min_length=1, max_length=120)
    environment: Optional[Literal["production", "staging", "test", "development"]] = None
    params: Optional[Dict[str, Any]] = None
    enabled: Optional[bool] = None
    archived: Optional[bool] = None


class TestIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    engine: Literal["postgres", "oracle"]
    params: Dict[str, Any]
    password: str = Field("", max_length=512)
    connection_id: Optional[int] = None          # editing an existing connection: reuse its stored password when none is typed
    project_id: Optional[int] = None             # a new connection: the project it is for (editor role needed there)


def _params(engine: str, p: Dict[str, Any]) -> Dict[str, Any]:
    try:
        return clean_params(engine, p)
    except (ValueError, TypeError) as e:
        raise err(422, "invalid", str(e))


@router.get("/projects/{pid}/connections")
async def list_connections(pid: int, include_archived: bool = False, user=Depends(get_current_user)):
    await need(user, pid)
    rows = await S().all("SELECT c.*, (SELECT MAX(metadata_version) FROM dbc_snapshots s WHERE s.connection_id = c.id) AS metadata_version, "
                         "(SELECT MAX(created_at) FROM dbc_snapshots s WHERE s.connection_id = c.id) AS discovered_at FROM dbc_connections c "
                         "WHERE c.project_id = :p" + ("" if include_archived else " AND NOT c.archived") + " ORDER BY c.environment = 'production' DESC, c.name", p=pid)
    return {"connections": [public_conn(r) for r in rows]}


@router.post("/projects/{pid}/connections", status_code=201)
async def create_connection(pid: int, body: ConnIn, user=Depends(get_current_user)):
    await need(user, pid, "editor")
    prm = _params(body.engine, body.params)
    c = await S().returning("INSERT INTO dbc_connections (project_id, name, engine, environment, params, secret, created_by, secret_rotated_at) "
                            "VALUES (:p, :n, :e, :env, CAST(:pr AS JSONB), :s, :u, now()) RETURNING *",
                            p=pid, n=body.name, e=body.engine, env=body.environment, pr=js(prm), s=_secret(body.password), u=user["user_id"])
    audit(user, "dbc_connection_created", f"project #{pid}: {body.engine} connection {body.name!r} ({body.environment})")
    return public_conn(c)


class FromConfigIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    config_name: str = Field(min_length=1, max_length=120)
    name: Optional[str] = Field(None, max_length=120)
    environment: Literal["production", "staging", "test", "development"] = "test"
    schemas: list[str] = Field(default_factory=list, max_length=50)


@router.post("/projects/{pid}/connections/from-db-config", status_code=201)
async def connection_from_db_config(pid: int, body: FromConfigIn, user=Depends(get_current_user)):
    """A connection made from one of the caller's own saved database configurations (Configuration tab): the same host, port,
    service / SID / connect string and user, and its password copied server-side (it never travels to the browser)."""
    await need(user, pid, "editor")
    from sqlalchemy import select as _select
    from database import AsyncSessionLocal
    from models import UserDbConfig
    from config import settings
    async with AsyncSessionLocal() as db:
        cfg = (await db.execute(_select(UserDbConfig).where(UserDbConfig.user_id == user["user_id"], UserDbConfig.config_name == body.config_name))).scalar_one_or_none()
    if not cfg:
        raise err(404, "not_found", "No saved database configuration with that name")
    ctype = (cfg.db_connect_type or "").lower()
    raw: Dict[str, Any] = {"username": cfg.db_username, "connect_timeout_s": int(cfg.db_connect_timeout or 10), "schemas": body.schemas}
    if ctype == "dsn" and cfg.db_dsn:
        raw["alias"] = cfg.db_dsn
    else:
        raw.update(host=cfg.db_server_ip, port=int(cfg.db_port or 1521))
        if ctype == "sid" or (ctype != "service" and cfg.db_sid):
            raw["sid"] = cfg.db_sid
        else:
            raw["service_name"] = cfg.db_name
    prm = _params("oracle", raw)
    try:
        pw = settings.decrypt_password(cfg.db_password_encrypted) if cfg.db_password_encrypted else ""
    except Exception:
        raise err(422, "invalid", "The saved password of that configuration cannot be read: re-enter it in the Configuration tab")
    name = body.name or cfg.config_name
    c = await S().returning("INSERT INTO dbc_connections (project_id, name, engine, environment, params, secret, created_by, secret_rotated_at) "
                            "VALUES (:p, :n, 'oracle', :env, CAST(:pr AS JSONB), :s, :u, now()) RETURNING *",
                            p=pid, n=name, env=body.environment, pr=js(prm), s=_secret(pw), u=user["user_id"])
    audit(user, "dbc_connection_created", f"project #{pid}: oracle connection {name!r} ({body.environment}) from the saved configuration {cfg.config_name!r}")
    return public_conn(c)


@router.patch("/connections/{cid}")
async def patch_connection(cid: int, body: ConnPatch, user=Depends(get_current_user)):
    c = await _conn(cid)
    await need(user, c["project_id"], "editor")
    sets, prm = [], {"c": cid, "v": body.version}
    if body.name is not None: sets.append("name = :name"); prm["name"] = body.name
    if body.environment is not None: sets.append("environment = :env"); prm["env"] = body.environment
    if body.enabled is not None: sets.append("enabled = :en"); prm["en"] = body.enabled
    if body.archived is not None: sets.append("archived = :ar"); prm["ar"] = body.archived
    if body.params is not None: sets.append("params = CAST(:pr AS JSONB)"); prm["pr"] = js(_params(c["engine"], body.params))
    if not sets:
        return public_conn(c)
    r = await S().returning(f"UPDATE dbc_connections SET {', '.join(sets)}, version = version + 1, updated_at = now() WHERE id = :c AND version = :v RETURNING *", **prm)
    if not r:
        raise err(409, "conflict", "Someone changed this connection meanwhile: reload it and try again")
    audit(user, "dbc_connection_updated", f"connection #{cid} {c['name']!r}: {', '.join(s.split(' =')[0] for s in sets)}")
    return public_conn(r)


class RotateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    password: str = Field(min_length=1, max_length=512)


@router.post("/connections/{cid}/rotate")
async def rotate(cid: int, body: RotateIn, user=Depends(get_current_user)):
    c = await _conn(cid)
    await need(user, c["project_id"], "editor")
    r = await S().returning("UPDATE dbc_connections SET secret = :s, secret_rotated_at = now(), version = version + 1, updated_at = now() WHERE id = :c RETURNING *",
                            s=_secret(body.password), c=cid)
    audit(user, "dbc_credentials_rotated", f"connection #{cid} {c['name']!r}", "warning")
    return public_conn(r)


@router.delete("/connections/{cid}")
async def delete_connection(cid: int, user=Depends(get_current_user)):
    c = await _conn(cid)
    await need(user, c["project_id"], "owner")
    used = await S().val("SELECT COUNT(*) FROM dbc_mappings WHERE source_connection_id = :c OR target_connection_id = :c", c=cid)
    if used:
        await S().exec("UPDATE dbc_connections SET archived = TRUE, enabled = FALSE, updated_at = now() WHERE id = :c", c=cid)
        audit(user, "dbc_connection_archived", f"connection #{cid} {c['name']!r} (used by {used} mapping(s))")
        return {"archived": True, "reason": f"Used by {used} mapping(s): archived instead of deleted, so past runs stay explainable."}
    await S().exec("DELETE FROM dbc_connections WHERE id = :c", c=cid)
    audit(user, "dbc_connection_deleted", f"connection #{cid} {c['name']!r}", "warning")
    return {"deleted": True}


@router.post("/connections/test")
async def test_unsaved(body: TestIn, user=Depends(get_current_user)):
    prm = _params(body.engine, body.params)
    pw = body.password
    if body.connection_id:
        c = await _conn(body.connection_id)
        await need(user, c["project_id"], "editor")
        if not pw:
            pw = _plain(c["secret"])
    elif body.project_id:
        await need(user, body.project_id, "editor")
    else:
        raise err(422, "invalid", "Say which project the connection is for")
    # a test opens a connection to any host and port the person types: bounded per user, so it cannot be used to sweep a network
    from auth import ctl
    rc = ctl()
    if rc:
        k = f"dbc_test_rate:{user['user_id']}"
        pipe = rc.pipeline(); pipe.incr(k); pipe.expire(k, 60)
        if int((await pipe.execute())[0]) > 20:
            raise err(429, "rate_limited", "Too many connection tests: wait a minute")
    res = await make(body.engine, prm, pw).test()
    audit(user, "dbc_connection_tested", f"unsaved {body.engine} {prm.get('host', prm.get('dsn', ''))}: {'ok' if res.get('ok') else (res.get('error') or {}).get('code', 'failed')}")
    return res


@router.post("/connections/{cid}/test")
async def test_connection(cid: int, user=Depends(get_current_user)):
    c = await _conn(cid)
    await need(user, c["project_id"], "viewer")
    res = await make(c["engine"], c["params"], _plain(c["secret"])).test()
    await S().exec("UPDATE dbc_connections SET last_test = CAST(:t AS JSONB), last_ok_at = CASE WHEN :ok THEN now() ELSE last_ok_at END WHERE id = :c",
                   t=js({**res, "at": time.time()}), ok=bool(res.get("ok")), c=cid)
    audit(user, "dbc_connection_tested", f"connection #{cid} {c['name']!r}: {'ok' if res.get('ok') else (res.get('error') or {}).get('code', 'failed')}")
    return res


# ==================================================================================================================================
# discovery
class DiscoverIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    schemas: Optional[List[str]] = Field(None, max_length=50)


@router.post("/connections/{cid}/discover")
async def discover(cid: int, body: DiscoverIn, user=Depends(get_current_user)):
    c = await _conn(cid)
    await need(user, c["project_id"], "editor")
    if not c["enabled"]:
        raise err(400, "disabled", "This connection is disabled")
    t0 = time.perf_counter()
    try:
        ident, meta = await asyncio.wait_for(make(c["engine"], c["params"], _plain(c["secret"])).discover(body.schemas), 600)
    except AdapterError as e:
        raise err(502, e.code, f"{e.message} {e.hint}".strip())
    except asyncio.TimeoutError:
        raise err(504, "timeout", "Discovery took longer than 10 minutes: limit it to fewer schemas")
    raw = json.dumps(meta, sort_keys=True, default=str)
    checksum = hashlib.sha256(raw.encode()).hexdigest()
    n_tables = sum(len(s["tables"]) for s in meta["schemas"])
    prev = await S().one("SELECT id, checksum, metadata_version FROM dbc_snapshots WHERE connection_id = :c ORDER BY metadata_version DESC LIMIT 1", c=cid)
    if prev and prev["checksum"] == checksum:
        return {"snapshot_id": prev["id"], "metadata_version": prev["metadata_version"], "unchanged": True, "tables": n_tables, "duration_ms": round((time.perf_counter() - t0) * 1000)}
    snap = await S().returning("INSERT INTO dbc_snapshots (connection_id, metadata_version, identity, meta, checksum, table_count, duration_ms, created_by) "
                               "VALUES (:c, COALESCE((SELECT MAX(metadata_version) FROM dbc_snapshots WHERE connection_id = :c), 0) + 1, CAST(:i AS JSONB), CAST(:m AS JSONB), :h, :n, :d, :u) "
                               "RETURNING id, metadata_version, created_at",
                               c=cid, i=js(ident), m=raw, h=checksum, n=n_tables, d=round((time.perf_counter() - t0) * 1000), u=user["user_id"])
    audit(user, "dbc_schema_discovered", f"connection #{cid} {c['name']!r}: snapshot v{snap['metadata_version']}, {n_tables} table(s)")
    return {"snapshot_id": snap["id"], "metadata_version": snap["metadata_version"], "unchanged": False, "tables": n_tables, "duration_ms": round((time.perf_counter() - t0) * 1000)}


@router.get("/connections/{cid}/snapshots")
async def list_snapshots(cid: int, user=Depends(get_current_user)):
    c = await _conn(cid)
    await need(user, c["project_id"])
    return {"snapshots": await S().all("SELECT id, metadata_version, identity, checksum, table_count, duration_ms, created_at FROM dbc_snapshots WHERE connection_id = :c "
                                       "ORDER BY metadata_version DESC LIMIT 50", c=cid)}


async def _snapshot(sid: int, user) -> Dict[str, Any]:
    s = await S().one("SELECT s.*, c.project_id, c.engine, c.name AS connection_name, c.environment FROM dbc_snapshots s JOIN dbc_connections c ON c.id = s.connection_id WHERE s.id = :s", s=sid)
    if not s:
        raise err(404, "not_found", "Snapshot not found")
    await need(user, s["project_id"])
    return s


@router.get("/snapshots/{sid}")
async def get_snapshot(sid: int, user=Depends(get_current_user)):
    return await _snapshot(sid, user)


@router.get("/snapshots/{sid}/drift/{other}")
async def snapshot_drift(sid: int, other: int, user=Depends(get_current_user)):
    """Tables added / removed / changed between two snapshots of the same connection (schema drift)."""
    a, b = await _snapshot(other, user), await _snapshot(sid, user)
    def idx(meta):
        return {(sch["name"], t["name"]): t for sch in meta["schemas"] for t in sch["tables"]}
    ia, ib = idx(a["meta"]), idx(b["meta"])
    changed = []
    for k in ia.keys() & ib.keys():
        d = suggest.table_diff(ia[k], ib[k])
        if any(r["status"] != "identical" for r in d["rows"]) or not d["keys"]["same"]:
            changed.append({"schema": k[0], "table": k[1], "counts": d["counts"]})
    return {"added": [{"schema": k[0], "table": k[1]} for k in sorted(ib.keys() - ia.keys())], "removed": [{"schema": k[0], "table": k[1]} for k in sorted(ia.keys() - ib.keys())],
            "changed": changed, "from_version": a["metadata_version"], "to_version": b["metadata_version"]}


@router.get("/schema-diff")
async def schema_diff(source_snapshot: int, source_schema: str, source_table: str, target_snapshot: int, target_schema: str, target_table: str, user=Depends(get_current_user)):
    a, b = await _snapshot(source_snapshot, user), await _snapshot(target_snapshot, user)
    ta, tb = suggest.find_table(a["meta"], source_schema, source_table), suggest.find_table(b["meta"], target_schema, target_table)
    if not ta or not tb:
        raise err(404, "not_found", "Table not in the snapshot")
    return {"source": {k: ta[k] for k in ("name", "kind", "est_rows", "est_bytes", "partitioned", "pk", "uniques", "indexes", "fks", "comment")},
            "target": {k: tb[k] for k in ("name", "kind", "est_rows", "est_bytes", "partitioned", "pk", "uniques", "indexes", "fks", "comment")},
            **suggest.table_diff(ta, tb)}


# ==================================================================================================================================
# mappings
class MappingIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=120)
    source_connection_id: int
    target_connection_id: int


async def _mapping(mid: int, user, level: str = "viewer") -> Dict[str, Any]:
    m = await S().one("SELECT * FROM dbc_mappings WHERE id = :m", m=mid)
    if not m:
        raise err(404, "not_found", "Mapping not found")
    await need(user, m["project_id"], level)
    return m


async def _latest_snap(cid: int) -> Optional[Dict[str, Any]]:
    return await S().one("SELECT id, metadata_version, meta, checksum, created_at FROM dbc_snapshots WHERE connection_id = :c ORDER BY metadata_version DESC LIMIT 1", c=cid)


@router.get("/projects/{pid}/mappings")
async def list_mappings(pid: int, user=Depends(get_current_user)):
    await need(user, pid)
    return {"mappings": await S().all(
        "SELECT m.id, m.name, m.source_connection_id, m.target_connection_id, m.updated_at, m.draft_version, jsonb_array_length(m.draft->'datasets') AS datasets, "
        "sc.name AS source_name, sc.environment AS source_env, sc.engine AS source_engine, tc.name AS target_name, tc.environment AS target_env, tc.engine AS target_engine, "
        "(SELECT MAX(version) FROM dbc_mapping_versions v WHERE v.mapping_id = m.id) AS latest_version, "
        "(SELECT MAX(version) FROM dbc_mapping_versions v WHERE v.mapping_id = m.id AND v.status = 'approved') AS approved_version "
        "FROM dbc_mappings m JOIN dbc_connections sc ON sc.id = m.source_connection_id JOIN dbc_connections tc ON tc.id = m.target_connection_id "
        "WHERE m.project_id = :p AND NOT m.archived ORDER BY m.updated_at DESC", p=pid)}


@router.post("/projects/{pid}/mappings", status_code=201)
async def create_mapping(pid: int, body: MappingIn, user=Depends(get_current_user)):
    await need(user, pid, "editor")
    for c in (body.source_connection_id, body.target_connection_id):
        if (await _conn(c))["project_id"] != pid:
            raise err(400, "invalid", "Both connections must belong to this project")
    m = await S().returning("INSERT INTO dbc_mappings (project_id, name, source_connection_id, target_connection_id, created_by) VALUES (:p, :n, :s, :t, :u) RETURNING *",
                            p=pid, n=body.name, s=body.source_connection_id, t=body.target_connection_id, u=user["user_id"])
    audit(user, "dbc_mapping_created", f"project #{pid}: mapping #{m['id']} {body.name!r}")
    return m


@router.get("/mappings/{mid}")
async def get_mapping(mid: int, user=Depends(get_current_user)):
    m = await _mapping(mid, user)
    m["versions"] = await S().all("SELECT v.id, v.version, v.status, v.doc_hash, v.note, v.source_snapshot_id, v.target_snapshot_id, v.created_at, v.approved_at, "
                                  "cu.username AS created_by_name, au.username AS approved_by_name FROM dbc_mapping_versions v LEFT JOIN users cu ON cu.id = v.created_by "
                                  "LEFT JOIN users au ON au.id = v.approved_by WHERE v.mapping_id = :m ORDER BY v.version DESC", m=mid)
    ss, ts = await _latest_snap(m["source_connection_id"]), await _latest_snap(m["target_connection_id"])
    m["source_snapshot_id"], m["target_snapshot_id"] = (ss or {}).get("id"), (ts or {}).get("id")
    m["my_role"] = await project_role(user, m["project_id"])
    return m


class DraftIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    draft: Dict[str, Any]
    draft_version: int


@router.put("/mappings/{mid}/draft")
async def save_draft(mid: int, body: DraftIn, user=Depends(get_current_user)):
    await _mapping(mid, user, "editor")
    raw = js(body.draft)
    if len(raw) > 4_000_000:
        raise err(413, "too_large", "The mapping is too large (4 MB)")
    if not isinstance(body.draft.get("datasets"), list) or len(body.draft["datasets"]) > 2000:
        raise err(422, "invalid", "draft.datasets must be a list of at most 2000 datasets")
    r = await S().returning("UPDATE dbc_mappings SET draft = CAST(:d AS JSONB), draft_version = draft_version + 1, updated_at = now() WHERE id = :m AND draft_version = :v "
                            "RETURNING draft_version, updated_at", d=raw, m=mid, v=body.draft_version)
    if not r:
        raise err(409, "conflict", "Someone else saved this mapping meanwhile: reload it to see their changes")
    return r


class SuggestTablesIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_schema: Optional[str] = None
    target_schema: Optional[str] = None


@router.post("/mappings/{mid}/suggest-tables")
async def suggest_tables(mid: int, body: SuggestTablesIn, user=Depends(get_current_user)):
    m = await _mapping(mid, user)
    ss, ts = await _latest_snap(m["source_connection_id"]), await _latest_snap(m["target_connection_id"])
    if not ss or not ts:
        raise err(400, "no_snapshot", "Discover the schemas of both connections first")
    return {"pairs": suggest.suggest_tables(ss["meta"], ts["meta"], body.source_schema, body.target_schema)}


class SuggestColsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source: Dict[str, Any]
    target: Dict[str, Any]


async def _dictionary(pid: int) -> Dict[Any, Any]:
    return {(r["src_name"], r["tgt_name"]): (r["accepted"], r["rejected"]) for r in await S().all("SELECT * FROM dbc_dictionary WHERE project_id = :p", p=pid)}


def _side_cols(side: Dict[str, Any], meta: Dict[str, Any]) -> List[Dict[str, Any]]:
    out = []
    for t in side.get("tables") or []:
        tbl = suggest.find_table(meta, t.get("schema"), t.get("table"))
        for c in (tbl or {}).get("columns", []):
            out.append({**c, "alias": t.get("alias") or "t0"})
    return out


@router.post("/mappings/{mid}/suggest-columns")
async def suggest_columns(mid: int, body: SuggestColsIn, user=Depends(get_current_user)):
    m = await _mapping(mid, user)
    ss, ts = await _latest_snap(m["source_connection_id"]), await _latest_snap(m["target_connection_id"])
    if not ss or not ts:
        raise err(400, "no_snapshot", "Discover the schemas of both connections first")
    try:
        dataset_from(body.source, "postgres"); dataset_from(body.target, "postgres")
    except FilterError as e:
        raise err(422, "invalid", str(e))
    cms = suggest.suggest_columns(_side_cols(body.source, ss["meta"]), _side_cols(body.target, ts["meta"]),
                                  (suggest.find_table(ss["meta"], body.source["tables"][0]["schema"], body.source["tables"][0]["table"]) or {}).get("pk") or [],
                                  (suggest.find_table(ts["meta"], body.target["tables"][0]["schema"], body.target["tables"][0]["table"]) or {}).get("pk") or [],
                                  await _dictionary(m["project_id"]))
    key, why = suggest.suggest_key(cms, suggest.find_table(ss["meta"], body.source["tables"][0]["schema"], body.source["tables"][0]["table"]),
                                   suggest.find_table(ts["meta"], body.target["tables"][0]["schema"], body.target["tables"][0]["table"]))
    return {"columns": cms, "key": key, "key_reason": why}


class DecisionsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decisions: List[Dict[str, Any]] = Field(max_length=2000)


@router.post("/mappings/{mid}/decisions")
async def record_decisions(mid: int, body: DecisionsIn, user=Depends(get_current_user)):
    """Learn from accepted / rejected suggestions (project dictionary). Only improves future suggestions."""
    m = await _mapping(mid, user, "editor")
    rows = []
    for d in body.decisions:
        if isinstance(d.get("source"), str) and isinstance(d.get("target"), str) and isinstance(d.get("accepted"), bool):
            rows.append({"p": m["project_id"], "s": suggest.norm(d["source"])[:200], "t": suggest.norm(d["target"])[:200], "a": 1 if d["accepted"] else 0, "r": 0 if d["accepted"] else 1})
    await S().many("INSERT INTO dbc_dictionary (project_id, src_name, tgt_name, accepted, rejected) VALUES (:p, :s, :t, :a, :r) ON CONFLICT (project_id, src_name, tgt_name) "
                   "DO UPDATE SET accepted = dbc_dictionary.accepted + :a, rejected = dbc_dictionary.rejected + :r, updated_at = now()", rows)
    return {"recorded": len(rows)}


@router.post("/mappings/{mid}/validate")
async def validate_draft(mid: int, user=Depends(get_current_user)):
    m = await _mapping(mid, user)
    ss, ts = await _latest_snap(m["source_connection_id"]), await _latest_snap(m["target_connection_id"])
    if not ss or not ts:
        raise err(400, "no_snapshot", "Discover the schemas of both connections first")
    return suggest.validate_mapping(m["draft"], ss["meta"], ts["meta"])


class VersionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    note: str = Field("", max_length=2000)
    approve: bool = False


@router.post("/mappings/{mid}/versions", status_code=201)
async def create_version(mid: int, body: VersionIn, user=Depends(get_current_user)):
    m = await _mapping(mid, user, "editor")
    ss, ts = await _latest_snap(m["source_connection_id"]), await _latest_snap(m["target_connection_id"])
    if not ss or not ts:
        raise err(400, "no_snapshot", "Discover the schemas of both connections first")
    v = suggest.validate_mapping(m["draft"], ss["meta"], ts["meta"], for_approval=body.approve)
    if not v["ok"]:
        raise err(422, "invalid_mapping", "The mapping is not valid yet: " + "; ".join(v["errors"][:6]))
    doc = m["draft"]
    h = hashlib.sha256(json.dumps(doc, sort_keys=True).encode()).hexdigest()
    row = await S().returning("INSERT INTO dbc_mapping_versions (mapping_id, version, doc, doc_hash, status, source_snapshot_id, target_snapshot_id, note, created_by, approved_by, approved_at) "
                              "VALUES (:m, COALESCE((SELECT MAX(version) FROM dbc_mapping_versions WHERE mapping_id = :m), 0) + 1, CAST(:d AS JSONB), :h, :st, :ss, :ts, :n, :u, "
                              "CASE WHEN :ap THEN CAST(:u AS INTEGER) END, CASE WHEN :ap THEN now() END) RETURNING id, version, status",
                              m=mid, d=js(doc), h=h, st="approved" if body.approve else "draft", ss=ss["id"], ts=ts["id"], n=body.note, u=user["user_id"], ap=body.approve)
    audit(user, "dbc_mapping_versioned", f"mapping #{mid} {m['name']!r} v{row['version']} ({row['status']})")
    return {**row, "warnings": v["warnings"]}


@router.get("/mapping-versions/{vid}")
async def get_version(vid: int, user=Depends(get_current_user)):
    """The frozen document of a version: what a run on it compares (the wizard scopes and filters against this, not the draft)."""
    v = await _version_ctx(vid, user)
    return {k: v[k] for k in ("id", "mapping_id", "version", "status", "doc", "doc_hash", "note", "source_snapshot_id", "target_snapshot_id", "created_at", "approved_at")}


@router.post("/mapping-versions/{vid}/approve")
async def approve_version(vid: int, user=Depends(get_current_user)):
    v = await S().one("SELECT v.*, m.project_id, m.name FROM dbc_mapping_versions v JOIN dbc_mappings m ON m.id = v.mapping_id WHERE v.id = :v", v=vid)
    if not v:
        raise err(404, "not_found", "Mapping version not found")
    await need(user, v["project_id"], "editor")
    ss = await S().one("SELECT meta FROM dbc_snapshots WHERE id = :s", s=v["source_snapshot_id"])
    ts = await S().one("SELECT meta FROM dbc_snapshots WHERE id = :s", s=v["target_snapshot_id"])
    chk = suggest.validate_mapping(v["doc"], ss["meta"], ts["meta"], for_approval=True)
    if not chk["ok"]:
        raise err(422, "invalid_mapping", "Cannot approve: " + "; ".join(chk["errors"][:6]))
    await S().exec("UPDATE dbc_mapping_versions SET status = 'approved', approved_by = :u, approved_at = now() WHERE id = :v", u=user["user_id"], v=vid)
    audit(user, "dbc_mapping_approved", f"mapping {v['name']!r} v{v['version']}")
    return {"approved": True}


class KeyAnalysisIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    dataset_id: str
    side: Literal["source", "target"]
    sample_pct: Optional[float] = Field(None, gt=0, le=100)


@router.post("/mappings/{mid}/analyze-key")
async def analyze_key(mid: int, body: KeyAnalysisIn, user=Depends(get_current_user)):
    """Null and duplicate rates of the matching key on one side. Runs a counting query: started by the user, never automatically."""
    m = await _mapping(mid, user, "editor")
    ds = next((d for d in m["draft"].get("datasets", []) if d.get("id") == body.dataset_id), None)
    if not ds:
        raise err(404, "not_found", "Dataset not found in the draft")
    c = await _conn(m["source_connection_id" if body.side == "source" else "target_connection_id"])
    ad = make(c["engine"], c["params"], _plain(c["secret"]))
    try:
        frm, _ = dataset_from(ds[body.side], ad.dialect)
        cols = {x["id"]: x for x in ds.get("columns", [])}
        exprs = [col_ref(cols[k][body.side]["alias"], cols[k][body.side]["column"], ad.dialect) for k in ds.get("key") or [] if k in cols]
        if not exprs:
            raise err(400, "no_key", "Choose the key columns first")
        res = await asyncio.wait_for(ad.analyze_key(frm, exprs, "", [], body.sample_pct), 300)
    except AdapterError as e:
        raise err(502, e.code, f"{e.message} {e.hint}".strip())
    except FilterError as e:
        raise err(422, "invalid", str(e))
    except asyncio.TimeoutError:
        raise err(504, "timeout", "The key analysis took longer than 5 minutes: use a sample")
    tot = res["total"] or 0
    res["null_rate"] = (res["null_keys"] / tot) if tot else 0
    res["duplicate_rate"] = (res["duplicate_rows"] / tot) if tot else 0
    res["verdict"] = "unique" if not res["null_keys"] and not res["duplicate_rows"] else "not_unique"
    audit(user, "dbc_key_analyzed", f"mapping #{mid} dataset {body.dataset_id} {body.side}: {res['verdict']}")
    return res


# ==================================================================================================================================
# comparisons
class RunConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    datasets: Optional[List[str]] = Field(None, max_length=2000)
    mode: Literal["full", "filtered", "incremental"] = "full"
    filters: Dict[str, Any] = Field(default_factory=dict)
    policy: Dict[str, Any] = Field(default_factory=dict)
    snapshot: Literal["consistent", "none"] = "consistent"


class RunIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    mapping_version_id: int
    name: str = Field("", max_length=160)
    config: RunConfig
    ack_production: bool = False
    idempotency_key: Optional[str] = Field(None, max_length=80)


async def _version_ctx(vid: int, user, level="viewer") -> Dict[str, Any]:
    v = await S().one("SELECT v.*, m.project_id, m.name AS mapping_name, m.source_connection_id, m.target_connection_id FROM dbc_mapping_versions v "
                      "JOIN dbc_mappings m ON m.id = v.mapping_id WHERE v.id = :v", v=vid)
    if not v:
        raise err(404, "not_found", "Mapping version not found")
    v["role"] = await need(user, v["project_id"], level)
    return v


def _check_config(cfg: RunConfig, doc: Dict[str, Any], src_meta, tgt_meta) -> Dict[str, Any]:
    """Validated run configuration (filters compiled against the mapping)."""
    if cfg.mode == "incremental":
        raise err(422, "unsupported", "Incremental comparison needs a validated watermark strategy, which no dataset defines yet: use a filtered comparison on the watermark column instead.")
    try:
        C.policy_of(cfg.policy)
    except ValueError as e:
        raise err(422, "invalid", str(e))
    by_id = {d["id"]: d for d in doc.get("datasets", [])}
    scope = cfg.datasets or list(by_id)
    unknown = [d for d in scope if d not in by_id]
    if unknown:
        raise err(422, "invalid", f"Unknown dataset(s): {', '.join(unknown[:5])}")
    filters = {}
    if cfg.mode == "filtered":
        if not any(cfg.filters.get(d) for d in scope):
            raise err(422, "invalid", "A filtered comparison needs a filter on at least one dataset")
        from .engine import DatasetPlan
        for d in scope:
            if cfg.filters.get(d):
                try:
                    DatasetPlan(by_id[d], src_meta, tgt_meta, "postgres", "postgres", cfg.filters[d], cfg.policy)
                except (FilterError, AdapterError, ValueError) as e:
                    raise err(422, "invalid_filter", f"{by_id[d].get('name', d)}: {e}")
                filters[d] = cfg.filters[d]
    return {"datasets": scope, "mode": cfg.mode, "filters": filters, "policy": cfg.policy, "snapshot": cfg.snapshot}


@router.post("/runs/preflight")
async def preflight(body: RunIn, user=Depends(get_current_user)):
    v = await _version_ctx(body.mapping_version_id, user)
    ss = await S().one("SELECT meta, checksum, metadata_version FROM dbc_snapshots WHERE id = :s", s=v["source_snapshot_id"])
    ts = await S().one("SELECT meta, checksum, metadata_version FROM dbc_snapshots WHERE id = :s", s=v["target_snapshot_id"])
    cfg = _check_config(body.config, v["doc"], ss["meta"], ts["meta"])
    sc, tc = await _conn(v["source_connection_id"]), await _conn(v["target_connection_id"])
    pol = await S().policies()
    warnings, blockers = [], []
    if v["status"] != "approved":
        blockers.append("This mapping version is not approved yet.")
    if RANK[v["role"]] < RANK["editor"]:
        blockers.append("Running a comparison needs the editor role in the project.")
    prod = [c["name"] for c in (sc, tc) if c["environment"] == "production"]
    if prod:
        warnings.append(f"Production connection(s): {', '.join(prod)}. The comparison only reads, but it adds load: prefer quiet hours.")
        if pol["prod_requires_admin"] and user.get("role") != "admin":
            blockers.append("Comparisons that read a production database need an administrator (policy).")
    for c in (sc, tc):
        if not c["enabled"] or c["archived"]:
            blockers.append(f"Connection {c['name']} is disabled.")
    if pol["kill_switch"]:
        blockers.append("An administrator engaged the kill switch: no comparison can start.")
    for side, c, snap in (("source", sc, ss), ("target", tc, ts)):
        latest = await _latest_snap(c["id"])
        if latest and latest["checksum"] != snap["checksum"]:
            warnings.append(f"The {side} schema changed after this mapping version was made (snapshot v{snap['metadata_version']} → v{latest['metadata_version']}): "
                            "check the drift and make a new version if needed.")
    by_id = {d["id"]: d for d in v["doc"]["datasets"]}
    rows_per = int(pol["rows_per_bucket"])
    ds_out, total_rows, total_bytes = [], 0, 0
    for did in cfg["datasets"]:
        ds = by_id[did]
        item: Dict[str, Any] = {"id": did, "name": ds.get("name") or did, "relation": ds.get("relation", "1:1"), "filter": None}
        if cfg["filters"].get(did):
            item["filter"] = _describe_filter(cfg["filters"][did], ds)
        cols = {c["id"]: c for c in ds.get("columns", [])}
        item["key"] = [f"{cols[k]['source']['column']} ↔ {cols[k]['target']['column']}" for k in ds.get("key") or [] if k in cols] or ["fingerprint fallback"]
        est, size, idx_ok = 0, 0, {}
        for side, meta in (("source", ss["meta"]), ("target", ts["meta"])):
            t0 = (ds[side].get("tables") or [{}])[0]
            tb = suggest.find_table(meta, t0.get("schema"), t0.get("table")) or {}
            est = max(est, int(tb.get("est_rows") or 0))
            size += int(tb.get("est_bytes") or 0)
            key_cols = [cols[k][side]["column"] for k in ds.get("key") or [] if k in cols]
            covered = bool(key_cols) and (tb.get("pk") == key_cols or any(u == key_cols for u in tb.get("uniques", [])) or any(ix["columns"][:len(key_cols)] == key_cols for ix in tb.get("indexes", [])))
            idx_ok[side] = covered
            if len(ds[side].get("tables") or []) > 1:
                item.setdefault("notes", []).append(f"{side}: logical dataset of {len(ds[side]['tables'])} tables (row estimate from the first table)")
        item.update({"estimated_rows": est, "estimated_bytes": size, "partitions": max(1, min(512, -(-est // rows_per))) if est else 1, "key_indexed": idx_ok,
                     "columns": len([c for c in ds.get("columns", []) if c.get("status") != "rejected"])})
        for w in suggest.precision_warnings(ds, ss["meta"], ts["meta"], cfg["policy"]):
            if "fractional-second" in w:          # timestamps usually carry the extra digits: nearly every row would differ
                warnings.append(f"{item['name']}: {w}")
            else:                                 # decimals usually do not: worth knowing, not alarming
                item.setdefault("notes", []).append(w)
        if not all(idx_ok.values()):
            warnings.append(f"{item['name']}: the matching key is not covered by a key or index on {', '.join(s for s, ok in idx_ok.items() if not ok)}: duplicates will still be found, "
                            "but run a key analysis first if you are unsure the key is unique.")
        total_rows += est
        total_bytes += size
        ds_out.append(item)
    if cfg["snapshot"] != "consistent":
        warnings.append("Snapshot isolation is off: rows that change while they are read can show as differences.")
    return {"source": {"name": sc["name"], "engine": sc["engine"], "environment": sc["environment"], "identity": (sc.get("last_test") or {}).get("identity")},
            "target": {"name": tc["name"], "engine": tc["engine"], "environment": tc["environment"], "identity": (tc.get("last_test") or {}).get("identity")},
            "mapping": {"name": v["mapping_name"], "version": v["version"], "status": v["status"], "source_snapshot": ss["metadata_version"], "target_snapshot": ts["metadata_version"]},
            "datasets": ds_out, "estimated_rows": total_rows, "estimated_bytes": total_bytes, "mode": cfg["mode"], "policy": C.policy_of(cfg["policy"]),
            "snapshot": {"strategy": cfg["snapshot"], "source": "REPEATABLE READ, read only" if sc["engine"] == "postgres" else "READ ONLY transaction (SCN recorded when readable)",
                         "target": "REPEATABLE READ, read only" if tc["engine"] == "postgres" else "READ ONLY transaction (SCN recorded when readable)",
                         "note": "Each database is read in its own snapshot; two databases cannot share one."},
            "limits": {"max_concurrent_runs": pol["max_concurrent_runs"], "max_stored_differences": pol["max_stored_differences"], "fetch_size": pol["fetch_size"],
                       "max_run_rows": pol["max_run_rows"]},
            "production": bool(prod), "requires_ack": bool(prod), "warnings": warnings, "blockers": blockers, "can_run": not blockers}


def _describe_filter(f: Dict[str, Any], ds: Dict[str, Any]) -> str:
    names = {c["id"]: c["source"]["column"] for c in ds.get("columns", [])}
    def rename(n):
        if not isinstance(n, dict):
            return n
        if n.get("type") == "group":
            return {**n, "children": [rename(k) for k in n.get("children", [])]}
        return {**n, "column": names.get(n.get("column"), n.get("column"))}
    try:
        fams = {names.get(c["id"], c["id"]): "text" for c in ds.get("columns", [])}
        return describe(rename(f)) if fams else ""
    except Exception:
        return "(filter)"


@router.post("/runs", status_code=201)
async def create_run(body: RunIn, user=Depends(get_current_user)):
    pf = await preflight(body, user)
    if not pf["can_run"]:
        raise err(403, "blocked", " ".join(pf["blockers"]))
    if pf["requires_ack"] and not body.ack_production:
        raise err(400, "ack_required", "Confirm that you want to read a production database")
    v = await _version_ctx(body.mapping_version_id, user, "editor")
    ss = await S().one("SELECT meta FROM dbc_snapshots WHERE id = :s", s=v["source_snapshot_id"])
    ts = await S().one("SELECT meta FROM dbc_snapshots WHERE id = :s", s=v["target_snapshot_id"])
    cfg = _check_config(body.config, v["doc"], ss["meta"], ts["meta"])
    if body.idempotency_key:
        prev = await S().one("SELECT id, status FROM dbc_runs WHERE created_by = :u AND idempotency_key = :k", u=user["user_id"], k=body.idempotency_key)
        if prev:
            return {**prev, "duplicate": True}
    h = hashlib.sha256(json.dumps(cfg, sort_keys=True, default=str).encode()).hexdigest()
    r = await S().returning("INSERT INTO dbc_runs (project_id, mapping_id, mapping_version_id, name, config, config_hash, status, canon_version, hash_alg, created_by, idempotency_key, warnings) "
                            "VALUES (:p, :m, :v, :n, CAST(:c AS JSONB), :h, 'queued', :cv, :ha, :u, :k, CAST(:w AS JSONB)) RETURNING id, status",
                            p=v["project_id"], m=v["mapping_id"], v=v["id"], n=body.name or f"{v['mapping_name']} v{v['version']}", c=js(cfg), h=h,
                            cv=C.CANON_VERSION, ha=C.HASH_ALG, u=user["user_id"], k=body.idempotency_key, w=js(pf["warnings"]))
    await S().event(r["id"], f"Queued by {user.get('username')} ({len(cfg['datasets'])} dataset(s), {cfg['mode']} comparison)")
    audit(user, "dbc_run_started", f"run #{r['id']} on mapping {v['mapping_name']!r} v{v['version']}" + (" (production acknowledged)" if body.ack_production else ""),
          "warning" if pf["production"] else "info")
    return r


async def _run(rid: int, user, level="viewer") -> Dict[str, Any]:
    r = await S().one("SELECT * FROM dbc_runs WHERE id = :r", r=rid)
    if not r:
        raise err(404, "not_found", "Run not found")
    r["my_role"] = await need(user, r["project_id"], level)
    return r


@router.get("/projects/{pid}/runs")
async def list_runs(pid: int, limit: int = Query(50, ge=1, le=200), before: Optional[int] = None, user=Depends(get_current_user)):
    await need(user, pid)
    rows = await S().all("SELECT r.id, r.name, r.status, r.phase, r.progress, r.summary, r.created_at, r.started_at, r.finished_at, r.mapping_id, r.mapping_version_id, "
                         "r.canon_version, r.error, u.username AS created_by_name, v.version AS mapping_version, m.name AS mapping_name, "
                         # partitions done / total: each comparison task in the list gets its own progress bar
                         "(SELECT COUNT(*) FROM dbc_partitions p WHERE p.run_id = r.id AND p.part_no >= 0) AS parts_total, "
                         "(SELECT COUNT(*) FROM dbc_partitions p WHERE p.run_id = r.id AND p.part_no >= 0 AND p.status IN ('completed', 'skipped')) AS parts_done "
                         "FROM dbc_runs r "
                         "LEFT JOIN users u ON u.id = r.created_by JOIN dbc_mapping_versions v ON v.id = r.mapping_version_id JOIN dbc_mappings m ON m.id = r.mapping_id "
                         "WHERE r.project_id = :p AND (CAST(:b AS BIGINT) IS NULL OR r.id < :b) ORDER BY r.id DESC LIMIT :l", p=pid, b=before, l=limit)
    return {"runs": rows, "next": rows[-1]["id"] if len(rows) == limit else None}


@router.get("/runs/{rid}")
async def get_run(rid: int, user=Depends(get_current_user)):
    r = await _run(rid, user)
    r["datasets"] = await S().all("SELECT dataset_id, name, status, counts, partitions, truncated, meta, error, error_code, duration_ms, started_at, finished_at "
                                  "FROM dbc_run_datasets WHERE run_id = :r ORDER BY started_at NULLS LAST, name", r=rid)
    r["partitions"] = await S().one("SELECT COUNT(*) FILTER (WHERE part_no >= 0) AS total, COUNT(*) FILTER (WHERE part_no >= 0 AND status = 'completed') AS completed, "
                                    "COUNT(*) FILTER (WHERE part_no >= 0 AND status = 'pending') AS pending, COUNT(*) FILTER (WHERE status = 'running') AS running, "
                                    "COUNT(*) FILTER (WHERE status = 'failed') AS failed, COALESCE(SUM(GREATEST(attempts - 1, 0)), 0) AS retries FROM dbc_partitions WHERE run_id = :r", r=rid)
    m = await S().one("SELECT m.name, v.version, sc.name AS source_name, sc.environment AS source_env, sc.engine AS source_engine, tc.name AS target_name, "
                      "tc.environment AS target_env, tc.engine AS target_engine FROM dbc_mappings m JOIN dbc_mapping_versions v ON v.id = :v "
                      "JOIN dbc_connections sc ON sc.id = m.source_connection_id JOIN dbc_connections tc ON tc.id = m.target_connection_id WHERE m.id = :m",
                      v=r["mapping_version_id"], m=r["mapping_id"])
    r["mapping"] = m
    r["created_by_name"] = await S().val("SELECT username FROM users WHERE id = :u", u=r["created_by"])
    return r


@router.post("/runs/{rid}/pause")
async def pause_run(rid: int, user=Depends(get_current_user)):
    return await run_action(rid, "pause", user)


@router.post("/runs/{rid}/resume")
async def resume_run(rid: int, user=Depends(get_current_user)):
    return await run_action(rid, "resume", user)


@router.post("/runs/{rid}/cancel")
async def cancel_run(rid: int, user=Depends(get_current_user)):
    return await run_action(rid, "cancel", user)


async def run_action(rid: int, action: str, user) -> Dict[str, Any]:
    r = await _run(rid, user, "editor")
    trans = {"pause": ({"running": "pause_requested", "queued": "paused", "resume_requested": "paused"}),
             "resume": ({"paused": "resume_requested", "pause_requested": "running"}),
             "cancel": ({"running": "cancel_requested", "pause_requested": "cancel_requested", "queued": "cancelled", "paused": "cancelled", "resume_requested": "cancelled"})}[action]
    new = trans.get(r["status"])
    if not new:
        raise err(409, "invalid_state", f"A {r['status'].replace('_', ' ')} run cannot be {action}d")
    done = await S().exec("UPDATE dbc_runs SET status = :n" + (", finished_at = now()" if new == "cancelled" else "") + " WHERE id = :r AND status = :o", n=new, r=rid, o=r["status"])
    if not done:
        raise err(409, "conflict", "The run changed state meanwhile: try again")
    await S().event(rid, f"{action.capitalize()} requested by {user.get('username')}", "warning" if action == "cancel" else "info")
    audit(user, f"dbc_run_{action}", f"run #{rid}")
    return {"status": new}


@router.get("/runs/{rid}/partitions")
async def run_partitions(rid: int, dataset_id: Optional[str] = None, user=Depends(get_current_user)):
    await _run(rid, user)
    return {"partitions": await S().all("SELECT dataset_id, part_no, status, attempts, rows, worker, error, started_at, finished_at, checkpoint->'counts' AS counts FROM dbc_partitions "
                                        "WHERE run_id = :r AND (CAST(:d AS TEXT) IS NULL OR dataset_id = :d) ORDER BY dataset_id, part_no LIMIT 5000", r=rid, d=dataset_id)}


@router.get("/runs/{rid}/events")
async def run_events(rid: int, after: int = 0, user=Depends(get_current_user)):
    await _run(rid, user)
    return {"events": await S().all("SELECT id, ts, level, message FROM dbc_run_events WHERE run_id = :r AND id > :a ORDER BY id LIMIT 500", r=rid, a=after)}


# ---- results ------------------------------------------------------------------------------------------------------------------
_DIFF_COLS = "id, dataset_id, part_no, diff_type, key_text, key_json, columns, src, tgt, reviewed, disposition, review_comment, reviewed_by, reviewed_at"


def _diff_where(rid: int, dataset_id, diff_type, reviewed, q, column) -> tuple:
    w = ["run_id = :r"]
    p: Dict[str, Any] = {"r": rid}
    if dataset_id: w.append("dataset_id = :d"); p["d"] = dataset_id
    if diff_type: w.append("diff_type = ANY(:t)"); p["t"] = diff_type.split(",")[:12]
    if reviewed is not None: w.append("reviewed = :rv"); p["rv"] = reviewed
    if q:
        w.append("key_text ILIKE :q ESCAPE '\\'"); p["q"] = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    if column:
        w.append("columns @> CAST(:col AS JSONB)"); p["col"] = js([{"id": column, "status": "different"}])
    return " AND ".join(w), p


@router.get("/runs/{rid}/differences")
async def differences(rid: int, dataset_id: Optional[str] = None, diff_type: Optional[str] = Query(None, max_length=200), reviewed: Optional[bool] = None,
                      q: str = Query("", max_length=200), column: Optional[str] = Query(None, max_length=40), after: int = 0,
                      limit: int = Query(100, ge=1, le=500), user=Depends(get_current_user)):
    """Cursor pagination (after = last id seen): never offsets through millions of rows."""
    await _run(rid, user)
    w, p = _diff_where(rid, dataset_id, diff_type, reviewed, q, column)
    rows = await S().all(f"SELECT {_DIFF_COLS} FROM dbc_differences WHERE {w} AND id > :a ORDER BY id LIMIT :l", **p, a=after, l=limit)
    total = await S().val(f"SELECT COUNT(*) FROM (SELECT 1 FROM dbc_differences WHERE {w} LIMIT 100001) x", **p)
    return {"differences": rows, "next": rows[-1]["id"] if len(rows) == limit else None, "total": total, "total_capped": total > 100000}


@router.get("/runs/{rid}/differences/facets")
async def difference_facets(rid: int, dataset_id: Optional[str] = None, user=Depends(get_current_user)):
    await _run(rid, user)
    by_type = await S().all("SELECT diff_type, COUNT(*) AS n, COUNT(*) FILTER (WHERE reviewed) AS reviewed FROM dbc_differences WHERE run_id = :r "
                            "AND (CAST(:d AS TEXT) IS NULL OR dataset_id = :d) GROUP BY 1 ORDER BY 2 DESC", r=rid, d=dataset_id)
    by_col = await S().all("SELECT c->>'id' AS column_id, COUNT(*) AS n FROM dbc_differences x CROSS JOIN LATERAL jsonb_array_elements(x.columns) c "
                           "WHERE x.run_id = :r AND (CAST(:d AS TEXT) IS NULL OR x.dataset_id = :d) AND c->>'status' = 'different' GROUP BY 1 ORDER BY 2 DESC LIMIT 50", r=rid, d=dataset_id)
    return {"by_type": by_type, "by_column": by_col}


@router.get("/differences/{did}")
async def difference(did: int, user=Depends(get_current_user)):
    d = await S().one(f"SELECT run_id, {_DIFF_COLS} FROM dbc_differences WHERE id = :d", d=did)
    if not d:
        raise err(404, "not_found", "Difference not found")
    await _run(d["run_id"], user)
    ds = await S().one("SELECT name, meta FROM dbc_run_datasets WHERE run_id = :r AND dataset_id = :d", r=d["run_id"], d=d["dataset_id"])
    d["dataset"] = ds
    if d["reviewed_by"]:
        d["reviewed_by_name"] = await S().val("SELECT username FROM users WHERE id = :u", u=d["reviewed_by"])
    return d


class ReviewIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reviewed: bool
    disposition: Literal["", "expected", "data_fix_needed", "mapping_issue", "false_positive", "investigating", "accepted_risk"] = ""
    comment: str = Field("", max_length=4000)


@router.post("/differences/{did}/review")
async def review(did: int, body: ReviewIn, user=Depends(get_current_user)):
    d = await S().one("SELECT run_id, key_text, diff_type FROM dbc_differences WHERE id = :d", d=did)
    if not d:
        raise err(404, "not_found", "Difference not found")
    await _run(d["run_id"], user, "editor")
    await S().exec("UPDATE dbc_differences SET reviewed = :r, disposition = :p, review_comment = :c, reviewed_by = :u, reviewed_at = now() WHERE id = :d",
                   r=body.reviewed, p=body.disposition, c=body.comment, u=user["user_id"], d=did)
    audit(user, "dbc_difference_reviewed", f"run #{d['run_id']} {d['diff_type']} {d['key_text'][:80]!r}: {'reviewed' if body.reviewed else 'reopened'} {body.disposition}".strip())
    return await difference(did, user)


# ---- history ------------------------------------------------------------------------------------------------------------------
@router.get("/run-compare")
async def run_compare(a: int, b: int, user=Depends(get_current_user)):
    ra, rb = await _run(a, user), await _run(b, user)
    try:
        return await history.compare_runs(S(), ra["id"], rb["id"])
    except LookupError:
        raise err(404, "not_found", "Run not found")


@router.get("/projects/{pid}/trends")
async def trends(pid: int, user=Depends(get_current_user)):
    await need(user, pid)
    return await history.trends(S(), pid)


# ---- exports ------------------------------------------------------------------------------------------------------------------
def _flat(v: Any) -> str:
    if v is None:
        return ""
    if isinstance(v, dict):
        if v.get("$masked"): return "•••• (masked)"
        for k in ("$n", "$t", "$s", "$j", "$x"):
            if k in v: return str(v[k])
        return json.dumps(v, ensure_ascii=False)
    s = str(v)
    return "'" + s if s[:1] in ("=", "+", "-", "@", "\t", "\r") else s


@router.get("/runs/{rid}/export")
async def export(rid: int, fmt: Literal["csv", "json"] = "csv", dataset_id: Optional[str] = None, diff_type: Optional[str] = Query(None, max_length=200),
                 reviewed: Optional[bool] = None, user=Depends(get_current_user)):
    r = await _run(rid, user)
    pol = await S().policies()
    cap = int(pol["export_row_limit"])
    w, p = _diff_where(rid, dataset_id, diff_type, reviewed, "", None)
    metas = {d["dataset_id"]: d for d in await S().all("SELECT dataset_id, name, meta FROM dbc_run_datasets WHERE run_id = :r", r=rid)}
    audit(user, "dbc_export", f"run #{rid} {fmt}" + (f" dataset {dataset_id}" if dataset_id else ""))

    async def rows():
        last, sent = 0, 0
        while sent < cap:
            batch = await S().all(f"SELECT {_DIFF_COLS} FROM dbc_differences WHERE {w} AND id > :a ORDER BY id LIMIT 2000", **p, a=last)
            if not batch:
                return
            for x in batch:
                yield x
                sent += 1
                if sent >= cap:
                    break
            last = batch[-1]["id"]

    stamp = time.strftime("%Y%m%d-%H%M%S")
    if fmt == "json":
        async def gen_json():
            yield '{"run": ' + json.dumps({k: r[k] for k in ("id", "name", "status", "canon_version", "hash_alg")}, default=str) + ', "differences": [\n'
            first = True
            async for x in rows():
                x = {**x, "dataset": metas.get(x["dataset_id"], {}).get("name")}
                yield ("" if first else ",\n") + json.dumps(x, default=str, ensure_ascii=False)
                first = False
            yield f'\n], "row_limit": {cap}}}\n'
        return StreamingResponse(gen_json(), media_type="application/json", headers={"Content-Disposition": f'attachment; filename="run-{rid}-differences-{stamp}.json"', "Cache-Control": "no-store"})

    async def gen_csv():
        buf = io.StringIO()
        wr = csv.writer(buf)
        wr.writerow(["difference_id", "dataset", "type", "key", "column", "source_column", "target_column", "source_value", "target_value", "column_status", "reviewed", "disposition", "comment"])
        yield "﻿" + buf.getvalue(); buf.seek(0); buf.truncate()
        n = 0
        async for x in rows():
            meta = (metas.get(x["dataset_id"]) or {}).get("meta") or {}
            cols = {c["id"]: c for c in meta.get("columns", [])}
            changed = [c for c in (x["columns"] or []) if c.get("status") == "different"]     # normalization-only columns are not differences
            base = [x["id"], (metas.get(x["dataset_id"]) or {}).get("name", x["dataset_id"]), x["diff_type"], _flat(x["key_text"])]
            tail = [x["reviewed"], x["disposition"], _flat(x["review_comment"])]
            if changed:
                for c in changed:
                    m = cols.get(c["id"], {})
                    wr.writerow(base + [c["id"], m.get("source", ""), m.get("target", ""), _flat((x["src"] or {}).get(c["id"])), _flat((x["tgt"] or {}).get(c["id"])), c.get("status")] + tail)
            else:
                wr.writerow(base + ["", "", "", "", "", ""] + tail)
            n += 1
            if n % 500 == 0:
                yield buf.getvalue(); buf.seek(0); buf.truncate()
        if n >= cap:
            wr.writerow([f"# truncated at {cap:,} differences (policy export_row_limit)"])
        yield buf.getvalue()
    return StreamingResponse(gen_csv(), media_type="text/csv; charset=utf-8", headers={"Content-Disposition": f'attachment; filename="run-{rid}-differences-{stamp}.csv"', "Cache-Control": "no-store"})


async def _report_parts(r: Dict[str, Any]):
    project = await S().one("SELECT * FROM dbc_projects WHERE id = :p", p=r["project_id"])
    mapping = await S().one("SELECT * FROM dbc_mappings WHERE id = :m", m=r["mapping_id"])
    version = await S().one("SELECT id, version, source_snapshot_id, target_snapshot_id FROM dbc_mapping_versions WHERE id = :v", v=r["mapping_version_id"])
    sc, tc = await _conn(mapping["source_connection_id"]), await _conn(mapping["target_connection_id"])
    datasets = await S().all("SELECT dataset_id, name, status, counts, truncated, meta FROM dbc_run_datasets WHERE run_id = :r ORDER BY name", r=r["id"])
    operator = await S().val("SELECT username FROM users WHERE id = :u", u=r["created_by"]) or f"user #{r['created_by']}"
    samples = await S().all("SELECT dataset_id, diff_type, key_text, columns FROM dbc_differences WHERE run_id = :r ORDER BY id LIMIT 50", r=r["id"])
    return project, mapping, version, {"source": sc, "target": tc}, datasets, operator, samples


@router.get("/runs/{rid}/report", response_class=HTMLResponse)
async def report(rid: int, user=Depends(get_current_user)):
    r = await _run(rid, user)
    parts = await _report_parts(r)
    audit(user, "dbc_report", f"run #{rid} summary report")
    return HTMLResponse(reports.build(r, *parts), headers={"Cache-Control": "no-store", "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'"})


class ShareIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    group_id: int
    title: str = Field(min_length=1, max_length=200)
    description: str = Field("", max_length=2000)


@router.post("/runs/{rid}/share")
async def share(rid: int, body: ShareIn, request: Request, user=Depends(get_current_user)):
    """Share the run's diff report (summary, per-dataset counts, consistency, first differences) to a Team Workspace library."""
    r = await _run(rid, user)
    if r["status"] not in FINISHED:
        raise err(409, "not_finished", "Share a run once it has finished")
    project, mapping, version, conns, datasets, operator, samples = await _report_parts(r)
    payload = {"type": "db_diff_report", "run_id": rid, "project": {"id": project["id"], "name": project["name"]}, "run": {k: r[k] for k in ("name", "status", "created_at", "started_at", "finished_at",
                "canon_version", "hash_alg", "summary", "consistency", "warnings")}, "mapping": {"name": mapping["name"], "version": version["version"]},
               "source": {"name": conns["source"]["name"], "engine": conns["source"]["engine"], "environment": conns["source"]["environment"]},
               "target": {"name": conns["target"]["name"], "engine": conns["target"]["engine"], "environment": conns["target"]["environment"]},
               "datasets": [{"name": d["name"], "status": d["status"], "counts": d["counts"], "truncated": d["truncated"], "filter": (d.get("meta") or {}).get("filter")} for d in datasets],
               "samples": [{"dataset": s["dataset_id"], "type": s["diff_type"], "key": s["key_text"][:200],
                            "columns": [c.get("id") for c in (s.get("columns") or []) if c.get("status") == "different"]} for s in samples[:200]],
               "operator": operator, "shared_by": user.get("username")}
    from workspace import library
    item = await library.create_item(body.group_id, library.ItemIn(kind="db_diff_report", title=body.title, description=body.description, payload=payload), user=user)
    audit(user, "dbc_report_shared", f"run #{rid} to group #{body.group_id}")
    return item


# ---- administration -------------------------------------------------------------------------------------------------------------
def _admin(user):
    if user.get("role") != "admin":
        raise err(403, "forbidden", "Administrators only")


@router.get("/policies")
async def get_policies(user=Depends(get_current_user)):
    return {"policies": await S().policies(), "defaults": DEFAULT_POLICIES, "canon_version": C.CANON_VERSION, "hash_alg": C.HASH_ALG, "default_normalization": C.DEFAULT_POLICY,
            "is_admin": user.get("role") == "admin"}


_POLICY_TYPES = {"max_concurrent_runs": (int, 1, 50), "max_stored_differences": (int, 100, 10_000_000), "fetch_size": (int, 100, 100000), "rows_per_bucket": (int, 1000, 5_000_000),
                 "max_run_rows": (int, 0, 10_000_000_000), "kill_switch": (bool, None, None), "prod_requires_admin": (bool, None, None), "retention_days": (int, 0, 3650),
                 "max_attempts": (int, 1, 20), "export_row_limit": (int, 1000, 50_000_000)}


@router.patch("/policies")
async def patch_policies(body: Dict[str, Any], user=Depends(get_current_user)):
    _admin(user)
    rows = []
    for k, v in body.items():
        t = _POLICY_TYPES.get(k)
        if not t:
            raise err(422, "invalid", f"Unknown policy {k!r}")
        typ, lo, hi = t
        if typ is bool and not isinstance(v, bool) or typ is int and (isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi):
            raise err(422, "invalid", f"{k} must be " + ("true or false" if typ is bool else f"an integer between {lo:,} and {hi:,}"))
        rows.append({"k": k, "v": js(v), "u": user["user_id"]})
    await S().many("INSERT INTO dbc_policies (key, value, updated_by) VALUES (:k, CAST(:v AS JSONB), :u) ON CONFLICT (key) DO UPDATE SET value = CAST(:v AS JSONB), updated_by = :u, updated_at = now()", rows)
    audit(user, "dbc_policies_changed", ", ".join(f"{r['k']}={r['v']}" for r in rows), "warning" if any(r["k"] == "kill_switch" for r in rows) else "info")
    return await get_policies(user)


@router.get("/audit")
async def audit_events(limit: int = Query(200, ge=1, le=1000), q: str = Query("", max_length=100), user=Depends(get_current_user)):
    _admin(user)
    lq = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    rows = await S().all("SELECT id, created_at, username, event_type, detail, severity FROM audit_log WHERE event_type LIKE 'dbc\\_%' "
                         "AND (:q = '' OR detail ILIKE :lq ESCAPE '\\' OR username ILIKE :lq ESCAPE '\\') ORDER BY id DESC LIMIT :l", q=q, lq=lq, l=limit)
    return {"events": rows}
