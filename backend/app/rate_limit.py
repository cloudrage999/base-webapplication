"""Per-user and per-hub rate limiting, for SENDING orders and for RECEIVING responses.

Two limits apply to every send on a session:

  * the USER limit  - orders/second for this user on this hub (hub config `rate_limit`, capped by the admin
                      ceiling USER_RATE_LIMIT_MAX): a token bucket in this process;
  * the HUB limit   - orders/second shared by everyone using the same hub login (hub config `hub_rate_limit`,
                      capped by HUB_RATE_LIMIT_MAX): one token bucket in Redis (Lua, atomic) so all backend
                      processes draw from the same bucket; if Redis is unreachable a local bucket is used.

The effective limit of each kind is the LOWER of the non-zero values (0 = unlimited).

Mode `shape` delays the excess (the send waits for tokens, up to `max_wait` seconds; whatever still does not
fit by then is refused), mode `refuse` rejects the excess at once. admit() returns how many orders of the
request may go out now (always a prefix; the caller sends that many and reports the rest as refused).
"""
import asyncio
import time
from typing import Awaitable, Callable, Optional

_HUB_LUA = """
local key=KEYS[1]
local rate=tonumber(ARGV[1]); local burst=tonumber(ARGV[2]); local want=tonumber(ARGV[3])
local t=redis.call('TIME'); local now=t[1]*1000+math.floor(t[2]/1000)
local h=redis.call('HMGET',key,'tokens','ts')
local tokens=tonumber(h[1]); local ts=tonumber(h[2])
if not tokens then tokens=burst; ts=now end
tokens=math.min(burst, tokens+math.max(0,now-ts)*rate/1000)
local g=math.min(want, math.floor(tokens))
tokens=tokens-g
redis.call('HSET',key,'tokens',tostring(tokens),'ts',now)
redis.call('PEXPIRE',key,60000)
local retry=0
if g<want then retry=math.ceil((1-(tokens-math.floor(tokens)))*1000/rate) end
return {g, retry}
"""


def effective(configured: int, ceiling: int) -> int:
    """Lower of the non-zero values; 0 = unlimited."""
    vals = [v for v in (int(configured or 0), int(ceiling or 0)) if v > 0]
    return min(vals) if vals else 0


class TokenBucket:
    def __init__(self, rate: float, burst: int = 0, now: Callable[[], float] = time.monotonic):
        self._now = now
        self.rate = float(rate)
        self.burst = float(burst) if burst and burst > 0 else max(1.0, float(rate))
        self.tokens = self.burst
        self.t = now()

    def configure(self, rate: float, burst: int = 0) -> None:
        self._refill()
        self.rate = float(rate)
        self.burst = float(burst) if burst and burst > 0 else max(1.0, float(rate))
        self.tokens = min(self.tokens, self.burst)

    def _refill(self) -> None:
        t = self._now()
        self.tokens = min(self.burst, self.tokens + max(0.0, t - self.t) * self.rate)
        self.t = t

    def take(self, n: int) -> int:
        """Take up to n whole tokens; returns how many were taken."""
        self._refill()
        k = min(n, int(self.tokens))
        self.tokens -= k
        return k

    def give_back(self, n: int) -> None:
        self.tokens = min(self.burst, self.tokens + n)

    def wait_one(self) -> float:
        """Seconds until one whole token is available."""
        self._refill()
        return 0.0 if self.tokens >= 1 else (1.0 - self.tokens) / self.rate


