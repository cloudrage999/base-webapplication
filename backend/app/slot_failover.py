"""Self-healing when a backend slot dies (architecture review C1).

Before: a token is pinned to "its" slot by nginx and nginx never fails over ("slow is better than wrong"), so one crashed
backend answered 502 to its users until their 24 h token expired.

Now, for SAFE requests only (GET/HEAD): when nginx cannot reach the pinned slot it retries the request once on any backend
with `X-Slot-Failover: 1` (see docker/nginx.conf, @slot_failover).  This middleware then
  * does nothing unless the header is present, the token has a slot prefix, and that slot's heartbeat has EXPIRED (a slot that is
    merely slow or restarting keeps its users: answer 503 {"code":"slot_down"} and the client retries);
  * otherwise moves the session to a live slot: new token "<new slot>.<uid>.<random>" with the same session data and remaining
    lifetime, old token left alive for GRACE_S seconds (in-flight requests, other tabs), the request is served with the new
    token and the response carries `X-Session-Token`, which the frontend adopts (HTTP and WebSocket then route to the new slot);
  * never touches POST/PUT/DELETE: those fail fast with 503 and succeed once the next GET has moved the session.
Hub sessions of the dead process: with hubd (HUBD_URL) the hub connection outlives the backend, and the backend that serves
the user next takes it over -- no reconnect, sequence numbers continue, responses resume at the last checkpoint (see
mmtp_manager.reattach_session and routers/session._is_stale_session). Without hubd they are gone with it: the session is
marked ended on the first request (it used to stay "connected" with no backend behind it) and the user reconnects.
"""
import json
import logging
import re
import secrets
from typing import Optional

import placement

logger = logging.getLogger(__name__)
GRACE_S = 120
_TOKEN = re.compile(r"^([1-9])\.(\d+)\.[A-Za-z0-9_-]+$")


async def adopt(redis, old_token: str) -> Optional[str]:
    """Move the session behind `old_token` to a live slot. Returns the new token, or None when it must not / cannot be done."""
    m = _TOKEN.match(old_token or "")
    if redis is None or not m:
        return None
    old_slot, uid = int(m.group(1)), int(m.group(2))
    if await redis.exists(placement.hb_key(old_slot)):
        return None                                   # the slot is alive (restarting / slow): it keeps its users
    raw = await redis.get(f"session:{old_token}")
    if not raw:
        return None
    slot = await placement.pick_slot(redis, uid)
    if not slot or slot == old_slot:
        return None
    ttl = await redis.ttl(f"session:{old_token}")
    new = placement.make_token(slot, uid, secrets.token_urlsafe(32))
    await redis.set(f"session:{new}", raw, ex=ttl if ttl and ttl > 0 else 86400)
    await redis.expire(f"session:{old_token}", GRACE_S)
    logger.warning("slot %s is down: moved user %s to slot %s", old_slot, uid, slot)
    return new


class SlotFailoverMiddleware:
    """Pure ASGI (no per-request overhead beyond one header scan)."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        flagged, auth_idx, token = False, -1, ""
        for i, (k, v) in enumerate(scope["headers"]):
            if k == b"x-slot-failover" and v == b"1":
                flagged = True
            elif k == b"authorization" and v[:7].lower() == b"bearer ":
                auth_idx, token = i, v[7:].decode("latin-1")
        if not flagged:
            return await self.app(scope, receive, send)
        if auth_idx < 0:
            return await self.app(scope, receive, send)            # no session yet (login): safe to serve anywhere
        m = _TOKEN.match(token)
        if not m:
            return await self.app(scope, receive, send)            # legacy "<uid>.<random>" token: no slot, any backend can serve it
        if scope["method"] not in ("GET", "HEAD"):
            return await self._down(scope, receive, send)          # never replay a write on another backend
        from auth import ctl
        redis_client = ctl()
        try:
            new = await adopt(redis_client, token)
        except Exception:
            logger.warning("slot failover failed", exc_info=True)
            new = None
        if new is None:
            return await self._down(scope, receive, send)          # slot looks alive (restarting), no live target, or no session
        headers = list(scope["headers"])
        headers[auth_idx] = (b"authorization", f"Bearer {new}".encode())
        scope = dict(scope, headers=headers)

        async def send2(message):
            if message["type"] == "http.response.start":
                message = dict(message, headers=list(message.get("headers", [])) + [(b"x-session-token", new.encode())])
            await send(message)

        await self.app(scope, receive, send2)

    @staticmethod
    async def _down(scope, receive, send):
        body = json.dumps({"detail": "Your backend is restarting. Retrying automatically.", "code": "slot_down"}).encode()
        await send({"type": "http.response.start", "status": 503, "headers": [(b"content-type", b"application/json"), (b"retry-after", b"3"), (b"content-length", str(len(body)).encode())]})
        await send({"type": "http.response.body", "body": body})
