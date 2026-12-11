"""Timeline: what happened second by second during a capture or a run, so it can be replayed and compared.

A Timeline is a *tap* (on_sent / on_response, same shape as lab.LabAccumulator's taps).  It keeps its own order-id ->
wire-time map, so it only ever counts what belongs to its capture/run, and measures latency exactly like Hub Lab did:
``recv_ns - wire_ns`` with both stamps taken once per socket write / socket read.

Per second it keeps: orders sent, responses received (by group accepted/rejected/executed/other and by message type),
latency p50/p99/max/mean, and a server sample (event-loop lag, CPU, RSS).  Per-second latency samples are a bounded
reservoir that is reduced to percentiles as soon as the second is over, so memory does not grow with duration.
"""
from __future__ import annotations

import os
import random
import resource
import time
from typing import Callable, Dict, List, Optional

import lab as _lab

WIRE_CAP = int(os.getenv("TL_WIRE_CAP", "600000"))        # orders whose latency is tracked per timeline
RESERVOIR = 2000                                         # latency samples kept per second
MAX_SECONDS = int(os.getenv("TL_MAX_SECONDS", str(6 * 3600)))
FORMAT = 1


def _pct(sorted_us: List[int], q: float) -> float:
    return round(sorted_us[min(len(sorted_us) - 1, int(len(sorted_us) * q))] / 1000.0, 3)


