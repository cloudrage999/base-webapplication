# backend/app_config.py
"""
DB-backed runtime configuration.

Resolution order for any given key:
  1. Value stored in the app_config table (set from the Configuration tab).
  2. Environment variable of the same name (lets ops override in an
     emergency without touching the UI, and keeps existing .env-based
     deployments working unchanged until someone edits the UI).
  3. Hard-coded default passed by the caller.

Deliberately NOT used for DATABASE_URL or ENCRYPTION_KEY -- those are true
bootstrap secrets the app needs before it can reach this table at all, so
they stay in config.py / the environment. Everything else (Redis URL,
Kafka bootstrap servers, captcha keys, rate-limit tuning, market-view poll
interval, etc.) belongs here.

A small in-process cache (DEFAULT_CACHE_TTL) avoids a Postgres round trip
on every request for config that changes rarely and is read constantly.
Saving a value invalidates the cache immediately.
"""
import os
import time
import logging
from typing import Dict, Any, List

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from database import AsyncSessionLocal
from models import AppConfig
from config import settings

logger = logging.getLogger(__name__)

DEFAULT_CACHE_TTL = 30  # seconds

# Known configuration keys, their defaults, and whether they hold a secret
# (secrets are Fernet-encrypted at rest and masked on read-back to the UI).
REGISTRY: Dict[str, Dict[str, Any]] = {
    "REDIS_URL":               {"default": "redis://redis:6379/0", "secret": False,
                                 "description": "Redis connection URL"},
    "KAFKA_BOOTSTRAP_SERVERS": {"default": "redpanda:29092", "secret": False,
                                 "description": "Kafka/Redpanda bootstrap servers"},
    "CAPTCHA_SITE_KEY":        {"default": "", "secret": False,
                                 "description": "hCaptcha site key (public, shown on login form)"},
    "CAPTCHA_SECRET_KEY":      {"default": "", "secret": True,
                                 "description": "hCaptcha secret key (server-side verification)"},
    "MFA_REQUIRED":            {"default": "off", "secret": False,
                                 "description": "Multi-factor sign-in: off | admins | all. People it covers who have not set up an authenticator app are asked to do so at their next sign-in (Administration > Security)."},
    "MARKET_VIEW_POLL_SECONDS": {"default": "2", "secret": False,
                                  "description": "Cache lifetime (seconds) of the Market View order book for the plain REST endpoint (used as a fallback when the live feed is unavailable). The live feed itself is tuned by MARKET_VIEW_MIN_INTERVAL_MS / MAX_INTERVAL_SECONDS / LOAD_FACTOR."},
    "MARKET_VIEW_MIN_INTERVAL_MS": {"default": "1000", "secret": False,
                                  "description": "Market View live feed: the shortest time between two Oracle reads of the same order book (milliseconds). The server pushes only CHANGES to the browser; a view nobody watches costs nothing. Applies within seconds, no restart."},
    "MARKET_VIEW_MAX_INTERVAL_SECONDS": {"default": "10", "secret": False,
                                  "description": "Market View live feed: while an order book does not change, reads slow down gradually up to this many seconds apart; the first change brings them back to the minimum."},
    "MARKET_VIEW_LOAD_FACTOR": {"default": "5", "secret": False,
                                  "description": "Market View live feed: protects Oracle - the next read waits at least (duration of the last read x this factor). A 300 ms query is therefore repeated at most every 1.5 s at factor 5."},
    "MARKET_VIEW_DB_QPS": {"default": "6", "secret": False,
                                  "description": "Market View live feed: hard ceiling of market queries per second PER DATABASE LOGIN, summed over every watched instrument. When many instruments are watched the feeds queue fairly for this budget (each simply refreshes a bit less often) instead of stacking queries on Oracle."},
    "MARKET_VIEW_MAX_FEEDS": {"default": "200", "secret": False,
                                  "description": "Market View live feed: most distinct live order-book views one backend keeps open at once (users watching the same instrument share one). Above it, browsers fall back to a slow refresh."},
    "MARKET_VIEW_SUMMARY_POLL_SECONDS": {"default": "15", "secret": False,
                                  "description": "How often the Market View summary tiles (Buy/Sell/Trade/Stop counts) refresh (seconds). Deliberately longer than MARKET_VIEW_POLL_SECONDS (2026-09): these run COUNT(*) against tables that can hold millions of rows, so they're inherently much slower than a per-instrument order book lookup -- refreshing them too often causes slow queries to pile up faster than they complete. Raise this further if these tiles still feel slow to update."},
    "HUB_ORPHAN_DISCONNECT_MINUTES": {"default": "0", "secret": False,
                                  "description": "Disconnect a hub session when its owner has had NO browser connected for this many minutes (0 = never, the default: sessions then live until the hub drops, someone disconnects or the backend restarts). Sessions with a running bulk send, capture or scenario run are never reaped."},
    "SCN_CAPTURE_MAX_MINUTES": {"default": "30", "secret": False,
                                  "description": "Design Scenarios: longest a single recording may run (minutes). When it is reached the recording stops by itself and is saved, so a forgotten red Record button cannot run forever and fill the disk. Applies to new recordings."},
    "SCN_CAPTURE_MAX_RESPONSES": {"default": "1500000", "secret": False,
                                  "description": "Design Scenarios: most hub responses one recording may keep. When reached the recording stops and is saved (never silently drops data). Each response costs roughly 100-300 bytes of compressed storage."},
    "SCN_SEGMENT_GAP_SECONDS": {"default": "2", "secret": False,
                                  "description": "Design Scenarios: a pause of at least this many seconds between two sends splits a recording into separate segments (one per file/burst), so replays can reproduce the same bursts and pauses."},
    "WS_USER_QUOTA_MB": {"default": "10240", "secret": False,
                                  "description": "Team library: default storage each user may fill with what they share (MB; 10240 = 10 GB). When it is full the user must delete files to share more. An administrator can give any user a different limit in Team > Storage. Applies at once."},
    "WS_ITEM_MAX_MB": {"default": "64", "secret": False,
                                  "description": "Team library: largest single file or export that can be shared (MB). Applies at once."},
    "BACKUP_RETENTION_DAYS": {"default": "30", "secret": False,
                                  "description": "Backups: daily and manual backups older than this many days are deleted (the newest one is always kept). Read by the backup service before every run."},
    "BACKUP_RECENT_KEEP": {"default": "8", "secret": False,
                                  "description": "Backups: how many of the frequent ('recent') backup sets to keep; older ones are deleted. With a 6-hour interval, 8 = two days of fine-grained restore points."},
    "BACKUP_PRE_UPDATE_KEEP": {"default": "5", "secret": False,
                                  "description": "Backups: how many of the backups made automatically before an update to keep."},
    "BACKUP_MAX_TOTAL_GB": {"default": "50", "secret": False,
                                  "description": "Backups: size limit for the whole backup folder (GB). Above it the oldest backups are deleted first; the newest backup of every kind is never deleted, so the limit can never leave you without one."},
    "BACKUP_INTERVAL_HOURS": {"default": "6", "secret": False,
                                  "description": "Backups: hours between two automatic backups. Takes effect after the next run."},
    "AUDIT_LOG_RETENTION_DAYS": {"default": "90", "secret": False,
                                  "description": "How long audit log entries are kept"},
    "KAFKA_TOPIC_RETENTION_MS": {"default": str(7 * 24 * 60 * 60 * 1000), "secret": False,
                                  "description": "Kafka topic retention (ms) applied to new topics"},
    # PERFORMANCE + SAFETY (2026-08, item 4, THROUGHPUT INVESTIGATION):
    # MMTP send-window size -- caps how many orders can be "in flight"
    # (sent, not yet hub-acknowledged) at once.
    #
    # History: hardcoded to 200 originally -> raised to 2000 without
    # verifying hub capacity -> reverted to 200 after reports of orders
    # going missing on large sends -> confirmed (by you) that the hub
    # itself can sustain ~25k responses/sec and ~35k sends/sec, i.e. the
    # hub was never the bottleneck -- the app's own WebSocket delivery
    # (now batched, see WebSocketManager) and frontend rendering (item 4)
    # were. With those fixed, raised back to 2000.
    #
    # RAISED AGAIN to 4000 (2026-08, throughput investigation): you later
    # confirmed the hub can actually sustain ~50k msg/sec, well above what
    # even this raise assumes. More directly: mmtp_session.py's own
    # SessionConfig.window_size default is 4000, with its own comment
    # explicitly noting this "matches C++ default" -- meaning the C++
    # reference implementation you're comparing this app's throughput
    # against defaults to a window TWICE the size this app was
    # self-limiting itself to. This isn't a guess at a bigger number; it's
    # matching a value already proven to work by the very implementation
    # used as the throughput target. Combined with BATCH_SEND_SIZE now
    # tracking this window 1:1 (see orders-core.js), each HTTP round-trip
    # can carry up to a full window's worth of orders instead of leaving
    # most of an already-too-small window unused per request.
    #
    # If orders ever go missing again (Logs / Operation Log will show
    # "Giving up on N orders" if it happens), lower this back down in
    # small steps and report it -- that message is the signal something
    # is falling behind, whether that's the hub or this app.
    "MMTP_WINDOW_SIZE": {"default": "4000", "secret": False,
                          "description": "MMTP send window size (max in-flight orders per session). Matches mmtp_session.py's own protocol-layer default (4000, itself matching the C++ reference implementation's default). Hub confirmed capable of ~50k msg/sec (2026-08). Watch the Operation Log for 'Giving up on N orders' after any change; lower immediately if it appears."},
    "KAFKA_SASL_USERNAME": {"default": "", "secret": False,
                             "description": "Kafka SASL/SCRAM username for the app's own producer/consumer (leave blank for unauthenticated PLAINTEXT -- dev/legacy mode)"},
    "KAFKA_SASL_PASSWORD": {"default": "", "secret": True,
                             "description": "Kafka SASL/SCRAM password for the app's own producer/consumer"},
    # BUG FIX (2026-09): added, and defaulted to "false", after this being
    # forced ON unconditionally broke connectivity against a real hub --
    # its log showed the hub denying the start request outright ("open
    # masterfile failed" / "denying start request, reason 3") because it
    # has no msgid-skip index configured for this receiver. When "false"
    # (default), the receiver sends a blank START-REQ msgid, which every
    # hub supports -- the hub resumes the feed from wherever it last
    # synced this receiver, replaying any backlog queued since then. When
    # "true", the receiver instead sends the "START WITH NEXT MESSAGE!"
    # magic string, which -- on hubs that support it -- skips all queued
    # backlog and starts the feed clean at the next new message, avoiding
    # both the "first response is slow while backlog drains" delay and
    # old messages arriving at all. Only turn this on after confirming
    # your specific hub accepts it: connect once, then check that hub's
    # own log for the same "denying start request" pattern above -- if
    # you see it, the session never went active and you will receive NO
    # responses at all until this is turned back off.
    "MMTP_ADMIN_LAYOUTS": {"default": "", "secret": False,
                                  "description": "MMTP admin data: optional JSON that adds or corrects admin-data layouts (E0 / A1 / M0 or a new 2-character type): {\"E0\": {\"size\": 128, \"fields\": [{\"name\": \"RouteData\", \"offset\": 56, \"length\": 12}]}}. Empty = the built-in layouts. Used by Generate Orders > Advanced and the raw send."},
    "USER_RATE_LIMIT_MAX": {"default": "0", "secret": False,
                          "description": "Admin ceiling for the per-user order rate (orders/second, per user per hub). 0 = no ceiling. The effective limit is the lower of this and the rate set on the hub config. Applies to sessions on their next send."},
    "HUB_RATE_LIMIT_MAX": {"default": "0", "secret": False,
                          "description": "Admin ceiling for the rate shared by ALL users of one hub login (orders/second). 0 = no ceiling. The effective limit is the lower of this and the hub_rate_limit set on the hub config."},
    "FAULT_INJECTION_ENABLED": {"default": "false", "secret": False,
                          "description": "Master switch for protocol fault injection (admin only, test hubs only). Even when on, a hub config must also tick 'allow fault injection'. Faults deliberately break the protocol; never enable against a production hub."},
    "RATE_LIMITS": {"default": "", "secret": False,
                    "description": "Rate limits for sending orders and receiving responses, per hub and per user (JSON). Edit it in Configuration > Rate limit; empty = no limits."},
    "MMTP_START_WITH_NEXT_MESSAGE": {"default": "false", "secret": False,
                          "description": "Skip hub backlog on connect via 'START WITH NEXT MESSAGE!' (true/false). Only enable if your hub is confirmed to support it -- see this key's own note for how to check; some hubs deny the start request entirely if it isn't configured for msgid-skip, leaving you with zero responses until turned back off."},
}

