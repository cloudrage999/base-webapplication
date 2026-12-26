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
captcha keys, two-step sign-in policy, backups, storage quotas, etc.)
belongs here.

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

# Known settings: default, whether it is a secret (encrypted at rest, never sent back to the browser), and what the
# Configuration tab shows: group, label, explanation, kind of value ("int" with min/max and unit, "choice", "text",
# "secret"). A product adds its own settings with register(); they appear in their own group.
GROUPS = ["Sign-in", "Team Workspace storage", "Backups", "Audit log"]
REGISTRY: Dict[str, Dict[str, Any]] = {
    "MFA_REQUIRED": {
        "default": "off", "secret": False, "group": "Sign-in", "label": "Two-step sign-in required for",
        "kind": "choice", "choices": [["off", "Nobody (optional for everyone)"], ["admins", "Administrators"], ["all", "Everyone"]],
        "description": "People it covers who have not set up an authenticator app are asked to do so at their next sign-in."},
    "CAPTCHA_SITE_KEY": {
        "default": "", "secret": False, "group": "Sign-in", "label": "hCaptcha site key", "kind": "text",
        "description": "Empty: the built-in picture captcha is used after failed sign-ins. With both hCaptcha keys set, hCaptcha is used instead (it needs internet access from the browsers)."},
    "CAPTCHA_SECRET_KEY": {
        "default": "", "secret": True, "group": "Sign-in", "label": "hCaptcha secret key", "kind": "secret",
        "description": "Used by the server to check hCaptcha answers. Stored encrypted and never shown again."},
    "WS_USER_QUOTA_MB": {
        "default": "10240", "secret": False, "group": "Team Workspace storage", "label": "Storage per person",
        "kind": "int", "min": 0, "max": 10_000_000, "unit": "MB",
        "description": "How much each person may share in team libraries (10240 MB = 10 GB). An administrator can give one person a different limit in Team Workspace."},
    "WS_ITEM_MAX_MB": {
        "default": "64", "secret": False, "group": "Team Workspace storage", "label": "Largest shared file",
        "kind": "int", "min": 1, "max": 4_096, "unit": "MB",
        "description": "The largest single file or export that can be shared in a team library."},
    "BACKUP_INTERVAL_HOURS": {
        "default": "6", "secret": False, "group": "Backups", "label": "Time between automatic backups",
        "kind": "int", "min": 1, "max": 168, "unit": "hours", "description": "How often the backup service makes a backup set."},
    "BACKUP_RECENT_KEEP": {
        "default": "8", "secret": False, "group": "Backups", "label": "Recent backups kept",
        "kind": "int", "min": 1, "max": 1_000, "unit": "backups",
        "description": "How many of the frequent backup sets are kept. Every 6 hours with 8 kept gives two days of restore points."},
    "BACKUP_RETENTION_DAYS": {
        "default": "30", "secret": False, "group": "Backups", "label": "Daily and manual backups kept for",
        "kind": "int", "min": 1, "max": 3_650, "unit": "days", "description": "Older ones are deleted; the newest is always kept."},
    "BACKUP_PRE_UPDATE_KEEP": {
        "default": "5", "secret": False, "group": "Backups", "label": "Backups made before updates kept",
        "kind": "int", "min": 1, "max": 100, "unit": "backups", "description": "An update always makes a backup first; this many of them are kept."},
    "BACKUP_MAX_TOTAL_GB": {
        "default": "50", "secret": False, "group": "Backups", "label": "Size limit of all backups",
        "kind": "int", "min": 1, "max": 100_000, "unit": "GB",
        "description": "Above it the oldest backups are deleted first. The newest backup of every kind is never deleted."},
    "AUDIT_LOG_RETENTION_DAYS": {
        "default": "90", "secret": False, "group": "Audit log", "label": "Audit events kept for",
        "kind": "int", "min": 1, "max": 36_500, "unit": "days", "description": "Older events are deleted once a day."},
}


