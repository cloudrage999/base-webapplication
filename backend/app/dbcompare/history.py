"""Comparing two runs (new / resolved / persistent / changed) and trends over a project's runs."""
from __future__ import annotations

from typing import Any, Dict, List

from .store import Store

FINISHED = ("completed", "completed_with_warnings", "partially_completed")


def compatibility(a: Dict[str, Any], b: Dict[str, Any], ds_a: List[Dict[str, Any]], ds_b: List[Dict[str, Any]],
                  doc_a: Dict[str, Any], doc_b: Dict[str, Any]) -> Dict[str, Any]:
    """Whether two runs can be compared directly, and why not when they cannot."""
    reasons, notes = [], []
    if a["project_id"] != b["project_id"]:
        reasons.append("The runs belong to different projects.")
    if a["mapping_id"] != b["mapping_id"]:
        reasons.append("The runs use different mappings, so their keys and columns do not mean the same thing.")
    if a["canon_version"] != b["canon_version"]:
        reasons.append(f"The normalization rules differ ({a['canon_version']} vs {b['canon_version']}).")
    if a["status"] not in FINISHED or b["status"] not in FINISHED:
        reasons.append("Both runs must have finished (completed or partially completed).")
    ca, cb = a["config"], b["config"]
    if (ca.get("policy") or {}) != (cb.get("policy") or {}):
        reasons.append("The normalization policy differs (whitespace, case, precision ...): the same data can classify differently.")
    fa = ca.get("filters") if ca.get("mode") == "filtered" else None
    fb = cb.get("filters") if cb.get("mode") == "filtered" else None
    if (fa or {}) != (fb or {}):
        reasons.append("The filters differ, so the runs looked at different rows.")
    if a["mapping_version_id"] != b["mapping_version_id"]:
        by_a = {d["id"]: d for d in doc_a.get("datasets", [])}
        by_b = {d["id"]: d for d in doc_b.get("datasets", [])}
        changed = [d for d in set(by_a) & set(by_b) if _shape(by_a[d]) != _shape(by_b[d])]
        if changed:
            reasons.append(f"The mapping changed between the versions for: {', '.join(sorted(changed)[:5])} (keys, columns or transformations).")
        else:
            notes.append("Different mapping versions, but the compared datasets are mapped the same way.")
    common = {d["dataset_id"] for d in ds_a} & {d["dataset_id"] for d in ds_b}
    if not common:
        reasons.append("The runs have no dataset in common.")
    elif len(common) < max(len(ds_a), len(ds_b)):
        notes.append(f"Only the {len(common)} dataset(s) present in both runs are compared.")
    trunc = [d["name"] for d in ds_a + ds_b if d.get("truncated") and d["dataset_id"] in common]
    if trunc:
        notes.append("Some datasets kept only part of their difference details (stored-detail limit): their new/resolved figures are partial.")
    return {"comparable": not reasons, "reasons": reasons, "notes": notes, "common_datasets": sorted(common), "partial": bool(trunc)}


def _shape(ds: Dict[str, Any]) -> Any:
    cols = sorted((c["id"], c["source"].get("column"), c["target"].get("column"), str(c.get("source_transform")), str(c.get("target_transform")), c.get("status") != "rejected")
                  for c in ds.get("columns", []))
    return (tuple(ds.get("key") or []), tuple(cols), str(ds.get("source")), str(ds.get("target")), str(ds.get("policy")))


