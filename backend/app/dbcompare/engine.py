"""The comparison engine: one dataset at a time, streaming, hash-partitioned, checkpointed.

For each dataset:
  1. EXTRACT   both sides at once through bounded cursors inside their snapshots. Every row is transformed (mapping DSL),
               canonicalized, given a collision-safe key and a fingerprint, and appended to one of P bucket files on disk
               (bucket = hash(key) mod P). Memory stays bounded whatever the table size, and database collations cannot
               disturb the matching (no ORDER BY / merge join on text). Rows whose key is NULL are classified at once.
  2. COMPARE   bucket by bucket: both sides of a bucket are loaded (≈ rows_per_bucket rows), keys are matched, and every
               key is classified: identical (same fingerprint; "normalized" when only the raw values differed), modified
               (field-level comparison names the changed columns), missing in source / target, duplicate key (the same key
               more than once on a side: never matched arbitrarily), ambiguous (keys that only collide after normalization).
  3. PERSIST   counts are exact; detailed differences are stored up to the policy cap per dataset (flagged "truncated").

Checkpoints: extraction of each side and every bucket is a partition row. A finished bucket is never redone; a bucket
interrupted half-way has its partial differences deleted before it is redone (idempotent). The bucket files are the
snapshot: resuming the compare phase after a pause or a crash reads exactly the rows the extraction read.
"""
from __future__ import annotations

import asyncio
import hashlib
import marshal
import math
import os
import shutil
import time
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

from . import canon as C
from .adapters import Adapter, AdapterError
from .filters import Params, col_ref, compile_filter, dataset_from, describe, validate
from .store import Store, js
from .suggest import side_columns

WORK_DIR = os.getenv("DBC_WORK_DIR", "/tmp/marketsim-dbcompare")
CLASSES = ("identical", "identical_normalized", "modified", "missing_in_source", "missing_in_target", "duplicate_key", "null_key", "ambiguous",
           "read_failure", "skipped")


class Stop(Exception):
    """Pause or cancel requested: unwind to the run loop."""

    def __init__(self, what: str):
        super().__init__(what)
        self.what = what


def common_family(a: str, b: str) -> str:
    """The family both sides are compared in."""
    if a == b:
        return a
    s = {a, b}
    if s <= {"integer", "decimal"}:
        return "decimal"
    if s <= {"integer", "decimal", "float"}:
        return "float"
    if s <= {"timestamp", "timestamptz", "date"}:
        return "timestamp"
    if "json" in s and "text" in s:
        return "json"
    return "text"


