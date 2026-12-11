"""Scenario service: versions, runs (real hub or built-in simulator), certification, baselines, campaigns."""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import time
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any, Awaitable, Callable, Dict, List, Optional, Sequence

from . import analysis, dbcheck, engine as E, metrics
from .evidence import ACTIVE, RunRecorder, session_key
from .fakehub import SimHub
from .store import Store
from .timeline import Timeline
from . import perf

logger = logging.getLogger(__name__)

MAX_ORDERS = int(os.getenv("SCN_MAX_ORDERS", "2000000"))
KEEP_RUNS = int(os.getenv("SCN_KEEP_RUNS", "500"))
DEFAULT_QUIET_S = float(os.getenv("SCN_QUIET_SECONDS", "3"))
DEFAULT_MAX_WAIT_S = float(os.getenv("SCN_MAX_WAIT_SECONDS", "900"))
RESET_HOOK_URL = os.getenv("SCENARIO_RESET_HOOK_URL", "")      # set by the operator; never taken from a request
INSTANCE = os.getenv("INSTANCE_ID", "") or os.getenv("HOSTNAME", "local")
TARGETS = ("hub", "sim-clean", "sim-mutated")
FINAL = ("done", "error", "cancelled")


def _segments_of(ctx, opts: dict) -> list:
    """[(offset, count, pause_before_s, label)] -- the recorded bursts and pauses when the scenario came from a recording
    (and run option reproduce_timing is not false), else one segment with everything."""
    n = len(ctx.messages)
    segs = (ctx.options or {}).get("segments") or []
    cohorts = ctx.spec.get("cohorts") or []
    if (opts.get("reproduce_timing", True) and len(segs) > 1 and len(segs) == len(cohorts)
            and all(int(a["count"]) == int(c["count"]) for a, c in zip(segs, cohorts)) and sum(int(a["count"]) for a in segs) == n):
        scale = float(opts.get("time_scale", 1.0)) or 1.0
        cap = float(opts.get("max_gap_s", (ctx.options or {}).get("max_gap_s", 120)))
        out, off = [], 0
        for a, c in zip(segs, cohorts):
            out.append((off, int(a["count"]), min(cap, float(a.get("gap_ms", 0)) / 1000.0 / scale), c["name"]))
            off += int(a["count"])
        return out
    return [(0, n, 0.0, "all orders")]


COALESCE_S = 0.015            # orders due within this window of each other leave together
LIVE_BATCH_MAX = 500


def _live_schedule(ctx, opts: dict):
    """Send time (seconds from the first order) of every order for a live market replay, or None when the run is not a live one:
    the scenario carries no order times, or the run asks for 'as fast as possible' (live false / time_scale 0).
    Each gap is divided by the speed, a pause longer than max_gap_s (as played) is shortened to it."""
    z = (ctx.options or {}).get("order_ms_z")
    if not z or opts.get("live") is False:
        return None
    try:
        speed = float(opts.get("time_scale", 1.0))
    except (TypeError, ValueError):
        return None
    if speed <= 0:
        return None
    import numpy as np
    from . import viewdata as VD
    ms = VD.unpack_times(z)
    if len(ms) != len(ctx.messages):
        return None
    cap = float(opts.get("max_gap_s", (ctx.options or {}).get("max_gap_s", 3600))) * 1000.0           # exact gaps, like Market day; only a pause over an hour is shortened
    gaps = np.minimum(np.diff(ms, prepend=ms[0]).astype(float), cap) if len(ms) else ms.astype(float)
    return np.cumsum(gaps) / 1000.0 / speed


class ScnError(Exception):
    def __init__(self, status: int, detail: Any):
        super().__init__(str(detail))
        self.status, self.detail = status, detail


@dataclass
class Deps:
    """Everything that touches the rest of the app, injected so the service is testable on its own."""
    send_bulk: Optional[Callable[..., Awaitable[dict]]] = None      # (user_id, hub, messages, on_prepared) -> {job_id,..}|{error}
    job_status: Optional[Callable[[str], Optional[dict]]] = None
    cancel_job: Optional[Callable[[str], bool]] = None
    session_ready: Optional[Callable[[int, str], bool]] = None
    pause_push: Optional[Callable[[int, str, bool], Awaitable[None]]] = None
    audit: Optional[Callable[..., Any]] = None                       # (user, event_type, detail)
    refdata_hash: Optional[Callable[[int], Awaitable[Optional[str]]]] = None
    hub_addr: Optional[Callable[[int, str], Optional[str]]] = None
    add_tap: Optional[Callable[[int, Any], None]] = None             # (user_id, tap): hub metrics tap (lab accumulator)
    remove_tap: Optional[Callable[[int, Any], None]] = None
    order_records: Optional[Callable[..., Awaitable[Dict[str, str]]]] = None   # (user_id, hub, ids) -> {id: raw 0001 message}
    server_sample: Optional[Callable[[], dict]] = None               # {loop_lag_p99_ms, ...}
    db_url: Optional[str] = None
    redis_fn: Optional[Callable[[], Any]] = None                     # async redis client (job queue)
    pool: Any = None                                                 # ProcessPoolExecutor for grading, or None (threads)


def _hash(obj) -> str:
    return hashlib.sha1(json.dumps(obj, sort_keys=True, default=str).encode(), usedforsecurity=False).hexdigest()


def orders_hash(messages: Sequence[str]) -> str:
    h = hashlib.sha1(usedforsecurity=False)
    for m in messages:
        h.update(("0" * 16 + m[16:]).encode("latin-1", "replace"))
        h.update(b"\n")
    return h.hexdigest()


from .fields import MIN_LEN  # noqa: E402


def validate_messages(msgs: Sequence[str]) -> None:
    for i, m in enumerate(msgs):
        if not isinstance(m, str) or m[16:20] not in MIN_LEN or len(m) < MIN_LEN[m[16:20]] or "\n" in m:
            raise ScnError(400, f"order {i + 1} is not a 0001 / 0002 / 0003 / 0065 order message (type {m[16:20]!r} length {len(m) if isinstance(m, str) else '?'}): "
                                f"scenarios hold order messages only")


def validate_rules(rules: Sequence[dict], ncohorts: int) -> List[dict]:
    out = []
    for i, r in enumerate(rules):
        if r.get("kind") == "perf":
            try:
                r = perf.validate(r)
            except ValueError as e:
                raise ScnError(400, f"rule {i + 1}: {e}")
        elif r.get("kind") not in E.LAYER1_KINDS | E.LAYER2_KINDS:
            raise ScnError(400, f"rule {i + 1}: unknown kind {r.get('kind')!r}")
        if r.get("cohort") is not None and not (0 <= int(r["cohort"]) < ncohorts):
            raise ScnError(400, f"rule {i + 1}: cohort {r['cohort']} does not exist")
        if r["kind"] in ("state", "count") and r.get("state") not in E.STATE_BY_NAME:
            raise ScnError(400, f"rule {i + 1}: state must be one of {', '.join(E.STATE_NAMES)}")
        r = dict(r)
        r.setdefault("id", f"r{i + 1}")
        out.append(r)
    ids = [r["id"] for r in out]
    if len(set(ids)) != len(ids):
        raise ScnError(400, "rule ids must be unique")
    return out


