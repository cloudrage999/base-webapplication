"""Grading engine: Layer 1 (outcome), Layer 2 (fields), fingerprints, comparison, outcome explorer.

Everything is streaming and array based so a million-order scenario costs memory proportional to the number
of ORDERS (a few dozen bytes each), never to the number of responses:

* ``OrderTable``  -- the scenario's orders as numpy columns (side, qty, price, instrument, cohort ...).
* ``Grader.feed`` -- called once per captured response, in arrival order.  Updates that order's running
  fingerprint (an incremental hash over the canonicalised, policy-filtered fields of each response in turn),
  its signature (0172>0105>...), executed quantity, reject code and the Layer 2 flags.
* ``Grader.finish`` -- a ``Grade``: per-order arrays + per-cohort aggregates.  A Grade is all that is needed to
  evaluate expectations and to compare against another run; it can be stored and reloaded.

Orders are paired with responses by POSITION: the recorder maps an order id to its index in the scenario with
a tiny block table (first id, count, offset), so no per-order mapping is ever held.
"""
from __future__ import annotations

import hashlib
import json
import re
import struct
import zlib
from collections import Counter
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

import numpy as np

from .fields import REQ_TYPES, RT_CODE, RT_NAME, OrderFields, canon, field_span, is_datetime, layout, price_micro, response_fields

ENGINE_VERSION = 3

# ----------------------------------------------------------------------------------------------------------
# order states
NO_RESPONSE, RESTING, PARTIAL, FILLED, REJECTED, OVERFILLED = range(6)
STATE_NAMES = ["no_response", "resting", "partial", "filled", "rejected", "overfilled"]
STATE_BY_NAME = {n: i for i, n in enumerate(STATE_NAMES)}
REJECT_TYPES = ("0144", "0147", "0182")

# ----------------------------------------------------------------------------------------------------------
# field policy


class Policy:
    """How each response field takes part in comparison.

    spec: {"<field>" | "<mtype>.<field>": {"mode": "exact"|"ignore"|"pattern"|"relational", "pattern": "<regex>"}}
    Default: dates/times ignored (volatile), everything else exact.  ``relational`` fields are left out of the
    fingerprint and are covered by Layer 2 rules instead.  A ``pattern`` field compares as "matches / does not
    match", so two runs agree when both values fit the pattern even if the values themselves differ.
    """

    EXACT, IGNORE, PATTERN = 0, 1, 2

    def __init__(self, spec: Optional[dict] = None, profiles: Optional[dict] = None):
        # profiles: {"0001": {"mode": "selected", "fields": ["0172.QTitTotOM", ...]}} -- per ORDER type (0001 / 0002 / 0003) the
        # response fields that take part in the comparison; "all" (dates and times left out) is the default and needs no entry
        self.profiles: Dict[str, dict] = {}
        for rt, pr in (profiles or {}).items():
            if rt in REQ_TYPES and pr.get("mode") == "selected":
                self.profiles[rt] = {"mode": "selected", "fields": frozenset(pr.get("fields") or [])}
        self.spec = {k: dict(v) for k, v in (spec or {}).items()}
        for k, v in self.spec.items():
            if v.get("mode") not in ("exact", "ignore", "pattern", "relational"):
                raise ValueError(f"policy {k}: mode must be exact, ignore, pattern or relational")
            if v["mode"] == "pattern":
                re.compile(v.get("pattern", ""))
        self._compiled: Dict[str, list] = {}

    def hash(self) -> str:
        body: list = [ENGINE_VERSION, self.spec]
        if self.profiles:
            body.append({rt: sorted(p["fields"]) for rt, p in sorted(self.profiles.items())})
        return hashlib.sha1(json.dumps(body, sort_keys=True).encode(), usedforsecurity=False).hexdigest()[:16]

    def _mode(self, mtype: str, name: str, rt: Optional[str] = None):
        prof = self.profiles.get(rt) if rt else None
        if prof is not None:   # the person chose which fields count for this order type: only those, dates and times included if chosen
            return (self.EXACT, None) if f"{mtype}.{name}" in prof["fields"] else (self.IGNORE, None)
        s = self.spec.get(f"{mtype}.{name}") or self.spec.get(name)
        if s is None:
            return (self.IGNORE, None) if is_datetime(mtype, name) else (self.EXACT, None)
        m = s["mode"]
        if m in ("ignore", "relational"):
            return self.IGNORE, None
        if m == "pattern":
            return self.PATTERN, re.compile(s.get("pattern", ""))
        return self.EXACT, None

    def compiled(self, mtype: str, rt: Optional[str] = None) -> list:
        rt = rt if rt in self.profiles else None
        key = f"{rt}|{mtype}"
        c = self._compiled.get(key)
        if c is None:
            c = []
            for name, a, b, kind in layout(mtype):
                mode, rx = self._mode(mtype, name, rt)
                if mode != self.IGNORE:
                    c.append((a, b, kind, mode, rx))
            self._compiled[key] = c
        return c


# ----------------------------------------------------------------------------------------------------------
# the scenario's orders as columns