class DatasetPlan:
    """Everything needed to read and compare one dataset, derived from the approved mapping version and the snapshots."""

    def __init__(self, ds: Dict[str, Any], src_meta: Dict[str, Any], tgt_meta: Dict[str, Any], src_dialect: str, tgt_dialect: str,
                 filter_ast: Optional[Dict[str, Any]], policy: Dict[str, Any]):
        self.id, self.name = ds["id"], ds.get("name") or ds["id"]
        self.policy = C.policy_of({**policy, **(ds.get("policy") or {})})
        self.fallback = bool(ds.get("fallback_fingerprint")) and not ds.get("key")
        scols = side_columns(ds["source"], src_meta)
        tcols = side_columns(ds["target"], tgt_meta)
        self.cols: List[Dict[str, Any]] = []
        for cm in ds.get("columns") or []:
            if cm.get("status") == "rejected" or cm.get("compare") is False and cm["id"] not in (ds.get("key") or []):
                continue
            sk = (cm["source"]["alias"], cm["source"]["column"])
            tk = (cm["target"]["alias"], cm["target"]["column"])
            sc, tc = scols.get(sk), tcols.get(tk)
            if not sc or not tc:
                raise AdapterError("schema_drift", f"{self.name}: column {sk[1] if not sc else tk[1]} is not in the schema snapshot")
            self.cols.append({"id": cm["id"], "source": sk[1], "target": tk[1], "source_alias": sk[0], "target_alias": tk[0],
                              "source_type": sc["type"], "target_type": tc["type"], "fam": common_family(sc["family"], tc["family"]),
                              "st": C.validate_transforms(cm.get("source_transform")), "tt": C.validate_transforms(cm.get("target_transform")),
                              "mask": bool(cm.get("mask")), "key": cm["id"] in (ds.get("key") or [])})
        key_ids = ds.get("key") or []
        self.key_idx = [next(i for i, c in enumerate(self.cols) if c["id"] == k) for k in key_ids]
        if not self.key_idx and not self.fallback:
            raise AdapterError("config", f"{self.name}: no matching key")
        self.cmp_idx = [i for i, c in enumerate(self.cols) if not c["key"]]
        self.filter = validate(filter_ast, {c["id"]: c["fam"] for c in self.cols}) if filter_ast else None
        self.sql = {}
        for side, d, dial in (("source", ds["source"], src_dialect), ("target", ds["target"], tgt_dialect)):
            frm, _ = dataset_from(d, dial)
            sel = ", ".join(f"{col_ref(c[side + '_alias'], c[side], dial)} AS c{i}" for i, c in enumerate(self.cols))
            prm = Params(dial)
            exprs = {c["id"]: col_ref(c[side + "_alias"], c[side], dial) for c in self.cols}
            where = compile_filter(self.filter, exprs, prm)
            self.sql[side] = {"sql": f"SELECT {sel} FROM {frm}" + (f" WHERE {where}" if where else ""), "params": prm.values, "from": frm, "where": where,
                              "key_exprs": [exprs[self.cols[i]["id"]] for i in self.key_idx]}

    def meta(self) -> Dict[str, Any]:
        return {"columns": [{k: c[k] for k in ("id", "source", "target", "source_type", "target_type", "fam", "mask", "key")} for c in self.cols],
                "filter": describe(self.filter, {c["id"]: c["source"] for c in self.cols}) if self.filter else None, "policy": self.policy, "fallback_fingerprint": self.fallback}


class BucketWriter:
    """Appends records to P bucket files with bounded buffering (few open files, bounded memory)."""

    def __init__(self, folder: str, side: str, n: int, flush_bytes: int = 1 << 20, total_bytes: int = 64 << 20):
        os.makedirs(folder, exist_ok=True)
        self.paths = [os.path.join(folder, f"{side}_{i:04d}.bin") for i in range(n)]
        for p in self.paths:
            open(p, "wb").close()
        self.buf = [bytearray() for _ in range(n)]
        self.total, self.flush_bytes, self.total_bytes = 0, flush_bytes, total_bytes
        self.rows = [0] * n

    def add(self, b: int, rec: bytes) -> None:
        blob = len(rec).to_bytes(4, "big") + rec
        self.buf[b] += blob
        self.rows[b] += 1
        self.total += len(blob)
        if len(self.buf[b]) >= self.flush_bytes:
            self._flush(b)
        elif self.total >= self.total_bytes:
            for i in range(len(self.buf)):
                self._flush(i)

    def _flush(self, b: int) -> None:
        if self.buf[b]:
            with open(self.paths[b], "ab") as f:
                f.write(self.buf[b])
            self.total -= len(self.buf[b])
            self.buf[b] = bytearray()

    def close(self) -> None:
        for i in range(len(self.buf)):
            self._flush(i)


def read_bucket(path: str):
    with open(path, "rb") as f:
        while True:
            h = f.read(4)
            if not h:
                return
            yield marshal.loads(f.read(int.from_bytes(h, "big")))


def identity(dataset_id: str, key: str, dtype: str, cols: List[str]) -> str:
    return hashlib.sha1(f"{dataset_id}\x1f{key}\x1f{dtype}\x1f{','.join(sorted(cols))}".encode()).hexdigest()


