"""Live notice to every other administrator when something global changes (System Configuration, ...).

Delivery: WebSocket push {type:"admin_event"} to each connected admin (through workspace.chat.push = Redis pub/sub, so admins on
other backends get it too) + a row in their Team notifications (bell). The frontend refetches the affected data on receipt, so the
other admin sees the new values without reloading. Never raises: a notification problem must not fail the change itself.
"""
import logging
from typing import Iterable, Optional

from sqlalchemy import text

logger = logging.getLogger(__name__)


async def notify_admins(engine, actor: dict, topic: str, summary: str, keys: Optional[Iterable[str]] = None, push=None) -> int:
    try:
        async with engine.begin() as c:
            rows = (await c.execute(text("SELECT id FROM users WHERE role = 'admin' AND is_active"))).all()
            ids = [r[0] for r in rows if r[0] != actor["user_id"]]
            if not ids:
                return 0
            gid = (await c.execute(text("SELECT id FROM ws_groups WHERE kind = 'admins'"))).scalar()
            if gid is not None:
                await c.execute(text("INSERT INTO ws_notifications (user_id, group_id, kind, ref_type, actor_name, text) VALUES (:u, :g, 'system', 'system', :a, :t)"),
                                [dict(u=i, g=gid, a=actor["username"], t=summary[:300]) for i in ids])
        if push is not None:
            await push(ids, {"type": "admin_event", "topic": topic, "keys": sorted(keys or []), "by": actor["username"], "summary": summary})
        return len(ids)
    except Exception:
        logger.warning("admin notification failed (%s)", topic, exc_info=True)
        return 0
