"""Parsers: raw /proc text -> numbers. Pure functions (no I/O), each tolerant of old kernels: a field that does not exist is
None, never a crash, and the UI shows it as "not available on this server" rather than 0.

Rates and percentages need two samples: `Sampler` keeps the previous counters of one server and turns the next sample into
rates. A counter that went DOWN (interface restart, reboot, 32-bit wrap) gives no rate for that cycle instead of a negative or
absurd one.
"""
from __future__ import annotations

import re
import time
from typing import Any, Dict, List, Optional, Tuple

PSEUDO_FS = {"tmpfs", "devtmpfs", "devfs", "proc", "sysfs", "cgroup", "cgroup2", "securityfs", "debugfs", "tracefs", "pstore", "bpf",
             "autofs", "mqueue", "hugetlbfs", "configfs", "fusectl", "binfmt_misc", "rpc_pipefs", "nsfs", "ramfs", "efivarfs",
             "selinuxfs", "devpts", "fuse.gvfsd-fuse", "fuse.portal", "nfsd", "usbfs", "rootfs", "shm", "none", "squashfs", "overlay"}
WHOLE_DISK = re.compile(r"^(sd[a-z]+|vd[a-z]+|xvd[a-z]+|hd[a-z]+|nvme\d+n\d+|mmcblk\d+|md\d+|dm-\d+|cciss!c\d+d\d+|rbd\d+)$")
TCP_STATES = {"01": "established", "02": "syn_sent", "03": "syn_recv", "04": "fin_wait1", "05": "fin_wait2", "06": "time_wait", "07": "close",
              "08": "close_wait", "09": "last_ack", "0A": "listen", "0B": "closing"}


def _num(s: str) -> Optional[float]:
    try:
        return float(s)
    except (TypeError, ValueError):
        return None


# ---- one-shot facts ---------------------------------------------------------------------------------------------------------------
def inventory(sec: Dict[str, str]) -> Dict[str, Any]:
    os_name, os_version = _os(sec.get("osrel", ""))
    cpu = sec.get("cpuinfo", "")
    models = [l.split(":", 1)[1].strip() for l in cpu.splitlines() if l.lower().startswith(("model name", "hardware")) and ":" in l]
    logical = sum(1 for l in cpu.splitlines() if l.startswith("processor"))
    phys = {l.split(":", 1)[1].strip() for l in cpu.splitlines() if l.startswith("physical id")}
    cores = {(p, c) for p, c in _pairs(cpu)}
    uname = sec.get("uname", "").split()
    virt = [l.strip() for l in sec.get("virt", "").splitlines() if l.strip()]
    tools = sec.get("tools", "").split()
    users = {}
    for l in sec.get("users", "").splitlines():
        n, _, u = l.partition(":")
        if u.isdigit():
            users[u] = n
    btime = _num(sec.get("boot", "").split()[-1]) if sec.get("boot", "").split() else None
    return {
        "hostname": sec.get("host", "").strip()[:255],
        "os": os_name, "os_version": os_version,
        "kernel": uname[1] if len(uname) > 1 else "", "arch": uname[2] if len(uname) > 2 else "",
        "cpu_model": models[0] if models else "", "cpus": logical or None,
        "sockets": len(phys) or (1 if logical else None), "cores": len(cores) or None,
        "clk_tck": int(_num(sec.get("clk", "100").strip()) or 100), "page_size": int(_num(sec.get("page", "4096").strip()) or 4096),
        "init": (sec.get("init", "").strip() or "sysv"), "tools": tools,
        "ssh_version": sec.get("ssh", "").strip()[:120],
        "virtualization": "container" if "container" in virt else (" ".join(v for v in virt if v != "container")[:120] or None),
        "timezone": sec.get("tz", "").strip(), "boot_time": btime,
        "logs": [l.strip() for l in sec.get("logs", "").splitlines() if l.strip().startswith("/")][:40],
        "users": users,
    }


def _pairs(cpu: str):
    pid = cid = None
    for l in cpu.splitlines():
        if l.startswith("physical id"):
            pid = l.split(":", 1)[1].strip()
        elif l.startswith("core id"):
            cid = l.split(":", 1)[1].strip()
            yield pid, cid