class DatasetJob:
    def __init__(self, store: Store, run: Dict[str, Any], plan: DatasetPlan, src: Adapter, tgt: Adapter, pol: Dict[str, Any],
                 progress: Callable[[Dict[str, Any]], Awaitable[str]], est_rows: int):
        self.s, self.run, self.plan, self.src, self.tgt, self.pol, self.progress = store, run, plan, src, tgt, pol, progress
        self.rid, self.did = run["id"], plan.id
        self.folder = os.path.join(WORK_DIR, f"run_{self.rid}", plan.id)
        self.P = max(1, min(512, math.ceil(max(est_rows, 1) / max(1000, int(pol["rows_per_bucket"])))))
        self.cap = int(pol["max_stored_differences"])
        self.stored = 0
        self.counts = {k: 0 for k in CLASSES}
        self.rows = {"source": 0, "target": 0}
        self.null_diffs: List[Dict[str, Any]] = []

    # ---- records ----
    def _row_record(self, row: tuple, side: str):
        p, pol = self.plan, self.plan.policy
        ops = "st" if side == "source" else "tt"
        cs, disp = [], []
        for i, c in enumerate(p.cols):
            raw = row[i]
            v = C.apply_transforms(raw, c[ops]) if c[ops] else raw
            cs.append(C.canon(v, c["fam"], pol))
            disp.append(None if raw is None else (C.MASK if c["mask"] else C.display(raw)))
        if p.fallback:
            kc = [cs[i] for i in range(len(cs))]
            key = C.fingerprint(kc)
            ktext = "fp:" + key.hex()[:16]
        else:
            kc = [cs[i] for i in p.key_idx]
            key = C.encode_key(kc)
            ktext = C.key_text(kc) if key is not None else ""
        raw_key = "\x1f".join("∅" if row[i] is None else str(row[i]) for i in p.key_idx) if not p.fallback else ktext
        fp = C.fingerprint([cs[i] for i in p.cmp_idx])
        rawfp = hashlib.blake2b("\x1f".join(repr(row[i]) for i in p.cmp_idx).encode(), digest_size=8).digest()
        return key, ktext, raw_key, fp, rawfp, cs, disp

    # ---- phase 1: extraction ----
    async def extract(self, resume_parts: Dict[int, Dict[str, Any]]) -> None:
        done = {s for s, n in (("source", -2), ("target", -1)) if resume_parts.get(n, {}).get("status") == "completed"
                and all(os.path.exists(p) for p in (resume_parts[n].get("checkpoint") or {}).get("files", ["/nonexistent"]))}
        if len(done) == 2:
            self.P = int(resume_parts[-2]["checkpoint"]["buckets"])
            for s, n in (("source", -2), ("target", -1)):
                self.rows[s] = int(resume_parts[n]["rows"])
                self.counts["null_key"] += int(resume_parts[n]["checkpoint"].get("null_keys", 0))
            await self.s.event(self.rid, f"{self.plan.name}: extraction reused from the checkpoint ({self.rows['source']:,} + {self.rows['target']:,} rows)")
            return
        # an incomplete extraction is redone from the start, under this worker's snapshot, for both sides together
        shutil.rmtree(self.folder, ignore_errors=True)
        await self.s.exec("DELETE FROM dbc_differences WHERE run_id = :r AND dataset_id = :d", r=self.rid, d=self.did)
        await self.s.exec("DELETE FROM dbc_partitions WHERE run_id = :r AND dataset_id = :d", r=self.rid, d=self.did)
        for n in (-2, -1):
            await self.s.exec("INSERT INTO dbc_partitions (run_id, dataset_id, part_no, status, started_at, attempts, worker) VALUES (:r, :d, :n, 'running', now(), 1, :w)",
                              r=self.rid, d=self.did, n=n, w=self.run.get("owner", ""))
        writers = {s: BucketWriter(self.folder, s, self.P) for s in ("source", "target")}
        nulls = {"source": 0, "target": 0}
        t0 = time.monotonic()
        last = [0.0]
        max_rows = int(self.pol.get("max_run_rows") or 0)

        async def side(name: str, ad: Adapter):
            q = self.plan.sql[name]
            w = writers[name]
            async for batch in ad.stream(q["sql"], q["params"], int(self.pol["fetch_size"])):
                for r in batch:
                    key, ktext, raw_key, fp, rawfp, cs, disp = self._row_record(r, name)
                    if key is None:
                        nulls[name] += 1
                        self.counts["null_key"] += 1
                        if self.stored + len(self.null_diffs) < self.cap:
                            kd = [None if cs[i] is None else cs[i][1] for i in self.plan.key_idx]
                            self.null_diffs.append(self._diff(-3 if name == "source" else -4, "null_key", C.key_text([cs[i] for i in self.plan.key_idx]), kd, [],
                                                              self._named(disp) if name == "source" else None, self._named(disp) if name == "target" else None,
                                                              extra={"side": name}, ident_key=f"{name}:{fp.hex()}"))   # null keys: tell rows apart by their content
                        continue
                    w.add(C.bucket_of(key, self.P), marshal.dumps((key, ktext, raw_key, fp, rawfp, [None if x is None else list(x) for x in cs], disp)))
                self.rows[name] += len(batch)
                if max_rows and self.rows[name] > max_rows:
                    raise AdapterError("row_limit", f"{self.plan.name}: the {name} side has more than {max_rows:,} rows (policy max_run_rows)")
                now = time.monotonic()
                if now - last[0] >= 1.0:
                    last[0] = now
                    st = await self.progress({"phase": "extracting", "dataset": self.plan.name, "rows_source": self.rows["source"], "rows_target": self.rows["target"],
                                              "throughput": round((self.rows["source"] + self.rows["target"]) / max(0.001, now - t0))})
                    if st in ("cancel_requested",):
                        raise Stop("cancel")
            w.close()

        # both sides at once: less time between the two read moments, and the two databases work in parallel
        results = await asyncio.gather(side("source", self.src), side("target", self.tgt), return_exceptions=True)
        errs = [e for e in results if isinstance(e, BaseException)]
        if errs:
            for w in writers.values():
                w.close()
            raise next((e for e in errs if isinstance(e, Stop)), errs[0])
        if self.null_diffs:
            await self._persist(self.null_diffs)
            self.null_diffs = []
        for s, n in (("source", -2), ("target", -1)):
            cp = {"buckets": self.P, "files": writers[s].paths, "null_keys": nulls[s], "bucket_rows": writers[s].rows}
            await self.s.exec("UPDATE dbc_partitions SET status = 'completed', rows = :rows, checkpoint = CAST(:cp AS JSONB), finished_at = now() "
                              "WHERE run_id = :r AND dataset_id = :d AND part_no = :n", rows=self.rows[s], cp=js(cp), r=self.rid, d=self.did, n=n)
        for b in range(self.P):
            await self.s.exec("INSERT INTO dbc_partitions (run_id, dataset_id, part_no, status) VALUES (:r, :d, :b, 'pending') ON CONFLICT DO NOTHING",
                              r=self.rid, d=self.did, b=b)
        await self.s.event(self.rid, f"{self.plan.name}: read {self.rows['source']:,} source and {self.rows['target']:,} target rows into {self.P} partition(s)")

    # ---- phase 2: compare ----
    def _named(self, disp: List[Any]) -> Dict[str, Any]:
        return {c["id"]: d for c, d in zip(self.plan.cols, disp)}

    def _diff(self, part: int, dtype: str, ktext: str, kjson: Any, cols: List[Dict[str, Any]], src: Any, tgt: Any, extra: Optional[Dict] = None,
              ident_key: Optional[str] = None) -> Dict[str, Any]:
        changed = [c["id"] for c in cols if c.get("status") == "different"]
        payload_cols = cols + ([{"extra": extra}] if extra else [])
        return {"r": self.rid, "d": self.did, "p": part, "t": dtype, "k": ktext[:4000], "kj": js(kjson), "i": identity(self.did, ident_key or ktext, dtype, changed),
                "c": js(payload_cols), "s": js(src), "g": js(tgt)}

    async def _persist(self, diffs: List[Dict[str, Any]]) -> None:
        room = max(0, self.cap - self.stored)
        diffs = diffs[:room]
        if not diffs:
            return
        await self.s.many("INSERT INTO dbc_differences (run_id, dataset_id, part_no, diff_type, key_text, key_json, identity, columns, src, tgt) "
                          "VALUES (:r, :d, :p, :t, :k, CAST(:kj AS JSONB), :i, CAST(:c AS JSONB), CAST(:s AS JSONB), CAST(:g AS JSONB))", diffs)
        self.stored += len(diffs)

    def _compare_rows(self, s, t) -> Tuple[List[Dict[str, Any]], bool]:
        """Field-level comparison of two matched rows: per-column status and whether any column really differs."""
        cols, any_diff = [], False
        for i in self.plan.cmp_idx:
            c = self.plan.cols[i]
            a = None if s[5][i] is None else tuple(s[5][i])
            b = None if t[5][i] is None else tuple(t[5][i])
            if C.canon_eq(a, b):
                if s[6][i] != t[6][i] and not c["mask"]:
                    cols.append({"id": c["id"], "status": "normalized"})
            else:
                any_diff = True
                kind = "null_vs_value" if (a is None) != (b is None) else ("numeric" if a[0] == "n" and b[0] == "n" else
                                                                           "timestamp" if a[0] in "dt" and b[0] in "dt" else "value")
                cols.append({"id": c["id"], "status": "different", "kind": kind})
        return cols, any_diff

    async def compare_bucket(self, b: int) -> Dict[str, int]:
        cnt = {k: 0 for k in CLASSES}
        src: Dict[bytes, list] = {}
        tgt: Dict[bytes, list] = {}
        for rec in read_bucket(os.path.join(self.folder, f"source_{b:04d}.bin")):
            src.setdefault(rec[0], []).append(rec)
        for rec in read_bucket(os.path.join(self.folder, f"target_{b:04d}.bin")):
            tgt.setdefault(rec[0], []).append(rec)
        diffs: List[Dict[str, Any]] = []
        room = lambda: self.stored + len(diffs) < self.cap  # noqa: E731
        verify = bool(self.plan.policy["verify_identical"])
        for key in src.keys() | tgt.keys():
            s, t = src.get(key, []), tgt.get(key, [])
            ktext = (s or t)[0][1]
            kj = [x[1] for x in ((s or t)[0][5][i] or [None, None] for i in self.plan.key_idx)] if not self.plan.fallback else [ktext]
            if self.plan.fallback:
                # no key: identical rows match by fingerprint; extra copies are what one side has more of
                if len(s) > len(t):
                    for r in s[len(t):]:
                        cnt["missing_in_target"] += 1
                        if room(): diffs.append(self._diff(b, "missing_in_target", ktext, kj, [], self._named(r[6]), None))
                elif len(t) > len(s):
                    for r in t[len(s):]:
                        cnt["missing_in_source"] += 1
                        if room(): diffs.append(self._diff(b, "missing_in_source", ktext, kj, [], None, self._named(r[6])))
                cnt["identical"] += min(len(s), len(t))
                continue
            if len(s) > 1 or len(t) > 1:
                raw = {r[2] for r in s} | {r[2] for r in t}
                ambiguous = (len({r[2] for r in s}) > 1 or len({r[2] for r in t}) > 1) and len(raw) > 1
                dtype = "ambiguous" if ambiguous else "duplicate_key"
                cnt[dtype] += 1
                if room():
                    diffs.append(self._diff(b, dtype, ktext, kj, [], {"rows": [self._named(r[6]) for r in s[:5]], "count": len(s)},
                                            {"rows": [self._named(r[6]) for r in t[:5]], "count": len(t)},
                                            extra={"source_count": len(s), "target_count": len(t), "raw_keys": sorted(raw)[:5]}))
                continue
            if not t:
                cnt["missing_in_target"] += 1
                if room(): diffs.append(self._diff(b, "missing_in_target", ktext, kj, [], self._named(s[0][6]), None))
                continue
            if not s:
                cnt["missing_in_source"] += 1
                if room(): diffs.append(self._diff(b, "missing_in_source", ktext, kj, [], None, self._named(t[0][6])))
                continue
            sr, tr = s[0], t[0]
            if sr[3] == tr[3] and not verify:
                cnt["identical_normalized" if sr[4] != tr[4] else "identical"] += 1
                continue
            cols, differ = self._compare_rows(sr, tr)
            if not differ:
                cnt["identical_normalized" if any(c["status"] == "normalized" for c in cols) else "identical"] += 1
                continue
            cnt["modified"] += 1
            if room():
                diffs.append(self._diff(b, "modified", ktext, kj, cols, self._named(sr[6]), self._named(tr[6])))
        await self._persist(diffs)
        return cnt

    async def compare(self, resume_parts: Dict[int, Dict[str, Any]]) -> None:
        self.stored = int(await self.s.val("SELECT COUNT(*) FROM dbc_differences WHERE run_id = :r AND dataset_id = :d", r=self.rid, d=self.did) or 0)
        parts = {r["part_no"]: r for r in await self.s.all("SELECT part_no, status, checkpoint FROM dbc_partitions WHERE run_id = :r AND dataset_id = :d AND part_no >= 0",
                                                            r=self.rid, d=self.did)}
        t0 = time.monotonic()
        done = 0
        for b in range(self.P):
            if parts.get(b, {}).get("status") == "completed":
                for k, v in (parts[b]["checkpoint"] or {}).get("counts", {}).items():
                    self.counts[k] = self.counts.get(k, 0) + int(v)
                done += 1
                continue
            st = await self.progress({"phase": "comparing", "dataset": self.plan.name, "partitions_done": done, "partitions_total": self.P,
                                      "rows_source": self.rows["source"], "rows_target": self.rows["target"],
                                      "throughput": round((self.rows["source"] + self.rows["target"]) * done / max(1, self.P) / max(0.001, time.monotonic() - t0))})
            if st == "cancel_requested":
                raise Stop("cancel")
            if st == "pause_requested":
                raise Stop("pause")
            # idempotent: forget anything a previous attempt of this bucket stored
            removed = await self.s.exec("DELETE FROM dbc_differences WHERE run_id = :r AND dataset_id = :d AND part_no = :b", r=self.rid, d=self.did, b=b)
            self.stored -= removed
            await self.s.exec("UPDATE dbc_partitions SET status = 'running', attempts = attempts + 1, started_at = now(), worker = :w WHERE run_id = :r AND dataset_id = :d AND part_no = :b",
                              r=self.rid, d=self.did, b=b, w=self.run.get("owner", ""))
            cnt = await self.compare_bucket(b)
            rows = sum(v for k, v in cnt.items())
            await self.s.exec("UPDATE dbc_partitions SET status = 'completed', rows = :n, checkpoint = CAST(:cp AS JSONB), finished_at = now() "
                              "WHERE run_id = :r AND dataset_id = :d AND part_no = :b", n=rows, cp=js({"counts": cnt}), r=self.rid, d=self.did, b=b)
            for k, v in cnt.items():
                self.counts[k] += v
            done += 1

    def summary(self) -> Dict[str, Any]:
        c = dict(self.counts)
        c["rows_source"], c["rows_target"] = self.rows["source"], self.rows["target"]
        c["matched_keys"] = c["identical"] + c["identical_normalized"] + c["modified"]
        c["differences"] = sum(c[k] for k in ("modified", "missing_in_source", "missing_in_target", "duplicate_key", "null_key", "ambiguous", "read_failure"))
        return c

    def cleanup(self) -> None:
        shutil.rmtree(self.folder, ignore_errors=True)
