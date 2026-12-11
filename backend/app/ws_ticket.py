"""One-time WebSocket tickets.

A browser cannot set headers on a WebSocket handshake, so the session token used to travel in the URL (?token=) and land in
nginx/proxy access logs, browser history and Referer-less tooling.  Now the page asks `POST /api/auth/ws-ticket` (normal Bearer
auth) for a ticket and opens `/ws/<uid>?ticket=...`:
  * valid for TTL seconds and redeemable ONCE (atomic GETDEL) - a ticket found in a log is already dead;
  * it carries the same "<slot>.<uid>." prefix as the session token, so nginx's routing maps send the socket to the
    same backend as the user's HTTP traffic, unchanged;
  * it is not a session: it cannot call any HTTP endpoint.
WS_REQUIRE_TICKET=1 (docker/.env) additionally refuses the old ?token= form once every browser has the new frontend.
"""
import json
import secrets
from typing import Optional

TTL = 30
PREFIX = "wsticket:"


def ticket_for(token: str) -> Optional[str]:
    """Same routing prefix as the token (everything before the last dot) + fresh randomness. None if the token has no prefix."""
    head, dot, _ = token.rpartition(".")
    if not dot or not head:
        return None
    return f"{head}.{secrets.token_urlsafe(24)}"


async def issue(redis, token: str, session_json: str) -> Optional[str]:
    t = ticket_for(token)
    if t is None or redis is None:
        return None
    await redis.set(PREFIX + t, session_json, ex=TTL)
    return t


async def redeem(redis, ticket: str) -> Optional[dict]:
    if redis is None or not ticket or len(ticket) > 200:
        return None
    raw = await redis.execute_command("GETDEL", PREFIX + ticket)       # atomic: two sockets racing for one ticket -> one wins
    if not raw:
        return None
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return None