_cache: Dict[str, Any] = {}
_cache_ts: Dict[str, float] = {}

# ---- cross-backend change signal -------------------------------------------------------------------------------
# With several backends each process has its own cache.  A save used to clear only the saving process's copy, the
# others served the old value for up to DEFAULT_CACHE_TTL.  Now every save bumps a counter + a per-key version in Redis;
# every backend notices within ~1 s (watch()), reloads the changed keys from the database and runs the change hooks
# (e.g. reconnect Kafka).  `seen_report()` lets the admin check that every backend really holds the same values.
_VERSION_KEY = "app_config:version"
_KEYVER_KEY = "app_config:key_versions"
_SEEN_PREFIX = "app_config:seen:"
_redis = None
_instance = os.getenv("HOSTNAME", "local")
_local_version = "0"
_local_keyver: Dict[str, str] = {}
_hooks: List[Any] = []                         # async callables(changed_keys: List[str])
_digest = ""
_last_applied = 0.0

# when a change takes effect (shown next to every key in System Configuration)
APPLIES = {
    "MMTP_WINDOW_SIZE": "new hub connections (already connected sessions keep their window until they reconnect)",
    "MMTP_START_WITH_NEXT_MESSAGE": "new hub connections",
    "MMTP_ADMIN_LAYOUTS": "at once (next send)",
    "USER_RATE_LIMIT_MAX": "at once (next send)",
    "HUB_RATE_LIMIT_MAX": "at once (next send)",
    "FAULT_INJECTION_ENABLED": "at once",
    "RATE_LIMITS": "within a few seconds (live sessions pick the change up on their next send or receive)",
    "KAFKA_BOOTSTRAP_SERVERS": "at once (Kafka producer reconnects on every backend)",
    "KAFKA_SASL_USERNAME": "at once (Kafka producer reconnects on every backend)",
    "KAFKA_SASL_PASSWORD": "at once (Kafka producer reconnects on every backend)",
    "KAFKA_TOPIC_RETENTION_MS": "topics created from now on (existing topics keep their retention)",
    "BACKUP_RETENTION_DAYS": "the next backup run (backups are checked after every run)",
    "BACKUP_RECENT_KEEP": "the next backup run",
    "BACKUP_PRE_UPDATE_KEEP": "the next backup run",
    "BACKUP_MAX_TOTAL_GB": "the next backup run",
    "BACKUP_INTERVAL_HOURS": "after the next backup run",
    "WS_USER_QUOTA_MB": "at once (users with a custom limit keep it)",
    "WS_ITEM_MAX_MB": "at once",
    "SCN_CAPTURE_MAX_MINUTES": "recordings started from now on",
    "SCN_CAPTURE_MAX_RESPONSES": "recordings started from now on",
    "SCN_SEGMENT_GAP_SECONDS": "recordings started from now on",
}


