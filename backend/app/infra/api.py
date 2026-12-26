"""HTTP API of the Infrastructure Center: /api/infra/...  (Monitoring tab, administrators only, like the tab itself.)

Reading is cheap: everything comes from Redis (written by the collector), never from the servers. Only on-demand views
(process details, services, logs) and actions run a command on a server, and every action is audited. Signals, service
actions and the terminal are off until an administrator turns them on in the Infrastructure settings.
"""
from __future__ import annotations

import asyncio
import json
import re
import time
from typing import Any, Dict, List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, field_validator

from deps import require_admin

from . import engine as E
from . import parse as P
from . import script as S
from .store import METRICS, Store, public
from .transport import PROFILES, SshTransport, TransportError, _classify as _classify_net, tcp_probe

router = APIRouter(prefix="/api/infra", tags=["infrastructure"])
_store: Optional[Store] = None
_audit = None
_redis = None
HOST_RE = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9.\-:]{0,253})$")


def configure(store: Store, audit_log, redis_fn) -> None:
    global _store, _audit, _redis
    _store, _audit, _redis = store, audit_log, redis_fn


def St() -> Store:
    if _store is None:
        raise err(503, "unavailable", "The Infrastructure Center is not available yet (database not ready). It retries by itself.")
    return _store


def R():
    return _redis() if _redis else None


async def access_changed() -> None:
    """Tells every open remote session (on every worker) to re-check its access now, not at its next periodic check."""
    r = R()
    if r is not None:
        try:
            await r.incr("remote:access_gen")
        except Exception:
            pass


def err(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status, detail=message, headers={"X-Error-Code": code})


def audit(user: Dict[str, Any], event: str, detail: str, severity: str = "info", **kw) -> None:
    """Durable audit write in the background (audit_log: database, else the spool). kw: category, target, outcome, session_id."""
    if _audit is not None:
        try:
            _audit.write_audit_background(user["user_id"], user.get("username"), event, detail[:900], None, severity, **kw)
        except Exception:
            pass


def _enc(v: str) -> str:
    from config import settings
    return settings.encrypt_password(v) if v else ""


async def _bump() -> None:
    r = R()
    if r is not None:
        try:
            await r.incr(E.REV_KEY)
        except Exception:
            pass


async def _server(sid: int) -> Dict[str, Any]:
    s = await St().server(sid)
    if not s:
        raise err(404, "not_found", "Server not found")
    return s


def _te(e: TransportError) -> HTTPException:
    return err(502, e.code, e.message)


# ==================================================================================================================================
# servers
class ServerIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=80)
    transport: Literal["ssh", "local"] = "ssh"
    host: str = Field(default="", max_length=255)
    port: int = Field(default=22, ge=1, le=65535)
    username: str = Field(default="", max_length=64)
    auth: Literal["password", "key"] = "password"
    password: Optional[str] = Field(default=None, max_length=256)        # None = keep the stored one
    private_key: Optional[str] = Field(default=None, max_length=16384)
    passphrase: Optional[str] = Field(default=None, max_length=256)
    profile: Literal["modern", "legacy"] = "modern"
    jump_id: Optional[int] = None
    interval_s: int = Field(default=15, ge=5, le=3600)
    enabled: bool = True
    tags: List[str] = Field(default_factory=list, max_length=12)
    notes: str = Field(default="", max_length=500)
    log_paths: List[str] = Field(default_factory=list, max_length=20)
    # remote access
    os_family: Literal["linux", "windows", "other"] = "linux"
    monitor: bool = True
    protocols: List[Literal["ssh", "rdp", "vnc"]] = Field(default_factory=lambda: ["ssh"], max_length=3)
    rdp_port: int = Field(default=3389, ge=1, le=65535)
    vnc_port: int = Field(default=5900, ge=1, le=65535)
    rdp_domain: str = Field(default="", max_length=64)
    rdp_security: Literal["any", "nla", "tls", "rdp"] = "any"
    rdp_ignore_cert: bool = True

    @field_validator("protocols")
    @classmethod
    def _protocols(cls, v: List[str]) -> List[str]:
        return list(dict.fromkeys(v))

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("name is required")
        return v

    @field_validator("tags")
    @classmethod
    def _tags(cls, v: List[str]) -> List[str]:
        return [t.strip()[:24] for t in v if t.strip()]

    @field_validator("log_paths")
    @classmethod
    def _logs(cls, v: List[str]) -> List[str]:
        out = []
        for p in v:
            p = p.strip()
            if p and (not p.startswith("/") or len(p) > 255 or any(c in p for c in "\n\r\x00")):
                raise ValueError(f"log path must be an absolute path: {p[:60]}")
            if p:
                out.append(p)
        return out


