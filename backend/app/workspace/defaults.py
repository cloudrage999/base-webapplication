"""Default Team groups.

* "Administrators"  (kind='admins')  - every active platform admin, as group Admin.  Kept in step with the users table.
Only "Administrators" is a default group.  (Older versions also created a "<user> team" group per user; that is gone: users make
their own groups, Telegram style, and talk to each other directly.  `sync_all` retires the old ones, see `retire_user_groups`.)
The Administrators group cannot be deleted or renamed (the API checks `kind`); its membership is derived from roles.
All functions are idempotent and never raise into the caller: user management must not fail because Team tables are missing.
"""
from __future__ import annotations

import logging
from typing import Optional

from sqlalchemy import text

logger = logging.getLogger(__name__)
ADMINS_NAME = "Administrators"
ADMINS_DESC = "Default group of all platform administrators: configuration changes, operations, hand-overs."
_engine = None


def init(engine) -> None:
    global _engine
    _engine = engine


async def _admins_group(c, actor_id: int = 0, actor_name: str = "system") -> int:
    r = (await c.execute(text("SELECT id FROM ws_groups WHERE kind = 'admins'"))).first()
    if r:
        return r[0]
    r = (await c.execute(text("INSERT INTO ws_groups (name, description, created_by, created_by_name, kind) VALUES (:n, :d, :u, :un, 'admins') "
                              "ON CONFLICT DO NOTHING RETURNING id"), dict(n=ADMINS_NAME, d=ADMINS_DESC, u=actor_id, un=actor_name))).first()
    if r:
        return r[0]
    return (await c.execute(text("SELECT id FROM ws_groups WHERE kind = 'admins'"))).scalar_one()


async def _member(c, gid: int, uid: int, uname: str, role: str, by: Optional[int]) -> None:
    await c.execute(text("INSERT INTO ws_members (group_id, user_id, username, role, added_by) VALUES (:g, :u, :n, :r, :a) "
                         "ON CONFLICT (group_id, user_id) DO UPDATE SET username = EXCLUDED.username"), dict(g=gid, u=uid, n=uname, r=role, a=by))


async def on_user_created(user_id: int, username: str, role: str, creator: Optional[dict] = None) -> None:
    if _engine is None:
        return
    try:
        async with _engine.begin() as c:
            await c.execute(text("SELECT pg_advisory_xact_lock(7731003)"))
            if role == "admin":
                await _member(c, await _admins_group(c, (creator or {}).get("user_id", 0), (creator or {}).get("username", "system")), user_id, username, "Admin", (creator or {}).get("user_id"))
    except Exception:
        logger.warning("default team groups: could not place %s", username, exc_info=True)


async def on_user_changed(user_id: int, username: str, role: str, active: bool, creator: Optional[dict] = None) -> None:
    """Rename / role change / (de)activation: keep names, the Administrators membership and the personal group right."""
    if _engine is None:
        return
    try:
        async with _engine.begin() as c:
            await c.execute(text("SELECT pg_advisory_xact_lock(7731003)"))
            await c.execute(text("UPDATE ws_members SET username = :n WHERE user_id = :u"), dict(n=username, u=user_id))
            aid = await _admins_group(c)
            if role == "admin" and active:
                await _member(c, aid, user_id, username, "Admin", (creator or {}).get("user_id"))
            else:
                await c.execute(text("DELETE FROM ws_members WHERE group_id = :g AND user_id = :u"), dict(g=aid, u=user_id))
    except Exception:
        logger.warning("default team groups: could not update %s", username, exc_info=True)


async def on_user_deleted(user_id: int) -> None:
    if _engine is None:
        return
    try:
        async with _engine.begin() as c:
            await c.execute(text("DELETE FROM ws_members WHERE user_id = :u"), dict(u=user_id))
            await c.execute(text("DELETE FROM ws_chat_files WHERE uploader_id = :u OR channel IN (SELECT 'g:' || id FROM ws_groups WHERE kind = 'user' AND owner_user_id = :u)"), dict(u=user_id))
            await c.execute(text("DELETE FROM ws_groups WHERE kind = 'user' AND owner_user_id = :u"), dict(u=user_id))
            await c.execute(text("DELETE FROM ws_notifications WHERE user_id = :u"), dict(u=user_id))
    except Exception:
        logger.warning("default team groups: cleanup failed for user %s", user_id, exc_info=True)


async def retire_user_groups(c) -> dict:
    """Remove the automatic "<user> team" groups of older versions.  Empty ones (no chat, tasks, threads, shares) are deleted; one that
    holds real work is kept but turned into an ordinary group, so its members can leave it and an Admin can delete it."""
    rows = (await c.execute(text("""
        SELECT g.id,
               (SELECT COUNT(*) FROM ws_chat x WHERE x.channel = 'g:' || g.id) + (SELECT COUNT(*) FROM ws_tasks t WHERE t.group_id = g.id)
             + (SELECT COUNT(*) FROM ws_threads h WHERE h.group_id = g.id) + (SELECT COUNT(*) FROM ws_shares s WHERE s.group_id = g.id) AS n
        FROM ws_groups g WHERE g.kind = 'user'"""))).all()
    gone = kept = 0
    for gid, n in rows:
        if n == 0:
            await c.execute(text("DELETE FROM ws_groups WHERE id = :g"), dict(g=gid)); gone += 1
        else:
            await c.execute(text("UPDATE ws_groups SET kind = 'normal', owner_user_id = NULL WHERE id = :g"), dict(g=gid)); kept += 1
    return {"retired_empty": gone, "kept_as_normal": kept}


async def sync_all() -> dict:
    """Startup (and on demand): the Administrators group, and retire the old per-user groups.
    Several backends start together and other requests touch the same member rows without this function's advisory lock, so
    Postgres can pick this transaction as a deadlock victim; nothing has been committed then, so simply try again."""
    import asyncio
    import random
    for attempt in range(4):
        try:
            return await _sync_all_once()
        except Exception as e:  # noqa: BLE001
            if "deadlock detected" not in str(e).lower() or attempt == 3:
                raise
            await asyncio.sleep(0.2 + random.random() * 0.6)
    return {}


async def _sync_all_once() -> dict:
    if _engine is None:
        return {}
    async with _engine.begin() as c:
        await c.execute(text("SELECT pg_advisory_xact_lock(7731003)"))
        aid = await _admins_group(c)
        rows = (await c.execute(text("SELECT id, username, role, is_active FROM users"))).all()
        admins = {r[0] for r in rows if r[2] == "admin" and r[3]}
        for uid, name, role, active in rows:
            if role == "admin" and active:
                await _member(c, aid, uid, name, "Admin", None)
        await c.execute(text("DELETE FROM ws_members WHERE group_id = :g AND NOT (user_id = ANY(:ids))"), dict(g=aid, ids=sorted(admins) or [0]))
        out = await retire_user_groups(c)
    return {"admins": len(admins), **out}
