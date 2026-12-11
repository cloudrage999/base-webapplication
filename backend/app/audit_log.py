# backend/audit_log.py
"""
Write/query helpers for AuditLog, which backs the Logs tab.

Design notes:
  - write_audit() is a plain awaited DB write for events on non-hot paths
    (login, logout, config changes, admin actions) -- these happen rarely
    enough per-process that awaiting a Postgres insert is not a performance
    concern, and awaiting means the audit trail is durable before the
    response is returned (important for security events specifically).
  - write_audit_background() fires the same write as an asyncio task, for
    the few call sites that ARE on a warmer path (session connect/
    disconnect) where we don't want a Postgres round-trip blocking the
    hub-connect response.
  - Event visibility for non-admin users is restricted to a fixed allow-
    list (OWN_VISIBLE_EVENT_TYPES) enforced in query_audit_log(), not just
    hidden in the frontend -- a non-admin calling the API directly still
    only ever gets their own session/connection events, never other
    users' login attempts.
"""
import asyncio
import contextvars
import logging
from datetime import datetime, timezone
from typing import Optional, Dict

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
    "session_connect",
    "session_disconnect",
    "login_success",          # own successful sign-ins (with IP) -- several systems may be signed in at once
    "login_other_system",     # "your account was just opened from another system"
    "hub_backlog_drain",
    "password_changed",
    "mfa_enabled",              # changes to the person's own sign-in security
    "mfa_disabled",
    "mfa_recovery_regenerated",
    "logout",
    "hub_config_saved",
    "hub_config_deleted",
    # DB config save/delete/activate -- deliberately a DIFFERENT event type
    # from "config_changed" below. "config_changed" is reserved for
    # admin-only System Configuration (Redis URL, Kafka bootstrap, captcha
    # keys) and should stay admin-only; a regular user's OWN DB config
    # changes are their own business and belong in their own-visible log,
    # which is why this is a separate type rather than reusing that one.
    "db_config_changed",
    # Design Scenarios: baseline approvals/retirements are the user's own record of what they accepted
    "scenario_baseline_approved",
    "scenario_baseline_retired",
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
}


# Set by the request-audit middleware (main.py) to a fresh dict per request; child tasks share the same dict, so an endpoint that
# writes its own (richer) audit entry marks it here and the middleware does not add a second, generic one.
request_marker: contextvars.ContextVar[Optional[dict]] = contextvars.ContextVar("audit_request_marker", default=None)


def _mark() -> None:
    m = request_marker.get()
    if m is not None:
        m["n"] = m.get("n", 0) + 1


async def write_audit(
    user_id: Optional[int],
    username: Optional[str],
    event_type: str,
    detail: str = "",
    ip_address: Optional[str] = None,
    severity: str = "info",
) -> None:
    _mark()
    try:
        async with AsyncSessionLocal() as db:
            db.add(AuditLog(
                user_id=user_id,
                username=username,
                event_type=event_type,
                detail=detail,
                ip_address=ip_address,
                severity=severity,
            ))
            await db.commit()
    except Exception as e:
        # Audit logging must never break the calling request -- log locally
        # and move on.
        logger.error(f"Failed to write audit log ({event_type}): {e}")


def write_audit_background(user_id, username, event_type, detail="", ip_address=None, severity="info"):
    _mark()
    asyncio.create_task(write_audit(user_id, username, event_type, detail, ip_address, severity))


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
