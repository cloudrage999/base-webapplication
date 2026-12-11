"""'Remember me on this device': a long-lived, single-device, rotating login token. The password is NEVER stored anywhere.

 * issued only after a real password login (the user ticked the box), 256-bit random, only its SHA-256 is kept (Redis, TTL REMEMBER_DAYS)
 * redeeming it rotates it (the old one dies at once), so a copied token works at most once before the real device notices
 * bound to the password: changing/resetting the password, disabling the user or a forced password change all make it useless
 * at most MAX_DEVICES per user; 'forget' removes one, 'revoke_all' removes every device (used on password change)"""
from __future__ import annotations

import hashlib
import json
import os
import secrets
import time
from typing import Optional

DAYS = int(os.getenv("REMEMBER_DAYS", "30"))
MAX_DEVICES = int(os.getenv("REMEMBER_MAX_DEVICES", "8"))
P = "rdev:"
S = "rdevs:"


def _h(t: str) -> str:
    return hashlib.sha256(t.encode()).hexdigest()


def pw_fingerprint(password_hash: str) -> str:
    return hashlib.sha256(("pw|" + password_hash).encode()).hexdigest()[:24]


async def issue(r, user_id: int, password_hash: str, label: str = "") -> Optional[str]:
    if r is None:
        return None
    t = secrets.token_urlsafe(40)
    h = _h(t)
    ttl = DAYS * 86400
    await r.set(P + h, json.dumps({"uid": user_id, "pw": pw_fingerprint(password_hash), "at": int(time.time()), "label": label[:80]}), ex=ttl)
    await r.zadd(S + str(user_id), {h: time.time()})
    await r.expire(S + str(user_id), ttl)
    extra = await r.zcard(S + str(user_id)) - MAX_DEVICES        # oldest devices fall off
    if extra > 0:
        for old in await r.zrange(S + str(user_id), 0, extra - 1):
            await r.delete(P + old)
        await r.zremrangebyrank(S + str(user_id), 0, extra - 1)
    return t


async def redeem(r, token: str) -> Optional[dict]:
    """Return the stored record and consume the token (caller then issues a fresh one), or None."""
    if r is None or not token or len(token) > 200:
        return None
    h = _h(token)
    raw = await r.getdel(P + h)
    if not raw:
        return None
    rec = json.loads(raw)
    await r.zrem(S + str(rec["uid"]), h)
    return rec


async def forget(r, token: str) -> None:
    if r is None or not token or len(token) > 200:
        return
    h = _h(token)
    raw = await r.getdel(P + h)
    if raw:
        await r.zrem(S + str(json.loads(raw)["uid"]), h)


async def revoke_all(r, user_id: int) -> int:
    if r is None:
        return 0
    hs = await r.zrange(S + str(user_id), 0, -1)
    for h in hs:
        await r.delete(P + h)
    await r.delete(S + str(user_id))
    return len(hs)
