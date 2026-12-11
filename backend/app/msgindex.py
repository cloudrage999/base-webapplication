"""One-pass typing and timing of the lines of a big order / viewdata file.

While a file is stored (see main._ingest_batch) every line is looked at once: which message is it (SLE 0001, RLC M1, unknown ...)
and at what time of day did it happen.  The result is two tiny arrays per stored chunk (1 byte type id + 4 byte time per line), so
later questions -- "how many of each type", "keep only these types", "when would each order go out" -- are answered from those
arrays with numpy, never by reading the file again.  A 20 GB file of ~30 million lines costs ~150 MB of arrays, not 20 GB of re-reading.

Where a message starts inside a line is not assumed: the first lines are probed (the 362-byte admin area in front, nothing in front,
or anything else) and the offsets that really occur are used for the whole file.  Lines that match no known message are "unknown".
"""
from __future__ import annotations

import re
from collections import Counter
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np

import rlc_message_parser as RLC
from sle_message_parser import MESSAGE_REGISTRY as SLE

NONE_T = 0xFFFFFFFF
DAY_MS = 86_400_000
ADMIN = 362

# what each SLE message is for the person choosing what to send
SLE_ROLE: Dict[str, str] = {c: "order" for c in ("0001", "0002", "0003", "0065")}
SLE_TITLE = {
    "0001": "New order", "0002": "Order modification", "0003": "Order cancellation", "0065": "Global order cancellation",
    "0172": "Order confirmation", "0105": "Execution notice", "0144": "Error message", "0182": "Error message", "0147": "Error for PAM supervisor",
    "0138": "Order elimination", "0100": "Trade cancellation notice", "0103": "Trade creation notice", "0175": "Global cancellation confirmed",
    "0181": "Global cancellation confirmed (broker)", "0101": "Group state change", "0102": "Group interruption", "0106": "Instrument state change",
}
_SIZE_RX = re.compile(r"\((\d+)(?:-(\d+))? bytes\)")


def _sle_sizes() -> Dict[str, Tuple[int, int]]:
    out = {}
    for code, cls in SLE.items():
        m = _SIZE_RX.search(cls.__doc__ or "")
        if m:
            lo = int(m[1]); hi = int(m[2] or m[1])
            out[code] = (lo, hi)
    return out


SLE_SIZE = _sle_sizes()
SLE_HTIME = {}          # code -> offset of HMsgRepoN (HHMMSS of the response)
for _c, _cls in SLE.items():
    for _f in _cls.FIELDS:
        if _f.name == "HMsgRepoN" and _f.max_occurrences == 1:
            SLE_HTIME[_c] = _f.offset


def _find_abs(fields, name: str, base: int = 0):
    for f in fields:
        if f.name == name and f.max_occurrences == 1:
            return base + f.offset
        if f.is_aggregate and f.aggregate_fields and f.max_occurrences == 1:
            r = _find_abs(f.aggregate_fields, name, base + f.offset)
            if r is not None:
                return r
    return None


SLE_OTIME = {}          # code -> offset of DHSaiOmAdf (YYYYMMDDHHMMSS the order was entered): the time of an order, which has no HMsgRepoN
for _c, _cls in SLE.items():
    if _c not in SLE_HTIME:
        _o = _find_abs(_cls.FIELDS, "DHSaiOmAdf")
        if _o is not None:
            SLE_OTIME[_c] = _o
RLC_CODES = {k: v for k, v in RLC.MESSAGE_REGISTRY.items()}
RLC_T_OFF = 46          # HEvenRLC (6 digits) then ZMlsHEvenRLC (3 digits)
_STAMP = re.compile(rb"(\d{2}):(\d{2}):(\d{2})(?:[.,](\d{1,6}))?")


def _fits_sle(code: str, n: int) -> bool:
    r = SLE_SIZE.get(code)
    return r is None or r[0] - 2 <= n <= r[1] + 2


def _fits_rlc(code: str, n: int) -> bool:
    e = RLC_CODES[code]
    lo = RLC.HEADER_SIZE + (e["min"] or e["max"])
    return lo <= n <= e["size"] + 2