class SendLimiter:
    def __init__(self, hub_key: str, redis_getter: Callable[[], object] = lambda: None,
                 now: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], Awaitable] = asyncio.sleep):
        self.hub_key = hub_key
        self.direction = 'send'
        self._redis = redis_getter
        self._now = now
        self._sleep = sleep
        self.mode = "shape"
        self.user_rate = 0       # effective, 0 = unlimited
        self.hub_rate = 0
        self.burst = 0
        self._user: Optional[TokenBucket] = None
        self._hub_local: Optional[TokenBucket] = None
        self._lua_sha = None
        # counters for the UI / metrics
        self.admitted = 0
        self.refused = 0
        self.delayed_s = 0.0
        self.redis_fallbacks = 0

    @property
    def active(self) -> bool:
        return self.user_rate > 0 or self.hub_rate > 0

    def configure(self, user_rate: int, burst: int, hub_rate: int, mode: str) -> None:
        """Apply (possibly changed) effective limits; keeps the tokens already in the bucket."""
        self.mode = mode if mode in ("shape", "refuse") else "shape"
        self.burst = int(burst or 0)
        self.user_rate, self.hub_rate = int(user_rate or 0), int(hub_rate or 0)
        if self.user_rate:
            if self._user is None:
                self._user = TokenBucket(self.user_rate, self.burst, self._now)
            else:
                self._user.configure(self.user_rate, self.burst)
        else:
            self._user = None
        if self.hub_rate:
            if self._hub_local is None:
                self._hub_local = TokenBucket(self.hub_rate, 0, self._now)
            else:
                self._hub_local.configure(self.hub_rate, 0)
        else:
            self._hub_local = None

    async def _hub_take(self, want: int):
        """(granted, retry_seconds) from the shared hub bucket."""
        r = self._redis()
        if r is not None:
            try:
                res = await r.eval(_HUB_LUA, 1, f"ratelimit:hub:{self.hub_key}:{self.direction}", self.hub_rate, max(1, self.hub_rate), want)
                return int(res[0]), int(res[1]) / 1000.0
            except Exception:
                self.redis_fallbacks += 1
        b = self._hub_local
        g = b.take(want)
        return g, (0.0 if g >= want else b.wait_one())

    async def admit(self, n: int, max_wait: Optional[float] = 20.0, alive: Callable[[], bool] = lambda: True) -> int:
        """How many of n orders may be sent now (a prefix). In shape mode waits for tokens, up to max_wait seconds."""
        if n <= 0 or not self.active:
            self.admitted += max(0, n)
            return n
        granted = 0
        deadline = None if max_wait is None else self._now() + max_wait
        while granted < n:
            want = n - granted
            k, wait = want, 0.0
            if self._user is not None:
                k = self._user.take(want)
                if k < want:
                    wait = self._user.wait_one()
            if k > 0 and self.hub_rate:
                g, hub_wait = await self._hub_take(k)
                if g < k:
                    if self._user is not None:
                        self._user.give_back(k - g)   # the tokens we did not use
                    wait = max(wait, hub_wait)
                k = g
            elif k == 0 and self.hub_rate and self._user is None:
                g, hub_wait = await self._hub_take(want)
                k, wait = g, max(wait, hub_wait)
            granted += k
            if granted >= n or self.mode == "refuse":
                break
            wait = max(wait, 0.001)
            if deadline is not None and self._now() + wait > deadline:
                break
            if not alive():
                break
            self.delayed_s += wait
            await self._sleep(wait)
        self.admitted += granted
        self.refused += n - granted
        return granted

    def snapshot(self) -> dict:
        return {"direction": self.direction, "mode": self.mode, "user_rate": self.user_rate, "hub_rate": self.hub_rate, "burst": self.burst,
                "admitted": self.admitted, "refused": self.refused, "delayed_s": round(self.delayed_s, 3),
                "redis_fallbacks": self.redis_fallbacks}