def _os(text: str) -> Tuple[str, str]:
    kv = {}
    for l in text.splitlines():
        if "=" in l:
            k, _, v = l.partition("=")
            kv[k.strip()] = v.strip().strip('"')
    if kv.get("NAME") or kv.get("PRETTY_NAME"):
        return kv.get("NAME") or kv.get("PRETTY_NAME", ""), kv.get("VERSION_ID") or kv.get("VERSION", "")
    first = text.strip().splitlines()[0] if text.strip() else ""
    m = re.match(r"(.*?)\s+release\s+([\d.]+)", first)            # "CentOS release 5.11 (Final)"
    if m:
        return m.group(1), m.group(2)
    if re.match(r"^[\d.]+$", first):                              # /etc/debian_version
        return "Debian", first
    return first.replace("\\n", "").replace("\\l", "").strip() or "Linux", ""


# ---- per cycle ---------------------------------------------------------------------------------------------------------------------
def cpu_counters(text: str) -> Tuple[Optional[List[int]], Dict[str, List[int]], Dict[str, int]]:
    total, cores, misc = None, {}, {}
    for l in text.splitlines():
        p = l.split()
        if not p:
            continue
        if p[0] == "cpu":
            total = [int(x) for x in p[1:11]]
        elif p[0].startswith("cpu") and p[0][3:].isdigit():
            cores[p[0][3:]] = [int(x) for x in p[1:11]]
        elif p[0] in ("ctxt", "intr", "processes", "procs_running", "procs_blocked") and len(p) > 1:
            misc[p[0]] = int(p[1])
    return total, cores, misc


def cpu_breakdown(a: List[int], b: List[int]) -> Optional[Dict[str, float]]:
    """Percent of time between two /proc/stat samples. guest is already counted in user, so only the first 8 fields add up."""
    d = [y - x for x, y in zip(a, b)] + [0] * 10
    tot = sum(d[:8])
    if tot <= 0 or any(v < 0 for v in d[:8]):
        return None
    p = lambda v: round(100.0 * v / tot, 2)  # noqa: E731
    out = {"user": p(d[0]), "nice": p(d[1]), "system": p(d[2]), "idle": p(d[3]), "iowait": p(d[4]), "irq": p(d[5]), "softirq": p(d[6]), "steal": p(d[7])}
    out["busy"] = round(100.0 - out["idle"] - out["iowait"], 2)
    return out


def meminfo(text: str) -> Dict[str, Optional[int]]:
    kv = {}
    for l in text.splitlines():
        k, _, v = l.partition(":")
        n = v.split()
        if n and n[0].isdigit():
            kv[k.strip()] = int(n[0]) * 1024
    total = kv.get("MemTotal")
    avail = kv.get("MemAvailable")
    estimated = False
    if avail is None and total is not None:                       # kernels before 3.14 (CentOS 5/6): the usual estimate
        avail = kv.get("MemFree", 0) + kv.get("Buffers", 0) + kv.get("Cached", 0) + kv.get("SReclaimable", 0) - kv.get("Shmem", 0)
        estimated = True
    out = {
        "total": total, "free": kv.get("MemFree"), "available": avail, "buffers": kv.get("Buffers"), "cached": kv.get("Cached"),
        "shared": kv.get("Shmem"), "active": kv.get("Active"), "inactive": kv.get("Inactive"),
        "swap_total": kv.get("SwapTotal"), "swap_free": kv.get("SwapFree"), "dirty": kv.get("Dirty"),
        "available_estimated": estimated,
    }
    out["used"] = (total - avail) if total is not None and avail is not None else None
    out["used_pct"] = round(100.0 * out["used"] / total, 2) if out["used"] is not None and total else None
    if out["swap_total"] is not None and out["swap_free"] is not None:
        out["swap_used"] = out["swap_total"] - out["swap_free"]
        out["swap_pct"] = round(100.0 * out["swap_used"] / out["swap_total"], 2) if out["swap_total"] else 0.0
    return out


def loadavg(text: str) -> Dict[str, Optional[float]]:
    p = text.split()
    run = p[3].split("/") if len(p) > 3 and "/" in p[3] else [None, None]
    return {"load1": _num(p[0]) if p else None, "load5": _num(p[1]) if len(p) > 1 else None, "load15": _num(p[2]) if len(p) > 2 else None,
            "running": _num(run[0]), "threads": _num(run[1])}