async def compare_runs(s: Store, a_id: int, b_id: int, sample: int = 50) -> Dict[str, Any]:
    a = await s.one("SELECT * FROM dbc_runs WHERE id = :i", i=a_id)
    b = await s.one("SELECT * FROM dbc_runs WHERE id = :i", i=b_id)
    if not a or not b:
        raise LookupError("run not found")
    ds_a = await s.all("SELECT dataset_id, name, truncated, counts FROM dbc_run_datasets WHERE run_id = :r", r=a_id)
    ds_b = await s.all("SELECT dataset_id, name, truncated, counts FROM dbc_run_datasets WHERE run_id = :r", r=b_id)
    va = await s.one("SELECT doc FROM dbc_mapping_versions WHERE id = :v", v=a["mapping_version_id"])
    vb = await s.one("SELECT doc FROM dbc_mapping_versions WHERE id = :v", v=b["mapping_version_id"])
    comp = compatibility(a, b, ds_a, ds_b, va["doc"], vb["doc"])
    out: Dict[str, Any] = {"a": _brief(a), "b": _brief(b), "compatibility": comp}
    if not comp["comparable"]:
        return out
    common = comp["common_datasets"]
    # identity = dataset | key | type | changed columns  -> persistent when present in both runs
    q = """
    WITH a AS (SELECT DISTINCT identity, dataset_id, key_text, diff_type FROM dbc_differences WHERE run_id = :a AND dataset_id = ANY(:ds)),
         b AS (SELECT DISTINCT identity, dataset_id, key_text, diff_type FROM dbc_differences WHERE run_id = :b AND dataset_id = ANY(:ds))
    SELECT
      (SELECT COUNT(*) FROM a JOIN b USING (identity)) AS persistent,
      (SELECT COUNT(*) FROM b WHERE identity NOT IN (SELECT identity FROM a)
                              AND (dataset_id, key_text) NOT IN (SELECT dataset_id, key_text FROM a)) AS new,
      (SELECT COUNT(*) FROM a WHERE identity NOT IN (SELECT identity FROM b)
                              AND (dataset_id, key_text) NOT IN (SELECT dataset_id, key_text FROM b)) AS resolved,
      (SELECT COUNT(*) FROM b WHERE identity NOT IN (SELECT identity FROM a)
                              AND (dataset_id, key_text) IN (SELECT dataset_id, key_text FROM a)) AS changed
    """
    counts = await s.one(q, a=a_id, b=b_id, ds=common)
    out["counts"] = counts

    async def pick(kind: str) -> List[Dict[str, Any]]:
        if kind == "new":
            w = "d.run_id = :b AND d.identity NOT IN (SELECT identity FROM dbc_differences WHERE run_id = :a) AND (d.dataset_id, d.key_text) NOT IN (SELECT dataset_id, key_text FROM dbc_differences WHERE run_id = :a)"
        elif kind == "resolved":
            w = "d.run_id = :a AND d.identity NOT IN (SELECT identity FROM dbc_differences WHERE run_id = :b) AND (d.dataset_id, d.key_text) NOT IN (SELECT dataset_id, key_text FROM dbc_differences WHERE run_id = :b)"
        elif kind == "changed":
            w = "d.run_id = :b AND d.identity NOT IN (SELECT identity FROM dbc_differences WHERE run_id = :a) AND (d.dataset_id, d.key_text) IN (SELECT dataset_id, key_text FROM dbc_differences WHERE run_id = :a)"
        else:
            w = "d.run_id = :b AND d.identity IN (SELECT identity FROM dbc_differences WHERE run_id = :a)"
        return await s.all(f"SELECT d.id, d.dataset_id, d.diff_type, d.key_text, d.columns FROM dbc_differences d WHERE {w} AND d.dataset_id = ANY(:ds) ORDER BY d.id LIMIT :l",
                           a=a_id, b=b_id, ds=common, l=sample)
    out["samples"] = {k: await pick(k) for k in ("new", "resolved", "changed", "persistent")}
    per = []
    by_a = {d["dataset_id"]: d for d in ds_a}
    for d in ds_b:
        if d["dataset_id"] in by_a:
            ca, cb = by_a[d["dataset_id"]]["counts"] or {}, d["counts"] or {}
            per.append({"dataset_id": d["dataset_id"], "name": d["name"], "a": ca.get("differences", 0), "b": cb.get("differences", 0),
                        "delta": (cb.get("differences", 0) or 0) - (ca.get("differences", 0) or 0)})
    out["datasets"] = per
    return out


def _brief(r: Dict[str, Any]) -> Dict[str, Any]:
    return {k: r.get(k) for k in ("id", "name", "status", "created_at", "finished_at", "summary", "mapping_version_id", "canon_version")}


async def trends(s: Store, project_id: int, limit: int = 60) -> Dict[str, Any]:
    runs = await s.all("SELECT id, name, status, created_at, started_at, finished_at, summary, consistency, warnings, mapping_id FROM dbc_runs "
                       "WHERE project_id = :p AND status NOT IN ('queued', 'running', 'pause_requested', 'resume_requested', 'cancel_requested', 'paused') "
                       "ORDER BY id DESC LIMIT :l", p=project_id, l=limit)
    runs.reverse()
    series = []
    prev_by_mapping: Dict[int, int] = {}
    for r in runs:
        sm = r["summary"] or {}
        dur = (r["finished_at"] - r["started_at"]).total_seconds() if r["finished_at"] and r["started_at"] else None
        rows = (sm.get("rows_source") or 0) + (sm.get("rows_target") or 0)
        item = {"id": r["id"], "name": r["name"], "status": r["status"], "at": r["created_at"], "differences": sm.get("differences", 0),
                "modified": sm.get("modified", 0), "missing_in_source": sm.get("missing_in_source", 0), "missing_in_target": sm.get("missing_in_target", 0),
                "duration_s": dur, "throughput": round(rows / dur) if dur else None, "rows": rows,
                "consistency_warnings": len((r["consistency"] or {}).get("warnings", [])), "warnings": len(r["warnings"] or [])}
        if r["status"] in FINISHED and r["mapping_id"] in prev_by_mapping:
            try:
                d = await compare_runs(s, prev_by_mapping[r["mapping_id"]], r["id"], sample=0)
                if d["compatibility"]["comparable"]:
                    item["new"], item["resolved"] = d["counts"]["new"], d["counts"]["resolved"]
            except Exception:
                pass
        if r["status"] in FINISHED:
            prev_by_mapping[r["mapping_id"]] = r["id"]
        series.append(item)
    done = [r for r in runs if r["status"] != "cancelled"]
    ok = sum(1 for r in done if r["status"] in ("completed", "completed_with_warnings"))
    by_ds = await s.all("SELECT d.name, r.id AS run_id, (d.counts->>'differences')::bigint AS differences FROM dbc_run_datasets d JOIN dbc_runs r ON r.id = d.run_id "
                        "WHERE r.project_id = :p ORDER BY r.id DESC LIMIT 400", p=project_id)
    by_col = await s.all("SELECT r.id AS run_id, c->>'id' AS column_id, COUNT(*) AS n FROM dbc_differences x JOIN dbc_runs r ON r.id = x.run_id "
                         "CROSS JOIN LATERAL jsonb_array_elements(x.columns) c WHERE r.project_id = :p AND x.diff_type = 'modified' AND c->>'status' = 'different' "
                         "AND r.id IN (SELECT id FROM dbc_runs WHERE project_id = :p ORDER BY id DESC LIMIT 10) GROUP BY 1, 2 ORDER BY 3 DESC LIMIT 200", p=project_id)
    return {"runs": series, "success_rate": round(ok / len(done), 3) if done else None, "by_dataset": by_ds, "by_column": by_col}
