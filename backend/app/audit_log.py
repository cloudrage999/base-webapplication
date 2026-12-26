# backend/audit_log.py
"""
Write/query helpers for AuditLog, which backs the Logs tab.

Writing (durable, tamper-evident)
  - write_audit() persists one event and reports where it went: "db" (in PostgreSQL), "spool" (PostgreSQL did not
    answer after retries, so the event was appended and fsync'ed to a local spool file that is replayed into the
    database as soon as it answers again) or "lost" (neither worked; counted, logged and visible in the audit health).
    It never raises: an audit problem must not break the request that caused it.
  - write_audit_background() runs the same durable write as a task, for warmer paths. The task is kept referenced
    until it finishes.
  - Every row carries a SHA-256 hash over its own fields and the previous row's hash (a hash chain), written under a
    PostgreSQL advisory lock so rows from all backend slots form one chain. verify_chain() recomputes it: an edited,
    inserted or deleted row breaks the chain from that point on. This is tamper-EVIDENT, not tamper-proof: someone with
    write access to the database can rebuild the whole chain, so keep the head hash (GET /api/admin/audit/verify)
    somewhere else (an off-server log, the backup report) if you need to prove the history later.
  - Rows also carry the request's correlation id (request_context), and optionally a category, target, outcome and
    session id, so related events can be found together.

Reading
  - Event visibility for non-admin users is restricted to a fixed allow-list (OWN_VISIBLE_EVENT_TYPES) enforced in
    query_audit_log(), not just hidden in the frontend -- a non-admin calling the API directly still only ever gets
    their own session/connection events, never other users' login attempts.
"""
import asyncio
import contextvars
import fcntl
import hashlib
import json
import logging
import os
import time
from datetime import datetime, timezone
from typing import Any, Dict, Optional

from sqlalchemy import select, and_, or_, desc

from database import AsyncSessionLocal
from models import AuditLog

logger = logging.getLogger(__name__)

# Event types a non-admin is allowed to see for their OWN user_id.
# Login attempts (including their own failed ones) are intentionally
# excluded from self-service view to avoid giving an attacker who has
# stolen a valid session token a way to fingerprint lockout timing --
# admins can still see everything for every user.
OWN_VISIBLE_EVENT_TYPES = {
    "login_success",          # own successful sign-ins (with IP) -- several systems may be signed in at once
    "login_other_system",     # "your account was just opened from another system"
    "password_changed",
    "mfa_enabled",            # changes to the person's own sign-in security
    "mfa_disabled",
    "mfa_recovery_regenerated",
    "logout",
}

ALL_EVENT_TYPES = OWN_VISIBLE_EVENT_TYPES | {
    "login_failed",
    "login_locked_out",
    "password_reset_by_admin",
    "login_mfa_challenge",
    "mfa_reset_by_admin",
    "mfa_policy_changed",
    "config_changed",
    "user_created",
    "user_updated",
    "user_role_changed",
    "user_tabs_changed",
    "user_deactivated",
    "user_deleted",
    "audit_verified",
}


# Set by the request-audit middleware (main.py) to a fresh dict per request; child tasks share the same dict, so an endpoint that
# writes its own (richer) audit entry marks it here and the middleware does not add a second, generic one.
request_marker: contextvars.ContextVar[Optional[dict]] = contextvars.ContextVar("audit_request_marker", default=None)


def _mark() -> None:
    m = request_marker.get()
    if m is not None:
        m["n"] = m.get("n", 0) + 1


# ---- durable, hash-chained writes ------------------------------------------------------------------------------------
CHAIN_LOCK = 727274202                     # pg_advisory_xact_lock key: one writer at a time extends the chain
RETRY_DELAYS = (0.2, 0.6)                  # two retries before an event goes to the spool
SPOOL_DIR = os.getenv("AUDIT_SPOOL_DIR", "/audit-spool")
_SPOOL_FILE = f"audit-{os.getenv('HOSTNAME', 'local')}-{os.getpid()}.jsonl"
FIELDS = ("user_id", "username", "event_type", "severity", "detail", "ip_address", "created_at",
          "correlation_id", "category", "target", "outcome", "session_id")