def net_counters(text: str) -> Dict[str, List[int]]:
    out = {}
    for l in text.splitlines()[2:]:
        if ":" not in l:
            continue
        name, _, rest = l.partition(":")
        v = rest.split()
        if len(v) >= 16:
            out[name.strip()] = [int(x) for x in v[:16]]
    return out


def disk_counters(text: str) -> Dict[str, List[int]]:
    out = {}
    for l in text.splitlines():
        p = l.split()
        if len(p) >= 14 and WHOLE_DISK.match(p[2]):
            out[p[2]] = [int(x) for x in p[3:14]]                 # reads merged sectors ms writes merged sectors ms inflight io_ms weighted
    return out


def filesystems(mounts: str, df: str, dfi: str) -> List[Dict[str, Any]]:
    types, dev = {}, {}
    for l in mounts.splitlines():
        p = l.split()
        if len(p) >= 4:
            types[p[1]] = p[2]
            dev[p[1]] = p[0]
            if "ro" in p[3].split(","):
                types[p[1] + "\x00ro"] = "1"
    inodes = {}
    for l in dfi.splitlines()[1:]:
        p = l.split()
        if len(p) >= 6 and p[1].isdigit():
            inodes[p[-1]] = (int(p[1]), int(p[2]) if p[2].isdigit() else 0)
    out, seen = [], set()
    for l in df.splitlines()[1:]:
        p = l.split()
        if len(p) < 6 or not p[1].isdigit():
            continue
        mnt = " ".join(p[5:])
        fstype = types.get(mnt, "")
        if fstype in PSEUDO_FS or mnt.startswith(("/proc", "/sys", "/dev/shm", "/run/user", "/snap/")) or (p[0], fstype) in seen:
            continue
        seen.add((p[0], fstype))
        total, used, free = int(p[1]) * 1024, int(p[2]) * 1024, int(p[3]) * 1024
        it, iu = inodes.get(mnt, (0, 0))
        out.append({"mount": mnt, "device": p[0], "fstype": fstype, "total": total, "used": used, "free": free,
                    "used_pct": round(100.0 * used / (used + free), 2) if used + free else 0.0,
                    "inodes": it or None, "inodes_used_pct": round(100.0 * iu / it, 2) if it else None,
                    "read_only": (mnt + "\x00ro") in types})
    return out


def tcp_states(text: str) -> Dict[str, int]:
    out: Dict[str, int] = {}
    for l in text.splitlines():
        p = l.split()
        if len(p) == 2 and p[0].isdigit():
            out[TCP_STATES.get(p[1].upper(), p[1])] = out.get(TCP_STATES.get(p[1].upper(), p[1]), 0) + int(p[0])
    return out


def listening(text: str) -> List[Dict[str, Any]]:
    ports = {}
    for l in text.split():
        udp = l.startswith("u")
        addr = l[1:] if udp else l
        if ":" not in addr:
            continue
        ip_hex, _, port_hex = addr.rpartition(":")
        try:
            port = int(port_hex, 16)
        except ValueError:
            continue
        scope = "all" if set(ip_hex) <= {"0"} else ("local" if ip_hex in ("0100007F", "00000000000000000000000001000000") else "address")
        key = ("udp" if udp else "tcp", port)
        if key not in ports or scope == "all":
            ports[key] = {"proto": key[0], "port": port, "scope": scope}
    return sorted(ports.values(), key=lambda x: (x["proto"], x["port"]))


def snmp(text: str) -> Dict[str, int]:
    rows = [l.split() for l in text.splitlines() if l.strip()]
    out = {}
    for i in range(0, len(rows) - 1, 2):
        h, v = rows[i], rows[i + 1]
        if h and v and h[0] == v[0]:
            for k, x in zip(h[1:], v[1:]):
                if x.lstrip("-").isdigit():
                    out[f"{h[0][:-1].lower()}_{k}"] = int(x)
    return out


