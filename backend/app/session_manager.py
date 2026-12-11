# session_manager.py
#
# Bug-fixes vs uploaded version:
#
#   FIX-1  Executed count inflated (Analytics & Operations panel)
#          0105 was being counted but the SAME Redis order-detail key was
#          being read multiple times on page refresh and each time
#          `update_order_response` re-applied the stats increment.
#          Root cause: update_order_response never checked whether the
#          response type had already been counted for THAT specific order.
#          Now every stat increment is guarded by checking
#          order_detail["counted_types"] – a list that is persisted with
#          the order detail so it survives restarts.
#
#   FIX-2  Executed count inflated on refresh (charts show more)
#          On restore, `restoreOrdersStateFromRedis` reads stats from
#          `session_stats:{user}:{hub}` which was being incremented again
#          by `update_order_response` every time the WebSocket replayed an
#          old 0105 that arrived after the 30-second backlog window (i.e.
#          an execution for an order that was genuinely new this session but
#          whose 0105 came late).  The `counted_types` guard in FIX-1
#          eliminates the double-increment.
#
#   FIX-3  Accepted count wrong in Real-time flow
#          0172 was counted every call, even when the same 0172 arrived
#          twice (rare hub retransmit).  Now uses `counted_types` guard.
#
#   FIX-4  Added get_next_counter_batch() for the batch send endpoint
#          (single INCRBY instead of N individual INCR calls).
#
#   FIX-5  Added store_orders_batch() – single Redis pipeline for N orders.
#
#   FIX-6  get_next_counter() now does INCR + EXPIRE in one pipeline.
#
#   FIX-7  store_order() now issues all six Redis calls in one pipeline.

import respd_client
import json
import os
import uuid
import socket
import base64
import zlib
import orjson  # PERFORMANCE (2026-09): used only on the per-response hot path
# (see _update_order_response_locked below) -- a drop-in, faster
# serializer for exactly the same JSON data, no change to what's stored
# or how it's structured. json.dumps output is valid input to orjson.loads
# and vice versa (verified), so this is safe to mix with the many other
# json.dumps/loads call sites in this file that were left alone -- those
# aren't in the hot path, so touching them wasn't worth the extra risk.


def _fast_dumps(obj) -> bytes:
    """orjson with a stdlib fallback. orjson is stricter than json in a few
    edge cases (non-str dict keys, ints beyond 64 bits) -- rather than let
    a hot-path serialization raise where the old code wouldn't have, fall
    back to json.dumps for that one payload. Output is valid JSON either
    way, and readable by both orjson.loads and json.loads."""
    try:
        return orjson.dumps(obj, option=orjson.OPT_NON_STR_KEYS)
    except Exception:
        return json.dumps(obj).encode()


# ── PERF (2026-10): pre-packed RESP for the two hot Redis commands ───────────
# redis-py builds every command through a generic, Python-level packer
# (per-argument encode + chunk list). Measured against a real Redis in a
# 400-command pipeline: ~5.9-8.3 us per SETEX through redis-py's pipeline vs
# ~2.1-2.4 us with the command bytes built directly -- the single largest
# per-response cost left on the receive path once Kafka left the process.
# Only SETEX and HINCRBY are packed by hand (both have a trivial, fixed wire
# shape); everything else keeps using redis-py normally.
def _resp_setex(key: bytes, ttl_b: bytes, value: bytes) -> bytes:
    return b"*4\r\n$5\r\nSETEX\r\n$%d\r\n%s\r\n$%d\r\n%s\r\n$%d\r\n%s\r\n" % (
        len(key), key, len(ttl_b), ttl_b, len(value), value)


def _resp_cmd(*args) -> bytes:
    """Generic RESP packer for the few non-hot commands that share a raw
    batch with SETEX/HINCRBY (ZADD, EXPIRE). Encodes exactly like redis-py's
    encoder: bytes as-is, str as UTF-8, int as decimal, float via repr()."""
    out = [b"*%d\r\n" % len(args)]
    for a in args:
        if a.__class__ is bytes:
            b = a
        elif a.__class__ is str:
            b = a.encode()
        elif a.__class__ is float:
            b = repr(a).encode()
        else:
            b = b"%d" % a
        out.append(b"$%d\r\n%s\r\n" % (len(b), b))
    return b"".join(out)


# Keys examined per SCAN call when sweeping by pattern (Redis default is 10).
_SCAN_COUNT = int(os.environ.get("REDIS_SCAN_COUNT", "10000"))


_MULTI = b"*1\r\n$5\r\nMULTI\r\n"
_EXEC = b"*1\r\n$4\r\nEXEC\r\n"


def _resp_hincrby(key: bytes, field: bytes, n: int) -> bytes:
    nb = b"%d" % n
    return b"*4\r\n$7\r\nHINCRBY\r\n$%d\r\n%s\r\n$%d\r\n%s\r\n$%d\r\n%s\r\n" % (
        len(key), key, len(field), field, len(nb), nb)
import asyncio
import logging
from datetime import datetime
from redis.exceptions import ResponseError as _RedisResponseError
from typing import Optional, Dict, List
import redis.asyncio as redis
import order_store

logger = logging.getLogger(__name__)

# WebSocket manager injected at startup (breaks circular import)
_websocket_manager = None

def set_websocket_manager(ws_manager):
    global _websocket_manager
    _websocket_manager = ws_manager
    logger.info("✅ websocket_manager injected into session_manager")


INSTANCE_ID = os.environ.get("HOSTNAME") or socket.gethostname()


