import os
import time
import json
import orjson
# per-response WebSocket push hot path (WebSocketManager._flush_user) --
# same reasoning as session_manager.py's own use of it, see that file's
# import comment for the compatibility verification.

def _fast_dumps_str(obj) -> str:
    """orjson with a stdlib fallback (see session_manager._fast_dumps)."""
    try:
        return orjson.dumps(obj, option=orjson.OPT_NON_STR_KEYS).decode()
    except Exception:
        return json.dumps(obj)
import asyncio
import logging
from typing import Dict, Optional

from fastapi import WebSocket



logger = logging.getLogger("main")   # same logger name as before the split, so log filters keep working

# === WEBSOCKET MANAGER ===

class WebSocketManager:
    # Batching of high-rate streams: a message whose type is in BATCHABLE_TYPES is not written at once. The first one to
    # land in an empty buffer schedules one flush _MICRO_BATCH_WINDOW_S later (default 15 ms); every batchable message
    # that arrives before then goes out in the same frame, as {"type": "batch", "messages": [...]} (the browser client
    # unpacks it: frontend-src/src/lib/websocket.ts). A lone message waits at most one window; a flood of thousands per
    # second fills each window. Every other message type is control traffic and is flushed immediately, as its own frame,
    # in its original order relative to anything queued before it. The per-connection lock keeps a flush and a
    # disconnect from overlapping; there is at most one flush in flight per user.
    _MICRO_BATCH_WINDOW_S = float(os.getenv("WS_BATCH_WINDOW_MS", "15")) / 1000.0

    # Backpressure: the per-user buffer is bounded. When a slow browser lets it grow past _MAX_BUFFER (+25 % slack, so it
    # is trimmed in one pass), the OLDEST batchable messages are dropped, never control messages. Batchable streams must
    # therefore be "live views" a screen can re-read from an API after a gap; dropped_total counts what was shed.
    _MAX_BUFFER = int(os.getenv("WS_MAX_BUFFER", "20000"))

    def __init__(self):
        self.dropped_total = 0
        # message types that may be micro-batched and shed under backpressure; a product registers its own high-rate
        # stream types (e.g. websocket_manager.BATCHABLE_TYPES.add("terminal_output")). Empty: everything is sent at once.
        self.BATCHABLE_TYPES: set = set()
        # user key -> every live socket of that user (same account open in two
        # browsers/tabs). 2026-10 fix: this used to be ONE socket per user, so a
        # second login silently orphaned the first (it kept looking connected but
        # received nothing) and closing EITHER one deleted the survivor's entry,
        # after which its live updates stopped until a manual refresh.
        self.connections: Dict[str, list] = {}
        self._buffers: Dict[str, list] = {}
        self._locks: Dict[str, asyncio.Lock] = {}
        self._flush_pending: Dict[str, bool] = {}
        self.gone_at: Dict[int, float] = {}        # user_id -> monotonic time the LAST browser socket closed

    async def connect(self, user_id: int, websocket: WebSocket):
        await websocket.accept()
        key = str(user_id)
        self.connections.setdefault(key, []).append(websocket)
        self.gone_at.pop(int(user_id), None)
        self._buffers.setdefault(key, [])
        self._locks.setdefault(key, asyncio.Lock())
        logger.info(f"\U0001F50C WebSocket connected: user {user_id} ({len(self.connections[key])} open)")

    def disconnect(self, user_id: int, websocket: Optional[WebSocket] = None):
        """Drop ONE socket (identity match) or, with websocket=None, all of the
        user's sockets. Per-user buffers/locks are released only when the last
        socket is gone."""
        key = str(user_id)
        socks = self.connections.get(key)
        if socks is not None:
            if websocket is None:
                socks.clear()
            else:
                try:
                    socks.remove(websocket)
                except ValueError:
                    pass  # already removed (send error + endpoint exit both call us)
            if socks:
                logger.info(f"\U0001F50C WebSocket closed: user {user_id} ({len(socks)} still open)")
                return
            self.connections.pop(key, None)
        try:
            self.gone_at[int(user_id)] = time.monotonic()
        except (TypeError, ValueError):
            pass
        self._buffers.pop(key, None)
        self._locks.pop(key, None)
        self._flush_pending.pop(key, None)
        logger.info(f"\U0001F50C WebSocket disconnected: user {user_id}")

    async def send_to_user(self, user_id: int, message: dict):
        key = str(user_id)
        if key not in self.connections:
            logger.debug(f"No WebSocket for user {user_id}")
            return False
        buf = self._buffers.setdefault(key, [])
        buf.append(message)
        if len(buf) > self._MAX_BUFFER + self._MAX_BUFFER // 4:
            excess = len(buf) - self._MAX_BUFFER
            kept, shed = [], 0
            for m in buf:
                if shed < excess and m.get("type") in self.BATCHABLE_TYPES:
                    shed += 1
                    continue
                kept.append(m)
            buf[:] = kept
            self.dropped_total += shed
            logger.warning(f"WebSocket backpressure: user {key} browser too slow, shed {shed} oldest batchable frames")
        if message.get("type") not in self.BATCHABLE_TYPES:
            # control traffic: out at once, as its own frame (see the class comment)
            await self._flush_user(key)
            return True
        if not self._flush_pending.get(key):
            self._flush_pending[key] = True
            asyncio.create_task(self._debounced_flush(key))
        return True

    def send_many_to_user(self, user_id: int, messages: list) -> bool:
        """Queue a run of batchable messages (types in BATCHABLE_TYPES) for one user in a single call (one buffer extend,
        at most one flush timer) instead of one send_to_user() coroutine per message. Control messages must keep using
        send_to_user(), which flushes immediately. Returns False when the user has no live
        WebSocket (caller buffers for the reconnect flush)."""
        key = str(user_id)
        if key not in self.connections:
            return False
        self._buffers.setdefault(key, []).extend(messages)
        if not self._flush_pending.get(key):
            self._flush_pending[key] = True
            asyncio.create_task(self._debounced_flush(key))
        return True

    async def _debounced_flush(self, key: str):
        try:
            await asyncio.sleep(self._MICRO_BATCH_WINDOW_S)
            await self._flush_user(key)
        finally:
            self._flush_pending[key] = False

    async def _flush_user(self, key: str):
        lock = self._locks.setdefault(key, asyncio.Lock())
        async with lock:
            buf = self._buffers.get(key)
            if not buf:
                return
            socks = list(self.connections.get(key) or ())
            if not socks:
                self._buffers[key] = []
                return
            batch = buf
            self._buffers[key] = []
            # Serialise each frame ONCE, then write it to every socket of this user.
            frames = []
            run = []

            def _close_run():
                if not run:
                    return
                if len(run) == 1:
                    frames.append(_fast_dumps_str(run[0]))
                else:
                    frames.append(_fast_dumps_str({"type": "batch", "messages": list(run)}))
                logger.debug(f"sent {len(run)} batched msg(s) to user {key}")
                run.clear()

            # Original order is preserved: a run of consecutive batchable
            # messages is ONE batch frame (or a bare message if just one);
            # every other message type is its own plain frame, never wrapped
            # in a batch (see send_to_user's comment).
            try:
                for m in batch:
                    if m.get("type") in self.BATCHABLE_TYPES:
                        run.append(m)
                    else:
                        _close_run()
                        frames.append(_fast_dumps_str(m))
                _close_run()
            except Exception as e:  # unserialisable payload: log it, don't kill the flush task
                logger.error(f"\u274C WebSocket serialise error for user {key}: {e}")

            for ws in socks:
                try:
                    for f in frames:
                        await ws.send_text(f)
                except Exception as e:
                    logger.error(f"\u274C WebSocket send error for user {key}: {e}")
                    self.disconnect(int(key), ws)

websocket_manager = WebSocketManager()