def psi(text: str) -> Dict[str, float]:
    out = {}
    for l in text.splitlines():
        p = l.split()
        if len(p) >= 3:
            for kv in p[2:]:
                if kv.startswith("avg10="):
                    out[p[0]] = float(kv[6:])
    return out


def temps(text: str) -> Dict[str, Any]:
    t, fans = [], []
    for l in text.splitlines():
        name, _, v = l.rpartition(" ")
        n = _num(v)
        if n is None or not name:
            continue
        if name.startswith("fan:"):
            fans.append({"name": name[4:], "rpm": int(n)})
        else:
            c = n / 1000.0 if n > 200 else n
            if -40 < c < 150:
                t.append({"name": name.replace("hw:", ""), "celsius": round(c, 1)})
    return {"temps": t[:24], "fans": fans[:16]}


def iface_meta(speed: str, addr: str) -> Dict[str, Dict[str, Any]]:
    meta: Dict[str, Dict[str, Any]] = {}
    for l in speed.splitlines():
        p = l.split()
        if len(p) >= 2:
            sp = _num(p[1])
            meta.setdefault(p[0], {})["speed_mbps"] = int(sp) if sp and sp > 0 else None
            if len(p) > 2:
                meta[p[0]]["state"] = p[2]
    cur = None
    lines = addr.splitlines()
    if lines and lines[0].strip() == "#hostname":                   # neither ip nor ifconfig: addresses without interface names
        ips = " ".join(lines[1:]).split()
        if ips:
            meta.setdefault("*", {})["addresses"] = ips[:16]
        return meta
    for l in lines:
        m = re.match(r"\d+:\s+(\S+)\s+(inet6?)\s+(\S+)", l)          # ip -o addr
        if m:
            meta.setdefault(m.group(1), {}).setdefault("addresses", []).append(m.group(3))
            continue
        if l and not l[0].isspace():                                  # ifconfig: a block per interface
            cur = l.split()[0].rstrip(":")
        elif cur:
            m = re.search(r"\binet6?\s+(?:addr:\s*)?([0-9A-Fa-f:.]+(?:/\d+)?)", l)
            if m:
                meta.setdefault(cur, {}).setdefault("addresses", []).append(m.group(1))
    return meta


# ---- processes ---------------------------------------------------------------------------------------------------------------------
def proc_stats(text: str) -> Dict[int, Dict[str, Any]]:
    """/proc/<pid>/stat lines. The name is between the FIRST '(' and the LAST ')' (it may contain spaces and brackets)."""
    out = {}
    for l in text.splitlines():
        a, b = l.find("("), l.rfind(")")
        if a < 0 or b < a:
            continue
        try:
            pid = int(l[:a])
            f = l[b + 2:].split()
            out[pid] = {"pid": pid, "name": l[a + 1:b][:64], "state": f[0], "ppid": int(f[1]), "ticks": int(f[11]) + int(f[12]),
                        "priority": int(f[15]), "nice": int(f[16]), "threads": int(f[17]), "start": int(f[19]), "vsz": int(f[20]), "rss_pages": int(f[21])}
        except (ValueError, IndexError):
            continue
    return out


def proc_owners(text: str) -> Dict[int, str]:
    out = {}
    for l in text.splitlines():
        p = l.split()
        if len(p) == 2 and p[0].isdigit():
            out[int(p[0])] = p[1]
    return out


STATE = {"R": "running", "S": "sleeping", "D": "disk wait", "Z": "zombie", "T": "stopped", "t": "traced", "I": "idle", "X": "dead", "W": "paging", "K": "wakekill", "P": "parked"}


