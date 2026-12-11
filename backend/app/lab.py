"""Hub Lab: accurate per-order latency, Runs and assertions.

Latency definition
------------------
    latency = recv_ns - wire_ns
  wire_ns : perf_counter_ns() taken ONCE per sent chunk, right after the
            socket write + drain returned (mmtp_session.send_data_messages_batch).
  recv_ns : perf_counter_ns() taken ONCE per socket read (mmtp_session._read_loop),
            shared by every frame that read delivered.
This excludes order preparation / Redis storing / window waiting (all of which
polluted the old sent_at -> received_at figure) and costs one clock read per
chunk, not per order.

Hot-path cost: on_sent() is one dict.update per chunk; on_response() is one
dict lookup, one log() and a list increment per response. LAB_STAMPS=0 disables
everything (the hooks in main.py / mmtp_session.py then do nothing).
"""
from __future__ import annotations

import heapq
import math
import os
import time
import uuid
from datetime import datetime, timezone
from itertools import islice
from typing import Optional

ENABLED = os.environ.get("LAB_STAMPS", "1") != "0"
WIRE_CAP = int(os.environ.get("LAB_WIRE_CAP", "1000000"))
RING_SECONDS = int(os.environ.get("LAB_RING_SECONDS", "1800"))

# Log-spaced histogram: ~1.5% buckets, 50 microseconds .. ~60 s.
_MIN_NS = 50_000
_GROWTH = 1.015
_LN_G = math.log(_GROWTH)
_INV_MIN = 1.0 / _MIN_NS
_NB = int(math.log(60e9 / _MIN_NS) / _LN_G) + 2

GROUPS = ("accepted", "rejected", "executed", "other")
_REJECT = ("0144", "0147", "0182")


def _grp(mtype: str) -> int:
    if mtype == "0172":
        return 0
    if mtype in _REJECT:
        return 1
    if mtype == "0105":
        return 2
    return 3


def _upper_ms(i: int) -> float:
    return _MIN_NS * (_GROWTH ** (i + 1)) / 1e6


class Hist:
    __slots__ = ("b", "n", "mn", "mx", "sum")

    def __init__(self):
        self.b = [0] * _NB
        self.n = 0
        self.mn = None
        self.mx = 0
        self.sum = 0

    def add(self, ns: int, _log=math.log, _k=1.0 / _LN_G):
        i = 0 if ns <= _MIN_NS else int(_log(ns * _INV_MIN) * _k)
        if i >= _NB:
            i = _NB - 1
        self.b[i] += 1
        self.n += 1
        self.sum += ns
        if ns > self.mx:
            self.mx = ns
        mn = self.mn
        if mn is None or ns < mn:
            self.mn = ns

    def pct(self, q: float) -> float:
        if not self.n:
            return 0.0
        target = max(1, math.ceil(q * self.n))
        acc = 0
        for i, c in enumerate(self.b):
            if c:
                acc += c
                if acc >= target:
                    return min(_upper_ms(i), self.mx / 1e6)
        return self.mx / 1e6

    def summary(self) -> dict:
        if not self.n:
            return {"count": 0, "min": 0.0, "mean": 0.0, "p50": 0.0, "p90": 0.0, "p99": 0.0, "p999": 0.0, "max": 0.0}
        r = lambda v: round(v, 3)
        return {"count": self.n, "min": r(self.mn / 1e6), "mean": r(self.sum / self.n / 1e6),
                "p50": r(self.pct(.5)), "p90": r(self.pct(.9)), "p99": r(self.pct(.99)),
                "p999": r(self.pct(.999)), "max": r(self.mx / 1e6)}


def _merge(hs) -> Hist:
    out = Hist()
    for h in hs:
        if not h.n:
            continue
        out.n += h.n
        out.sum += h.sum
        out.mx = max(out.mx, h.mx)
        out.mn = h.mn if out.mn is None else min(out.mn, h.mn)
        ob = out.b
        for i, c in enumerate(h.b):
            if c:
                ob[i] += c
    return out


def _iso(ts: Optional[float] = None) -> str:
    return datetime.fromtimestamp(ts if ts is not None else time.time(), tz=timezone.utc).isoformat()