class Service:
    def __init__(self, store: Store, deps: Optional[Deps] = None):
        self.store = store
        self.deps = deps or Deps()
        self._tasks: Dict[str, asyncio.Task] = {}
        self._cancel: Dict[str, bool] = {}
        self.live_tl: Dict[str, Timeline] = {}          # run id -> timeline of a run in progress
        self._waits: Dict[str, Dict[int, float]] = {}     # run id -> {after order (1-based): seconds to wait before its checks}
        self._gates: Dict[str, asyncio.Event] = {}      # run/campaign/certification id -> reset confirmation
        from .capture import CaptureService
        self.capture = CaptureService(self)

    # ------------------------------------------------------------------------------------------------
    # access
    @staticmethod
    def can_view(sc: dict, user: dict) -> bool:
        return user["role"] == "admin" or sc["owner_id"] == user["user_id"] or bool(sc["shared"])

    @staticmethod
    def can_edit(sc: dict, user: dict) -> bool:
        return user["role"] == "admin" or sc["owner_id"] == user["user_id"]

    async def scenario_for(self, sid: int, user: dict, edit: bool = False) -> dict:
        sc = await self.store.get_scenario(sid)
        if sc is None or sc["archived"]:
            raise ScnError(404, "No such scenario")
        if not (self.can_edit(sc, user) if edit else self.can_view(sc, user)):
            raise ScnError(403, "Not your scenario" if edit else "No such scenario")
        return sc

    def _audit(self, user: dict, event: str, detail: str):
        if self.deps.audit:
            try:
                self.deps.audit(user, event, detail)
            except Exception:
                logger.exception("audit failed")

    # ------------------------------------------------------------------------------------------------
    # versions
    async def create_version(self, sc: dict, user: dict, cohorts: List[dict], rules: Optional[list], policy: Optional[dict],
                             options: Optional[dict], note: str = "") -> int:
        """cohorts: [{name, messages | null (keep from the current version), recipe, seed, source, notes}].
        Orders are frozen with their recipe; a version whose orders did not change shares the blob."""
        cur = None
        if sc["current_version"]:
            cur = await self.store.get_version(sc["id"], sc["current_version"])
        prev_cohorts = (cur["spec"]["cohorts"] if cur else [])
        if not cohorts:
            raise ScnError(400, "A scenario needs at least one cohort")
        keep_all = all(c.get("messages") is None for c in cohorts) and cur is not None and len(cohorts) == len(prev_cohorts)
        spec_cohorts, msgs = [], []
        if keep_all:                                  # nothing to load: the new version reuses the stored orders as they are
            for c, p in zip(cohorts, prev_cohorts):
                spec_cohorts.append({**{k: p.get(k) for k in ("count", "recipe", "seed", "source")}, "name": c.get("name") or p["name"], "notes": c.get("notes", p.get("notes", ""))})
            msgs = None
            total = sum(int(p["count"]) for p in prev_cohorts)
        else:
            prev_msgs = None
            for i, c in enumerate(cohorts):
                m = c.get("messages")
                if m is None:                       # keep this cohort's orders from the previous version by index
                    src = c.get("keep_index", i)
                    if cur is None or not (0 <= src < len(prev_cohorts)):
                        raise ScnError(400, f"cohort {i + 1} has no orders")
                    if prev_msgs is None:
                        prev_msgs = await self.store.load_orders(sc["id"], sc["current_version"])
                    o = sum(int(p["count"]) for p in prev_cohorts[:src])
                    m = prev_msgs[o:o + int(prev_cohorts[src]["count"])]
                validate_messages(m)
                if not m:
                    raise ScnError(400, f"cohort {i + 1} is empty")
                spec_cohorts.append({"name": (c.get("name") or f"Cohort {i + 1}")[:80], "count": len(m), "recipe": c.get("recipe"),
                                     "seed": c.get("seed"), "source": c.get("source", "manual"), "notes": c.get("notes", "")})
                msgs.extend(m)
            total = len(msgs)
        if total > MAX_ORDERS:
            raise ScnError(413, f"A scenario holds at most {MAX_ORDERS:,} orders (SCN_MAX_ORDERS)")
        rules_v = validate_rules(rules if rules is not None else (cur["spec"].get("rules", []) if cur else []), len(spec_cohorts))
        policy_v = policy if policy is not None else (cur["spec"].get("policy", {}) if cur else {})
        try:
            E.Policy(policy_v)
        except Exception as e:
            raise ScnError(400, f"invalid field policy: {e}")
        options_v = options if options is not None else (cur["spec"].get("options", {}) if cur else {})
        spec = {"cohorts": spec_cohorts, "rules": rules_v, "policy": policy_v, "options": options_v}
        if msgs is None:
            oh = cur["orders_hash"]
        else:
            oh = await asyncio.get_running_loop().run_in_executor(None, orders_hash, msgs)
        if cur and cur["orders_hash"] == oh and msgs is not None:
            msgs = None                              # orders identical to the current version: share its blob
        v = await self.store.add_version(sc["id"], spec, msgs, total, _hash(spec), oh, note, user["username"])
        analysis.forget_ctx(sc["id"])
        return v

    # ------------------------------------------------------------------------------------------------
    # runs
    async def start_run(self, user: dict, sc: dict, version: Optional[int], target: str, hub_name: Optional[str],
                        build_label: str, purpose: str = "design", options: Optional[dict] = None,
                        campaign_id: Optional[int] = None, certify_group: Optional[str] = None,
                        expected_total: Optional[int] = None, await_done: bool = False, name: str = "", description: str = "",
                        repeat_group: Optional[str] = None) -> dict:
        if target not in TARGETS:
            raise ScnError(400, f"target must be one of {', '.join(TARGETS)}")
        if purpose not in ("design", "regression", "certify"):
            raise ScnError(400, "purpose must be design, regression or certify")
        version = version or sc["current_version"]
        if not version:
            raise ScnError(400, "This scenario has no version yet")
        ver = await self.store.get_version(sc["id"], version)
        if ver is None:
            raise ScnError(404, f"No version {version}")
        if target == "hub":
            if not hub_name:
                raise ScnError(400, "hub_name is required for a run on a hub")
            if not (self.deps.session_ready and self.deps.session_ready(user["user_id"], hub_name)):
                raise ScnError(400, "No active connection to that hub: connect it first (Configuration / Orders)")
            if session_key(user["user_id"], hub_name) in ACTIVE:
                raise ScnError(409, "Another scenario run is already recording on this hub session")
        opts = dict(options or {})
        opts["instance"] = INSTANCE
        rid = str(uuid.uuid4())
        # completion rule (plan 6): regression/certify finish at the expected response count OR after a quiet
        # window; design uses the quiet window only
        if expected_total is None and purpose == "regression":
            b = await self.store.active_baseline(sc["id"])
            if b and (b.get("summary") or {}).get("responses") is not None:
                bv = await self.store.get_version(sc["id"], b["version"])
                if bv and bv["orders_hash"] == ver["orders_hash"]:
                    expected_total = int(b["summary"]["responses"])
        env = await self._environment(user, sc, ver, target, hub_name, build_label)
        base_run_id = (options or {}).get("base_run_id") or sc.get("base_run_id")
        await self.store.create_run({"base_run_id": base_run_id, "id": rid, "scenario_id": sc["id"], "version": version, "user_id": user["user_id"], "username": user["username"],
                                     "hub_name": hub_name if target == "hub" else target, "target": target, "build_label": (build_label or "")[:120],
                                     "purpose": purpose, "campaign_id": campaign_id, "certify_group": certify_group, "repeat_group": repeat_group, "status": "queued",
                                     "phase": "queued", "order_count": ver["order_count"], "expected_total": expected_total, "options": opts, "env": env,
                                     "name": name or f"{sc['name']} v{version}", "description": description, "kind": "run"})
        coro = self._execute(rid, user)
        if await_done:
            await coro
        else:
            t = asyncio.get_running_loop().create_task(coro)
            self._tasks[rid] = t
            t.add_done_callback(lambda _t, r=rid: self._tasks.pop(r, None))
        return {"run_id": rid, "version": version, "expected_total": expected_total}

    async def _environment(self, user, sc, ver, target, hub_name, build_label) -> dict:
        env = {"build_label": build_label or "", "target": target, "hub": hub_name if target == "hub" else target,
               "scenario_version": ver["version"], "spec_hash": ver["spec_hash"], "orders_hash": ver["orders_hash"],
               "engine": E.ENGINE_VERSION, "policy_hash": E.Policy((ver["spec"] or {}).get("policy") or {}).hash(), "backend": INSTANCE}
        try:
            env["refdata_hash"] = await self.deps.refdata_hash(user["user_id"]) if self.deps.refdata_hash else None
            if target == "hub" and self.deps.hub_addr:
                a = self.deps.hub_addr(user["user_id"], hub_name)
                env["hub_addr_hash"] = hashlib.sha1(a.encode(), usedforsecurity=False).hexdigest()[:12] if a else None
        except Exception:
            logger.exception("environment fingerprint")
        return env

    async def cancel_run(self, run_id: str) -> bool:
        if run_id in self._tasks:
            self._cancel[run_id] = True
            return True
        return False

    async def _execute(self, rid: str, user: dict) -> None:
        run = await self.store.get_run(rid)
        t0 = time.perf_counter()
        rec: Optional[RunRecorder] = None
        key = None
        paused = False
        metrics.ACTIVE_RUNS.inc()
        try:
            ctx = await analysis.load_ctx(self.store, run["scenario_id"], run["version"])
            await self.store.update_run(rid, status="running", phase="sending")

            async def sink(seq, n, _x, blob):
                await self.store.put_chunk(rid, "responses", seq, n, blob)
                metrics.EVIDENCE_BYTES.inc(len(blob))
            rec = RunRecorder(rid, sink)
            tl = Timeline(self.deps.server_sample)
            self.live_tl[rid] = tl
            sampler = asyncio.get_running_loop().create_task(self._sample_loop(tl))
            try:
                if run["target"] == "hub":
                    key = session_key(run["user_id"], run["hub_name"])
                    if self.deps.add_tap:
                        self.deps.add_tap(run["user_id"], tl)
                    try:
                        paused = await self._run_on_hub(run, ctx, rec, key)
                    finally:
                        if self.deps.remove_tap:
                            self.deps.remove_tap(run["user_id"], tl)
                else:
                    await self._run_on_sim(run, ctx, rec, tl)
            finally:
                sampler.cancel()
                tl.finish()
                self.live_tl.pop(rid, None)
                self.__dict__.get("_waits", {}).pop(rid, None)
                try:
                    await self.store.update_run(rid, timeline=tl.to_doc())
                except Exception:
                    logger.exception("could not store the run timeline")
            await self.store.update_run(rid, phase="analyzing")
            info = await rec.close()
            metrics.RECORDED.inc(info["responses"])
            await self.store.update_run(rid, responses=info["responses"], blocks=[list(b) for b in info["blocks"]][:2000],
                                        evidence_bytes=info["bytes"], evidence_chunks=info["chunks"])
            res = await self._analyze(rid)
            await self.store.update_run(rid, status="done", phase="done", summary=res["summary"], rule_results=res["rule_results"],
                                        verdict={**res["verdict"], "comparison": _slim_cmp(res.get("comparison"))}, finished_at=True)
            metrics.ANALYSIS_SECONDS.observe(res["summary"].get("analysis_seconds", 0))
            metrics.RUNS.labels(run["purpose"], res["verdict"]["state"]).inc()
            await self.store.prune_runs(run["scenario_id"], KEEP_RUNS)
        except asyncio.CancelledError:
            await self.store.update_run(rid, status="cancelled", phase="cancelled", finished_at=True)
            raise
        except _Cancelled:
            await self.store.update_run(rid, status="cancelled", phase="cancelled", finished_at=True)
            metrics.RUNS.labels(run["purpose"], "cancelled").inc()
        except Exception as e:
            logger.error("scenario run %s failed: %s", rid, e, exc_info=True)
            try:
                await self.store.update_run(rid, status="error", phase="error", error=str(e)[:2000], finished_at=True)
            except Exception:
                logger.exception("could not record run failure")
            metrics.RUNS.labels(run["purpose"], "error").inc()
        finally:
            metrics.ACTIVE_RUNS.dec()
            metrics.RUN_SECONDS.observe(time.perf_counter() - t0)
            if key and ACTIVE.get(key) is rec:
                ACTIVE.pop(key, None)
            if paused and self.deps.pause_push:
                try:
                    await self.deps.pause_push(run["user_id"], run["hub_name"], False)
                except Exception:
                    logger.exception("resume push")
            self._cancel.pop(rid, None)

    @staticmethod
    async def _sample_loop(tl: Timeline) -> None:
        try:
            while True:
                tl.sample_server()
                await asyncio.sleep(1.0)
        except asyncio.CancelledError:
            pass

    def _cancelled(self, rid: str) -> bool:
        return self._cancel.get(rid, False)

    # -- targets ------------------------------------------------------------------------------------
    async def _run_on_sim(self, run: dict, ctx: "analysis.VersionCtx", rec: RunRecorder, tl: Optional[Timeline] = None) -> None:
        rid, n = run["id"], len(ctx.messages)
        variant = "mutated" if run["target"] == "sim-mutated" else "clean"
        hub = SimHub(variant, start_seq=int((run.get("options") or {}).get("sim_start_seq", 1)))
        base = 7_000_001            # order ids deliberately unlike positions: pairing must go through the block table
        sizes = [int(c["count"]) for c in (ctx.spec.get("cohorts") or [])]
        bounds, acc = [], 0
        for k, sz in enumerate(sizes):          # first position of every burst: the simulator marks them like a hub run does
            bounds.append((acc, k)); acc += sz
        names = [c.get("name") or f"burst {k + 1}" for k, c in enumerate(ctx.spec.get("cohorts") or [])]
        # one batch per burst boundary so every burst starts a batch (and gets its marker), never straddled by a big step
        cuts = sorted({0, n} | {b for b, _ in bounds if b < n} | set(range(0, n, 5000)))
        for start, end in zip(cuts, cuts[1:]):
            if self._cancelled(rid):
                raise _Cancelled()
            ids = [f"{base + start + i:016d}" for i in range(end - start)]
            rec.add_ids(start, ids)
            if tl is not None:
                for b, k in bounds:
                    if b == start:
                        tl.mark("segment" if len(sizes) > 1 else "send", names[k], count=sizes[k])
                tl.on_sent(ids, time.perf_counter_ns())
            items = [(oid, ctx.messages[start + i]) for i, oid in enumerate(ids)]
            for pos, mt, data in hub.respond(items, base_pos=start):
                rec.on_response(f"{base + pos:016d}", mt, data)
                if tl is not None:
                    tl.on_response(f"{base + pos:016d}", mt, data, time.perf_counter_ns())
            await self.store.update_run(rid, sent=start + len(ids))
            await asyncio.sleep(0)

    # -- database values read while the run goes on --------------------------------------------------
    async def _db_plan(self, run: dict) -> dict:
        """{after_order(1-based) or 0 for 'at the end': [entries]} of the expected database values of this run's version."""
        try:
            d = await self.store.get_expected(run["scenario_id"], run["version"])
        except Exception as e:                              # a missing expectation row never stops a run
            logger.warning("scenario run %s: expected database values could not be read: %s", run.get("id"), e)
            return {}
        plan: dict = {}
        for e in (d or {}).get("db") or []:
            plan.setdefault(int(e.get("after_order") or 0), []).append(e)
        # "wait after this order": the run sleeps that long after sending order k (the database needs time to write), THEN reads the values
        waits = {int(k) + 1: float(v) for k, v in ((d or {}).get("waits") or {}).items() if float(v) > 0}
        self.__dict__.setdefault("_waits", {})[run["id"]] = waits
        for k in waits:
            plan.setdefault(k, [])
        return plan

    async def _db_wait_quiet(self, run: dict, rec: RunRecorder, opts: dict) -> None:
        """The responses of the orders just sent have arrived when nothing came for a moment (bounded)."""
        rid = run["id"]
        quiet = min(float(opts.get("quiet_s", DEFAULT_QUIET_S)), 3.0)
        start = time.monotonic()
        mark = time.monotonic()
        while time.monotonic() - start < 15.0:
            if self._cancelled(rid):
                raise _Cancelled()
            if time.monotonic() - max(rec.last_at, mark) >= quiet:
                return
            await asyncio.sleep(0.1)

    async def _sleep_cancellable(self, rid: str, seconds: float) -> None:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if self._cancelled(rid):
                raise _Cancelled()
            await asyncio.sleep(min(0.25, max(0.0, end - time.monotonic())))

    async def _db_checkpoint(self, run: dict, rec: RunRecorder, opts: dict, entries: list, after: int, acc: list) -> float:
        """Reads the expected database values after order `after`. Returns the seconds slept for that order's own wait (the live replay
        moves the rest of its schedule by that much, so the recorded gaps between the next orders stay what they were)."""
        w = (self.__dict__.get("_waits", {}).get(run["id"]) or {}).get(after, 0.0) if after else 0.0
        if w:
            await self._sleep_cancellable(run["id"], w)
        if not entries:
            return w
        if after and not w:
            await self._db_wait_quiet(run, rec, opts)
        try:
            res = await dbcheck.run_checks(run["user_id"], entries)
        except Exception as e:                              # the database being away must not fail the traffic part of the run
            res = {"ok": False, "results": [], "error": f"database check failed: {e}"}
        if res.get("error"):
            acc.append({"after_order": after or None, "error": res["error"]})
            return w
        for r in res["results"]:
            acc.append({**r, "after_order": after or None})
        return w

    async def _db_store(self, run: dict, acc: list) -> None:
        if not acc:
            return
        import datetime as _dt
        results = [r for r in acc if "result" in r]           # a checked value (its own "error" key is None unless that one query failed)
        errs = [r["error"] for r in acc if "result" not in r and r.get("error")]
        man = run.get("manual")
        if isinstance(man, str):
            try:
                man = json.loads(man)
            except ValueError:
                man = None
        res = {"ok": bool(results) and not errs and all(r.get("result") == "pass" for r in results), "results": results,
               "error": errs[0] if errs else None, "at": _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds"), "by": "the run"}
        await self.store.update_run(run["id"], manual={**(man if isinstance(man, dict) else {}), "db_check": res})

    async def _send_paced(self, run: dict, ctx, rec: RunRecorder, sched, tl, plan: Optional[dict] = None, acc: Optional[list] = None) -> int:
        """Live market replay: order i goes out at t0 + sched[i] seconds (the file's own time differences / speed, long pauses capped);
        orders due within COALESCE_S of each other leave as one batch. Returns how many were sent."""
        d, rid = self.deps, run["id"]
        n = len(ctx.messages)
        t0 = time.monotonic()
        i, last_upd, max_lag = 0, 0.0, 0.0
        if tl is not None:
            tl.mark("segment", "live replay", count=n)
        while i < n:
            due = t0 + float(sched[i])
            while True:                                     # cancel-aware wait for the next order's moment
                left = due - time.monotonic()
                if self._cancelled(rid):
                    raise _Cancelled()
                if left <= 0:
                    break
                await asyncio.sleep(min(0.25, left))
            now = time.monotonic()
            j = i + 1
            horizon = now + COALESCE_S - t0
            nxt = min((k for k in (plan or {}) if k > i), default=None)       # a database checkpoint ends a batch
            while j < n and j - i < LIVE_BATCH_MAX and float(sched[j]) <= horizon and (nxt is None or j < nxt):
                j += 1
            max_lag = max(max_lag, now - due)
            res = await d.send_bulk(run["user_id"], run["hub_name"], ctx.messages[i:j], lambda start, ids, _o=i: rec.add_ids(_o + start, ids))
            if "error" in res:
                raise ScnError(409 if res["error"] == "already_running" else 400, f"Could not start sending: {res['error']}")
            job_id = res["job_id"]
            while True:
                job = d.job_status(job_id) or {}
                if self._cancelled(rid):
                    if d.cancel_job:
                        d.cancel_job(job_id)
                    raise _Cancelled()
                if job.get("status") in ("done", "error", "cancelled"):
                    break
                await asyncio.sleep(0.002)
            if job.get("status") != "done":
                raise RuntimeError(f"sending ended with status {job.get('status')}: {job.get('error') or ''}")
            i = j
            if plan and acc is not None and i in plan:
                t0 += await self._db_checkpoint(run, rec, run.get("options") or {}, plan[i], i, acc)
            if time.monotonic() - last_upd > 0.5:
                last_upd = time.monotonic()
                await self.store.update_run(rid, sent=i, responses=rec.count, phase="live replay")
        if max_lag > 0.25:
            logger.warning("live replay %s: sender fell behind the file's schedule by up to %.2fs", rid, max_lag)
        await self.store.update_run(rid, sent=n, responses=rec.count)
        return n

    async def _run_on_hub(self, run: dict, ctx: "analysis.VersionCtx", rec: RunRecorder, key: str) -> bool:
        d, rid = self.deps, run["id"]
        if not d.send_bulk or not d.job_status:
            raise ScnError(500, "Hub runs are not wired in this process")
        opts = run.get("options") or {}
        ACTIVE[key] = rec
        paused = False
        if d.pause_push:
            await d.pause_push(run["user_id"], run["hub_name"], True)   # hubd must not pre-apply responses we want raw
            paused = True
        segs = _segments_of(ctx, opts)
        tl = self.live_tl.get(rid)
        n = len(ctx.messages)
        sent_before, job = 0, {}
        sched = _live_schedule(ctx, opts)
        plan = await self._db_plan(run)
        acc: list = []
        cps = sorted(k for k in plan if 0 < k <= n)
        if sched is not None:
            sent_before = await self._send_paced(run, ctx, rec, sched, tl, {k: plan[k] for k in cps}, acc)
            segs = []
        elif cps:                                           # cut the recorded bursts at the checkpoints; the later piece follows at once
            cut = []
            for off, cnt, gap_s, label in segs:
                a, g = off, gap_s
                for k in [k for k in cps if off < k < off + cnt]:
                    cut.append((a, k - a, g, label)); a, g = k, 0.0
                cut.append((a, off + cnt - a, g, label))
            segs = cut
        for si, (off, cnt, gap_s, label) in enumerate(segs):
            if gap_s > 0:                                  # reproduce the recorded pause between bursts (cancel stays responsive)
                if tl is not None:
                    tl.mark("note", f"pause {gap_s:.1f}s")
                end = time.monotonic() + gap_s
                while time.monotonic() < end:
                    if self._cancelled(rid):
                        raise _Cancelled()
                    await asyncio.sleep(min(0.25, max(0.0, end - time.monotonic())))
            if tl is not None:
                tl.mark("segment" if len(segs) > 1 else "send", label, count=cnt)
            res = await d.send_bulk(run["user_id"], run["hub_name"], ctx.messages[off:off + cnt], lambda start, ids, _o=off: rec.add_ids(_o + start, ids))
            if "error" in res:
                raise ScnError(409 if res["error"] == "already_running" else 400, f"Could not start sending: {res['error']}")
            job_id = res["job_id"]
            last_upd = 0.0
            while True:
                job = d.job_status(job_id) or {}
                if time.monotonic() - last_upd > 0.5:
                    last_upd = time.monotonic()
                    await self.store.update_run(rid, sent=sent_before + int(job.get("sent", 0)), responses=rec.count, phase=job.get("phase") or "sending")
                if self._cancelled(rid):
                    if d.cancel_job:
                        d.cancel_job(job_id)
                    raise _Cancelled()
                if job.get("status") in ("done", "error", "cancelled"):
                    break
                await asyncio.sleep(0.15)
            if job.get("status") != "done":
                raise RuntimeError(f"sending ended with status {job.get('status')}: {job.get('error') or ''}")
            sent_before += int(job.get("sent", cnt))
            if tl is not None and len(segs) > 1:
                tl.mark("send_end", label, count=cnt)
            if off + cnt in plan:
                await self._db_checkpoint(run, rec, opts, plan[off + cnt], off + cnt, acc)
        job = {**job, "sent": sent_before}
        await self.store.update_run(rid, sent=int(job.get("sent", n)), phase="collecting")
        if tl is not None and sched is not None:
            tl.mark("send_end", "last order sent", count=n)
        sent_done = time.monotonic()
        quiet = float(opts.get("quiet_s", ctx.options.get("quiet_s", DEFAULT_QUIET_S)))
        max_wait = float(opts.get("max_wait_s", ctx.options.get("max_wait_s", DEFAULT_MAX_WAIT_S)))
        expected = run.get("expected_total")
        while True:
            now = time.monotonic()
            if self._cancelled(rid):
                raise _Cancelled()
            if expected is not None and rec.count >= expected:
                await asyncio.sleep(0.3)           # let stragglers land so an excess shows up as a difference
                break
            if now - max(rec.last_at, sent_done) >= quiet:
                break
            if now - sent_done >= max_wait:
                logger.warning("scenario run %s: gave up waiting after %.0fs with %d responses", rid, max_wait, rec.count)
                break
            await asyncio.sleep(0.2)
            if int(now) % 2 == 0:
                await self.store.update_run(rid, responses=rec.count)
        await self._db_checkpoint(run, rec, opts, plan.get(0, []) + [e for k, es in plan.items() if k > n for e in es], 0, acc)   # "at the end" (and checkpoints past the last order)
        await self._db_store(run, acc)
        return paused

    # -- analysis ------------------------------------------------------------------------------------
    async def _analyze(self, rid: str) -> dict:
        loop = asyncio.get_running_loop()
        if os.getenv("SCN_GRADE_MODE", "process") == "queue" and self.deps.redis_fn and self.deps.db_url:
            try:
                from . import jobqueue
                rc = self.deps.redis_fn()
                if rc is not None and await jobqueue.workers_alive(rc):
                    return json.loads(await jobqueue.submit(rc, "grade", {"db_url": self.deps.db_url, "run_id": rid}, timeout=float(os.getenv("SCN_JOB_TIMEOUT", "900"))))
                logger.warning("SCN_GRADE_MODE=queue but no worker is alive: grading locally")
            except Exception as e:
                logger.warning("queued grading failed (%s): grading locally", e)
        if self.deps.pool is not None and self.deps.db_url:
            raw = await loop.run_in_executor(self.deps.pool, analysis._analyze_in_process, self.deps.db_url, rid)
            return json.loads(raw)
        res = await analysis.analyze_run(self.store, rid)
        return json.loads(json.dumps(res, default=analysis._json_default))

    async def wait_run(self, rid: str, timeout: float = 600) -> dict:
        t = self._tasks.get(rid)
        if t:
            await asyncio.wait_for(asyncio.shield(t), timeout)
        return await self.store.get_run(rid)

    async def reanalyze(self, rid: str) -> dict:
        """Regrade a finished run under its scenario version's CURRENT policy/rules (no orders are sent)."""
        run = await self.store.get_run(rid)
        if run is None or run["status"] != "done":
            raise ScnError(409, "Only finished runs can be re-analysed")
        res = await self._analyze(rid)
        extra = {"error": None} if str(run.get("error") or "").startswith("Saved, but grading failed") else {}
        await self.store.update_run(rid, summary=res["summary"], rule_results=res["rule_results"],
                                    verdict={**res["verdict"], "comparison": _slim_cmp(res.get("comparison"))}, **extra)
        return res

    # ------------------------------------------------------------------------------------------------
    # manual pass / fail (a person's judgement, kept next to the automatic verdict and never overwritten by a re-analysis)
    MANUAL_STATES = ("pass", "fail", "review")

    async def set_manual(self, user: dict, run: dict, cohort: Optional[int], state: Optional[str], note: str = "") -> dict:
        if state is not None and state not in self.MANUAL_STATES:
            raise ScnError(400, f"state must be one of {', '.join(self.MANUAL_STATES)} (or empty to clear)")
        manual = dict(run.get("manual") or {})
        key = "run" if cohort is None else str(int(cohort))
        if state is None:
            manual.pop(key, None)
        else:
            manual[key] = {"state": state, "note": (note or "")[:500], "by": user["username"], "at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        await self.store.update_run(run["id"], manual=manual)
        self._audit(user, "scenario_manual_verdict", f"run {run['id'][:8]} {key} -> {state or 'cleared'}")
        return manual

    @staticmethod
    def effective_state(run: dict) -> dict:
        """The status people should act on: the manual one when somebody set it, else the automatic one."""
        m = (run.get("manual") or {}).get("run")
        auto = (run.get("verdict") or {}).get("state")
        if m:
            return {"state": m["state"], "source": "manual", "note": m.get("note", ""), "by": m.get("by"), "auto": auto}
        return {"state": auto, "source": "automatic", "auto": auto}

    # ------------------------------------------------------------------------------------------------
    # repeat the same scenario N times (stability / flakiness)
    _repeats: Dict[str, dict] = {}

    async def start_repeat(self, user: dict, sc: dict, version: Optional[int], count: int, target: str, hub_name: Optional[str],
                           build_label: str, options: Optional[dict], pause_s: float = 0.0, name: str = "", purpose: str = "design") -> dict:
        if not (2 <= int(count) <= 20):
            raise ScnError(400, "count must be between 2 and 20")
        group = str(uuid.uuid4())
        base = name or f"{sc['name']} repeat"
        first = await self.start_run(user, sc, version, target, hub_name, build_label, purpose, options, repeat_group=group, name=f"{base} #1/{count}")
        self._repeats[group] = {"count": int(count), "started": 1, "stopped": False, "current": first["run_id"], "user": user["user_id"]}
        t = asyncio.get_running_loop().create_task(self._repeat_loop(user, sc, first["version"], int(count), target, hub_name, build_label, options,
                                                                      float(pause_s), base, group, first["run_id"], purpose))
        self._tasks[group] = t
        t.add_done_callback(lambda _t, g=group: self._tasks.pop(g, None))
        return {"group": group, "version": first["version"], "run_ids": [first["run_id"]], "count": int(count)}

    async def _repeat_loop(self, user, sc, version, count, target, hub_name, build_label, options, pause_s, base, group, run1, purpose) -> None:
        st = self._repeats[group]
        try:
            cur = run1
            for n in range(2, count + 1):
                r = await self.wait_run(cur, 24 * 3600)
                if st["stopped"] or r["status"] != "done":
                    break
                end = time.monotonic() + pause_s
                while time.monotonic() < end and not st["stopped"]:
                    await asyncio.sleep(0.5)
                if st["stopped"]:
                    break
                nxt = await self.start_run(user, sc, version, target, hub_name, build_label, purpose, options, repeat_group=group, name=f"{base} #{n}/{count}")
                cur = nxt["run_id"]
                st.update(started=n, current=cur)
            await self.wait_run(cur, 24 * 3600)
        except Exception:
            logger.exception("repeat %s", group)
        finally:
            st["finished"] = True

    async def cancel_repeat(self, group: str) -> bool:
        st = self._repeats.get(group)
        if not st:
            return False
        st["stopped"] = True
        await self.cancel_run(st.get("current", ""))
        return True

    @staticmethod
    def _stat(vals: List[float]) -> Optional[dict]:
        v = sorted(x for x in vals if x is not None)
        if not v:
            return None
        mean = sum(v) / len(v)
        sd = (sum((x - mean) ** 2 for x in v) / len(v)) ** 0.5
        return {"min": v[0], "median": v[len(v) // 2], "max": v[-1], "mean": round(mean, 3), "cv": round(sd / mean, 3) if mean else 0.0}

    async def repeat_summary(self, sid: int, group: str, cv_limit: float = 0.5) -> dict:
        rows = sorted([r for r in await self.store.list_runs(sid, limit=200) if r.get("repeat_group") == group], key=lambda r: r["started_at"])
        st = self._repeats.get(group) or {}
        done = [r for r in rows if r["status"] == "done"]
        metr = {
            "p50_ms": [((r.get("tl_stats") or {}).get("latency_ms") or {}).get("p50") for r in done],
            "p99_ms": [((r.get("tl_stats") or {}).get("latency_ms") or {}).get("p99") for r in done],
            "max_ms": [((r.get("tl_stats") or {}).get("latency_ms") or {}).get("max") for r in done],
            "recv_per_s_avg": [(r.get("tl_stats") or {}).get("recv_per_s_avg") for r in done],
            "duration_s": [(r.get("tl_stats") or {}).get("duration_s") for r in done],
            "unanswered": [(r.get("tl_stats") or {}).get("unanswered") for r in done],
            "rejected": [((r.get("tl_stats") or {}).get("groups") or {}).get("rejected") for r in done],
        }
        sigs = set()
        for r in done:
            full = await self.store.get_run(r["id"])
            sigs.add(json.dumps([[c.get("index"), sorted((o["state"], o.get("code"), o["count"]) for o in c.get("outcomes", []))] for c in (full.get("summary") or {}).get("cohorts", [])], default=str))
        states = {self.effective_state(r)["state"] for r in done}
        reasons = []
        if len(sigs) > 1:
            reasons.append("the hub answered the same orders differently between runs (outcome counts differ)")
        if len(states) > 1:
            reasons.append("runs ended with different pass/fail states: " + ", ".join(sorted(str(x) for x in states)))
        p99 = self._stat(metr["p99_ms"])
        if p99 and len(done) > 1 and p99["cv"] > cv_limit:
            reasons.append(f"latency p99 varies a lot between runs (spread {p99['cv'] * 100:.0f}% of the mean)")
        running = st and not st.get("finished") and len(rows) < st.get("count", 0) or any(r["status"] in ("queued", "running") for r in rows)
        failed = [r for r in rows if r["status"] in FINAL and r["status"] != "done"]
        if failed:
            reasons.append(f"{len(failed)} run(s) did not finish")
        return {"group": group, "planned": st.get("count"), "runs": rows, "metrics": {k: self._stat(v) for k, v in metr.items()},
                "state": "running" if running else ("flaky" if reasons else ("stable" if len(done) > 1 else "incomplete")), "reasons": reasons,
                "outcomes_identical": len(sigs) <= 1, "states": sorted(str(x) for x in states)}

    # ------------------------------------------------------------------------------------------------
    # N-run comparison: everything the compare screen needs in one call
    async def compare_many(self, sid: int, run_ids: List[str]) -> dict:
        out = []
        for rid in run_ids[:8]:
            r = await self.store.get_run(rid)
            if r is None:
                raise ScnError(404, f"run {rid} does not exist")
            v = r.get("verdict") or {}
            out.append({"id": rid, "name": r["name"], "started_at": r["started_at"], "target": r["target"], "hub_name": r["hub_name"],
                        "build_label": r["build_label"], "version": r["version"], "status": r["status"], "purpose": r["purpose"], "scenario_id": r["scenario_id"], "base_run_id": r.get("base_run_id"),
                        "verdict": v.get("state"), "effective": self.effective_state(r), "manual": r.get("manual") or {},
                        "cohorts": v.get("cohorts") or [], "bursts": v.get("bursts") or [], "stats": ((r.get("timeline") or {}).get("stats")),
                        "rules": [{k: x.get(k) for k in ("id", "kind", "cohort", "label", "pass", "detail")} for x in (r.get("rule_results") or [])]})
        return {"runs": out}

    # ------------------------------------------------------------------------------------------------
    # certification (two clean runs must agree) and baselines
    async def start_certification(self, user: dict, sc: dict, version: Optional[int], target: str, hub_name: Optional[str], build_label: str,
                                  options: Optional[dict] = None) -> dict:
        group = str(uuid.uuid4())
        first = await self.start_run(user, sc, version, target, hub_name, build_label, "certify", options, certify_group=group)
        t = asyncio.get_running_loop().create_task(self._certify(user, sc, first["version"], target, hub_name, build_label, options, group, first["run_id"]))
        self._tasks[group] = t
        t.add_done_callback(lambda _t, g=group: self._tasks.pop(g, None))
        return {"group": group, "run1": first["run_id"], "version": first["version"]}

    async def _certify(self, user, sc, version, target, hub_name, build_label, options, group, run1) -> None:
        try:
            r1 = await self.wait_run(run1, 24 * 3600)
            if r1["status"] != "done":
                return
            if target == "hub":                       # the hub must be reset between the two runs: wait for the user
                ev = self._gates[group] = asyncio.Event()
                self._gate_note[group] = "Reset the hub to the same clean state, then confirm."
                try:
                    await asyncio.wait_for(ev.wait(), 6 * 3600)
                finally:
                    self._gates.pop(group, None)
                    self._gate_note.pop(group, None)
            await self.start_run(user, sc, version, target, hub_name, build_label, "certify", options, certify_group=group,
                                 expected_total=int(r1["responses"]), await_done=True)
        except Exception:
            logger.exception("certification %s", group)

    _gate_note: Dict[str, str] = {}

    def confirm_reset(self, gate_id: str) -> bool:
        ev = self._gates.get(gate_id)
        if ev is None:
            return False
        ev.set()
        return True

    async def certification(self, sid: int, group: str, user: dict) -> dict:
        runs = [r for r in await self.store.list_runs(sid, limit=200) if r["certify_group"] == group]
        runs.sort(key=lambda r: r["started_at"])
        out: Dict[str, Any] = {"group": group, "runs": runs, "awaiting_reset": group in self._gates,
                               "note": self._gate_note.get(group), "state": "running"}
        if len(runs) == 1 and runs[0]["status"] in FINAL and runs[0]["status"] != "done":
            out["state"] = "failed"
        if len(runs) == 2 and all(r["status"] == "done" for r in runs):
            ctx = await analysis.load_ctx(self.store, sid, runs[0]["version"])
            cmp = await analysis.compare_runs(self.store, ctx, runs[0]["id"], runs[1]["id"])
            out.update(state="certified" if cmp["identical"] else "differs", comparison=_slim_cmp(cmp, keep_classes=True),
                       policy_proposals=analysis.propose_policy(cmp["classes"]))
        elif len(runs) == 2 and any(r["status"] in FINAL and r["status"] != "done" for r in runs):
            out["state"] = "failed"
        return out

    async def approve_baseline(self, user: dict, sc: dict, run_id: str, run2_id: Optional[str], reason: str,
                               allow_uncertified: bool = False, known_issue: Optional[dict] = None,
                               version: Optional[int] = None) -> dict:
        version = version or sc["current_version"]
        if not reason or len(reason.strip()) < 3:
            raise ScnError(400, "Say why this baseline is being approved")
        run = await self.store.get_run(run_id)
        if run is None or run["scenario_id"] != sc["id"] or run["status"] != "done":
            raise ScnError(409, "The run must be a finished run of this scenario")
        target_ver = await self.store.get_version(sc["id"], version)
        rv = await self.store.get_version(sc["id"], run["version"])
        if target_ver is None or rv["orders_hash"] != target_ver["orders_hash"]:
            raise ScnError(409, "That run used different orders than the version being baselined")
        ctx = await analysis.load_ctx(self.store, sc["id"], version)
        run2 = None
        if run2_id:
            run2 = await self.store.get_run(run2_id)
            if run2 is None or run2["scenario_id"] != sc["id"] or run2["status"] != "done" or run2_id == run_id:
                raise ScnError(409, "The second run must be another finished run of this scenario")
            r2v = await self.store.get_version(sc["id"], run2["version"])
            if r2v["orders_hash"] != target_ver["orders_hash"]:
                raise ScnError(409, "The second run used different orders")
            cmp = await analysis.compare_runs(self.store, ctx, run_id, run2_id)
            if not cmp["identical"]:
                raise ScnError(409, {"message": "The two runs differ, so this is not certifiable yet. Decide which fields to ignore, or fix the hub.",
                                     "diff_orders": cmp["diff_orders"], "classes": cmp["classes"][:20],
                                     "policy_proposals": analysis.propose_policy(cmp["classes"])})
        elif not allow_uncertified:
            raise ScnError(409, "A baseline needs two identical runs on clean hubs (certification). Tick 'allow uncertified' to approve a single run explicitly.")
        grade = await analysis.get_grade(self.store, run_id, ctx)
        res = E.evaluate_rules(grade, ctx.table, ctx.rules)
        failed = [r for r in res if not r["pass"]]
        ki = None
        if failed:
            ki = known_issue or {}
            missing = [r["id"] for r in failed if r["id"] not in (ki.get("rules") or [])]
            if not ki.get("reference") or missing:
                raise ScnError(409, {"message": "This run violates its own expectations. Approving it needs an explicit known-issue "
                                                "acknowledgement (reference + expiry) covering every failing rule.",
                                     "failed_rules": [{"id": r["id"], "detail": r["detail"]} for r in failed]})
            try:
                exp = date.fromisoformat(str(ki.get("expires", ""))[:10])
            except ValueError:
                raise ScnError(400, "known issue needs an expiry date (YYYY-MM-DD)")
            if exp <= datetime.now(timezone.utc).date() or exp > datetime.now(timezone.utc).date() + timedelta(days=366):
                raise ScnError(400, "known issue expiry must be in the future and within a year")
            ki = {"reference": ki["reference"], "expires": str(exp), "rules": list(ki["rules"]), "acknowledged_by": user["username"],
                  "acknowledged_at": datetime.now(timezone.utc).isoformat()}
        summ = E.summarize(grade, ctx.table)
        bid = await self.store.add_baseline({
            "scenario_id": sc["id"], "version": version, "run_id": run_id, "run2_id": run2_id, "certified": run2 is not None,
            "build_label": run["build_label"], "approved_by": user["username"], "reason": reason.strip(), "known_issue": ki,
            "policy_hash": ctx.policy.hash(),
            "summary": {"responses": grade.meta.get("responses"), "probe": grade.meta.get("probe"), "orders": ctx.table.n,
                        "outcomes": summ["outcomes"], "env": run.get("env")}})
        metrics.BASELINES.labels(str(run2 is not None).lower()).inc()
        self._audit(user, "scenario_baseline_approved",
                    f"scenario {sc['id']} '{sc['name']}' v{version} baseline #{bid} from run {run_id[:8]} build '{run['build_label']}' "
                    f"certified={run2 is not None}" + (f" KNOWN-ISSUE {ki['reference']} until {ki['expires']}" if ki else "") + f": {reason.strip()[:200]}")
        return {"baseline_id": bid, "certified": run2 is not None, "known_issue": ki}

    # ------------------------------------------------------------------------------------------------
    # campaigns
    async def start_campaign(self, user: dict, name: str, scenario_ids: List[int], build_label: str, target: str,
                             hub_name: Optional[str], reset_mode: str = "manual", options: Optional[dict] = None,
                             pins: Optional[List[Optional[int]]] = None, run_names: Optional[List[str]] = None, group_id: Optional[int] = None) -> dict:
        if not scenario_ids:
            raise ScnError(400, "A campaign needs at least one scenario")
        if target not in TARGETS:
            raise ScnError(400, f"target must be one of {', '.join(TARGETS)}")
        if reset_mode not in ("manual", "hook", "none"):
            raise ScnError(400, "reset_mode must be manual, hook or none")
        if reset_mode == "hook" and not RESET_HOOK_URL:
            raise ScnError(400, "No reset hook is configured on the server (SCENARIO_RESET_HOOK_URL)")
        if target != "hub":
            reset_mode = "none"
        if target == "hub":
            if not hub_name:
                raise ScnError(400, "hub_name is required")
            if not (self.deps.session_ready and self.deps.session_ready(user["user_id"], hub_name)):
                raise ScnError(400, "No active connection to that hub")
        suite = []
        for k, sid in enumerate(scenario_ids):
            sc = await self.scenario_for(sid, user)
            pin = pins[k] if pins and k < len(pins) and pins[k] else None
            if not (pin or sc["current_version"]):
                raise ScnError(400, f"Scenario '{sc['name']}' has no version")
            suite.append({"scenario_id": sid, "name": sc["name"], "version": pin or sc["current_version"],
                          **({"source_run": run_names[k]} if run_names and k < len(run_names) and run_names[k] else {})})
        opts = {**(options or {}), "reset_mode": reset_mode, "instance": INSTANCE, **({"group_id": group_id} if group_id else {})}
        c = await self.store.create_campaign({"owner_id": user["user_id"], "owner_name": user["username"], "name": name[:120], "build_label": build_label,
                                              "hub_name": hub_name, "target": target, "suite": suite, "options": opts})
        t = asyncio.get_running_loop().create_task(self._run_campaign(user, c["id"]))
        self._tasks[f"c{c['id']}"] = t
        t.add_done_callback(lambda _t, k=f"c{c['id']}": self._tasks.pop(k, None))
        return c

    async def _wait_reset(self, user: dict, camp: dict, i: int, item: dict) -> None:
        mode = camp["options"].get("reset_mode", "manual")
        if mode == "none":
            return
        if mode == "hook":
            import httpx
            async with httpx.AsyncClient(timeout=float(os.getenv("SCENARIO_RESET_HOOK_TIMEOUT", "180"))) as h:
                r = await h.post(RESET_HOOK_URL, json={"campaign": camp["id"], "scenario": item["name"], "build_label": camp["build_label"], "index": i})
                if r.status_code >= 300:
                    raise RuntimeError(f"reset hook answered HTTP {r.status_code}")
            return
        gid = f"c{camp['id']}"
        ev = self._gates[gid] = asyncio.Event()
        await self.store.update_campaign(camp["id"], status="awaiting_reset", current_index=i)
        try:
            await asyncio.wait_for(ev.wait(), float(camp["options"].get("reset_timeout_s", 6 * 3600)))
        finally:
            self._gates.pop(gid, None)
        await self.store.update_campaign(camp["id"], status="running")

    async def _run_campaign(self, user: dict, cid: int) -> None:
        results: List[dict] = []
        t0 = time.time()
        try:
            camp = await self.store.get_campaign(cid)
            await self.store.update_campaign(cid, status="running", started_at=True)
            for i, item in enumerate(camp["suite"]):
                if self._cancel.get(f"c{cid}"):
                    break
                sc = await self.store.get_scenario(item["scenario_id"])
                if sc is None:
                    results.append({**item, "state": "error", "error": "scenario was deleted"})
                    continue
                await self.store.update_campaign(cid, current_index=i, results=results)
                await self._wait_reset(user, camp, i, item)
                if self._cancel.get(f"c{cid}"):
                    break
                ref = await self.start_run(user, sc, item["version"], camp["target"], camp["hub_name"], camp["build_label"], "regression",
                                           camp["options"].get("run_options"), campaign_id=cid, await_done=True)
                run = await self.store.get_run(ref["run_id"])
                v = run.get("verdict") or {}
                results.append({**item, "run_id": run["id"], "status": run["status"], "state": v.get("state", "error" if run["status"] != "done" else "?"),
                                "diff_orders": v.get("diff_orders"), "responses": run["responses"], "orders": run["order_count"],
                                "expectations": v.get("expectations"), "environment_note": v.get("environment_note"), "error": run.get("error"),
                                "seconds": round((run["finished_at"] - run["started_at"]).total_seconds(), 1) if run.get("finished_at") else None})
                if camp["options"].get("stop_on_fail") and results[-1]["state"] not in ("pass", "no_baseline"):
                    break
            cancelled = self._cancel.pop(f"c{cid}", False)
            summary = campaign_summary(results, time.time() - t0)
            await self.store.update_campaign(cid, status="cancelled" if cancelled else "done", results=results, summary=summary, finished_at=True)
            metrics.CAMPAIGNS.labels("cancelled" if cancelled else "done").inc()
            if summary["total"]:
                metrics.PASS_RATIO.set(summary["pass_ratio"])
        except asyncio.CancelledError:
            await self.store.update_campaign(cid, status="cancelled", results=results, finished_at=True)
            raise
        except Exception as e:
            logger.error("campaign %s failed: %s", cid, e, exc_info=True)
            await self.store.update_campaign(cid, status="error", results=results, error=str(e)[:1000], finished_at=True)
            metrics.CAMPAIGNS.labels("error").inc()

    async def cancel_campaign(self, cid: int) -> bool:
        if f"c{cid}" not in self._tasks:
            return False
        self._cancel[f"c{cid}"] = True
        ev = self._gates.get(f"c{cid}")
        if ev:
            ev.set()
        for rid, t in list(self._tasks.items()):
            pass
        return True

    async def compare_campaigns(self, a: dict, b: dict) -> dict:
        ra = {r["scenario_id"]: r for r in a["results"] if r.get("run_id")}
        rb = {r["scenario_id"]: r for r in b["results"] if r.get("run_id")}
        rows = []
        for sid in dict.fromkeys(list(ra) + list(rb)):
            x, y = ra.get(sid), rb.get(sid)
            row = {"scenario_id": sid, "name": (x or y)["name"], "a": x and x["state"], "b": y and y["state"], "diff_orders": None, "classes": [], "comparable": False}
            if x and y:
                rx, ry = await self.store.get_run(x["run_id"]), await self.store.get_run(y["run_id"])
                vx, vy = await self.store.get_version(sid, rx["version"]), await self.store.get_version(sid, ry["version"])
                if vx and vy and vx["orders_hash"] == vy["orders_hash"] and rx["status"] == ry["status"] == "done":
                    ctx = await analysis.load_ctx(self.store, sid, ry["version"])
                    cmp = await analysis.compare_runs(self.store, ctx, rx["id"], ry["id"])
                    row.update(comparable=True, diff_orders=cmp["diff_orders"], classes=[{k: c[k] for k in ("description", "count", "examples")} for c in cmp["classes"][:5]])
            rows.append(row)
        changed = [r for r in rows if r["comparable"] and r["diff_orders"]]
        return {"a": {"id": a["id"], "name": a["name"], "build_label": a["build_label"]}, "b": {"id": b["id"], "name": b["name"], "build_label": b["build_label"]},
                "scenarios": rows, "changed": len(changed), "identical": sum(1 for r in rows if r["comparable"] and not r["diff_orders"]),
                "not_comparable": sum(1 for r in rows if not r["comparable"])}

    async def sweep_interrupted(self) -> int:
        """Runs/campaigns owned by THIS backend that a restart cut short can never finish: say so."""
        return await self.store.sweep_interrupted(INSTANCE)


class _Cancelled(Exception):
    pass


def _slim_cmp(cmp: Optional[dict], keep_classes: bool = True) -> Optional[dict]:
    if not cmp:
        return None
    out = {k: cmp[k] for k in ("identical", "diff_orders", "base_responses", "run_responses", "classes_truncated", "sample_positions") if k in cmp}
    if keep_classes:
        out["classes"] = cmp.get("classes", [])[:100]
    return out


PASSING = ("pass",)


def campaign_summary(results: Sequence[dict], seconds: float) -> dict:
    counts: Dict[str, int] = {}
    for r in results:
        counts[r["state"]] = counts.get(r["state"], 0) + 1
    total = len(results)
    ok = sum(counts.get(s, 0) for s in PASSING)
    return {"total": total, "counts": counts, "passed": ok, "pass_ratio": (ok / total) if total else 0.0, "seconds": round(seconds, 1)}


def junit_xml(camp: dict, strict_review: bool = True) -> str:
    """JUnit report: pass = ok; review (differs from baseline) = failure when strict; fail = failure;
    env_not_clean/incomplete/stale/error = error; no_baseline = skipped."""
    from xml.sax.saxutils import escape, quoteattr
    res = camp.get("results") or []
    fail = sum(1 for r in res if r["state"] == "fail" or (strict_review and r["state"] == "review"))
    err = sum(1 for r in res if r["state"] in ("env_not_clean", "incomplete", "stale_baseline", "error", "?"))
    skip = sum(1 for r in res if r["state"] == "no_baseline")
    out = ['<?xml version="1.0" encoding="UTF-8"?>',
           f'<testsuite name={quoteattr("scenarios:" + camp["name"])} tests="{len(res)}" failures="{fail}" errors="{err}" skipped="{skip}" '
           f'time="{(camp.get("summary") or {}).get("seconds", 0)}" timestamp={quoteattr(str(camp.get("started_at") or ""))}>',
           f'  <properties><property name="build" value={quoteattr(camp.get("build_label") or "")}/><property name="target" value={quoteattr(camp.get("target") or "")}/></properties>']
    for r in res:
        out.append(f'  <testcase classname="scenarios" name={quoteattr(r["name"])} time="{r.get("seconds") or 0}">')
        s = r["state"]
        if s == "fail" or (strict_review and s == "review"):
            msg = "expectations violated" if s == "fail" else f"differs from the baseline in {r.get('diff_orders')} orders"
            out.append(f'    <failure message={quoteattr(msg)} type={quoteattr(s)}>{escape(json.dumps({k: r.get(k) for k in ("expectations", "diff_orders", "run_id")}))}</failure>')
        elif s in ("env_not_clean", "incomplete", "stale_baseline", "error", "?"):
            out.append(f'    <error message={quoteattr(r.get("environment_note") or r.get("error") or s)} type={quoteattr(s)}/>')
        elif s == "no_baseline":
            out.append('    <skipped message="no baseline approved yet"/>')
        out.append('  </testcase>')
    out.append('</testsuite>')
    return "\n".join(out) + "\n"