class Sampler:
    """Previous counters of ONE server; turns a new sample into rates and percentages."""

    def __init__(self) -> None:
        self.t: Optional[float] = None
        self.cpu: Optional[List[int]] = None
        self.cores: Dict[str, List[int]] = {}
        self.misc: Dict[str, int] = {}
        self.net: Dict[str, List[int]] = {}
        self.disk: Dict[str, List[int]] = {}
        self.vm: Dict[str, int] = {}
        self.snmp: Dict[str, int] = {}
        self.procs: Dict[Tuple[int, int], Tuple[float, int]] = {}    # (pid, start) -> (time, ticks): a reused pid is a new process
        self.procs_t: Optional[float] = None

    def fast(self, sec: Dict[str, str], inv: Dict[str, Any], now: Optional[float] = None) -> Dict[str, Any]:
        now = now if now is not None else time.monotonic()
        dt = (now - self.t) if self.t is not None else None
        total, cores, misc = cpu_counters(sec.get("stat", ""))
        snap: Dict[str, Any] = {"cpu": None, "cores": [], "mem": meminfo(sec.get("mem", "")), "load": loadavg(sec.get("load", ""))}
        up = sec.get("up", "").split()
        snap["uptime_s"] = _num(up[0]) if up else None
        if total and self.cpu:
            snap["cpu"] = cpu_breakdown(self.cpu, total)
            snap["cores"] = [round((cpu_breakdown(self.cores[k], v) or {}).get("busy", 0.0), 1) for k, v in sorted(cores.items(), key=lambda x: int(x[0])) if k in self.cores]
        if dt and dt > 0:
            snap["ctx_per_s"] = _rate(self.misc.get("ctxt"), misc.get("ctxt"), dt)
            snap["intr_per_s"] = _rate(self.misc.get("intr"), misc.get("intr"), dt)
            snap["forks_per_s"] = _rate(self.misc.get("processes"), misc.get("processes"), dt)
        snap["procs_running"], snap["procs_blocked"] = misc.get("procs_running"), misc.get("procs_blocked")
        # network
        net = net_counters(sec.get("net", ""))
        ifaces = []
        for name, v in net.items():
            p = self.net.get(name)
            r = {"name": name, "rx_bytes": v[0], "tx_bytes": v[8], "rx_errors": v[2], "tx_errors": v[10], "rx_drop": v[3], "tx_drop": v[11],
                 "rx_packets": v[1], "tx_packets": v[9]}
            if p and dt:
                r.update(rx_bps=_rate(p[0], v[0], dt), tx_bps=_rate(p[8], v[8], dt), rx_pps=_rate(p[1], v[1], dt), tx_pps=_rate(p[9], v[9], dt),
                         err_per_s=_rate(p[2] + p[10], v[2] + v[10], dt), drop_per_s=_rate(p[3] + p[11], v[3] + v[11], dt))
            ifaces.append(r)
        snap["net"] = ifaces
        real = [i for i in ifaces if i["name"] != "lo" and not i["name"].startswith(("veth", "docker", "br-", "virbr", "cni", "flannel", "cali"))]
        snap["net_rx_bps"] = _sum(i.get("rx_bps") for i in real)
        snap["net_tx_bps"] = _sum(i.get("tx_bps") for i in real)
        # disks
        disk = disk_counters(sec.get("disk", ""))
        disks = []
        for name, v in disk.items():
            p = self.disk.get(name)
            r = {"name": name}
            if p and dt:
                rd, wr = _rate(p[2], v[2], dt), _rate(p[6], v[6], dt)
                ops_r, ops_w = _rate(p[0], v[0], dt), _rate(p[4], v[4], dt)
                d_ios = (v[0] - p[0]) + (v[4] - p[4])
                d_ms = (v[3] - p[3]) + (v[7] - p[7])
                r.update(read_bps=rd * 512 if rd is not None else None, write_bps=wr * 512 if wr is not None else None, read_iops=ops_r, write_iops=ops_w,
                         util_pct=min(100.0, round(max(0, v[9] - p[9]) / (dt * 10.0), 1)) if v[9] >= p[9] else None,
                         await_ms=round(d_ms / d_ios, 2) if d_ios > 0 and d_ms >= 0 else 0.0, inflight=v[8])
            disks.append(r)
        snap["disks"] = disks
        snap["disk_read_bps"] = _sum(d.get("read_bps") for d in disks if not d["name"].startswith("dm-"))
        snap["disk_write_bps"] = _sum(d.get("write_bps") for d in disks if not d["name"].startswith("dm-"))
        vm = {}
        for l in sec.get("vm", "").splitlines():
            k, _, v = l.partition(" ")
            if v.strip().isdigit():
                vm[k] = int(v)
        if dt and self.vm:
            pg = inv.get("page_size") or 4096
            si, so = _rate(self.vm.get("pswpin"), vm.get("pswpin"), dt), _rate(self.vm.get("pswpout"), vm.get("pswpout"), dt)
            snap["swap_in_bps"] = si * pg if si is not None else None
            snap["swap_out_bps"] = so * pg if so is not None else None
        self.t, self.cpu, self.cores, self.misc, self.net, self.disk, self.vm = now, total, cores, misc, net, disk, vm
        return snap

    def processes(self, sec: Dict[str, str], inv: Dict[str, Any], now: Optional[float] = None) -> List[Dict[str, Any]]:
        """Live CPU from the difference of each process's CPU ticks between two samples. Percent of ONE core, like top (a process
        using two cores fully shows 200%); cpu_norm divides by the number of cores (share of the whole machine)."""
        now = now if now is not None else time.monotonic()
        clk, page = inv.get("clk_tck") or 100, inv.get("page_size") or 4096
        ncpu = inv.get("cpus") or 1
        users = inv.get("users") or {}
        owners = proc_owners(sec.get("powner", ""))
        stats = proc_stats(sec.get("pstat", ""))
        boot = inv.get("boot_time")
        dt = (now - self.procs_t) if self.procs_t is not None else None
        out, nxt = [], {}
        for pid, p in stats.items():
            key = (pid, p["start"])
            prev = self.procs.get(key)
            cpu = None
            if prev is not None and dt and dt > 0 and p["ticks"] >= prev[1]:
                cpu = round(100.0 * (p["ticks"] - prev[1]) / clk / dt, 1)
            nxt[key] = (now, p["ticks"])
            uid = owners.get(pid)
            out.append({"pid": pid, "ppid": p["ppid"], "name": p["name"], "user": users.get(uid, uid) if uid is not None else None,
                        "state": p["state"], "cpu": cpu, "cpu_norm": round(cpu / ncpu, 2) if cpu is not None else None,
                        "rss": p["rss_pages"] * page, "vsz": p["vsz"], "threads": p["threads"], "nice": p["nice"], "priority": p["priority"],
                        "started": round(boot + p["start"] / clk) if boot else None, "cpu_time_s": round(p["ticks"] / clk, 1)})
        self.procs, self.procs_t = nxt, now
        return out