class OrderTable:
    def __init__(self, n: int):
        self.n = n
        self.cohort = np.zeros(n, np.uint16)
        self.side = np.zeros(n, np.uint8)
        self.qty = np.zeros(n, np.uint64)
        self.price = np.full(n, -1, np.int64)
        self.otype = np.zeros(n, np.uint8)
        self.isin_id = np.zeros(n, np.uint16)
        self.mtype = np.zeros(n, np.uint8)      # request type: 1 = 0001, 2 = 0002, 3 = 0003, 0 = other
        self.isins: List[str] = [""]
        self.cohort_sizes: List[int] = []

    @classmethod
    def from_messages(cls, messages: Sequence[str], cohort_sizes: Sequence[int]) -> "OrderTable":
        if sum(cohort_sizes) != len(messages):
            raise ValueError("cohort sizes do not add up to the number of orders")
        t = cls(len(messages))
        t.cohort_sizes = list(cohort_sizes)
        ids: Dict[str, int] = {"": 0}
        side, qty, price, ot, isin, mts = [], [], [], [], [], []
        for m in messages:
            f = OrderFields(m)
            mts.append(RT_CODE[f.mt])
            side.append(ord(f.side) if f.side else 0)
            qty.append(f.qty)
            price.append(f.price)
            ot.append(ord(f.otype) if f.otype else 0)
            i = ids.get(f.isin)
            if i is None:
                i = ids[f.isin] = len(ids)
                t.isins.append(f.isin)
            isin.append(min(i, 65535))
        t.side[:] = side
        t.qty[:] = np.asarray(qty, np.uint64)
        t.price[:] = price
        t.otype[:] = ot
        t.isin_id[:] = isin
        t.mtype[:] = mts
        off = 0
        for ci, sz in enumerate(cohort_sizes):
            t.cohort[off:off + sz] = ci
            off += sz
        return t

    def mask(self, selector: Optional[dict] = None, cohort: Optional[int] = None) -> np.ndarray:
        m = np.ones(self.n, bool)
        if cohort is not None:
            m &= self.cohort == cohort
        for k, v in (selector or {}).items():
            if v in (None, ""):
                continue
            if k == "side":
                m &= self.side == ord(str(v)[0])
            elif k == "otype":
                m &= self.otype == ord(str(v)[0])
            elif k == "isin":
                m &= self.isin_id == (self.isins.index(v) if v in self.isins else 65535)
            elif k == "qty_min":
                m &= self.qty >= np.uint64(int(v))
            elif k == "qty_max":
                m &= self.qty <= np.uint64(int(v))
            elif k == "price_min":
                m &= self.price >= int(round(float(v) * 1_000_000))
            elif k == "price_max":
                m &= self.price <= int(round(float(v) * 1_000_000))
            else:
                raise ValueError(f"unknown selector key {k!r}")
        return m


# ----------------------------------------------------------------------------------------------------------
# grade


class Grade:
    """Per-order results of one run under one policy.  Plain arrays + small dicts; (de)serialisable."""
    ARRAYS = ("sig", "execq", "rej", "code", "acc", "echo", "fillv", "fp")

    def __init__(self, n: int):
        self.n = n
        self.sig = np.zeros(n, np.uint16)
        self.execq = np.zeros(n, np.uint64)
        self.rej = np.zeros(n, np.uint8)
        self.code = np.zeros(n, np.uint32)
        self.acc = np.zeros(n, np.uint8)       # a 0172 was seen
        self.echo = np.zeros(n, np.uint8)      # bit0 qty, bit1 side, bit2 instrument, bit3 price echo mismatch
        self.fillv = np.zeros(n, np.uint8)     # bit0 fill outside limit
        self.fp = np.zeros(n, np.uint64)
        self.sig_names: List[str] = [""]
        self.cohort_agg: Dict[int, dict] = {}
        self.meta: dict = {}                   # responses, orphans, probe, policy_hash, engine
        self.table: Optional[OrderTable] = None

    # -- derived --------------------------------------------------------------------------------------
    def state(self, table: OrderTable) -> np.ndarray:
        s = np.zeros(self.n, np.uint8)
        s[self.acc > 0] = RESTING
        has = self.execq > 0
        s[has & (self.execq < table.qty)] = PARTIAL
        s[has & (self.execq == table.qty)] = FILLED
        s[has & (self.execq > table.qty)] = OVERFILLED
        s[self.rej > 0] = REJECTED
        return s

    def outcome_keys(self, table: OrderTable) -> np.ndarray:
        """state*1_000_000 + reject code (0 unless rejected): one integer per order for pivoting."""
        st = self.state(table).astype(np.int64)
        return st * 1_000_000 + np.where(st == REJECTED, self.code.astype(np.int64) % 1_000_000, 0)

    # -- storage --------------------------------------------------------------------------------------
    def to_bytes(self) -> bytes:
        head = {"n": self.n, "sig_names": self.sig_names, "cohort_agg": {str(k): v for k, v in self.cohort_agg.items()},
                "meta": self.meta, "arrays": {a: str(getattr(self, a).dtype) for a in self.ARRAYS}}
        h = json.dumps(head).encode()
        body = b"".join(getattr(self, a).tobytes() for a in self.ARRAYS)
        return zlib.compress(struct.pack("<I", len(h)) + h + body, 3)

    @classmethod
    def from_bytes(cls, blob: bytes) -> "Grade":
        raw = zlib.decompress(blob)
        (hl,) = struct.unpack_from("<I", raw)
        head = json.loads(raw[4:4 + hl])
        g = cls(head["n"])
        g.sig_names = head["sig_names"]
        g.cohort_agg = {int(k): v for k, v in head["cohort_agg"].items()}
        g.meta = head["meta"]
        off = 4 + hl
        for a in cls.ARRAYS:
            dt = np.dtype(head["arrays"][a])
            nb = g.n * dt.itemsize
            setattr(g, a, np.frombuffer(raw, dt, g.n, off).copy())
            off += nb
        return g


# ----------------------------------------------------------------------------------------------------------
# streaming grader


