"""The correlation id of the request (or WebSocket connection) being handled.

Every HTTP request and WebSocket connection gets one: the caller's `X-Request-ID` when it is a sensible token, otherwise a
new random one. It is sent back in the `X-Request-ID` response header, written into every audit event the request causes
(audit_log), and available to code that wants to log it. Background tasks started from a request inherit it.
"""
import contextvars
import re
import secrets
from typing import Optional

_cid: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar("correlation_id", default=None)
_OK = re.compile(r"^[A-Za-z0-9._:-]{8,64}$")


def new_id() -> str:
    return secrets.token_hex(8)


def from_header(value: Optional[str]) -> str:
    """The caller's id when it looks like one (it is only a label, never trusted for anything else), else a new one."""
    v = (value or "").strip()
    return v if _OK.match(v) else new_id()


def current() -> Optional[str]:
    return _cid.get()


def set_current(cid: Optional[str]):
    return _cid.set(cid)


def reset(token) -> None:
    _cid.reset(token)
