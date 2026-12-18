"""Shared read-through cache: L1 (this process) -> L2 (Redis, shared by all backends) -> loader.

* single-flight inside the process: N concurrent requests for one key run ONE loader (asyncio future).
* single-flight across backends: a short Redis lock (SET NX PX) elects one loader; the others poll L2.
  Result: 4 backends x many users reading the same expensive answer cost its source one query per TTL.
* stale-on-error: a longer-lived copy is kept; if the loader fails the stale value is served (marked
  stale=True) instead of an error, so a blip at the source does not blank every screen.
* callers namespace keys by what makes an answer differ (e.g. a fingerprint of the credentials used to load it,
  never the user id): users who would get the same answer share the entry, different credentials never do.
Values must be JSON-serialisable (orjson).
"""
from __future__ import annotations

import asyncio
import uuid
import hashlib
import os
import time
from typing import Any, Awaitable, Callable, Dict, Optional, Tuple

import orjson

L1_MAX = int(os.getenv("CACHE_L1_MAX_ENTRIES", "2000"))
STALE_FACTOR = int(os.getenv("CACHE_STALE_FACTOR", "10"))
LOCK_MS = 15000


def fingerprint(*parts: str) -> str:
    return hashlib.sha256("\x1f".join(parts).encode()).hexdigest()[:16]


_RELEASE_LUA = "if redis.call('GET',KEYS[1])==ARGV[1] then return redis.call('DEL',KEYS[1]) else return 0 end"


class SharedCache:
    def __init__(self):
        self.redis = None                      # set at startup (session_manager.redis)
        self._l1: Dict[str, Tuple[float, bytes]] = {}
        self._flight: Dict[str, "asyncio.Future"] = {}
        self.hits_l1 = self.hits_l2 = self.misses = self.stale_served = self.waited = 0

    def _l1_get(self, key: str) -> Optional[bytes]:
        e = self._l1.get(key)
        if e and e[0] > time.monotonic():
            return e[1]
        if e:
            self._l1.pop(key, None)
        return None

    def _l1_put(self, key: str, blob: bytes, ttl: float) -> None:
        if len(self._l1) >= L1_MAX:             # drop the oldest ~10 %
            for k in sorted(self._l1, key=lambda k: self._l1[k][0])[: max(1, L1_MAX // 10)]:
                self._l1.pop(k, None)
        # L1 never outlives half the L2 ttl (and at most 2 s) so cross-backend staleness stays bounded
        self._l1[key] = (time.monotonic() + min(ttl / 2, 2.0), blob)

    async def get_or_load(self, key: str, loader: Callable[[], Awaitable[Any]], ttl: float) -> Any:
        blob = self._l1_get(key)
        if blob is not None:
            self.hits_l1 += 1
            return orjson.loads(blob)
        fut = self._flight.get(key)
        if fut is not None:
            return await asyncio.shield(fut)
        fut = asyncio.get_running_loop().create_future()
        self._flight[key] = fut
        try:
            val = await self._fill(key, loader, ttl)
            fut.set_result(val)
            return val
        except BaseException as e:
            fut.set_exception(e)
            fut.exception()                    # mark retrieved: no "never retrieved" noise when nobody awaits
            raise
        finally:
            self._flight.pop(key, None)

    async def _fill(self, key: str, loader, ttl: float):
        r = self.redis
        owner_tok = None          # set only when THIS call holds the lock; a waiter never deletes someone else's lock
        if r is None:
            self.misses += 1
            return await loader()
        try:
            blob = await r.get("c:" + key)
            if blob:
                self.hits_l2 += 1
                b = blob if isinstance(blob, bytes) else blob.encode()
                self._l1_put(key, b, ttl)
                return orjson.loads(b)
            tok = uuid.uuid4().hex
            got = await r.set("c:lock:" + key, tok, nx=True, px=LOCK_MS)
            if got:
                owner_tok = tok
            if not got:                        # another backend is loading: wait for its result
                deadline = time.monotonic() + 8.0
                while time.monotonic() < deadline:
                    await asyncio.sleep(0.05)
                    blob = await r.get("c:" + key)
                    if blob:
                        self.waited += 1
                        b = blob if isinstance(blob, bytes) else blob.encode()
                        self._l1_put(key, b, ttl)
                        return orjson.loads(b)
        except Exception:
            pass                               # Redis trouble must not break the feature: load directly
        self.misses += 1
        try:
            val = await loader()
        except Exception:
            stale = None
            try:
                stale = await r.get("c:stale:" + key)
            except Exception:
                pass
            if stale:
                self.stale_served += 1
                d = orjson.loads(stale)
                if isinstance(d, dict):
                    d["stale"] = True
                return d
            raise
        finally:
            if owner_tok is not None:
                try:
                    await r.eval(_RELEASE_LUA, 1, "c:lock:" + key, owner_tok)   # compare-and-delete
                except Exception:
                    pass
        blob = orjson.dumps(val)
        try:
            pipe = r.pipeline(transaction=False)
            pipe.set("c:" + key, blob, ex=max(1, int(ttl)))
            pipe.set("c:stale:" + key, blob, ex=max(60, int(ttl * STALE_FACTOR)))
            await pipe.execute()
        except Exception:
            pass
        self._l1_put(key, blob, ttl)
        return val

    def stats(self) -> dict:
        return {"l1_hits": self.hits_l1, "l2_hits": self.hits_l2, "misses": self.misses,
                "stale_served": self.stale_served, "waited_for_peer": self.waited, "l1_entries": len(self._l1)}


shared = SharedCache()