def _rate(a: Optional[float], b: Optional[float], dt: float) -> Optional[float]:
    if a is None or b is None or b < a or dt <= 0:
        return None
    return round((b - a) / dt, 2)


def _sum(vals) -> Optional[float]:
    vs = [v for v in vals if v is not None]
    return round(sum(vs), 2) if vs else None


# ---- services ----------------------------------------------------------------------------------------------------------------------
def services_systemd(units: str, files: str) -> List[Dict[str, Any]]:
    enabled = {}
    for l in files.splitlines():
        p = l.split()
        if len(p) >= 2 and p[0].endswith(".service"):
            enabled[p[0]] = p[1]
    out = []
    for l in units.splitlines():
        p = l.split(None, 4)
        if len(p) >= 4 and p[0].endswith(".service"):
            out.append({"name": p[0][:-8], "load": p[1], "active": p[2], "sub": p[3], "description": p[4] if len(p) > 4 else "",
                        "enabled": enabled.get(p[0], ""), "failed": p[2] == "failed"})
    return out


def services_sysv(status: str, chk: str) -> List[Dict[str, Any]]:
    boot = {}
    for l in chk.splitlines():
        p = l.split()
        if p and any(":on" in x for x in p[1:]):
            boot[p[0]] = "enabled"
        elif p:
            boot.setdefault(p[0], "disabled")
    out = []
    for l in status.splitlines():
        p = l.split()
        if len(p) == 2 and p[1].isdigit():
            rc = int(p[1])                                        # LSB: 0 running, 3 stopped, 1/2 dead with a pid / lock file
            out.append({"name": p[0], "active": "active" if rc == 0 else ("inactive" if rc == 3 else "failed" if rc in (1, 2) else "unknown"),
                        "sub": {0: "running", 3: "stopped", 1: "dead (pid file)", 2: "dead (lock file)"}.get(rc, f"status {rc}"),
                        "description": "", "enabled": boot.get(p[0], ""), "failed": rc in (1, 2), "load": "sysv"})
    return out