def attach_redis(client) -> None:
    global _redis
    _redis = client


def on_change(hook) -> None:
    """Register an async hook(changed_keys) that runs in EVERY backend when keys change."""
    _hooks.append(hook)


async def _publish_change(key: str) -> None:
    if _redis is None:
        return
    try:
        pipe = _redis.pipeline()
        pipe.incr(_VERSION_KEY)
        pipe.hincrby(_KEYVER_KEY, key, 1)
        await pipe.execute()
    except Exception as e:
        logger.warning("app_config: could not publish the change of '%s' to other backends: %s", key, e)


async def _run_hooks(changed: List[str]) -> None:
    for h in list(_hooks):
        try:
            await h(changed)
        except Exception:
            logger.exception("app_config change hook failed")


async def _reload_all() -> None:
    """Fresh read of every key into the cache; remember a digest of what this process now uses."""
    global _digest, _last_applied
    import hashlib
    parts = []
    for k in REGISTRY:
        v = await get_config(k, use_cache=False)
        parts.append(f"{k}={v}")
    _digest = hashlib.sha256("\n".join(parts).encode()).hexdigest()[:16]
    _last_applied = time.time()


async def sync_once() -> List[str]:
    """Compare the shared version with ours; on a difference reload everything and run the hooks for the changed keys."""
    global _local_version, _local_keyver
    if _redis is None:
        return []
    try:
        v = await _redis.get(_VERSION_KEY) or "0"
        if v == _local_version:
            return []
        kv = await _redis.hgetall(_KEYVER_KEY)
    except Exception as e:
        logger.debug("app_config sync failed: %s", e)
        return []
    changed = [k for k in kv if kv[k] != _local_keyver.get(k)]
    _local_version, _local_keyver = v, dict(kv)
    await _reload_all()
    if changed:
        await _run_hooks(changed)
    await _report_seen()
    return changed


