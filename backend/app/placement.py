"""
Load-aware, health-aware placement of users onto backend processes ("slots").

WHY (2026-10 architecture review)
---------------------------------
Each user's live state (WebSocket, remote sessions) lives inside ONE backend process,
so every request of that user must reach that same process. nginx used to pick it with
`hash $user consistent`, which is blind to load: with 4 heavy users on 4 backends
there is only a 4!/4^4 = 9.4% chance they land on 4 different processes; the rest
of the time two of them share one event loop while another core idles.

HOW
---
* Every backend publishes a heartbeat to Redis every few seconds:
  `placement:hb:<slot>` = {sessions, uids, ws, lag_ms} with a short TTL.
  A backend that crashes simply stops refreshing it and drops out of the pool
  (self-healing: no counters to drift, nothing to clean up).
* At login, `pick_slot()` chooses the slot and the token carries it:
  `<slot>.<user_id>.<random>`; nginx maps the slot straight to an upstream
  (`slot_1`..`slot_N`), so there is NO per-request Redis lookup and no nginx reload.
* Invariant kept: every token of one user goes to the same slot while that user is
  "placed" (a live long-lived session such as a remote terminal, or a sticky assignment), so a second browser still
  reaches the process that owns that session.
* Selection: (1) the slot that already owns a live session of this user,
  (2) the user's sticky slot if it is still alive, (3) otherwise the live,
  non-draining slot with the lowest load (live sessions + recent reservations,
  ties broken by event-loop lag, then randomly).
* Draining: `SADD placement:drain <slot>` stops NEW placements on a slot while its
  existing users keep working, so one backend can be restarted at a time.
* Fail-open: if placement is disabled or no heartbeat is visible, `pick_slot()`
  returns None and the caller issues a legacy `<user_id>.<random>` token, which
  nginx still routes with the old consistent hash.

Config: BACKEND_SLOT (this process's slot number), PLACEMENT_MODE=slot|hash (default slot
when BACKEND_SLOT is set).
"""
import asyncio
import json
import logging
import os
import time
from typing import Callable, Dict, Optional

logger = logging.getLogger(__name__)

HEARTBEAT_EVERY_S = 5
HEARTBEAT_TTL_S = 15          # 3 missed beats = slot considered down
RESERVATION_TTL_S = 30        # a fresh assignment counts as load until the session shows up
USER_STICKY_TTL_S = 86400     # same as the session token lifetime


def my_slot() -> Optional[int]:
    """This process's slot, from BACKEND_SLOT. None disables placement."""
    if os.getenv("PLACEMENT_MODE", "slot") == "hash":
        return None
    raw = os.getenv("BACKEND_SLOT", "").strip()
    return int(raw) if raw.isdigit() and int(raw) > 0 else None


def hb_key(slot: int) -> str:
    return f"placement:hb:{slot}"


def pending_key(slot: int) -> str:
    return f"placement:pending:{slot}"


def user_key(user_id: int) -> str:
    return f"placement:user:{int(user_id)}"


DRAIN_KEY = "placement:drain"


def _all_slots() -> list:
    raw = os.getenv("PLACEMENT_SLOTS", "1,2,3,4")
    return [int(x) for x in raw.split(",") if x.strip().isdigit()]


async def publish_heartbeat(redis, slot: int, stats: dict) -> None:
    payload = {
        "sessions": int(stats.get("sessions", 0)),
        "uids": [int(u) for u in stats.get("uids", [])],
        "ws": int(stats.get("ws", 0)),
        "lag_ms": float(stats.get("lag_ms", 0.0)),
        "host": str(stats.get("host", "")),      # which process this is: lets others tell whether a session's owner is alive
        "ts": time.time(),
    }
    await redis.set(hb_key(slot), json.dumps(payload), ex=HEARTBEAT_TTL_S)


async def heartbeat_loop(redis, slot: int, stats_fn: Callable[[], dict]) -> None:
    """Run forever (cancel on shutdown). Never raises: a Redis blip must not kill it."""
    logger.info("placement heartbeat started for slot %s", slot)
    while True:
        try:
            await publish_heartbeat(redis, slot, stats_fn())
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            logger.warning("placement heartbeat failed: %s", e)
        await asyncio.sleep(HEARTBEAT_EVERY_S)