class Grader:
    def __init__(self, table: OrderTable, policy: Optional[Policy] = None):
        self.t = table
        self.policy = policy or Policy()
        self.g = Grade(table.n)
        self.g.table = table
        self._trans: Dict[Tuple[int, str], int] = {}
        self._sig_names = self.g.sig_names
        self.responses = 0
        self.orphans = 0
        self.first_nseq: Optional[int] = None
        self.min_nseq: Optional[int] = None
        self._agg: Dict[int, List[int]] = {}   # cohort -> [fills, filled_qty, notional(qty*price_micro)]
        self._types: Counter = Counter()
        # local aliases for the hot loop
        self._side, self._qty, self._price = table.side, table.qty, table.price
        self._otype, self._isin = table.otype, table.isin_id
        self._cohort = table.cohort
        self._isins = table.isins
        self._mt = table.mtype

    def _next_sig(self, cur: int, mtype: str) -> int:
        k = (cur, mtype)
        nid = self._trans.get(k)
        if nid is None:
            name = (self._sig_names[cur] + ">" + mtype) if cur else mtype
            if len(self._sig_names) >= 65535:
                nid = 1  # overflow bucket; extremely unlikely (needs 65k distinct response sequences)
            else:
                self._sig_names.append(name)
                nid = len(self._sig_names) - 1
            self._trans[k] = nid
        return nid

    def feed(self, pos: int, mtype: str, data: str) -> None:
        g = self.g
        if pos < 0 or pos >= g.n:
            self.orphans += 1
            return
        self.responses += 1
        self._types[mtype] += 1
        g.sig[pos] = self._next_sig(int(g.sig[pos]), mtype)

        # ---- fingerprint: incremental hash over canonical, policy-filtered fields -------------------
        rt = RT_NAME[int(self._mt[pos])]
        comp = self.policy.compiled(mtype, rt)
        if comp or layout(mtype):
            parts = [mtype]
            for a, b, kind, mode, rx in comp:
                v = canon(kind, data[a:b])
                if mode == Policy.PATTERN:
                    v = "1" if rx.fullmatch(v) else "0"
                parts.append(v)
            payload = "|".join(parts).encode("utf-8", "replace")
        else:  # unknown type: whole text counts
            payload = (mtype + "|" + data.strip()).encode("utf-8", "replace")
        g.fp[pos] = int.from_bytes(hashlib.blake2b(payload, digest_size=8, key=int(g.fp[pos]).to_bytes(8, "big")).digest(), "big")

        # ---- Layer 1 / Layer 2 signals ---------------------------------------------------------------
        if mtype == "0172":
            g.acc[pos] = 1
            flags = 0
            if rt != "0003":   # a cancellation has no quantity, type or price to echo
                if canon("n", data[47:59]) != str(int(self._qty[pos])):
                    flags |= 1
                if data[59:60] != chr(int(self._side[pos])):
                    flags |= 2
                if data[35:47].strip() != self._isins[int(self._isin[pos])]:
                    flags |= 4
                if int(self._otype[pos]) == ord("L") and price_micro(data[60:70]) != int(self._price[pos]):
                    flags |= 8
            if flags:
                g.echo[pos] |= flags
            ns = data[28:34].strip()
            if ns.isdigit():
                v = int(ns)
                if self.first_nseq is None:
                    self.first_nseq = v
                if self.min_nseq is None or v < self.min_nseq:
                    self.min_nseq = v
        elif mtype == "0105":
            qs = data[49:61].strip()
            q = int(qs) if qs.isdigit() else 0
            pm = price_micro(data[61:71])
            g.execq[pos] = int(g.execq[pos]) + q
            a = self._agg.setdefault(int(self._cohort[pos]), [0, 0, 0])
            a[0] += 1
            a[1] += q
            a[2] += q * (pm if pm is not None else 0)
            lim = int(self._price[pos])
            if pm is not None and lim >= 0 and int(self._otype[pos]) == ord("L"):
                sd = chr(int(self._side[pos]))
                if (sd == "A" and pm > lim) or (sd == "V" and pm < lim):
                    g.fillv[pos] |= 1
        elif mtype in REJECT_TYPES:
            g.rej[pos] = 1
            cs = data[24:30].strip()
            g.code[pos] = int(cs) if cs.isdigit() else 999999

    def finish(self) -> Grade:
        g = self.g
        g.cohort_agg = {c: {"fills": a[0], "filled_qty": a[1], "notional": a[2],
                            "vwap": (a[2] / a[1] / 1_000_000) if a[1] else None} for c, a in sorted(self._agg.items())}
        g.meta = {"responses": self.responses, "orphans": self.orphans, "types": dict(self._types),
                  "probe": {"first_nseq": self.first_nseq, "min_nseq": self.min_nseq},
                  "policy_hash": self.policy.hash(), "engine": ENGINE_VERSION}
        return g


def grade_rows(table: OrderTable, rows: Iterable[Tuple[int, str, str]], policy: Optional[Policy] = None) -> Grade:
    gr = Grader(table, policy)
    for pos, mtype, data in rows:
        gr.feed(pos, mtype, data)
    return gr.finish()


# ----------------------------------------------------------------------------------------------------------
# expectations (Layer 1) and field rules (Layer 2)

LAYER1_KINDS = {"state", "count", "signature"}
LAYER2_KINDS = {"echo", "fill_qty", "fill_price", "aggregate"}


def _examples(mask: np.ndarray, k: int = 5) -> List[int]:
    return [int(i) for i in np.flatnonzero(mask)[:k]]


