"""Readable test report of one scenario run (and of a comparison of two runs).

A run already stores everything needed (verdict, expectation results, per-cohort outcomes, timeline metrics); this turns it into
a document a person can read, print, e-mail or share with the team: the verdict in plain words first, then what was checked,
what the hub answered, and what changed against the baseline.  Pure functions: no I/O, easy to test.
"""
from __future__ import annotations

import html
import re
from datetime import datetime, timezone
from typing import Any, Dict, Optional

VERDICT_TEXT = {
    "pass": ("PASS", "All expectations hold and the run is identical to the approved baseline."),
    "fail": ("FAIL", "At least one expectation was violated."),
    "review": ("REVIEW", "Expectations hold, but the results differ from the approved baseline: a person must decide whether the change is acceptable."),
    "no_baseline": ("NO BASELINE", "Expectations hold. No baseline has been approved yet, so nothing was compared."),
    "stale_baseline": ("STALE BASELINE", "The baseline belongs to different orders; approve a new baseline from a run of the current orders."),
    "env_not_clean": ("ENVIRONMENT NOT CLEAN", "The hub was not in the same starting state as when the baseline was recorded, so the comparison is not valid."),
    "incomplete": ("INCOMPLETE", "Not every expected response arrived, so the result cannot be trusted."),
    "error": ("ERROR", "The run did not finish."),
}


def _dur(run: dict) -> Optional[float]:
    a, b = run.get("started_at"), run.get("finished_at")
    try:
        return round((b - a).total_seconds(), 1) if a and b else None
    except Exception:
        return None


def build(run: dict, scenario_name: str) -> Dict[str, Any]:
    v = run.get("verdict") or {}
    state = v.get("state") or ("error" if run.get("status") in ("error", "failed") else run.get("status") or "?")
    label, why = VERDICT_TEXT.get(state, (str(state).upper(), ""))
    rules = list(run.get("rule_results") or [])
    failed = [r for r in rules if not r.get("pass")]
    summ = run.get("summary") or {}
    outcomes = [{"state": o.get("state"), "code": o.get("code"), "count": o.get("count")} for o in summ.get("outcomes") or []]
    cohorts = []
    cstates = {c.get("index"): c for c in v.get("cohorts") or []}
    bursts = {b.get("index"): b for b in v.get("bursts") or []}
    for c in summ.get("cohorts") or []:
        i = c.get("index")
        cohorts.append({"index": i, "name": (cstates.get(i) or {}).get("name") or f"group {int(i) + 1}", "orders": c.get("orders"),
                        "state": (cstates.get(i) or {}).get("state"), "fills": c.get("fills"), "filled_qty": c.get("filled_qty"), "vwap": c.get("vwap"),
                        "outcomes": c.get("outcomes") or [], "burst": bursts.get(i)})
    return {
        "title": f"Test report: {scenario_name}", "scenario": scenario_name, "run_id": run.get("id"), "run_name": run.get("name"),
        "version": run.get("version"), "target": run.get("target"), "hub": run.get("hub_name"), "build": run.get("build_label") or "",
        "purpose": run.get("purpose"), "by": run.get("username"), "status": run.get("status"),
        "started_at": run.get("started_at"), "finished_at": run.get("finished_at"), "seconds": _dur(run),
        "orders": run.get("order_count"), "sent": run.get("sent"), "responses": run.get("responses"), "expected_responses": run.get("expected_total"),
        "verdict": {"state": state, "label": label, "explanation": why, "complete": v.get("complete"), "environment_clean": v.get("environment_clean"),
                    "environment_note": v.get("environment_note"), "baseline": v.get("baseline"), "differs": v.get("differs"), "diff_orders": v.get("diff_orders"),
                    "known_issue": v.get("known_issue")},
        "expectations": {"total": len(rules), "failed": len(failed),
                         "rules": [{k: r.get(k) for k in ("id", "kind", "cohort", "label", "pass", "detail")} for r in rules]},
        "outcomes": outcomes, "cohorts": cohorts, "error": run.get("error"),
    }


def db_key(x: dict) -> str:
    """Identity of one expected database value, the same in both runs."""
    return "|".join(str(v) for v in (x.get("after_order") or 0, x.get("table") or "", x.get("column") or "", x.get("key_value") or "", (x.get("query") or x.get("label") or "")[:60]))


def field_key(c: dict) -> str:
    return str(c["key"]).split("|", 1)[1].replace("|", ".") if c.get("kind") == "field" else ""


def compare_options(cmp: Optional[dict], dba: list, dbb: list) -> Dict[str, Any]:
    """What a comparison report can be limited to: the response fields that differ and the database values either run has."""
    fields = [{"key": field_key(c), "msg": c["key"].split("|")[1], "name": c["key"].split("|")[2], "count": c["count"]} for c in (cmp or {}).get("classes", []) if c.get("kind") == "field"]
    seen: Dict[str, dict] = {}
    for x in dba + dbb:
        seen.setdefault(db_key(x), {"key": db_key(x), "table": x.get("table"), "column": x.get("column"), "key_value": x.get("key_value"), "label": x.get("label"), "after_order": x.get("after_order"), "query": bool(x.get("query"))})
    return {"fields": fields, "db": list(seen.values())}