def register(key: str, meta: Dict[str, Any]) -> None:
    """A product's own setting (same fields as above). Call at import time, before the app starts."""
    meta = {"secret": False, "kind": "text", "group": "Product", **meta}
    REGISTRY[key] = meta
    if meta["group"] not in GROUPS:
        GROUPS.append(meta["group"])

_cache: Dict[str, Any] = {}
_cache_ts: Dict[str, float] = {}

# ---- cross-backend change signal -------------------------------------------------------------------------------
# With several backends each process has its own cache.  A save used to clear only the saving process's copy, the
# others served the old value for up to DEFAULT_CACHE_TTL.  Now every save bumps a counter + a per-key version in Redis;
# every backend notices within ~1 s (watch()), reloads the changed keys from the database and runs the change hooks
# (e.g. reconnect a client).  `seen_report()` lets the admin check that every backend really holds the same values.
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
    "BACKUP_RETENTION_DAYS": "the next backup run (backups are checked after every run)",
    "BACKUP_RECENT_KEEP": "the next backup run",
    "BACKUP_PRE_UPDATE_KEEP": "the next backup run",
    "BACKUP_MAX_TOTAL_GB": "the next backup run",
    "BACKUP_INTERVAL_HOURS": "after the next backup run",
    "WS_USER_QUOTA_MB": "at once (users with a custom limit keep it)",
    "WS_ITEM_MAX_MB": "at once",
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

    A registry description can be longer than the VARCHAR(255) column; saving
    the full text made PostgreSQL refuse the INSERT ("value too long"). The UI
    never reads this column back (it shows the registry's full text from
    list_config_for_admin), so trimming what is STORED loses nothing.
    """
    text = meta.get("description") or ""
    if len(text) <= DESCRIPTION_MAX_LEN:
        return text
    return text[: DESCRIPTION_MAX_LEN - 1].rstrip() + "…"


# Per-key value rules. The consumers parse with int(...) / == "true" (see
# main.py), so a value like "fast" or "4k" used to be accepted here and then
# crash the code that read it later (ValueError on the next send/poll).
# Rejecting it at save time turns that into an immediate, readable 400.
def _int_range(key: str):
    m = REGISTRY.get(key) or {}
    return (m["min"], m["max"]) if m.get("kind") == "int" else None


def normalize_value(key: str, value: str) -> str:
    """Validate (and lightly normalise) a value before it is stored.
    Raises ValueError with a message meant to be shown to the admin."""
    meta = REGISTRY.get(key) or {}
    label = meta.get("label", key)
    rng = _int_range(key)
    if rng:
        lo, hi = rng
        text = (value or "").strip()
        try:
            number = int(text)
        except ValueError:
            raise ValueError(f"{label} must be a whole number (got '{value}')")
        if not lo <= number <= hi:
            raise ValueError(f"{label} must be between {lo} and {hi} (got {number})")
        return str(number)
    if meta.get("kind") == "choice":
        text = (value or "").strip()
        allowed = [c[0] for c in meta["choices"]]
        if text not in allowed:
            raise ValueError(f"{label} must be one of: {', '.join(allowed)} (got '{value}')")
        return text
    if meta.get("kind") == "text":
        text = (value or "").strip()
        if len(text) > 256 or any(ord(c) < 32 for c in text):
            raise ValueError(f"{label} must be at most 256 characters on one line")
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
        env = os.getenv(key)
        if meta["secret"]:
            display_value = "••••••••" if (has_value or env) else ""
        else:
            display_value = row.value if has_value else (env if env else meta["default"])
        out.append({
            "key": key,
            "value": display_value,
            "default": "" if meta["secret"] else meta["default"],
            "is_secret": meta["secret"],
            "label": meta.get("label", key), "group": meta.get("group", "Product"), "kind": meta.get("kind", "text"),
            "unit": meta.get("unit"), "min": meta.get("min"), "max": meta.get("max"), "choices": meta.get("choices"),
            "description": meta["description"],
            "source": "database" if has_value else ("environment" if env else "default"),
            "applies": APPLIES.get(key, "at once, on every backend"),
            "updated_at": row.updated_at.isoformat() if row and row.updated_at else None,
            "updated_by": row.updated_by if row else None,
        })
    return out
