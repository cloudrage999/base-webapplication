"""Remote Access: SSH terminals, file transfer (SFTP) and Windows / VNC desktops (through guacd) to the servers an
administrator registered, for the users an administrator granted them to.

Why this cannot be used to get around a firewall:
- A user never types a host: sessions only go to servers an administrator registered, with the credentials stored
  for them (the user never sees them), and only the protocols granted to that user on that server.
- Optional network limits: a global list of allowed networks (Infrastructure settings) and a list per user. The
  server's name is resolved at connect time and EVERY address must fall inside them, so a DNS change cannot point an
  approved name somewhere else.
- No tunnels: the SSH client never opens port forwarding, agent forwarding or X11; the desktop tunnel accepts only
  input instructions from the browser (keys, mouse, size, clipboard, file uploads); the connection parameters are set
  by the backend, never by the browser.
- Every session is audited (who, which server, which protocol, how long); grants can expire.
"""
from __future__ import annotations

import asyncio
import ipaddress
import json
import os
import posixpath
import secrets
import socket
import stat as statmod
import time
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, WebSocket
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from auth import get_current_user
from deps import require_admin

from . import api as A
from . import engine as E
from .transport import TransportError

router = APIRouter(prefix="/api/remote", tags=["remote access"])
admin_router = APIRouter(prefix="/api/infra/access", tags=["remote access admin"])
ws_router = APIRouter()

GUACD = os.getenv("GUACD_ADDR", "guacd:4822")
TICKET_TTL = 30
MAX_UPLOAD = int(os.getenv("REMOTE_MAX_UPLOAD_MB", "2048")) * 1024 * 1024
PROTOCOLS = ("ssh", "rdp", "vnc")


# ==================================================================================================================================
# access decisions
# The ONE place that says what a person may do on a server. Every path asks it: the ticket, the WebSocket connection, the
# desktop gateway's parameters, what the browser may send to the gateway, and every file endpoint.
#
#   protocols      "ssh" terminal, "rdp" / "vnc" desktop
#   files          the server's files over SFTP (browse, download, upload, rename, delete, copy between servers); SSH only
#   desktop_files  files dropped onto a desktop, into the session drive (RDP)
#   clipboard      copy and paste between the browser and a desktop
#
# Never offered, to anybody: downloading from a desktop, printing, audio input, SSH port forwarding, tunnels, agent and X11
# forwarding. The gateway is told so explicitly (guac_params) and the SSH client never asks for them.
NEVER = ("desktop download", "printing", "audio input", "port forwarding", "tunnels", "agent forwarding", "X11 forwarding")


def _caps(protocols: List[str], files: bool, desktop_files: bool, clipboard: bool, offered: List[str], expires_at=None) -> Optional[Dict[str, Any]]:
    protos = [p for p in protocols if p in offered]
    desk = any(p in ("rdp", "vnc") for p in protos)
    caps = {"protocols": protos, "files": bool(files) and "ssh" in offered, "desktop_files": bool(desktop_files) and "rdp" in protos,
            "clipboard": bool(clipboard) and desk, "expires_at": expires_at}
    return caps if protos or caps["files"] else None


async def _grant(user: Dict[str, Any], server: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """What this user may do on this server (see the table above), or None. Administrators may do everything the server
    offers."""
    offered = [p for p in (server.get("protocols") or ["ssh"]) if p in PROTOCOLS and (p != "ssh" or server.get("transport") == "ssh")]
    if user.get("role") == "admin":       # nothing to open (e.g. the local "This server", monitoring only): not listed
        return _caps(offered, True, True, True, offered) if offered else None
    g = await A.St().one("SELECT * FROM infra_grants WHERE user_id = :u AND server_id = :s AND (expires_at IS NULL OR expires_at > now())",
                         u=user["user_id"], s=server["id"])
    if not g:
        return None
    return _caps(g.get("protocols") or [], g.get("files"), g.get("desktop_files"), g.get("clipboard"), offered, g.get("expires_at"))


def _nets(values) -> List[ipaddress._BaseNetwork]:
    out = []
    for v in values or []:
        try:
            out.append(ipaddress.ip_network(str(v).strip(), strict=False))
        except ValueError:
            continue
    return out


async def _resolve(host: str, port: int) -> List[Any]:
    """Every address the name resolves to (an IP literal resolves to itself)."""
    try:
        infos = await asyncio.wait_for(asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM), 5)
    except Exception:
        raise A.err(502, "dns", f"{host} cannot be resolved")
    addrs = {ipaddress.ip_address(i[4][0].split("%")[0]) for i in infos}
    if not addrs:
        raise A.err(502, "dns", f"{host} cannot be resolved")
    return sorted(addrs, key=lambda x: (x.version, int(x)))      # IPv4 first, then IPv6; stable


async def _network_check(user: Dict[str, Any], server: Dict[str, Any], port: int, global_only: bool = False) -> str:
    """Resolves the server name ONCE and returns the address every connection of this session must use.

    Every address the name resolves to must be inside the allowed networks (global, and the user's own list), so a name
    with one allowed and one forbidden answer is refused as a whole. Callers connect to the returned address, never to the
    name again: a DNS answer that changes between this check and the connection (DNS rebinding) cannot redirect it."""
    settings = await A.St().settings()
    glob = _nets(settings.get("allowed_networks"))
    mine: List[Any] = []
    if user.get("role") != "admin" and not global_only:
        pol = await A.St().one("SELECT networks FROM infra_user_policy WHERE user_id = :u", u=user["user_id"])
        mine = _nets((pol or {}).get("networks"))
    addrs = await _resolve(server["host"], port)
    for a in addrs:
        if glob and not any(a in n for n in glob):
            raise A.err(403, "network_blocked", f"{server['name']} ({a}) is outside the networks remote sessions may reach")
        if mine and not any(a in n for n in mine):
            raise A.err(403, "network_blocked", f"{server['name']} ({a}) is outside the networks allowed for your account")
    return str(addrs[0])