async def _report_seen() -> None:
    if _redis is None:
        return
    try:
        key = _SEEN_PREFIX + _instance
        await _redis.hset(key, mapping={"version": _local_version, "digest": _digest, "at": str(int(_last_applied))})
        await _redis.expire(key, 30)
    except Exception:
        logger.debug("suppressed error in %s", __name__, exc_info=True)


async def _baseline() -> None:
    """Startup: adopt the current shared version WITHOUT running hooks (the process starts from the database anyway)."""
    global _local_version, _local_keyver
    await _reload_all()
    if _redis is not None:
        try:
            _local_version = await _redis.get(_VERSION_KEY) or "0"
            _local_keyver = dict(await _redis.hgetall(_KEYVER_KEY))
        except Exception:
            logger.debug("suppressed error in %s", __name__, exc_info=True)


async def watch(interval: float = 1.0) -> None:
    """Background task (started at app startup): applies changes made on ANY backend within about a second."""
    import asyncio
    try:
        await _baseline()
        await _report_seen()
        n = 0
        while True:
            await asyncio.sleep(interval)
            await sync_once()
            n += 1
            if n % 10 == 0:
                await _report_seen()                  # heartbeat so the admin check sees this backend
    except asyncio.CancelledError:
        pass


async def seen_report() -> Dict[str, Any]:
    """What every live backend reports it applied: {current_version, current_digest, backends: [{instance, version, digest, ok}]}."""
    out: Dict[str, Any] = {"redis": _redis is not None, "instance": _instance, "version": _local_version, "digest": _digest, "backends": []}
    if _redis is None:
        return out
    try:
        cur = await _redis.get(_VERSION_KEY) or "0"
        keys = [k async for k in _redis.scan_iter(match=_SEEN_PREFIX + "*", count=100)]
        for k in sorted(keys):
            h = await _redis.hgetall(k)
            if h:
                out["backends"].append({"instance": k[len(_SEEN_PREFIX):], "version": h.get("version"), "digest": h.get("digest"),
                                        "applied_at": int(h.get("at", 0) or 0), "ok": h.get("version") == cur and h.get("digest") == _digest})
        out["current_version"] = cur
        out["all_ok"] = bool(out["backends"]) and all(b["ok"] for b in out["backends"])
    except Exception as e:
        out["error"] = str(e)
    return out