def evaluate_rules(grade: Grade, table: OrderTable, rules: Sequence[dict]) -> List[dict]:
    """Returns one result per rule: {id, layer, kind, cohort, pass, checked, violations, examples, detail}."""
    state = grade.state(table)
    out = []
    for i, r in enumerate(rules):
        kind = r.get("kind")
        rid = r.get("id") or f"r{i + 1}"
        res = {"id": rid, "kind": kind, "layer": 1 if kind in LAYER1_KINDS else 2, "cohort": r.get("cohort"),
               "label": r.get("label", ""), "pass": True, "checked": 0, "violations": 0, "examples": [], "detail": ""}
        try:
            m = table.mask(r.get("selector"), r.get("cohort"))
            n = int(m.sum())
            res["checked"] = n
            if kind == "state":
                want = STATE_BY_NAME[r["state"]]
                hit = (state == want) & m
                if r.get("code") not in (None, ""):
                    hit &= grade.code == int(r["code"])
                pct = 100.0 * int(hit.sum()) / n if n else 100.0
                lo, hi = float(r.get("min_pct", 100)), float(r.get("max_pct", 100))
                res["pass"] = lo - 1e-9 <= pct <= hi + 1e-9
                bad = m & ~hit if lo >= 100 else None
                res["violations"] = int((m & ~hit).sum()) if lo >= 100 else (0 if res["pass"] else int(abs(pct - lo)))
                res["examples"] = _examples(bad) if bad is not None and not res["pass"] else []
                res["detail"] = f"{pct:.4g}% {r['state']}" + (f" code {r['code']}" if r.get("code") else "") + f" (expected {lo:g}..{hi:g}%)"
            elif kind == "count":
                want = STATE_BY_NAME[r["state"]]
                hit = (state == want) & m
                if r.get("code") not in (None, ""):
                    hit &= grade.code == int(r["code"])
                c = int(hit.sum())
                res["pass"] = c == int(r["count"])
                res["violations"] = abs(c - int(r["count"]))
                res["detail"] = f"{c} {r['state']} (expected exactly {int(r['count'])})"
            elif kind == "signature":
                want = r["signature"]
                ids = [i for i, nm in enumerate(grade.sig_names) if nm == want]
                hit = np.isin(grade.sig, ids) & m if ids else np.zeros(grade.n, bool)
                pct = 100.0 * int(hit.sum()) / n if n else 100.0
                lo = float(r.get("min_pct", 100))
                res["pass"] = pct >= lo - 1e-9
                res["violations"] = int((m & ~hit).sum())
                res["examples"] = [] if res["pass"] else _examples(m & ~hit)
                res["detail"] = f"{pct:.4g}% follow {want} (expected >= {lo:g}%)"
            elif kind == "echo":
                bits = {"qty": 1, "side": 2, "isin": 4, "price": 8}
                fl = r.get("fields") or ["qty", "side", "isin"]
                mask_bits = sum(bits[f] for f in fl)
                bad = m & ((grade.echo & mask_bits) > 0)
                res["checked"] = int((m & (grade.acc > 0)).sum())
                res["violations"] = int(bad.sum())
                res["pass"] = res["violations"] == 0
                res["examples"] = _examples(bad)
                res["detail"] = f"0172 echoes {'/'.join(fl)} of the sent order" + ("" if res["pass"] else f": {res['violations']} orders differ")
            elif kind == "fill_qty":
                filled_like = m & (grade.execq > 0)
                bad = m & (grade.rej == 0) & (grade.execq > table.qty)
                if r.get("require_full"):
                    bad |= m & (state == PARTIAL)
                res["checked"] = int(filled_like.sum())
                res["violations"] = int(bad.sum())
                res["pass"] = res["violations"] == 0
                res["examples"] = _examples(bad)
                res["detail"] = "summed 0105 quantity never exceeds the order" + (" and fills it completely" if r.get("require_full") else "")
            elif kind == "fill_price":
                bad = m & (grade.fillv > 0)
                res["checked"] = int((m & (grade.execq > 0)).sum())
                res["violations"] = int(bad.sum())
                res["pass"] = res["violations"] == 0
                res["examples"] = _examples(bad)
                res["detail"] = "no fill is priced outside the limit"
            elif kind == "aggregate":
                cohorts = [r["cohort"]] if r.get("cohort") is not None else sorted(grade.cohort_agg)
                fills = sum(grade.cohort_agg.get(c, {}).get("fills", 0) for c in cohorts)
                fq = sum(grade.cohort_agg.get(c, {}).get("filled_qty", 0) for c in cohorts)
                nt = sum(grade.cohort_agg.get(c, {}).get("notional", 0) for c in cohorts)
                val = {"fills": fills, "filled_qty": fq, "vwap": (nt / fq / 1e6) if fq else None}[r["metric"]]
                tgt = float(r["value"])
                op = r.get("op", "==")
                ok = val is not None and {"==": abs(val - tgt) < 1e-9, ">=": val >= tgt, "<=": val <= tgt}[op]
                res["pass"], res["violations"] = ok, 0 if ok else 1
                res["detail"] = f"{r['metric']} = {val} (expected {op} {tgt:g})"
            else:
                raise ValueError(f"unknown rule kind {kind!r}")
        except (KeyError, ValueError, TypeError) as e:
            res["pass"], res["violations"], res["detail"] = False, 1, f"invalid rule: {e}"
        out.append(res)
    return out


# ----------------------------------------------------------------------------------------------------------
# expected behaviour per order: pass = a 0172 arrives for the order, fail = a 0144/0147 (any reject) arrives

EXP_NONE, EXP_PASS, EXP_FAIL = 0, 1, 2
_EXP_NAMES = {"pass": EXP_PASS, "fail": EXP_FAIL}


_CODE_RX = re.compile(r"^\d{4}$")
_IDENT = r"[A-Za-z][A-Za-z0-9_$#]{0,29}"
_TABLE_RX = re.compile(rf"^{_IDENT}(\.{_IDENT})?$")
_COL_RX = re.compile(rf"^{_IDENT}$")