def _remote_params(body: ServerIn) -> Dict[str, Any]:
    windows = body.os_family != "linux"
    return dict(osf=body.os_family, mon=body.monitor and not windows, protos=json.dumps(body.protocols), rdpp=body.rdp_port, vncp=body.vnc_port,
                dom=body.rdp_domain.strip(), rsec=body.rdp_security, ric=body.rdp_ignore_cert)


def _check(body: ServerIn) -> None:
    if body.transport == "ssh":
        if not HOST_RE.match(body.host.strip()):
            raise err(422, "bad_host", "Enter a host name or IP address")
        if not re.match(r"^[A-Za-z0-9._][A-Za-z0-9._@\\-]{0,63}$", body.username.strip()):
            raise err(422, "bad_user", "Enter the user name")
        if not body.protocols:
            raise err(422, "bad_protocols", "Choose at least one way to reach the server (SSH, RDP or VNC)")
        if any(c in body.rdp_domain for c in "\n\r\x00,;"):
            raise err(422, "bad_domain", "Invalid Windows domain")


@router.get("/servers")
async def list_servers(user=Depends(require_admin)):
    return [public(s) for s in await St().servers()]


@router.post("/servers")
async def create_server(body: ServerIn, user=Depends(require_admin)):
    _check(body)
    if body.transport == "local" and any(s["transport"] == "local" for s in await St().servers()):
        raise err(409, "duplicate", "This server is already in the list")
    try:
        row = await St().exec(
            """INSERT INTO infra_servers (name, transport, host, port, username, auth, secret, key_secret, passphrase_secret, profile, jump_id,
                   interval_s, enabled, tags, notes, log_paths, created_by, os_family, monitor, protocols, rdp_port, vnc_port, rdp_domain, rdp_security, rdp_ignore_cert)
               VALUES (:name,:tr,:host,:port,:user,:auth,:sec,:key,:pp,:prof,:jump,:iv,:en,CAST(:tags AS JSONB),:notes,CAST(:logs AS JSONB),:by,
                       :osf,:mon,CAST(:protos AS JSONB),:rdpp,:vncp,:dom,:rsec,:ric) RETURNING *""",
            name=body.name, tr=body.transport, host=body.host.strip(), port=body.port, user=body.username.strip(), auth=body.auth,
            sec=_enc(body.password or ""), key=_enc(body.private_key or ""), pp=_enc(body.passphrase or ""), prof=body.profile, jump=body.jump_id,
            iv=body.interval_s, en=body.enabled, tags=json.dumps(body.tags), notes=body.notes, logs=json.dumps(body.log_paths), by=user["user_id"], **_remote_params(body))
    except Exception as e:
        if "infra_servers_name" in str(e) or "unique" in str(e).lower():
            raise err(409, "duplicate", "A server with this name already exists")
        raise
    audit(user, "infra_server_added", f"{body.name} (this server)" if body.transport == "local" else f"{body.name} (ssh {body.username}@{body.host}:{body.port}, profile {body.profile})")
    await _bump()
    return public(row)


