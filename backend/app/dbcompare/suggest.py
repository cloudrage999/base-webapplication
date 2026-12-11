"""Mapping suggestions, schema differences and mapping validation.

Suggestions are only proposals ("suggested", with a confidence score, reasons, warnings and alternatives). Nothing here
ever accepts a mapping: approval needs every column mapping accepted or manually defined by a person.
"""
from __future__ import annotations

import difflib
import re
import uuid
from typing import Any, Dict, Iterable, List, Optional, Tuple

from .canon import compatibility, validate_transforms

_SPLIT = re.compile(r"[^a-z0-9]+")
_ABBREV = {"no": "number", "num": "number", "nbr": "number", "qty": "quantity", "amt": "amount", "dt": "date", "ts": "timestamp", "desc": "description",
           "cust": "customer", "acct": "account", "addr": "address", "id": "id", "cd": "code", "txn": "transaction", "trx": "transaction", "ord": "order",
           "prc": "price", "px": "price", "sz": "size", "usr": "user", "upd": "updated", "crt": "created", "tm": "time", "cnt": "count", "pct": "percent"}


def tokens(name: str) -> List[str]:
    s = re.sub(r"([a-z])([A-Z])", r"\1_\2", name or "").lower()
    return [_ABBREV.get(t, t) for t in _SPLIT.split(s) if t]


def norm(name: str) -> str:
    return "_".join(tokens(name))


def name_sim(a: str, b: str) -> float:
    na, nb = norm(a), norm(b)
    if na == nb:
        return 1.0
    ta, tb = set(na.split("_")), set(nb.split("_"))
    jac = len(ta & tb) / max(1, len(ta | tb))
    seq = difflib.SequenceMatcher(None, na, nb).ratio()
    # one name contained in the other (name / full_name, email / email_address, active / is_active): strong evidence
    contained = 0.8 if ta and tb and (ta <= tb or tb <= ta) else 0.0
    return max(jac, seq * 0.95, contained)


