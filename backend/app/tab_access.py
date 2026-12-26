"""Which main tabs each person may use, set by an administrator (Admin Panel > User Management > Tabs).

A person has every tab unless an administrator turned some off for them. Administrators always have every tab (nobody can lock
the administrators out), and at least one tab always stays on. A tab that is off is not offered in the app AND its requests
are refused by the server (TabGuard below): the server knows which part of the API belongs to which tab (ROUTES), so a tab
that is off cannot be used by typing its address or calling its API directly either. Parts that several tabs share (your own
profile and the avatars, finding a colleague by name) stay available. What a person may do inside a tab they have stays
governed by the role and the per-feature rights (group roles, ...).

Stored in Postgres (user_tab_access), created on first use like the other small feature tables.
"""
from __future__ import annotations

import json
import logging
import time
from typing import Dict, List, Optional

from sqlalchemy import text

logger = logging.getLogger(__name__)

# Tabs an administrator can turn off for one person. Home is always on (it is where people land); Monitoring, Configuration
# and the Admin Panel are administrators-only anyway. A product adds its own tab ids to PRODUCT_TABS (the same ids as in
# frontend-src/src/app/product.tsx) and the API prefixes of those tabs to PRODUCT_ROUTES.
PRODUCT_TABS: List[str] = []
TABS: List[str] = [*PRODUCT_TABS, "team", "logs"]
LABELS: Dict[str, str] = {"team": "Team Workspace", "logs": "Logs"}

# Which API belongs to which tab: (path prefix, tab or None for shared, methods or None for every method). The first match
# wins, so the shared exceptions come first.
PRODUCT_ROUTES: List[tuple] = []
ROUTES: List[tuple] = [
    ("/api/workspace/profile", None, None),       # your own profile: the top bar shows your name and picture on every tab
    ("/api/workspace/profiles", None, None),      # other people's names and pictures (chat, share dialogs, lists)
    ("/api/workspace/users", None, None),         # finding a colleague by name (share dialogs everywhere)
    *PRODUCT_ROUTES,
    ("/api/workspace", "team", None),
    ("/api/logs", "logs", None),
]


def tab_of(method: str, path: str) -> Optional[str]:
    """The tab a request belongs to, or None when it is shared or not tied to a tab."""
    for prefix, tab, methods in ROUTES:
        if path == prefix or path.startswith(prefix + "/"):
            if tab is None:
                return None
            return tab if methods is None or method in methods else None
    return None

_DDL = """CREATE TABLE IF NOT EXISTS user_tab_access (
    user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    hidden JSONB NOT NULL DEFAULT '[]'::jsonb,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_by TEXT NOT NULL DEFAULT '')"""
_ready = False


def _session():
    from database import AsyncSessionLocal
    return AsyncSessionLocal()


async def ensure() -> None:
    global _ready
    if _ready:
        return
    async with _session() as db:
        await db.execute(text(_DDL))
        await db.commit()
    _ready = True


def clean(hidden) -> List[str]:
    """Only known tabs, each once, in the app's order; never every tab (the last one stays visible)."""
    want = {str(x) for x in (hidden or [])}
    out = [t for t in TABS if t in want]
    if len(out) >= len(TABS):
        raise ValueError("At least one tab must stay visible")
    return out


_cache: Dict[int, tuple] = {}             # user id -> (tabs off, monotonic expiry); a change made on another backend applies within CACHE_S
CACHE_S = 5.0


async def hidden_for(user_id: int, role: str = "user") -> List[str]:
    if role == "admin":
        return []
    hit = _cache.get(int(user_id))
    if hit and hit[1] > time.monotonic():
        return hit[0]
    try:
        await ensure()
        async with _session() as db:
            v = (await db.execute(text("SELECT hidden FROM user_tab_access WHERE user_id = :u"), {"u": user_id})).scalar()
    except Exception:
        logger.exception("tab access: read failed (every tab shown)")
        return []
    if isinstance(v, str):
        v = json.loads(v)
    out = [t for t in (v or []) if t in TABS]
    _cache[int(user_id)] = (out, time.monotonic() + CACHE_S)
    return out


async def all_hidden() -> Dict[int, List[str]]:
    await ensure()
    async with _session() as db:
        rows = (await db.execute(text("SELECT user_id, hidden FROM user_tab_access"))).all()
    out = {}
    for uid, v in rows:
        if isinstance(v, str):
            v = json.loads(v)
        out[int(uid)] = [t for t in (v or []) if t in TABS]
    return out


async def set_hidden(user_id: int, hidden: List[str], by: str) -> List[str]:
    h = clean(hidden)
    await ensure()
    async with _session() as db:
        await db.execute(text(
            "INSERT INTO user_tab_access (user_id, hidden, updated_at, updated_by) VALUES (:u, CAST(:h AS JSONB), now(), :b) "
            "ON CONFLICT (user_id) DO UPDATE SET hidden = EXCLUDED.hidden, updated_at = now(), updated_by = EXCLUDED.updated_by"),
            {"u": user_id, "h": json.dumps(h), "b": by[:50]})
        await db.commit()
    _cache.pop(int(user_id), None)
    return h


class TabGuard:
    """Pure ASGI: refuses (403) an API request that belongs to a tab an administrator turned off for the signed-in person.
    Requests without a valid session pass through untouched (the endpoint itself answers 401). When the check itself fails
    (Redis or the database not answering) the request is let through: the tab setting decides what a person is offered, the
    role and the per-feature rights still decide what they may do."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not scope["path"].startswith("/api/"):
            return await self.app(scope, receive, send)
        tab = tab_of(scope["method"], scope["path"])
        if tab is not None:
            try:
                blocked = await self._blocked(scope, tab)
            except Exception:
                logger.debug("tab guard: check failed (request allowed)", exc_info=True)
                blocked = False
            if blocked:
                body = json.dumps({"detail": f"The {LABELS.get(tab, tab)} tab is turned off for your account. Ask an administrator "
                                             f"(Admin Panel > User Management > Tabs) if you need it.",
                                   "code": "tab_off", "tab": tab}).encode()
                await send({"type": "http.response.start", "status": 403,
                            "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode()),
                                        (b"cache-control", b"no-store")]})
                await send({"type": "http.response.body", "body": body})
                return
        return await self.app(scope, receive, send)

    @staticmethod
    async def _blocked(scope, tab: str) -> bool:
        token = None
        for k, v in scope.get("headers") or []:
            if k == b"authorization":
                parts = v.decode("latin-1").split(None, 1)
                if len(parts) == 2 and parts[0].lower() == "bearer":
                    token = parts[1].strip()
                break
        if not token:
            return False
        from auth import ctl
        c = ctl()
        if c is None:
            return False
        raw = await c.get(f"session:{token}")
        if not raw:
            return False
        sess = json.loads(raw)
        if sess.get("role") == "admin" or sess.get("user_id") is None:
            return False
        return tab in await hidden_for(int(sess["user_id"]), sess.get("role") or "user")