@router.put("/servers/{sid}")
async def update_server(sid: int, body: ServerIn, user=Depends(require_admin)):
    _check(body)
    old = await _server(sid)
    if body.jump_id == sid:
        raise err(422, "bad_jump", "A server cannot be its own jump host")
    same_target = (old["host"], old["port"]) == (body.host.strip(), body.port)
    sets = dict(name=body.name, host=body.host.strip(), port=body.port, user=body.username.strip(), auth=body.auth, prof=body.profile, jump=body.jump_id,
                iv=body.interval_s, en=body.enabled, tags=json.dumps(body.tags), notes=body.notes, logs=json.dumps(body.log_paths), i=sid, **_remote_params(body),
                sec=old["secret"] if body.password is None else _enc(body.password),
                key=old["key_secret"] if body.private_key is None else _enc(body.private_key),
                pp=old["passphrase_secret"] if body.passphrase is None else _enc(body.passphrase),
                hk=old["host_key"] if same_target else "", hka=old["host_key_alg"] if same_target else "")
    if body.auth == "password":
        sets["key"], sets["pp"] = "", ""
    else:
        sets["sec"] = ""
    try:
        row = await St().exec(
            """UPDATE infra_servers SET name=:name, host=:host, port=:port, username=:user, auth=:auth, secret=:sec, key_secret=:key, passphrase_secret=:pp,
                   profile=:prof, jump_id=:jump, interval_s=:iv, enabled=:en, tags=CAST(:tags AS JSONB), notes=:notes, log_paths=CAST(:logs AS JSONB),
                   host_key=:hk, host_key_alg=:hka, os_family=:osf, monitor=:mon, protocols=CAST(:protos AS JSONB), rdp_port=:rdpp, vnc_port=:vncp,
                   rdp_domain=:dom, rdp_security=:rsec, rdp_ignore_cert=:ric, updated_at=now() WHERE id=:i RETURNING *""", **sets)
    except Exception as e:
        if "unique" in str(e).lower():
            raise err(409, "duplicate", "A server with this name already exists")
        raise
    audit(user, "infra_server_changed", f"{body.name}: profile {body.profile}, enabled {body.enabled}" + ("" if same_target else ", new address: host key must be approved again"))
    await _bump()
    await access_changed()
    return public(row)


@router.delete("/servers/{sid}")
async def delete_server(sid: int, user=Depends(require_admin)):
    s = await _server(sid)
    await St().exec("UPDATE infra_servers SET jump_id = NULL WHERE jump_id = :i", i=sid)
    await St().exec("DELETE FROM infra_servers WHERE id = :i", i=sid)
    r = R()
    if r is not None:
        try:
            await r.delete(E.k_snap(sid), E.k_ring(sid), E.k_min(sid), E.k_procs(sid))
        except Exception:
            pass
    audit(user, "infra_server_removed", s["name"], "warning")
    await _bump()
    await access_changed()
    return {"ok": True}


class TestIn(ServerIn):
    server_id: Optional[int] = None                                       # testing an edited server: blank secrets = stored ones
    name: str = Field(default="test", max_length=80)


