"""Diagnostics for in-process MMTP sessions: a bounded event history and one-shot protocol fault injection.

Mirrors the Go daemon (tools/hubd/mmtp/events.go, fault.go) so both session engines answer the same API.
The in-process engine implements the faults that matter for testing a hub's error handling; the names it does
not implement are listed by FaultPlan.catalog() with supported=False so the UI can grey them out.
"""
import time
from collections import deque
from typing import Optional

EVENT_CAP = 200


class EventLog:
    def __init__(self, cap: int = EVENT_CAP):
        self._buf = deque(maxlen=cap)
        self._next = 0

    def add(self, level: str, kind: str, message: str, code: Optional[int] = None, name: str = "", hint: str = "") -> dict:
        self._next += 1
        e = {"id": self._next, "time": time.time(), "level": level, "kind": kind, "message": message}
        if code is not None:
            e.update(code=code, name=name, hint=hint)
        self._buf.append(e)
        return e

    def add_reason(self, level: str, kind: str, what: str, reason_kind: str, code: int) -> dict:
        import explain
        r = explain.explain(reason_kind, code)
        return self.add(level, kind, f"{what}: {r['name']} - {r['meaning']}", r["code"], r["name"], r["hint"])

    def since(self, after: int = 0, max_n: int = 0):
        out = [e for e in self._buf if e["id"] > after]
        if max_n and len(out) > max_n:
            out = out[-max_n:]
        return out, self._next


# name -> (description, roles, supported by the in-process engine)
CATALOG = [
    ("skip_seq", "Next data batch skips a sequence number (the hub should answer ERR-IND 1, sequence inconsistency).", "sender", True),
    ("dup_seq", "Next data batch repeats its first message (the hub should answer ERR-IND 2, already received).", "sender", True),
    ("bad_field", "Next data batch has an invalid length field in its first message (the hub should answer ERR-IND 3 or close).", "sender", True),
    ("bad_etx", "Next data batch ends with a wrong end byte (the hub should answer ERR-IND 5 or close).", "sender", True),
    ("drop_sync_ack", "Ignore the next SYNC-ACK from the hub: shows how the sender copes with a lost acknowledgement.", "sender", True),
    ("wrong_start_id", "Answer the hub's next START-REQ with a wrong message id. Needs hubd (HUBD_URL).", "sender", False),
    ("mute_heartbeat", "Stop sending HEARTBEAT for a while: shows the hub's idle-timeout behaviour.", "any", True),
    ("abort", "Cut the TCP connection without a disconnect request.", "any", True),
]
NAMES = [c[0] for c in CATALOG]


def catalog(engine: str = "python") -> list:
    return [{"name": n, "description": d, "roles": r, "supported": (s or engine == "hubd")} for n, d, r, s in CATALOG]


class FaultPlan:
    """One-shot faults armed on a session. `allowed` must be set by the owner (the manager) - never by a request."""

    def __init__(self):
        self.allowed = False
        self.pending = {}
        self.mute_until = 0.0

    def arm(self, name: str, param: int = 0, role: str = "sender") -> None:
        if not self.allowed:
            raise PermissionError("fault injection is not enabled for this session")
        spec = next((c for c in CATALOG if c[0] == name), None)
        if spec is None:
            raise ValueError(f"unknown fault '{name}'")
        if not spec[3]:
            raise ValueError(f"fault '{name}' is not supported by the in-process engine (use hubd)")
        if spec[2] == "sender" and role != "sender":
            raise ValueError(f"fault '{name}' applies to sender sessions only")
        if name == "mute_heartbeat":
            self.mute_until = time.monotonic() + (param if param > 0 else 30)
            return
        self.pending[name] = self.pending.get(name, 0) + 1

    def take(self, name: str) -> bool:
        if not self.pending:               # hot path: nothing armed
            return False
        n = self.pending.get(name, 0)
        if n <= 0:
            return False
        if n == 1:
            del self.pending[name]
        else:
            self.pending[name] = n - 1
        return True

    def muted(self) -> bool:
        return self.mute_until > time.monotonic()

    def armed(self) -> dict:
        return dict(self.pending)
