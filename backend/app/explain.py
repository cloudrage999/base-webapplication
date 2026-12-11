"""Plain-words explanations of MMTP refusal / disconnect / error codes.

The table lives in mmtp_service/mmtp_reasons.json (shared with the Go daemon: tools/hubd/scripts/gen_reasons.py
generates mmtp/reasons_gen.go from the same file, and tests/test_explain.py fails if the two drift apart).
"""
import json
import os
from typing import Optional

_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "mmtp_service", "mmtp_reasons.json")
KINDS = ("conx_nack", "start_nack", "dcnx", "err_ind")

with open(_PATH, encoding="utf-8") as _f:
    _RAW = json.load(_f)
_TABLES = {k: v for k, v in _RAW.items() if k in KINDS}
_SUB = _RAW.get("invalid_field_sub", [])


def all_reasons() -> dict:
    return _TABLES


def explain(kind: str, code: int) -> dict:
    if kind not in _TABLES:
        raise ValueError(f"unknown kind '{kind}' (one of: {', '.join(KINDS)})")
    for r in _TABLES[kind]:
        if r["code"] == int(code):
            return dict(r)
    return {"code": int(code), "name": "UNKNOWN", "meaning": f"The hub sent a {kind} code ({code}) this client does not know.",
            "hint": "Look the code up in the hub's own documentation or log."}


def explain_sub(sub: int) -> Optional[dict]:
    """Meaning of an ERR-IND "InvalidField" sub-code (1-7), or None when the sub-code is not known."""
    for r in _SUB:
        if r["code"] == int(sub):
            return dict(r)
    return None


def refusal_text(kind: str, code: Optional[int], what: str) -> str:
    """One sentence for a user: 'The hub refused the receiver login: UNKNOWN_MEMBER (3) - ... Hint.'"""
    if code is None:
        return f"{what}: the hub gave no reason."
    r = explain(kind, int(code))
    return f"{what}: {r['name']} ({r['code']}) - {r['meaning']} {r['hint']}"