class TradingSessionManager:
    def __init__(self, redis_client: redis.Redis):
        self.redis = redis_client
        self.monitoring_tasks: Dict[str, asyncio.Task] = {}
        self._purge_tasks: set = set()      # background cleanups of ended sessions (end_session defer_purge)
        self.SESSION_TTL = 28800  # 8 hours
        # FIX-3: per-order asyncio.Lock to prevent GET-modify-SET race condition
        # when 0172 and 0105 arrive simultaneously for the same order.
        self._order_locks: dict = {}
        # PERFORMANCE (item 4): _order_locks was only ever cleaned up
        # wholesale at session end (_cleanup_session_locks) -- during a
        # long or large session it grew one entry per order for the
        # session's entire lifetime with no mid-session trimming at all.
        # At 10k+ orders that's real, unbounded memory growth. This
        # periodic sweep (started in main.py's startup event, see
        # start_order_lock_sweep) removes entries whose lock is not
        # CURRENTLY held. This is safe under asyncio's single-threaded
        # cooperative model: checking `.locked()` and then `del`-ing the
        # dict entry has no `await` between them, so nothing else can run
        # in between and race it. A coroutine that already obtained a
        # reference to the old Lock object (e.g. it's queued waiting to
        # acquire it) is completely unaffected by the dict entry being
        # removed -- it keeps working against that same object; only a
        # brand-new caller after the sweep would create a fresh Lock,
        # which is exactly the same as if that order's lock had simply
        # never existed yet.
        self._order_lock_sweep_task: Optional[asyncio.Task] = None
        # PERF: in-process cache of start_counter, keyed by "{user_id}_{hub_name}".
        # should_process_response() is called on EVERY incoming hub response —
        # at high throughput (target ~70k/s) a full Redis GET + json.loads of
        # the whole session object just to read one field that only changes
        # once per session (at START_ACK) is a real, measurable bottleneck.
        # This cache holds (start_counter, status) and is populated by
        # initialize_counter() and invalidated by end_session()/disconnect.
        self._start_counter_cache: Dict[str, tuple] = {}

    # =========================================================================
    # SESSION LIFECYCLE
    # =========================================================================

    async def create_session(self, user_id: int, hub_name: str, hub_config) -> Dict:
        session_key = f"trading_session:{user_id}:{hub_name}"
        existing = await self.redis.get(session_key)
        if existing:
            return {
                "error": "Session already exists for this hub",
                "existing_session": json.loads(existing)
            }

        session_id   = f"session_{user_id}_{hub_name}_{int(datetime.utcnow().timestamp())}"
        session_data = {
            "session_id":      session_id,
            "user_id":         user_id,
            "hub_name":        hub_name,
            "status":          "connecting",
            "start_counter":   None,
            "current_counter": None,
            "created_at":      datetime.utcnow().isoformat(),
            # Which backend process owns the live hub sockets for this session.
            # Only the owner may declare the session stale (see main._is_stale_session).
            "owner":           INSTANCE_ID,
            "last_activity":   datetime.utcnow().isoformat(),
            "stats": {"sent": 0, "accepted": 0, "rejected": 0, "executed": 0, "pending": 0}
        }

        # BUG FIX (2026-09, found via full-thread trace): order_data:{user}:{hub}:{order_id}
        # is keyed ONLY by user/hub/order_id -- there is no session component in this key
        # at all. This used to also mean the per-hub order counter reset to 1 every new
        # session (end_session() used to delete counter:{user}:{hub}) -- that reset has
        # since been removed (see end_session()'s own comment on why), so order IDs no
        # longer repeat session to session going forward. This sweep stays in place as a
        # second layer of defense for anything already left over from BEFORE that fix, or
        # from a session that ended uncleanly (a plain browser refresh, a crash), whose
        # order_data entries would otherwise just sit there until their own TTL expires --
        # and even end_session()'s own cleanup only deletes the order_ids it still had a
        # live pointer to, not a guaranteed sweep. Without this, a leftover order 1 from
        # before this fix could still silently get overwritten by a genuinely new order 1,
        # and a late hub response meant for the OLD one would then land on the new one --
        # this is the mechanism behind "sent one order, got rejected correctly, then a
        # 0172 arrived out of nowhere a few seconds later." Sweeping every order_data key
        # for this user+hub at the START of every new session guarantees a clean slate:
        # any order_id this session hasn't sent yet has NO Redis record, so a late/stale
        # response for it correctly falls into _update_order_response_locked's existing
        # "not our order, discard" path instead of corrupting a live one.
        # PERF FIX (2026-09, same issue as end_session()'s cleanup -- see
        # that function's own comment for the full mechanism/evidence):
        # this collects leftover keys via the non-blocking scan_iter (fine,
        # already chunked internally by Redis's own SCAN cursor), but used
        # to delete them all in ONE call -- for a session with tens of
        # thousands of leftover orders, that single DEL call alone can
        # freeze the whole single-threaded Redis server for hundreds of ms,
        # for every other user too. Batch the delete the same way.
        # PERF (2026-10): scan_iter() with no `count` makes Redis return ~10 keys
        # per round trip, so this walk of the WHOLE keyspace cost one network
        # round trip per 10 keys of EVERYONE's data (measured: 300k keys ->
        # 29,165 round trips, 3.2 s; count=10000 -> 30 round trips, 0.16 s).
        # PERF (tools-usage review #3): walk THIS user's own order index (orders:{user}:{hub}) instead of SCANning the
        # whole keyspace of every user for order_data:{user}:{hub}:* -- cost now depends on this user's orders only.
        _orders_idx = f"orders:{user_id}:{hub_name}"
        _swept, _off = 0, 0
        while True:
            page = await self.redis.zrange(_orders_idx, _off, _off + 999)
            if not page:
                break
            await self.redis.unlink(*[f"order_data:{user_id}:{hub_name}:{(o.decode() if isinstance(o, bytes) else o)}" for o in page])
            _swept += len(page)
            _off += 1000
            if len(page) < 1000:
                break
            await asyncio.sleep(0)
        if _swept:
            await self.redis.unlink(_orders_idx)
            logger.info(f"🧹 Cleared {_swept} leftover order record(s) for {user_id}:{hub_name} before new session")
        await order_store.delete_all(self.redis, user_id, hub_name)

        pipe = self.redis.pipeline()
        pipe.set(session_key, json.dumps(session_data), ex=self.SESSION_TTL)
        pipe.delete(f"orders:{user_id}:{hub_name}")
        pipe.hset(f"session_stats:{user_id}:{hub_name}",
                  mapping={"sent": 0, "accepted": 0, "rejected": 0, "executed": 0, "pending": 0})
        pipe.expire(f"session_stats:{user_id}:{hub_name}", self.SESSION_TTL)
        # BUG FIX (2026-09, found via full-thread trace): _update_order_response_locked's
        # 0144/0147 dedup set is keyed as f"rejcounted:{response_type}:session_stats:{user}:{hub}"
        # -- the SAME key name every time a session is (re)created for this user+hub, since
        # it's derived only from user_id/hub_name, not anything session-instance-specific.
        # This used to matter a lot more, back when the per-hub order counter
        # (counter:{user}:{hub}) was deleted in end_session() and order IDs restarted at 1
        # every new session -- that reset has since been removed (see end_session()'s own
        # comment), so order IDs no longer repeat going forward. Still clearing this here
        # as a second layer of defense against anything left over from before that fix:
        # without it, the first time order N was EVER rejected on this hub, its ID stays in
        # this set permanently; if that same ID were ever reused, its rejection would hit
        # SADD's is_new=False and silently skip the "rejected" hincrby (while the
        # unconditional pending decrement still fires) -- so get_statistics()'s
        # `pending = sent - accepted - rejected` recompute would come out wrong forever
        # after, for exactly that ID.
        pipe.delete(f"rejcounted:0144:session_stats:{user_id}:{hub_name}")
        pipe.delete(f"rejcounted:0147:session_stats:{user_id}:{hub_name}")
        # BUG FIX (2026-09, found via full-thread trace): not resetting counter_key on
        # session end (see end_session()'s comment) stops FUTURE order IDs from ever
        # repeating -- but it does nothing about backlog the hub is ALREADY holding,
        # queued from before that fix existed, addressed to whatever low IDs many past
        # sessions used repeatedly (confirmed real and substantial -- hub_backlog_drain
        # has logged multiple seconds at ~5000 msg/s). If a session's counter is still
        # low for any reason (this being an early session since the fix, or the counter
        # key having expired from genuine long inactivity), a coincidental collision
        # with that pre-existing backlog is still entirely possible, and no amount of
        # organic INCR growth fixes ALREADY-QUEUED responses -- only getting far enough
        # ahead of them does. Jumping the counter forward by a large, fixed margin at
        # the start of every session (rather than waiting for it to climb there
        # naturally, one order at a time) means should_process_response()'s existing
        # backlog gate (current_counter - 500) is immediately, deliberately set well
        # above any ID this hub could plausibly still be replaying, from the very first
        # order of the session -- not eventually, after enough real orders have been
        # sent to climb past that range on their own.
        COUNTER_SESSION_JUMP = 100_000
        pipe.incrby(f"counter:{user_id}:{hub_name}", COUNTER_SESSION_JUMP)
        pipe.expire(f"counter:{user_id}:{hub_name}", self.SESSION_TTL)
        await pipe.execute()

        logger.info(f"✅ Session created: {session_id}")
        return session_data

    async def adopt_session(self, user_id: int, hub_name: str) -> bool:
        """This backend took the hub session over (mmtp_manager.reattach_session): record it as the owner and keep
        everything else -- counters, status, stats -- exactly as the previous backend left them."""
        session_key = f"trading_session:{user_id}:{hub_name}"
        session_data = await self._get_session(session_key)
        if not session_data:
            return False
        session_data["owner"] = INSTANCE_ID
        session_data["adopted_at"] = datetime.utcnow().isoformat()
        await self.redis.set(session_key, json.dumps(session_data), ex=self.SESSION_TTL)
        if session_data.get("start_counter") is not None:
            self._start_counter_cache[f"{user_id}_{hub_name}"] = int(session_data["start_counter"])
        return True

    async def initialize_counter(self, user_id: int, hub_name: str, start_seq_nb: int):
        """
        Called when START_ACK is received from the hub.

        start_seq_nb is the MMTP sequence number from the hub — this is
        NOT what we use to filter responses. Our order IDs are application-
        level counters (1, 2, 3 ...) stored in Redis, completely separate
        from the hub's MMTP sequence numbers (which can be millions).

        Comparing order_id < start_seq_nb would ALWAYS be True (e.g. order 5
        < MMTP seq 4782311) and would silently discard every response forever.

        The correct backlog filter is: read the current Redis application
        counter RIGHT NOW. Any response for an order_id below that value
        belongs to a previous session — discard it. Any response at or above
        that value was sent in this session — process it.

        BUG FIX (item 5, 2026-08): using the counter's EXACT current value
        as the cutoff had a real race -- any order sent just before a
        disconnect is entirely legitimate, but if its response arrives
        AFTER the reconnect (very plausible: disconnect, reconnect, and
        the hub's response for an order sent seconds earlier lands milli-
        seconds later), its order_id is now BELOW the new session's exact
        cutoff and gets wrongly discarded as "backlog" here -- before it
        ever reaches update_order_response(), which does the ACTUALLY
        correct check (does this order genuinely exist in Redis?) and
        would have matched it correctly. This is likely the root cause of
        "sometimes I don't receive responses after connecting and
        disconnecting" -- it's not random, it's a real boundary race on
        every reconnect where anything was still in flight.

        Fix: subtract a grace margin from the cutoff, so orders sent up to
        BACKLOG_GRACE_MARGIN before a reconnect still pass this fast
        pre-filter and get a chance at the accurate Redis-existence check
        in update_order_response(). This gate exists purely as a cheap
        pre-filter to avoid a full Redis round-trip for CLEARLY ancient
        backlog during a replay flood (per the hub_backlog_drain logging
        elsewhere in this file) -- widening its margin costs a little of
        that optimization's precision, not correctness, since anything
        that slips through still has to pass the real check afterward.
        """
        BACKLOG_GRACE_MARGIN = 500  # orders -- generous margin for in-flight responses across a reconnect boundary

        session_key  = f"trading_session:{user_id}:{hub_name}"
        counter_key  = f"counter:{user_id}:{hub_name}"
        session_data = await self._get_session(session_key)
        if not session_data:
            logger.error(f"❌ Session not found during counter init: {session_key}")
            return False

        # Read the current application counter to set the backlog threshold.
        # Anything below this value (minus the grace margin) is treated as
        # backlog from well before this session.
        raw_counter = await self.redis.get(counter_key)
        current_app_counter = int(raw_counter) if raw_counter else 0
        start_counter = max(0, current_app_counter - BACKLOG_GRACE_MARGIN)

        session_data["start_counter"]   = start_counter
        session_data["current_counter"] = current_app_counter
        session_data["mmtp_start_seq"]  = start_seq_nb  # stored for diagnostics only
        # BUG-4 FIX: go active immediately — no 30-second backlog clearing delay
        session_data["status"]          = "active"

        pipe = self.redis.pipeline()
        # counter_key already has the correct value — just refresh its TTL
        pipe.expire(counter_key, self.SESSION_TTL)
        pipe.set(session_key, json.dumps(session_data), ex=self.SESSION_TTL)
        await pipe.execute()

        # PERF: cache the app-level start threshold so should_process_response
        # never needs a Redis round-trip per-response.
        cache_key = f"{user_id}_{hub_name}"
        self._start_counter_cache[cache_key] = start_counter

        logger.info(
            f"✅ Counter initialised: app_counter={current_app_counter} "
            f"start_counter={start_counter} (grace margin {BACKLOG_GRACE_MARGIN}) "
            f"mmtp_seq={start_seq_nb} hub={hub_name}"
        )

        if _websocket_manager:
            await _websocket_manager.send_to_user(user_id, {
                "type":       "session_ready",
                "hub_name":   hub_name,
                "session_id": session_data.get("session_id", ""),
                "counter":    current_app_counter,
                "message":    "Session is now ACTIVE! You can send orders."
            })

        # BUG-4 FIX: no backlog task needed — active immediately
        return True

    # =========================================================================
    # COUNTER METHODS
    # =========================================================================

    # BUG FIX (2026-09): order IDs are formatted as a fixed-width 16-digit
    # zero-padded ASCII string (f"{n:016d}") that gets embedded directly
    # into the outgoing MMTP message -- but counter:{user}:{hub} was a
    # plain, unbounded Redis INCR with no ceiling or reset logic anywhere.
    # Combined with create_session()'s own COUNTER_SESSION_JUMP (+100,000
    # per session, forever, on top of whatever the counter already was --
    # see create_session()'s comment for why), this value only ever grows.
    # In practice reaching the 16-digit ceiling (9,999,999,999,999,999)
    # this way would take roughly 10^11 sessions -- not a near-term risk
    # -- but "never" is not the same as "impossible", and if it were ever
    # reached, f"{n:016d}" does NOT truncate a value wider than 16 digits;
    # it would silently emit a 17+ character field into a wire format that
    # expects exactly 16, corrupting every message sent from that point
    # on. This ceiling + wraparound makes that structurally impossible
    # instead of merely improbable: once incrementing would exceed the
    # field's max representable value, the counter wraps back around
    # (skipping 0, which is reserved/never a valid order id) rather than
    # producing an oversized field. Wrapping can in principle hand out an
    # ID that collides with one still open from ~10^16 orders ago; at that
    # volume the counter has already outlived this deployment many times
    # over, so this is a correctness backstop, not a scenario expected to
    # actually occur.
    MAX_ORDER_COUNTER = 10 ** 16 - 1  # largest value that fits in 16 ASCII digits

    async def _wrap_counter_if_needed(self, counter_key: str, value: int) -> int:
        """If `value` overflowed the 16-digit field, reset the Redis key
        back to a small in-range value and return that instead. Logged
        loudly since this should, realistically, never fire."""
        if value <= self.MAX_ORDER_COUNTER:
            return value
        wrapped = value - self.MAX_ORDER_COUNTER  # small positive remainder, never 0
        await self.redis.set(counter_key, wrapped, ex=self.SESSION_TTL)
        logger.warning(
            f"⚠️ Order counter for {counter_key} reached the 16-digit ceiling "
            f"({value}) -- wrapped back around to {wrapped}. If you are seeing "
            f"this, this deployment has sent an extraordinary number of orders; "
            f"verify order IDs aren't colliding with anything still open."
        )
        return wrapped

    async def get_next_counter(self, user_id: int, hub_name: str) -> Optional[str]:
        """Single order: INCR + EXPIRE in one pipeline round-trip."""
        counter_key = f"counter:{user_id}:{hub_name}"
        pipe        = self.redis.pipeline()
        pipe.incr(counter_key)
        pipe.expire(counter_key, self.SESSION_TTL)
        results     = await pipe.execute()
        new_counter = results[0]
        new_counter = await self._wrap_counter_if_needed(counter_key, new_counter)
        return f"{new_counter:016d}"

    async def get_next_counters_batch(self, user_id: int, hub_name: str, count: int) -> List[str]:
        """
        Allocate `count` consecutive IDs with ONE Redis INCRBY.
        Returns list of zero-padded 16-char strings.
        """
        if count <= 0:
            return []
        counter_key = f"counter:{user_id}:{hub_name}"
        pipe        = self.redis.pipeline()
        pipe.incrby(counter_key, count)
        pipe.expire(counter_key, self.SESSION_TTL)
        results     = await pipe.execute()
        top         = results[0]
        # BUG FIX (2026-09): same 16-digit ceiling as get_next_counter()
        # above -- see MAX_ORDER_COUNTER's own comment. If this batch's
        # top value overflowed, wrap the KEY back into range for future
        # calls; the IDs handed out for THIS batch still count down from
        # `top` as already allocated (they were legitimately reserved by
        # the INCRBY above), so only the stored key is corrected, not the
        # values already returned to the caller for this one batch.
        if top > self.MAX_ORDER_COUNTER:
            await self._wrap_counter_if_needed(counter_key, top)
        start = top - count + 1
        return [f"{start + i:016d}" for i in range(count)]

    # =========================================================================
    # ORDER STORAGE
    # =========================================================================

    async def store_order(self, user_id: int, hub_name: str,
                          order_id: str, order_data: str, message_type: str):
        """Store a single order — all Redis ops in one pipeline."""
        orders_key       = f"orders:{user_id}:{hub_name}"
        order_detail_key = f"order_data:{user_id}:{hub_name}:{order_id}"
        stats_key        = f"session_stats:{user_id}:{hub_name}"
        timestamp        = datetime.utcnow().timestamp()

        # Slim record (tools-usage review #1): no raw order (it lives in order_store), no user/hub (they are in the key),
        # no raw_response_data (it was a second copy of responses[-1]); readers re-attach them (_hydrate).
        order_detail = {
            "order_id":          order_id,
            "message_type":      message_type,
            "status":            "pending",
            "sent_at":           datetime.utcnow().isoformat(),
            # FIX-1/FIX-3: tracks which response types have already been
            # counted in session_stats so we never double-increment on replay
            "counted_types":     [],
            "responses":         [],
        }

        pipe = self.redis.pipeline()
        pipe.zadd(orders_key, {order_id: timestamp})
        pipe.expire(orders_key, self.SESSION_TTL)
        pipe.set(order_detail_key, json.dumps(order_detail, separators=(",", ":")), ex=self.SESSION_TTL)
        pipe.hincrby(stats_key, "sent",    1)
        pipe.hincrby(stats_key, "pending", 1)
        pipe.expire(stats_key, self.SESSION_TTL)
        await pipe.execute()
        await order_store.put(self.redis, user_id, hub_name, [(order_id, order_data)], self.SESSION_TTL)

    async def store_orders_batch(self, user_id: int, hub_name: str, orders: List[Dict]):
        """
        Store N orders in ONE Redis pipeline round-trip.
        Each element: {"order_id", "order_data", "message_type"}

        FIX-THROUGHPUT: raw_order_data is stored separately via a background task
        that runs concurrently with the TCP send. The stats/ZSet pipeline (which
        MUST complete before the hub responds) is kept minimal so the awaited
        path is as fast as possible.

        Returns the asyncio.Task doing the raw_order_data patch, so a caller
        that's about to tell the frontend "this batch is done and its history
        is ready to read" (see bulk_send_service.py) can await it first --
        see the correctness note on _patch_raw_order_data below for why that
        matters.
        """
        if not orders:
            return None
        orders_key = f"orders:{user_id}:{hub_name}"
        stats_key  = f"session_stats:{user_id}:{hub_name}"
        n          = len(orders)
        now_iso    = datetime.utcnow().isoformat()
        timestamp  = datetime.utcnow().timestamp()

        # ── Pipeline 1 (AWAITED before TCP send): ZSet + slim detail + stats ──
        zadd_mapping = {o["order_id"]: timestamp + i * 1e-6 for i, o in enumerate(orders)}
        detail_prefix = f"order_data:{user_id}:{hub_name}:"

        def _detail_bytes(o):
            # Slim record: see store_order().  ~40% of the old size at send time, ~60% after two responses.
            return _fast_dumps({
                "order_id":          o["order_id"],
                "message_type":      o["message_type"],
                "status":            "pending",
                "sent_at":           now_iso,
                "counted_types":     [],    # FIX-1
                "responses":         [],
            })

        if self._RAW_PIPELINE_ENABLED:
            # PERF (2026-10): same MULTI/EXEC atomicity as before, but the
            # per-order SETEX commands are packed directly (see _resp_setex).
            ttl_b = b"%d" % self.SESSION_TTL
            zargs = [orders_key]
            for member, score in zadd_mapping.items():
                zargs.append(score)
                zargs.append(member)
            parts = [_resp_cmd("ZADD", *zargs), _resp_cmd("EXPIRE", orders_key, self.SESSION_TTL)]
            parts.extend(_resp_setex((detail_prefix + o["order_id"]).encode(), ttl_b, _detail_bytes(o))
                         for o in orders)
            parts.append(_resp_cmd("HINCRBY", stats_key, "sent", n))
            parts.append(_resp_cmd("HINCRBY", stats_key, "pending", n))
            parts.append(_resp_cmd("EXPIRE", stats_key, self.SESSION_TTL))
            await self._exec_raw_tx(b"".join(parts), len(parts))
        else:
            pipe = self.redis.pipeline()
            pipe.zadd(orders_key, zadd_mapping)
            pipe.expire(orders_key, self.SESSION_TTL)
            for o in orders:
                pipe.set(detail_prefix + o["order_id"], _detail_bytes(o), ex=self.SESSION_TTL)
            pipe.hincrby(stats_key, "sent",    n)
            pipe.hincrby(stats_key, "pending", n)
            pipe.expire(stats_key, self.SESSION_TTL)
            await pipe.execute()

        # Raw frames: compressed runs, written once, never updated (order_store). Awaited, so "send is done" implies
        # "history can be read back with its raw messages" exactly as before.
        await order_store.put(self.redis, user_id, hub_name, [(o["order_id"], o["order_data"]) for o in orders], self.SESSION_TTL)

        # ── Pipeline 2 (fire-and-forget from THIS call's point of view, but
        # its Task is returned so a caller that needs the data to actually be
        # there -- e.g. a "send is done, go refresh order history now" signal
        # -- can await it): patch raw_order_data into each record. Runs after
        # the awaited pipeline above so the TCP send is not blocked by it.
        # CORRECTNESS + PERF (2026-10): raw_order_data is now written in the
        # awaited pipeline above, in the SAME SETEX as the rest of the
        # record, so the old second "patch" pass is gone. That pass was a
        # read-modify-write (MGET, then SETEX of the whole record) running
        # concurrently with the TCP send: a hub response applied to an order
        # between the patch's MGET and its SETEX was silently overwritten
        # by the patch's stale copy, leaving the order 'pending' in Redis
        # although the counters had already moved. It also cost a second
        # full serialize + 2 more Redis round trips per chunk. Returns None
        # (callers treat a None "patch task" as "nothing to wait for").
        return None

    # =========================================================================
    # RESPONSE HANDLING
    # =========================================================================

    async def cancel_failed_orders(self, user_id: int, hub_name: str, order_ids: list):
        """BUG-8 FIX: Remove unsent (window-full) orders from Redis immediately
        so they don't ghost as permanent pending entries.
        Called by main.py after send_orders_batch() returns failures."""
        if not order_ids:
            return
        orders_key = f"orders:{user_id}:{hub_name}"
        stats_key  = f"session_stats:{user_id}:{hub_name}"
        n = len(order_ids)
        pipe = self.redis.pipeline()
        for oid in order_ids:
            pipe.zrem(orders_key, oid)
            pipe.delete(f"order_data:{user_id}:{hub_name}:{oid}")
        pipe.hincrby(stats_key, "sent",    -n)
        pipe.hincrby(stats_key, "pending", -n)
        await pipe.execute()
        logger.info(f"Cancelled {n} unsent (window-full) orders for {user_id}:{hub_name}")

    def _get_order_lock(self, user_id: int, hub_name: str, order_id: str) -> asyncio.Lock:
        """Return (creating if needed) the per-order asyncio.Lock."""
        key = f"{user_id}:{hub_name}:{order_id}"
        if key not in self._order_locks:
            self._order_locks[key] = asyncio.Lock()
        return self._order_locks[key]

    def _release_order_lock(self, user_id: int, hub_name: str, order_id: str):
        """Remove the lock entry once the order is fully settled (no more responses)."""
        key = f"{user_id}:{hub_name}:{order_id}"
        self._order_locks.pop(key, None)

    async def start_order_lock_sweep(self, interval_seconds: int = 60) -> None:
        """Periodic background sweep for _order_locks (item 4 performance
        fix) -- called once from main.py's startup event. Runs forever
        until the process exits; there's nothing to cancel it against
        since it should live for the app's whole lifetime, same as
        kafka_manager's periodic flush loop."""
        while True:
            await asyncio.sleep(interval_seconds)
            try:
                # Snapshot keys first -- iterating a dict while mutating it
                # raises RuntimeError. No `await` between the .locked()
                # check and the pop, so this is race-free (see the
                # _order_locks comment in __init__).
                stale = [k for k, lock in list(self._order_locks.items()) if not lock.locked()]
                for k in stale:
                    self._order_locks.pop(k, None)
                if stale:
                    logger.debug(f"order_lock sweep: removed {len(stale)} idle lock(s), {len(self._order_locks)} remaining")
            except Exception as e:
                logger.error(f"order_lock sweep failed: {e}")

    async def update_order_response(self, user_id: int, hub_name: str,
                                    order_id: str, response_type: str, response_data: str):
        """
        Update order with a response.

        FIX-1/FIX-2/FIX-3 — idempotent stat counting:
        Every increment to session_stats is guarded by `counted_types` in
        the order detail so replaying the same response (page refresh,
        late duplicate from hub) never inflates counters.

        Execution rules:
          0172           → accepted  (count once per order)
          0144 | 0147    → rejected  (hub sends both; count only the first)
          0182           → rejected  (standalone; count once)
          0105           → executed  (count once per order — FIX-1: was unchecked)
          0103           → skip stats (informational only; prevented double-count)
        """
        # Normalize to 16-char zero-padded form
        try:
            order_id = f"{int(order_id.strip()):016d}"
        except (ValueError, AttributeError):
            order_id = order_id.strip()

        # FIX-3: acquire per-order lock to prevent GET-modify-SET race condition.
        # Without this, when 0172 and 0105 arrive milliseconds apart, both tasks
        # GET the same old order data simultaneously and the last SET wins —
        # overwriting the first response (e.g. 0172 disappears after 0105 arrives).
        async with self._get_order_lock(user_id, hub_name, order_id):
            return await self._update_order_response_locked(
                user_id, hub_name, order_id, response_type, response_data
            )

    # Rejection-type responses. The hub sends 0144 + 0147 as a pair for an
    # ordinary reject, and 0182 on its own for some rejects -- ANY of them
    # means "rejected", but the rejected counter must move exactly once per
    # order no matter which combination arrives.
    _REJECT_TYPES = ("0144", "0147", "0182")

    @staticmethod
    def _apply_response(order_detail: dict, response_type: str, response_data: str,
                        delta: dict, now_iso: str) -> bool:
        """Apply ONE hub response to an in-memory order record.

        Single source of truth for the response rules, used by both the
        batched processor (process_responses_batch) and the legacy
        single-response path (_update_order_response_locked), so live
        counters and the stored record can never drift between paths.

        Mutates `order_detail`, accumulates stat increments into `delta`
        (field -> int) for the caller to write, and returns True when this
        delivery is a redelivery of an already-recorded terminal response
        (it is then neither stored nor counted nor broadcast).

        Rules:
          0172            -> accepted (once)
          0144/0147/0182  -> rejected (counter moves once per order even
                             though 0144+0147 normally arrive together;
                             each type is still stored once)
          0105            -> executed (every fill counted)
          0103            -> informational only
        'pending' is decremented exactly once, on the transition OUT of
        pending. (Previously any first response decremented it, even ones
        that left the status 'pending' -- e.g. a lone 0144 -- so a later
        response decremented it a second time.)
        """
        counted = order_detail.get("counted_types")
        if counted is None:
            counted = order_detail["counted_types"] = []
        if order_detail.get("responses") is None:
            order_detail["responses"] = []
        old_status = order_detail.get("status")
        duplicate = False

        if response_type == "0172":
            if "0172" in counted:
                duplicate = True
            else:
                order_detail["status"] = "accepted"
                counted.append("0172")
                delta["accepted"] = delta.get("accepted", 0) + 1
        elif response_type in TradingSessionManager._REJECT_TYPES:
            if response_type in counted:
                duplicate = True
            else:
                already_rejected = any(t in counted for t in TradingSessionManager._REJECT_TYPES)
                order_detail["status"] = "rejected"
                counted.append(response_type)
                if not already_rejected:
                    delta["rejected"] = delta.get("rejected", 0) + 1
        elif response_type == "0105":
            # Every 0105 is a fill and is counted (an order may fill many
            # times). Redelivery protection is the start_counter gate.
            order_detail["status"] = "executed"
            counted.append("0105")
            delta["executed"] = delta.get("executed", 0) + 1
        # 0103: informational -- no status or counter change.

        if old_status == "pending" and order_detail.get("status") != "pending":
            delta["pending"] = delta.get("pending", 0) - 1

        if not duplicate:
            order_detail["responses"].append({
                "type": response_type, "data": response_data, "received_at": now_iso})
            order_detail["response_type"] = response_type
            order_detail["responded_at"] = now_iso
        return duplicate

    @staticmethod
    def _loads_detail(raw):
        try:
            return orjson.loads(raw)
        except Exception:
            return json.loads(raw)

    # Set RAW_REDIS_PIPELINE=0 to force the plain redis-py pipeline everywhere.
    _RAW_PIPELINE_ENABLED = os.environ.get("RAW_REDIS_PIPELINE", "1") != "0"

    async def _exec_raw_tx(self, blob: bytes, n_commands: int) -> list:
        """Like _exec_raw but wrapped in MULTI/EXEC -- same atomicity as
        redis-py's default ``pipeline()`` (all N commands apply or none)."""
        replies = await self._exec_raw(_MULTI + blob + _EXEC, n_commands + 2)
        result = replies[-1]
        if result is None:  # EXEC aborted (WATCH) -- cannot happen here, but never swallow it
            raise RuntimeError("Redis transaction aborted")
        for r in result:
            if isinstance(r, Exception):
                raise r
        return result

    async def _exec_raw(self, blob: bytes, n_commands: int) -> list:
        """Send ``n_commands`` already-RESP-packed commands as ONE write on a
        pooled connection and read their ``n_commands`` replies.

        Same wire behaviour as ``pipeline(transaction=False).execute()``:
        one write, N replies, connection returned to the pool. An error REPLY
        (e.g. WRONGTYPE) leaves the connection in sync, so the remaining
        replies are still drained before the first error is raised. Any
        transport failure or cancellation disconnects the connection
        (its protocol state is unknown) and propagates, exactly like redis-py.
        """
        pool = self.redis.connection_pool
        conn = await pool.get_connection()
        first_err = None
        replies = []
        try:
            await conn.send_packed_command(blob)
            for _ in range(n_commands):
                try:
                    replies.append(await conn.read_response())
                except _RedisResponseError as e:
                    if first_err is None:
                        first_err = e
        except BaseException:
            await conn.disconnect(nowait=True)
            raise
        finally:
            await pool.release(conn)
        if first_err is not None:
            raise first_err
        return replies

    async def process_responses_batch(self, user_id: int, hub_name: str, items: list) -> list:
        """Process MANY hub responses for ONE session with two Redis round
        trips total (one MGET, one pipeline) instead of ~6 per response.

        items: [(order_id_raw, response_data, message_type), ...] in wire
        order. Returns [(order_id_16, response_data, message_type), ...]
        for the responses that should be broadcast (order exists, not a
        redelivery), in the same order.

        Correctness notes:
          - Several responses for the SAME order inside one batch (0172
            then 0105, 0144 then 0147) are applied sequentially against one
            in-memory record, so nothing is lost and order is preserved.
          - Exactly one worker per session calls this at a time (see
            MMTPManager._response_worker), so there is no concurrent
            read-modify-write of a session's order records (the per-order
            locks the old path needed are unnecessary here).
        """
        norm = []
        for oid, data, mt in items:
            raw = (oid or "").strip()
            try:
                nid = f"{int(raw):016d}"
            except (ValueError, AttributeError):
                continue  # non-numeric id = hub system message, not our order
            verdict = self.should_process_response_fast(user_id, hub_name, nid)
            if verdict is None:
                verdict = await self.should_process_response(user_id, hub_name, nid)
            if verdict:
                norm.append((nid, data, mt))
        if not norm:
            return []

        prefix = f"order_data:{user_id}:{hub_name}:"
        # Offload to the Go worker (tools/respd) for big batches: same rules, same Redis writes, but off
        # this event loop. Only a failure to connect falls back here (see respd_client.py).
        rc = respd_client.get_client()
        if rc is not None and len(norm) >= respd_client.MIN_BATCH and rc.available:
            try:
                idx = await rc.process(prefix, f"session_stats:{user_id}:{hub_name}", self.SESSION_TTL,
                                       datetime.utcnow().isoformat(), norm)
                return [norm[i] for i in idx]
            except respd_client.RespdUnavailable:
                pass
        uniq = list(dict.fromkeys(n[0] for n in norm))
        raws = await self.redis.mget([prefix + u for u in uniq])
        details = {}
        for u, raw in zip(uniq, raws):
            if raw:
                details[u] = self._loads_detail(raw)

        delta: dict = {}
        modified = set()
        out = []
        now_iso = datetime.utcnow().isoformat()
        for nid, data, mt in norm:
            d = details.get(nid)
            if d is None:
                continue  # hub backlog / cross-session noise
            if not self._apply_response(d, mt, data, delta, now_iso):
                modified.add(nid)
                out.append((nid, data, mt))

        if modified or delta:
            stats_key = f"session_stats:{user_id}:{hub_name}"
            if self._RAW_PIPELINE_ENABLED:
                ttl_b = b"%d" % self.SESSION_TTL
                parts = [_resp_setex((prefix + nid).encode(), ttl_b, _fast_dumps(details[nid]))
                         for nid in modified]
                stats_b = stats_key.encode()
                for field, value in delta.items():
                    if value:
                        parts.append(_resp_hincrby(stats_b, field.encode(), value))
                await self._exec_raw(b"".join(parts), len(parts))
            else:
                pipe = self.redis.pipeline(transaction=False)
                for nid in modified:
                    pipe.set(prefix + nid, _fast_dumps(details[nid]), ex=self.SESSION_TTL)
                for field, value in delta.items():
                    if value:
                        pipe.hincrby(stats_key, field, value)
                await pipe.execute()
        return out

    async def _update_order_response_locked(
        self, user_id: int, hub_name: str,
        order_id: str, response_type: str, response_data: str
    ):
        """Legacy single-response path (kept for callers outside the hot
        path). Same rules as the batched processor -- both call
        _apply_response()."""
        order_detail_key = f"order_data:{user_id}:{hub_name}:{order_id}"
        order_json = await self.redis.get(order_detail_key)
        if not order_json:
            return {"found": False, "duplicate": False}
        order_detail = self._loads_detail(order_json)
        delta: dict = {}
        duplicate = self._apply_response(
            order_detail, response_type, response_data, delta, datetime.utcnow().isoformat())
        pipe = self.redis.pipeline()
        stats_key = f"session_stats:{user_id}:{hub_name}"
        for field, value in delta.items():
            if value:
                pipe.hincrby(stats_key, field, value)
        pipe.set(order_detail_key, _fast_dumps(order_detail), ex=self.SESSION_TTL)
        await pipe.execute()
        return {"found": True, "duplicate": duplicate}

    # =========================================================================
    # QUERY METHODS
    # =========================================================================

    async def get_order_history(self, user_id: int, hub_name: str, limit: int = 100, offset: int = 0) -> List[Dict]:
        """item 2 (2026-08): added `offset` for a real "Load More" button --
        ZREVRANGE natively supports range-based paging, this was previously
        just never exposed. Default limit lowered from 1000 to 100 to
        match what the frontend now actually requests up front."""
        orders_key = f"orders:{user_id}:{hub_name}"
        order_ids  = await self.redis.zrevrange(orders_key, offset, offset + limit - 1)
        if not order_ids:
            return []
        pipe = self.redis.pipeline()
        for oid in order_ids:
            pipe.get(f"order_data:{user_id}:{hub_name}:{oid}")
        results = await pipe.execute()
        return await self.hydrate(user_id, hub_name, [self._loads_detail(r) for r in results if r])

    async def hydrate(self, user_id: int, hub_name: str, records: List[Dict]) -> List[Dict]:
        """Records are stored slim; readers get the full shape back: raw_order_data from order_store, user_id / hub_name from
        the key, raw_response_data from the last response (it used to be stored as a second copy)."""
        need = [r["order_id"] for r in records if "raw_order_data" not in r]
        raws = await order_store.get_many(self.redis, user_id, hub_name, need) if need else {}
        for r in records:
            r.setdefault("user_id", user_id)
            r.setdefault("hub_name", hub_name)
            if "raw_order_data" not in r:
                r["raw_order_data"] = raws.get(r["order_id"])
            resp = r.get("responses") or []
            r.setdefault("response_type", resp[-1]["type"] if resp else None)
            r.setdefault("raw_response_data", resp[-1]["data"] if resp else None)
            r.setdefault("responded_at", resp[-1].get("received_at") if resp else None)
        return records

    async def get_order_by_id(self, user_id: int, hub_name: str, order_id: str) -> Optional[Dict]:
        """item 2 (2026-08): exact order-ID search. This is a direct Redis
        GET on order_data:{user}:{hub}:{order_id} -- O(1), no scan over
        the history list at all, and works even for an order far outside
        whatever page of history is currently loaded in the browser."""
        raw = await self.redis.get(f"order_data:{user_id}:{hub_name}:{order_id}")
        if not raw:
            return None
        return (await self.hydrate(user_id, hub_name, [self._loads_detail(raw)]))[0]

    async def get_statistics(self, user_id: int, hub_name: str) -> Dict:
        stats_key = f"session_stats:{user_id}:{hub_name}"
        stats     = await self.redis.hgetall(stats_key)
        if not stats:
            return {"sent": 0, "accepted": 0, "rejected": 0, "executed": 0, "pending": 0}
        result = {k: int(stats.get(k, 0)) for k in ("sent", "accepted", "rejected", "executed", "pending")}
        # REVERTED (2026-09): a prior fix here made get_statistics() trust
        # the raw incremental "pending" Redis field directly (clamped into
        # [0, sent]), reasoning that it's decremented exactly once per
        # order on that order's first response (see the `if old_status ==
        # "pending"` guard in _update_order_response_locked) and so should
        # always be correct. In practice, on a real large send, that raw
        # counter was observed to drift very badly -- e.g. accepted +
        # rejected exactly equalling sent (every order genuinely resolved)
        # while the raw "pending" field still showed nearly the full sent
        # count, for the entire session, never correcting itself on
        # refresh or tab switch. The exact mechanism for that drift under
        # concurrent/high-volume updates hasn't been isolated yet, so
        # trusting that field directly is not safe right now -- doing so
        # made the displayed Pending number WRONG for nearly an entire
        # large send, which is a worse outcome than the original bug this
        # was meant to fix (a handful of orders staying stuck in Pending
        # when their first-ever response was a fill with no prior 0172).
        # Back to recomputing from the reliably-accurate accepted/rejected
        # counters (which this same real send's numbers confirm ARE
        # trustworthy: accepted + rejected summed exactly to sent) as the
        # safe default. This still undercounts the narrower original edge
        # case, but that's a smaller, occasional inaccuracy versus this
        # one being wrong for the whole send, every time.
        result["pending"] = max(0, result["sent"] - result["accepted"] - result["rejected"])
        return result

    # BUG FIX (2026-07): there was previously NO way to reset the actual
    # authoritative stats this class tracks (session_stats:{user}:{hub}).
    # /api/analytics/reset only zeroed bulk_order_service's separate,
    # UI-disconnected in-memory counters — this Redis hash, which
    # /api/orders/statistics and the frontend's syncStatsFromServer() both
    # read as ground truth, was never touched. That's part of why loading a
    # new file mid-session showed numbers that made no sense: the "old"
    # session's sent/accepted/rejected counts kept accumulating underneath
    # whatever the client displayed. This only clears the stat tally — it
    # does NOT touch the order-ID counter (counter:{user}:{hub}) or the
    # start_counter backlog marker, so in-flight order ID allocation and
    # backlog filtering remain safe and unaffected.
    async def reset_statistics(self, user_id: int, hub_name: str):
        stats_key = f"session_stats:{user_id}:{hub_name}"
        await self.redis.delete(stats_key)

    # =========================================================================
    # BATCH FILE STORAGE
    # =========================================================================

    # Batch files are stored CHUNKED: a small meta key (filename, total,
    # current_index) plus N chunk keys of BATCH_CHUNK lines each. The old
    # layout was one JSON blob -- a 1M-order file meant a ~600 MB Redis value
    # that was re-serialised on every progress update, blocking the event loop
    # (and with it every hub session in this process).
    BATCH_CHUNK = 5000

    # Chunks above ~2 KB are stored zlib-compressed (level 1, then base64 because the app's Redis client decodes replies as text). Order
    # files are extremely repetitive (a 362-byte admin prefix and fixed-width fields), so this keeps roughly 6-15x more lines in the same
    # Redis memory: a 5.5 GB / 10M-order file needs a few hundred MB instead of overflowing REDIS_MAXMEMORY. Readers accept both forms.
    _Z = "Z1:"

    @classmethod
    def _pack_chunk(cls, lines: List[str]) -> str:
        text = "\n".join(lines)
        if len(text) < 2048 and not text.startswith(cls._Z):
            return text
        return cls._Z + base64.b64encode(zlib.compress(text.encode("utf-8"), 1)).decode("ascii")

    @classmethod
    def _unpack_chunk(cls, raw) -> List[str]:
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8")
        if raw.startswith(cls._Z):
            raw = zlib.decompress(base64.b64decode(raw[len(cls._Z):])).decode("utf-8")
        return raw.split("\n")

    def _bk(self, user_id, hub_name, suffix=""):
        return f"batch_file:{user_id}:{hub_name}{suffix}"

    async def begin_batch_file(self, user_id: int, hub_name: str):
        await self.clear_batch_file(user_id, hub_name)

    async def append_batch_chunk(self, user_id: int, hub_name: str, n: int, lines: List[str], aux: Optional[bytes] = None):
        # compress off the event loop (zlib releases the GIL): a 5000-line chunk is ~3 MB
        packed = await asyncio.to_thread(self._pack_chunk, lines)
        await self.redis.set(self._bk(user_id, hub_name, f":c{n}"), packed, ex=self.SESSION_TTL)
        if aux is not None:                       # per-line type id (1 byte) + time of day (4 bytes), see msgindex.py
            from order_store import _binary
            await _binary(self.redis).set(self._bk(user_id, hub_name, f":t{n}"), aux, ex=self.SESSION_TTL)

    async def finish_batch_file(self, user_id: int, hub_name: str, filename: str,
                                total: int, chunks: int, current_index: int = 0, extra: Optional[dict] = None):
        meta = {"filename": filename, "total_orders": total, "chunks": chunks,
                "chunk_size": self.BATCH_CHUNK, "current_index": current_index,
                "created_at": datetime.utcnow().isoformat(), "layout": 2, "zlib": 1}
        if extra:
            meta.update(extra)
        await self.redis.set(self._bk(user_id, hub_name), json.dumps(meta), ex=self.SESSION_TTL)

    async def clear_batch_file(self, user_id: int, hub_name: str):
        meta = await self.get_batch_meta(user_id, hub_name, raw=True)
        keys = [self._bk(user_id, hub_name)]
        if meta and meta.get("layout") == 2:
            keys += [self._bk(user_id, hub_name, f":c{i}") for i in range(int(meta.get("chunks", 0)))]
            if meta.get("typed"):
                keys += [self._bk(user_id, hub_name, f":t{i}") for i in range(int(meta.get("chunks", 0)))]
            keys += [self._bk(user_id, hub_name, ":sel"), self._bk(user_id, hub_name, ":selt")]
        for i in range(0, len(keys), 500):
            await self.redis.delete(*keys[i:i + 500])

    async def store_batch_file(self, user_id: int, hub_name: str, filename: str,
                               orders: List[str], current_index: int = 0):
        await self.begin_batch_file(user_id, hub_name)
        cs = self.BATCH_CHUNK
        n = 0
        for i in range(0, len(orders), cs):
            await self.append_batch_chunk(user_id, hub_name, n, orders[i:i + cs])
            n += 1
            await asyncio.sleep(0)
        await self.finish_batch_file(user_id, hub_name, filename, len(orders), n, current_index)

    async def get_batch_meta(self, user_id: int, hub_name: str, raw: bool = False) -> Optional[Dict]:
        """The stored description of the file.  Unless raw=True, a message-type selection (select_batch_types) is applied:
        total_orders is then the number of SELECTED lines and raw_total the number of lines in the file, so every caller that
        counts, slices or sends "orders" sees only the lines the user chose, with no other change."""
        blob = await self.redis.get(self._bk(user_id, hub_name))
        if not blob:
            return None
        meta = json.loads(blob)
        if meta.get("layout") != 2:           # legacy single-blob layout
            meta["total_orders"] = meta.get("total_orders", len(meta.get("orders", [])))
        elif not raw and meta.get("sel"):
            meta["raw_total"] = meta["total_orders"]
            meta["total_orders"] = int(meta["sel"]["count"])
        return meta

    async def update_batch_index(self, user_id: int, hub_name: str, new_index: int):
        key = self._bk(user_id, hub_name)
        meta = await self.get_batch_meta(user_id, hub_name, raw=True)
        if not meta:
            return
        if meta.get("layout") == 2:
            meta["current_index"] = new_index          # tiny write
            await self.redis.set(key, json.dumps(meta), ex=self.SESSION_TTL)
        else:
            raw = await self.redis.get(key)
            d = json.loads(raw); d["current_index"] = new_index
            await self.redis.set(key, json.dumps(d), ex=self.SESSION_TTL)

    async def get_batch_slice(self, user_id: int, hub_name: str, start: int, count: int) -> List[str]:
        """Lines [start, start+count) of what the user sees: the whole file, or the selected message types only (read straight from
        the stored chunks; with a selection the line numbers come from a 4-byte-per-line index)."""
        meta = await self.get_batch_meta(user_id, hub_name)
        if not meta or count <= 0:
            return []
        if meta.get("layout") != 2:
            return (meta.get("orders") or [])[start:start + count]
        cs = int(meta["chunk_size"]); total = int(meta["total_orders"])
        end = min(start + count, total)
        if end <= start:
            return []
        if meta.get("sel"):
            import numpy as np
            from order_store import _binary
            blob = await _binary(self.redis).getrange(self._bk(user_id, hub_name, ":sel"), 4 * start, 4 * end - 1)
            nums = np.frombuffer(blob, dtype="<u4")
            if len(nums) != end - start:
                raise ValueError("The stored selection is incomplete; choose the message types again.")
            res: List[Optional[str]] = [None] * len(nums)
            chunk_ids = nums // cs
            for c in np.unique(chunk_ids):
                raw = await self.redis.get(self._bk(user_id, hub_name, f":c{int(c)}"))
                if raw is None:
                    raise ValueError(f"The stored file is incomplete (part {int(c) + 1} is missing); load it again.")
                lines = await asyncio.to_thread(self._unpack_chunk, raw)
                for j in np.flatnonzero(chunk_ids == c):
                    res[int(j)] = lines[int(nums[j]) - int(c) * cs]
                await asyncio.sleep(0)
            return [x for x in res if x is not None]
        out: List[str] = []
        for c in range(start // cs, (end - 1) // cs + 1):
            raw = await self.redis.get(self._bk(user_id, hub_name, f":c{c}"))
            if raw is None:
                break
            lines = await asyncio.to_thread(self._unpack_chunk, raw)
            base = c * cs
            out.extend(lines[max(start - base, 0):max(end - base, 0)])
            await asyncio.sleep(0)
        return out

    async def batch_types(self, user_id: int, hub_name: str) -> Optional[dict]:
        """What kinds of message the stored file holds (counted while it was stored) and which are currently selected."""
        import msgindex as X
        meta = await self.get_batch_meta(user_id, hub_name, raw=True)
        if not meta:
            return None
        if not meta.get("typed"):
            return {"typed": False, "filename": meta.get("filename"), "total": int(meta.get("total_orders", 0))}
        sel = meta.get("sel")
        rows = X.describe(meta.get("types") or [], int(meta.get("unknown", 0)))
        picked = set(sel["ids"]) if sel else None
        for r in rows:
            r["checked"] = (r["id"] in picked) if picked is not None else r["send"]
        return {"typed": True, "filename": meta.get("filename"), "total": int(meta["total_orders"]), "types": rows,
                "selected": int(sel["count"]) if sel else None, "applied": bool(sel), "times": meta.get("times"),
                "layout": meta.get("vlayout")}

    async def select_batch_types(self, user_id: int, hub_name: str, ids: Optional[List[int]], progress=None) -> dict:
        """Keep only the lines whose message type id is in `ids` (None = back to the whole file).  Builds two arrays from the
        per-chunk type/time arrays written at upload -- the selected line numbers (uint32) and each one's time in ms since the first
        selected line (uint32) -- with numpy, without reading the file's lines at all."""
        import numpy as np
        import msgindex as X
        from order_store import _binary
        meta = await self.get_batch_meta(user_id, hub_name, raw=True)
        if not meta or meta.get("layout") != 2:
            raise ValueError("No stored file")
        key = self._bk(user_id, hub_name)
        binr = _binary(self.redis)
        if ids is None:
            meta.pop("sel", None)
            await self.redis.set(key, json.dumps(meta), ex=self.SESSION_TTL)
            await binr.delete(self._bk(user_id, hub_name, ":sel"), self._bk(user_id, hub_name, ":selt"))
            return {"selected": int(meta["total_orders"]), "applied": False}
        if not meta.get("typed"):
            raise ValueError("This file was stored before message types were counted: load it again.")
        want = np.zeros(256, bool)
        for i in ids:
            if 0 <= int(i) < 256:
                want[int(i)] = True
        cs, nch = int(meta["chunk_size"]), int(meta["chunks"])
        sel_parts: List[bytes] = []
        time_parts: List[bytes] = []
        carry, last, first_t, nsel = (-1, 0), -1, None, 0
        any_time = False
        for c in range(nch):
            blob = await binr.get(self._bk(user_id, hub_name, f":t{c}"))
            if blob is None:
                raise ValueError(f"The stored file is incomplete (part {c + 1} of {nch} is missing); load it again.")
            ids_a, t = await asyncio.to_thread(self._unpack_aux, blob)
            tt, carry = X.day_unwrap(t, carry)
            if len(t) and (tt >= 0).any():
                any_time = True
            filled, last = X.fill_forward(tt, last)
            m = want[ids_a]
            loc = np.flatnonzero(m)
            if len(loc):
                sel_parts.append((loc + c * cs).astype("<u4").tobytes())
                ft = filled[loc]
                if first_t is None:
                    valid = ft[ft >= 0]
                    first_t = int(valid[0]) if len(valid) else None
                time_parts.append((np.zeros(len(ft), "<u4") if first_t is None else np.clip(ft - first_t, 0, 0xFFFFFFFE).astype("<u4")).tobytes())
                nsel += len(loc)
            if progress is not None and c % 50 == 0:
                progress(c + 1, nch)
            if c % 200 == 0:
                await asyncio.sleep(0)
        sel = b"".join(sel_parts)
        rel = np.frombuffer(b"".join(time_parts), dtype="<u4") if time_parts else np.zeros(0, "<u4")
        rel = np.maximum.accumulate(rel) if len(rel) else rel
        ttl = self.SESSION_TTL
        await binr.delete(self._bk(user_id, hub_name, ":sel"), self._bk(user_id, hub_name, ":selt"))
        for k, data in ((":sel", sel), (":selt", rel.tobytes())):
            for i in range(0, max(len(data), 1), 64 << 20):             # < 512 MB per value, in pieces
                if i == 0:
                    await binr.set(self._bk(user_id, hub_name, k), data[:64 << 20], ex=ttl)
                else:
                    await binr.append(self._bk(user_id, hub_name, k), data[i:i + (64 << 20)])
        span = int(rel[-1]) if len(rel) else 0
        meta["sel"] = {"ids": [int(i) for i in ids], "count": nsel, "timed": bool(any_time), "span_ms": span}
        meta["current_index"] = 0
        await self.redis.set(key, json.dumps(meta), ex=ttl)
        return {"selected": nsel, "applied": True, "timed": bool(any_time), "span_ms": span}

    async def rebind_batch(self, user_id: int, src: str, dst: str) -> bool:
        """Move a stored file from one name to another (a file loaded before any hub was connected waits under a staging name; when a
        hub is connected it moves to that hub). Whatever dst held is replaced. False when src holds no file."""
        if src == dst:
            return bool(await self.get_batch_meta(user_id, src, raw=True))
        meta = await self.get_batch_meta(user_id, src, raw=True)
        if not meta or meta.get("layout") != 2:
            return False
        await self.clear_batch_file(user_id, dst)
        from order_store import _binary
        binr = _binary(self.redis)
        names = [""] + [f":c{i}" for i in range(int(meta.get("chunks", 0)))]
        if meta.get("typed"):
            names += [f":t{i}" for i in range(int(meta.get("chunks", 0)))]
        if meta.get("sel"):
            names += [":sel", ":selt"]
        for n in names:
            try:
                await binr.rename(self._bk(user_id, src, n), self._bk(user_id, dst, n))
            except Exception:
                if n == "" or n.startswith(":c"):
                    raise
        return True

    async def iter_timed(self, user_id: int, hub_name: str, start: int = 0):
        """Async generator over the file as the user sees it (whole, or the selected types), in order, yielding
        (lines, ms) blocks: `ms` is each line's time in ms from the first line that has a time. Yields nothing when the file has
        no times. Reads only what it yields (a chunk or 2000 selected lines at a time), so a file of any size streams."""
        import numpy as np
        import msgindex as X
        from order_store import _binary
        meta = await self.get_batch_meta(user_id, hub_name, raw=True)
        if not meta or meta.get("layout") != 2 or not meta.get("typed"):
            return
        binr = _binary(self.redis)
        sel = meta.get("sel")
        if sel:
            if not sel.get("timed"):
                return
            total, blk, i = int(sel["count"]), 2000, max(0, start)
            while i < total:
                n = min(blk, total - i)
                lines = await self.get_batch_slice(user_id, hub_name, i, n)
                raw = await binr.getrange(self._bk(user_id, hub_name, ":selt"), 4 * i, 4 * (i + n) - 1)
                yield lines, np.frombuffer(raw, "<u4").astype(np.int64)
                i += n
            return
        if not meta.get("times"):
            return
        cs, nch = int(meta["chunk_size"]), int(meta["chunks"])
        carry, last, first, run = (-1, 0), -1, None, 0
        for c in range(nch):
            blob = await binr.get(self._bk(user_id, hub_name, f":t{c}"))
            raw = await self.redis.get(self._bk(user_id, hub_name, f":c{c}"))
            if blob is None or raw is None:
                raise ValueError(f"The stored file is incomplete (part {c + 1} of {nch} is missing); load it again.")
            _ids, t = await asyncio.to_thread(self._unpack_aux, blob)
            tt, carry = X.day_unwrap(t, carry)
            filled, last = X.fill_forward(tt, last)
            if first is None:
                v = filled[filled >= 0]
                first = int(v[0]) if len(v) else None
            rel = np.zeros(len(filled), np.int64) if first is None else np.maximum(filled - first, 0)
            rel = np.maximum.accumulate(np.maximum(rel, run))
            run = int(rel[-1]) if len(rel) else run
            lines = await asyncio.to_thread(self._unpack_chunk, raw)
            lo = max(start - c * cs, 0)
            if lo < len(lines):
                yield lines[lo:], rel[lo:]

    @staticmethod
    def _unpack_aux(blob: bytes):
        import numpy as np
        raw = zlib.decompress(blob)
        n = len(raw) // 5
        return np.frombuffer(raw, np.uint8, n), np.frombuffer(raw, "<u4", n, n)

    @staticmethod
    def pack_aux(ids, ts) -> bytes:
        return zlib.compress(ids.tobytes() + ts.astype("<u4").tobytes(), 1)

    # Order date/time re-stamping done where the file lives (same rules as the browser's restamp.ts), so a file too big for the browser
    # can still be re-stamped. Offsets are relative to the raw line including the 362-byte admin prefix.
    @staticmethod
    def restamp_lines(lines: List[str], date_str: str, datetime_str: str, preserve: bool = False, state: Optional[dict] = None):
        """Stamp every 0001/0002 line with the given date/time. With `preserve` each order keeps its distance in time from the file's first
        order: order k gets (given time + k's own time minus the first order's time), so the pace of the day survives while the day moves.
        `state` carries the first order's time between calls. Also returns (line index, time of day in ms) for every stamped line."""
        from datetime import datetime, timedelta
        P, DOFF, DLEN = 362, 382, 8
        TOFF, TLEN = 538, 14
        COFF, CLEN, CMIN = 622, 14, 673
        d = date_str.ljust(DLEN)[:DLEN]
        t = datetime_str.ljust(TLEN)[:TLEN]
        st = state if state is not None else {}
        base = datetime.strptime(datetime_str[:14], "%Y%m%d%H%M%S") if preserve else None
        patched = skipped = 0
        out: List[str] = []
        tms: List[tuple] = []
        for i, original in enumerate(lines):
            raw = original.replace("\r", "")
            if len(raw) < TOFF + TLEN or raw[P + 16:P + 20] not in ("0001", "0002"):
                skipped += 1
                out.append(original)
                continue
            if preserve:
                try:
                    cur = datetime.strptime(raw[TOFF:TOFF + 14], "%Y%m%d%H%M%S")
                    if st.get("t0") is None:
                        st["t0"] = cur
                    st["delta"] = cur - st["t0"]
                except ValueError:
                    st.setdefault("delta", timedelta(0))       # no readable time: it stays with the order before it
                nd = base + st.get("delta", timedelta(0))
                d, t = nd.strftime("%Y%m%d").ljust(DLEN), nd.strftime("%Y%m%d%H%M%S").ljust(TLEN)
            line = raw[:DOFF] + d + raw[DOFF + DLEN:]
            line = line[:TOFF] + t + line[TOFF + TLEN:]
            if len(line) >= CMIN and len(line) >= COFF + CLEN:
                line = line[:COFF] + t + line[COFF + CLEN:]
            patched += 1
            out.append(line)
            tms.append((i, (int(t[8:10]) * 3600 + int(t[10:12]) * 60 + int(t[12:14])) * 1000))
        return out, patched, skipped, tms

    async def restamp_batch(self, user_id: int, hub_name: str, date_str: str, datetime_str: str, progress=None, preserve: bool = False):
        from order_store import _binary
        meta = await self.get_batch_meta(user_id, hub_name, raw=True)
        if not meta or meta.get("layout") != 2:
            raise ValueError("No stored order file to re-stamp.")
        binr = _binary(self.redis)
        chunks = int(meta.get("chunks", 0))
        stamped = bool((meta.get("vlayout") or {}).get("stamp"))      # times come from the lines' own stamps: not the order fields
        patched = skipped = 0
        state: dict = {}
        first_ms = last_ms = None
        for c in range(chunks):
            key = self._bk(user_id, hub_name, f":c{c}")
            raw = await self.redis.get(key)
            if raw is None:
                raise ValueError(f"The stored file is incomplete (part {c + 1} of {chunks} is missing); load it again.")
            def work(raw=raw):
                lines = self._unpack_chunk(raw)
                new, p, sk, tms = self.restamp_lines(lines, date_str, datetime_str, preserve, state)
                return self._pack_chunk(new), p, sk, tms
            packed, p, sk, tms = await asyncio.to_thread(work)
            await self.redis.set(key, packed, ex=self.SESSION_TTL)
            patched += p; skipped += sk
            if tms and meta.get("typed") and not stamped:               # keep the time index in step with the new stamps
                tk = self._bk(user_id, hub_name, f":t{c}")
                blob = await binr.get(tk)
                if blob is not None:
                    ids_a, ts = await asyncio.to_thread(self._unpack_aux, blob)
                    ts = ts.copy()
                    for i, ms in tms:
                        ts[i] = ms
                    await binr.set(tk, self.pack_aux(ids_a, ts), ex=self.SESSION_TTL)
                if first_ms is None:
                    first_ms = tms[0][1]
                last_ms = tms[-1][1]
            if progress is not None:
                progress(c + 1, chunks)
        if meta.get("typed") and not stamped and first_ms is not None:
            meta["times"] = {"first_ms": int(first_ms), "last_ms": int(last_ms), "source": "message times"}
            await self.redis.set(self._bk(user_id, hub_name), json.dumps(meta), ex=self.SESSION_TTL)
            if meta.get("sel"):
                await self.select_batch_types(user_id, hub_name, meta["sel"]["ids"])      # its times were taken from the old stamps
        return {"patched": patched, "skipped": skipped, "total": int(meta.get("total_orders", 0))}

    async def get_batch_file(self, user_id: int, hub_name: str, include_orders: bool = True,
                             max_orders: Optional[int] = None) -> Optional[Dict]:
        meta = await self.get_batch_meta(user_id, hub_name)
        if not meta:
            return None
        if meta.get("layout") != 2:
            return meta
        total = int(meta["total_orders"])
        if include_orders:
            lim = total if max_orders is None else min(total, max_orders)
            meta["orders"] = await self.get_batch_slice(user_id, hub_name, 0, lim)
        else:
            meta["orders"] = []
        return meta

    # =========================================================================
    # HELPERS
    # =========================================================================

    def should_process_response_fast(self, user_id: int, hub_name: str, order_id: str) -> Optional[bool]:
        """
        PERF (2026-09, real hub-backlog investigation): synchronous cache-
        only fast path for EXACTLY should_process_response()'s own cache-hit
        logic below -- same comparison, same cache, not a new decision.
        Added so main.py's on_response callback (itself synchronous, called
        directly from the MMTP read loop for every incoming frame) can
        decide NOT to create an asyncio Task at all for a response this
        cheap check already proves is backlog, instead of creating the
        Task and having it discover the same fact after first waiting on
        the response semaphore.

        Why this matters: a hub that replays backlog on every reconnect
        (confirmed real in this deployment -- see main.py's
        _log_connect_burst and this file's own hub_backlog_drain history)
        means every one of potentially tens of thousands of backlog
        frames was PREVIOUSLY still paying for a full Task object plus a
        turn waiting on the SAME semaphore genuinely new, useful responses
        need -- competing with them for the same limited concurrency
        rather than being freed before ever touching it. That's a
        plausible real driver of "receive rate stays near zero for
        minutes after connecting, then suddenly climbs": once the backlog
        eventually drains, the semaphore stops being crowded out.

        Returns True (process) / False (discard) when the cache already
        has an answer; None when it doesn't (session not yet initialized,
        or backend restarted) -- callers MUST treat None as "create the
        Task and let should_process_response()'s existing Redis-backed
        fallback decide", never as a discard. This never touches Redis and
        never changes what gets decided, only how early a NO can be given.
        """
        cache_key = f"{user_id}_{hub_name}"
        start_counter = self._start_counter_cache.get(cache_key)
        if start_counter is None:
            return None
        try:
            order_counter = int(order_id.strip())
        except Exception:
            return None  # let the real path's existing error handling take it
        return order_counter >= start_counter

    async def should_process_response(self, user_id: int, hub_name: str, order_id: str) -> bool:
        """
        Gate: should this response be delivered to the user?

        start_counter holds the APPLICATION-LEVEL order counter value at the
        moment this session was created (NOT the MMTP sequence number from
        START_ACK — those are completely different number spaces and comparing
        order_id < mmtp_seq would always be True, dropping every response).

        Any response whose order_id is BELOW start_counter belongs to a
        previous session and is backlog — discard it.
        Any response at or above start_counter was sent in THIS session — process it.

        PERF: checks the in-process cache first — avoids a Redis round-trip
        on every single response (which would be the dominant throughput
        bottleneck at high message rates).
        """
        cache_key = f"{user_id}_{hub_name}"
        start_counter = self._start_counter_cache.get(cache_key)

        if start_counter is None:
            # Cache miss — backend restart, or START_ACK not yet received.
            # Fall back to Redis once, then backfill the cache.
            session_key  = f"trading_session:{user_id}:{hub_name}"
            session_data = await self._get_session(session_key)
            if not session_data:
                return False
            redis_start_counter = session_data.get("start_counter")
            if redis_start_counter is None:
                # START_ACK not received yet — allow all responses through.
                # (Nothing to filter against before the session is established.)
                return True
            self._start_counter_cache[cache_key] = redis_start_counter
            start_counter = redis_start_counter

        try:
            order_counter = int(order_id.strip())
        except Exception:
            logger.error(f"Invalid order_id in should_process_response: {order_id!r}")
            return False

        if order_counter < start_counter:
            logger.debug(
                f"🗑️ Backlog response discarded: order_id={order_counter} "
                f"< session_start={start_counter}"
            )
            return False
        return True

    async def end_session(self, user_id: int, hub_name: str, reason: str = "user_action", defer_purge: bool = False):
        session_key  = f"trading_session:{user_id}:{hub_name}"
        session_data = await self._get_session(session_key)
        if not session_data:
            return {"error": "Session not found"}

        session_id  = session_data["session_id"]
        final_stats = await self.get_statistics(user_id, hub_name)

        # BUG-3 FIX: Mark session as ended BEFORE deleting, so any concurrent
        # restore call sees "ended" and returns no_session immediately
        session_data["status"] = "ended"
        await self.redis.set(session_key, json.dumps(session_data), ex=30)  # keep 30s then expire

        # Always clear the batch file (+ its chunk keys) HERE, before the metadata key is deleted below
        # (clear_batch_file reads that metadata to learn the chunk count) and before a reconnect could
        # start a new batch under the same key. One read + a few deletes: cheap even in deferred mode.
        try:
            await self.clear_batch_file(user_id, hub_name)
        except Exception:
            logger.debug("suppressed error in %s", __name__, exc_info=True)
        keys_to_delete = [
            f"orders:{user_id}:{hub_name}",
            f"session_stats:{user_id}:{hub_name}",
            f"batch_file:{user_id}:{hub_name}",
            # BUG FIX (2026-09, found via full-thread trace): THIS is the actual
            # root cause behind the whole "mystery accepted/rejected response for
            # an order I know can't be right" saga across this entire thread --
            # not just the earlier "order_data key reused" symptom (which my
            # create_session()-sweep fix DID correctly close), but a second,
            # deeper case that fix can't touch: a stale hub response arriving
            # AFTER the current session's same-numbered order has already been
            # legitimately sent and stored. At that point there's no "leftover
            # Redis record" to sweep -- the current order's record is completely
            # real and correct -- so the only way to tell a genuine response
            # for THIS order 1 apart from an old, delayed hub-backlog response
            # that merely happens to also say "order 1" is should_process_
            # response()'s counter-based backlog gate (see initialize_counter()'s
            # own extensive comment on exactly this). That gate compares the
            # incoming order_id against (current app counter - grace margin) --
            # but deleting counter_key here on every session end means EVERY
            # new session's counter reads back as 0, so start_counter is always
            # 0 too, and literally no order_id can ever be recognized as
            # backlog, no matter how old. Combined with the id-recycling this
            # caused (every session's first order is always "1"), a hub that
            # keeps a backlog scoped to your login/subscription rather than to
            # our own session lifecycle (confirmed real behavior -- see the
            # hub_backlog_drain log line elsewhere in this file) can and does
            # deliver a genuinely old response addressed to "order 1" minutes
            # into a brand new session, and our own code has no way left to
            # recognize it as stale. NOT deleting this key lets the counter
            # keep incrementing across sessions instead of restarting at 1 --
            # so a new session's orders get IDs the hub has never seen before
            # in this app's lifetime, and any backlog for genuinely old IDs
            # falls below the (now meaningful, non-zero) start_counter
            # threshold and gets correctly discarded before ever reaching an
            # order that exists. The key still carries its own TTL (see
            # initialize_counter/get_next_counter) and self-expires after a
            # genuinely long idle period -- this only stops the EXPLICIT,
            # immediate reset that was defeating the backlog gate on every
            # single reconnect/refresh cycle, which is a far shorter window
            # than genuine inactivity.
            f"rejcounted:0144:session_stats:{user_id}:{hub_name}",
            f"rejcounted:0147:session_stats:{user_id}:{hub_name}",
            session_key   # delete session key after marking as ended
        ]
        # PERF FIX (2026-09, found via Redis SLOWLOG under a real 25k-order
        # test): this used to be ONE `ZRANGE ... 0 -1` (reads every order id
        # for the session in a single call) followed by ONE `DEL` with every
        # resulting key as an argument. Redis is single-threaded -- it can't
        # do anything else, for ANY client, while executing one command, no
        # matter how many arguments that command has. At 25k orders, SLOWLOG
        # showed the ZRANGE alone costing ~70-80ms and the DEL ~350-500ms:
        # a single call could freeze the ENTIRE Redis server, for BOTH
        # users' every other in-flight request (their own per-response GETs/
        # SETEXs/HINCRBYs), for roughly half a second at a stretch. That's
        # the actual mechanism behind receive-rate suddenly cratering to
        # near-zero for BOTH users right around when a session ends/resets --
        # not the response-handling concurrency setting, which is what we
        # spent a few rounds tuning before this was found.
        # Fix: page both the read and the delete into chunks. Chunking the
        # ZRANGE means Redis returns a bounded amount of data per call
        # (still correct -- pages are read in order, nothing is skipped).
        # Chunking the DEL, and yielding the event loop between chunks,
        # means Redis gets to interleave OTHER clients' small pending
        # commands between our batches instead of being monopolized by one
        # multi-thousand-argument call -- the total work done is the same,
        # but no other client is frozen out for the length of the whole
        # operation, only for each much-smaller chunk.
        # SPEED (2026-10): with defer_purge the user-facing call returns as soon as the small keys are gone. The two big
        # structures (the order-id zset and the raw-run index) are first RENAMEd (O(1), atomic) to private "purge:" keys, so a
        # reconnect to the same hub immediately gets fresh, empty keys and can never be hit by the cleanup; the paged UNLINK of
        # the thousands of order_data keys then runs as a background task.
        orders_key = f"orders:{user_id}:{hub_name}"
        idx_key = order_store._idx(user_id, hub_name)
        if defer_purge:
            token = uuid.uuid4().hex[:10]
            moved = []
            for src, tag in ((orders_key, "o"), (idx_key, "i")):
                dst = f"purge:{tag}:{token}:{user_id}:{hub_name}"
                try:
                    await self.redis.rename(src, dst)
                    moved.append(dst)
                except Exception:          # key did not exist -> nothing to purge
                    moved.append(None)
            keys_to_delete = [k for k in keys_to_delete if k != orders_key]
            task = asyncio.create_task(self._purge_session_data(user_id, hub_name, moved[0], moved[1], clear_batch=False))
            self._purge_tasks.add(task)
            task.add_done_callback(self._purge_tasks.discard)
        else:
            await self._purge_session_data(user_id, hub_name, orders_key, idx_key, clear_batch=False)

        if keys_to_delete:
            await self.redis.delete(*keys_to_delete)

        # FIX-3: clean up any per-order locks for this session to free memory
        prefix = f"{user_id}:{hub_name}:"
        stale_keys = [k for k in list(self._order_locks.keys()) if k.startswith(prefix)]
        for k in stale_keys:
            self._order_locks.pop(k, None)

        # PERF: invalidate the start_counter cache too — a future session
        # for this same user/hub must re-learn its own start_counter from
        # Redis (via initialize_counter), not inherit this one's stale value.
        self._start_counter_cache.pop(f"{user_id}_{hub_name}", None)

        logger.info(f"✅ Session ended: {hub_name}, reason={reason}, stats={final_stats}")
        return {"status": "ended", "session_id": session_id, "reason": reason, "final_stats": final_stats}

    async def _purge_session_data(self, user_id: int, hub_name: str, orders_key, idx_key, clear_batch: bool = True):
        """Paged UNLINK of one ended session's order data (see end_session). Never raises."""
        try:
            if clear_batch:
                try:
                    await self.clear_batch_file(user_id, hub_name)
                except Exception:
                    logger.debug("suppressed error in %s", __name__, exc_info=True)
            page_size = 1000
            offset = 0
            while orders_key:
                page = await self.redis.zrange(orders_key, offset, offset + page_size - 1)
                if not page:
                    break
                await self.redis.unlink(*[f"order_data:{user_id}:{hub_name}:{(o.decode() if isinstance(o, bytes) else o)}" for o in page])
                offset += page_size
                if len(page) < page_size:
                    break
                await asyncio.sleep(0)
            if orders_key:
                await self.redis.unlink(orders_key)
            if idx_key:
                members = await self.redis.zrange(idx_key, 0, -1)
                keys = []
                for m in members:
                    m = m.decode() if isinstance(m, bytes) else m
                    keys.append(order_store._key(user_id, hub_name, int(m.split(":")[0])))
                for i in range(0, len(keys), 1000):
                    await self.redis.unlink(*keys[i:i + 1000])
                    await asyncio.sleep(0)
                await self.redis.unlink(idx_key)
        except Exception:
            logger.warning("session purge failed for %s/%s", user_id, hub_name, exc_info=True)

    async def get_session_info(self, user_id: int, hub_name: str) -> Optional[Dict]:
        return await self._get_session(f"trading_session:{user_id}:{hub_name}")

    async def list_sessions(self, user_id: int) -> List[Dict]:
        sessions = []
        # PERF (2026-10): same fix as the order sweep -- a big COUNT turns tens
        # of thousands of round trips into a handful (this runs on login).
        keys = [k async for k in self.redis.scan_iter(
            match=f"trading_session:{user_id}:*", count=_SCAN_COUNT)]
        if keys:
            for raw in await self.redis.mget(keys):
                if raw:
                    sessions.append(self._loads_detail(raw))
        return sessions

    async def update_stats(self, user_id: int, hub_name: str, response_type: str):
        pass  # handled inside update_order_response

    async def increment_sent(self, user_id: int, hub_name: str):
        pass  # handled inside store_order

    async def _get_session(self, key: str) -> Optional[Dict]:
        data = await self.redis.get(key)
        return json.loads(data) if data else None

    async def _finish_backlog_clearing(self, user_id: int, hub_name: str):
        # BUG-4 FIX: No longer needed — session goes active immediately in
        # initialize_counter(). Kept as no-op to avoid crashing any stray
        # create_task() calls that may exist elsewhere.
        pass


# Global instance (populated at startup in main.py)
session_manager: Optional[TradingSessionManager] = None