@router.post("/test")
async def test_connection(body: TestIn, user=Depends(require_admin)):
    """Step by step: name lookup, TCP + SSH banner, handshake + host key, login, a command. Each stage reports its time or the
    reason it failed, so a person can tell a firewall from a wrong password from an old server."""
    r = R()
    if r is not None:
        n = await r.incr(f"infra:test:{user['user_id']}")
        if n == 1:
            await r.expire(f"infra:test:{user['user_id']}", 60)
        if n > 20:
            raise err(429, "rate_limited", "Too many connection tests: wait a minute")
    stages: List[Dict[str, Any]] = []
    srv = {"transport": body.transport, "host": body.host.strip(), "port": body.port, "username": body.username.strip(), "profile": body.profile,
           "secret": _enc(body.password or ""), "key_secret": _enc(body.private_key or ""), "passphrase_secret": _enc(body.passphrase or ""),
           "host_key": "", "jump_id": body.jump_id, "id": -1}
    pinned = ""
    if body.server_id:
        old = await _server(body.server_id)
        for k, field in (("secret", "password"), ("key_secret", "private_key"), ("passphrase_secret", "passphrase")):
            if getattr(body, field) is None:
                srv[k] = old[k]
        if (old["host"], old["port"]) == (srv["host"], srv["port"]):
            pinned = old["host_key"]
    if body.transport == "local":
        t0 = time.monotonic()
        out = await E.LocalTransport().run(S.build(["inventory"]))
        inv = P.inventory(S.split(out))
        stages.append({"stage": "command", "ok": True, "ms": round((time.monotonic() - t0) * 1000, 1)})
        return {"ok": True, "stages": stages, "inventory": {k: v for k, v in inv.items() if k != "users"}}
    _check(body)
    for proto, port in (("rdp", body.rdp_port), ("vnc", body.vnc_port)):
        if proto in body.protocols:
            t0 = time.monotonic()
            try:
                rr, ww = await asyncio.wait_for(asyncio.open_connection(srv["host"], port), 8.0)
                ww.close()
                stages.append({"stage": proto, "ok": True, "ms": round((time.monotonic() - t0) * 1000, 1)})
            except Exception as e:
                ce = _classify_net(e)
                stages.append({"stage": proto, "ok": False, "code": ce.code, "message": f"{proto.upper()} port {port}: {ce.message}"})
    if "ssh" not in body.protocols:
        return {"ok": all(s["ok"] for s in stages), "stages": stages}
    from . import sim
    simulated = sim.enabled()
    if simulated:
        stages.append({"stage": "network", "ok": True, "ms": 0.1, "simulated": True})
    elif not body.jump_id:
        try:
            ms = await tcp_probe(srv["host"], srv["port"], 8.0)
            stages.append({"stage": "network", "ok": True, "ms": ms})
        except TransportError as e:
            stages.append({"stage": e.stage if e.stage in ("dns", "tcp") else "network", "ok": False, "code": e.code, "message": e.message})
            return {"ok": False, "stages": stages}
    try:
        if not simulated:
            import asyncssh  # noqa: F401
    except ImportError:
        stages.append({"stage": "handshake", "ok": False, "code": "missing", "message": "SSH support is not installed on this backend (python package asyncssh)"})
        return {"ok": False, "stages": stages}
    jump = await St().server(body.jump_id) if body.jump_id else None
    if jump is not None and not jump.get("host_key"):
        stages.append({"stage": "hostkey", "ok": False, "code": "hostkey_new", "message": "the jump host's key is not approved yet: test and approve the jump host first"})
        return {"ok": False, "stages": stages}
    srv["host_key"] = pinned                                              # a pinned key is checked before any password is sent
    tgt = E.target_of(srv, jump)
    tgt.retries = 1                                                       # a test answers sooner: one more try after no answer
    tr = sim.SimTransport(tgt) if simulated else SshTransport(tgt)
    t0 = time.monotonic()
    try:
        out = await tr.run(S.build(["inventory"]), 20)
        info = await tr.info()
        stages.append({"stage": "login", "ok": True, "ms": round((time.monotonic() - t0) * 1000, 1), "server_version": info.get("server_version", "")})
        inv = P.inventory(S.split(out))
        ok_cmd = bool(inv.get("clk_tck") and inv.get("hostname"))
        stages.append({"stage": "command", "ok": ok_cmd, **({} if ok_cmd else {"code": "command", "message": "logged in, but /proc could not be read (not Linux, or a restricted shell)"})})
        fp, alg = info.get("host_key", ""), info.get("host_key_alg", "")
        return {"ok": ok_cmd, "stages": stages, "inventory": {k: v for k, v in inv.items() if k != "users"},
                "host_key": fp, "host_key_alg": alg, "host_key_status": "pinned" if pinned and fp == pinned else ("changed" if pinned else "new")}
    except TransportError as e:
        seen = tr.seen_key
        stages.append({"stage": e.stage, "ok": False, "code": e.code, "message": e.message})
        return {"ok": False, "stages": stages, "host_key": seen[1] if seen else "", "host_key_alg": seen[0] if seen else "",
                "host_key_status": ("changed" if pinned and seen and seen[1] != pinned else "")}
    finally:
        await tr.close()


class KeyIn(BaseModel):
    fingerprint: str = Field(pattern=r"^SHA256:[A-Za-z0-9+/]{20,64}$")
    algorithm: str = Field(default="", max_length=40)


@router.post("/servers/{sid}/host-key")
async def approve_host_key(sid: int, body: KeyIn, user=Depends(require_admin)):
    s = await _server(sid)
    await St().exec("UPDATE infra_servers SET host_key = :k, host_key_alg = :a, updated_at = now() WHERE id = :i", k=body.fingerprint, a=body.algorithm, i=sid)
    audit(user, "infra_host_key_approved", f"{s['name']}: {body.fingerprint}" + (f" (was {s['host_key']})" if s["host_key"] else ""), "warning" if s["host_key"] else "info")
    await _bump()
    return {"ok": True}


