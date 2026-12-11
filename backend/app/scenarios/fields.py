"""Field access for SLE messages, driven by sle_message_parser's own definitions (single source of truth).

Only what grading needs: a flat, canonicalised view of the top-level fields of a response, with prices decoded
and zero-padding removed, so formatting alone never counts as a difference.  Repeating groups (the
underlyings of a 0105) are skipped; every other field -- including aggregates such as clearing data -- is
compared as the text of its span.
"""
from __future__ import annotations

import re
from typing import Dict, List, Optional, Tuple

from sle_message_parser import FieldType, MESSAGE_REGISTRY, PRICE_AGGREGATE

# names handled elsewhere: the order id is run-specific, the function code is the response type itself
NEVER_COMPARED = frozenset({"LRfIntAdfMsg", "CFon"})
# dates and times are volatile by default (the plan's field-policy default); host sequence numbers are not
DEFAULT_IGNORED = frozenset({"DSaiOM", "DValiOM", "DMsgRepoN", "HMsgRepoN", "DTran", "DSaiOmIni", "DHPriOM"})

# the three request (scenario) types an order can have, and the responses the engine knows how to read
REQ_TYPES = ("0001", "0002", "0003", "0065")      # order entry, modification, cancellation, global cancellation
RT_CODE = {"": 0, "0001": 1, "0002": 2, "0003": 3, "0065": 4}
RT_NAME = ["", "0001", "0002", "0003", "0065"]
MIN_LEN = {"0001": 227, "0002": 227, "0003": 55, "0065": 56}   # shortest valid message of each order type (SLE layouts)
RT_LABEL = {"0001": "Order entry", "0002": "Order modification", "0003": "Order cancellation", "0065": "Global order cancellation"}
RESPONSE_TYPES = ("0172", "0105", "0144", "0147", "0182")
_DT_RX = re.compile(r"\b(date|time)\b", re.I)

Layout = Tuple[Tuple[str, int, int, str], ...]  # (name, start, end, kind)  kind: n numeric, p price, a text
_LAYOUTS: Dict[str, Layout] = {}


def layout(mtype: str) -> Layout:
    lo = _LAYOUTS.get(mtype)
    if lo is not None:
        return lo
    cls = MESSAGE_REGISTRY.get(mtype)
    out: List[Tuple[str, int, int, str]] = []
    if cls is not None:
        for f in cls.FIELDS:
            if "filler" in f.name.lower() or f.name in NEVER_COMPARED or f.max_occurrences > 1:
                continue
            if f.is_aggregate and f.aggregate_fields is PRICE_AGGREGATE:
                kind = "p"
            elif f.field_type == FieldType.NUMERIC:
                kind = "n"
            else:
                kind = "a"
            out.append((f.name, f.offset, f.offset + f.length, kind))
    lo = tuple(out)
    _LAYOUTS[mtype] = lo
    return lo


_DESC: Dict[Tuple[str, str], str] = {}


def is_datetime(mtype: str, name: str) -> bool:
    """A date or time field: in the built-in list, or described as a date / time in the message definition (nothing else is guessed)."""
    if name in DEFAULT_IGNORED:
        return True
    d = _DESC.get((mtype, name))
    if d is None:
        cls = MESSAGE_REGISTRY.get(mtype)
        if cls is not None and not any(k[0] == mtype for k in _DESC):
            for f in cls.FIELDS:
                _DESC[(mtype, f.name)] = getattr(f, "description", "") or ""
        d = _DESC.setdefault((mtype, name), "")
    return bool(_DT_RX.search(d))


def field_catalog(mtype: str) -> List[dict]:
    """Every field of a response that can be compared: name, meaning, kind, whether it is a date/time (left out by default)."""
    cls = MESSAGE_REGISTRY.get(mtype)
    desc = {f.name: getattr(f, "description", "") or "" for f in cls.FIELDS} if cls is not None else {}
    return [{"name": n, "description": desc.get(n, ""), "kind": k, "datetime": is_datetime(mtype, n), "offset": a, "length": b - a} for n, a, b, k in layout(mtype)]


def parse_expected(kind: str, text: str) -> str:
    """What the person typed -> the canonical form the engine compares (prices are typed as decimals: 10.5)."""
    t = (text or "").strip()
    if kind == "p":
        try:
            return str(int(round(float(t) * 1_000_000)))
        except ValueError:
            return t
    return canon(kind, t)


def display_value(kind: str, canonical: str) -> str:
    if kind == "p" and canonical.lstrip("-").isdigit():
        return f"{int(canonical) / 1_000_000:.6f}".rstrip("0").rstrip(".") or "0"
    return canonical


_POS: Dict[Tuple[str, str], Optional[Tuple[int, int, str]]] = {}


def field_span(mtype: str, name: str) -> Optional[Tuple[int, int, str]]:
    k = (mtype, name)
    if k not in _POS:
        _POS[k] = next(((a, b, kd) for n, a, b, kd in layout(mtype) if n == name), None)
    return _POS[k]


def price_micro(raw: str) -> Optional[int]:
    """'IFt'(1 char: decimals) + 'QMt'(9 digits) -> integer millionths, or None when it is not a price."""
    if len(raw) < 2:
        return None
    ift, qmt = raw[0], raw[1:].strip()
    if not ift.isdigit() or not qmt.isdigit():
        return None
    d = int(ift)
    return int(qmt) * 10 ** (6 - d) if d <= 6 else int(qmt) // 10 ** (d - 6)


def canon(kind: str, raw: str) -> str:
    s = raw.strip()
    if kind == "n":
        return (s.lstrip("0") or "0") if s.isdigit() else s
    if kind == "p":
        m = price_micro(raw)
        return str(m) if m is not None else s
    return s


def response_fields(mtype: str, data: str) -> Dict[str, str]:
    """name -> canonical value for every comparable top-level field of a response."""
    return {n: canon(k, data[a:b]) for n, a, b, k in layout(mtype)}


class OrderFields:
    """What grading needs from an order message: 0001 and 0002 share one layout, 0003 (cancel) has its own."""
    __slots__ = ("isin", "side", "qty", "otype", "price", "broker", "mt")

    def __init__(self, msg: str):
        cf = msg[16:20]
        self.mt = cf if cf in REQ_TYPES else ""
        if cf == "0065":                         # global cancellation: broker, instrument and side; no quantity or price
            self.broker = msg[20:28].strip()
            self.isin = msg[30:42].strip()
            self.side = msg[42:43]
            self.qty, self.otype, self.price = 0, "", -1
            return
        if cf == "0003":
            self.broker = msg[34:42].strip()
            self.isin = msg[42:54].strip()
            self.side = msg[54:55]
            self.qty, self.otype, self.price = 0, "", -1
            return
        self.isin = msg[34:46].strip()
        self.side = msg[46:47]
        q = msg[47:59].strip()
        self.qty = int(q) if q.isdigit() else 0
        self.otype = msg[59:60]
        p = price_micro(msg[60:70])
        self.price = -1 if p is None else p
        self.broker = msg[103:111].strip()


def build(mtype: str, values: Dict[str, str], length: int) -> str:
    """Compose a message of `length` chars with the given field values (space padded) -- used by the
    built-in simulated hub and by tests."""
    buf = [" "] * length
    for f in MESSAGE_REGISTRY[mtype].FIELDS:
        if f.name in values:
            v = values[f.name]
            v = v.rjust(f.length, "0") if f.field_type == FieldType.NUMERIC and v.isdigit() else v.ljust(f.length)
            buf[f.offset:f.offset + f.length] = list(v[:f.length])
    return "".join(buf)