def _check_field(msg: str, field: str) -> None:
    if field_span(msg, field) is None:
        raise ValueError(f"message {msg} has no comparable field {field!r}")


def validate_types(data: Optional[dict]) -> dict:
    """{"0001": {"outcome": pass|fail|None, "accept": ["0172"], "reject": ["0144", ...], "compare": {"mode": "all"|"selected", "fields": [{"msg", "field", "expected"}]}}}"""
    out: dict = {}
    for rt, cfg in (data or {}).items():
        if rt not in REQ_TYPES:
            raise ValueError(f"unknown order type {rt!r}: use 0001, 0002 or 0003")
        cfg = cfg or {}
        o = cfg.get("outcome")
        if o not in (None, "", "pass", "fail"):
            raise ValueError("an order type's outcome must be pass or fail")
        item: dict = {"outcome": o or None}
        for k in ("accept", "reject"):
            codes = [str(c).strip() for c in (cfg.get(k) or [])]
            if len(codes) > 20 or any(not _CODE_RX.match(c) for c in codes):
                raise ValueError(f"{k}: give up to 20 four-digit response codes")
            item[k] = codes
        cmp = cfg.get("compare") or {}
        mode = cmp.get("mode") or "all"
        if mode not in ("all", "selected"):
            raise ValueError("compare mode must be all or selected")
        flds, seen = [], set()
        for f in cmp.get("fields") or []:
            msg, name = str(f.get("msg", "")), str(f.get("field", ""))
            _check_field(msg, name)
            if (msg, name) in seen:
                continue
            seen.add((msg, name))
            ex = f.get("expected")
            ex = None if ex is None or str(ex).strip() == "" else str(ex).strip()
            if ex is not None and len(ex) > 200:
                raise ValueError("an expected value is at most 200 characters")
            flds.append({"msg": msg, "field": name, "expected": ex})
        if len(flds) > 400:
            raise ValueError("too many compared fields")
        item["compare"] = {"mode": mode, "fields": flds}
        if item["outcome"] or item["accept"] or item["reject"] or mode == "selected" or any(f["expected"] is not None for f in flds):
            out[rt] = item
    return out


def validate_waits(data: Optional[dict], n: int) -> dict:
    """{order position: seconds to wait after sending it}, so the database has time to write before the values are read (0 < s <= 600)."""
    out: dict = {}
    for k, v in (data or {}).items():
        try:
            pos, sec = int(k), round(float(v), 1)
        except (TypeError, ValueError):
            raise ValueError("a wait needs an order position and a number of seconds")
        if not (0 <= pos < n):
            raise ValueError(f"order {pos + 1} does not exist")
        if sec < 0 or sec > 600:
            raise ValueError("a wait is between 0 and 600 seconds")
        if sec > 0:
            out[str(pos)] = sec
    return out


def validate_order_fields(data: Optional[dict], n: int) -> dict:
    """Expected response field values of single orders: {"<position>": [{"msg": "0172", "field": "QTitTotOM", "value": "100"}]}"""
    out: dict = {}
    for k, items in (data or {}).items():
        p = int(k)
        if not 0 <= p < n:
            raise ValueError(f"order {p + 1} does not exist")
        lst, seen = [], set()
        for f in items or []:
            msg, name, val = str(f.get("msg", "")), str(f.get("field", "")), str(f.get("value", "")).strip()
            _check_field(msg, name)
            if len(val) > 200:
                raise ValueError("an expected value is at most 200 characters")
            if (msg, name) in seen:
                continue
            seen.add((msg, name))
            lst.append({"msg": msg, "field": name, "value": val})
        if lst:
            out[str(p)] = lst
    if len(out) > 5000:
        raise ValueError("response fields can be edited for at most 5000 orders: use the order-type setting instead")
    return out


def _after(r: dict) -> dict:
    """``after_order``: the 1-based position of the order after which (and after its responses arrived) the value is read; absent = at the end of the run."""
    v = r.get("after_order")
    if v in (None, "", 0):
        return {}
    try:
        k = int(v)
    except (TypeError, ValueError):
        raise ValueError("'after order' must be a whole number")
    if k < 1:
        raise ValueError("'after order' starts at 1")
    return {"after_order": k}


