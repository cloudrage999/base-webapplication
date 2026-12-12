"""Which main tabs each person sees, set by an administrator (Admin Panel > Tab access).

A person sees every tab unless an administrator hid some for them. Administrators always see every tab (nobody can lock the
administrators out), and at least one tab always stays visible. Tabs are independent: hiding one changes nothing in another
(the data a tab shows comes from its own requests), so a hidden tab is simply not offered. This is about what is shown; what a
person may do inside a tab stays governed by the role and the per-feature rights (Remote Access grants, project roles, ...).

Stored in Postgres (user_tab_access), created on first use like the other small feature tables.
"""
from __future__ import annotations

import json
import logging
from typing import Dict, List

from sqlalchemy import text

logger = logging.getLogger(__name__)

# the main tabs a person can be given or not (Monitoring and Admin Panel are administrators' tabs anyway)
# Tabs an administrator can hide from one person. Home is always shown (it is where people land); Monitoring, Configuration
# and the Admin Panel are administrators-only anyway. A product adds its own tab ids to PRODUCT_TABS (the same ids as in
# frontend-src/src/app/product.tsx).
PRODUCT_TABS: List[str] = []
TABS: List[str] = [*PRODUCT_TABS, "team", "logs"]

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


async def hidden_for(user_id: int, role: str = "user") -> List[str]:
    if role == "admin":
        return []
    try:
        await ensure()
        async with _session() as db:
            v = (await db.execute(text("SELECT hidden FROM user_tab_access WHERE user_id = :u"), {"u": user_id})).scalar()
    except Exception:
        logger.exception("tab access: read failed (every tab shown)")
        return []
    if isinstance(v, str):
        v = json.loads(v)
    return [t for t in (v or []) if t in TABS]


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
    return h
