"""Client for tools/respd (Go): offloads the Redis response state machine from the event loop.

Safety rules
* Only a failure to CONNECT (nothing sent) falls back to the in-process path.  Once a request has been written
  the outcome is unknown (respd may have applied it), and the state machine is not idempotent (every 0105 is
  counted), so such a failure is raised exactly like a Redis error on the Python path.
* After a connect failure the client stays on the Python path for RESPD_RETRY_SECONDS (circuit breaker), then
  probes again -- so a missing/restarting respd never costs more than one failed connect per interval.
"""
from __future__ import annotations

import asyncio
import os
import struct
import time
from typing import List, Optional, Sequence, Tuple

_ADDR = os.getenv("RESPD_ADDR", "")                     # "respd:7070"; empty = feature off
MIN_BATCH = int(os.getenv("RESPD_MIN_BATCH", "16"))
_RETRY = float(os.getenv("RESPD_RETRY_SECONDS", "5"))
_POOL_SIZE = int(os.getenv("RESPD_POOL", "8"))


class RespdUnavailable(Exception):
    """Could not connect; nothing was sent."""


class RespdError(Exception):
    pass


def pack_request(prefix: str, stats: str, ttl: int, now: str, norm: Sequence[Tuple[str, str, str]]) -> bytes:
    pb, sb, nb = prefix.encode(), stats.encode(), now.encode()
    parts = [b"\x01", struct.pack(">H", len(pb)), pb, struct.pack(">H", len(sb)), sb,
             struct.pack(">I", ttl), bytes((len(nb),)), nb, struct.pack(">I", len(norm))]
    for nid, data, mt in norm:
        nb_, mb, db = nid.encode(), mt.encode(), data.encode()
        parts += (bytes((len(nb_),)), nb_, bytes((len(mb),)), mb, struct.pack(">I", len(db)), db)
    body = b"".join(parts)
    return struct.pack(">I", len(body)) + body


class RespdClient:
    def __init__(self, addr: str):
        host, _, port = addr.rpartition(":")
        self.host, self.port = host, int(port)
        self._free: List[Tuple[asyncio.StreamReader, asyncio.StreamWriter]] = []
        self._loop: Optional[asyncio.AbstractEventLoop] = None   # the loop the pooled sockets belong to
        self._down_until = 0.0
        self.calls = 0
        self.fallbacks = 0

    @property
    def available(self) -> bool:
        return time.monotonic() >= self._down_until

    async def _conn(self):
        loop = asyncio.get_running_loop()
        if loop is not self._loop:
            # sockets opened on another (finished) event loop cannot be used here: forget them and start a new pool.
            # One loop per process in production; this matters for a restarted loop, tests, and scripts.
            for _, wr in self._free:
                try:
                    wr.close()
                except Exception:
                    pass
            self._free.clear()
            self._loop = loop
        if self._free:
            return self._free.pop()
        try:
            return await asyncio.wait_for(asyncio.open_connection(self.host, self.port), 1.0)
        except (OSError, asyncio.TimeoutError) as e:
            self._down_until = time.monotonic() + _RETRY
            self.fallbacks += 1
            raise RespdUnavailable(str(e)) from e

    async def process(self, prefix: str, stats: str, ttl: int, now: str,
                      norm: Sequence[Tuple[str, str, str]]) -> List[int]:
        """Returns indexes into `norm` of the responses to broadcast."""
        req = pack_request(prefix, stats, ttl, now, norm)
        rd, wr = await self._conn()
        ok = False
        try:
            wr.write(req)
            await wr.drain()
            hdr = await asyncio.wait_for(rd.readexactly(4), 30.0)
            body = await asyncio.wait_for(rd.readexactly(struct.unpack(">I", hdr)[0]), 30.0)
            ok = True
        finally:
            if ok:
                self._free.append((rd, wr)) if len(self._free) < _POOL_SIZE else wr.close()
            else:
                wr.close()
        self.calls += 1
        if body[0] != 0:
            raise RespdError(body[1:].decode(errors="replace"))
        n = struct.unpack(">I", body[1:5])[0]
        return list(struct.unpack(f">{n}I", body[5:5 + 4 * n]))


_client: Optional[RespdClient] = None


def get_client() -> Optional[RespdClient]:
    global _client
    if not _ADDR:
        return None
    if _client is None:
        _client = RespdClient(_ADDR)
    return _client