def validate_db(data: Optional[list]) -> list:
    """Expected values in the database: [{"table", "column", "expected", "key_column"?, "key_value"?, "label"?}] -- identifiers only, values are bound."""
    out = []
    for r in data or []:
        if isinstance(r.get("filter"), dict) and str(r.get("table") or "").strip() and str(r.get("column") or "").strip():
            # Visual Query Builder conditions (no typed SQL): checked for shape here, against the live dictionary when read
            t, c = str(r["table"]).strip(), str(r["column"]).strip()
            if not _TABLE_RX.match(t):
                raise ValueError(f"table name {t!r} is not a valid Oracle name (letters, digits, _ $ #, optional OWNER.TABLE)")
            if not _COL_RX.match(c):
                raise ValueError(f"column name {c!r} is not a valid Oracle name")
            from query_builder import check_filter_shape
            flt = check_filter_shape(r["filter"])
            ex = str(r.get("expected", "")).strip()
            if len(ex) > 200:
                raise ValueError("values are at most 200 characters")
            out.append({"table": t.upper(), "column": c.upper(), "filter": flt, "where_text": str(r.get("where_text") or "")[:400],
                        "expected": ex, "label": (str(r.get("label") or "")[:80]) or None, **_after(r)})
            continue
        wh = str(r.get("where") or "").strip()
        if wh and str(r.get("table") or "").strip() and str(r.get("column") or "").strip():     # table + column + a WHERE clause, typed as it would be in SQL
            t, c = str(r["table"]).strip(), str(r["column"]).strip()
            if not _TABLE_RX.match(t):
                raise ValueError(f"table name {t!r} is not a valid Oracle name (letters, digits, _ $ #, optional OWNER.TABLE)")
            if not _COL_RX.match(c):
                raise ValueError(f"column name {c!r} is not a valid Oracle name")
            if len(wh) > 400:
                raise ValueError("a where clause is at most 400 characters")
            from .dbcheck import clean_query                 # the same read-only guard as the person's own SELECT
            q = clean_query(f"SELECT {c} FROM {t} WHERE {wh}")
            ex = str(r.get("expected", "")).strip()
            if len(ex) > 200:
                raise ValueError("values are at most 200 characters")
            out.append({"table": t.upper(), "column": c.upper(), "where": wh, "query": q, "expected": ex, "label": (str(r.get("label") or "")[:80]) or None, **_after(r)})
            continue
        if str(r.get("query") or "").strip():      # the person's own SELECT: the first column of its rows must equal the expected value
            from .dbcheck import clean_query
            ex = str(r.get("expected", "")).strip()
            if len(ex) > 200:
                raise ValueError("values are at most 200 characters")
            out.append({"query": clean_query(r["query"]), "expected": ex, "label": (str(r.get("label") or "")[:80]) or None, **_after(r)})
            continue
        t, c = str(r.get("table", "")).strip(), str(r.get("column", "")).strip()
        if not _TABLE_RX.match(t):
            raise ValueError(f"table name {t!r} is not a valid Oracle name (letters, digits, _ $ #, optional OWNER.TABLE)")
        if not _COL_RX.match(c):
            raise ValueError(f"column name {c!r} is not a valid Oracle name")
        kc, kv = str(r.get("key_column") or "").strip(), r.get("key_value")
        if kc and not _COL_RX.match(kc):
            raise ValueError(f"key column {kc!r} is not a valid Oracle name")
        ex = str(r.get("expected", "")).strip()
        if len(ex) > 200 or (kv is not None and len(str(kv)) > 200):
            raise ValueError("values are at most 200 characters")
        out.append({"table": t.upper(), "column": c.upper(), "expected": ex, "key_column": kc.upper() or None,
                    "key_value": None if not kc or kv is None else str(kv).strip(), "label": (str(r.get("label") or "")[:80]) or None, **_after(r)})
    if len(out) > 50:
        raise ValueError("at most 50 expected database values")
    return out


def validate_expected(data: Optional[dict], n: int, ncohorts: int) -> Optional[dict]:
    """Normalise the stored form: {"default": pass|fail|None, "cohorts": {"0": "pass"}, "ranges": [[first, last, "fail"], ...]}
    (positions are 0-based and inclusive; later entries win over earlier ones, ranges over cohorts over the default)."""
    if not data:
        return None
    out: dict = {"default": None, "cohorts": {}, "ranges": []}
    d = data.get("default")
    if d not in (None, "", "pass", "fail"):
        raise ValueError("default must be pass or fail")
    out["default"] = d or None
    for k, v in (data.get("cohorts") or {}).items():
        if v not in ("pass", "fail"):
            raise ValueError("a cohort's expectation must be pass or fail")
        if not (0 <= int(k) < max(ncohorts, 1)):
            raise ValueError(f"cohort {k} does not exist")
        out["cohorts"][str(int(k))] = v
    rs = []
    for r in data.get("ranges") or []:
        a, b, v = int(r[0]), int(r[1]), r[2]
        if v not in ("pass", "fail", None, "") or a < 0 or b < a or b >= n:
            raise ValueError("a range needs 0 <= first <= last < order count and pass/fail")
        rs.append([a, b, v or None])
    if len(rs) > 20000:
        raise ValueError("too many ranges: set a default or a cohort instead")
    out["ranges"] = rs
    types = validate_types(data.get("types"))
    if types:
        out["types"] = types
    ofs = validate_order_fields(data.get("order_fields"), n)
    if ofs:
        out["order_fields"] = ofs
    dbs = validate_db(data.get("db"))
    if dbs:
        out["db"] = dbs
    waits = validate_waits(data.get("waits"), n)
    if waits:
        out["waits"] = waits
    if not out["default"] and not out["cohorts"] and not out["ranges"] and not types and not ofs and not dbs and not waits:
        return None
    return out


def expected_array(data: Optional[dict], table: "OrderTable") -> np.ndarray:
    exp = np.zeros(table.n, np.uint8)
    if not data:
        return exp
    if data.get("default"):
        exp[:] = _EXP_NAMES[data["default"]]
    for rt, cfg in (data.get("types") or {}).items():          # "every 0003 should pass" -- weaker than a burst or an order
        if cfg.get("outcome") in _EXP_NAMES:
            exp[table.mtype == RT_CODE.get(rt, 0)] = _EXP_NAMES[cfg["outcome"]]
    for k, v in (data.get("cohorts") or {}).items():
        exp[table.cohort == int(k)] = _EXP_NAMES[v]
    for a, b, v in data.get("ranges") or []:
        exp[int(a): int(b) + 1] = _EXP_NAMES.get(v, EXP_NONE) if v else EXP_NONE
    return exp


def expected_counts(exp: np.ndarray) -> dict:
    return {"pass": int((exp == EXP_PASS).sum()), "fail": int((exp == EXP_FAIL).sum()), "unset": int((exp == EXP_NONE).sum())}