# app_config.description is VARCHAR(255) (schema.sql / models.AppConfig).
DESCRIPTION_MAX_LEN = 255


def _db_description(meta: Dict[str, Any]) -> str:
    """REGISTRY description trimmed to what the column can hold.

    BUG FIX (2026-10, the "Failed to update configuration / HTTP 500" in
    Configuration -> System Configuration): three registry descriptions are
    longer than the VARCHAR(255) column -- MARKET_VIEW_SUMMARY_POLL_SECONDS
    (436 chars), MMTP_WINDOW_SIZE (330) and MMTP_START_WITH_NEXT_MESSAGE
    (304). set_config() copied the full text into the INSERT, so PostgreSQL
    rejected every save of those keys with "value too long for type
    character varying(255)" (StringDataRightTruncation) -- before it even
    looked for an existing row, which is why editing an already-saved key
    failed too. The UI never reads this column back (it shows the registry's
    full text from list_config_for_admin), so trimming what is STORED loses
    nothing.
    """
    text = meta.get("description") or ""
    if len(text) <= DESCRIPTION_MAX_LEN:
        return text
    return text[: DESCRIPTION_MAX_LEN - 1].rstrip() + "…"


# Per-key value rules. The consumers parse with int(...) / == "true" (see
# main.py), so a value like "fast" or "4k" used to be accepted here and then
# crash the code that read it later (ValueError on the next send/poll).
# Rejecting it at save time turns that into an immediate, readable 400.
_INT_KEYS = {
    "MMTP_WINDOW_SIZE": (1, 1_000_000),
    "HUB_ORPHAN_DISCONNECT_MINUTES": (0, 10_080),
    "BACKUP_RETENTION_DAYS": (1, 3_650),
    "BACKUP_RECENT_KEEP": (1, 1_000),
    "BACKUP_PRE_UPDATE_KEEP": (1, 100),
    "BACKUP_MAX_TOTAL_GB": (1, 100_000),
    "BACKUP_INTERVAL_HOURS": (1, 168),
    "WS_USER_QUOTA_MB": (0, 10_000_000),
    "WS_ITEM_MAX_MB": (1, 4_096),
    "SCN_CAPTURE_MAX_MINUTES": (1, 1_440),
    "SCN_CAPTURE_MAX_RESPONSES": (1_000, 20_000_000),
    "SCN_SEGMENT_GAP_SECONDS": (1, 600),
    "MARKET_VIEW_POLL_SECONDS": (1, 86_400),
    "MARKET_VIEW_MIN_INTERVAL_MS": (250, 600_000),
    "MARKET_VIEW_MAX_INTERVAL_SECONDS": (1, 3_600),
    "MARKET_VIEW_LOAD_FACTOR": (1, 100),
    "USER_RATE_LIMIT_MAX": (0, 1_000_000),     # 0 = no ceiling
    "HUB_RATE_LIMIT_MAX": (0, 1_000_000),
    "MARKET_VIEW_MAX_FEEDS": (1, 5_000),
    "MARKET_VIEW_DB_QPS": (1, 500),
    "MARKET_VIEW_SUMMARY_POLL_SECONDS": (1, 86_400),
    "AUDIT_LOG_RETENTION_DAYS": (1, 36_500),
    "KAFKA_TOPIC_RETENTION_MS": (-1, 10 * 365 * 24 * 60 * 60 * 1000),  # -1 = keep forever (Kafka)
}

