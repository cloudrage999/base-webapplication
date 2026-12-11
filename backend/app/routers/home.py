"""The Home tab: what a person sees first after signing in.

Everyone: their own recent activity (sign-ins, password and MFA changes, ...). Administrators also get the state of the
system at a glance: people, who is online now, the health of the database and cache, the newest backup and the last
problems in the audit log. One request, cached a few seconds per person, so an open Home tab costs next to nothing.
"""
import time

from fastapi import APIRouter, Depends
from sqlalchemy import func, select

import audit_log
import ops_metrics
from auth import get_current_user
from database import AsyncSessionLocal
from models import AuditLog, User

router = APIRouter()
_CACHE: dict = {}
_TTL = 5.0


async def _activity(user_id: int, limit: int = 8) -> list:
    async with AsyncSessionLocal() as db:
        rows = (await db.execute(select(AuditLog).where(AuditLog.user_id == user_id, AuditLog.event_type.in_(audit_log.OWN_VISIBLE_EVENT_TYPES))
                                 .order_by(AuditLog.created_at.desc()).limit(limit))).scalars().all()
    return [{"event": r.event_type, "detail": r.detail or "", "severity": r.severity or "info",
             "at": r.created_at.isoformat() if r.created_at else None} for r in rows]


async def _admin_view() -> dict:
    import main as _main
    from ws_manager import websocket_manager
    async with AsyncSessionLocal() as db:
        total = (await db.execute(select(func.count(User.id)))).scalar() or 0
        active = (await db.execute(select(func.count(User.id)).where(User.is_active.is_(True)))).scalar() or 0
        admins = (await db.execute(select(func.count(User.id)).where(User.role == "admin"))).scalar() or 0
        mfa = (await db.execute(select(func.count(User.id)).where(User.mfa_enabled.is_(True)))).scalar() or 0
        since = func.now() - func.make_interval(0, 0, 0, 1)
        logins = (await db.execute(select(func.count(AuditLog.id)).where(AuditLog.event_type == "login_success", AuditLog.created_at >= since))).scalar() or 0
        failed = (await db.execute(select(func.count(AuditLog.id)).where(AuditLog.event_type.in_(("login_failed", "login_locked_out")), AuditLog.created_at >= since))).scalar() or 0
        problems = (await db.execute(select(AuditLog).where(AuditLog.severity.in_(("warning", "critical")))
                                     .order_by(AuditLog.created_at.desc()).limit(6))).scalars().all()
    health = await _main.health()
    age = ops_metrics.backup_age_seconds()
    return {
        "users": {"total": total, "active": active, "admins": admins, "mfa": mfa},
        "online_here": len(websocket_manager.connections),
        "last_24h": {"sign_ins": logins, "failed_sign_ins": failed},
        "health": health.get("status"),
        "backup_age_s": None if age < 0 else round(age),
        "problems": [{"event": p.event_type, "user": p.username or "", "detail": p.detail or "", "severity": p.severity,
                      "at": p.created_at.isoformat() if p.created_at else None} for p in problems],
    }


@router.get("/api/home/summary")
async def home_summary(current_user: dict = Depends(get_current_user)):
    key = (current_user["user_id"], current_user["role"])
    hit = _CACHE.get(key)
    if hit and time.monotonic() - hit[0] < _TTL:
        return hit[1]
    out = {"username": current_user["username"], "role": current_user["role"], "activity": await _activity(current_user["user_id"])}
    if current_user["role"] == "admin":
        out["admin"] = await _admin_view()
    _CACHE[key] = (time.monotonic(), out)
    if len(_CACHE) > 2000:
        _CACHE.clear()
    return out