def build_comparison(a: dict, b: dict, cmp: Optional[dict], scenario_name: str, fields: Optional[set] = None, dba: Optional[list] = None, dbb: Optional[list] = None, dbsel: Optional[set] = None) -> Dict[str, Any]:
    ra, rb = build(a, scenario_name), build(b, scenario_name)
    cmp = cmp or {}

    def tot(r):
        return {(o["state"], o["code"]): o["count"] for o in r["outcomes"]}
    ta, tb = tot(ra), tot(rb)
    deltas = [{"state": k[0], "code": k[1], "a": ta.get(k, 0), "b": tb.get(k, 0), "delta": tb.get(k, 0) - ta.get(k, 0)} for k in sorted(set(ta) | set(tb), key=lambda x: (str(x[0]), str(x[1])))]
    classes = [c for c in (cmp.get("classes") or []) if c.get("kind") != "field" or fields is None or field_key(c) in fields][:200]
    A = {db_key(x): x for x in (dba or [])}
    B = {db_key(x): x for x in (dbb or [])}
    db = []
    for k in list(A) + [k for k in B if k not in A]:
        if dbsel is not None and k not in dbsel:
            continue
        xa, xb = A.get(k), B.get(k)
        ref = xa or xb
        val = lambda x: None if x is None else (x.get("error") or ", ".join(map(str, x.get("actual") or [])) or "no rows")
        db.append({"key": k, "after_order": ref.get("after_order"), "table": ref.get("table"), "column": ref.get("column"), "key_value": ref.get("key_value"), "label": ref.get("label"),
                   "expected": ref.get("expected"), "a": val(xa), "b": val(xb), "a_result": xa.get("result") if xa else None, "b_result": xb.get("result") if xb else None, "same": val(xa) == val(xb)})
    return {"title": f"Comparison report: {scenario_name}", "scenario": scenario_name, "a": ra, "b": rb, "identical": cmp.get("identical"),
            "diff_orders": cmp.get("diff_orders"), "outcome_deltas": deltas, "classes": classes, "db_compare": db, "fields_limited": fields is not None}


def build_multi(base: Optional[dict], runs: list, scenario_names: Dict[int, str], cmps: Dict[str, Optional[dict]]) -> Dict[str, Any]:
    """One base run (optional) against several runs: a row per run with its verdict, difference count and timing."""
    def row(r: dict) -> Dict[str, Any]:
        rep = build(r, scenario_names.get(r["scenario_id"], "?"))
        st = ((r.get("timeline") or {}).get("stats") or {})
        c = cmps.get(r["id"]) or {}
        return {"run_id": r["id"], "name": r.get("name"), "scenario": rep["scenario"], "hub": rep["hub"], "started_at": rep["started_at"],
                "verdict": rep["verdict"]["label"], "state": rep["verdict"]["state"], "orders": rep["orders"], "responses": rep["responses"],
                "failed_checks": rep["expectations"]["failed"], "checks": rep["expectations"]["total"], "outcomes": rep["outcomes"],
                "identical": c.get("identical"), "diff_orders": c.get("diff_orders"),
                "p50_ms": st.get("p50_ms"), "p99_ms": st.get("p99_ms"), "seconds": rep["seconds"]}
    rows = [row(r) for r in runs]
    brow = row(base) if base else None
    return {"title": "Comparison report" + (f": {brow['scenario']}" if brow else ""), "multi": True, "base": brow, "rows": rows}


# ------------------------------------------------------------------------------------------------ HTML
_CSS = """
:root{--bg1:#f5f3ff;--bg2:#e0f2fe;--card:#fff;--ink:#1e1b4b;--sub:#64748b;--line:#e2e8f0;--p1:#6d28d9;--p2:#4338ca;--zebra:#f8f7ff;--hl:#ede9fe}
@media (prefers-color-scheme:dark){:root{--bg1:#0f0b24;--bg2:#0b1630;--card:#17142e;--ink:#ede9fe;--sub:#a5b4fc;--line:#2e2a55;--zebra:#1c1838;--hl:#2a2460}}
*{box-sizing:border-box}
body{margin:0;font:14px/1.55 Inter,system-ui,"Segoe UI",Roboto,Arial,sans-serif;color:var(--ink);background:linear-gradient(160deg,var(--bg1),var(--bg2)) fixed;min-height:100vh}
.wrap{max-width:none;margin:0 auto;padding:0 28px 48px}
.hero{background:linear-gradient(135deg,var(--p1),var(--p2) 60%,#0ea5e9);color:#fff;padding:34px 0 64px;margin-bottom:-40px}
.hero .wrap{display:flex;gap:18px;align-items:flex-end;justify-content:space-between;flex-wrap:wrap}
.hero h1{font-size:26px;line-height:1.2;margin:0;font-weight:800;letter-spacing:-.01em}.hero .kicker{font-size:11px;letter-spacing:.14em;text-transform:uppercase;opacity:.8;font-weight:700;margin-bottom:6px}
.hero .sub{opacity:.85;font-size:13px;margin-top:6px}
.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:12px;margin:0 0 18px}
.kpi{background:var(--card);border:1px solid var(--line);border-radius:16px;padding:14px 16px;text-align:center;box-shadow:0 8px 24px rgba(67,56,202,.10)}
.kpi b{display:block;font-size:22px;line-height:1.2;font-variant-numeric:tabular-nums}.kpi span{font-size:11px;color:var(--sub);text-transform:uppercase;letter-spacing:.08em;font-weight:700}
.card{background:var(--card);border:1px solid var(--line);border-radius:18px;padding:18px 20px;margin:0 0 16px;box-shadow:0 8px 28px rgba(30,27,75,.07);overflow-x:auto}
h2{font-size:15px;margin:0 0 12px;padding-left:12px;border-left:4px solid var(--p1);text-transform:none;letter-spacing:.01em}
h3{margin:1rem 0 .2rem}
table{border-collapse:collapse;width:100%;margin:.4rem 0;font-size:13px}
th,td{border:1px solid var(--line);padding:7px 10px;text-align:center;vertical-align:middle}
th{background:linear-gradient(135deg,var(--p1),var(--p2));color:#fff;font-size:11px;text-transform:uppercase;letter-spacing:.07em;font-weight:800;border-color:rgba(255,255,255,.25)}
tbody tr:nth-child(even) td,table tr:nth-child(even) td{background:var(--zebra)}tr:hover td{background:var(--hl)}
td:first-child{font-weight:600}
.badge{display:inline-block;padding:4px 14px;border-radius:999px;color:#fff;font-weight:800;font-size:12px;letter-spacing:.04em}
.pass{background:#16a34a}.fail,.error,.env_not_clean,.incomplete{background:#dc2626}.review,.stale_baseline{background:#d97706}.no_baseline{background:#64748b}
.hero .badge{box-shadow:0 0 0 3px rgba(255,255,255,.35);font-size:13px;padding:6px 18px}
.muted{color:var(--sub);font-size:12px}.ok{color:#16a34a;font-weight:700}.bad{color:#dc2626;font-weight:700}
pre{background:#0f172a;color:#e2e8f0;border-radius:12px;padding:12px 14px;font-size:12px;overflow:auto}
svg{max-width:100%;height:auto;margin:.2rem 0 .6rem;border-radius:12px;background:#fff}
footer{text-align:center;color:var(--sub);font-size:12px;margin-top:22px}
@media print{body{background:#fff}.hero{background:#4338ca;-webkit-print-color-adjust:exact;print-color-adjust:exact}.card,.kpi{box-shadow:none;break-inside:avoid}th{-webkit-print-color-adjust:exact;print-color-adjust:exact}}
"""