def _check_redis_url(value: str) -> str:
    """A Redis URL that cannot connect breaks the next restart, so reject what is plainly not one."""
    from urllib.parse import urlparse
    text = (value or "").strip()
    if not text or len(text) > 500 or any(c.isspace() or ord(c) < 32 for c in text):
        raise ValueError("REDIS_URL must be one URL such as redis://redis:6379/0 (no spaces)")
    u = urlparse(text)
    if u.scheme not in ("redis", "rediss", "unix"):
        raise ValueError("REDIS_URL must start with redis://, rediss:// or unix://")
    if u.scheme != "unix":
        try:
            port = u.port
        except ValueError:
            raise ValueError("REDIS_URL: the port must be a number from 1 to 65535")
        if not u.hostname:
            raise ValueError("REDIS_URL needs a host name, e.g. redis://redis:6379/0")
        if port is not None and not 1 <= port <= 65535:
            raise ValueError("REDIS_URL: the port must be a number from 1 to 65535")
        if u.path not in ("", "/") and not u.path[1:].isdigit():
            raise ValueError("REDIS_URL: the path is the database number, e.g. /0")
    return text


def _check_kafka_servers(value: str) -> str:
    import re as _re
    text = (value or "").strip()
    if not text:
        raise ValueError("KAFKA_BOOTSTRAP_SERVERS needs at least one host:port, e.g. redpanda:29092")
    out = []
    for part in text.split(","):
        part = part.strip()
        m = _re.fullmatch(r"(\[[0-9a-fA-F:]+\]|[A-Za-z0-9_.-]+)(?::(\d{1,5}))?", part)
        if not m or (m.group(2) and not 1 <= int(m.group(2)) <= 65535):
            raise ValueError(f"KAFKA_BOOTSTRAP_SERVERS: '{part}' is not host:port")
        out.append(part)
    return ",".join(out)


