"""Timing / throughput expectations ("perf" rules) and per-burst metrics, evaluated from a run's stored timeline.

The order-outcome rules (engine.py) say WHAT the hub answered; these say HOW FAST and HOW MUCH, for the whole run or for one
burst (cohort) of a recorded session.  A burst's window runs from its first send to the start of the next burst (or the end
of the run), so the responses that arrive after the last send of a burst still belong to it.

Rule:  {"kind": "perf", "metric": "p99_ms", "op": "<=", "value": 250, "cohort": null | index, "label": "..."}
Per-second series are all a timeline holds, so percentiles of a window are derived from the per-second ones: p50 = median of the
seconds' p50, p99/max = the worst second.  That is deliberately conservative (a rule on p99 fails when ANY second was slow).
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence

METRICS: Dict[str, dict] = {
    "p50_ms": {"label": "latency p50", "unit": "ms", "better": "lower"},
    "p99_ms": {"label": "latency p99 (worst second)", "unit": "ms", "better": "lower"},
    "max_ms": {"label": "latency max", "unit": "ms", "better": "lower"},
    "mean_ms": {"label": "latency mean", "unit": "ms", "better": "lower"},
    "recv_per_s_avg": {"label": "receive rate (average while active)", "unit": "/s", "better": "higher"},
    "recv_per_s_peak": {"label": "receive rate (peak)", "unit": "/s", "better": "higher"},
    "send_per_s_avg": {"label": "send rate (average while active)", "unit": "/s", "better": "higher"},
    "send_per_s_peak": {"label": "send rate (peak)", "unit": "/s", "better": "higher"},
    "rejected_pct": {"label": "rejected share of responses", "unit": "%", "better": "lower"},
    "duration_s": {"label": "time from first send to last response", "unit": "s", "better": "lower"},
    "unanswered": {"label": "orders without any response", "unit": "", "better": "lower"},
}
OPS = ("<=", ">=")


def validate(rule: dict) -> dict:
    m, op = rule.get("metric"), rule.get("op", "<=")
    if m not in METRICS:
        raise ValueError(f"unknown metric {m!r}; choose one of {', '.join(METRICS)}")
    if op not in OPS:
        raise ValueError("op must be <= or >=")
    try:
        v = float(rule.get("value"))
    except (TypeError, ValueError):
        raise ValueError("value must be a number")
    return {**rule, "metric": m, "op": op, "value": v}


def _med(a: List[float]) -> Optional[float]:
    a = sorted(a)
    return a[len(a) // 2] if a else None


def windows(tl: dict, ncohorts: int) -> List[tuple]:
    """[(start_s, end_s)] per cohort from the timeline's burst markers; one window (the whole run) when they do not match."""
    n = int(tl.get("seconds") or 0)
    marks = sorted((m for m in (tl.get("markers") or []) if m.get("kind") in ("segment", "send") and m.get("count")), key=lambda m: m["t_ms"])
    if ncohorts > 1 and len(marks) == ncohorts:
        starts = [int(m["t_ms"] // 1000) for m in marks]
        return [(s, (starts[i + 1] if i + 1 < ncohorts else n)) for i, s in enumerate(starts)]
    return [(0, n)] if ncohorts <= 1 else []


def metrics_of(tl: dict, start: int, end: int) -> Dict[str, Any]:
    s = tl.get("series") or {}
    end = min(end, int(tl.get("seconds") or 0))
    rng = range(max(0, start), max(start, end))
    sent = [s.get("sent", [])[i] or 0 for i in rng if i < len(s.get("sent", []))]
    recv = [s.get("recv", [])[i] or 0 for i in rng if i < len(s.get("recv", []))]

    def col(k): return [s[k][i] for i in rng if i < len(s.get(k, [])) and s[k][i] is not None]
    p50, p99, mx = col("p50"), col("p99"), col("max")
    means = [(s["mean"][i], s["recv"][i] or 0) for i in rng if i < len(s.get("mean", [])) and s["mean"][i] is not None]
    wsum = sum(w for _, w in means)
    active_s = [i for i, (a, b) in zip(rng, zip(sent, recv)) if a or b]
    sact = [i for i, a in zip(rng, sent) if a]
    ract = [i for i, b in zip(rng, recv) if b]
    nrecv, nsent = sum(recv), sum(sent)
    rej = sum((s.get("rej", [])[i] or 0) for i in rng if i < len(s.get("rej", [])))
    return {
        "start_s": start, "end_s": end, "sent": nsent, "received": nrecv,
        "p50_ms": _med(p50), "p99_ms": max(p99) if p99 else None, "max_ms": max(mx) if mx else None,
        "mean_ms": round(sum(m * w for m, w in means) / wsum, 3) if wsum else None,
        "recv_per_s_avg": round(nrecv / len(ract), 1) if ract else 0.0, "recv_per_s_peak": max(recv) if recv else 0,
        "send_per_s_avg": round(nsent / len(sact), 1) if sact else 0.0, "send_per_s_peak": max(sent) if sent else 0,
        "rejected_pct": round(100.0 * rej / nrecv, 3) if nrecv else 0.0,
        "duration_s": (active_s[-1] - active_s[0] + 1) if active_s else 0,
    }


def burst_table(tl: Optional[dict], cohort_names: Sequence[str], cohort_sizes: Sequence[int]) -> List[dict]:
    if not tl:
        return []
    wins = windows(tl, len(cohort_names))
    out = []
    for i, w in enumerate(wins):
        m = metrics_of(tl, *w)
        out.append({"index": i, "name": cohort_names[i] if i < len(cohort_names) else f"burst {i + 1}", "orders": int(cohort_sizes[i]) if i < len(cohort_sizes) else None, **m})
    return out


def evaluate(rules: Sequence[dict], tl: Optional[dict], cohort_names: Sequence[str], unanswered: Optional[int] = None) -> List[dict]:
    """One result per perf rule, same shape as engine.evaluate_rules()."""
    out = []
    wins = windows(tl, len(cohort_names)) if tl else []
    for i, r in enumerate(rules):
        rid = r.get("id") or f"perf{i + 1}"
        info = METRICS.get(r.get("metric"), {"label": str(r.get("metric")), "unit": ""})
        res = {"id": rid, "kind": "perf", "layer": 3, "cohort": r.get("cohort"), "label": r.get("label", ""), "pass": False,
               "checked": 0, "violations": 0, "examples": [], "detail": ""}
        if not tl:
            res["detail"] = "this run has no timeline (made before timelines existed)"
            out.append(res)
            continue
        c = r.get("cohort")
        if c is None:
            w = (0, int(tl.get("seconds") or 0))
        elif 0 <= int(c) < len(wins):
            w = wins[int(c)]
        else:
            res["detail"] = f"burst {int(c) + 1} has no time window in this run (the run was not made in bursts)"
            out.append(res)
            continue
        m = metrics_of(tl, *w)
        val = unanswered if (r["metric"] == "unanswered" and c is None) else m.get(r["metric"])
        if r["metric"] == "unanswered" and c is not None:
            res["detail"] = "'orders without any response' can only be checked for the whole run"
            out.append(res)
            continue
        res["checked"] = int(m["sent"])
        if val is None:
            res["detail"] = f"{info['label']}: no data in {w[0]}..{w[1]} s"
            out.append(res)
            continue
        ok = val <= r["value"] if r.get("op", "<=") == "<=" else val >= r["value"]
        res["pass"] = bool(ok)
        res["violations"] = 0 if ok else 1
        scope = "whole run" if c is None else f"burst {int(c) + 1}"
        res["detail"] = f"{scope}: {info['label']} = {val:g}{info['unit']} (expected {r.get('op', '<=')} {r['value']:g}{info['unit']})"
        out.append(res)
    return out


def cohort_states(rule_results: Sequence[dict], names: Sequence[str], waived: Sequence[str] = ()) -> List[dict]:
    """Pass / fail per cohort from the rules scoped to it; 'overall' holds the rules that apply to the whole run."""
    def sub(rs):
        rs = [r for r in rs]
        bad = [r for r in rs if not r["pass"] and r["id"] not in waived]
        return {"rules": len(rs), "failed": len(bad), "state": "none" if not rs else ("fail" if bad else "pass")}
    out = [{"index": i, "name": nm, **sub([r for r in rule_results if r.get("cohort") == i])} for i, nm in enumerate(names)]
    return out + [{"index": None, "name": "whole run", **sub([r for r in rule_results if r.get("cohort") is None])}]