class Layout:
    """Where messages start in this file (offsets seen in its first lines) and where a stamp, if every line carries one, sits."""
    __slots__ = ("offs", "stamp", "stamp_src")

    def __init__(self, offs: Sequence[int] = (ADMIN, 0), stamp: Optional[Tuple[int, int]] = None):
        self.offs = tuple(offs)
        self.stamp = stamp               # (start, end) of an "HH:MM:SS[.fff]" text in front of every message, or None
        self.stamp_src = "line" if stamp else ""

    def doc(self) -> dict:
        return {"offs": list(self.offs), "stamp": list(self.stamp) if self.stamp else None}

    @staticmethod
    def from_doc(d: Optional[dict]) -> "Layout":
        if not d:
            return Layout()
        return Layout(d.get("offs") or (ADMIN, 0), tuple(d["stamp"]) if d.get("stamp") else None)


def _at(line: str, p: int, n: int):
    """What starts at offset p: ('SLE', code) / ('RLC', code) / None.  An RLC header can hold four digits that look like an SLE code
    (message number ... group code), so when both readings fit, SLE wins only if its entry date begins with '20'."""
    a = line[p + 16:p + 20]
    sle = a in SLE and _fits_sle(a, n - p)
    b = line[p + 22:p + 24]
    rlc = b in RLC_CODES and _fits_rlc(b, n - p) and line[p + 6:p + 18].replace(" ", "0").isdigit()
    if sle and rlc:
        return ("SLE", a) if line[p + 20:p + 22] == "20" else ("RLC", b)
    if sle:
        return ("SLE", a)
    if rlc:
        return ("RLC", b)
    return None


def _probe_one(line: str) -> List[int]:
    """Offsets at which a known message starts: the usual two first (362 admin area, none); only if neither fits the first 700 chars are scanned."""
    n = len(line)
    for p in (ADMIN, 0):
        if n >= p + 24 and _at(line, p, n):
            return [p]
    for p in range(1, min(700, max(1, n - 24))):
        if p != ADMIN and (line[p - 1] in " \t|,;:>") and _at(line, p, n):
            return [p]
    return []


