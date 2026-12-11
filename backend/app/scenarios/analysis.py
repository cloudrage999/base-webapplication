"""Post-run analysis: grade evidence, evaluate expectations, compare with the baseline, decide the verdict.

Runs after the run, never on the receive path.  ``analyze_run`` is a coroutine over a Store so the very same
code runs in the API process (CPU parts pushed to threads) or in a worker process of cpu_pool that opens its own
DB connection (``analyze_in_process``) -- the event loop of a serving backend is not blocked either way.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from collections import OrderedDict
from datetime import date, datetime, timezone
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np

from . import engine as E
from .engine import Grade, Grader, OrderTable, Policy
from .evidence import decode_chunk
from .fields import RT_NAME, canon, display_value, field_span, parse_expected
from .store import Store
from . import perf

logger = logging.getLogger(__name__)

GRADE_CHUNK = 32 * 1024 * 1024
MAX_DIFF_POSITIONS = 200_000


# ---------------------------------------------------------------------------------------------------------
# version context (orders as columns + rules + policy), cached per process

class VersionCtx:
    def __init__(self, sid: int, version: int, spec: dict, messages: List[str], orders_hash: str):
        self.sid, self.version, self.spec, self.messages, self.orders_hash = sid, version, spec, messages, orders_hash
        sizes = [int(c["count"]) for c in spec.get("cohorts", [])]
        self.table = OrderTable.from_messages(messages, sizes)
        self.policy = Policy(spec.get("policy") or {})
        self.rules: List[dict] = list(spec.get("rules") or [])
        self.options: dict = dict(spec.get("options") or {})
        self.expected: Optional[dict] = None
        self.apply_expected(None)

    def apply_expected(self, doc: Optional[dict]) -> None:
        try:
            self._apply_expected(doc)
        except Exception:                      # an odd stored document must never stop grading: fall back to the plain policy
            logger.exception("expected document ignored while grading")
            self.expected = None
            self.policy = Policy(self.spec.get("policy") or {})

    def _apply_expected(self, doc: Optional[dict]) -> None:
        """The expected-results document (which order types compare which fields, accept / reject codes ...) feeds the policy, so a change
        regrades on demand (the grade cache is keyed by the policy hash) without a new scenario version."""
        self.expected = doc
        profiles = {rt: {"mode": c["compare"]["mode"], "fields": [f"{f['msg']}.{f['field']}" for f in c["compare"]["fields"]]}
                    for rt, c in ((doc or {}).get("types") or {}).items() if c.get("compare", {}).get("mode") == "selected"}
        pol = Policy(self.spec.get("policy") or {}, profiles)
        if getattr(self, "policy", None) is None or self.policy.hash() != pol.hash():
            self.policy = pol


_CTX: "OrderedDict[tuple, VersionCtx]" = OrderedDict()


async def load_ctx(store: Store, sid: int, version: int) -> VersionCtx:
    key = (sid, version)
    c = _CTX.get(key)
    if c is not None:
        _CTX.move_to_end(key)
        c.apply_expected(await store.get_expected(sid, version))
        return c
    v = await store.get_version(sid, version)
    if v is None:
        raise KeyError(f"scenario {sid} has no version {version}")
    msgs = await store.load_orders(sid, version)
    c = await asyncio.get_running_loop().run_in_executor(None, VersionCtx, sid, version, v["spec"], msgs, v["orders_hash"])
    c.apply_expected(await store.get_expected(sid, version))
    _CTX[key] = c
    while len(_CTX) > 2:
        _CTX.popitem(last=False)
    return c


def forget_ctx(sid: int) -> None:
    for k in [k for k in _CTX if k[0] == sid]:
        _CTX.pop(k, None)


# ---------------------------------------------------------------------------------------------------------
# grade (cached per run + policy)

def _feed_chunk(grader: Grader, blob: bytes) -> None:
    feed = grader.feed
    for pos, _ms, mt, data in decode_chunk(blob):
        feed(pos, mt, data)


async def get_grade(store: Store, run_id: str, ctx: VersionCtx) -> Grade:
    loop = asyncio.get_running_loop()
    kind = f"grade:{ctx.policy.hash()}"
    seqs = await store.chunk_seqs(run_id, kind)
    if seqs:
        blob = b"".join([await store.get_chunk(run_id, kind, s) for s in seqs])
        g = await loop.run_in_executor(None, Grade.from_bytes, blob)
        g.table = ctx.table
        return g
    grader = Grader(ctx.table, ctx.policy)
    async for blob in store.iter_chunks(run_id, "responses"):
        await loop.run_in_executor(None, _feed_chunk, grader, blob)
    g = grader.finish()
    raw = await loop.run_in_executor(None, g.to_bytes)
    for i in range(0, max(len(raw), 1), GRADE_CHUNK):
        await store.put_chunk(run_id, kind, i // GRADE_CHUNK, 0, raw[i:i + GRADE_CHUNK])
    return g


async def collect_rows(store: Store, run_id: str, positions: set) -> Dict[int, List[Tuple[str, str]]]:
    loop = asyncio.get_running_loop()
    out: Dict[int, List[Tuple[str, str]]] = {}

    def scan(blob):
        for pos, _ms, mt, data in decode_chunk(blob):
            if pos in positions:
                out.setdefault(pos, []).append((mt, data))
    async for blob in store.iter_chunks(run_id, "responses"):
        await loop.run_in_executor(None, scan, blob)
    return out


# ---------------------------------------------------------------------------------------------------------
# comparison

async def compare_runs(store: Store, ctx: VersionCtx, base_run: str, run: str, base_grade: Optional[Grade] = None,
                       grade: Optional[Grade] = None, with_classes: bool = True) -> dict:
    bg = base_grade or await get_grade(store, base_run, ctx)
    g = grade or await get_grade(store, run, ctx)
    cmp = E.compare_grades(bg, g)
    pos = cmp.pop("positions")
    cmp["classes"], cmp["classes_truncated"] = [], False
    if pos.size and with_classes:
        use = pos[:MAX_DIFF_POSITIONS]
        cmp["classes_truncated"] = bool(pos.size > use.size)
        s = set(int(p) for p in use)
        a, b = await asyncio.gather(collect_rows(store, base_run, s), collect_rows(store, run, s))
        cmp["classes"] = await asyncio.get_running_loop().run_in_executor(None, E.diff_classes, a, b, sorted(s), ctx.policy, 2000, 5, ctx.table)
    cmp["sample_positions"] = [int(p) for p in pos[:50]]
    return cmp


# ---------------------------------------------------------------------------------------------------------
# verdict

def known_issue_status(ki: Optional[dict], today: Optional[date] = None) -> dict:
    if not ki:
        return {"active": False, "waived": []}
    today = today or datetime.now(timezone.utc).date()
    try:
        exp = date.fromisoformat(str(ki.get("expires", ""))[:10])
    except ValueError:
        return {"active": False, "waived": [], "expired": True, "reference": ki.get("reference")}
    if exp < today:
        return {"active": False, "waived": [], "expired": True, "reference": ki.get("reference"), "expires": str(exp)}
    return {"active": True, "waived": list(ki.get("rules") or []), "reference": ki.get("reference"), "expires": str(exp)}


def make_verdict(rules: Sequence[dict], baseline: Optional[dict], baseline_status: str, cmp: Optional[dict],
                 run: dict, run_probe: dict, base_probe: Optional[dict]) -> dict:
    ki = known_issue_status((baseline or {}).get("known_issue"))
    failed = [r for r in rules if not r["pass"]]
    unwaived = [r for r in failed if r["id"] not in ki["waived"]]
    expected_total = run.get("expected_total")
    complete = expected_total is None or int(run.get("responses") or 0) >= int(expected_total)
    env_clean = True
    env_note = None
    if base_probe and base_probe.get("min_nseq") is not None and run_probe.get("min_nseq") is not None \
            and base_probe["min_nseq"] != run_probe["min_nseq"]:
        env_clean = False
        env_note = (f"first host order number is {run_probe['min_nseq']}, the baseline's was {base_probe['min_nseq']}: "
                    f"the hub was not reset to the same state")
    differs = bool(cmp and not cmp["identical"])
    if run.get("purpose") == "regression" and not complete:
        state = "incomplete"
    elif not env_clean:
        state = "env_not_clean"
    elif unwaived:
        state = "fail"
    elif baseline is None:
        state = "no_baseline"
    elif baseline_status == "stale":
        state = "stale_baseline"
    elif differs:
        state = "review"
    else:
        state = "pass"
    return {"state": state, "expectations": {"total": len(rules), "failed": len(failed), "waived": len(failed) - len(unwaived)},
            "known_issue": ki, "baseline": baseline_status, "baseline_id": baseline["id"] if baseline else None,
            "differs": differs, "diff_orders": cmp["diff_orders"] if cmp else None,
            "complete": complete, "environment_clean": env_clean, "environment_note": env_note}


# ---------------------------------------------------------------------------------------------------------
# the whole analysis of one run

async def analyze_run(store: Store, run_id: str) -> dict:
    run = await store.get_run(run_id)
    if run is None:
        raise KeyError(run_id)
    t0 = time.perf_counter()
    ctx = await load_ctx(store, run["scenario_id"], run["version"])
    loop = asyncio.get_running_loop()
    grade = await get_grade(store, run_id, ctx)
    summary = await loop.run_in_executor(None, E.summarize, grade, ctx.table)
    order_rules = [r for r in ctx.rules if r.get("kind") != "perf"]
    perf_rules = [r for r in ctx.rules if r.get("kind") == "perf"]
    rules = await loop.run_in_executor(None, E.evaluate_rules, grade, ctx.table, order_rules)
    cnames = [c.get("name") or f"burst {i + 1}" for i, c in enumerate(ctx.spec.get("cohorts") or [])]
    exp_data = await store.get_expected(run["scenario_id"], run["version"])
    try:                                   # the hand-set expectations are an extra: a problem in them must not lose the run's grading
        if exp_data:
            exp = E.expected_array(exp_data, ctx.table)
            if exp.any():
                rules = rules + [E.evaluate_expected(grade, ctx.table, exp, exp_data.get("types"))]
        if exp_data and (field_rules(exp_data)[0] or exp_data.get("order_fields")):
            fc = await check_fields(store, run_id, ctx, exp_data)
            if fc["checked"]:
                rules = rules + [fc["rule"]]
    except Exception:
        logger.exception("expected results skipped while grading run %s", run_id[:8])
    if perf_rules:
        unans = int((run.get("timeline") or {}).get("stats", {}).get("unanswered", 0) or 0) if run.get("timeline") else None
        rules = rules + perf.evaluate(perf_rules, run.get("timeline"), cnames, unans)
    baseline = await store.active_baseline(run["scenario_id"]) if run["purpose"] != "certify" else None
    cmp, base_status, base_probe = None, "none", None
    if baseline and baseline["run_id"] != run_id:
        bver = await store.get_version(run["scenario_id"], baseline["version"])
        if bver and bver["orders_hash"] == ctx.orders_hash:
            bgrade = await get_grade(store, baseline["run_id"], ctx)
            base_probe = bgrade.meta.get("probe")
            cmp = await compare_runs(store, ctx, baseline["run_id"], run_id, bgrade, grade)
            base_status = "same" if cmp["identical"] else "differs"
        else:
            base_status = "stale"
    elif baseline:
        base_status = "same"
    verdict = make_verdict(rules, baseline, base_status, cmp, run, grade.meta.get("probe") or {}, base_probe)
    verdict["cohorts"] = perf.cohort_states(rules, cnames, (verdict.get("known_issue") or {}).get("waived") or [])
    verdict["bursts"] = perf.burst_table(run.get("timeline"), cnames, [int(c["count"]) for c in ctx.spec.get("cohorts") or []])
    summary["analysis_seconds"] = round(time.perf_counter() - t0, 2)
    return {"summary": summary, "rule_results": rules, "verdict": verdict, "comparison": cmp}


# ---------------------------------------------------------------------------------------------------------
# learn-from-run: proposals the user can tick

def propose_rules(grade: Grade, table: OrderTable) -> List[dict]:
    """Expectations suggested by what was observed.  Nothing is applied automatically."""
    out: List[dict] = []
    keys = grade.outcome_keys(table)
    for ci, sz in enumerate(table.cohort_sizes):
        m = table.cohort == ci
        if not sz:
            continue
        k, c = np.unique(keys[m], return_counts=True)
        order = np.argsort(-c)
        top, topn = int(k[order[0]]), int(c[order[0]])
        sname, code = E.STATE_NAMES[top // 1_000_000], top % 1_000_000
        pct = 100.0 * topn / sz
        base = {"cohort": ci, "state": sname}
        if sname == "rejected":
            base["code"] = f"{code:06d}"
        if topn == sz:
            out.append({**base, "kind": "state", "min_pct": 100, "max_pct": 100, "label": f"cohort {ci + 1}: every order {sname}" + (f" with code {base['code']}" if "code" in base else ""),
                        "evidence": f"observed {sz}/{sz}", "recommended": True})
        else:
            out.append({**base, "kind": "state", "min_pct": float(int(pct)), "max_pct": 100, "label": f"cohort {ci + 1}: at least {int(pct)}% {sname}",
                        "evidence": f"observed {pct:.2f}% ({topn}/{sz})", "recommended": pct >= 95})
        for kk, cc in zip(k.tolist(), c.tolist()):
            sn = E.STATE_NAMES[kk // 1_000_000]
            r = {"cohort": ci, "kind": "count", "state": sn, "count": int(cc)}
            if sn == "rejected":
                r["code"] = f"{kk % 1_000_000:06d}"
            r["label"] = f"cohort {ci + 1}: exactly {cc} {sn}" + (f" code {r['code']}" if "code" in r else "")
            r["evidence"] = "exact count on a clean hub"
            r["recommended"] = False
            out.append(r)
    n_acc = int((grade.acc > 0).sum())
    if n_acc and not (grade.echo > 0).any():
        out.append({"kind": "echo", "fields": ["qty", "side", "isin"], "label": "0172 echoes quantity, side and instrument", "evidence": f"held for {n_acc} accepted orders", "recommended": True})
    if (grade.execq > 0).any() and not (grade.execq > table.qty).any():
        out.append({"kind": "fill_qty", "label": "summed fills never exceed the order quantity", "evidence": "held in this run", "recommended": True})
    if (grade.execq > 0).any() and not (grade.fillv > 0).any():
        out.append({"kind": "fill_price", "label": "no fill priced outside the limit", "evidence": "held in this run", "recommended": True})
    for i, r in enumerate(out):
        r["id"] = f"p{i + 1}"
    return out


def propose_policy(classes: Sequence[dict]) -> List[dict]:
    """Fields that differed between two runs of the same orders on clean hubs are candidates to ignore."""
    out = []
    for c in classes:
        if c["kind"] == "field":
            _, mt, name = c["key"].split("|")
            out.append({"field": f"{mt}.{name}", "mode": "ignore", "orders": c["count"], "examples": c["examples"][:3],
                        "reason": f"{c['count']} orders differ in {mt} {name} between two runs on clean hubs"})
    return out


# ---------------------------------------------------------------------------------------------------------
# worker-process entry point

def _analyze_in_process(db_url: str, run_id: str) -> str:
    from sqlalchemy.ext.asyncio import create_async_engine
    from sqlalchemy.pool import NullPool

    async def go():
        eng = create_async_engine(db_url, poolclass=NullPool)
        try:
            return await analyze_run(Store(eng), run_id)
        finally:
            await eng.dispose()
    return json.dumps(asyncio.run(go()), default=_json_default)


def _json_default(o):
    if isinstance(o, (np.integer,)):
        return int(o)
    if isinstance(o, (np.floating,)):
        return float(o)
    if isinstance(o, np.ndarray):
        return o.tolist()
    if isinstance(o, (set, frozenset)):
        return sorted(o)
    raise TypeError(type(o))


# ---------------------------------------------------------------------------------------------------------
# expected values of response fields (per order type, and per single order)

def field_rules(doc: Optional[dict]):
    """-> ({order type code: {response msg: [(field, expected text)]}}, {position: [(msg, field, value)]}) -- only entries that carry an expected value."""
    by_type: Dict[int, Dict[str, list]] = {}
    for rt, cfg in ((doc or {}).get("types") or {}).items():
        for f in (cfg.get("compare") or {}).get("fields") or []:
            if f.get("expected") is not None:
                by_type.setdefault(E.RT_CODE[rt], {}).setdefault(f["msg"], []).append((f["field"], f["expected"]))
    per_order: Dict[int, list] = {}
    for k, items in ((doc or {}).get("order_fields") or {}).items():
        per_order[int(k)] = [(f["msg"], f["field"], f["value"]) for f in items]
    return by_type, per_order


def _scan_fields(blobs: List[bytes], table: OrderTable, by_type: dict, per_order: dict, limit: int) -> dict:
    n = table.n
    bad = np.zeros(n, bool)
    stats: Dict[tuple, dict] = {}
    seen: Dict[int, set] = {p: set() for p in per_order}
    orders: Dict[int, list] = {}
    checked = 0

    def judge(pos, rt, mt, data, field, want):
        nonlocal checked
        sp = field_span(mt, field)
        if sp is None:
            return
        a, b, kind = sp
        actual = canon(kind, data[a:b])
        exp = parse_expected(kind, want)
        st = stats.setdefault((rt, mt, field), {"order_type": rt or None, "msg": mt, "field": field, "expected": want, "checked": 0, "mismatched": 0, "examples": []})
        st["checked"] += 1
        checked += 1
        if actual != exp:
            st["mismatched"] += 1
            bad[pos] = True
            if len(st["examples"]) < 5:
                st["examples"].append({"position": pos, "actual": display_value(kind, actual)})
            if len(orders) < limit or pos in orders:
                orders.setdefault(pos, []).append({"msg": mt, "field": field, "expected": want, "actual": display_value(kind, actual)})

    for blob in blobs:
        for pos, _ms, mt, data in decode_chunk(blob):
            if pos >= n:
                continue
            rt = RT_NAME[int(table.mtype[pos])]
            for field, want in by_type.get(int(table.mtype[pos]), {}).get(mt, ()):
                judge(pos, rt, mt, data, field, want)
            if pos in per_order:
                seen[pos].add(mt)
                for msg, field, want in per_order[pos]:
                    if msg == mt:
                        judge(pos, "", mt, data, field, want)
    for pos, items in per_order.items():      # the response the person wrote expectations for never arrived
        for msg in {m for m, _, _ in items} - seen[pos]:
            bad[pos] = True
            st = stats.setdefault(("", msg, "(response missing)"), {"order_type": None, "msg": msg, "field": "(response missing)", "expected": f"a {msg} response", "checked": 0, "mismatched": 0, "examples": []})
            st["checked"] += 1
            st["mismatched"] += 1
            checked += 1
            if len(st["examples"]) < 5:
                st["examples"].append({"position": pos, "actual": "no such response"})
            if len(orders) < limit or pos in orders:
                orders.setdefault(pos, []).append({"msg": msg, "field": "(missing)", "expected": f"a {msg} response", "actual": "none arrived"})
    return {"bad": bad, "stats": list(stats.values()), "orders": orders, "checked": checked}


async def check_fields(store: Store, run_id: str, ctx: VersionCtx, doc: Optional[dict], limit: int = 40) -> dict:
    """Do the responses of a run carry the expected field values?  Streams the stored responses once; nothing is kept per response."""
    by_type, per_order = field_rules(doc)
    empty = {"bad": np.zeros(ctx.table.n, bool), "stats": [], "orders": {}, "checked": 0}
    if not by_type and not per_order:
        res = empty
    else:
        blobs = [b async for b in store.iter_chunks(run_id, "responses")]
        res = await asyncio.get_running_loop().run_in_executor(None, _scan_fields, blobs, ctx.table, by_type, per_order, limit)
    nb = int(res["bad"].sum())
    out = {"checked": res["checked"], "mismatched_orders": nb, "bad": res["bad"], "fields": res["stats"],
           "orders": [{"position": p, "items": it} for p, it in sorted(res["orders"].items())]}
    out["rule"] = {"id": "expected-fields", "kind": "expected", "layer": 2, "cohort": None, "label": "Expected response field values", "pass": nb == 0,
                   "checked": res["checked"], "violations": nb, "examples": [int(x) for x in np.flatnonzero(res["bad"])[:8]],
                   "detail": (f"{nb} order(s) carry a response field that is not what was expected" if nb else f"all {res['checked']} checked field values are as expected") if res["checked"] else "no expected field values set"}
    return out
