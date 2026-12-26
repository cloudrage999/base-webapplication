"""The collector: one loop per backend, but only the process holding the Redis lease collects (several backend processes never
poll the same server twice). Each cycle per server is ONE remote command over a kept-open connection.

Adaptive rate (the lowest cost that still feels live):
  - a server whose page is open:               every 2 s, with the process list
  - servers on the overview while it is open:  every min(interval, 5) s
  - nobody looking:                            every `interval` s (default 15), processes once a minute, for alerts
  - filesystems, ports, TCP states, temps:     every 30 s;  inventory (OS, CPU, users): at connect and every 6 h
  - failures back off exponentially (up to 5 min); a changed host key stops the server until an administrator approves.

Results live in Redis (shared by every backend process): the latest snapshot, a 1-hour ring at full rate and a ring of
1-minute averages (24 h by default). Prometheus gets one gauge per server and metric (low cardinality: no per-process labels).
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import secrets
import time
from typing import Any, Dict, List, Optional, Tuple

from prometheus_client import Gauge

from . import parse as P
from . import script as S
from .store import Store
from .transport import LocalTransport, SshTransport, Target, TransportError

logger = logging.getLogger(__name__)

LEASE_KEY, LEASE_MS = "infra:leader", 15000
REV_KEY = "infra:rev"
LIVE_S, OVERVIEW_S, PROCS_IDLE_S, SLOW_S, INV_S = 2.0, 5.0, 60.0, 30.0, 6 * 3600.0
RING_MAX = 1800                         # full-rate points (1 h at 2 s)
MAX_PARALLEL = int(os.getenv("INFRA_MAX_PARALLEL", "32"))

G_UP = Gauge("appbase_infra_up", "1 when the server answered the last collection", ["server"])
G_CPU = Gauge("appbase_infra_cpu_percent", "CPU busy percent", ["server"])
G_MEM = Gauge("appbase_infra_memory_percent", "Memory used percent (excluding cache)", ["server"])
G_DISK = Gauge("appbase_infra_disk_max_percent", "Fullest filesystem, percent used", ["server"])
G_LOAD = Gauge("appbase_infra_load1_per_core", "1-minute load average divided by the number of CPUs", ["server"])
G_NET = Gauge("appbase_infra_net_bytes_per_second", "Network traffic of the physical interfaces", ["server", "direction"])
G_CYCLE = Gauge("appbase_infra_cycle_seconds", "Time of the last collection round trip", ["server"])
G_COLL = Gauge("appbase_infra_collector_servers", "Servers the collector is polling (on the process holding the lease)")

# compact history point: field order shared with the frontend (api.HISTORY_FIELDS)
HISTORY_FIELDS = ("t", "cpu", "mem", "swap", "load1", "iowait", "rx", "tx", "dr", "dw", "disk", "procs")


def k_snap(sid): return f"infra:snap:{sid}"          # noqa: E704
def k_ring(sid): return f"infra:h:{sid}"             # noqa: E704
def k_min(sid): return f"infra:m:{sid}"              # noqa: E704
def k_procs(sid): return f"infra:procs:{sid}"        # noqa: E704
def k_watch(sid): return f"infra:watch:{sid}"        # noqa: E704


def target_of(server: Dict[str, Any], jump: Optional[Dict[str, Any]] = None) -> Target:
    from config import settings
    dec = lambda v: settings.decrypt_password(v) if v else ""  # noqa: E731
    return Target(host=server["host"], port=int(server["port"] or 22), addr=server.get("_addr") or "",
                  username=server["username"], password=dec(server.get("secret")),
                  private_key=dec(server.get("key_secret")), passphrase=dec(server.get("passphrase_secret")), profile=server.get("profile") or "modern",
                  host_key=server.get("host_key") or "", jump=target_of(jump) if jump else None)


def make_transport(server: Dict[str, Any], jump: Optional[Dict[str, Any]] = None):
    if server.get("transport") == "local":
        return LocalTransport()
    if not server.get("host_key") or (jump is not None and not jump.get("host_key")):
        # never talk to (or send a password to) a server whose identity an administrator has not approved
        raise TransportError("hostkey_new", "the server's host key has not been approved yet: test the connection and approve it", "hostkey")
    from . import sim
    if sim.enabled():
        return sim.SimTransport(target_of(server, jump))          # test kit: simulated server (REMOTE_SIM=1, never in production)
    return SshTransport(target_of(server, jump))


def collectable(server: Dict[str, Any]) -> bool:
    if not server.get("enabled") or server.get("monitor") is False or (server.get("os_family") or "linux") != "linux":
        return False                                       # Windows / other servers are only for remote sessions
    return server.get("transport") == "local" or bool(server.get("host_key"))


def signature(server: Dict[str, Any]) -> Tuple:
    """What forces a reconnect when it changes."""
    return tuple(server.get(k) for k in ("transport", "host", "port", "username", "secret", "key_secret", "passphrase_secret", "profile", "host_key", "jump_id"))


def _forget(name: str) -> None:
    """A server removed, paused or renamed: drop its Prometheus series (else Grafana shows its last value for ever)."""
    for g in (G_UP, G_CPU, G_MEM, G_DISK, G_LOAD, G_CYCLE):
        try:
            g.remove(name)
        except KeyError:
            pass
    for d in ("rx", "tx"):
        try:
            G_NET.remove(name, d)
        except KeyError:
            pass


def _round(v, n=2):
    return None if v is None else round(v, n)


class Collector:
    def __init__(self, server: Dict[str, Any], jump: Optional[Dict[str, Any]] = None):
        self.server = server
        self.sig = signature(server)
        self.transport = make_transport(server, jump)
        self.sampler = P.Sampler()
        self.inv: Dict[str, Any] = dict(server.get("inventory") or {})
        self.inv_t = 0.0
        self.slow_t = 0.0
        self.procs_t = 0.0
        self.slow: Dict[str, Any] = {}
        self.failures = 0
        self.next_at = 0.0
        self.running = False
        self.state = "connecting"
        self.error: Optional[Dict[str, str]] = None
        self.last_ok: Optional[float] = None
        self.minute: List[Dict[str, Any]] = []
        self.minute_start = 0.0
        self.top: List[Dict[str, Any]] = []

    async def close(self) -> None:
        try:
            await self.transport.close()
        except Exception:
            pass

    async def cycle(self, live: bool, want_procs: bool) -> Dict[str, Any]:
        now = time.monotonic()
        parts = ["fast"]
        need_inv = not self.inv.get("clk_tck") or now - self.inv_t > INV_S
        if need_inv:
            parts.append("inventory")
        do_procs = want_procs or now - self.procs_t >= PROCS_IDLE_S
        if do_procs:
            parts.append("procs")
        do_slow = need_inv or now - self.slow_t >= SLOW_S
        if do_slow:
            parts.append("slow")
            if (self.inv.get("init") == "systemd") or need_inv:
                parts.append("failed")
        t0 = time.monotonic()
        out = await self.transport.run(S.build(parts))
        rtt = time.monotonic() - t0
        sec = S.split(out)
        if "stat" not in sec or "mem" not in sec:
            raise TransportError("command", "the server answered, but /proc could not be read (not a Linux server, or a restricted shell)", "command")
        if need_inv:
            self.inv = P.inventory(sec)
            self.inv_t = now
        fast = self.sampler.fast(sec, self.inv, now)
        if do_slow:
            self.slow = {
                "filesystems": P.filesystems(sec.get("mounts", ""), sec.get("df", ""), sec.get("dfi", "")),
                "tcp": P.tcp_states(sec.get("tcp", "")), "listening": P.listening(sec.get("listen", "")), "snmp": P.snmp(sec.get("snmp", "")),
                "psi": P.psi(sec.get("psi", "")), "hw": P.temps(sec.get("temp", "")), "ifaces": P.iface_meta(sec.get("speed", ""), sec.get("addr", "")),
                "failed_services": int(sec["failed"].strip()) if sec.get("failed", "").strip().isdigit() else None,
            }
            mhz = [P._num(l.split(":", 1)[1]) for l in sec.get("mhz", "").splitlines() if ":" in l]
            mhz = [m for m in mhz if m]
            self.slow["mhz"] = round(sum(mhz) / len(mhz)) if mhz else None
            self.slow_t = now
        procs = None
        if do_procs:
            procs = self.sampler.processes(sec, self.inv, now)
            self.procs_t = now
            ranked = [p for p in procs if p.get("cpu") is not None]
            if ranked:                                                  # first sample has no CPU yet: keep the previous top list
                self.top = sorted(ranked, key=lambda p: (-(p["cpu"] or 0), -p["rss"]))[:5]
            self.slow["procs_total"] = len(procs)
            self.slow["zombies"] = sum(1 for p in procs if p["state"] == "Z")
        return {"fast": fast, "procs": procs, "rtt": rtt, "live": live}


def summarize(c: Collector, fast: Dict[str, Any]) -> Dict[str, Any]:
    """The few numbers the overview cards and alerts use."""
    cpu = (fast.get("cpu") or {})
    mem = fast.get("mem") or {}
    fss = [f for f in (c.slow.get("filesystems") or []) if not f.get("read_only")]   # a read-only image is full by design
    fullest = max(fss, key=lambda f: f["used_pct"], default=None)
    ino = max((f["inodes_used_pct"] for f in fss if f.get("inodes_used_pct") is not None), default=None)
    ncpu = c.inv.get("cpus") or 1
    load1 = (fast.get("load") or {}).get("load1")
    temps = [t["celsius"] for t in (c.slow.get("hw") or {}).get("temps", [])]
    return {
        "cpu": cpu.get("busy"), "iowait": cpu.get("iowait"), "steal": cpu.get("steal"), "mem": mem.get("used_pct"), "swap": mem.get("swap_pct"),
        "load1": load1, "load_per_core": round(load1 / ncpu, 2) if load1 is not None else None,
        "disk": fullest["used_pct"] if fullest else None, "disk_mount": fullest["mount"] if fullest else None, "inodes": ino,
        "rx": fast.get("net_rx_bps"), "tx": fast.get("net_tx_bps"), "dr": fast.get("disk_read_bps"), "dw": fast.get("disk_write_bps"),
        "procs": c.slow.get("procs_total"), "zombies": c.slow.get("zombies"), "failed_services": c.slow.get("failed_services"),
        "temp": max(temps) if temps else None, "uptime_s": fast.get("uptime_s"),
    }


class Engine:
    def __init__(self, store: Store, redis_fn, audit=None):
        self.store = store
        self.redis_fn = redis_fn
        self.audit = audit
        self.token = secrets.token_hex(8)
        self.leader = False
        self.collectors: Dict[int, Collector] = {}
        self.servers: Dict[int, Dict[str, Any]] = {}
        self.rev: Optional[str] = None
        self.loaded_at = 0.0
        self.sem = asyncio.Semaphore(MAX_PARALLEL)
        self.rules: List[Dict[str, Any]] = []
        self.pending: Dict[Tuple[int, int], float] = {}       # (rule, server) -> since (monotonic)
        self.clear_n: Dict[Tuple[int, int], int] = {}         # consecutive "fine" cycles of a firing alert (hysteresis)
        self.firing: Dict[Tuple[int, int], int] = {}          # (rule, server) -> alert id
        self.tasks: set = set()
        self.stats = {"cycles": 0, "errors": 0, "last_round_ms": 0.0}
        self.hours = 24

    # ---- leadership
    async def _lease(self) -> bool:
        r = self.redis_fn()
        if r is None:
            return True                                        # no Redis (tests, single process): this process collects
        try:
            if self.leader:
                ok = await r.eval("if redis.call('get', KEYS[1]) == ARGV[1] then return redis.call('pexpire', KEYS[1], ARGV[2]) else return 0 end",
                                  1, LEASE_KEY, self.token, LEASE_MS)
                return bool(ok)
            return bool(await r.set(LEASE_KEY, self.token, nx=True, px=LEASE_MS))
        except Exception:
            return False

    async def _release(self) -> None:
        """On shutdown, hand the lease over at once (instead of the next process waiting for it to expire)."""
        r = self.redis_fn()
        if r is not None and self.leader:
            try:
                await r.eval("if redis.call('get', KEYS[1]) == ARGV[1] then return redis.call('del', KEYS[1]) else return 0 end", 1, LEASE_KEY, self.token)
            except Exception:
                pass
        self.leader = False

    async def _reload(self, force: bool = False) -> None:
        r = self.redis_fn()
        rev = None
        try:
            rev = await r.get(REV_KEY) if r is not None else None
        except Exception:
            pass
        if not force and rev == self.rev and time.monotonic() - self.loaded_at < 30:
            return
        self.rev, self.loaded_at = rev, time.monotonic()
        rows = await self.store.servers()
        self.servers = {s["id"]: s for s in rows}
        self.rules = [x for x in await self.store.rules() if x["enabled"]]
        try:
            self.hours = max(1, min(168, int((await self.store.settings()).get("history_hours", 24))))
        except Exception:
            self.hours = 24
        for sid in list(self.collectors):
            s = self.servers.get(sid)
            if s is None or not collectable(s) or signature(s) != self.collectors[sid].sig:
                gone = self.collectors.pop(sid)
                await gone.close()
                if s is None or not collectable(s) or s["name"] != gone.server["name"]:
                    _forget(gone.server["name"])
        for sid, s in self.servers.items():
            if collectable(s) and sid not in self.collectors:
                try:
                    self.collectors[sid] = Collector(s, self.servers.get(s.get("jump_id")) if s.get("jump_id") else None)
                except TransportError:
                    continue                                              # jump host not approved yet
            elif sid in self.collectors:
                self.collectors[sid].server = s
        G_COLL.set(len(self.collectors))

    async def stop_all(self) -> None:
        for c in list(self.collectors.values()):
            await c.close()
        self.collectors.clear()
        for g in (G_UP, G_CPU, G_MEM, G_DISK, G_LOAD, G_NET, G_CYCLE):    # another process collects now: no stale series from here
            g.clear()
        G_COLL.set(0)

    async def loop(self) -> None:
        while True:
            try:
                is_leader = await self._lease()
                if is_leader != self.leader:
                    self.leader = is_leader
                    logger.info("Infrastructure collector %s", "started on this process" if is_leader else "standing by (another process collects)")
                    if not is_leader:
                        await self.stop_all()
                    else:
                        try:
                            rows = await self.store.all("SELECT id, rule_id, server_id FROM infra_alerts WHERE state = 'firing'")
                            self.firing = {(a["rule_id"], a["server_id"]): a["id"] for a in rows}
                        except Exception:
                            self.firing = {}
                if self.leader:
                    await self._reload()
                    await self._tick()
            except asyncio.CancelledError:
                await self.stop_all()
                await self._release()
                raise
            except Exception as e:  # never let the loop die
                logger.warning("infra collector loop: %s", e)
            await asyncio.sleep(1.0 if self.leader else 5.0)

    async def _watch(self) -> Tuple[set, bool]:
        r = self.redis_fn()
        if r is None or not self.collectors:
            return set(), False
        try:
            keys = [k_watch(sid) for sid in self.collectors] + ["infra:watch:all"]
            vals = await r.mget(keys)
        except Exception:
            return set(), False
        live = {sid for sid, v in zip(self.collectors, vals[:-1]) if v}
        return live, bool(vals[-1])

    async def _tick(self) -> None:
        now = time.monotonic()
        live, overview = await self._watch()
        for sid, c in self.collectors.items():
            if c.running or now < c.next_at:
                continue
            base = float(c.server.get("interval_s") or 15)
            period = LIVE_S if sid in live else (min(base, OVERVIEW_S) if overview else base)
            c.running = True
            c.next_at = now + period
            t = asyncio.create_task(self._run(sid, c, sid in live, period))
            self.tasks.add(t)
            t.add_done_callback(self.tasks.discard)

    async def _run(self, sid: int, c: Collector, live: bool, period: float) -> None:
        name = c.server["name"]
        try:
            async with self.sem:
                t0 = time.monotonic()
                res = await c.cycle(live, live)
            c.failures, c.state, c.error, c.last_ok = 0, "ok", None, time.time()
            if c.inv_t and c.inv_t != getattr(c, "inv_saved", None):           # OS / CPU facts survive a Redis restart
                c.inv_saved = c.inv_t
                inv = dict(c.inv)
                if len(inv.get("users") or {}) > 2000:
                    inv["users"] = {}
                try:
                    await self.store.exec("UPDATE infra_servers SET inventory = CAST(:v AS JSONB) WHERE id = :i", v=json.dumps(inv), i=sid)
                except Exception:
                    pass
            self.stats["cycles"] += 1
            self.stats["last_round_ms"] = round((time.monotonic() - t0) * 1000, 1)
            await self._publish(sid, c, res)
            G_UP.labels(name).set(1)
            G_CYCLE.labels(name).set(res["rtt"])
        except Exception as e:
            err = e if isinstance(e, TransportError) else TransportError("error", str(e)[:300], "collect")
            c.failures += 1
            self.stats["errors"] += 1
            c.state = "hostkey" if err.code == "hostkey_changed" else "error"
            c.error = {"code": err.code, "message": err.message, "stage": err.stage}
            # stop retrying a changed host key (an administrator must approve); otherwise back off: 2x per failure, max 5 min
            c.next_at = float("inf") if err.code == "hostkey_changed" else time.monotonic() + min(300.0, period * (2 ** min(c.failures, 8)))
            await c.close()
            c.sampler = P.Sampler()
            G_UP.labels(name).set(0)
            await self._publish_down(sid, c)
            if c.failures in (1, 5) or c.failures % 50 == 0:
                logger.info("infra: %s unreachable (%s: %s)", name, err.code, err.message)
        finally:
            c.running = False

    async def _publish(self, sid: int, c: Collector, res: Dict[str, Any]) -> None:
        fast = res["fast"]
        summ = summarize(c, fast)
        snap = {"id": sid, "state": "ok", "t": time.time(), "rtt_ms": round(res["rtt"] * 1000, 1), "live": res["live"], "summary": summ,
                "inventory": {k: v for k, v in c.inv.items() if k != "users"}, "fast": fast, "slow": c.slow, "top": c.top,
                "last_ok": c.last_ok, "error": None, "transport": c.server.get("transport")}
        if c.transport.kind == "ssh":
            try:
                snap["ssh"] = await c.transport.info()
            except Exception:
                pass
        point = [round(time.time(), 1)] + [_round(summ.get(f)) for f in HISTORY_FIELDS[1:]]
        name = c.server["name"]
        for g, k in ((G_CPU, "cpu"), (G_MEM, "mem"), (G_DISK, "disk"), (G_LOAD, "load_per_core")):
            if summ.get(k) is not None:
                g.labels(name).set(summ[k])
        if summ.get("rx") is not None:
            G_NET.labels(name, "rx").set(summ["rx"])
            G_NET.labels(name, "tx").set(summ["tx"] or 0)
        r = self.redis_fn()
        if r is not None:
            try:
                pipe = r.pipeline(transaction=False)
                pipe.set(k_snap(sid), json.dumps(snap, separators=(",", ":")), ex=900)
                if fast.get("cpu") is not None:                       # the very first sample has no rates yet
                    pipe.rpush(k_ring(sid), json.dumps(point, separators=(",", ":")))
                    pipe.ltrim(k_ring(sid), -RING_MAX, -1)
                if res["procs"] is not None:
                    pipe.set(k_procs(sid), json.dumps({"t": time.time(), "procs": res["procs"]}, separators=(",", ":")), ex=180)
                m = self._minute(c, point)
                if m is not None:
                    pipe.rpush(k_min(sid), json.dumps(m, separators=(",", ":")))
                    pipe.ltrim(k_min(sid), -max(60, self.hours * 60), -1)
                await pipe.execute()
            except Exception as e:
                logger.debug("infra publish: %s", e)
        await self._alerts(sid, c, summ, down=False)

    def _minute(self, c: Collector, point: List[Any]) -> Optional[List[Any]]:
        """Accumulate full-rate points; when a wall-clock minute ends, return their average (max for disk %)."""
        if point[1] is None:
            return None
        minute = int(point[0] // 60) * 60
        out = None
        if c.minute and minute != c.minute_start:
            cols = list(zip(*c.minute))
            out = [c.minute_start]
            for i, col in enumerate(cols[1:], start=1):
                vs = [v for v in col if v is not None]
                out.append(None if not vs else round(max(vs) if HISTORY_FIELDS[i] == "disk" else sum(vs) / len(vs), 2))
            c.minute = []
        c.minute_start = minute
        c.minute.append(point)
        return out

    async def _publish_down(self, sid: int, c: Collector) -> None:
        r = self.redis_fn()
        if r is not None:
            try:
                prev = await r.get(k_snap(sid))
                snap = json.loads(prev) if prev else {"id": sid, "summary": {}, "inventory": c.inv}
                snap.update(state=c.state, error=c.error, t=time.time(), last_ok=c.last_ok, failures=c.failures)
                await r.set(k_snap(sid), json.dumps(snap, separators=(",", ":")), ex=900)
            except Exception:
                pass
        await self._alerts(sid, c, {}, down=True)

    # ---- alerts
    def _value(self, metric: str, summ: Dict[str, Any], down: bool) -> Optional[float]:
        if metric == "down":
            return 1.0 if down else 0.0
        if down:
            return None                                           # no data: other rules keep their state
        return {"load": summ.get("load_per_core")}.get(metric, summ.get(metric))

    async def _alerts(self, sid: int, c: Collector, summ: Dict[str, Any], down: bool) -> None:
        now = time.monotonic()
        for rule in self.rules:
            if rule["server_id"] not in (None, sid):
                continue
            key = (rule["id"], sid)
            v = self._value(rule["metric"], summ, down)
            if v is None:
                continue
            th = float(rule["threshold"])
            bad = v > th if rule["op"] == ">" else v < th
            if bad:
                self.clear_n.pop(key, None)
                since = self.pending.setdefault(key, now)
                if key not in self.firing and now - since >= float(rule["for_s"]):
                    await self._fire(rule, sid, c, v)
            else:
                self.pending.pop(key, None)
                if key in self.firing:
                    n = self.clear_n.get(key, 0) + 1                  # two good cycles in a row before it resolves (no flapping)
                    self.clear_n[key] = n
                    if n >= 2:
                        aid = self.firing.pop(key)
                        self.clear_n.pop(key, None)
                        try:
                            await self.store.exec("UPDATE infra_alerts SET state = 'resolved', resolved_at = now() WHERE id = :i", i=aid)
                        except Exception:
                            pass

    async def _fire(self, rule: Dict[str, Any], sid: int, c: Collector, v: float) -> None:
        label = {"down": "unreachable", "cpu": "CPU", "mem": "memory", "disk": "disk", "inodes": "inodes", "swap": "swap", "load": "load per core",
                 "iowait": "I/O wait", "failed_services": "failed services", "temp": "temperature"}.get(rule["metric"], rule["metric"])
        unit = "%" if rule["metric"] in ("cpu", "mem", "disk", "inodes", "swap", "iowait") else ("°C" if rule["metric"] == "temp" else "")
        if rule["metric"] == "down":
            msg = f"{c.server['name']} is unreachable: {(c.error or {}).get('message', '')}"[:300]
        else:
            msg = f"{c.server['name']}: {label} {v:g}{unit} {rule['op']} {float(rule['threshold']):g}{unit}"
        try:
            existing = await self.store.one("SELECT id FROM infra_alerts WHERE server_id = :s AND rule_id = :r AND state = 'firing'", s=sid, r=rule["id"])
            if existing:
                self.firing[(rule["id"], sid)] = existing["id"]
                return
            row = await self.store.exec("INSERT INTO infra_alerts (rule_id, server_id, metric, severity, message, value) VALUES (:r,:s,:m,:sev,:msg,:v) RETURNING id",
                                        r=rule["id"], s=sid, m=rule["metric"], sev=rule["severity"], msg=msg, v=v)
            self.firing[(rule["id"], sid)] = row["id"]
        except Exception as e:
            logger.debug("infra alert: %s", e)


# ---- on-demand commands (process details, services, logs): the collector's open connection when this process has it,
# otherwise a pooled connection of this process, closed after 2 idle minutes.
_pool: Dict[int, Tuple[Any, Tuple, float]] = {}
engine: Optional[Engine] = None


async def run_once(server: Dict[str, Any], script: str, timeout: float = 30.0) -> str:
    sid = server["id"]
    if engine is not None and sid in engine.collectors and engine.collectors[sid].sig == signature(server):
        return await engine.collectors[sid].transport.run(script, timeout)
    now = time.monotonic()
    for k, (tr, _, used) in list(_pool.items()):
        if now - used > 120:
            _pool.pop(k, None)
            await tr.close()
    entry = _pool.get(sid)
    if entry is None or entry[1] != signature(server):
        if entry is not None:
            await entry[0].close()
        jump = await engine.store.server(server["jump_id"]) if engine is not None and server.get("jump_id") else None
        entry = (make_transport(server, jump), signature(server), now)
    _pool[sid] = (entry[0], entry[1], now)
    try:
        return await entry[0].run(script, timeout)
    except Exception:
        _pool.pop(sid, None)
        await entry[0].close()
        raise