def actual_pass_fail(grade: "Grade", table: Optional["OrderTable"] = None, types: Optional[dict] = None) -> np.ndarray:
    """1 = accepted, 2 = rejected, 0 = neither arrived.  By default accepted = a 0172 and no reject, rejected = 0144 / 0147 / 0182;
    ``types`` lets each order type (0001 / 0002 / 0003) say which response codes mean accepted and which mean rejected."""
    a = np.zeros(grade.n, np.uint8)
    a[(grade.acc > 0) & (grade.rej == 0)] = EXP_PASS
    a[grade.rej > 0] = EXP_FAIL
    if table is not None and types:
        sets = [set(n.split(">")) if n else set() for n in grade.sig_names]
        for rt, cfg in types.items():
            acc_c, rej_c = cfg.get("accept"), cfg.get("reject")
            m = table.mtype == RT_CODE.get(rt, 0)
            if (not acc_c and not rej_c) or not m.any():
                continue
            acc_s, rej_s = set(acc_c or ["0172"]), set(rej_c or REJECT_TYPES)
            la = np.array([bool(x & acc_s) for x in sets], bool)
            lr = np.array([bool(x & rej_s) for x in sets], bool)
            sub = np.zeros(grade.n, np.uint8)
            sa, sr = la[grade.sig], lr[grade.sig]
            sub[sa & ~sr] = EXP_PASS
            sub[sr] = EXP_FAIL
            a[m] = sub[m]
    return a


def evaluate_expected(grade: "Grade", table: "OrderTable", exp: np.ndarray, types: Optional[dict] = None) -> dict:
    """One rule-style result for the expectations the user set by hand."""
    act = actual_pass_fail(grade, table, types)
    set_ = exp != EXP_NONE
    bad = set_ & (act != exp)
    n = int(set_.sum())
    wrong_pass = bad & (exp == EXP_PASS)      # expected accepted, got rejected or nothing
    wrong_fail = bad & (exp == EXP_FAIL)      # expected rejected, got accepted or nothing
    res = {"id": "expected", "kind": "expected", "layer": 1, "cohort": None, "label": "Expected result per order",
           "pass": int(bad.sum()) == 0, "checked": n, "violations": int(bad.sum()), "examples": _examples(bad, 8),
           "detail": (f"{n - int(bad.sum())} of {n} orders behaved as expected" if n else "no expectations set"),
           "expected_pass_got_other": int(wrong_pass.sum()), "expected_fail_got_other": int(wrong_fail.sum()),
           "no_response": int((bad & (act == EXP_NONE)).sum())}
    return res


# ----------------------------------------------------------------------------------------------------------
# comparison


def compare_grades(base: Grade, run: Grade) -> dict:
    """Fingerprint comparison.  Orders are equal when their fingerprints are equal; nothing per order is
    inspected unless the hashes differ."""
    if base.n != run.n:
        raise ValueError(f"order counts differ ({base.n} vs {run.n}): different scenario versions cannot be compared")
    if base.meta.get("policy_hash") != run.meta.get("policy_hash"):
        raise ValueError("grades were computed under different field policies; regrade first")
    diff = np.flatnonzero(base.fp != run.fp)
    return {"identical": diff.size == 0, "diff_orders": int(diff.size), "positions": diff,
            "base_responses": base.meta.get("responses"), "run_responses": run.meta.get("responses")}


def collect(rows: Iterable[Tuple[int, str, str]], positions: set) -> Dict[int, List[Tuple[str, str]]]:
    out: Dict[int, List[Tuple[str, str]]] = {}
    for pos, mtype, data in rows:
        if pos in positions:
            out.setdefault(pos, []).append((mtype, data))
    return out


def diff_classes(base_resp: Dict[int, list], run_resp: Dict[int, list], positions: Iterable[int],
                 policy: Optional[Policy] = None, max_positions: int = 2000, max_examples: int = 5, table: Optional["OrderTable"] = None) -> List[dict]:
    """Group differing orders into classes instead of listing them: 'N orders: 0172 field X changed A -> B'."""
    policy = policy or Policy()
    classes: Dict[tuple, dict] = {}

    def add(key, desc, pos, ex):
        c = classes.get(key)
        if c is None:
            c = classes[key] = {"kind": key[0], "key": "|".join(map(str, key)), "description": desc, "count": 0,
                                "examples": [], "positions": [], "values": Counter()}
        c["count"] += 1
        if len(c["positions"]) < max_positions:
            c["positions"].append(int(pos))
        if ex is not None:
            c["values"][ex] += 1
            if len(c["examples"]) < max_examples:
                c["examples"].append({"pos": int(pos), "from": ex[0], "to": ex[1]})

    for pos in positions:
        b, r = base_resp.get(pos, []), run_resp.get(pos, [])
        bs, rs = ">".join(t for t, _ in b) or "(none)", ">".join(t for t, _ in r) or "(none)"
        if bs != rs:
            add(("signature", bs, rs), f"response sequence changed {bs} -> {rs}", pos, (bs, rs))
            continue
        rt = RT_NAME[int(table.mtype[pos])] if table is not None else None
        for (mt, bd), (_, rd) in zip(b, r):
            bf, rf = response_fields(mt, bd), response_fields(mt, rd)
            for name, a, bb, kind in layout(mt):
                mode, rx = policy._mode(mt, name, rt)
                if mode == Policy.IGNORE:
                    continue
                x, y = bf.get(name, ""), rf.get(name, "")
                if mode == Policy.PATTERN:
                    if bool(rx.fullmatch(x)) == bool(rx.fullmatch(y)):
                        continue
                elif x == y:
                    continue
                add(("field", mt, name), f"{mt} field {name} changed", pos, (x, y))
    out = []
    for c in classes.values():
        vals = c.pop("values")
        c["distinct_values"] = len(vals)
        c["top_values"] = [{"from": k[0], "to": k[1], "count": n} for k, n in vals.most_common(5)]
        if c["distinct_values"] == 1:
            k = next(iter(vals))
            c["description"] += f" from {k[0]!r} to {k[1]!r}"
        elif c["distinct_values"]:
            c["description"] += f" (values vary: {c['distinct_values']} distinct changes)"
        out.append(c)
    out.sort(key=lambda c: -c["count"])
    return out