# ==================================================================================================================================
# reading (Redis only)
async def _snaps(ids: List[int]) -> Dict[int, Any]:
    r = R()
    if r is None or not ids:
        return {}
    vals = await r.mget([E.k_snap(i) for i in ids])
    return {i: json.loads(v) for i, v in zip(ids, vals) if v}


async def _ring(sid: int, n: int) -> List[List[Any]]:
    r = R()
    if r is None:
        return []
    return [json.loads(x) for x in await r.lrange(E.k_ring(sid), -n, -1)]


@router.get("/overview")
async def overview(user=Depends(require_admin)):
    r = R()
    if r is not None:
        await r.set("infra:watch:all", "1", ex=12)
    servers = await St().servers()
    snaps = await _snaps([s["id"] for s in servers])
    spark: Dict[int, Any] = {}
    if r is not None and servers:
        pipe = r.pipeline(transaction=False)
        for s in servers:
            pipe.lrange(E.k_ring(s["id"]), -90, -1)
        for s, pts in zip(servers, await pipe.execute()):
            spark[s["id"]] = [json.loads(p) for p in pts]
    alerts = await St().all("SELECT server_id, severity, count(*) AS n FROM infra_alerts WHERE state = 'firing' GROUP BY server_id, severity")
    by: Dict[int, Dict[str, int]] = {}
    for a in alerts:
        by.setdefault(a["server_id"], {})[a["severity"]] = a["n"]
    out = []
    for s in servers:
        snap = snaps.get(s["id"]) or {}
        state = "disabled" if not s["enabled"] else (snap.get("state") or "connecting")
        if s["enabled"] and s["transport"] == "ssh" and "ssh" in (s.get("protocols") or ["ssh"]) and not s["host_key"]:
            state = "hostkey_new"
        elif s["enabled"] and not E.collectable(s) and state != "hostkey_new":
            state = "remote_only"                                       # a Windows / non-monitored server: only remote sessions
        out.append({**{k: s[k] for k in ("id", "name", "transport", "host", "port", "enabled", "tags", "interval_s", "profile")},
                    "os_family": s.get("os_family") or "linux", "protocols": s.get("protocols") or ["ssh"],
                    "state": state, "error": snap.get("error"), "t": snap.get("t"), "last_ok": snap.get("last_ok"), "rtt_ms": snap.get("rtt_ms"),
                    "summary": snap.get("summary") or {}, "os": (snap.get("inventory") or s["inventory"] or {}).get("os"),
                    "os_version": (snap.get("inventory") or s["inventory"] or {}).get("os_version"),
                    "cpus": (snap.get("inventory") or s["inventory"] or {}).get("cpus"),
                    "mem_total": ((snap.get("fast") or {}).get("mem") or {}).get("total"),
                    "hostname": (snap.get("inventory") or {}).get("hostname"), "alerts": by.get(s["id"], {}), "spark": spark.get(s["id"], [])})
    counts = {"servers": len(out), "ok": sum(1 for x in out if x["state"] == "ok"),
              "down": sum(1 for x in out if x["state"] in ("error", "hostkey")), "alerts": sum(sum(v.values()) for v in by.values())}
    return {"servers": out, "counts": counts, "fields": E.HISTORY_FIELDS, "t": time.time()}


@router.get("/servers/{sid}")
async def server_detail(sid: int, user=Depends(require_admin)):
    s = await _server(sid)
    r = R()
    if r is not None:
        await r.set(E.k_watch(sid), "1", ex=8)                           # this page is open: collect every 2 s, with processes
    snap = (await _snaps([sid])).get(sid) or {"state": "connecting" if s["enabled"] else "disabled"}
    if s["enabled"] and s["transport"] == "ssh" and "ssh" in (s.get("protocols") or ["ssh"]) and not s["host_key"]:
        snap["state"] = "hostkey_new"
    elif s["enabled"] and not E.collectable(s) and snap.get("state") in (None, "connecting"):
        snap["state"] = "remote_only"
    snap["server"] = public(s)
    snap["alerts"] = await St().all("SELECT * FROM infra_alerts WHERE server_id = :s AND state = 'firing' ORDER BY started_at DESC", s=sid)
    return snap