def normalize_value(key: str, value: str) -> str:
    """Validate (and lightly normalise) a value before it is stored.
    Raises ValueError with a message meant to be shown to the admin."""
    if key in _INT_KEYS:
        lo, hi = _INT_KEYS[key]
        text = (value or "").strip()
        try:
            number = int(text)
        except ValueError:
            raise ValueError(f"{key} must be a whole number (got '{value}')")
        if not lo <= number <= hi:
            raise ValueError(f"{key} must be between {lo} and {hi} (got {number})")
        return str(number)
    if key == "REDIS_URL":
        return _check_redis_url(value)
    if key == "KAFKA_BOOTSTRAP_SERVERS":
        return _check_kafka_servers(value)
    if key == "MMTP_ADMIN_LAYOUTS":
        text = (value or "").strip()
        if not text:
            return ""
        import json as _json
        try:
            doc = _json.loads(text)
        except ValueError as e:
            raise ValueError(f"{key} must be a JSON object ({e})")
        if not isinstance(doc, dict):
            raise ValueError(f"{key} must be a JSON object such as {{\"E0\": {{\"size\": 128, \"fields\": []}}}}")
        return text
    if key in ("KAFKA_SASL_USERNAME", "CAPTCHA_SITE_KEY"):
        text = (value or "").strip()
        if len(text) > 256 or any(ord(c) < 32 for c in text):
            raise ValueError(f"{key} must be at most 256 characters on one line")
        return text
    if key == "RATE_LIMITS":
        import json as _json
        import rate_limit as _rl
        if not (value or "").strip():
            return ""
        try:
            return _json.dumps(_rl.validate_rules(_json.loads(value)), separators=(",", ":"))
        except ValueError as e:
            raise ValueError(f"RATE_LIMITS: {e}")
    if key in ("MMTP_START_WITH_NEXT_MESSAGE", "FAULT_INJECTION_ENABLED"):
        text = (value or "").strip().lower()
        if text not in ("true", "false"):
            raise ValueError(f"{key} must be 'true' or 'false' (got '{value}')")
        return text
    return value


async def _read_all_from_db() -> Dict[str, "AppConfig"]:
    async with AsyncSessionLocal() as db:
        result = await db.execute(select(AppConfig))
        return {row.key: row for row in result.scalars().all()}