# user_id is NOT hashed: deleting a user sets it to NULL (ON DELETE SET NULL), which must not break the chain. The username,
# which is hashed, keeps who it was.
HASHED = tuple(f for f in FIELDS if f != "user_id")
health: Dict[str, Any] = {"db_writes": 0, "spooled": 0, "replayed": 0, "lost": 0, "last_error": None, "last_error_at": None}
_tasks: set = set()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def row_hash(prev: Optional[str], ev: Dict[str, Any]) -> str:
    """The hash of one row: SHA-256 over the previous row's hash and this row's fields, in a fixed canonical form."""
    vals = [ev.get(k) for k in HASHED]
    vals[HASHED.index("created_at")] = _iso(ev.get("created_at"))
    body = json.dumps([prev or ""] + vals, ensure_ascii=False, separators=(",", ":"), default=str)
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def _iso(v: Any) -> str:
    if isinstance(v, datetime):
        return v.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    return str(v or "")


def _event(user_id, username, event_type, detail, ip_address, severity, category, target, outcome, session_id,
           correlation_id, created_at=None) -> Dict[str, Any]:
    if correlation_id is None:
        import request_context
        correlation_id = request_context.current()
    return {"user_id": user_id, "username": (username or None) and str(username)[:50], "event_type": str(event_type)[:50],
            "severity": severity or "info", "detail": detail or "", "ip_address": (ip_address or None) and str(ip_address)[:45],
            "created_at": created_at or _now(), "correlation_id": correlation_id and str(correlation_id)[:64],
            "category": category and str(category)[:30], "target": target and str(target)[:200],
            "outcome": outcome and str(outcome)[:20], "session_id": session_id and str(session_id)[:64]}


async def _insert(ev: Dict[str, Any]) -> None:
    """One chained insert in its own transaction."""
    from sqlalchemy import text as _t
    async with AsyncSessionLocal() as db:
        async with db.begin():
            await db.execute(_t("SELECT pg_advisory_xact_lock(:k)"), {"k": CHAIN_LOCK})
            if ev.get("user_id") is not None and not (await db.execute(_t("SELECT 1 FROM users WHERE id = :u"), {"u": ev["user_id"]})).scalar():
                ev = {**ev, "user_id": None}                # a user deleted meanwhile (or never there): keep the event, by name
            prev = (await db.execute(_t("SELECT row_hash FROM audit_log WHERE row_hash IS NOT NULL ORDER BY id DESC LIMIT 1"))).scalar()
            h = row_hash(prev, ev)
            await db.execute(_t(
                "INSERT INTO audit_log (user_id, username, event_type, severity, detail, ip_address, created_at, correlation_id, "
                "category, target, outcome, session_id, prev_hash, row_hash) VALUES (:user_id, :username, :event_type, :severity, "
                ":detail, :ip_address, :created_at, :correlation_id, :category, :target, :outcome, :session_id, :prev, :h)"),
                {**ev, "prev": prev, "h": h})


def _spool(ev: Dict[str, Any]) -> bool:
    """Append one event to this process's spool file and fsync it. Returns False when the spool cannot be written.
    The file may be renamed for replay at any moment: after taking the lock, a writer checks that its file is still the
    current one and starts a new file otherwise, so nothing is ever written into a file that is being replayed."""
    line = (json.dumps({**ev, "created_at": _iso(ev["created_at"])}, ensure_ascii=False) + "\n").encode("utf-8")
    path = os.path.join(SPOOL_DIR, _SPOOL_FILE)
    try:
        os.makedirs(SPOOL_DIR, exist_ok=True)
        for _ in range(5):
            fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX)
                try:
                    same = os.fstat(fd).st_ino == os.stat(path).st_ino
                except FileNotFoundError:
                    same = False
                if not same:
                    continue                                # renamed for replay meanwhile: write a new file
                os.write(fd, line)
                os.fsync(fd)
                return True
            finally:
                os.close(fd)
        raise OSError("the spool file kept changing")
    except Exception as e:  # noqa: BLE001 - reported through health
        logger.error("audit spool not writable (%s): %s", SPOOL_DIR, e)
        return False


async def write_audit(
    user_id: Optional[int],
    username: Optional[str],
    event_type: str,
    detail: str = "",
    ip_address: Optional[str] = None,
    severity: str = "info",
    category: Optional[str] = None,
    target: Optional[str] = None,
    outcome: Optional[str] = None,
    session_id: Optional[str] = None,
    correlation_id: Optional[str] = None,
) -> str:
    """Persists one event. Returns "db", "spool" or "lost" (see the module notes). Never raises."""
    _mark()
    ev = _event(user_id, username, event_type, detail, ip_address, severity, category, target, outcome, session_id, correlation_id)
    err: Optional[Exception] = None
    for delay in (0.0,) + RETRY_DELAYS:
        if delay:
            await asyncio.sleep(delay)
        try:
            await _insert(ev)
            health["db_writes"] += 1
            return "db"
        except Exception as e:  # noqa: BLE001 - retried, then spooled
            err = e
    health["last_error"], health["last_error_at"] = f"{type(err).__name__}: {str(err)[:200]}", _iso(_now())
    if _spool(ev):
        health["spooled"] += 1
        logger.warning("audit event %s spooled: the database did not answer (%s)", event_type, health["last_error"])
        return "spool"
    health["lost"] += 1
    logger.error("AUDIT EVENT LOST (%s): %s | %s", event_type, health["last_error"], json.dumps({**ev, "created_at": _iso(ev["created_at"])})[:900])
    return "lost"