@router.get("/servers/{sid}/history")
async def history(sid: int, range: Literal["5m", "15m", "1h", "6h", "24h", "7d"] = "15m", user=Depends(require_admin)):
    await _server(sid)
    secs = {"5m": 300, "15m": 900, "1h": 3600, "6h": 21600, "24h": 86400, "7d": 604800}[range]
    r = R()
    if r is None:
        return {"fields": E.HISTORY_FIELDS, "points": []}
    since = time.time() - secs
    if secs <= 3600:
        pts = [json.loads(x) for x in await r.lrange(E.k_ring(sid), -E.RING_MAX, -1)]
    else:
        pts = [json.loads(x) for x in await r.lrange(E.k_min(sid), -(secs // 60), -1)]
    return {"fields": E.HISTORY_FIELDS, "points": [p for p in pts if p[0] >= since], "resolution": "full" if secs <= 3600 else "1m"}


@router.get("/servers/{sid}/processes")
async def processes(sid: int, user=Depends(require_admin)):
    await _server(sid)
    r = R()
    if r is None:
        return {"t": None, "procs": []}
    await r.set(E.k_watch(sid), "1", ex=8)
    raw = await r.get(E.k_procs(sid))
    return json.loads(raw) if raw else {"t": None, "procs": []}


@router.get("/servers/{sid}/processes/{pid}")
async def process_detail(sid: int, pid: int, user=Depends(require_admin)):
    s = await _server(sid)
    try:
        sec = S.split(await E.run_once(s, S.proc_detail(pid), 15))
    except ValueError:
        raise err(422, "bad_pid", "Invalid process id")
    except TransportError as e:
        raise _te(e)
    if not sec.get("status", "").strip():
        raise err(404, "gone", "The process has exited")
    status = {}
    for l in sec.get("status", "").splitlines():
        k, _, v = l.partition(":")
        status[k.strip()] = " ".join(v.split())
    io = {}
    for l in sec.get("io", "").splitlines():
        k, _, v = l.partition(":")
        if v.strip().isdigit():
            io[k.strip()] = int(v)
    return {"pid": pid, "cmdline": sec.get("cmd", "").strip()[:4000], "cwd": sec.get("cwd", "").strip(), "exe": sec.get("exe", "").strip(),
            "fds": int(sec["fds"].strip()) if sec.get("fds", "").strip().isdigit() else None, "status": status, "io": io,
            "limits": [" ".join(l.split()) for l in sec.get("limits", "").splitlines()],
            "children": [int(x) for x in sec.get("children", "").split() if x.isdigit()][:200]}


class SignalIn(BaseModel):
    signal: Literal["TERM", "KILL", "HUP", "INT", "STOP", "CONT"]


async def _allowed(flag: str, what: str) -> None:
    if not (await St().settings()).get(flag):
        raise err(403, "disabled", f"{what} is turned off. An administrator can turn it on in Infrastructure settings.")


@router.post("/servers/{sid}/processes/{pid}/signal")
async def send_signal(sid: int, pid: int, body: SignalIn, user=Depends(require_admin)):
    await _allowed("allow_process_control", "Process control")
    s = await _server(sid)
    try:
        sec = S.split(await E.run_once(s, S.signal(pid, body.signal), 15))
    except ValueError:
        raise err(422, "bad_pid", "Invalid process id")
    except TransportError as e:
        raise _te(e)
    rc = sec.get("rc", "").strip()
    ok = rc == "0"
    audit(user, "infra_process_signal", f"{s['name']}: SIG{body.signal} to pid {pid} -> {'ok' if ok else sec.get('out', '').strip()[:200]}", "warning")
    return {"ok": ok, "output": sec.get("out", "").strip()[:2000]}


def _init(s: Dict[str, Any], snap_inv: Optional[Dict[str, Any]] = None) -> str:
    return ((snap_inv or {}).get("init") or (s.get("inventory") or {}).get("init") or "sysv")


async def _inv(sid: int) -> Dict[str, Any]:
    return ((await _snaps([sid])).get(sid) or {}).get("inventory") or {}


@router.get("/servers/{sid}/services")
async def services(sid: int, user=Depends(require_admin)):
    s = await _server(sid)
    init = _init(s, await _inv(sid))
    try:
        sec = S.split(await E.run_once(s, S.services(init), 60))
    except TransportError as e:
        raise _te(e)
    rows = P.services_systemd(sec.get("svc", ""), sec.get("svcfile", "")) if init == "systemd" else P.services_sysv(sec.get("sysv", ""), sec.get("chk", ""))
    settings = await St().settings()
    return {"init": init, "services": rows, "can_control": bool(settings.get("allow_service_control"))}


@router.get("/servers/{sid}/services/{name}")
async def service_status(sid: int, name: str, user=Depends(require_admin)):
    s = await _server(sid)
    try:
        sec = S.split(await E.run_once(s, S.service_status(_init(s, await _inv(sid)), name), 20))
    except ValueError:
        raise err(422, "bad_name", "Invalid service name")
    except TransportError as e:
        raise _te(e)
    return {"name": name, "output": sec.get("out", "")[:20000]}


class ActionIn(BaseModel):
    action: Literal["start", "stop", "restart", "reload"]


@router.post("/servers/{sid}/services/{name}")
async def service_action(sid: int, name: str, body: ActionIn, user=Depends(require_admin)):
    await _allowed("allow_service_control", "Service control")
    s = await _server(sid)
    try:
        sec = S.split(await E.run_once(s, S.service_action(_init(s, await _inv(sid)), name, body.action), 90))
    except ValueError:
        raise err(422, "bad_name", "Invalid service name")
    except TransportError as e:
        raise _te(e)
    ok = sec.get("rc", "").strip() == "0"
    audit(user, "infra_service_action", f"{s['name']}: {body.action} {name} -> {'ok' if ok else sec.get('out', '').strip()[:200]}", "warning")
    return {"ok": ok, "output": sec.get("out", "").strip()[:4000]}


def _log_sources(s: Dict[str, Any], inv: Dict[str, Any]) -> List[Dict[str, str]]:
    out = []
    tools = inv.get("tools") or (s.get("inventory") or {}).get("tools") or []
    if "journalctl" in tools and (inv.get("init") or (s.get("inventory") or {}).get("init")) == "systemd":
        out.append({"id": "journal", "label": "System journal"})
    out.append({"id": "dmesg", "label": "Kernel messages (dmesg)"})
    seen = set()
    for p in list(s.get("log_paths") or []) + list(inv.get("logs") or (s.get("inventory") or {}).get("logs") or []):
        if p not in seen:
            seen.add(p)
            out.append({"id": p, "label": p})
    return out


@router.get("/servers/{sid}/logs")
async def logs(sid: int, source: Optional[str] = None, lines: int = Query(200, ge=10, le=2000), user=Depends(require_admin)):
    s = await _server(sid)
    srcs = _log_sources(s, await _inv(sid))
    if not source:
        return {"sources": srcs, "lines": []}
    if source not in {x["id"] for x in srcs}:
        raise err(403, "not_allowed", "This log is not on the server's list (an administrator can add paths in the server settings)")
    try:
        sec = S.split(await E.run_once(s, S.log_tail(source, lines), 30))
    except ValueError:
        raise err(422, "bad_path", "Invalid log path")
    except TransportError as e:
        raise _te(e)
    return {"sources": srcs, "source": source, "lines": sec.get("out", "").splitlines()[-lines:], "t": time.time()}


# ==================================================================================================================================
# alerts, rules, settings
@router.get("/alerts")
async def alerts(state: Literal["firing", "all"] = "firing", limit: int = Query(200, ge=1, le=1000), user=Depends(require_admin)):
    where = "WHERE a.state = 'firing'" if state == "firing" else ""
    return await St().all(f"SELECT a.*, s.name AS server FROM infra_alerts a JOIN infra_servers s ON s.id = a.server_id {where} "
                          "ORDER BY a.state = 'firing' DESC, a.started_at DESC LIMIT :n", n=limit)


@router.post("/alerts/{aid}/ack")
async def ack(aid: int, user=Depends(require_admin)):
    row = await St().exec("UPDATE infra_alerts SET acked_by = :u, acked_at = now() WHERE id = :i AND acked_at IS NULL RETURNING id, message", u=user.get("username"), i=aid)
    if row:
        audit(user, "infra_alert_ack", row["message"])
    return {"ok": bool(row)}


class RuleIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: Optional[int] = None
    metric: str
    op: Literal[">", "<"] = ">"
    threshold: float = Field(ge=-1e9, le=1e12)
    for_s: int = Field(default=60, ge=0, le=86400)
    severity: Literal["info", "warning", "critical"] = "warning"
    server_id: Optional[int] = None
    enabled: bool = True

    @field_validator("metric")
    @classmethod
    def _metric(cls, v: str) -> str:
        if v not in METRICS:
            raise ValueError("unknown metric")
        return v


@router.get("/rules")
async def rules(user=Depends(require_admin)):
    return {"rules": await St().rules(), "metrics": METRICS}


@router.put("/rules")
async def save_rules(body: List[RuleIn], user=Depends(require_admin)):
    if len(body) > 200:
        raise err(422, "too_many", "At most 200 rules")
    keep = []
    async with St().engine.begin() as c:
        from sqlalchemy import text
        for r in body:
            p = dict(m=r.metric, o=r.op, t=r.threshold, f=r.for_s, s=r.severity, sid=r.server_id, e=r.enabled)
            if r.id:
                res = await c.execute(text("UPDATE infra_alert_rules SET metric=:m, op=:o, threshold=:t, for_s=:f, severity=:s, server_id=:sid, enabled=:e WHERE id=:i RETURNING id"), {**p, "i": r.id})
            else:
                res = await c.execute(text("INSERT INTO infra_alert_rules (metric, op, threshold, for_s, severity, server_id, enabled) VALUES (:m,:o,:t,:f,:s,:sid,:e) RETURNING id"), p)
            got = res.first()
            if got:
                keep.append(got[0])
        await c.execute(text("UPDATE infra_alerts SET state = 'resolved', resolved_at = now() WHERE state = 'firing' AND (rule_id IS NULL OR NOT (rule_id = ANY(:k)))"), {"k": keep or [0]})
        await c.execute(text("DELETE FROM infra_alert_rules WHERE NOT (id = ANY(:k))"), {"k": keep or [0]})
    audit(user, "infra_rules_saved", f"{len(keep)} alert rules")
    await _bump()
    return await rules(user)


class SettingsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    allow_terminal: Optional[bool] = None
    revalidation_grace_s: Optional[int] = Field(default=None, ge=0, le=300)
    audit_policy: Optional[Literal["strict", "durable", "best_effort"]] = None
    allow_process_control: Optional[bool] = None
    allow_service_control: Optional[bool] = None
    record_sessions: Optional[bool] = None
    history_hours: Optional[int] = Field(default=None, ge=1, le=168)


@router.get("/settings")
async def get_settings(user=Depends(require_admin)):
    st = await St().settings()
    from . import sim
    st["simulated"] = sim.enabled()
    try:
        import asyncssh  # noqa: F401
        st["ssh_available"] = True
    except ImportError:
        st["ssh_available"] = st["simulated"]
    eng = E.engine
    st["collector"] = {"leader": bool(eng and eng.leader), "servers": len(eng.collectors) if eng else 0, **(eng.stats if eng else {})}
    st["profiles"] = PROFILES
    return st


@router.put("/settings")
async def put_settings(body: SettingsIn, user=Depends(require_admin)):
    vals = {k: v for k, v in body.model_dump().items() if v is not None}
    st = await St().set_settings(vals)
    audit(user, "infra_settings", ", ".join(f"{k}={v}" for k, v in vals.items()), "warning" if any(vals.get(k) for k in ("allow_terminal", "allow_process_control", "allow_service_control", "record_sessions")) else "info")
    await _bump()
    await access_changed()
    return st


# ==================================================================================================================================
# terminal (SSH only, administrators, setting allow_terminal, every session audited)
@router.post("/servers/{sid}/terminal-ticket")
async def terminal_ticket(sid: int, user=Depends(require_admin)):
    await _allowed("allow_terminal", "The terminal")
    s = await _server(sid)
    if s["transport"] != "ssh":
        raise err(422, "ssh_only", "The terminal is only for servers reached over SSH")
    r = R()
    if r is None:
        raise err(503, "unavailable", "Terminal tickets need Redis")
    import secrets
    t = secrets.token_urlsafe(24)
    await r.set(f"infra:term:{t}", json.dumps({"user_id": user["user_id"], "username": user.get("username"), "sid": sid}), ex=30)
    return {"ticket": t}
