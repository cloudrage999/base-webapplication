"""Live feed of what a receiver connection gets from the hub (receiver-only hub sessions).

A receiver-only session has no orders to match its messages to: it is a subscriber that gets whatever the hub routes to it (RLC market
data, SLE responses, ...). Those messages must not go through the order-response pipeline, so they land here instead:

* counters per (family, type), exact and cheap (a dict increment per message, no parsing),
* a bounded ring of the newest messages (parsed only when somebody asks, with the same parser the Orders tab uses),
* one WebSocket "feed_tick" per second per session with the counts and the newest few rows, so a 50 000 msg/s feed costs the
  browser one small frame per second, not 50 000.
Memory is bounded (RING messages per session); nothing here touches Redis, Kafka or Postgres.
"""
from __future__ import annotations

import collections
import os
import time
from typing import Deque, Dict, List, Optional, Tuple

RING = int(os.getenv("FEED_RING_MESSAGES", "1000"))
TICK_ROWS = 15
MAX_TYPES = int(os.getenv("FEED_MAX_TYPES", "200"))   # distinct family:type counters kept; the rest are grouped as OTHER

try:
    import rlc_message_parser as _rlc
    import sle_message_parser as _sle
    _RLC_CODES = set(_rlc.MESSAGE_REGISTRY)
    _SLE_CODES = set(_sle.MESSAGE_REGISTRY)
except Exception:                                   # parsers unavailable: still count by raw position
    _RLC_CODES, _SLE_CODES = set(), set()


def classify(app: str) -> Tuple[str, str]:
    """Cheap family/type guess from fixed positions only (SLE type at 16..20, RLC type YMsgRLC at 22..24 behind a 1/2 header type)."""
    if len(app) >= 20 and app[16:20] in _SLE_CODES:          # a 4-digit registered SLE type at its fixed place is a strong signal
        return "SLE", app[16:20]
    if len(app) >= 24 and app[22:24] in _RLC_CODES:
        return "RLC", app[22:24]
    if len(app) >= 20 and app[16:20].strip():
        return "?", app[16:20].strip()
    return "?", ""


class FeedTap:
    def __init__(self, user_id: int, hub_name: str):
        self.user_id, self.hub_name = user_id, hub_name
        self.ring: Deque[tuple] = collections.deque(maxlen=RING)
        self.counts: Dict[str, int] = collections.defaultdict(int)       # "RLC:5J" -> n
        self.total = 0
        self.seq = 0
        self.started = time.time()
        self._last_total, self._last_t = 0, time.monotonic()
        self._tick_from = 0

    def add(self, app: str, admin: Optional[str] = None) -> None:
        fam, typ = classify(app)
        key = f"{fam}:{typ}"
        if key not in self.counts and len(self.counts) >= MAX_TYPES:
            key = "OTHER"                    # unknown payloads must not grow the counter map (and the 1/s WebSocket frame) without bound
        self.counts[key] += 1
        self.total += 1
        self.seq += 1
        self.ring.append((self.seq, time.time(), fam, typ, app, admin))

    def tick(self) -> dict:
        """Numbers for the once-a-second WebSocket frame (rate over the time since the previous tick)."""
        now = time.monotonic()
        dt = max(1e-6, now - self._last_t)
        rate = (self.total - self._last_total) / dt
        self._last_total, self._last_t = self.total, now
        rows = [r for r in self.ring if r[0] > self._tick_from][-TICK_ROWS:]
        if rows:
            self._tick_from = rows[-1][0]
        return {"type": "feed_tick", "hub_name": self.hub_name, "total": self.total, "rate": round(rate, 1),
                "counts": dict(self.counts),
                "rows": [{"seq": r[0], "t": round(r[1], 3), "family": r[2], "message_type": r[3], "length": len(r[4]),
                          "preview": r[4][:96]} for r in rows]}

    def recent(self, limit: int = 100, family: str = "", mtype: str = "", after: int = 0) -> List[dict]:
        out = []
        for r in reversed(self.ring):
            if r[0] <= after:
                break
            if family and r[2] != family:
                continue
            if mtype and r[3] != mtype:
                continue
            out.append({"seq": r[0], "t": r[1], "family": r[2], "message_type": r[3], "length": len(r[4]), "text": r[4], "admin": r[5]})
            if len(out) >= limit:
                break
        return out

    def clear(self) -> None:
        self.ring.clear()
        self.counts.clear()
        self.total = 0
        self._last_total = 0
        self._tick_from = self.seq
