"""Executes one comparison run. Started by the scheduler as its own process:  python -m dbcompare.worker RUN_ID

The worker is stateless: everything it needs is in Postgres (the run, the approved mapping version, the snapshots,
the connections, the partitions done so far), so a crashed worker is simply started again and resumes from the
checkpoints. Live state goes to dbc_runs.progress and heartbeat_at about once a second.
"""
from __future__ import annotations

import asyncio
import datetime as _dt
import logging
import os
import random
import socket
import sys
import time
from typing import Any, Dict, List

from . import canon as C
from .adapters import AdapterError, make
from .engine import CLASSES, DatasetJob, DatasetPlan, Stop
from .store import Store, js

logger = logging.getLogger("dbcompare.worker")
TERMINAL = {"completed", "completed_with_warnings", "partially_completed", "failed", "cancelled", "invalidated"}


def _decrypt(secret: str) -> str:
    if not secret:
        return ""
    from config import settings
    return settings.decrypt_password(secret)


class Runner:
    def __init__(self, store: Store, run_id: int, owner: str):
        self.s, self.rid, self.owner = store, run_id, owner
        self._last = 0.0
        self._status = "running"
        self.progress_state: Dict[str, Any] = {}

    async def progress(self, p: Dict[str, Any]) -> str:
        """Publish progress (throttled to ~1/s by callers) and return the run's current status (pause / cancel requests)."""
        self.progress_state.update(p)
        r = await self.s.returning("UPDATE dbc_runs SET progress = CAST(:p AS JSONB), phase = :ph, heartbeat_at = now() WHERE id = :r RETURNING status",
                                   p=js(self.progress_state), ph=str(p.get("phase", ""))[:40], r=self.rid)
        self._status = r["status"] if r else "cancel_requested"
        if self._status == "running":
            pol = await self.s.policies()
            if pol.get("kill_switch"):
                await self.s.exec("UPDATE dbc_runs SET status = 'cancel_requested' WHERE id = :r AND status = 'running'", r=self.rid)
                await self.s.event(self.rid, "Kill switch engaged by an administrator: cancelling", "warning")
                self._status = "cancel_requested"
        return self._status

    async def run(self) -> str:
        run = await self.s.one("SELECT * FROM dbc_runs WHERE id = :r", r=self.rid)
        if not run or run["status"] != "running":
            return run["status"] if run else "missing"
        pol = await self.s.policies()
        mv = await self.s.one("SELECT * FROM dbc_mapping_versions WHERE id = :v", v=run["mapping_version_id"])
        m = await self.s.one("SELECT * FROM dbc_mappings WHERE id = :m", m=run["mapping_id"])
        conns = {c["id"]: c for c in await self.s.all("SELECT * FROM dbc_connections WHERE id IN (:a, :b)", a=m["source_connection_id"], b=m["target_connection_id"])}
        sc, tc = conns[m["source_connection_id"]], conns[m["target_connection_id"]]
        snaps = {r["id"]: r for r in await self.s.all("SELECT id, meta, identity FROM dbc_snapshots WHERE id IN (:a, :b)",
                                                       a=mv["source_snapshot_id"] or 0, b=mv["target_snapshot_id"] or 0)}
        src_meta = (snaps.get(mv["source_snapshot_id"]) or {}).get("meta") or {}
        tgt_meta = (snaps.get(mv["target_snapshot_id"]) or {}).get("meta") or {}
        cfg = run["config"]
        await self.s.exec("UPDATE dbc_runs SET started_at = COALESCE(started_at, now()), attempts = attempts + 1, owner = :o, heartbeat_at = now() WHERE id = :r",
                          o=self.owner, r=self.rid)
        if run["attempts"] > 0:
            await self.s.event(self.rid, f"Resuming (attempt {run['attempts'] + 1}): finished datasets and partitions are kept", "warning")
        else:
            await self.s.event(self.rid, f"Started by {self.owner}")
        for c in (sc, tc):
            if not c["enabled"] or c["archived"]:
                return await self._finish("failed", f"Connection {c['name']} is disabled", "connection_disabled")
        datasets = {d["id"]: d for d in mv["doc"].get("datasets", [])}
        scope = [d for d in (cfg.get("datasets") or list(datasets)) if d in datasets]
        policy = C.policy_of(cfg.get("policy"))
        warnings: List[str] = list(run.get("warnings") or [])

        src = make(sc["engine"], sc["params"], _decrypt(sc["secret"]))
        tgt = make(tc["engine"], tc["params"], _decrypt(tc["secret"]))
        consistent = cfg.get("snapshot", "consistent") == "consistent"

        async def open_snapshots() -> Dict[str, Any]:
            await self.progress({"phase": "snapshot"})
            a, b = await asyncio.gather(src.begin_snapshot(consistent), tgt.begin_snapshot(consistent))
            skew = None
            try:
                skew = abs((_dt.datetime.fromisoformat(str(a["snapshot_at"])) - _dt.datetime.fromisoformat(str(b["snapshot_at"]))).total_seconds())
            except Exception:
                pass
            return {"source": a, "target": b, "skew_seconds": skew, "opened_at": _dt.datetime.utcnow().isoformat() + "Z"}

        try:
            epoch = await open_snapshots()
        except AdapterError as e:
            await src.close(); await tgt.close()
            return await self._finish("failed", f"Could not open the read snapshots: {e.message}", e.code)
        cons = dict(run.get("consistency") or {})
        epochs = list(cons.get("epochs") or []) + [epoch]
        cons_status = "per_side" if consistent else "none"
        cons_warn = ["Two independent databases cannot share one snapshot: each side is read in its own consistent snapshot "
                     f"(opened {epoch['skew_seconds']:.1f} s apart). A row changed on one side in between can show as a difference."
                     if epoch.get("skew_seconds") is not None else "Each side is read in its own snapshot."]
        if not consistent:
            cons_warn = ["Snapshot isolation was switched off for this run: each query sees the data at its own moment."]
        if len(epochs) > 1:
            cons_status = "mixed"
            cons_warn.append("This run was resumed with new snapshots: datasets finished before the interruption were read under the earlier snapshots "
                             "(each dataset is still internally consistent: both of its sides were read under one pair of snapshots).")
        await self.s.exec("UPDATE dbc_runs SET consistency = CAST(:c AS JSONB) WHERE id = :r",
                          c=js({"strategy": "repeatable_read/read_only" if consistent else "none", "status": cons_status, "epochs": epochs, "warnings": cons_warn}), r=self.rid)

        outcome = None
        try:
            for did in scope:
                ds = datasets[did]
                row = await self.s.one("SELECT status FROM dbc_run_datasets WHERE run_id = :r AND dataset_id = :d", r=self.rid, d=did)
                if row and row["status"] in ("completed", "failed", "skipped"):
                    continue
                attempt = 0
                while True:
                    try:
                        await self._dataset(run, ds, src_meta, tgt_meta, sc, tc, src, tgt, pol, policy, cfg, epoch)
                        break
                    except AdapterError as e:
                        attempt += 1
                        if e.code == "snapshot_expired":
                            await self._ds_fail(did, e, "read_failure")
                            raise
                        if e.retryable and attempt < int(pol["max_attempts"]):
                            delay = min(60.0, 2 ** attempt) * (0.5 + random.random())
                            await self.s.event(self.rid, f"{ds.get('name', did)}: {e.message} — retrying in {delay:.0f} s with new snapshots", "warning")
                            await src.close(); await tgt.close()
                            await asyncio.sleep(delay)
                            epoch = await open_snapshots()
                            epochs.append(epoch)
                            await self.s.exec("UPDATE dbc_runs SET consistency = jsonb_set(jsonb_set(consistency, '{epochs}', CAST(:e AS JSONB)), '{status}', '\"mixed\"') WHERE id = :r",
                                              e=js(epochs), r=self.rid)
                            continue
                        await self._ds_fail(did, e, "read_failure" if e.code in ("permission", "network", "timeout", "sql", "schema_drift", "row_limit") else "skipped")
                        warnings.append(f"{ds.get('name', did)}: {e.message}")
                        break
        except Stop as st:
            outcome = "paused" if st.what == "pause" else "cancelled"
        except AdapterError as e:
            outcome = "failed"
            await self.s.exec("UPDATE dbc_run_datasets SET status = 'skipped', error = 'not run: the snapshot expired' WHERE run_id = :r AND status IN ('pending', 'running')", r=self.rid)
            await self.s.exec("UPDATE dbc_runs SET error = :m, error_code = :c WHERE id = :r", m=e.message, c=e.code, r=self.rid)
        finally:
            await src.close()
            await tgt.close()

        if outcome == "paused":
            await self.s.exec("UPDATE dbc_runs SET status = 'paused', owner = '' WHERE id = :r", r=self.rid)
            await self.s.event(self.rid, "Paused. Finished partitions are kept; Resume continues from them.")
            return "paused"
        if outcome == "cancelled":
            await self.s.exec("UPDATE dbc_run_datasets SET status = 'cancelled' WHERE run_id = :r AND status IN ('pending', 'running')", r=self.rid)
            await self._summarize()
            return await self._finish("cancelled", "Cancelled", "")
        summary = await self._summarize()
        sts = [r["status"] for r in await self.s.all("SELECT status FROM dbc_run_datasets WHERE run_id = :r", r=self.rid)]
        if outcome == "failed":
            status = "failed"
        elif sts and all(s == "completed" for s in sts):
            truncated = await self.s.val("SELECT bool_or(truncated) FROM dbc_run_datasets WHERE run_id = :r", r=self.rid)
            if truncated:
                warnings.append("Some datasets have more differences than the stored-detail limit: counts are exact, the detail list is partial.")
            status = "completed_with_warnings" if warnings or cons_status == "mixed" else "completed"
        elif any(s == "completed" for s in sts):
            status = "partially_completed"
        else:
            status = "failed"
        await self.s.exec("UPDATE dbc_runs SET warnings = CAST(:w AS JSONB) WHERE id = :r", w=js(warnings), r=self.rid)
        if status in ("completed", "completed_with_warnings"):
            import shutil
            from .engine import WORK_DIR
            shutil.rmtree(os.path.join(WORK_DIR, f"run_{self.rid}"), ignore_errors=True)
        await self.s.event(self.rid, f"Finished: {status.replace('_', ' ')} — {summary.get('differences', 0):,} difference(s) in {summary.get('matched_keys', 0):,} matched key(s)",
                           "info" if status.startswith("completed") else "warning")
        return await self._finish(status, "", "")

    async def _dataset(self, run, ds, src_meta, tgt_meta, sc, tc, src, tgt, pol, policy, cfg, epoch) -> None:
        did = ds["id"]
        flt = (cfg.get("filters") or {}).get(did) if cfg.get("mode") == "filtered" else None
        plan = DatasetPlan(ds, src_meta, tgt_meta, src.dialect, tgt.dialect, flt, policy)
        est = 0
        from .suggest import find_table
        for side, meta in (("source", src_meta), ("target", tgt_meta)):
            for t in ds[side].get("tables") or []:
                tb = find_table(meta, t["schema"], t["table"]) or {}
                est = max(est, int(tb.get("est_rows") or 0))
        if src.engine == "postgres" and plan.filter:
            e = await src.estimate(plan.sql["source"]["from"], plan.sql["source"]["where"], plan.sql["source"]["params"])
            if e:
                est = min(est, e) if est else e
        meta = {**plan.meta(), "snapshots": {"source": epoch["source"].get("snapshot_id"), "target": epoch["target"].get("snapshot_id"),
                                             "source_at": epoch["source"].get("snapshot_at"), "target_at": epoch["target"].get("snapshot_at")}, "estimated_rows": est}
        await self.s.exec("INSERT INTO dbc_run_datasets (run_id, dataset_id, name, status, started_at, meta) VALUES (:r, :d, :n, 'running', now(), CAST(:m AS JSONB)) "
                          "ON CONFLICT (run_id, dataset_id) DO UPDATE SET status = 'running', started_at = COALESCE(dbc_run_datasets.started_at, now()), error = '', error_code = ''",
                          r=self.rid, d=did, n=plan.name, m=js(meta))
        parts = {r["part_no"]: r for r in await self.s.all("SELECT part_no, status, rows, checkpoint FROM dbc_partitions WHERE run_id = :r AND dataset_id = :d AND part_no < 0",
                                                            r=self.rid, d=did)}
        job = DatasetJob(self.s, {**run, "owner": self.owner}, plan, src, tgt, pol, self.progress, est)
        t0 = time.monotonic()
        await job.extract(parts)
        if not parts:     # fresh extraction: record which snapshots this dataset's rows came from
            await self.s.exec("UPDATE dbc_run_datasets SET meta = CAST(:m AS JSONB), partitions = :p WHERE run_id = :r AND dataset_id = :d", m=js(meta), p=job.P, r=self.rid, d=did)
        await job.compare(parts)
        summ = job.summary()
        trunc = job.stored >= job.cap and summ["differences"] > job.stored
        await self.s.exec("UPDATE dbc_run_datasets SET status = 'completed', counts = CAST(:c AS JSONB), partitions = :p, truncated = :t, finished_at = now(), "
                          "duration_ms = duration_ms + :ms WHERE run_id = :r AND dataset_id = :d",
                          c=js(summ), p=job.P, t=trunc, ms=int((time.monotonic() - t0) * 1000), r=self.rid, d=did)
        job.cleanup()
        await self.s.event(self.rid, f"{plan.name}: {summ['differences']:,} difference(s) — {summ['modified']:,} modified, {summ['missing_in_target']:,} missing in target, "
                                     f"{summ['missing_in_source']:,} missing in source, {summ['duplicate_key']:,} duplicate key(s)")

    async def _ds_fail(self, did: str, e: AdapterError, cls: str) -> None:
        counts = {k: 0 for k in CLASSES}
        counts[cls] = 1
        await self.s.exec("INSERT INTO dbc_run_datasets (run_id, dataset_id, name, status, error, error_code, counts, finished_at) VALUES (:r, :d, :d, 'failed', :e, :c, CAST(:k AS JSONB), now()) "
                          "ON CONFLICT (run_id, dataset_id) DO UPDATE SET status = 'failed', error = :e, error_code = :c, counts = CAST(:k AS JSONB), finished_at = now()",
                          r=self.rid, d=did, e=f"{e.message} {e.hint}".strip()[:2000], c=e.code, k=js(counts))
        await self.s.event(self.rid, f"Dataset {did} failed ({e.code}): {e.message}", "error")

    async def _summarize(self) -> Dict[str, Any]:
        tot: Dict[str, Any] = {}
        for r in await self.s.all("SELECT counts FROM dbc_run_datasets WHERE run_id = :r", r=self.rid):
            for k, v in (r["counts"] or {}).items():
                if isinstance(v, (int, float)):
                    tot[k] = tot.get(k, 0) + v
        tot["datasets"] = await self.s.val("SELECT COUNT(*) FROM dbc_run_datasets WHERE run_id = :r", r=self.rid)
        await self.s.exec("UPDATE dbc_runs SET summary = CAST(:s AS JSONB) WHERE id = :r", s=js(tot), r=self.rid)
        return tot

    async def _finish(self, status: str, error: str, code: str) -> str:
        await self.s.exec("UPDATE dbc_runs SET status = :s, error = CASE WHEN :e = '' THEN error ELSE :e END, error_code = CASE WHEN :c = '' THEN error_code ELSE :c END, "
                          "finished_at = now(), owner = '', phase = :s WHERE id = :r", s=status, e=error, c=code, r=self.rid)
        return status


