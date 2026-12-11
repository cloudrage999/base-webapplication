"""Evidence: raw captured responses of a run, compressed in chunks.  Everything else is derived from it.

Hot path (``RunRecorder.on_response``) does no parsing: it maps the order id to its position in the scenario
with the block table, appends (position, type, data) to a list and stamps the receive time.  Full chunks are
compressed off the event loop and written by the sink as they fill, so memory stays bounded by the chunk size
no matter how large the run is.

Chunk format (before zlib):  repeated  [u32 position][u32 ms since run start][4s type][u16 len][data]
"""
from __future__ import annotations

import asyncio
import logging
import struct
import time
import zlib
from bisect import bisect_right
from typing import Awaitable, Callable, Dict, Iterable, Iterator, List, Optional, Tuple

logger = logging.getLogger(__name__)

_HDR = struct.Struct("<II4sH")
COMPRESS_LEVEL = 3
CHUNK_ROWS = 20000

Row = Tuple[int, str, str]


def encode_chunk(rows: List[Tuple[int, int, str, str]]) -> bytes:
    """rows: (position, ms, type, data) -> compressed bytes."""
    pack = _HDR.pack
    parts = []
    for pos, ms, mt, data in rows:
        b = data.encode("latin-1", "replace")
        parts.append(pack(pos, ms & 0xFFFFFFFF, mt.encode("ascii", "replace")[:4].ljust(4), len(b)))
        parts.append(b)
    return zlib.compress(b"".join(parts), COMPRESS_LEVEL)


def decode_chunk(blob: bytes) -> Iterator[Tuple[int, int, str, str]]:
    raw = zlib.decompress(blob)
    o, n, size = 0, len(raw), _HDR.size
    unpack = _HDR.unpack_from
    while o < n:
        pos, ms, mt, ln = unpack(raw, o)
        o += size
        yield pos, ms, mt.decode("ascii").strip(), raw[o:o + ln].decode("latin-1")
        o += ln


def rows_of(chunks: Iterable[bytes]) -> Iterator[Row]:
    """(position, type, data) in arrival order across chunks."""
    for blob in chunks:
        for pos, _ms, mt, data in decode_chunk(blob):
            yield pos, mt, data


Sink = Callable[[int, int, int, bytes], Awaitable[None]]   # (seq, rows, raw_rows_bytes_estimate, blob)


class RunRecorder:
    """Taps responses for ONE run on ONE session.  Orders outside the run's blocks cost one dict-free bisect."""

    def __init__(self, run_id: str, sink: Sink, chunk_rows: int = CHUNK_ROWS):
        self.run_id = run_id
        self.sink = sink
        self.chunk_rows = chunk_rows
        self._starts: List[int] = []                       # first order id of each block (sorted)
        self._blocks: List[Tuple[int, int, int]] = []      # (first_id, count, offset in scenario)
        self._cur = (1, 0, 0)                              # cache of the last block used: (first, end, offset)
        self.buf: List[Tuple[int, int, str, str]] = []
        self.count = 0
        self.t0 = time.perf_counter_ns()
        self.last_at = time.monotonic()
        self._seq = 0
        self._tasks: List[asyncio.Task] = []
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self.bytes_stored = 0
        self.chunks = 0
        self.closed = False
        self.pending_peak = 0

    # -- block table ----------------------------------------------------------------------------------
    def add_block(self, first_id: int, count: int, offset: int) -> None:
        if count <= 0:
            return
        i = bisect_right(self._starts, first_id)
        self._starts.insert(i, first_id)
        self._blocks.insert(i, (first_id, count, offset))

    def add_ids(self, start_index: int, ids: List[str]) -> None:
        """Called by the bulk sender per prepared chunk: ids are consecutive from one Redis INCRBY; if they
        ever are not, they are split into several blocks so pairing stays exact."""
        if not ids:
            return
        nums = [int(x) for x in ids]
        run_start = 0
        for k in range(1, len(nums) + 1):
            if k == len(nums) or nums[k] != nums[k - 1] + 1:
                self.add_block(nums[run_start], k - run_start, start_index + run_start)
                run_start = k

    @property
    def blocks(self) -> List[Tuple[int, int, int]]:
        return list(self._blocks)

    # -- hot path --------------------------------------------------------------------------------------
    def on_response(self, order_id: str, mtype: str, data: str) -> None:
        if self.closed:
            return
        try:
            n = int(order_id)
        except (TypeError, ValueError):
            return
        first, end, off = self._cur
        if not (first <= n < end):
            i = bisect_right(self._starts, n) - 1
            if i < 0:
                return
            f, c, o = self._blocks[i]
            if n >= f + c:
                return
            first, end, off = self._cur = (f, f + c, o)
        self.buf.append((off + n - first, (time.perf_counter_ns() - self.t0) // 1_000_000, mtype, data))
        self.count += 1
        self.last_at = time.monotonic()
        if len(self.buf) >= self.chunk_rows:
            self._rotate()

    # -- chunking --------------------------------------------------------------------------------------
    def _rotate(self) -> None:
        rows, self.buf = self.buf, []
        if not rows:
            return
        seq = self._seq
        self._seq += 1
        if self._loop is None:
            self._loop = asyncio.get_running_loop()
        self._tasks.append(self._loop.create_task(self._flush(seq, rows)))
        self.pending_peak = max(self.pending_peak, sum(1 for t in self._tasks if not t.done()))

    async def _flush(self, seq: int, rows) -> None:
        blob = await asyncio.get_running_loop().run_in_executor(None, encode_chunk, rows)
        await self.sink(seq, len(rows), 0, blob)
        self.bytes_stored += len(blob)
        self.chunks += 1

    async def close(self) -> dict:
        """Stop recording and wait until every chunk is written."""
        self.closed = True
        self._rotate()
        if self._tasks:
            res = await asyncio.gather(*self._tasks, return_exceptions=True)
            errs = [r for r in res if isinstance(r, Exception)]
            if errs:
                raise RuntimeError(f"evidence write failed: {errs[0]}")
        return {"responses": self.count, "chunks": self.chunks, "bytes": self.bytes_stored,
                "blocks": self._blocks, "pending_peak": self.pending_peak}


# ---- registry: (user_id, hub_name) -> recorder, read by the response path ---------------------------------
ACTIVE: Dict[str, RunRecorder] = {}


def session_key(user_id: int, hub_name: str) -> str:
    return f"{user_id}_{hub_name}"