async def live_slots(redis) -> Dict[int, dict]:
    """slot -> latest heartbeat, for slots whose heartbeat has not expired."""
    out: Dict[int, dict] = {}
    for s in _all_slots():
        raw = await redis.get(hb_key(s))
        if raw:
            try:
                out[s] = json.loads(raw)
            except ValueError:
                continue
    return out


async def owner_alive(redis, owner: str) -> Optional[bool]:
    """Is the backend process `owner` (a session's "owner", its hostname) still heartbeating?

    True / False when the heartbeats tell; None when they cannot (placement off, no heartbeat visible, or a backend
    of an older version that does not report its host). Callers must treat None like True: never take over a session
    whose owner might still be alive."""
    if redis is None or not owner:
        return None
    try:
        live = await live_slots(redis)
    except Exception:
        return None
    if not live or any(not hb.get("host") for hb in live.values()):
        return None
    return any(hb.get("host") == owner for hb in live.values())


# One Lua script decides AND claims, so two concurrent logins of the same user can never be placed on different slots
# (the old read-then-write sequence let both pass step 2 before either wrote). Redis runs scripts atomically.
_PICK_LUA = """
-- KEYS[1]=user key  KEYS[2]=drain set
-- ARGV: 1 sticky ttl, 2 reservation ttl, 3 uid, 4 hb prefix, 5 pending prefix, 6.. slot ids
local uid = ARGV[3]
local live, n = {}, 0
for i = 6, #ARGV do
  local raw = redis.call('GET', ARGV[4] .. ARGV[i])
  if raw then
    local ok, hb = pcall(cjson.decode, raw)
    if ok and type(hb) == 'table' then live[ARGV[i]] = hb; n = n + 1 end
  end
end
if n == 0 then return -1 end
-- (1) a live session of this user pins them
for i = 6, #ARGV do
  local hb = live[ARGV[i]]
  if hb and hb.uids then
    for _, u in ipairs(hb.uids) do
      if tostring(u) == uid then redis.call('SET', KEYS[1], ARGV[i], 'EX', ARGV[1]); return tonumber(ARGV[i]) end
    end
  end
end
-- (2) sticky assignment pointing at a live slot
local cur = redis.call('GET', KEYS[1])
if cur and live[cur] then redis.call('EXPIRE', KEYS[1], ARGV[1]); return tonumber(cur) end
-- (3) least loaded live, non-draining slot (ties: lag, then slot id)
local best, bl, bg = nil, nil, nil
local function consider(skip_drain)
  for i = 6, #ARGV do
    local s = ARGV[i]
    local hb = live[s]
    if hb and not (skip_drain and redis.call('SISMEMBER', KEYS[2], s) == 1) then
      local load = (tonumber(hb.sessions) or 0) + (tonumber(redis.call('GET', ARGV[5] .. s)) or 0)
      local lag = tonumber(hb.lag_ms) or 0
      if (not best) or load < bl or (load == bl and lag < bg) then best, bl, bg = s, load, lag end
    end
  end
end
consider(true)
if not best then consider(false) end
redis.call('INCR', ARGV[5] .. best)
redis.call('EXPIRE', ARGV[5] .. best, ARGV[2])
redis.call('SET', KEYS[1], best, 'EX', ARGV[1])
return tonumber(best)
"""


async def pick_slot(redis, user_id: int) -> Optional[int]:
    """Choose (and remember) the slot for this user, atomically. None => issue a legacy token."""
    if my_slot() is None or redis is None:
        return None
    try:
        uid = int(user_id)
        v = await redis.eval(
            _PICK_LUA, 2, user_key(uid), DRAIN_KEY,
            USER_STICKY_TTL_S, RESERVATION_TTL_S, uid, "placement:hb:", "placement:pending:", *_all_slots(),
        )
        v = int(v)
        return None if v < 0 else v
    except Exception as e:  # noqa: BLE001  (fail open to the legacy hash route)
        logger.warning("placement failed, falling back to hash routing: %s", e)
        return None


def make_token(slot: Optional[int], user_id: int, random_part: str) -> str:
    return f"{slot}.{int(user_id)}.{random_part}" if slot else f"{int(user_id)}.{random_part}"