def _col_index(table: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    return {c["name"]: c for c in table.get("columns", [])}


def find_table(meta: Dict[str, Any], schema: str, table: str) -> Optional[Dict[str, Any]]:
    for s in meta.get("schemas", []):
        if s["name"] == schema:
            for t in s["tables"]:
                if t["name"] == table:
                    return t
    return None


# ---- table pairing ----------------------------------------------------------------------------------------------------------------
def suggest_tables(src_meta: Dict[str, Any], tgt_meta: Dict[str, Any], src_schema: Optional[str], tgt_schema: Optional[str], limit: int = 500) -> List[Dict[str, Any]]:
    """Best target table for each source table: name similarity plus column-name overlap. One target per source, greedy by score."""
    def tables(meta, schema):
        for s in meta.get("schemas", []):
            if schema in (None, "", s["name"]):
                for t in s["tables"]:
                    yield s["name"], t
    src = list(tables(src_meta, src_schema))[:2000]
    tgt = list(tables(tgt_meta, tgt_schema))[:2000]
    tcols = {(ts, t["name"]): [c["name"] for c in t["columns"]] for ts, t in tgt}
    cands = []
    for ss, s in src:
        scols = [c["name"] for c in s["columns"]]
        for ts, t in tgt:
            ns = name_sim(s["name"], t["name"])
            tc = tcols[(ts, t["name"])]
            if not scols or not tc:
                continue
            # fuzzy column overlap: how well each column finds a similarly named partner, both ways
            fwd = sum(max(name_sim(a, b) for b in tc) for a in scols) / len(scols)
            back = sum(max(name_sim(b, a) for a in scols) for b in tc) / len(tc)
            overlap = min(fwd, back)
            score = 0.45 * ns + 0.55 * overlap
            if score >= 0.5:
                reasons = []
                if ns == 1: reasons.append("same table name")
                elif ns >= 0.7: reasons.append(f"similar table name ({ns:.0%})")
                if overlap >= 0.5: reasons.append(f"columns correspond ({overlap:.0%} name similarity)")
                cands.append((score, ss, s, ts, t, reasons))
    cands.sort(key=lambda x: -x[0])
    used_s, used_t, out = set(), set(), []
    for score, ss, s, ts, t, reasons in cands:
        if (ss, s["name"]) in used_s or (ts, t["name"]) in used_t:
            continue
        used_s.add((ss, s["name"])); used_t.add((ts, t["name"]))
        out.append({"source": {"schema": ss, "table": s["name"]}, "target": {"schema": ts, "table": t["name"]}, "confidence": round(score, 3), "reasons": reasons})
        if len(out) >= limit:
            break
    return out


# ---- column suggestions -----------------------------------------------------------------------------------------------------------
def suggest_columns(src_cols: List[Dict[str, Any]], tgt_cols: List[Dict[str, Any]], src_pk: Iterable[str] = (), tgt_pk: Iterable[str] = (),
                    dictionary: Optional[Dict[Tuple[str, str], Tuple[int, int]]] = None) -> List[Dict[str, Any]]:
    """For each source column the best target column, with confidence, reasons, warnings and alternatives.

    src_cols / tgt_cols carry: alias, name, family, type, length, precision, scale, nullable, ordinal, comment."""
    dictionary = dictionary or {}
    spk, tpk = set(src_pk), set(tgt_pk)
    n_s, n_t = max(1, len(src_cols)), max(1, len(tgt_cols))
    scored = []
    for s in src_cols:
        opts = []
        for t in tgt_cols:
            reasons, warnings = [], []
            ns = name_sim(s["name"], t["name"])
            comp = compatibility(s["family"], t["family"])
            tc = 1.0 if comp == "exact" else 0.6 if comp == "compatible" else 0.0
            pk = 1.0 if (s["name"] in spk) and (t["name"] in tpk) else 0.0
            ords = 1 - abs((s.get("ordinal") or 0) / n_s - (t.get("ordinal") or 0) / n_t)
            has_comments = bool(s.get("comment") and t.get("comment"))
            cs = name_sim(s["comment"], t["comment"]) if has_comments else 0.0
            # without comments on both sides their weight goes to the name, so a perfect match can reach 100 %
            score = (0.6 * ns + 0.08 * cs if has_comments else 0.68 * ns) + 0.18 * tc + 0.08 * pk + 0.06 * ords
            acc, rej = dictionary.get((norm(s["name"]), norm(t["name"])), (0, 0))
            if acc > rej:
                score = min(1.0, score + 0.25); reasons.append(f"accepted before in this project ({acc}×)")
            elif rej > acc:
                score *= 0.4; warnings.append(f"rejected before in this project ({rej}×)")
            if ns == 1: reasons.append("same name")
            elif ns >= 0.75: reasons.append(f"similar name ({ns:.0%})")
            if comp == "exact": reasons.append(f"same type family ({s['family']})")
            elif comp == "compatible": warnings.append(f"type {s['type']} vs {t['type']}: compared after normalization")
            else: warnings.append(f"incompatible types {s['type']} vs {t['type']}")
            if pk: reasons.append("both are primary-key columns")
            if cs >= 0.6: reasons.append("similar comments")
            if s.get("precision") and t.get("precision") and (s.get("precision"), s.get("scale")) != (t.get("precision"), t.get("scale")):
                warnings.append(f"precision/scale differ ({s['precision']},{s.get('scale')} vs {t['precision']},{t.get('scale')})")
            if s.get("length") and t.get("length") and t["length"] < s["length"]:
                warnings.append(f"target is shorter ({t['length']} < {s['length']}): values may be truncated there")
            if comp == "incompatible":
                score *= 0.3
            opts.append((score, t, reasons, warnings))
        opts.sort(key=lambda x: -x[0])
        if opts and opts[0][0] >= 0.55:
            scored.append((opts[0][0], s, opts))
    # one target column per source column, best first
    scored.sort(key=lambda x: -x[0])
    used, out = set(), []
    for score, s, opts in scored:
        best = next((o for o in opts if (o[1]["alias"], o[1]["name"]) not in used and o[0] >= 0.55), None)
        if not best:
            continue
        used.add((best[1]["alias"], best[1]["name"]))
        out.append({"id": "cm_" + uuid.uuid4().hex[:10], "source": {"alias": s["alias"], "column": s["name"]}, "target": {"alias": best[1]["alias"], "column": best[1]["name"]},
                    "source_transform": [], "target_transform": [], "compare": True, "mask": False,
                    "status": "suggested", "confidence": round(best[0], 3), "reasons": best[2], "warnings": best[3],
                    "alternatives": [{"alias": o[1]["alias"], "column": o[1]["name"], "confidence": round(o[0], 3)} for o in opts[:4] if o is not best][:3]})
    return out


def suggest_key(colmaps: List[Dict[str, Any]], src_table: Optional[Dict[str, Any]], tgt_table: Optional[Dict[str, Any]]) -> Tuple[List[str], str]:
    """Column-mapping ids for a matching key: the source primary key when every column of it is mapped, else a unique key."""
    def mapped(cols, side):
        ids = []
        for c in cols:
            m = next((x for x in colmaps if x[side]["column"] == c and x["status"] != "rejected"), None)
            if not m:
                return None
            ids.append(m["id"])
        return ids
    for tbl, side, label in ((src_table, "source", "source primary key"), (tgt_table, "target", "target primary key")):
        if tbl and tbl.get("pk"):
            ids = mapped(tbl["pk"], side)
            if ids:
                return ids, label
    for tbl, side in ((src_table, "source"), (tgt_table, "target")):
        for u in (tbl or {}).get("uniques", []):
            ids = mapped(u, side)
            if ids:
                return ids, f"{side} unique constraint"
    for m in colmaps:
        if norm(m["source"]["column"]) in ("id",) and m["status"] != "rejected":
            return [m["id"]], "a column named id (no declared key: validate it before running)"
    return [], ""


# ---- schema differences (side by side) --------------------------------------------------------------------------------------------
def table_diff(src: Dict[str, Any], tgt: Dict[str, Any]) -> Dict[str, Any]:
    """Column-by-column differences between two tables: identical, type/precision/nullable differences, missing, additional,
    suspected renames, key differences."""
    s_cols, t_cols = _col_index(src), _col_index(tgt)
    s_norm = {norm(n): n for n in s_cols}
    t_norm = {norm(n): n for n in t_cols}
    rows, matched_t = [], set()
    for nn, sn in s_norm.items():
        tn = t_norm.get(nn)
        if not tn:
            continue
        matched_t.add(tn)
        s, t = s_cols[sn], t_cols[tn]
        issues = []
        comp = compatibility(s["family"], t["family"])
        if comp == "incompatible": issues.append("type_mismatch")
        elif s["type"].lower() != t["type"].lower(): issues.append("type_differs")
        if (s.get("precision"), s.get("scale")) != (t.get("precision"), t.get("scale")) and (s.get("precision") or t.get("precision")): issues.append("precision_scale")
        if s.get("length") != t.get("length") and (s.get("length") and t.get("length")): issues.append("length")
        if s.get("nullable") != t.get("nullable"): issues.append("nullable")
        if (sn in (src.get("pk") or [])) != (tn in (tgt.get("pk") or [])): issues.append("key")
        rows.append({"status": "identical" if not issues else "different", "issues": issues, "source": _brief(s), "target": _brief(t)})
    missing = [s_cols[n] for nn, n in s_norm.items() if nn not in t_norm]
    extra = [t_cols[n] for n in t_cols if n not in matched_t]
    # suspected renames: unmatched columns with compatible types and similar names / same position
    renames, used = [], set()
    for s in missing:
        best = None
        for t in extra:
            if t["name"] in used or compatibility(s["family"], t["family"]) == "incompatible":
                continue
            sc = name_sim(s["name"], t["name"]) + (0.2 if s.get("ordinal") == t.get("ordinal") else 0)
            if sc >= 0.55 and (best is None or sc > best[0]):
                best = (sc, t)
        if best:
            used.add(best[1]["name"])
            renames.append({"status": "renamed", "issues": ["suspected_rename"], "confidence": round(min(best[0], 1.0), 2), "source": _brief(s), "target": _brief(best[1])})
    ren_s = {r["source"]["name"] for r in renames}
    rows += renames
    rows += [{"status": "missing", "issues": ["missing_in_target"], "source": _brief(c), "target": None} for c in missing if c["name"] not in ren_s]
    rows += [{"status": "additional", "issues": ["missing_in_source"], "source": None, "target": _brief(c)} for c in extra if c["name"] not in used]
    counts: Dict[str, int] = {}
    for r in rows:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    key = {"source_pk": src.get("pk") or [], "target_pk": tgt.get("pk") or [], "same": [norm(x) for x in src.get("pk") or []] == [norm(x) for x in tgt.get("pk") or []]}
    return {"rows": rows, "counts": counts, "keys": key}


def _brief(c: Dict[str, Any]) -> Dict[str, Any]:
    return {k: c.get(k) for k in ("name", "type", "family", "length", "precision", "scale", "nullable", "ordinal", "comment")}


# ---- mapping validation -----------------------------------------------------------------------------------------------------------
_REL = {"1:1", "1:N", "N:1", "N:M"}
_STATUS = {"suggested", "accepted", "rejected", "manual", "needs_review"}


def side_columns(side: Dict[str, Any], meta: Dict[str, Any]) -> Dict[Tuple[str, str], Dict[str, Any]]:
    out = {}
    for t in side.get("tables") or []:
        tbl = find_table(meta, t.get("schema"), t.get("table"))
        if tbl:
            for c in tbl["columns"]:
                out[(t.get("alias") or "t0", c["name"])] = c
    return out


def validate_mapping(doc: Dict[str, Any], src_meta: Dict[str, Any], tgt_meta: Dict[str, Any], for_approval: bool = False) -> Dict[str, Any]:
    """Errors block versioning/approval; warnings are shown. Returns {"ok", "errors": [...], "warnings": [...], "datasets": {id: {...}}}."""
    from .filters import FilterError, dataset_from
    errors, warnings, per = [], [], {}
    ds_list = doc.get("datasets") or []
    if not isinstance(ds_list, list) or not ds_list:
        errors.append("The mapping has no datasets yet.")
    ids = set()
    for ds in ds_list if isinstance(ds_list, list) else []:
        e, w = [], []
        did, name = ds.get("id"), ds.get("name") or ds.get("id")
        if not did or not re.match(r"^[A-Za-z0-9_\-]{1,40}$", str(did)) or did in ids:
            e.append("invalid or repeated dataset id")
        ids.add(did)
        if ds.get("relation", "1:1") not in _REL:
            e.append("relation must be 1:1, 1:N, N:1 or N:M")
        if ds.get("relation") == "N:M":
            w.append("N:M datasets are modelled but compared as joined logical datasets; check the cardinality expectation")
        sides = {}
        for side_name, meta in (("source", src_meta), ("target", tgt_meta)):
            side = ds.get(side_name) or {}
            try:
                dataset_from(side, "postgres")
            except FilterError as ex:
                e.append(f"{side_name}: {ex}")
                continue
            for t in side.get("tables") or []:
                if not find_table(meta, t.get("schema"), t.get("table")):
                    e.append(f"{side_name} table {t.get('schema')}.{t.get('table')} is not in the schema snapshot (schema drift?)")
            sides[side_name] = side_columns(side, meta)
        cms = ds.get("columns") or []
        active = [c for c in cms if c.get("status") != "rejected"]
        if not active:
            e.append("no column mappings")
        seen_t = set()
        for c in cms:
            st = c.get("status")
            if st not in _STATUS:
                e.append(f"unknown mapping status {st!r}")
            if st == "rejected":
                continue
            sk = (c.get("source", {}).get("alias"), c.get("source", {}).get("column"))
            tk = (c.get("target", {}).get("alias"), c.get("target", {}).get("column"))
            sc, tc = sides.get("source", {}).get(sk), sides.get("target", {}).get(tk)
            if "source" in sides and not sc: e.append(f"source column {sk[0]}.{sk[1]} does not exist")
            if "target" in sides and not tc: e.append(f"target column {tk[0]}.{tk[1]} does not exist")
            if tk in seen_t: e.append(f"target column {tk[1]} is mapped twice")
            seen_t.add(tk)
            try:
                validate_transforms(c.get("source_transform")); validate_transforms(c.get("target_transform"))
            except ValueError as ex:
                e.append(f"{sk[1]} → {tk[1]}: {ex}")
            if sc and tc:
                comp = compatibility(sc["family"], tc["family"])
                if comp == "incompatible" and not (c.get("source_transform") or c.get("target_transform")):
                    e.append(f"{sk[1]} ({sc['type']}) and {tk[1]} ({tc['type']}) cannot be compared; add a transformation (to_text / to_number)")
                elif comp == "compatible" and sc["family"] != tc["family"]:
                    w.append(f"{sk[1]} → {tk[1]}: {sc['type']} vs {tc['type']} compared after normalization")
            if for_approval and st in ("suggested", "needs_review"):
                e.append(f"{sk[1]} → {tk[1]} is still {st.replace('_', ' ')}: accept or reject it before approving")
        key = ds.get("key") or []
        active_ids = {c.get("id") for c in active}
        if not key and not ds.get("fallback_fingerprint"):
            e.append("no matching key: choose key columns (or explicitly allow the fingerprint fallback)")
        for k in key:
            if k not in active_ids:
                e.append("a key column is not an active column mapping")
        if ds.get("fallback_fingerprint") and not key:
            w.append("no key: rows are matched by a fingerprint of all compared columns, so a changed row shows as one missing in each side")
        per[did] = {"errors": e, "warnings": w}
        errors += [f"{name}: {x}" for x in e]
        warnings += [f"{name}: {x}" for x in w]
    return {"ok": not errors, "errors": errors, "warnings": warnings, "datasets": per}


_FRAC = re.compile(r"timestamp\s*\((\d)\)", re.I)
_DIGITS = {"us": 6, "ms": 3, "s": 0}


def _frac(col: Dict[str, Any]) -> Optional[int]:
    """Fractional-second digits a timestamp column keeps (Oracle DATE keeps none)."""
    t = str(col.get("type") or "")
    if t.upper() == "DATE":
        return 0
    m = _FRAC.search(t)
    return int(m.group(1)) if m else 6


def precision_warnings(ds: Dict[str, Any], src_meta: Dict[str, Any], tgt_meta: Dict[str, Any], policy: Dict[str, Any]) -> List[str]:
    """Columns whose two sides keep different precision, where the policy compares more precisely than the coarser side can store:
    every value the coarser side rounded would be reported as modified. Said before the run, with the setting that fixes it."""
    from . import canon as C
    pol = C.policy_of({**(policy or {}), **(ds.get("policy") or {})})
    sc, tc = side_columns(ds["source"], src_meta), side_columns(ds["target"], tgt_meta)
    out: List[str] = []
    for m in ds.get("columns", []):
        if m.get("status") == "rejected" or not m.get("compare", True) or m.get("source_transform") or m.get("target_transform"):
            continue
        a, b = sc.get((m["source"]["alias"], m["source"]["column"])), tc.get((m["target"]["alias"], m["target"]["column"]))
        if not a or not b:
            continue
        fa, fb = a.get("family", ""), b.get("family", "")
        is_ts = lambda c: c.get("family", "").startswith("timestamp") or str(c.get("type", "")).upper() == "DATE"  # noqa: E731
        if is_ts(a) and is_ts(b):
            pa, pb = _frac(a), _frac(b)
            low = min(pa, pb)
            if pa != pb and _DIGITS[pol["timestamp_precision"]] > low:
                fix = "ms" if low >= 3 else "s"
                out.append(f"{m['source']['column']} ↔ {m['target']['column']}: one side keeps {pa} fractional-second digits, the other {pb}. At the current "
                           f"precision ({pol['timestamp_precision']}) every value the other side rounded is reported as modified: set timestamp precision to "
                           f"‘{fix}’ if that rounding is expected.")
        elif fa == "decimal" and fb == "decimal" and a.get("scale") is not None and b.get("scale") is not None and a["scale"] != b["scale"]:
            low = min(int(a["scale"]), int(b["scale"]))
            if pol["decimal_scale"] is None or int(pol["decimal_scale"]) > low:
                out.append(f"{m['source']['column']} ↔ {m['target']['column']}: scales differ ({a['scale']} vs {b['scale']}). Values with more than {low} decimal "
                           f"places on the finer side are reported as modified: set decimal places to {low} if the coarser side rounds by design.")
    return out
