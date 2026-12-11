"""Hub "viewdata" files -> a scenario (the orders) plus a run (the responses), exactly like a recording.

A viewdata file lists, one message per line, everything the hub saw: orders going in and the answers of the trading unit (and
other units) coming back.  The exact line framing differs between hubs, so nothing about it is assumed beyond what every SLE
message has: it starts with the 16-character reference LRfIntAdfMsg, then the 4-digit function code CFon, then the 8-digit
entry date DSaiOM.  For each line we look for that shape; whatever stands in front of it (time stamp, direction mark, the 362
byte admin area) is skipped, and a HH:MM:SS[.mmm] time in that prefix is used as the message time.

Orders are the request types (0001 / 0002 / 0003); every other known message is a response and is attached to the order whose
reference it echoes.  Responses that echo no order of the file are counted and dropped, never guessed.
"""
from __future__ import annotations

import re
from typing import Dict, List, Optional

from .fields import MIN_LEN, REQ_TYPES
from sle_message_parser import MESSAGE_REGISTRY

_TIME = re.compile(r"(\d{1,2}):(\d{2}):(\d{2})(?:[.,](\d{1,6}))?")
_REF = re.compile(r"[A-Za-z0-9_\-]+ *")
MAX_PREFIX = 600


def _ref_ok(line: str, p: int) -> bool:
    m = _REF.match(line, p)
    return bool(m) and m.end() >= p + 16           # admin area (362) + a time stamp and marks fit well inside
MIN_ORDER = 227


def _find(line: str) -> int:
    """Offset of the SLE message inside the line, or -1.  The nearest offsets are tried first (0, then 362)."""
    n = len(line)
    for p in (0, 362):
        if p + 28 <= n and line[p + 16:p + 20] in MESSAGE_REGISTRY:
            return p
    for p in range(1, max(1, min(MAX_PREFIX, n - 28))):
        if line[p + 16:p + 20] in MESSAGE_REGISTRY and line[p - 1] in " \t|,;:>" and _ref_ok(line, p):
            return p
    return -1


def _ms(prefix: str) -> Optional[int]:
    m = _TIME.search(prefix)
    return None if not m else (int(m[1]) * 3600 + int(m[2]) * 60 + int(m[3])) * 1000 + int((m[4] or "0").ljust(3, "0")[:3])


def parse(text: str) -> dict:
    orders: List[str] = []
    order_ms: List[Optional[int]] = []
    index: Dict[str, int] = {}
    resp: List[tuple] = []          # (order index, ms or None, type, data)
    unmatched = other = bad = 0
    types: Dict[str, int] = {}
    for line in text.splitlines():
        line = line.rstrip("\r\n")
        if not line.strip():
            continue
        p = _find(line)
        if p < 0:
            bad += 1
            continue
        msg, ms = line[p:], _ms(line[:p])
        ct = msg[16:20]
        types[ct] = types.get(ct, 0) + 1
        ref = msg[:16]
        if ct in REQ_TYPES:
            if len(msg) < MIN_LEN.get(ct, MIN_ORDER):
                bad += 1
                continue
            index[ref] = len(orders)                      # a reference reused later (a modification) takes over the answers that follow
            orders.append(msg)
            order_ms.append(ms)
        else:
            i = index.get(ref)
            if i is None:
                unmatched += 1
            else:
                resp.append((i, ms, ct, msg))
    t0 = next((m for m in order_ms if m is not None), None)
    if t0 is None:
        t0 = next((r[1] for r in resp if r[1] is not None), 0)
    def rel(m, fallback):
        return fallback if m is None else max(0, m - t0)
    sends = [rel(m, i) for i, m in enumerate(order_ms)]
    rows = [(i, rel(m, sends[i]), ct, d) for i, m, ct, d in resp]
    return {"orders": orders, "sends": sends, "rows": rows, "unmatched": unmatched, "unreadable": bad, "types": types,
            "other": other, "timed": any(m is not None for m in order_ms)}


def summary(p: dict) -> dict:
    t = p["types"]
    return {"orders": len(p["orders"]), "responses": len(p["rows"]), "unmatched_responses": p["unmatched"], "unreadable_lines": p["unreadable"],
            "by_type": t, "has_times": p["timed"]}


def segments_from(times_ms, k: int = 300, min_gap_ms: int = 250) -> list:
    """Split the orders (send times in ms, non-decreasing) into at most k bursts at the k-1 longest pauses (only pauses of at least
    min_gap_ms count).  -> [{count, start_ms, end_ms, gap_ms}] in order; gap_ms is the pause in front of the burst (0 for the first).
    The long pauses of a trading day are kept exactly, the dense stretches between them go out as bursts."""
    import numpy as np
    t = np.asarray(times_ms, dtype=np.int64)
    n = len(t)
    if n == 0:
        return []
    gaps = np.diff(t) if n > 1 else np.zeros(0, np.int64)
    cut = np.flatnonzero(gaps >= min_gap_ms)
    if len(cut) > k - 1:
        top = np.argpartition(gaps[cut], len(cut) - (k - 1))[len(cut) - (k - 1):]
        cut = np.sort(cut[top])
    starts = np.concatenate(([0], cut + 1))
    ends = np.concatenate((cut, [n - 1]))
    out, prev_end = [], None
    for a, b in zip(starts, ends):
        out.append({"count": int(b - a + 1), "start_ms": int(t[a]), "end_ms": int(t[b]), "gap_ms": 0 if prev_end is None else int(t[a] - prev_end)})
        prev_end = int(t[b])
    return out


def burst_name(start_ms: int, count: int) -> str:
    s = start_ms // 1000
    return f"+{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d} · {count:,} orders"


def pack_times(ms) -> str:
    """Per-order send times (ms from the first order, non-decreasing) -> a compact text kept in the version options (deltas, zlib, base64)."""
    import base64, zlib
    import numpy as np
    t = np.asarray(ms, dtype=np.int64)
    d = np.diff(t, prepend=0).clip(0, 0xFFFFFFFE).astype("<u4")
    return base64.b64encode(zlib.compress(d.tobytes(), 6)).decode("ascii")


def unpack_times(z: str):
    import base64, zlib
    import numpy as np
    d = np.frombuffer(zlib.decompress(base64.b64decode(z)), dtype="<u4").astype(np.int64)
    return np.cumsum(d)