class LabAccumulator:
    """One per user. Always on (cheap); a Run is a named reset-to-stop window."""

    def __init__(self, user_id: int):
        self.user_id = user_id
        self.sec: dict = {}              # epoch second -> [sent, recv, [4 group counts], Hist, {mtype: n}]  (live ring)
        self.taps: list = []             # objects with on_sent(ids, wire_ns) / on_response(oid, mtype, data, recv_ns)
        self.reset()

    # ---- per-second live ring (Monitoring, run timelines) ----------------
    def _bucket(self, now: Optional[float] = None) -> list:
        t = int(now if now is not None else time.time())
        b = self.sec.get(t)
        if b is None:
            b = self.sec[t] = [0, 0, [0, 0, 0, 0], Hist(), {}]
            if len(self.sec) > RING_SECONDS:
                for k in sorted(self.sec)[:len(self.sec) - RING_SECONDS]:
                    self.sec.pop(k, None)
        return b

    def series(self, since: int = 0) -> list:
        """Closed-or-open seconds > since, oldest first: {t, sent, recv, p50, p99, max, g:[acc,rej,exe,oth], types}."""
        out = []
        for t in sorted(self.sec):
            if t <= since:
                continue
            sent, recv, g, h, ty = self.sec[t]
            out.append({"t": t, "sent": sent, "recv": recv, "g": list(g), "types": dict(ty),
                        "p50": round(h.pct(.5), 3) if h.n else None, "p99": round(h.pct(.99), 3) if h.n else None,
                        "max": round(h.mx / 1e6, 3) if h.n else None, "mean": round(h.sum / h.n / 1e6, 3) if h.n else None})
        return out

    # ---- lifecycle -------------------------------------------------------
    def reset(self, track_fills: bool = False, late_ms=()):
        self.wire: dict = {}
        self.answered: set = set()
        self.h = [Hist() for _ in GROUPS]
        self.by_type: dict = {}          # mtype -> Hist
        self.rej_type: dict = {}
        self.rej_reason: dict = {}
        self.sent = 0
        self.received = 0
        self.pending_max = 0
        self.first_wire = self.last_wire = 0
        self.first_recv = self.last_recv = 0
        self.t0 = time.time()
        self.track_fills = track_fills
        self.qty: dict = {}
        self.filled: dict = {}
        self.late_ns = tuple(int(m * 1e6) for m in late_ms)
        self.late = [0] * len(self.late_ns)
        self.slowest: list = []          # min-heap of (lat_ns, oid), first answers only
        self.sync_base = 0
        self.run: Optional[dict] = None

    # ---- hot path --------------------------------------------------------
    def on_sent(self, order_ids, wire_ns: int):
        if self.taps:
            for t in self.taps:
                t.on_sent(order_ids, wire_ns)
        self._bucket()[0] += len(order_ids)
        w = self.wire
        if len(w) > WIRE_CAP:                       # bounded memory: evict oldest down to 90% of cap
            for k in list(islice(w, len(w) - WIRE_CAP * 9 // 10)):
                w.pop(k, None)
                self.answered.discard(k)
        n = len(order_ids)
        w.update(dict.fromkeys(order_ids, wire_ns))
        self.sent += n
        if not self.first_wire:
            self.first_wire = wire_ns
        self.last_wire = wire_ns
        p = self.sent - len(self.answered)
        if p > self.pending_max:
            self.pending_max = p

    def on_response(self, oid, mtype: str, data: str, recv_ns: int):
        if not oid:
            return
        if self.taps:
            for t in self.taps:
                t.on_response(oid, mtype, data, recv_ns)
        w0 = self.wire.get(oid)
        if w0 is None:
            return
        self.received += 1
        if not self.first_recv:
            self.first_recv = recv_ns
        self.last_recv = recv_ns
        lat = recv_ns - w0
        if lat < 0:
            lat = 0
        g = _grp(mtype)
        self.h[g].add(lat)
        b = self._bucket()
        b[1] += 1
        b[2][g] += 1
        b[3].add(lat)
        b[4][mtype] = b[4].get(mtype, 0) + 1
        if g >= 1 and g != 2:           # 0172 / 0105 per-type == their group; only split the rest
            bt = self.by_type.get(mtype)
            if bt is None:
                bt = self.by_type[mtype] = Hist()
            bt.add(lat)
        if g == 1:
            self.rej_type[mtype] = self.rej_type.get(mtype, 0) + 1
            if mtype != "0147" and len(data) >= 30:
                code = data[24:30].strip()
                self.rej_reason[code] = self.rej_reason.get(code, 0) + 1
        if g <= 1 and oid not in self.answered:
            self.answered.add(oid)
            for i, thr in enumerate(self.late_ns):
                if lat > thr:
                    self.late[i] += 1
            sl = self.slowest
            if len(sl) < 10:
                heapq.heappush(sl, (lat, oid))
            elif lat > sl[0][0]:
                heapq.heapreplace(sl, (lat, oid))
        if self.track_fills:
            try:
                if mtype == "0172":
                    self.qty[oid] = int(data[47:59])
                elif mtype == "0105":
                    self.filled[oid] = self.filled.get(oid, 0) + int(data[49:61])
            except ValueError:
                pass

    # ---- reporting -------------------------------------------------------
    def snapshot(self, sync_samples=()) -> dict:
        merged = _merge(self.h[:3] + [self.h[3]])
        dur = max(1e-3, time.time() - self.t0)
        ws = max(self.last_wire - self.first_wire, 1_000_000) / 1e9 if self.first_wire else dur
        rs = max(self.last_recv - self.first_recv, 1_000_000) / 1e9 if self.first_recv else dur
        # histogram downsampled to <=40 log buckets over the observed range
        hist = {"edges_ms": [], "accepted": [], "rejected": [], "executed": []}
        if merged.n:
            lo, hi = max(merged.mn / 1e6, 0.05), max(merged.mx / 1e6, 0.06)
            nb = 40
            if hi <= lo * 1.0001:
                hi = lo * 1.5
            step = (math.log(hi) - math.log(lo)) / nb
            hist["edges_ms"] = [round(math.exp(math.log(lo) + step * k), 4) for k in range(nb + 1)]
            for name, h in zip(GROUPS[:3], self.h[:3]):
                out = [0] * nb
                for i, c in enumerate(h.b):
                    if c:
                        v = _upper_ms(i) * 0.993
                        k = int((math.log(max(v, lo)) - math.log(lo)) / step)
                        out[min(max(k, 0), nb - 1)] += c
                hist[name] = out
        unanswered = max(0, len(self.wire) - len(self.answered))
        fv = 0
        if self.track_fills:
            fv = sum(1 for o, f in self.filled.items() if o in self.qty and f > self.qty[o])
        sync = None
        if sync_samples:
            s = sorted(sync_samples)
            sync = {"count": len(s), "p50": round(s[len(s) // 2], 2),
                    "p99": round(s[min(len(s) - 1, int(len(s) * .99))], 2), "max": round(s[-1], 2)}
        return {
            "duration_s": round(dur, 3), "sent": self.sent, "received": self.received,
            "pending_max": self.pending_max,
            "throughput": {"sent_per_s": round(self.sent / ws, 1), "recv_per_s": round(self.received / rs, 1)},
            "latency_ms": {**{n: h.summary() for n, h in zip(GROUPS, self.h)}, "all": merged.summary()},
            "histogram": hist,
            "by_type": dict(sorted({**{t: {"count": h.n, "p50": round(h.pct(.5), 3), "p99": round(h.pct(.99), 3)}
                                       for t, h in self.by_type.items()},
                                    **{t: {"count": h.n, "p50": round(h.pct(.5), 3), "p99": round(h.pct(.99), 3)}
                                       for t, h in (("0172", self.h[0]), ("0105", self.h[2])) if h.n}}.items())),
            "rejects": {"total": sum(self.rej_type.values()), "by_type": dict(self.rej_type),
                        "by_reason": dict(self.rej_reason)},
            "sync_rtt_ms": sync,
            "unanswered": unanswered, "fill_violations": fv,
        }

    def offenders(self) -> dict:
        slow = [{"order": o, "ms": round(l / 1e6, 3)} for l, o in sorted(self.slowest, reverse=True)]
        un = [o for o in islice((k for k in self.wire if k not in self.answered), 10)]
        return {"slowest": slow, "unanswered": un}


# ---------------------------------------------------------------- assertions
ASSERTION_TYPES = ("all_orders_answered", "p99_under", "reject_rate_under",
                   "fills_within_quantity", "throughput_over")


def scenario_prep(scenario: Optional[dict]):
    """(track_fills, late_ms list) the accumulator must collect for a scenario."""
    track, late = False, []
    for a in (scenario or {}).get("assertions", []):
        if a.get("type") == "fills_within_quantity":
            track = True
        elif a.get("type") == "all_orders_answered":
            late.append(float((a.get("params") or {}).get("max_ms", 1000)))
    return track, late


def evaluate(assertions: list, metrics: dict, acc: Optional[LabAccumulator]) -> list:
    out = []
    for a in assertions or []:
        t = a.get("type")
        p = a.get("params") or {}
        res = {"id": a.get("id") or t, "type": t, "label": a.get("label") or t,
               "passed": False, "observed": None, "expected": None, "detail": ""}
        try:
            if t == "all_orders_answered":
                mx = float(p.get("max_ms", 1000))
                idx = None
                if acc is not None:
                    try:
                        idx = list(acc.late_ns).index(int(mx * 1e6))
                    except ValueError:
                        idx = None
                late = acc.late[idx] if (acc is not None and idx is not None) else 0
                bad = metrics["unanswered"] + late
                res.update(passed=bad == 0 and metrics["sent"] > 0, observed=bad, expected=0,
                           detail=f"{metrics['unanswered']} unanswered, {late} answered later than {mx:g} ms of {metrics['sent']} sent")
                if acc is not None and bad:
                    res["offenders"] = acc.offenders()
            elif t == "p99_under":
                g = p.get("group", "accepted")
                lim = float(p.get("ms", 100))
                v = metrics["latency_ms"].get(g, {}).get("p99", 0.0)
                n = metrics["latency_ms"].get(g, {}).get("count", 0)
                res.update(passed=n > 0 and v <= lim, observed=v, expected=f"<= {lim:g} ms",
                           detail=f"p99 of {g} over {n} responses")
            elif t == "reject_rate_under":
                lim = float(p.get("pct", 1.0))
                sent = max(1, metrics["sent"])
                # distinct rejected orders: 0144+0147 arrive as a pair, count the larger type
                rej = max(metrics["rejects"]["by_type"].values(), default=0)
                pct = 100.0 * rej / sent
                res.update(passed=pct <= lim, observed=round(pct, 3), expected=f"<= {lim:g} %",
                           detail=f"{rej} rejected of {metrics['sent']} sent")
            elif t == "fills_within_quantity":
                v = metrics["fill_violations"]
                res.update(passed=v == 0, observed=v, expected=0,
                           detail="orders whose summed 0105 traded quantity exceeds the 0172 order quantity")
            elif t == "throughput_over":
                lim = float(p.get("per_second", 1000))
                v = metrics["throughput"]["recv_per_s"]
                res.update(passed=v >= lim, observed=v, expected=f">= {lim:g}/s", detail="response throughput")
            else:
                res["detail"] = "unknown assertion type"
        except Exception as e:  # never let a bad assertion break stopping a run
            res["detail"] = f"error: {e}"
        out.append(res)
    return out


# ---------------------------------------------------------------- registry
_acc: dict = {}


def accumulator(user_id: int) -> LabAccumulator:
    a = _acc.get(user_id)
    if a is None:
        a = _acc[user_id] = LabAccumulator(user_id)
    return a


def start_run(user_id: int, name: str, hub: str, scenario: Optional[dict], sync_count: int) -> dict:
    acc = accumulator(user_id)
    track, late = scenario_prep(scenario)
    acc.reset(track_fills=track, late_ms=late)
    acc.sync_base = sync_count
    acc.run = {"run_id": uuid.uuid4().hex[:12], "name": name or "Run", "hub": hub or "",
               "started_at": _iso(), "status": "running", "scenario": scenario}
    return acc.run


def finish_run(user_id: int, sync_samples=()) -> Optional[dict]:
    acc = accumulator(user_id)
    run = acc.run
    if not run:
        return None
    m = acc.snapshot(sync_samples)
    results = evaluate((run.get("scenario") or {}).get("assertions", []), m, acc)
    doc = {**run, "ended_at": _iso(), "status": "completed", "metrics": m, "assertions": results,
           "passed": (all(r["passed"] for r in results) if results else None)}
    acc.run = None
    return doc


def run_summary(d: dict) -> dict:
    m = d.get("metrics", {})
    ass = d.get("assertions", [])
    return {"run_id": d["run_id"], "name": d.get("name"), "hub": d.get("hub"),
            "started_at": d.get("started_at"), "duration_s": m.get("duration_s"),
            "sent": m.get("sent"), "received": m.get("received"),
            "p50_accepted": m.get("latency_ms", {}).get("accepted", {}).get("p50"),
            "p99_accepted": m.get("latency_ms", {}).get("accepted", {}).get("p99"),
            "assertions_passed": sum(1 for r in ass if r["passed"]), "assertions_total": len(ass),
            "passed": d.get("passed")}


def runs_to_csv(d: dict) -> str:
    lines = ["group,count,min_ms,mean_ms,p50_ms,p90_ms,p99_ms,p999_ms,max_ms"]
    for g, s in d["metrics"]["latency_ms"].items():
        lines.append(",".join(str(x) for x in (g, s["count"], s["min"], s["mean"], s["p50"], s["p90"], s["p99"], s["p999"], s["max"])))
    return "\n".join(lines) + "\n"