async def _require(user: Dict[str, Any], sid: int, protocol: str) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    settings = await A.St().settings()
    if not settings.get("allow_terminal"):
        raise A.err(403, "disabled", "Remote sessions are turned off. An administrator can turn them on in Monitoring > Infrastructure > Settings.")
    server = await A.St().server(sid)
    if not server or not server.get("enabled"):
        raise A.err(404, "not_found", "Server not found")
    g = await _grant(user, server)
    if not g or (protocol == "files" and not g["files"]) or (protocol != "files" and protocol not in g["protocols"]):
        raise A.err(403, "not_granted", "You do not have this kind of access to this server")
    port = {"ssh": server["port"], "files": server["port"], "rdp": server.get("rdp_port") or 3389, "vnc": server.get("vnc_port") or 5900}[protocol]
    server = dict(server)
    if server.get("transport") != "local" or protocol in ("rdp", "vnc"):
        server["_addr"] = await _network_check(user, server, int(port))
    if server.get("jump_id") and protocol in ("ssh", "files"):
        # the gateway connects to the jump host itself: it must be inside the global networks too, and is pinned the same way
        jump = await A.St().server(server["jump_id"])
        if not jump or not jump.get("enabled", True):
            raise A.err(409, "jump_unavailable", "The jump host of this server is missing or disabled")
        server["_jump"] = dict(jump, _addr=await _network_check(user, jump, int(jump.get("port") or 22), global_only=True))
    return server, g