async def get_config(key: str, use_cache: bool = True) -> str:
    """Resolve a single key per the priority order described above."""
    now = time.time()
    if use_cache and key in _cache and (now - _cache_ts.get(key, 0)) < DEFAULT_CACHE_TTL:
        return _cache[key]

    meta = REGISTRY.get(key, {"default": "", "secret": False})
    value = None

    try:
        async with AsyncSessionLocal() as db:
            result = await db.execute(select(AppConfig).where(AppConfig.key == key))
            row = result.scalar_one_or_none()
            if row and row.value is not None and row.value != "":
                value = settings.decrypt_password(row.value) if row.is_secret else row.value
    except Exception as e:
        logger.error(f"app_config: failed to read '{key}' from DB, falling back: {e}")

    if value is None:
        value = os.getenv(key, meta["default"])

    _cache[key] = value
    _cache_ts[key] = now
    return value


async def set_config(key: str, value: str, updated_by: str = "admin") -> None:
    # BUG FIX (2026-09, real 500 found in production logs): the previous
    # SELECT-then-branch-to-INSERT-or-UPDATE here has a classic
    # check-then-act race. Two PUT /api/admin/config calls for the SAME
    # never-before-set key (confirmed live: a double-click on Save, or a
    # retry after the first attempt's response was slow) can both SELECT
    # and see no existing row, then BOTH attempt an INSERT -- the second
    # to reach COMMIT violates the `key` primary key and raises
    # IntegrityError, which surfaces as an unhandled 500 (FastAPI's
    # generic plain-text "Internal Server Error", NOT JSON -- exactly the
    # "Unexpected token 'I'" parse error seen in the frontend). The actual
    # server log showed this precisely: INSERT INTO app_config ... then
    # ROLLBACK, no COMMIT, for the SAME key, three times in a row -- the
    # row never got created because every attempt hit the same race.
    # Fixed with a single atomic upsert (INSERT ... ON CONFLICT (key) DO
    # UPDATE), which PostgreSQL guarantees is race-free even with two
    # concurrent callers -- no logic changed (still encrypts secrets the
    # same way, still records updated_by), just no longer two separate,
    # racy round-trips.
    meta = REGISTRY.get(key)
    if not meta:
        raise ValueError(f"Unknown config key: {key}")
    value = normalize_value(key, value)

    stored_value = settings.encrypt_password(value) if meta["secret"] else value

    async with AsyncSessionLocal() as db:
        stmt = pg_insert(AppConfig).values(
            key=key, value=stored_value, is_secret=meta["secret"],
            description=_db_description(meta), updated_by=updated_by,
        )
        stmt = stmt.on_conflict_do_update(
            index_elements=[AppConfig.key],
            set_={
                "value": stmt.excluded.value,
                "updated_by": stmt.excluded.updated_by,
                # is_secret/description intentionally NOT overwritten on
                # conflict -- same fields the old UPDATE branch left alone.
            },
        )
        await db.execute(stmt)
        await db.commit()

    _cache.pop(key, None)
    _cache_ts.pop(key, None)
    await _publish_change(key)
    await sync_once()                       # apply here and now: hooks run in this process too, then every other backend follows within ~1 s


async def list_config_for_admin() -> List[Dict[str, Any]]:
    """
    Returns every known key with its CURRENT effective value, masked for
    secrets. Used to render the System Configuration section -- never
    returns a decrypted secret to the browser.
    """
    db_rows = await _read_all_from_db()
    out = []
    for key, meta in REGISTRY.items():
        row = db_rows.get(key)
        has_value = bool(row and row.value)
        if meta["secret"]:
            display_value = "••••••••" if has_value else ""
        else:
            display_value = row.value if row else meta["default"]
        out.append({
            "key": key,
            "value": display_value,
            "is_secret": meta["secret"],
            "description": meta["description"],
            "source": "database" if row else ("environment" if os.getenv(key) else "default"),
            "applies": APPLIES.get(key, "at once, on every backend"),
            "updated_at": row.updated_at.isoformat() if row and row.updated_at else None,
            "updated_by": row.updated_by if row else None,
        })
    return out