def _e(x) -> str:
    return html.escape("" if x is None else str(x))


def _meta_rows(r: dict) -> str:
    rows = [("Scenario", f"{r['scenario']} (version {r['version']})"), ("Run", r.get("run_name") or r.get("run_id")), ("Run by", r.get("by")),
            ("Target", f"{r.get('target')}" + (f" · hub {r['hub']}" if r.get("hub") else "")), ("Build", r.get("build")), ("Started", r.get("started_at")),
            ("Duration", f"{r['seconds']} s" if r.get("seconds") is not None else None),
            ("Orders / sent / responses", f"{r.get('orders')} / {r.get('sent')} / {r.get('responses')}" + (f" (expected {r['expected_responses']})" if r.get("expected_responses") is not None else ""))]
    def cell(k, v):
        if k != "Started":
            return _e(v)
        # a report is a file with no scripts, so it cannot know the reader's time zone: the time is shown in UTC and says so
        try:
            d = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
            d = d.astimezone(timezone.utc) if d.tzinfo else d
            return _e(d.strftime("%Y-%m-%d %H:%M") + " UTC")
        except ValueError:
            return _e(v)
    return "".join(f"<tr><th>{_e(k)}</th><td>{cell(k, v)}</td></tr>" for k, v in rows if v not in (None, "", "None"))


# ---- metrics and charts (inline SVG, so the report stays one self-contained file that prints and e-mails well) ----------------------------
_METRICS = [   # label, getter, format, lower is better, smallest change that counts (below it, a percentage is noise, not a finding)
    ("Orders sent", lambda s: s.get("sent"), "{:,.0f}", False, 1),
    ("Responses received", lambda s: s.get("received"), "{:,.0f}", False, 1),
    ("Unanswered", lambda s: s.get("unanswered"), "{:,.0f}", True, 1),
    ("Latency p50 (ms)", lambda s: (s.get("latency_ms") or {}).get("p50"), "{:,.2f}", True, 1.0),
    ("Latency p90 (ms)", lambda s: (s.get("latency_ms") or {}).get("p90"), "{:,.2f}", True, 1.0),
    ("Latency p99 (ms)", lambda s: (s.get("latency_ms") or {}).get("p99"), "{:,.2f}", True, 1.0),
    ("Latency max (ms)", lambda s: (s.get("latency_ms") or {}).get("max"), "{:,.2f}", True, 1.0),
    ("Send rate avg (/s)", lambda s: s.get("sent_per_s_avg"), "{:,.1f}", False, 1),
    ("Receive rate avg (/s)", lambda s: s.get("recv_per_s_avg"), "{:,.1f}", False, 1),
    ("Receive rate peak (/s)", lambda s: s.get("recv_per_s_peak"), "{:,.0f}", False, 1),
    ("Rejected", lambda s: (s.get("groups") or {}).get("rejected"), "{:,.0f}", True, 1),
    ("Duration (s)", lambda s: s.get("duration_s"), "{:,.0f}", False, 1),
]


def _fmt(v, f):
    return "—" if v is None else f.format(v)


def metrics_html(ta: Optional[dict], tb: Optional[dict], la: str = "A", lb: str = "B") -> str:
    """Side-by-side numbers from the two runs' timelines; B against A in percent. Red (worse) or green (better) only when the change is at
    least 5 % AND at least the metric's smallest meaningful step (1 ms of latency, one order): 0.72 -> 1.01 ms is +40 % but noise."""
    sa, sb = (ta or {}).get("stats") or {}, (tb or {}).get("stats") or {}
    if not sa and not sb:
        return ""
    rows = []
    for label, get, f, lower_better, floor in _METRICS:
        x, y = get(sa), get(sb)
        d = None
        if x not in (None, 0) and y is not None:
            d = (y - x) / x * 100
        cls, note = "", ""
        if d is not None and abs(d) >= 5:
            if abs(y - x) >= floor:
                cls = "bad" if (d > 0) == lower_better else "ok"
            else:
                cls, note = "muted", f' title="within noise: the difference is below {floor:g}"'
        rows.append(f"<tr><td>{_e(label)}</td><td>{_e(_fmt(x, f))}</td><td>{_e(_fmt(y, f))}</td><td class=\"{cls}\"{note}>{'—' if d is None else f'{d:+.1f} %'}</td></tr>")
    return f"<h2>Results side by side</h2><table><tr><th>Metric</th><th>{_e(la)}</th><th>{_e(lb)}</th><th>{_e(lb)} vs {_e(la)}</th></tr>{''.join(rows)}</table>"


