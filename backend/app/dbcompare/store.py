"""Postgres persistence for the Database Compare (plain SQL through an async SQLAlchemy engine)."""
from __future__ import annotations

import json
import os
from typing import Any, Dict, List, Optional

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

_SCHEMA = os.path.join(os.path.dirname(__file__), "schema.sql")
_JSON_COLS = {"tags", "params", "last_test", "identity", "meta", "draft", "doc", "config", "progress", "summary", "consistency", "warnings",
              "counts", "checkpoint", "key_json", "columns", "src", "tgt", "value"}
LOCK = 7731090

DEFAULT_POLICIES: Dict[str, Any] = {
    "max_concurrent_runs": 2,          # runs executing at once (all backends together)
    "max_stored_differences": 100000,  # detailed difference rows kept per dataset; counts are always exact
    "fetch_size": 5000,                # rows per database round trip
    "rows_per_bucket": 100000,         # target rows per hash partition (bounds worker memory)
    "max_run_rows": 0,                 # 0 = no limit; otherwise a dataset side reading more rows stops with an error
    "kill_switch": False,              # stops new runs and cancels running ones
    "prod_requires_admin": True,       # runs that read a production connection need an administrator
    "retention_days": 90,              # finished runs older than this are deleted (with their differences)
    "max_attempts": 3,                 # worker crashes / transient errors before a run is failed
    "export_row_limit": 1000000,       # rows per CSV / JSON export
}


def row(r) -> Dict[str, Any]:
    d = dict(r._mapping)
    for k in _JSON_COLS & d.keys():
        if isinstance(d[k], str):
            try:
                d[k] = json.loads(d[k])
            except ValueError:
                pass
    return d


def js(v: Any) -> Optional[str]:
    return None if v is None else json.dumps(v, default=str, separators=(",", ":"))


class Store:
    def __init__(self, engine: AsyncEngine):
        self.engine = engine

    async def ensure_schema(self) -> None:
        with open(_SCHEMA, encoding="utf-8") as f:
            sql = f.read()
        stmts = [s.strip() for s in sql.split(";\n") if s.strip() and not all(l.startswith("--") for l in s.strip().splitlines())]
        async with self.engine.begin() as c:
            await c.execute(text(f"SELECT pg_advisory_xact_lock({LOCK})"))
            for s in stmts:
                await c.execute(text(s))
            # columns added after the first release (a database created by an older version repairs itself)
            for s in ("ALTER TABLE dbc_run_datasets ADD COLUMN IF NOT EXISTS meta JSONB NOT NULL DEFAULT '{}'::jsonb",
                      "ALTER TABLE dbc_run_datasets ADD COLUMN IF NOT EXISTS error_code VARCHAR(40) NOT NULL DEFAULT ''",
                      "ALTER TABLE dbc_run_datasets ADD COLUMN IF NOT EXISTS duration_ms INTEGER NOT NULL DEFAULT 0",
                      "ALTER TABLE dbc_runs ALTER COLUMN status TYPE VARCHAR(32)"):
                await c.execute(text(s))

    async def all(self, sql: str, **p) -> List[Dict[str, Any]]:
        async with self.engine.connect() as c:
            return [row(r) for r in (await c.execute(text(sql), p)).all()]

    async def one(self, sql: str, **p) -> Optional[Dict[str, Any]]:
        rows = await self.all(sql, **p)
        return rows[0] if rows else None

    async def val(self, sql: str, **p) -> Any:
        async with self.engine.connect() as c:
            return (await c.execute(text(sql), p)).scalar()

    async def exec(self, sql: str, **p) -> int:
        async with self.engine.begin() as c:
            return (await c.execute(text(sql), p)).rowcount

    async def returning(self, sql: str, **p) -> Optional[Dict[str, Any]]:
        async with self.engine.begin() as c:
            r = (await c.execute(text(sql), p)).first()
            return row(r) if r is not None else None

    async def many(self, sql: str, rows: List[Dict[str, Any]]) -> None:
        if rows:
            async with self.engine.begin() as c:
                await c.execute(text(sql), rows)

    # ---- policies ----
    async def policies(self) -> Dict[str, Any]:
        out = dict(DEFAULT_POLICIES)
        for r in await self.all("SELECT key, value FROM dbc_policies"):
            if r["key"] in out:
                out[r["key"]] = r["value"]
        return out

    async def event(self, run_id: int, message: str, level: str = "info") -> None:
        await self.exec("INSERT INTO dbc_run_events (run_id, level, message) VALUES (:r, :l, :m)", r=run_id, l=level, m=message[:2000])