def write_audit_background(user_id, username, event_type, detail="", ip_address=None, severity="info", **kw):
    """The same durable write as a task (for warmer paths). The correlation id is captured now, not when the task runs."""
    _mark()
    if "correlation_id" not in kw:
        import request_context
        kw["correlation_id"] = request_context.current()
    t = asyncio.create_task(write_audit(user_id, username, event_type, detail, ip_address, severity, **kw))
    _tasks.add(t)
    t.add_done_callback(_tasks.discard)


_CLAIM = f".claimed-{os.getenv('HOSTNAME', 'local')}"


def _spool_files(*suffixes: str):
    try:
        return sorted(f for f in os.listdir(SPOOL_DIR) if not f.endswith((".bad", ".tmp"))
                      and (f.endswith(suffixes) or (".claimed-" in suffixes and ".claimed-" in f)))
    except FileNotFoundError:
        return []


def spool_pending() -> int:
    """Events waiting in the spool folder (all backends sharing it), or -1 when it cannot be read."""
    n = 0
    try:
        for f in _spool_files(".jsonl", ".replay", ".claimed-"):
            with open(os.path.join(SPOOL_DIR, f), "rb") as fh:
                n += sum(1 for ln in fh if ln.strip())
    except Exception:
        return -1
    return n


async def replay_spool() -> int:
    """Moves spooled events into the database. Returns how many went in.

      1. Each live spool file is renamed to *.replay (new events start a new file) and then locked once, which waits for
         a write that was already in progress; writers notice the rename and never write into it again.
      2. Each *.replay file is claimed by renaming it to *.claimed-<this backend>: only one backend wins the rename.
      3. The claimed files are inserted in order and removed. After a failure the events already in are cut off and the
         rest waits for the next run. Files this backend claimed before a restart are picked up again (same host name)."""
    for name in _spool_files(".jsonl"):
        src = os.path.join(SPOOL_DIR, name)
        dst = os.path.join(SPOOL_DIR, f"{name[:-6]}.{time.time_ns()}.replay")
        try:
            os.rename(src, dst)
        except FileNotFoundError:
            continue                                        # another backend took it
        try:
            fd = os.open(dst, os.O_RDONLY)
        except FileNotFoundError:
            continue
        try:
            for _ in range(40):                             # up to 2 s for a write in progress (writes are tiny)
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    await asyncio.sleep(0.05)
        finally:
            os.close(fd)
    for name in _spool_files(".replay"):
        try:
            os.rename(os.path.join(SPOOL_DIR, name), os.path.join(SPOOL_DIR, name + _CLAIM))
        except FileNotFoundError:
            continue                                        # claimed by another backend
    done = 0
    for name in _spool_files(_CLAIM):
        path = os.path.join(SPOOL_DIR, name)
        handled = 0
        try:
            with open(path, encoding="utf-8") as fh:
                lines = [ln for ln in fh.read().splitlines() if ln.strip()]
            for ln in lines:
                try:
                    ev = json.loads(ln)
                    ev["created_at"] = datetime.strptime(ev["created_at"], "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=timezone.utc)
                except (ValueError, KeyError, TypeError):
                    logger.error("audit spool %s has an unreadable line; kept in %s.bad", name, name)
                    with open(path + ".bad", "a", encoding="utf-8") as bad:
                        bad.write(ln + "\n")
                    handled += 1
                    continue
                await _insert({k: ev.get(k) for k in FIELDS})
                handled += 1
                done += 1
                health["replayed"] += 1
            os.unlink(path)
        except Exception as e:  # noqa: BLE001 - the rest of the file stays and is tried again later
            if handled:
                _rewrite_rest(path, handled)
            logger.warning("audit spool replay paused (%s): %s", name, e)
            return done
    return done


def _rewrite_rest(path: str, skip: int) -> None:
    """After a partial replay keep only the events that are not in the database yet."""
    try:
        with open(path, encoding="utf-8") as fh:
            rest = [ln for ln in fh.read().splitlines() if ln.strip()][skip:]
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write("".join(ln + "\n" for ln in rest))
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except Exception as e:  # noqa: BLE001
        logger.error("audit spool %s could not be shortened after a partial replay: %s", path, e)


async def verify_chain(limit: int = 200_000) -> Dict[str, Any]:
    """Recomputes the hash chain over the newest `limit` chained rows (oldest first). The first row checked is trusted as
    the anchor (older rows may have been removed by the retention sweep)."""
    from sqlalchemy import text as _t
    async with AsyncSessionLocal() as db:
        rows = (await db.execute(_t(
            "SELECT * FROM (SELECT id, " + ", ".join(FIELDS) + ", prev_hash, row_hash FROM audit_log WHERE row_hash IS NOT NULL "
            "ORDER BY id DESC LIMIT :l) t ORDER BY id"), {"l": max(1, min(limit, 1_000_000))})).mappings().all()
        legacy = (await db.execute(_t("SELECT COUNT(*) FROM audit_log WHERE row_hash IS NULL"))).scalar() or 0
    prev = rows[0]["prev_hash"] if rows else None
    for r in rows:
        if r["prev_hash"] != prev or row_hash(prev, dict(r)) != r["row_hash"]:
            return {"ok": False, "checked": rows.index(r), "first_bad_id": r["id"], "head": rows[-1]["row_hash"],
                    "unchained_rows": legacy}
        prev = r["row_hash"]
    return {"ok": True, "checked": len(rows), "first_bad_id": None, "head": prev, "head_id": rows[-1]["id"] if rows else None,
            "unchained_rows": legacy}


async def query_audit_log(
    requesting_user_id: int,
    is_admin: bool,
    filter_user_id: Optional[int] = None,
    event_type: Optional[str] = None,
    severity: Optional[str] = None,
    since: Optional[datetime] = None,
    until: Optional[datetime] = None,
    limit: int = 200,
    offset: int = 0,
    text: Optional[str] = None,
    max_limit: int = 500,
) -> Dict:
    limit = max(1, min(limit, max_limit))  # hard ceiling -- this table only grows

    async with AsyncSessionLocal() as db:
        conditions = []

        if not is_admin:
            conditions.append(AuditLog.user_id == requesting_user_id)
            conditions.append(AuditLog.event_type.in_(list(OWN_VISIBLE_EVENT_TYPES)))
        else:
            if filter_user_id is not None:
                conditions.append(AuditLog.user_id == filter_user_id)
            if event_type:
                conditions.append(AuditLog.event_type == event_type)

        if severity:
            conditions.append(AuditLog.severity == severity)
        if since:
            conditions.append(AuditLog.created_at >= since)
        if until:
            conditions.append(AuditLog.created_at <= until)
        if text and text.strip():
            # literal substring match on who/what: % and _ typed by the user are matched as themselves, not as wildcards
            pat = "%" + text.strip()[:200].replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            conditions.append(or_(AuditLog.username.ilike(pat, escape="\\"), AuditLog.detail.ilike(pat, escape="\\"),
                                  AuditLog.event_type.ilike(pat, escape="\\")))

        query = select(AuditLog)
        if conditions:
            query = query.where(and_(*conditions))
        query = query.order_by(desc(AuditLog.created_at)).offset(offset).limit(limit)

        result = await db.execute(query)
        rows = result.scalars().all()

        return {
            "entries": [
                {
                    "id": r.id,
                    "user_id": r.user_id,
                    "username": r.username,
                    "event_type": r.event_type,
                    "severity": r.severity,
                    "detail": r.detail,
                    "ip_address": r.ip_address if is_admin else None,  # only admins see IPs
                    "created_at": r.created_at.isoformat() if r.created_at else None,
                }
                for r in rows
            ],
            "limit": limit,
            "offset": offset,
        }


async def cleanup_old_audit_logs(max_age_days: int = 90) -> int:
    """Retention sweep -- called from a periodic task, not on every request."""
    from datetime import timedelta
    cutoff = datetime.now(timezone.utc) - timedelta(days=max_age_days)
    async with AsyncSessionLocal() as db:
        result = await db.execute(select(AuditLog).where(AuditLog.created_at < cutoff))
        old_rows = result.scalars().all()
        count = len(old_rows)
        for row in old_rows:
            await db.delete(row)
        await db.commit()
        return count