class Timeline:
    def __init__(self, server_sampler: Optional[Callable[[], dict]] = None):
        self.t0_ns = time.perf_counter_ns()
        self.t0_wall = time.time()
        self.wire: Dict[str, int] = {}               # order id -> wire ns (insertion = send order)
        self.sent = 0
        self.received = 0
        self.answered: set = set()
        self.hist = _lab.Hist()
        self.sec: Dict[int, dict] = {}
        self.types: Dict[str, int] = {}
        self.groups = [0, 0, 0, 0]
        self.untracked = 0
        self.server_sampler = server_sampler
        self._cpu_prev = (time.process_time(), time.monotonic())
        self.finished = False
        self.last_recv_at = time.monotonic()
        self.markers: List[dict] = []                # what the operator/replay did: file loaded, send started/ended, notes

    # -- helpers --------------------------------------------------------------------------------
    def _b(self, ns: int) -> dict:
        i = max(0, (ns - self.t0_ns) // 1_000_000_000)
        b = self.sec.get(i)
        if b is None:
            b = self.sec[i] = {"sent": 0, "recv": 0, "g": [0, 0, 0, 0], "types": {}, "lat": [], "n": 0, "sum": 0, "max": 0}
        return b

    def mark(self, kind: str, label: str = "", **data) -> dict:
        """Event on the timeline (kind: file | send | send_end | note). t_ms is relative to the timeline start."""
        m = {"t_ms": (time.perf_counter_ns() - self.t0_ns) // 1_000_000, "kind": kind, "label": str(label)[:200], **data}
        if len(self.markers) < 5000:
            self.markers.append(m)
        return m

    def now_ns(self) -> int:
        return time.perf_counter_ns()

    # -- tap interface --------------------------------------------------------------------------
    def on_sent(self, order_ids, wire_ns: int) -> None:
        if self.finished:
            return
        n = len(order_ids)
        self.sent += n
        self._b(wire_ns)["sent"] += n
        room = WIRE_CAP - len(self.wire)
        if room >= n:
            self.wire.update(dict.fromkeys(order_ids, wire_ns))
        else:
            if room > 0:
                self.wire.update(dict.fromkeys(order_ids[:room], wire_ns))
            self.untracked += n - max(room, 0)

    def on_response(self, oid, mtype: str, data: str, recv_ns: int) -> None:
        if self.finished:
            return
        w0 = self.wire.get(oid)
        if w0 is None:
            return
        self.received += 1
        self.last_recv_at = time.monotonic()
        lat = max(0, recv_ns - w0)
        g = _lab._grp(mtype)
        self.groups[g] += 1
        self.types[mtype] = self.types.get(mtype, 0) + 1
        self.answered.add(oid)
        self.hist.add(lat)
        b = self._b(recv_ns)
        b["recv"] += 1
        b["g"][g] += 1
        b["types"][mtype] = b["types"].get(mtype, 0) + 1
        us = lat // 1000
        b["n"] += 1
        b["sum"] += us
        if us > b["max"]:
            b["max"] = us
        r = b["lat"]
        if len(r) < RESERVOIR:
            r.append(us)
        else:
            j = random.randrange(b["n"])
            if j < RESERVOIR:
                r[j] = us

    # -- server samples --------------------------------------------------------------------------
    def sample_server(self) -> None:
        """Called about once per second by the owner of the timeline."""
        if self.finished or not self.server_sampler:
            return
        i = (time.perf_counter_ns() - self.t0_ns) // 1_000_000_000
        if i > MAX_SECONDS:
            return
        cpu, mono = time.process_time(), time.monotonic()
        dt = max(1e-3, mono - self._cpu_prev[1])
        cpu_pct = round(100.0 * (cpu - self._cpu_prev[0]) / dt, 1)
        self._cpu_prev = (cpu, mono)
        try:
            s = dict(self.server_sampler() or {})
        except Exception:
            s = {}
        s["cpu_pct"] = cpu_pct
        s["rss_mb"] = round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0, 1)
        b = self.sec.setdefault(i, {"sent": 0, "recv": 0, "g": [0, 0, 0, 0], "types": {}, "lat": [], "n": 0, "sum": 0, "max": 0})
        b["srv"] = s

    # -- output ----------------------------------------------------------------------------------
    def finish(self) -> None:
        self.finished = True

    def _hist_doc(self) -> Optional[dict]:
        """The response delays as log-spaced buckets (upper edge in ms + count), trimmed to the non-empty range: what a histogram needs."""
        b = self.hist.b
        nz = [i for i, c in enumerate(b) if c]
        if not nz:
            return None
        lo, hi = nz[0], nz[-1]
        step = max(1, -(-(hi - lo + 1) // 48))             # the fine buckets (1.5 % apart) are merged into at most 48 for the picture
        starts = list(range(lo, hi + 1, step))
        return {"edges_ms": [round(_lab._upper_ms(i - 1), 3) for i in starts] + [round(_lab._upper_ms(hi), 3)],
                "counts": [sum(b[i:min(i + step, hi + 1)]) for i in starts]}

    def quick_latency(self) -> Optional[dict]:
        """Overall latency from the running histogram: O(1), safe to call every poll on the event loop."""
        h = self.hist
        return {"p50": round(h.pct(.5), 3), "p99": round(h.pct(.99), 3), "max": round(h.mx / 1e6, 3), "count": h.n} if h.n else None

    def to_doc(self, live: bool = False) -> dict:
        n = (max(self.sec) + 1) if self.sec else 0
        n = min(n, MAX_SECONDS)
        cols = {k: [] for k in ("sent", "recv", "acc", "rej", "exe", "oth", "p50", "p99", "max", "mean", "lag_ms", "cpu_pct", "rss_mb")}
        types: List[dict] = []
        peak_s = peak_r = 0
        lag_vals: List[float] = []
        for i in range(n):
            b = self.sec.get(i)
            if b is None:
                for k in cols:
                    cols[k].append(0 if k in ("sent", "recv", "acc", "rej", "exe", "oth") else None)
                types.append({})
                continue
            cols["sent"].append(b["sent"])
            cols["recv"].append(b["recv"])
            for k, v in zip(("acc", "rej", "exe", "oth"), b["g"]):
                cols[k].append(v)
            if b["lat"]:
                s = sorted(b["lat"])
                cols["p50"].append(_pct(s, .5)); cols["p99"].append(_pct(s, .99))
                cols["max"].append(round(b["max"] / 1000.0, 3)); cols["mean"].append(round(b["sum"] / b["n"] / 1000.0, 3))
            else:
                for k in ("p50", "p99", "max", "mean"):
                    cols[k].append(None)
            srv = b.get("srv") or {}
            cols["lag_ms"].append(srv.get("loop_lag_p99_ms")); cols["cpu_pct"].append(srv.get("cpu_pct")); cols["rss_mb"].append(srv.get("rss_mb"))
            if srv.get("loop_lag_p99_ms") is not None:
                lag_vals.append(srv["loop_lag_p99_ms"])
            types.append(dict(b["types"]))
            peak_s, peak_r = max(peak_s, b["sent"]), max(peak_r, b["recv"])
        active = [i for i in range(n) if (self.sec.get(i) or {}).get("sent") or (self.sec.get(i) or {}).get("recv")]
        span = (active[-1] - active[0] + 1) if active else 0
        h = self.hist
        stats = {
            "duration_s": n, "active_s": span, "sent": self.sent, "received": self.received,
            "unanswered": max(0, len(self.wire) - len(self.answered)), "untracked_orders": self.untracked,
            "sent_per_s_avg": round(self.sent / span, 1) if span else 0, "recv_per_s_avg": round(self.received / span, 1) if span else 0,
            "sent_per_s_peak": peak_s, "recv_per_s_peak": peak_r,
            "latency_ms": ({"p50": round(h.pct(.5), 3), "p90": round(h.pct(.9), 3), "p99": round(h.pct(.99), 3), "max": round(h.mx / 1e6, 3),
                            "mean": round(h.sum / h.n / 1e6, 3), "count": h.n} if h.n else None),
            "latency_hist": self._hist_doc(),
            "groups": dict(zip(("accepted", "rejected", "executed", "other"), self.groups)),
            "types": dict(sorted(self.types.items())),
            "server": {"loop_lag_p99_ms_max": max(lag_vals) if lag_vals else None,
                       "cpu_pct_avg": round(sum(v for v in cols["cpu_pct"] if v is not None) / max(1, sum(1 for v in cols["cpu_pct"] if v is not None)), 1) if any(v is not None for v in cols["cpu_pct"]) else None},
        }
        return {"format": FORMAT, "t0": self.t0_wall, "live": live, "seconds": n, "series": cols, "types": types, "stats": stats, "markers": list(self.markers)}
