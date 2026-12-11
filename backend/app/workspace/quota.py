"""Per-user storage quota for the Team library (like a cloud drive).

Everything a user shares counts against THEIR quota (stored, i.e. compressed, bytes).  Default: System Configuration
WS_USER_QUOTA_MB (10 GB); a platform admin can set a different limit for any user.  When the quota is reached sharing is refused
with a "storage full" message until the user deletes files."""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field

from auth import get_current_user
from . import api as _api
from .store import WsError, is_platform_admin

router = APIRouter(prefix="/api/workspace", route_class=_api._Route)
MB = 1024 * 1024


async def default_quota() -> int:
    try:
        import app_config
        return max(0, int(float(await app_config.get_config("WS_USER_QUOTA_MB")))) * MB
    except Exception:
        return 10240 * MB


async def quota_of(s, c, uid: int) -> dict:
    row = await s.one(c, "SELECT quota_bytes FROM ws_user_quota WHERE user_id = :u", u=uid)
    dflt = await default_quota()
    return {"quota_bytes": int(row["quota_bytes"]) if row else dflt, "custom": bool(row), "default_bytes": dflt}


async def used_by(s, c, uid: int) -> int:
    lib = int(await s.scalar(c, "SELECT COALESCE(SUM(stored_bytes), 0) FROM ws_items WHERE created_by = :u", u=uid))
    chat = int(await s.scalar(c, "SELECT COALESCE(SUM(stored_bytes), 0) FROM ws_chat_files WHERE uploader_id = :u", u=uid))   # files sent in chats count too
    return lib + chat


def _fmt(n: int) -> str:
    return f"{n / 1073741824:.2f} GB" if n >= 1073741824 else f"{n / MB:.1f} MB"


async def check(s, c, uid: int, adding: int) -> None:
    q = await quota_of(s, c, uid)
    used = await used_by(s, c, uid)
    if used + adding > q["quota_bytes"]:
        raise WsError(413, f"Storage full: you are using {_fmt(used)} of your {_fmt(q['quota_bytes'])}. "
                           f"Delete some shared files in Team > Library (or ask an administrator for more space) to continue.")


@router.get("/storage")
async def my_storage(user=Depends(get_current_user)):
    s = _api.S()
    async with s.engine.connect() as c:
        q = await quota_of(s, c, user["user_id"])
        used = await used_by(s, c, user["user_id"])
        by_group = await s.all(c, "SELECT g.id AS group_id, g.name, COALESCE(SUM(i.stored_bytes), 0) AS bytes, COUNT(*) AS items FROM ws_items i JOIN ws_groups g ON g.id = i.group_id "
                                  "WHERE i.created_by = :u GROUP BY g.id, g.name ORDER BY bytes DESC LIMIT 50", u=user["user_id"])
    return {**q, "used_bytes": used, "free_bytes": max(0, q["quota_bytes"] - used), "percent": round(100 * used / q["quota_bytes"], 1) if q["quota_bytes"] else 100.0, "by_group": by_group}


@router.get("/storage/users")
async def all_storage(user=Depends(get_current_user)):
    if not is_platform_admin(user):
        raise WsError(403, "Administrators only")
    s = _api.S()
    async with s.engine.connect() as c:
        dflt = await default_quota()
        rows = await s.all(c, "SELECT u.id AS user_id, u.username, COALESCE(SUM(i.stored_bytes), 0) AS used_bytes, COUNT(i.id) AS items, q.quota_bytes "
                              "FROM users u LEFT JOIN ws_items i ON i.created_by = u.id LEFT JOIN ws_user_quota q ON q.user_id = u.id "
                              "WHERE COALESCE(u.is_active, TRUE) GROUP BY u.id, u.username, q.quota_bytes ORDER BY used_bytes DESC, u.username LIMIT 1000")
    for r in rows:
        r["custom"] = r["quota_bytes"] is not None
        r["quota_bytes"] = int(r["quota_bytes"]) if r["quota_bytes"] is not None else dflt
        r["percent"] = round(100 * r["used_bytes"] / r["quota_bytes"], 1) if r["quota_bytes"] else 100.0
    return {"default_bytes": dflt, "items": rows}


class QuotaIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    quota_mb: Optional[int] = Field(None, ge=0, le=10_000_000)      # null = back to the default


@router.put("/storage/users/{uid}")
async def set_quota(uid: int, body: QuotaIn, user=Depends(get_current_user)):
    if not is_platform_admin(user):
        raise WsError(403, "Administrators only")
    s = _api.S()
    async with s.tx() as c:
        if not await s.scalar(c, "SELECT EXISTS (SELECT 1 FROM users WHERE id = :u)", u=uid):
            raise WsError(404, "User not found")
        if body.quota_mb is None:
            await s.ex(c, "DELETE FROM ws_user_quota WHERE user_id = :u", u=uid)
        else:
            await s.ex(c, "INSERT INTO ws_user_quota (user_id, quota_bytes, set_by, updated_at) VALUES (:u, :b, :by, NOW()) "
                          "ON CONFLICT (user_id) DO UPDATE SET quota_bytes = :b, set_by = :by, updated_at = NOW()", u=uid, b=body.quota_mb * MB, by=user["username"])
        await s.audit(c, user, "quota.set", None, "user", uid, {"quota_mb": body.quota_mb})
        q = await quota_of(s, c, uid)
        return {"user_id": uid, **q}