def _public(server: Dict[str, Any], g: Dict[str, Any], snap: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    inv = (snap or {}).get("inventory") or server.get("inventory") or {}
    return {"id": server["id"], "name": server["name"], "host": server["host"], "os_family": server.get("os_family") or "linux",
            "os": inv.get("os"), "os_version": inv.get("os_version"), "tags": server.get("tags") or [], "protocols": g["protocols"], "files": g["files"], "desktop_files": g.get("desktop_files", False), "clipboard": g.get("clipboard", False),
            "expires_at": g.get("expires_at"), "state": (snap or {}).get("state"), "summary": (snap or {}).get("summary") or {},
            "needs_host_key": "ssh" in (server.get("protocols") or []) and server.get("transport") == "ssh" and not server.get("host_key")}


_gw: Dict[str, Any] = {"t": 0.0, "ok": False}


async def gateway_ok() -> bool:
    """Is guacd answering? (cached 10 s; only desktops need it)"""
    if time.monotonic() - _gw["t"] < 10:
        return _gw["ok"]
    host, _, port = GUACD.rpartition(":")
    try:
        _, w = await asyncio.wait_for(asyncio.open_connection(host or "guacd", int(port or 4822)), 1.5)
        w.close()
        ok = True
    except Exception:
        ok = False
    _gw.update(t=time.monotonic(), ok=ok)
    return ok


# ==================================================================================================================================
# user API
@router.get("/servers")
async def my_servers(user=Depends(get_current_user)):
    settings = await A.St().settings()
    out = []
    servers = [s for s in await A.St().servers() if s["enabled"]]
    snaps = await A._snaps([s["id"] for s in servers])
    for s in servers:
        g = await _grant(user, s)
        if g:
            out.append(_public(s, g, snaps.get(s["id"])))
    desktops = any(p in ("rdp", "vnc") for x in out for p in x["protocols"])
    return {"servers": out, "enabled": bool(settings.get("allow_terminal")), "is_admin": user.get("role") == "admin",
            "gateway": (await gateway_ok()) if desktops else None, "max_upload_mb": MAX_UPLOAD // (1024 * 1024)}


class TicketIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    protocol: str = Field(pattern="^(ssh|rdp|vnc)$")
    width: int = Field(default=1280, ge=320, le=7680)
    height: int = Field(default=720, ge=240, le=4320)
    dpi: int = Field(default=96, ge=48, le=384)


@router.post("/servers/{sid}/ticket")
async def ticket(sid: int, body: TicketIn, user=Depends(get_current_user)):
    server, _ = await _require(user, sid, body.protocol)
    if body.protocol == "ssh" and not server.get("host_key"):
        raise A.err(409, "hostkey_new", "This server's SSH host key has not been approved yet")
    r = A.R()
    if r is None:
        raise A.err(503, "unavailable", "Remote sessions need Redis")
    t = secrets.token_urlsafe(24)
    await r.set(f"remote:ticket:{t}", json.dumps({"user_id": user["user_id"], "username": user.get("username"), "role": user.get("role"), "sid": sid,
                                                   **body.model_dump()}), ex=TICKET_TTL)
    return {"ticket": t}


async def _redeem(ticket: str, sid: int) -> Optional[Dict[str, Any]]:
    r = A.R()
    if r is None or not ticket or len(ticket) > 100:
        return None
    raw = await r.execute_command("GETDEL", f"remote:ticket:{ticket}")
    info = json.loads(raw) if raw else None
    return info if info and info.get("sid") == sid else None


# ---- SSH terminal -------------------------------------------------------------------------------------------------------------
async def ssh_session(ws: WebSocket, server: Dict[str, Any], user: Dict[str, Any], cols: int, rows: int) -> None:
    try:
        tr = E.make_transport(server, server.get("_jump"))
    except TransportError as e:
        await ws.send_text(json.dumps({"type": "error", "message": e.message}))
        return
    try:
        try:
            proc = await tr.open_shell(cols, rows)
        except TransportError as e:
            await ws.send_text(json.dumps({"type": "error", "message": e.message}))
            return

        async def pump_out():
            while True:
                data = await proc.stdout.read(65536)
                if not data:
                    break
                await ws.send_bytes(data)
            await ws.send_text(json.dumps({"type": "exit"}))

        out_task = asyncio.create_task(pump_out())
        try:
            while not out_task.done():
                msg = await ws.receive()
                if msg.get("type") == "websocket.disconnect":
                    break
                if msg.get("bytes") is not None:
                    proc.stdin.write(msg["bytes"][:65536])
                elif msg.get("text"):
                    try:
                        m = json.loads(msg["text"])
                    except ValueError:
                        continue
                    if m.get("type") == "resize":
                        proc.change_terminal_size(max(20, min(int(m.get("cols", 120)), 400)), max(5, min(int(m.get("rows", 32)), 200)))
        finally:
            out_task.cancel()
            try:
                proc.close()
            except Exception:
                pass
    except Exception as e:
        try:
            await ws.send_text(json.dumps({"type": "error", "message": str(e)[:300]}))
        except Exception:
            pass
    finally:
        await tr.close()


# ---- desktops through guacd -----------------------------------------------------------------------------------------------------
def enc(*args: Any) -> bytes:
    """One Guacamole instruction: LENGTH.VALUE,...; (length in Unicode code points)."""
    return (",".join(f"{len(str(a))}.{a}" for a in args) + ";").encode("utf-8")


class GuacParser:
    """Incremental parser of the Guacamole protocol (text, length-prefixed elements)."""

    def __init__(self, limit: int = 1 << 20):
        self.buf = ""
        self.limit = limit

    def feed(self, text: str) -> List[List[str]]:
        self.buf += text
        if len(self.buf) > self.limit:
            raise ValueError("instruction too long")
        out: List[List[str]] = []
        while True:
            pos, elems = 0, []
            done = False
            while True:
                dot = self.buf.find(".", pos)
                if dot < 0:
                    break
                ln = self.buf[pos:dot]
                if not ln.isdigit() or len(ln) > 8:
                    raise ValueError("bad element length")
                n = int(ln)
                end = dot + 1 + n
                if end >= len(self.buf):
                    break
                elems.append(self.buf[dot + 1:end])
                term = self.buf[end]
                pos = end + 1
                if term == ";":
                    done = True
                    break
                if term != ",":
                    raise ValueError("bad separator")
            if not done:
                return out
            out.append(elems)
            self.buf = self.buf[pos:]


# what the browser may send to guacd: input and streams it opened itself; never select / connect / args
CLIENT_OK = {"key", "mouse", "size", "sync", "clipboard", "blob", "end", "ack", "nop", "disconnect", "file", "touch"}


def allowed_from_browser(ins: List[str], info: Dict[str, Any], streams: set) -> bool:
    """Is this instruction from the browser forwarded to the gateway? Unknown instructions never are. A "file" (a file
    dropped on the desktop) needs desktop_files, a "clipboard" needs clipboard; the data of a stream ("blob", "end") is only
    forwarded for a stream that was itself allowed, so data cannot be smuggled in on a stream that was never opened."""
    if not ins or ins[0] not in CLIENT_OK:
        return False
    op = ins[0]
    if op in ("file", "clipboard"):
        if len(ins) < 3 or not info.get("desktop_files" if op == "file" else "clipboard"):
            return False
        streams.add(ins[1])
        return True
    if op in ("blob", "end"):
        if len(ins) < 2 or ins[1] not in streams:
            return False
        if op == "end":
            streams.discard(ins[1])
        return True
    return True


def guac_params(server: Dict[str, Any], protocol: str, info: Dict[str, Any], record: bool) -> Dict[str, str]:
    from config import settings as cfg
    password = cfg.decrypt_password(server["secret"]) if server.get("secret") else ""
    # pinned to the address the network check vetted - except RDP with certificate checking on, which needs the name to match
    pin = server.get("_addr") if (protocol == "vnc" or server.get("rdp_ignore_cert", True)) else None
    common = {"hostname": pin or server["host"], "width": str(info["width"]), "height": str(info["height"]), "dpi": str(info["dpi"])}
    if protocol == "rdp":
        user = server.get("username") or ""
        drive = f"/var/lib/guacd/drive/user-{int(info['user_id'])}"
        p = {**common, "port": str(server.get("rdp_port") or 3389), "username": user, "password": password, "domain": server.get("rdp_domain") or "",
             "security": server.get("rdp_security") or "any", "ignore-cert": "true" if server.get("rdp_ignore_cert", True) else "false",
             "resize-method": "display-update", "enable-wallpaper": "false", "enable-font-smoothing": "true", "enable-full-window-drag": "false",
             "enable-desktop-composition": "false", "enable-menu-animations": "false", "disable-audio": "true",
             "disable-download": "true", "enable-printing": "false", "enable-audio-input": "false",
             "normalize-clipboard": "windows", "color-depth": "24"}
        if info.get("desktop_files"):                  # the session drive only for people allowed to put files on the desktop
            p.update({"enable-drive": "true", "drive-name": "App Base", "drive-path": drive, "create-drive-path": "true"})
        else:
            p["enable-drive"] = "false"
    else:
        p = {**common, "port": str(server.get("vnc_port") or 5900), "password": password, "color-depth": "24", "cursor": "local",
             "enable-sftp": "false", "enable-audio": "false"}
    if not info.get("clipboard"):                       # the gateway stops both directions; the browser's side is filtered too
        p.update({"disable-copy": "true", "disable-paste": "true"})
    if record:
        p.update({"recording-path": "/var/lib/guacd/recordings", "recording-name": f"{server['id']}-{protocol}-{int(time.time())}-u{info['user_id']}",
                  "create-recording-path": "true"})
    return p


async def guac_session(ws: WebSocket, server: Dict[str, Any], user: Dict[str, Any], info: Dict[str, Any]) -> None:
    protocol = info["protocol"]
    host, _, port = GUACD.rpartition(":")
    try:
        reader, writer = await asyncio.wait_for(asyncio.open_connection(host or "guacd", int(port or 4822)), 5)
    except Exception:
        await ws.send_text(enc("error", "The remote desktop gateway (guacd) is not reachable. An administrator must start it (docker compose service guacd).", "519").decode())
        return
    record = bool((await A.St().settings()).get("record_sessions"))
    params = guac_params(server, protocol, info, record)
    gp = GuacParser()
    try:
        writer.write(enc("select", protocol))
        await writer.drain()
        args: Optional[List[str]] = None
        while args is None:
            chunk = await asyncio.wait_for(reader.read(65536), 10)
            if not chunk:
                raise ConnectionError("guacd closed the connection")
            for ins in gp.feed(chunk.decode("utf-8", "replace")):
                if ins and ins[0] == "args":
                    args = ins[1:]
        writer.write(enc("size", info["width"], info["height"], info["dpi"]))
        writer.write(enc("audio"))
        writer.write(enc("video"))
        writer.write(enc("image", "image/png", "image/jpeg", "image/webp"))
        writer.write(enc("timezone", os.getenv("TZ", "UTC")))
        values = [(a if a.startswith("VERSION_") else params.get(a, "")) for a in args]
        writer.write(enc("connect", *values))
        await writer.drain()
        rest = gp.buf
        if rest:
            await ws.send_text(rest)

        async def down():
            dec = __import__("codecs").getincrementaldecoder("utf-8")("replace")
            while True:
                data = await reader.read(65536)
                if not data:
                    break
                await ws.send_text(dec.decode(data))

        down_task = asyncio.create_task(down())
        cp = GuacParser()
        streams: set = set()                              # streams the browser opened AND was allowed to open
        try:
            while not down_task.done():
                msg = await ws.receive()
                if msg.get("type") == "websocket.disconnect":
                    break
                text = msg.get("text")
                if text is None:
                    continue
                for ins in cp.feed(text):
                    if not allowed_from_browser(ins, info, streams):
                        continue                                   # silently dropped: the browser cannot reconfigure the session
                    writer.write(enc(*ins))
                await writer.drain()
        finally:
            down_task.cancel()
    except Exception as e:
        try:
            await ws.send_text(enc("error", f"Desktop session failed: {str(e)[:200]}", "512").decode())
        except Exception:
            pass
    finally:
        try:
            writer.close()
        except Exception:
            pass


# ---- live sessions: registry (Redis, so every backend worker sees them), re-check while open, end by an administrator ------------
LIVE_KEY = "remote:live"
RECHECK_S = 15            # full re-check of the access (grant, end date, switch, networks)
KILL_POLL_S = 2           # how quickly an administrator's End takes effect (one Redis read)


ALLOWED, DENIED, UNKNOWN = "allowed", "denied", "unknown"


async def _still_allowed(user: Dict[str, Any], sid: int, protocol: str, sess: str, full: bool = True,
                         seen: Optional[Dict[str, Any]] = None) -> Tuple[str, Optional[str]]:
    """The state of an open session's access, with the reason:
        (ALLOWED, None)       it may go on
        (DENIED, reason)      it must end now (grant removed or expired, switch off, network no longer allowed, ended by an
                              administrator); the reason is shown to the person
        (UNKNOWN, detail)     the check could not be made (database, DNS or Redis did not answer). This is NOT taken as
                              permission: the caller ends the session once the grace period has passed."""
    seen = seen if seen is not None else {}
    r = A.R()
    unknown: Optional[str] = None
    try:
        if r is not None:
            kill, gen = await r.mget(f"remote:kill:{sess}", "remote:access_gen")
            if kill:
                return DENIED, "Ended by an administrator"
            if gen != seen.get("gen"):                   # an administrator changed access somewhere: check now
                seen["gen"] = gen
                full = True
    except Exception as e:  # noqa: BLE001 - an End by an administrator cannot be seen while Redis is away
        unknown, full = f"the session registry (Redis) did not answer: {type(e).__name__}", True
    if not full:
        return (UNKNOWN, unknown) if unknown else (ALLOWED, None)
    try:
        server, _ = await _require(user, sid, protocol)
    except HTTPException as e:
        d = e.detail
        code = (e.headers or {}).get("X-Error-Code")
        msg = (d.get("message") if isinstance(d, dict) else str(d)) or "Access removed"
        if code == "dns" or e.status_code >= 500:
            return UNKNOWN, msg                          # the name did not resolve: not proof that access is gone, nor that it stays
        return DENIED, msg
    except Exception as e:  # noqa: BLE001 - database or network trouble
        return UNKNOWN, f"the access check failed: {type(e).__name__}"
    if seen.get("addr") and server.get("_addr") and server["_addr"] != seen["addr"] and not seen.get("addr_noted"):
        seen["addr_noted"] = True                         # the connection stays on the address that was checked when it opened
        A.audit(user, "remote_session_dns_changed", f"{server.get('name')}: the name now resolves to {server['_addr']}; "
                f"the open session stays on {seen['addr']}", "warning", category="session", session_id=sess)
    return (UNKNOWN, unknown) if unknown else (ALLOWED, None)


async def _end_message(ws: WebSocket, protocol: str, text: str) -> None:
    try:
        if protocol == "ssh":
            await ws.send_text(json.dumps({"type": "error", "message": text}))
        else:
            await ws.send_text(enc("error", text, "769").decode())
    except Exception:
        pass


async def _guarded(ws: WebSocket, user: Dict[str, Any], server: Dict[str, Any], protocol: str, run) -> None:
    """Runs a session, registers it as live, and ends it when its access goes away (grant removed or expired, remote sessions
    turned off, network limits, server disabled), when an administrator ends it, or when its access can no longer be checked
    for longer than the grace period (revalidation_grace_s). Writes the session's opening and closing to the audit log; the
    opening first, under audit_policy, so a session that cannot be recorded does not start."""
    import audit_log
    sess = secrets.token_hex(8)
    r = A.R()
    st = await A.St().settings()
    grace = max(0, int(st.get("revalidation_grace_s", 30) or 0))
    policy = st.get("audit_policy") or "durable"
    what = f"{'ssh terminal' if protocol == 'ssh' else protocol + ' desktop'} to {server.get('name')}"
    where = await audit_log.write_audit(user["user_id"], user.get("username"), "remote_session_open", what, None, "warning",
                                        category="session", target=server.get("name"), outcome="success", session_id=sess)
    if (policy == "strict" and where != "db") or (policy == "durable" and where == "lost"):
        await _end_message(ws, protocol, "Session refused: it could not be recorded in the audit log (the database is not "
                           "answering). Try again in a moment; an administrator can see the audit health in Monitoring.")
        A.audit(user, "remote_session_refused_unaudited", f"{what}: audit write went to {where}, policy {policy}", "critical",
                category="session", target=server.get("name"), outcome="denied", session_id=sess)
        return
    meta = {"id": sess, "user_id": user["user_id"], "username": user.get("username"), "server_id": server["id"],
            "server": server.get("name"), "protocol": protocol, "started": time.time()}

    async def beat():
        if r is not None:
            try:
                await r.hset(LIVE_KEY, sess, json.dumps(dict(meta, seen=time.time())))
            except Exception:
                pass
    await beat()
    started = time.monotonic()
    task = asyncio.create_task(run())
    reason: Optional[str] = None
    last_full = time.monotonic()
    seen: Dict[str, Any] = {"addr": server.get("_addr")}
    unknown_since: Optional[float] = None
    try:
        if r is not None:
            seen["gen"] = await r.get("remote:access_gen")
    except Exception:
        pass
    try:
        while True:
            done, _ = await asyncio.wait({task}, timeout=min(KILL_POLL_S, RECHECK_S))
            if done:
                break
            full = unknown_since is not None or time.monotonic() - last_full >= RECHECK_S
            state, why = await _still_allowed(user, server["id"], protocol, sess, full, seen)
            if state == DENIED:
                reason = why
                break
            if state == UNKNOWN:
                now = time.monotonic()
                if unknown_since is None:
                    unknown_since = now
                    A.audit(user, "remote_session_check_failed", f"{what}: {why}; grace {grace} s", "warning",
                            category="session", target=server.get("name"), outcome="failed", session_id=sess)
                if now - unknown_since >= grace:
                    reason = (f"its access could not be checked for {int(now - unknown_since)} s ({why}), so it was closed for "
                              "safety. Open it again when the service is back")
                    A.audit(user, "remote_session_ended_unverified", f"{what}: {why}", "critical",
                            category="session", target=server.get("name"), outcome="denied", session_id=sess)
                    break
                continue
            if unknown_since is not None:
                A.audit(user, "remote_session_check_recovered", f"{what}: access checked again after "
                        f"{int(time.monotonic() - unknown_since)} s", "info", category="session", session_id=sess)
                unknown_since = None
            if full:
                last_full = time.monotonic()
                await beat()
    finally:
        if reason:
            await _end_message(ws, protocol, f"Session ended: {reason}")
            task.cancel()
            try:
                await task
            except BaseException:
                pass
            A.audit(user, "remote_session_ended", f"{what}: {reason}", "warning", category="session",
                    target=server.get("name"), outcome="denied", session_id=sess)
        elif not task.done():
            task.cancel()
        A.audit(user, "remote_session_close", f"{what} after {int(time.monotonic() - started)} s", category="session",
                target=server.get("name"), outcome="ended" if reason else "success", session_id=sess)
        if r is not None:
            try:
                await r.hdel(LIVE_KEY, sess)
                await r.delete(f"remote:kill:{sess}")
            except Exception:
                pass


@ws_router.websocket("/ws/remote/{sid}")
async def remote_ws(ws: WebSocket, sid: int, ticket: str = Query("")):
    info = await _redeem(ticket, sid)
    if not info or A._store is None:
        await ws.close(code=1008)
        return
    user = {"user_id": info["user_id"], "username": info.get("username"), "role": info.get("role")}
    try:
        server, g = await _require(user, sid, info["protocol"])        # checked again: a grant may have been removed meanwhile
    except HTTPException:
        await ws.close(code=1008)
        return
    await ws.accept()
    try:
        if info["protocol"] == "ssh":
            cols, rows = max(20, info["width"] // 9), max(5, info["height"] // 18)
            await _guarded(ws, user, server, "ssh", lambda: ssh_session(ws, server, user, cols, rows))
        else:
            info.update(desktop_files=bool(g.get("desktop_files")), clipboard=bool(g.get("clipboard")))
            await _guarded(ws, user, server, info["protocol"], lambda: guac_session(ws, server, user, info))
    finally:
        try:
            await ws.close()
        except Exception:
            pass


# legacy route of the Monitoring > Infrastructure terminal (tickets from /api/infra/servers/{id}/terminal-ticket)
@ws_router.websocket("/ws/infra/{sid}")
async def infra_terminal_ws(ws: WebSocket, sid: int, ticket: str = Query("")):
    r = A.R()
    raw = await r.execute_command("GETDEL", f"infra:term:{ticket}") if r is not None and ticket and len(ticket) < 100 else None
    info = json.loads(raw) if raw else None
    if not info or info.get("sid") != sid or A._store is None:
        await ws.close(code=1008)
        return
    user = {"user_id": info["user_id"], "username": info.get("username"), "role": "admin"}
    try:
        server, _ = await _require(user, sid, "ssh")
    except HTTPException:
        await ws.close(code=1008)
        return
    await ws.accept()
    try:
        await _guarded(ws, user, server, "ssh", lambda: ssh_session(ws, server, user, 120, 32))
    finally:
        try:
            await ws.close()
        except Exception:
            pass


# ---- files (SFTP) ---------------------------------------------------------------------------------------------------------------
# one kept-open connection per (server, vetted address, vetted jump address): a request whose check vetted another address
# (DNS changed, or another person's network limits) never reuses a connection to an address it did not vet
_sftp_pool: Dict[Tuple[int, str, str], Tuple[Any, Any, float]] = {}


def _pool_key(server: Dict[str, Any]) -> Tuple[int, str, str]:
    return (server["id"], server.get("_addr") or "", (server.get("_jump") or {}).get("_addr") or "")


async def _sftp(server: Dict[str, Any]):
    """An SFTP client on a kept-open connection (one per server, closed after 2 idle minutes)."""
    now = time.monotonic()
    for k, (tr, cl, used) in list(_sftp_pool.items()):
        if now - used > 120:
            _sftp_pool.pop(k, None)
            try:
                cl.exit()
            except Exception:
                pass
            await tr.close()
    key = _pool_key(server)
    ent = _sftp_pool.get(key)
    if ent is not None:
        _sftp_pool[key] = (ent[0], ent[1], now)
        return ent[1]
    tr = E.make_transport(server, server.get("_jump"))
    await tr.connect()
    cl = await tr.conn.start_sftp_client()
    _sftp_pool[key] = (tr, cl, now)
    return cl


def _drop_sftp(sid: int) -> None:
    for k in [k for k in _sftp_pool if k[0] == sid]:
        ent = _sftp_pool.pop(k, None)
        try:
            ent and ent[1].exit()
        except Exception:
            pass


def _norm(path: str) -> str:
    if not path or "\x00" in path or len(path) > 4096:
        raise A.err(422, "bad_path", "Invalid path")
    p = posixpath.normpath(path if path.startswith("/") else "/" + path)
    return "/" if p == "//" else p


def _sftp_err(e: Exception) -> HTTPException:
    msg = str(e) or type(e).__name__
    if isinstance(e, TransportError):
        return A.err(502, e.code, e.message)
    if "No such file" in msg or "not found" in msg.lower():
        return A.err(404, "not_found", "No such file or folder")
    if "ermission" in msg:
        return A.err(403, "permission", "The server refused: permission denied for this user")
    return A.err(502, "sftp", msg[:300])


@router.get("/servers/{sid}/files")
async def list_files(sid: int, path: str = "~", user=Depends(get_current_user)):
    server, _ = await _require(user, sid, "files")
    try:
        cl = await _sftp(server)
        p = await cl.realpath(".") if path in ("~", "") else _norm(path)
        entries = []
        for n in await cl.readdir(p):
            if n.filename in (".", ".."):
                continue
            a = n.attrs
            mode = a.permissions or 0
            entries.append({"name": n.filename, "dir": statmod.S_ISDIR(mode), "link": statmod.S_ISLNK(mode), "size": a.size, "mtime": a.mtime,
                            "mode": statmod.filemode(mode) if mode else ""})
            if len(entries) >= 5000:
                break
        entries.sort(key=lambda x: (not x["dir"], x["name"].lower()))
        return {"path": p, "entries": entries, "truncated": len(entries) >= 5000}
    except HTTPException:
        raise
    except Exception as e:
        _drop_sftp(sid)
        raise _sftp_err(e)


@router.get("/servers/{sid}/files/download")
async def download(sid: int, path: str, user=Depends(get_current_user)):
    server, _ = await _require(user, sid, "files")
    p = _norm(path)
    try:
        cl = await _sftp(server)
        st = await cl.stat(p)
        if statmod.S_ISDIR(st.permissions or 0):
            raise A.err(422, "is_dir", "Folders cannot be downloaded; choose a file")
        f = await cl.open(p, "rb")
    except HTTPException:
        raise
    except Exception as e:
        raise _sftp_err(e)
    A.audit(user, "remote_file_download", f"{server['name']}:{p} ({st.size or 0} bytes)")

    async def body():
        try:
            while True:
                chunk = await f.read(256 * 1024)
                if not chunk:
                    break
                yield chunk
        finally:
            await f.close()
    from workspace.store import disposition  # same safe Content-Disposition as the other downloads
    return StreamingResponse(body(), media_type="application/octet-stream",
                             headers={"Content-Disposition": disposition("attachment", posixpath.basename(p) or "file"),
                                      **({"Content-Length": str(st.size)} if st.size is not None else {}), "Cache-Control": "no-store"})


@router.post("/servers/{sid}/files/upload")
async def upload(sid: int, path: str = Form(...), file: UploadFile = File(...), overwrite: bool = Form(False), user=Depends(get_current_user)):
    server, _ = await _require(user, sid, "files")
    name = posixpath.basename((file.filename or "").replace("\\", "/"))
    if not name or name in (".", "..") or "\x00" in name:
        raise A.err(422, "bad_name", "Invalid file name")
    dest = posixpath.join(_norm(path), name)
    total = 0
    try:
        cl = await _sftp(server)
        if not overwrite and await cl.exists(dest):
            raise A.err(409, "exists", f"{name} already exists in this folder")
        async with cl.open(dest + ".part", "wb") as f:
            while True:
                chunk = await file.read(256 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > MAX_UPLOAD:
                    raise A.err(413, "too_large", f"Files are limited to {MAX_UPLOAD // (1024 * 1024)} MB")
                await f.write(chunk)
        if overwrite and await cl.exists(dest):
            await cl.remove(dest)
        await cl.rename(dest + ".part", dest)
    except HTTPException:
        try:
            await (await _sftp(server)).remove(dest + ".part")
        except Exception:
            pass
        raise
    except Exception as e:
        raise _sftp_err(e)
    A.audit(user, "remote_file_upload", f"{server['name']}:{dest} ({total} bytes)", "warning")
    return {"ok": True, "path": dest, "size": total}


class FileOp(BaseModel):
    model_config = ConfigDict(extra="forbid")
    op: str = Field(pattern="^(mkdir|rename|delete)$")
    path: str = Field(max_length=4096)
    to: Optional[str] = Field(default=None, max_length=4096)


@router.post("/servers/{sid}/files/op")
async def file_op(sid: int, body: FileOp, user=Depends(get_current_user)):
    server, _ = await _require(user, sid, "files")
    p = _norm(body.path)
    if p == "/":
        raise A.err(422, "bad_path", "Not on the root folder")
    try:
        cl = await _sftp(server)
        if body.op == "mkdir":
            await cl.mkdir(p)
        elif body.op == "rename":
            await cl.rename(p, _norm(body.to or ""))
        else:
            st = await cl.lstat(p)
            if statmod.S_ISDIR(st.permissions or 0):
                await cl.rmdir(p)                                  # only empty folders: no recursive delete from a browser
            else:
                await cl.remove(p)
    except HTTPException:
        raise
    except Exception as e:
        msg = str(e)
        if body.op == "delete" and ("not empty" in msg.lower() or "Failure" in msg):
            raise A.err(409, "not_empty", "Only empty folders can be deleted here")
        raise _sftp_err(e)
    A.audit(user, f"remote_file_{body.op}", f"{server['name']}:{p}" + (f" -> {body.to}" if body.to else ""), "warning")
    return {"ok": True}


# ---- server to server (drag a file from one server's Files onto another's) and drag out to the desktop --------------------------
class TransferIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    src: int
    path: str = Field(max_length=4096)
    dst: int
    dir: str = Field(max_length=4096)
    overwrite: bool = False
    move: bool = False                      # same server only: move instead of copy


@router.post("/transfer")
async def transfer(body: TransferIn, user=Depends(get_current_user)):
    """Copies one file from a server to another (or to another folder of the same one), streamed through the gateway: the
    browser never holds the bytes. Both servers need the Files grant for this person."""
    src, _ = await _require(user, body.src, "files")
    dst, _ = await _require(user, body.dst, "files") if body.dst != body.src else (src, None)
    p = _norm(body.path)
    name = posixpath.basename(p)
    dest = posixpath.join(_norm(body.dir), name)
    if body.src == body.dst and dest == p:
        raise A.err(422, "same", "The file is already in that folder")
    if body.move and body.src != body.dst:
        raise A.err(422, "move", "Moving between servers is not offered: copy, then delete the original if you need to")
    total, t0 = 0, time.monotonic()
    try:
        a = await _sftp(src)
        st = await a.stat(p)
        if statmod.S_ISDIR(st.permissions or 0):
            raise A.err(422, "is_dir", "Folders cannot be copied here; copy the files inside")
        if (st.size or 0) > MAX_UPLOAD:
            raise A.err(413, "too_large", f"Files are limited to {MAX_UPLOAD // (1024 * 1024)} MB")
        b = await _sftp(dst) if body.dst != body.src else a
        if await b.exists(dest):
            if not body.overwrite:
                raise A.err(409, "exists", f"{name} already exists in {body.dir}")
        if body.move:
            if await b.exists(dest):
                await b.remove(dest)
            await a.rename(p, dest)
            total = st.size or 0
        else:
            f = await a.open(p, "rb")
            try:
                async with b.open(dest + ".part", "wb") as g:
                    while True:
                        chunk = await f.read(256 * 1024)
                        if not chunk:
                            break
                        total += len(chunk)
                        await g.write(chunk)
            finally:
                await f.close()
            if await b.exists(dest):
                await b.remove(dest)
            await b.rename(dest + ".part", dest)
    except HTTPException:
        raise
    except Exception as e:
        try:
            if not body.move:
                await (await _sftp(dst)).remove(dest + ".part")
        except Exception:
            pass
        raise _sftp_err(e)
    secs = max(0.001, time.monotonic() - t0)
    A.audit(user, "remote_file_moved" if body.move else "remote_file_transfer",
            f"{src['name']}:{p} -> {dst['name']}:{dest} ({total} bytes, {total / secs / 1048576:.1f} MB/s)", "warning")
    return {"ok": True, "path": dest, "size": total, "seconds": round(secs, 3)}


@router.post("/servers/{sid}/files/link")
async def download_link(sid: int, path: str = Query(..., max_length=4096), user=Depends(get_current_user)):
    """A one-time download URL (60 s): lets the browser drag a file out to the desktop, where no Authorization header is sent."""
    await _require(user, sid, "files")
    r = A.R()
    if r is None:
        raise A.err(503, "unavailable", "Links need Redis")
    tok = secrets.token_urlsafe(24)
    await r.set(f"remote:dl:{tok}", json.dumps({"sid": sid, "path": _norm(path), "user_id": user["user_id"], "username": user.get("username"),
                                                "role": user.get("role")}), ex=60)
    return {"url": f"/api/remote/dl/{tok}", "expires_in": 60}


@router.get("/dl/{tok}")
async def download_by_link(tok: str):
    r = A.R()
    raw = await r.execute_command("GETDEL", f"remote:dl:{tok}") if r is not None and 10 < len(tok) < 64 else None
    if not raw:
        raise A.err(404, "expired", "This download link was used already or has expired")
    info = json.loads(raw)
    user = {"user_id": info["user_id"], "username": info.get("username"), "role": info.get("role")}
    return await download(info["sid"], info["path"], user=user)        # the grant is checked again inside


# ==================================================================================================================================
# administration: who may reach which server
class GrantIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    user_id: int
    server_id: int
    protocols: List[str] = Field(default_factory=list, max_length=3)
    files: bool = False                                       # SFTP (SSH servers)
    desktop_files: bool = False                               # files dropped onto an RDP desktop (session drive)
    clipboard: bool = False                                   # copy and paste with a desktop
    expires_at: Optional[float] = None                        # unix seconds; None = no end


class PolicyIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    user_id: int
    networks: List[str] = Field(default_factory=list, max_length=64)


def _check_nets(values: List[str]) -> List[str]:
    out = []
    for v in values:
        v = v.strip()
        if not v:
            continue
        try:
            out.append(str(ipaddress.ip_network(v, strict=False)))
        except ValueError:
            raise A.err(422, "bad_network", f"Not a network: {v[:40]} (use 10.0.0.0/8, 192.168.1.10 or 2001:db8::/32)")
    return out


@admin_router.get("")
async def access_overview(user=Depends(require_admin)):
    users = await A.St().all("SELECT id, username, role FROM users WHERE COALESCE(is_active, TRUE) ORDER BY lower(username)")
    grants = await A.St().all("SELECT user_id, server_id, protocols, files, desktop_files, clipboard, expires_at FROM infra_grants")
    pols = await A.St().all("SELECT user_id, networks FROM infra_user_policy")
    servers = [{"id": s["id"], "name": s["name"], "host": s["host"], "protocols": s.get("protocols") or ["ssh"], "os_family": s.get("os_family") or "linux",
                "transport": s["transport"]} for s in await A.St().servers() if s["transport"] == "ssh" or s.get("os_family") != "linux"]
    settings = await A.St().settings()
    return {"users": users, "servers": servers, "grants": grants, "policies": {p["user_id"]: p["networks"] for p in pols},
            "allowed_networks": settings.get("allowed_networks") or [], "enabled": bool(settings.get("allow_terminal")),
            "record_sessions": bool(settings.get("record_sessions"))}


@admin_router.get("/sessions")
async def live_sessions(user=Depends(require_admin)):
    """Sessions open right now, on every backend worker (entries not refreshed for 2 minutes are dropped as stale)."""
    r = A.R()
    if r is None:
        return {"sessions": [], "recheck_s": RECHECK_S}
    out, now = [], time.time()
    for k, v in (await r.hgetall(LIVE_KEY) or {}).items():
        try:
            m = json.loads(v)
        except ValueError:
            continue
        if now - float(m.get("seen", 0)) > 2 * 60:
            await r.hdel(LIVE_KEY, k)
            continue
        out.append(m)
    out.sort(key=lambda m: m.get("started", 0))
    return {"sessions": out, "recheck_s": RECHECK_S}


@admin_router.post("/sessions/{sess}/end")
async def end_session(sess: str, user=Depends(require_admin)):
    r = A.R()
    if r is None or len(sess) > 32:
        raise A.err(404, "not_found", "Session not found")
    raw = await r.hget(LIVE_KEY, sess)
    if not raw:
        raise A.err(404, "not_found", "That session has already ended")
    m = json.loads(raw)
    await r.set(f"remote:kill:{sess}", "1", ex=5 * 60)
    A.audit(user, "remote_session_end_requested", f"{m.get('protocol')} of {m.get('username')} to {m.get('server')}", "warning")
    return {"ok": True, "within_s": KILL_POLL_S}


@admin_router.put("/grant")
async def put_grant(body: GrantIn, user=Depends(require_admin)):
    protos = [p for p in dict.fromkeys(body.protocols) if p in PROTOCOLS]
    if not protos and not body.files:
        await A.St().exec("DELETE FROM infra_grants WHERE user_id = :u AND server_id = :s", u=body.user_id, s=body.server_id)
        A.audit(user, "remote_access_revoked", f"user {body.user_id}, server {body.server_id}", "warning", category="access",
                target=f"server {body.server_id}", outcome="success")
        await A.access_changed()
        return {"ok": True, "removed": True}
    desktop_files = body.desktop_files and "rdp" in protos      # stored only where it can apply
    clipboard = body.clipboard and any(p in ("rdp", "vnc") for p in protos)
    await A.St().exec(
        "INSERT INTO infra_grants (user_id, server_id, protocols, files, desktop_files, clipboard, expires_at, created_by) "
        "VALUES (:u, :s, CAST(:p AS JSONB), :f, :df, :cb, "
        "CASE WHEN CAST(:e AS DOUBLE PRECISION) IS NULL THEN NULL ELSE to_timestamp(CAST(:e AS DOUBLE PRECISION)) END, :by) "
        "ON CONFLICT (user_id, server_id) DO UPDATE SET protocols = EXCLUDED.protocols, files = EXCLUDED.files, "
        "desktop_files = EXCLUDED.desktop_files, clipboard = EXCLUDED.clipboard, expires_at = EXCLUDED.expires_at",
        u=body.user_id, s=body.server_id, p=json.dumps(protos), f=body.files, df=desktop_files, cb=clipboard, e=body.expires_at, by=user["user_id"])
    extra = [x for x, on in (("files", body.files), ("files into the desktop", desktop_files), ("clipboard", clipboard)) if on]
    A.audit(user, "remote_access_granted", f"user {body.user_id}, server {body.server_id}: {', '.join(protos + extra)}"
            + (f", until {time.strftime('%Y-%m-%d %H:%M', time.gmtime(body.expires_at))} UTC" if body.expires_at else ""), "warning",
            category="access", target=f"server {body.server_id}", outcome="success")
    await A.access_changed()
    return {"ok": True}


@admin_router.put("/policy")
async def put_policy(body: PolicyIn, user=Depends(require_admin)):
    nets = _check_nets(body.networks)
    await A.St().exec("INSERT INTO infra_user_policy (user_id, networks) VALUES (:u, CAST(:n AS JSONB)) ON CONFLICT (user_id) DO UPDATE SET networks = EXCLUDED.networks",
                      u=body.user_id, n=json.dumps(nets))
    A.audit(user, "remote_access_networks", f"user {body.user_id}: {', '.join(nets) or 'no limit'}", "warning")
    await A.access_changed()
    return {"ok": True, "networks": nets}


class GlobalIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    allowed_networks: List[str] = Field(default_factory=list, max_length=128)


@admin_router.put("/networks")
async def put_networks(body: GlobalIn, user=Depends(require_admin)):
    nets = _check_nets(body.allowed_networks)
    await A.St().set_settings({"allowed_networks": nets})
    A.audit(user, "remote_access_networks", f"all users: {', '.join(nets) or 'no limit'}", "warning")
    await A.access_changed()
    return {"ok": True, "allowed_networks": nets}