def _nice_step(raw: float) -> float:
    """The round step (1, 2 or 5 times a power of ten) at or above raw."""
    import math
    if raw <= 0:
        return 1.0
    e = 10 ** math.floor(math.log10(raw))
    return next(m * e for m in (1, 2, 5, 10) if m * e >= raw - 1e-12)


def _run_label(r: dict, other: Optional[dict] = None) -> str:
    """A run's name; when both runs of a comparison carry the same name, its start time and short id tell them apart."""
    base = r.get("run_name") or str(r.get("run_id") or "")[:8]
    if other is not None and base == (other.get("run_name") or str(other.get("run_id") or "")[:8]):
        st = str(r.get("started_at") or "")[:19].replace("T", " ")
        base = f"{base} · {st} · #{str(r.get('run_id') or '')[:8]}" if st else f"{base} · #{str(r.get('run_id') or '')[:8]}"
    return base


def _chart(title: str, unit: str, series: list) -> str:
    """series: [(label, colour, [values per second])] -> one inline SVG line chart (no scripts)."""
    pts = [(lab, col, [v for v in vals]) for lab, col, vals in series if vals and any(v is not None for v in vals)]
    if not pts:
        return ""
    W, H, L, B, T, R = 860, 220, 54, 26, 18, 12
    n = max(len(v) for _, _, v in pts)
    top = max((v for _, _, vals in pts for v in vals if v is not None), default=1) or 1
    step = _nice_step(top / 4)                                   # round ticks: 1, 2 or 5 times a power of ten
    hi = step * max(1, -(-top // step))
    X = (lambda i: L + (W - L - R) / 2) if n == 1 else (lambda i: L + (W - L - R) * (i / (n - 1)))
    Y = lambda v: T + (H - T - B) * (1 - v / hi)
    fmt = "{:,.0f}" if step >= 1 else "{:,.2f}"
    ticks = [step * k for k in range(int(round(hi / step)) + 1)]
    grid = "".join(f'<line x1="{L}" x2="{W - R}" y1="{Y(t):.1f}" y2="{Y(t):.1f}" stroke="#e5e7eb"/><text x="{L - 6}" y="{Y(t) + 4:.1f}" font-size="10" text-anchor="end" fill="#6b7280">{fmt.format(t)}</text>' for t in ticks)
    xt = "".join(f'<text x="{X(i):.1f}" y="{H - 8}" font-size="10" text-anchor="middle" fill="#6b7280">{i}s</text>' for i in sorted({0, n // 4, n // 2, (3 * n) // 4, n - 1}) if i < n)
    lines, legend = [], []
    for k, (lab, col, vals) in enumerate(pts):
        d, pen = [], False
        for i, v in enumerate(vals):
            if v is None:
                pen = False
                continue
            d.append(f"{'L' if pen else 'M'}{X(i):.1f},{Y(v):.1f}")
            pen = True
        lines.append(f'<path d="{"".join(d)}" fill="none" stroke="{col}" stroke-width="1.8"/>')
        if n <= 30:            # few points (a short run): show each one, a single second would otherwise draw nothing at all
            # the first run as a ring, the others filled: equal values (an identical rerun) then still show both
            mk = (lambda x, y: f'<circle cx="{x:.1f}" cy="{y:.1f}" r="5.5" fill="none" stroke="{col}" stroke-width="2"') if k == 0 else (lambda x, y: f'<circle cx="{x:.1f}" cy="{y:.1f}" r="3" fill="{col}"')
            lines.append("".join(f'{mk(X(i), Y(v))}><title>{_e(lab)}: {v:,.2f} at {i}s</title></circle>' for i, v in enumerate(vals) if v is not None))
        legend.append(f'<span style="color:{col};font-weight:700">&#9632; {_e(lab)}</span>')
    return (f'<h3 style="margin:1rem 0 .2rem;font-size:14px">{_e(title)} <span style="font-weight:400;color:#6b7280">({_e(unit)})</span> &nbsp; {" &nbsp; ".join(legend)}</h3>'
            f'<svg viewBox="0 0 {W} {H}" width="100%" role="img" aria-label="{_e(title)}">{grid}{xt}{"".join(lines)}</svg>')


def charts_html(runs: list) -> str:
    """runs: [(label, colour, timeline)] -> throughput and latency over the run, the runs drawn on top of each other."""
    ser = lambda key: [(lab, col, ((tl or {}).get("series") or {}).get(key) or []) for lab, col, tl in runs]
    out = [_chart("Orders sent per second", "orders/s", ser("sent")), _chart("Responses received per second", "responses/s", ser("recv")),
           _chart("Latency p50", "ms", ser("p50")), _chart("Latency p99", "ms", ser("p99"))]
    body = "".join(x for x in out if x)
    return f"<h2>Charts</h2>{body}" if body else ""


def _run_section(r: dict) -> str:
    v = r["verdict"]
    out = [f'<p><span class="badge {_e(v["state"])}">{_e(v["label"])}</span> &nbsp;{_e(v["explanation"])}</p>']
    if v.get("environment_note"):
        out.append(f'<p class="bad">{_e(v["environment_note"])}</p>')
    if v.get("differs"):
        out.append(f'<p>{_e(v.get("diff_orders"))} order(s) differ from the baseline.</p>')
    if r.get("error"):
        out.append(f'<p class="bad">{_e(r["error"])}</p>')
    out.append(f"<table>{_meta_rows(r)}</table>")
    ex = r["expectations"]
    out.append(f'<h2>Expectations ({ex["total"] - ex["failed"]} of {ex["total"]} hold)</h2>')
    if ex["rules"]:
        out.append("<table><tr><th>Check</th><th>Result</th><th>Detail</th></tr>" + "".join(
            f'<tr><td>{_e(x.get("label") or x.get("id"))}</td><td class="{"ok" if x.get("pass") else "bad"}">{"pass" if x.get("pass") else "FAIL"}</td><td>{_e(x.get("detail"))}</td></tr>'
            for x in sorted(ex["rules"], key=lambda x: bool(x.get("pass")))) + "</table>")
    else:
        out.append('<p class="muted">This scenario has no expectations defined, so only the comparison with a baseline can fail it.</p>')
    out.append("<h2>What the hub answered</h2>")
    out.append("<table><tr><th>Outcome</th><th>Code</th><th>Orders</th></tr>" + "".join(
        f"<tr><td>{_e(o['state'])}</td><td>{_e(o['code'] or '')}</td><td>{_e(o['count'])}</td></tr>" for o in r["outcomes"]) + "</table>")
    if r["cohorts"]:
        out.append("<h2>By order group</h2><table><tr><th>Group</th><th>Orders</th><th>State</th><th>Fills</th><th>Filled qty</th><th>VWAP</th></tr>" + "".join(
            f"<tr><td>{_e(c['name'])}</td><td>{_e(c['orders'])}</td><td>{_e(c['state'] or '')}</td><td>{_e(c['fills'])}</td><td>{_e(c['filled_qty'])}</td><td>{_e(c['vwap'])}</td></tr>" for c in r["cohorts"]) + "</table>")
    return "".join(out)


def _tick(ok) -> str:
    return '<span class="ok">✓</span>' if ok else ('<span class="bad">✗</span>' if ok is False else "")


def _db_name(x: dict) -> str:
    if x.get("label"):
        return str(x["label"])
    if x.get("query"):
        return "query"
    t = f"{x.get('table') or ''}.{x.get('column') or ''}"
    return t + (f" [{x['key']}]" if x.get("key") else "") + (f" where {x['where']}" if x.get("where") else "")


def _matrix_html(mx: Optional[dict]) -> str:
    """Order by order: what was expected of each order (accepted / rejected, response field values, database values) and,
    for every run, whether the order did exactly that."""
    if not mx:
        return ""
    runs = mx["runs"]
    multi = len(runs) > 1
    out = ["<h2>Each order: expected against what happened</h2>"]
    if not any(r.get("judged") for r in runs):
        out.append('<p class="muted">No expected result is set for the orders of this scenario (accepted or rejected, response field values, '
                   'database values), so each order is only shown as it happened. Set them in Design Scenario, Expected results.</p>')
    out.append("<table><tr><th>Run</th><th>Orders with an expectation</th><th>As expected</th><th>Not as expected</th><th>Wrong answer</th>"
               "<th>Wrong response field</th><th>Wrong database value</th><th>No response</th></tr>"
               + "".join(f"<tr><td>{_e(r['name'] or r['run_id'][:8])}</td><td>{r.get('judged', 0)}</td><td class=\"ok\">{r.get('as_expected', 0)}</td>"
                         f"<td class=\"{'bad' if r.get('not_as_expected') else 'ok'}\">{r.get('not_as_expected', 0)}</td>"
                         f"<td>{r['expected_pass_got_fail'] + r['expected_fail_got_pass']}</td><td>{r.get('field_mismatched_orders', 0)}</td>"
                         f"<td>{r.get('db_failed', 0)}</td><td>{r['no_response']}</td></tr>" for r in runs) + "</table>")
    shown, total = len(mx["orders"]), mx["total"]
    if not total:
        out.append('<p class="ok">No order carries an expectation and the runs agree with each other.</p>' if multi else '<p class="muted">No order carries an expectation.</p>')
    else:
        cn = {c["index"]: (c["name"] or f"group {c['index'] + 1}") for c in mx.get("cohorts") or []}
        head = ("<tr><th>#</th><th>Order</th><th>Expected</th>" + "".join(f"<th>{_e(r['name'] or r['run_id'][:8])}</th>" for r in runs)
                + ("<th>Runs agree</th>" if multi else "") + "</tr>")
        rows = []
        for o in mx["orders"]:
            od = o["order"]
            typ = f"{_e(o.get('order_type') or '')} {_e(o.get('order_type_label') or '')}".strip()
            desc = f"{od['isin']} {od['side']}" + (f" {od['qty']}" if od.get("qty") else "") + (f" {od['otype']}" if od.get("otype") else "") + (f" @ {od['price']}" if od.get("price") is not None else "")
            # the expectation: the outcome, the response field values, the database values (the same for every run)
            c0 = o["cells"][0] if o["cells"] else {"fields": [], "db": []}
            exp = []
            if o["expected"] in ("pass", "fail"):
                exp.append("<b>" + ("accepted" if o["expected"] == "pass" else "rejected") + "</b>")
            exp += [f"{_e(f['msg'])}.{_e(f['field'])} = <b>{_e(f['expected'])}</b>" for f in c0.get("fields") or [] if f.get("expected") is not None]
            exp += [f"{_e(_db_name(x))} = <b>{_e(x['expected'])}</b>" for x in c0.get("db") or []]
            cells = ""
            for c in o["cells"]:
                verdict = ('<span class="badge pass">As expected</span>' if c["match"] else '<span class="badge fail">Not as expected</span>' if c["match"] is False else "")
                ans = f"{_e(c['kind'])}{(' ' + format(c['code'], '04d')) if c.get('code') else ''}"
                lines = [f"Answer: {ans} {_tick(c.get('outcome_ok'))}"]
                lines += [f"{_e(f['msg'])}.{_e(f['field'])}: <b>{_e('(none)' if f['actual'] is None else f['actual'])}</b> {_tick(f['ok'])}" for f in c.get("fields") or [] if f.get("expected") is not None]
                lines += [f"{_e(_db_name(x))}: <b>{_e(x['actual'])}</b> {_tick(x['ok'])}" for x in c.get("db") or []]
                cls = "bad" if c["match"] is False else ""
                cells += f'<td class="{cls}" style="text-align:left">{verdict}<br>' + "<br>".join(f"<small>{ln}</small>" for ln in lines) + "</td>"
            # the runs agree when every run got the same answer (and code) and the same verdict; field values that change on every
            # run (sequence numbers, times) do not count here, the verdict already says whether an expected value was met
            same = len({(c["kind"], c.get("code"), c["match"]) for c in o["cells"]}) == 1
            agree = ("<td>" + ('<span class="ok">yes</span>' if same else '<span class="bad">no</span>') + "</td>") if multi else ""
            rows.append(f"<tr><td>{o['position'] + 1}</td><td style=\"text-align:left\">{typ}<br><small>{_e(desc)}</small><br><small class=\"muted\">{_e(cn.get(o['cohort'], o['cohort'] + 1))}</small></td>"
                        f"<td style=\"text-align:left\">{'<br>'.join(exp) or '<span class=muted>nothing set</span>'}</td>{cells}{agree}</tr>")
        out.append(f"<p><b>{total}</b> order(s) listed" + (f"; the first {shown} are shown." if shown < total else ".") + "</p>")
        out.append("<table>" + head + "".join(rows) + "</table>")
    for r in runs:                                    # database values read at the end of the run (not tied to one order)
        if r.get("end_db"):
            out.append(f"<h2>Database values at the end: {_e(r['name'] or r['run_id'][:8])}</h2><table><tr><th>Value</th><th>Expected</th><th>Actual</th><th></th></tr>"
                       + "".join(f"<tr><td style=\"text-align:left\">{_e(_db_name(x))}</td><td>{_e(x['expected'])}</td><td>{_e(x['actual'])}</td><td>{_tick(x['ok'])}</td></tr>" for x in r["end_db"]) + "</table>")
    return "".join(out)


def _ex(f: dict) -> str:
    return ", ".join(str(e["position"] + 1) + ": " + str(e["actual"]) for e in f["examples"])


def _extras_html(rep: dict) -> str:
    """Expected response field values per run, and the expected database values that were checked after the run."""
    out = []
    for r in (rep.get("matrix") or {}).get("runs") or []:
        fs = r.get("field_stats") or []
        if not fs:
            continue
        out.append(f"<h2>Expected response field values: {_e(r['name'] or r['run_id'])}</h2><table><tr><th>Order type</th><th>Response</th><th>Field</th><th>Expected</th><th>Checked</th><th>Differ</th><th>First differences (order: actual value)</th></tr>"
                   + "".join(f"<tr><td>{_e(f.get('order_type') or 'this order')}</td><td>{_e(f['msg'])}</td><td>{_e(f['field'])}</td><td>{_e(f['expected'])}</td><td>{f['checked']}</td>"
                             f"<td class=\"{'bad' if f['mismatched'] else 'ok'}\">{f['mismatched']}</td><td>{_e(_ex(f))}</td></tr>" for f in fs) + "</table>")
    for d in rep.get("db") or []:
        out.append(f"<h2>Expected database values: {_e(d.get('run'))}</h2><p class=\"muted\">Read from the database at {_e(d.get('at'))} by {_e(d.get('by'))}.</p>"
                   "<table><tr><th>When</th><th>Table</th><th>Column</th><th>Key</th><th>Expected</th><th>Actual</th><th>Result</th></tr>"
                   + "".join(f"<tr><td>{('after order ' + str(x['after_order'])) if x.get('after_order') else 'end of run'}</td><td>{_e(x.get('table') or 'own query')}</td><td>{_e(x.get('column') or x.get('query') or '')}</td><td>{_e((x['key_column'] + ' = ' + str(x['key_value'])) if x.get('key_column') else '—')}</td><td>{_e(x['expected'])}</td>"
                             f"<td>{_e(x['error'] or ', '.join(x['actual']) or '—')}</td><td class=\"{'ok' if x['result'] == 'pass' else 'bad'}\">{_e(x['result'])}</td></tr>" for x in d.get("results") or []) + "</table>")
    return "".join(out)


def _sectionize(inner: str) -> str:
    """Every <h2> and what follows it becomes one card; what comes before the first <h2> is the summary card."""
    parts = re.split(r"(?=<h2>)", inner)
    return "".join(f'<section class="card">{x}</section>' for x in parts if x.strip())


def _kpis(rep: Dict[str, Any]) -> str:
    tl = (rep.get("tl") or {})
    def stat(t, *keys):
        v = (t or {}).get("stats") or {}
        for k in keys:
            v = v.get(k) if isinstance(v, dict) else None
        return v
    def tile(label, value):
        return f'<div class="kpi"><b>{_e(value)}</b><span>{_e(label)}</span></div>' if value not in (None, "") else ""
    num = lambda v, f="{:,.0f}": "—" if v is None else f.format(v)
    if rep.get("campaign"):
        r = rep["campaign"]["results"]
        ok = sum(1 for x in r if x.get("state") in ("pass", "no_baseline"))
        return "".join([tile("Scenarios", len(rep["campaign"]["suite"])), tile("As expected", ok), tile("Need a look", len(r) - ok),
                        tile("Total time (s)", num(sum(float(x.get('seconds') or 0) for x in r), "{:,.1f}"))])
    if "a" in rep and "b" in rep:
        return "".join([tile("Result", "Identical" if rep.get("identical") else "Different"), tile("Orders handled differently", rep.get("diff_orders") if not rep.get("identical") else 0),
                        tile("A · latency p99 (ms)", num(stat(tl.get("a"), "latency_ms", "p99"), "{:,.2f}")), tile("B · latency p99 (ms)", num(stat(tl.get("b"), "latency_ms", "p99"), "{:,.2f}")),
                        tile("A · orders sent", num(stat(tl.get("a"), "sent"))), tile("B · orders sent", num(stat(tl.get("b"), "sent")))])
    if rep.get("multi"):
        return tile("Runs compared", len(rep.get("rows") or []) + (1 if rep.get("base") else 0))
    ex = rep.get("expectations") or {}
    t = tl.get("a")
    return "".join([tile("Orders sent", num(stat(t, "sent") if stat(t, "sent") is not None else rep.get("order_count"))), tile("Responses received", num(stat(t, "received"))),
                    tile("Latency p50 (ms)", num(stat(t, "latency_ms", "p50"), "{:,.2f}")), tile("Latency p99 (ms)", num(stat(t, "latency_ms", "p99"), "{:,.2f}")),
                    tile("Checks that hold", f"{ex.get('total', 0) - ex.get('failed', 0)} / {ex.get('total', 0)}" if ex.get("total") else None), tile("Duration (s)", num(stat(t, "duration_s")))])


def _page(rep: Dict[str, Any], content: str) -> str:
    if rep.get("campaign"):
        c = rep["campaign"]
        bad = sum(1 for x in c["results"] if x.get("state") not in ("pass", "no_baseline"))
        state, label = ("pass", "ALL AS EXPECTED") if c.get("status") == "done" and not bad else (("review", f"{bad} NEED A LOOK") if bad else ("no_baseline", str(c.get("status", "")).upper()))
        kicker, sub = "List run", _e(" · ".join(x for x in (c.get("build_label"), c.get("hub_name") or "simulator") if x))
    elif "a" in rep and "b" in rep:
        state, label = ("pass", "IDENTICAL") if rep.get("identical") else ("review", "DIFFERENT")
        kicker, sub = "Comparison report", f"{_e(_run_label(rep['a'], rep['b']))}  vs  {_e(_run_label(rep['b'], rep['a']))}"
    elif rep.get("multi"):
        state, label, kicker, sub = "no_baseline", "COMPARISON", "Runs report", ""
    else:
        v = rep.get("verdict") or {}
        state, label, kicker, sub = v.get("state", "no_baseline"), v.get("label", ""), "Test report", _e(rep.get("run_name") or "")
    badge = f'<span class="badge {_e(state)}">{_e(label)}</span>' if label else ""
    return (f'<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{_e(rep["title"])}</title><style>{_CSS}</style></head><body>'
            f'<header class="hero"><div class="wrap"><div><div class="kicker">{kicker}</div><h1>{_e(rep["title"])}</h1>' + (f'<div class="sub">{sub}</div>' if sub else "") + f'</div>{badge}</div></header>'
            f'<main class="wrap"><div class="kpis">{_kpis(rep)}</div>{content}<footer>Generated by Market Simulator</footer></main></body></html>')


def render_html(rep: Dict[str, Any]) -> str:
    body = [f"<h1>{_e(rep['title'])}</h1>"]
    if rep.get("multi"):
        bs = rep.get("base")
        body.append("<p>" + (f"Base run: <b>{_e(bs['name'] or bs['run_id'])}</b> ({_e(bs['scenario'])}, hub {_e(bs['hub'])})" if bs else "No base run: results are listed side by side.") + "</p>")
        head = "<tr><th>Run</th><th>Scenario</th><th>Hub</th><th>Verdict</th><th>Checks failed</th><th>Orders differing from base</th><th>p50 ms</th><th>p99 ms</th><th>Seconds</th></tr>"
        allrows = ([dict(bs, _base=True)] if bs else []) + rep["rows"]
        body.append("<table>" + head + "".join(
            f"<tr><td>{'<b>base</b> ' if r.get('_base') else ''}{_e(r['name'] or r['run_id'])}</td><td>{_e(r['scenario'])}</td><td>{_e(r['hub'])}</td>"
            f"<td><span class=\"badge {_e(r['state'])}\">{_e(r['verdict'])}</span></td><td>{r['failed_checks']} / {r['checks']}</td>"
            f"<td>{'—' if r.get('_base') or r.get('diff_orders') is None else _e(r['diff_orders'])}</td><td>{_e(r['p50_ms'])}</td><td>{_e(r['p99_ms'])}</td><td>{_e(r['seconds'])}</td></tr>"
            for r in allrows) + "</table>")
        for r in allrows:
            body.append(f"<h2>{_e(r['name'] or r['run_id'])}</h2><table><tr><th>Outcome</th><th>Code</th><th>Orders</th></tr>" + "".join(
                f"<tr><td>{_e(o['state'])}</td><td>{_e(o['code'] or '')}</td><td>{_e(o['count'])}</td></tr>" for o in r["outcomes"]) + "</table>")
    elif "a" in rep:
        a, b = rep["a"], rep["b"]
        body.append(f'<p>Run A: <b>{_e(_run_label(a, b))}</b> ({_e(a["verdict"]["label"])}) &nbsp; Run B: <b>{_e(_run_label(b, a))}</b> ({_e(b["verdict"]["label"])})</p>')
        body.append(f'<p><span class="badge {"pass" if rep.get("identical") else "review"}">{"IDENTICAL" if rep.get("identical") else "DIFFERENT"}</span> &nbsp;'
                    + ("Both runs produced exactly the same result for every order." if rep.get("identical") else f"{_e(rep.get('diff_orders'))} order(s) were handled differently.") + "</p>")
        if rep["outcome_deltas"]:
            body.append("<h2>Outcome counts, A to B</h2><table><tr><th>Outcome</th><th>Code</th><th>A</th><th>B</th><th>Change</th></tr>" + "".join(
                f"<tr><td>{_e(d['state'])}</td><td>{_e(d['code'] or '')}</td><td>{d['a']}</td><td>{d['b']}</td><td class=\"{'bad' if d['delta'] else ''}\">{d['delta']:+d}</td></tr>" for d in rep["outcome_deltas"]) + "</table>")
        sig = [c for c in rep["classes"] if c.get("kind") != "field"]
        fl = [c for c in rep["classes"] if c.get("kind") == "field"]
        if sig:
            body.append("<h2>Orders answered differently</h2><table><tr><th>What changed</th><th>Orders</th><th>Examples (order: A to B)</th></tr>" + "".join(
                f"<tr><td>{_e(c['description'])}</td><td>{c['count']}</td><td>{_e(', '.join(str(e['pos'] + 1) for e in c['examples']))}</td></tr>" for c in sig) + "</table>")
        if fl:
            body.append("<h2>Response fields that differ" + (" (the fields you selected)" if rep.get("fields_limited") else "") + "</h2><table><tr><th>Response</th><th>Field</th><th>Orders</th><th>A</th><th>B</th><th>Examples (order)</th></tr>" + "".join(
                f"<tr><td>{_e(c['key'].split('|')[1])}</td><td><b>{_e(c['key'].split('|')[2])}</b></td><td>{c['count']}</td>"
                f"<td class=\"ok\">{_e((c.get('top_values') or [{}])[0].get('from', ''))}</td><td class=\"bad\">{_e((c.get('top_values') or [{}])[0].get('to', ''))}</td>"
                f"<td>{_e(', '.join(str(e['pos'] + 1) for e in c['examples']))}</td></tr>" for c in fl) + "</table>")
        elif rep.get("fields_limited"):
            body.append('<p class="ok">The response fields you selected are identical in both runs.</p>')
        if rep.get("db_compare"):
            body.append("<h2>Database values, A against B</h2><table><tr><th>When</th><th>Table</th><th>Column</th><th>Key</th><th>Expected</th><th>A</th><th>B</th><th></th></tr>" + "".join(
                f"<tr><td>{('after order ' + str(x['after_order'])) if x.get('after_order') else 'end of run'}</td><td>{_e(x.get('table') or x.get('label') or 'own query')}</td><td>{_e(x.get('column') or '')}</td><td>{_e(x.get('key_value') or '')}</td>"
                f"<td>{_e(x.get('expected') or '')}</td><td class=\"{'ok' if x['a_result'] == 'pass' else ('bad' if x['a_result'] else '')}\">{_e('not read' if x['a'] is None else x['a'])}</td>"
                f"<td class=\"{'ok' if x['b_result'] == 'pass' else ('bad' if x['b_result'] else '')}\">{_e('not read' if x['b'] is None else x['b'])}</td>"
                f"<td class=\"{'ok' if x['same'] else 'bad'}\">{'same' if x['same'] else 'differs'}</td></tr>" for x in rep["db_compare"]) + "</table>")
            body.append("<h2>Kinds of difference</h2><pre style='white-space:pre-wrap'>" + _e(__import__("json").dumps(rep["classes"], default=str, indent=1)[:6000]) + "</pre>")
        tl = rep.get("tl") or {}
        body.append(metrics_html(tl.get("a"), tl.get("b"), "A", "B"))
        body.append(charts_html([(f"A: {_run_label(a, b)}", "#2563eb", tl.get("a")), (f"B: {_run_label(b, a)}", "#ea580c", tl.get("b"))]))
        body.append("<h2>Run A</h2>" + _run_section(a) + "<h2>Run B</h2>" + _run_section(b))
    else:
        body.append(_run_section(rep))
        tl = (rep.get("tl") or {}).get("a")
        if tl:
            body.append(charts_html([(rep.get("run_name") or rep.get("run_id") or "run", "#2563eb", tl)]))
    inner = "".join(body) + _matrix_html(rep.get("matrix")) + _extras_html(rep)
    inner = re.sub(r"^<h1>.*?</h1>", "", inner, count=1, flags=re.S)
    return _page(rep, _sectionize(inner))


def render_campaign_html(c: Dict[str, Any]) -> str:
    """One page for a list run (Run in order): a card per scenario with its verdict, the expectations that failed, the orders handled differently and the time."""
    suite, results = c.get("suite") or [], c.get("results") or []
    rows = []
    for i, sc in enumerate(suite):
        r = results[i] if i < len(results) else {}
        ex = r.get("expectations") or {}
        st = r.get("state") or ("running" if c.get("current_index") == i and c.get("status") == "running" else "—")
        cls = _e(st) if st in ("pass", "fail", "review", "no_baseline", "error", "incomplete") else "no_baseline"
        rows.append(f"<tr><td>{i + 1}</td><td>{_e(sc.get('name'))}</td><td><span class=\"badge {cls}\">{_e(str(st).upper())}</span></td>"
                    f"<td>{_e(ex.get('failed', '—'))}</td><td>{_e(r.get('diff_orders', '—'))}</td><td>{_e(r.get('seconds', '—'))}</td></tr>")
    body = ("<h2>Scenarios, in the order they were sent</h2><table><tr><th>#</th><th>Scenario</th><th>Verdict</th><th>Expectations failed</th><th>Orders handled differently</th><th>Seconds</th></tr>"
            + "".join(rows) + "</table>")
    if c.get("error"):
        body += f"<h2>Error</h2><pre>{_e(c['error'])}</pre>"
    rep = {"title": f"List run: {c.get('name', '')}", "campaign": {"results": results, "suite": suite, "status": c.get("status"), "build_label": c.get("build_label"), "hub_name": c.get("hub_name")}}
    return _page(rep, _sectionize(body))