def detect_layout(sample: Sequence[str]) -> Layout:
    """Probe the first lines: offsets that carry a message in at least 5 % of them (and a quarter as often as the most common one) are used, at most 3."""
    cnt: Counter = Counter()
    stamps: Counter = Counter()
    n = 0
    for line in sample:
        if not line.strip():
            continue
        n += 1
        offs = _probe_one(line)
        cnt.update(offs[:2])
        b = line[:ADMIN + 8].encode("latin-1", "replace")
        m = _STAMP.search(b)
        if m and offs and m.end() <= offs[0]:
            stamps[(m.start(), m.end())] += 1
    if not n:
        return Layout()
    top = cnt.most_common(1)[0][1] if cnt else 0
    offs = [o for o, c in cnt.most_common(3) if c >= max(1, n // 20) and c * 4 >= top] or [ADMIN, 0]
    stamp = None
    if stamps:
        (span, c) = stamps.most_common(1)[0]
        if c >= 0.9 * n:
            stamp = span
    return Layout(offs, stamp)


# ------------------------------------------------------------------------------------------------ per line
def _stamp_ms(line: str, st: Tuple[int, int]) -> int:
    m = _STAMP.match(line[st[0]:st[1]].encode("latin-1", "replace"))
    if not m:
        return NONE_T
    h, mi, s = int(m[1]), int(m[2]), int(m[3])
    if h > 23 or mi > 59 or s > 59:
        return NONE_T
    return ((h * 60 + mi) * 60 + s) * 1000 + int((m[4] or b"0").ljust(3, b"0")[:3])


def _hms_ms(s: str) -> int:
    if len(s) == 6 and s.isdigit():
        h, mi, se = int(s[:2]), int(s[2:4]), int(s[4:])
        if h < 24 and mi < 60 and se < 60:
            return ((h * 60 + mi) * 60 + se) * 1000
    return NONE_T


def classify(line: str, lay: Layout) -> Tuple[str, str, int, int]:
    """-> (family 'SLE'|'RLC'|'', code, offset, time ms of day or NONE_T)"""
    n = len(line)
    for p in lay.offs:
        r = _at(line, p, n)
        if r is None:
            continue
        fam, code = r
        if fam == "SLE":
            ho = SLE_HTIME.get(code)
            if ho is not None:
                return "SLE", code, p, _hms_ms(line[p + ho:p + ho + 6])
            oo = SLE_OTIME.get(code)
            return "SLE", code, p, (_hms_ms(line[p + oo + 8:p + oo + 14]) if oo is not None else NONE_T)
        t = _hms_ms(line[p + RLC_T_OFF:p + RLC_T_OFF + 6])
        if t != NONE_T:
            ms = line[p + RLC_T_OFF + 6:p + RLC_T_OFF + 9]
            t += int(ms) if ms.isdigit() else 0
        return "RLC", code, p, t
    return "", "", 0, NONE_T


class TypeTable:
    """(family, code) -> id 1..254; id 0 is 'unknown'.  Lives in the file's metadata."""

    def __init__(self, items: Optional[List[dict]] = None):
        self.ids: Dict[Tuple[str, str], int] = {}
        self.items: List[dict] = []
        for it in items or []:
            self.ids[(it["family"], it["code"])] = it["id"]
            self.items.append(dict(it))

    def get(self, fam: str, code: str) -> int:
        if not fam:
            return 0
        k = (fam, code)
        i = self.ids.get(k)
        if i is None:
            if len(self.items) >= 250:
                return 0
            i = len(self.items) + 1
            self.ids[k] = i
            self.items.append({"id": i, "family": fam, "code": code, "count": 0})
        return i


def process_block(lines: Sequence[str], lay: Layout, table: TypeTable) -> Tuple[np.ndarray, np.ndarray]:
    """-> (type id per line uint8, time of day per line uint32).  A line stamp, when the file has one, is the time of every line."""
    n = len(lines)
    ids = np.zeros(n, np.uint8)
    ts = np.full(n, NONE_T, np.uint32)
    st = lay.stamp
    get = table.get
    for i, line in enumerate(lines):
        fam, code, _p, t = classify(line, lay)
        if fam:
            ids[i] = get(fam, code)
        if st is not None:
            ts[i] = _stamp_ms(line, st)
        elif t != NONE_T:
            ts[i] = t
    if n:
        cnt = np.bincount(ids, minlength=len(table.items) + 1)
        for it in table.items:
            it["count"] += int(cnt[it["id"]]) if it["id"] < len(cnt) else 0
        table.unknown = getattr(table, "unknown", 0) + int(cnt[0])
    return ids, ts


# ------------------------------------------------------------------------------------------------ describing the types
def describe(table_items: List[dict], unknown: int) -> List[dict]:
    out = []
    for it in table_items:
        fam, code = it["family"], it["code"]
        if fam == "SLE":
            role = "order" if code in SLE_ROLE else ("answer" if code in ("0172", "0105", "0144", "0182", "0147", "0138", "0100", "0103", "0175", "0181") else "notice")
            label = SLE_TITLE.get(code, SLE[code].__doc__.split("\n")[0][:50] if code in SLE else code)
        else:
            role, label = "market", RLC_CODES[code]["title"] if code in RLC_CODES else code
        out.append({"id": it["id"], "family": fam, "code": code, "label": label, "role": role, "count": it["count"],
                    "send": role == "order"})
    out.sort(key=lambda d: (d["family"] != "SLE", d["role"] != "order", -d["count"]))
    if unknown:
        out.append({"id": 0, "family": "", "code": "?", "label": "Unknown / not recognised", "role": "unknown", "count": unknown, "send": False})
    return out


# ------------------------------------------------------------------------------------------------ times
def day_unwrap(t: np.ndarray, carry: Tuple[int, int]) -> Tuple[np.ndarray, Tuple[int, int]]:
    """Time of day (uint32, NONE_T = none) -> int64 ms on one running axis (a drop of more than 12 h means midnight passed), NONE as -1.
    carry = (last raw time, days) from the previous chunk."""
    out = np.full(len(t), -1, np.int64)
    valid = t != NONE_T
    if not valid.any():
        return out, carry
    v = t[valid].astype(np.int64)
    last, days = carry
    prev = np.concatenate(([last if last >= 0 else v[0]], v))
    wraps = np.cumsum(np.diff(prev) < -DAY_MS // 2)
    out[valid] = v + (days + wraps) * DAY_MS
    return out, (int(v[-1]), days + int(wraps[-1]))


def fill_forward(t: np.ndarray, last: int) -> Tuple[np.ndarray, int]:
    """Lines without a time take the time of the nearest earlier line that has one (the file is in time order)."""
    idx = np.where(t >= 0, np.arange(len(t)), -1)
    np.maximum.accumulate(idx, out=idx)
    out = np.where(idx >= 0, t[np.maximum(idx, 0)], last)
    nl = int(out[-1]) if len(out) else last
    return out, nl