async def main(run_id: int) -> int:
    from sqlalchemy.ext.asyncio import create_async_engine
    url = os.environ["DATABASE_URL"]
    engine = create_async_engine(url, pool_size=2, max_overflow=2, pool_pre_ping=True)
    store = Store(engine)
    owner = f"{socket.gethostname()}:{os.getpid()}"
    try:
        status = await Runner(store, run_id, owner).run()
    except Exception as e:                          # never leave a run "running" without a worker
        logger.exception("dbcompare worker crashed")
        msg = str(e).split("\n[SQL")[0].split("\n(Background")[0].strip()[:400]     # users see this: no SQL text, no parameters
        await store.exec("UPDATE dbc_runs SET status = CASE WHEN attempts >= :m THEN 'failed' ELSE 'queued' END, error = :e, error_code = 'worker_error', owner = '' "
                         "WHERE id = :r AND status NOT IN ('completed','completed_with_warnings','partially_completed','failed','cancelled','invalidated','paused')",
                         e=f"{type(e).__name__}: {msg}", r=run_id, m=int((await store.policies())["max_attempts"]))
        await store.event(run_id, f"Worker error: {type(e).__name__}: {msg}", "error")
        status = "error"
    finally:
        await engine.dispose()
    return 0 if status in TERMINAL or status == "paused" else 1


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s dbcompare-worker %(levelname)s %(message)s")
    sys.exit(asyncio.run(main(int(sys.argv[1]))))