# ----------------------------------------------------------------------------------------------------------
# outcome explorer


def _bucket_labels(values: np.ndarray, edges: Optional[Sequence[float]], decades: bool) -> Tuple[np.ndarray, List[str]]:
    if edges:
        e = np.asarray(sorted(edges), float)
        idx = np.searchsorted(e, values, side="right")
        labels = [f"< {e[0]:g}"] + [f"{e[i]:g}..{e[i + 1]:g}" for i in range(len(e) - 1)] + [f">= {e[-1]:g}"]
        return idx, labels
    if decades:
        with np.errstate(divide="ignore"):
            dec = np.where(values > 0, np.floor(np.log10(np.maximum(values, 1))), -1).astype(int)
        lo, hi = int(dec.min()), int(dec.max())
        labels = ["0" if d < 0 else f"{10 ** d:,}..{10 ** (d + 1) - 1:,}" for d in range(lo, hi + 1)]
        return dec - lo, labels
    lo, hi = float(values.min()), float(values.max())
    if hi <= lo:
        return np.zeros(values.size, int), [f"{lo:g}"]
    w = (hi - lo) / 10
    idx = np.minimum(((values - lo) / w).astype(int), 9)
    return idx, [f"{lo + i * w:g}..{lo + (i + 1) * w:g}" for i in range(10)]


def explore(grade: Grade, table: OrderTable, dim: str, edges: Optional[Sequence[float]] = None,
            selector: Optional[dict] = None, cohort: Optional[int] = None) -> dict:
    """Pivot of one order field against outcome: where the system's boundaries are."""
    m = table.mask(selector, cohort)
    sel = np.flatnonzero(m)
    if sel.size == 0:
        return {"dim": dim, "rows": [], "columns": [], "total": 0}
    if dim == "side":
        keys, labels = table.side[sel].astype(int), None
        uniq = sorted(set(keys.tolist()))
        row_idx = np.searchsorted(uniq, keys)
        labels = [chr(u) if u else "?" for u in uniq]
    elif dim == "otype":
        keys = table.otype[sel].astype(int)
        uniq = sorted(set(keys.tolist()))
        row_idx = np.searchsorted(uniq, keys)
        labels = [chr(u) if u else "?" for u in uniq]
    elif dim == "isin":
        keys = table.isin_id[sel].astype(int)
        uniq = sorted(set(keys.tolist()))
        row_idx = np.searchsorted(uniq, keys)
        labels = [table.isins[u] or "?" for u in uniq]
    elif dim == "cohort":
        keys = table.cohort[sel].astype(int)
        uniq = sorted(set(keys.tolist()))
        row_idx = np.searchsorted(uniq, keys)
        labels = [f"cohort {u + 1}" for u in uniq]
    elif dim == "qty":
        row_idx, labels = _bucket_labels(table.qty[sel].astype(np.int64), edges, decades=True)
    elif dim == "price":
        pr = table.price[sel].astype(float) / 1e6
        row_idx, labels = _bucket_labels(pr, edges, decades=False)
    else:
        raise ValueError("dim must be one of side, otype, isin, cohort, qty, price")
    ok = grade.outcome_keys(table)[sel]
    cols = sorted(set(ok.tolist()))
    col_idx = np.searchsorted(cols, ok)
    mat = np.zeros((len(labels), len(cols)), np.int64)
    np.add.at(mat, (row_idx, col_idx), 1)
    colnames = [STATE_NAMES[c // 1_000_000] + (f" {c % 1_000_000:06d}" if c // 1_000_000 == REJECTED else "") for c in cols]
    rows = [{"label": labels[i], "counts": mat[i].tolist(), "total": int(mat[i].sum())} for i in range(len(labels)) if mat[i].sum()]
    return {"dim": dim, "columns": colnames, "rows": rows, "total": int(sel.size)}


def summarize(grade: Grade, table: OrderTable) -> dict:
    """Aggregates for the results view: counts by state / reject code / signature, per cohort."""
    keys = grade.outcome_keys(table)
    def tally(mask):
        k, c = np.unique(keys[mask], return_counts=True)
        return [{"state": STATE_NAMES[int(a) // 1_000_000], "code": (f"{int(a) % 1_000_000:06d}" if int(a) // 1_000_000 == REJECTED else None), "count": int(b)} for a, b in zip(k, c)]
    sig_counts = Counter()
    ids, cnt = np.unique(grade.sig, return_counts=True)
    for i, c in zip(ids, cnt):
        sig_counts[grade.sig_names[int(i)] or "(no response)"] += int(c)
    cohorts = []
    for ci, sz in enumerate(table.cohort_sizes):
        mc = table.cohort == ci
        a = grade.cohort_agg.get(ci, {"fills": 0, "filled_qty": 0, "vwap": None})
        cohorts.append({"index": ci, "orders": int(sz), "outcomes": tally(mc), "fills": a["fills"], "filled_qty": a["filled_qty"], "vwap": a["vwap"]})
    return {"orders": table.n, "responses": grade.meta.get("responses"), "orphans": grade.meta.get("orphans"),
            "outcomes": tally(np.ones(table.n, bool)), "signatures": dict(sig_counts.most_common(50)),
            "cohorts": cohorts, "probe": grade.meta.get("probe"), "types": grade.meta.get("types")}
