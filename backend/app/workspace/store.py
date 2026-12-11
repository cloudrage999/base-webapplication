"""Postgres persistence + shared helpers for Team Workspace (plain SQL through the app's async engine).
Every mutation runs in ONE transaction together with its audit row, activity row and notifications."""
from __future__ import annotations

import json
import logging
import os
import re
from contextlib import asynccontextmanager
from typing import Any, Dict, Iterable, List, Optional

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

logger = logging.getLogger(__name__)
_SCHEMA = os.path.join(os.path.dirname(__file__), "schema.sql")

ROLES = ["Viewer", "Analyst", "Tester", "Maintainer", "Admin"]
RANK = {r: i for i, r in enumerate(ROLES)}
# minimum role per capability (platform admins count as Admin everywhere)
NEED = {"read": "Viewer", "comment": "Analyst", "task": "Analyst", "share": "Tester", "manage": "Maintainer", "admin": "Admin"}

MENTION_RE = re.compile(r"(?<![\w@])@([A-Za-z0-9_.\-]{1,50})")
MAX_MENTIONS = 20


class WsError(Exception):
    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status, self.detail = status, detail


def js(v: Any) -> str:
    return json.dumps(v, default=str)


def _row(r) -> Dict[str, Any]:
    d = dict(r._mapping)
    for k in ("evidence", "mentions", "detail", "meta", "payload"):
        if isinstance(d.get(k), str):
            d[k] = json.loads(d[k])
    return d


def is_platform_admin(user: dict) -> bool:
    return user.get("role") == "admin"


class Store:
    def __init__(self, engine: AsyncEngine):
        self.engine = engine

    async def ensure_schema(self) -> None:
        with open(_SCHEMA, encoding="utf-8") as f:
            sql = f.read()
        stmts = [s.strip() for s in sql.split("\n-- GO\n") if s.strip()]
        async with self.engine.begin() as c:
            await c.execute(text("SELECT pg_advisory_xact_lock(7731002)"))   # several backends start at once
            for s in stmts:
                await c.execute(text(s))

    @asynccontextmanager
    async def tx(self):
        async with self.engine.begin() as c:
            yield c

    # ---- tiny query helpers (take the connection) ------------------------------------------------------
    @staticmethod
    async def all(c, sql: str, **p) -> List[Dict[str, Any]]:
        return [_row(r) for r in (await c.execute(text(sql), p)).all()]

    @staticmethod
    async def one(c, sql: str, **p) -> Optional[Dict[str, Any]]:
        r = (await c.execute(text(sql), p)).first()
        return _row(r) if r is not None else None

    @staticmethod
    async def ex(c, sql: str, **p) -> int:
        return (await c.execute(text(sql), p)).rowcount

    @staticmethod
    async def scalar(c, sql: str, **p):
        return (await c.execute(text(sql), p)).scalar()

    # ---- permissions -----------------------------------------------------------------------------------
    async def group_ctx(self, c, user: dict, gid: int, need: str = "read") -> Dict[str, Any]:
        """Group + the caller's effective role.  Non-members get 404 (the group's existence is not revealed),
        members with too low a role get 403.  Platform admins act as group Admin everywhere."""
        g = await self.one(c, "SELECT * FROM ws_groups WHERE id = :g", g=gid)
        m = await self.one(c, "SELECT role FROM ws_members WHERE group_id = :g AND user_id = :u", g=gid, u=user["user_id"]) if g else None
        plat = is_platform_admin(user)
        if g is None or (m is None and not plat):
            raise WsError(404, "Group not found")
        role = "Admin" if plat else m["role"]
        if RANK[role] < RANK[NEED[need]]:
            raise WsError(403, f"Requires the {NEED[need]} role or higher in this group (you are {role})")
        return {"group": g, "role": role, "rank": RANK[role], "member_role": m["role"] if m else None, "platform": plat}

    # ---- side effects of a mutation ----------------------------------------------------------------------
    async def audit(self, c, user: dict, action: str, group_id: Optional[int], ref_type: Optional[str] = None,
                    ref_id: Any = None, detail: Optional[dict] = None) -> None:
        await self.ex(c, "INSERT INTO ws_audit (actor_id, actor_name, action, group_id, ref_type, ref_id, detail) "
                         "VALUES (:a, :n, :act, :g, :rt, :ri, CAST(:d AS JSONB))",
                      a=user["user_id"], n=user.get("username"), act=action, g=group_id, rt=ref_type,
                      ri=None if ref_id is None else str(ref_id), d=js(detail or {}))

    async def activity(self, c, user: dict, group_id: int, verb: str, ref_type: Optional[str], ref_id: Optional[int], summary: str) -> None:
        await self.ex(c, "INSERT INTO ws_activity (group_id, actor_id, actor_name, verb, ref_type, ref_id, summary) VALUES (:g, :a, :n, :v, :rt, :ri, :s)",
                      g=group_id, a=user["user_id"], n=user.get("username"), v=verb, rt=ref_type, ri=ref_id, s=summary[:300])

    async def notify(self, c, user: dict, user_ids: Iterable[int], kind: str, group_id: int, ref_type: str, ref_id: int, msg: str) -> int:
        """Notify current members of the group (never the actor)."""
        ids = sorted({int(i) for i in user_ids if i is not None and int(i) != user["user_id"]})
        if not ids:
            return 0
        ids = [r["user_id"] for r in await self.all(c, "SELECT user_id FROM ws_members WHERE group_id = :g AND user_id = ANY(:ids)", g=group_id, ids=ids)]
        if not ids:
            return 0
        await c.execute(text("INSERT INTO ws_notifications (user_id, group_id, kind, ref_type, ref_id, actor_name, text) VALUES (:u, :g, :k, :rt, :ri, :an, :t)"),
                        [dict(u=i, g=group_id, k=kind, rt=ref_type, ri=ref_id, an=user.get("username"), t=msg[:300]) for i in ids])
        return len(ids)

    async def resolve_mentions(self, c, group_id: int, body: str) -> List[Dict[str, Any]]:
        """@name tokens that are members of the group (case-insensitive); everything else stays plain text."""
        names = list({m.lower() for m in MENTION_RE.findall(body)})[:MAX_MENTIONS]
        if not names:
            return []
        return await self.all(c, "SELECT user_id, username FROM ws_members WHERE group_id = :g AND lower(username) = ANY(:n) ORDER BY username", g=group_id, n=names)

    async def lookup_user(self, c, username: str) -> Optional[Dict[str, Any]]:
        return await self.one(c, "SELECT id AS user_id, username FROM users WHERE lower(username) = lower(:u) AND COALESCE(is_active, TRUE)", u=username)


def disposition(kind: str, name: str) -> str:
    """Content-Disposition that survives non-ASCII names (Persian titles): ASCII fallback plus RFC 5987 filename*.
    Quotes, backslashes and control characters can never reach the header."""
    from urllib.parse import quote
    import re as _re
    ascii_name = _re.sub(r"[^A-Za-z0-9._-]+", "_", name).strip("_") or "download"
    return f"{kind}; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(name, safe='')}"