# ---------------------------------------------------------------------------------------------------------------------
# Rules: one JSON document (app setting RATE_LIMITS, edited in Configuration > Rate limit)
#
#   {"hubs": {"<hub name>" | "*": {"mode": "shape"|"refuse", "burst": 0,
#                                  "hub":          {"send": 0, "recv": 0},     # shared by every user of the hub
#                                  "default_user": {"send": 0, "recv": 0},     # each user of the hub
#                                  "users": {"<user id>": {"send": 0, "recv": 0}}}}}     # one user on the hub
#
# A value of null/missing = inherit, 0 = unlimited, n = n per second. "*" applies to every hub without its own entry
# (a hub's own entry overrides "*" field by field). Receive limits always shape (delay delivery): responses are never
# dropped, because that would silently lose results.
# ---------------------------------------------------------------------------------------------------------------------
import json
from typing import Any, Dict, Tuple

DIRS = ("send", "recv")


def parse_rules(text: str) -> Dict[str, Any]:
    try:
        d = json.loads(text) if text and text.strip() else {}
    except ValueError:
        d = {}
    return d if isinstance(d, dict) else {}


def _num(v: Any) -> Optional[int]:
    if v is None or v == "":
        return None
    try:
        n = int(v)
    except (TypeError, ValueError):
        return None
    return max(0, n)


def _pick(*cands: Optional[int]) -> int:
    """First explicit value in order (None = inherit); nothing explicit = 0 (unlimited)."""
    for c in cands:
        if c is not None:
            return c
    return 0


def resolve(rules: Dict[str, Any], hub: str, user_id: int, direction: str) -> Tuple[int, int, int, str]:
    """(user_rate, hub_rate, burst, mode) for this user on this hub and direction; 0 = unlimited."""
    hubs = rules.get("hubs") or {}
    h, a = hubs.get(hub) or {}, hubs.get("*") or {}
    uid = str(user_id)

    def u(x: Dict[str, Any], k: str) -> Optional[int]:
        return _num(((x.get("users") or {}).get(uid) or {}).get(k))

    def d(x: Dict[str, Any], sect: str, k: str) -> Optional[int]:
        return _num((x.get(sect) or {}).get(k))

    user_rate = _pick(u(h, direction), d(h, "default_user", direction), u(a, direction), d(a, "default_user", direction))
    hub_rate = _pick(d(h, "hub", direction), d(a, "hub", direction))
    burst = _pick(_num(h.get("burst")), _num(a.get("burst")))
    mode = h.get("mode") or a.get("mode") or "shape"
    return user_rate, hub_rate, burst, (mode if mode in ("shape", "refuse") else "shape")


def validate_rules(d: Any) -> Dict[str, Any]:
    """Clean the document an admin saved; raises ValueError with a message for the admin."""
    if not isinstance(d, dict) or not isinstance(d.get("hubs", {}), dict):
        raise ValueError("rate limit rules must be an object with a 'hubs' object")
    out: Dict[str, Any] = {"hubs": {}}
    for name, h in (d.get("hubs") or {}).items():
        if not isinstance(h, dict):
            raise ValueError(f"hub '{name}': expected an object")
        if h.get("mode") not in (None, "shape", "refuse"):
            raise ValueError(f"hub '{name}': mode must be shape or refuse")

        def pair(p: Any, where: str) -> Dict[str, Optional[int]]:
            p = p or {}
            res: Dict[str, Optional[int]] = {}
            for k in DIRS:
                v = p.get(k)
                n = _num(v)
                if v not in (None, "") and n is None:
                    raise ValueError(f"{where}: {k} must be a whole number")
                if n is not None and n > 10_000_000:
                    raise ValueError(f"{where}: {k} is too large")
                res[k] = n
            return res

        e: Dict[str, Any] = {"mode": h.get("mode") or "shape", "burst": _num(h.get("burst")) or 0,
                             "hub": pair(h.get("hub"), f"{name} (hub total)"),
                             "default_user": pair(h.get("default_user"), f"{name} (each user)"), "users": {}}
        for uid, p in (h.get("users") or {}).items():
            if not str(uid).isdigit():
                raise ValueError(f"hub '{name}': user id '{uid}' is not a number")
            e["users"][str(uid)] = pair(p, f"{name} (user {uid})")
        out["hubs"][name] = e
    return out
