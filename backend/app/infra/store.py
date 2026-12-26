"""Postgres persistence of the Infrastructure Center: servers, alert rules, alerts, settings. Metrics are NOT stored here (they
live in Redis rings and in Prometheus); this is only configuration and alert history, a few rows per server."""
from __future__ import annotations

import json
from typing import Any, Dict, List, Optional

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

LOCK = 7731091
SCHEMA = [
    """CREATE TABLE IF NOT EXISTS infra_servers (
        id SERIAL PRIMARY KEY,
        name VARCHAR(80) NOT NULL,
        transport VARCHAR(10) NOT NULL DEFAULT 'ssh',
        host VARCHAR(255) NOT NULL DEFAULT '',
        port INTEGER NOT NULL DEFAULT 22,
        username VARCHAR(64) NOT NULL DEFAULT '',
        auth VARCHAR(10) NOT NULL DEFAULT 'password',
        secret TEXT NOT NULL DEFAULT '',
        key_secret TEXT NOT NULL DEFAULT '',
        passphrase_secret TEXT NOT NULL DEFAULT '',
        profile VARCHAR(10) NOT NULL DEFAULT 'modern',
        host_key VARCHAR(120) NOT NULL DEFAULT '',
        host_key_alg VARCHAR(40) NOT NULL DEFAULT '',
        jump_id INTEGER NULL,
        interval_s INTEGER NOT NULL DEFAULT 15,
        enabled BOOLEAN NOT NULL DEFAULT TRUE,
        tags JSONB NOT NULL DEFAULT '[]'::jsonb,
        notes VARCHAR(500) NOT NULL DEFAULT '',
        inventory JSONB NOT NULL DEFAULT '{}'::jsonb,
        log_paths JSONB NOT NULL DEFAULT '[]'::jsonb,
        created_by INTEGER NULL,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now())""",
    "CREATE UNIQUE INDEX IF NOT EXISTS infra_servers_name ON infra_servers (lower(name))",
    """CREATE TABLE IF NOT EXISTS infra_alert_rules (
        id SERIAL PRIMARY KEY,
        metric VARCHAR(40) NOT NULL,
        op VARCHAR(2) NOT NULL DEFAULT '>',
        threshold DOUBLE PRECISION NOT NULL,
        for_s INTEGER NOT NULL DEFAULT 60,
        severity VARCHAR(10) NOT NULL DEFAULT 'warning',
        server_id INTEGER NULL REFERENCES infra_servers(id) ON DELETE CASCADE,
        enabled BOOLEAN NOT NULL DEFAULT TRUE)""",
    """CREATE TABLE IF NOT EXISTS infra_alerts (
        id BIGSERIAL PRIMARY KEY,
        rule_id INTEGER NULL,
        server_id INTEGER NOT NULL REFERENCES infra_servers(id) ON DELETE CASCADE,
        metric VARCHAR(40) NOT NULL,
        severity VARCHAR(10) NOT NULL,
        message VARCHAR(300) NOT NULL,
        value DOUBLE PRECISION NULL,
        state VARCHAR(10) NOT NULL DEFAULT 'firing',
        started_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        resolved_at TIMESTAMPTZ NULL,
        acked_by VARCHAR(64) NULL,
        acked_at TIMESTAMPTZ NULL)""",
    "CREATE INDEX IF NOT EXISTS infra_alerts_open ON infra_alerts (server_id) WHERE state = 'firing'",
    "CREATE INDEX IF NOT EXISTS infra_alerts_time ON infra_alerts (started_at DESC)",
    # remote access (Remote Access tab): which protocols a server offers, and who may open which session on it
    "ALTER TABLE infra_servers ADD COLUMN IF NOT EXISTS os_family VARCHAR(10) NOT NULL DEFAULT 'linux'",
    "ALTER TABLE infra_servers ADD COLUMN IF NOT EXISTS monitor BOOLEAN NOT NULL DEFAULT TRUE",
    "ALTER TABLE infra_servers ADD COLUMN IF NOT EXISTS protocols JSONB NOT NULL DEFAULT '[\"ssh\"]'::jsonb",
    "ALTER TABLE infra_servers ADD COLUMN IF NOT EXISTS rdp_port INTEGER NOT NULL DEFAULT 3389",
    "ALTER TABLE infra_servers ADD COLUMN IF NOT EXISTS vnc_port INTEGER NOT NULL DEFAULT 5900",
    "ALTER TABLE infra_servers ADD COLUMN IF NOT EXISTS rdp_domain VARCHAR(64) NOT NULL DEFAULT ''",
    "ALTER TABLE infra_servers ADD COLUMN IF NOT EXISTS rdp_security VARCHAR(8) NOT NULL DEFAULT 'any'",
    "ALTER TABLE infra_servers ADD COLUMN IF NOT EXISTS rdp_ignore_cert BOOLEAN NOT NULL DEFAULT TRUE",
    """CREATE TABLE IF NOT EXISTS infra_grants (
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        server_id INTEGER NOT NULL REFERENCES infra_servers(id) ON DELETE CASCADE,
        protocols JSONB NOT NULL DEFAULT '[]'::jsonb,
        files BOOLEAN NOT NULL DEFAULT FALSE,
        expires_at TIMESTAMPTZ NULL,
        created_by INTEGER NULL,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        PRIMARY KEY (user_id, server_id))""",
    "CREATE INDEX IF NOT EXISTS infra_grants_server ON infra_grants (server_id)",
    # what a desktop grant also allows (both off unless an administrator ticks them). Grants that existed before keep the
    # clipboard they always had; files into a desktop were possible for every desktop grant before, and are not any more.
    "ALTER TABLE infra_grants ADD COLUMN IF NOT EXISTS desktop_files BOOLEAN NOT NULL DEFAULT FALSE",
    "ALTER TABLE infra_grants ADD COLUMN IF NOT EXISTS clipboard BOOLEAN NOT NULL DEFAULT TRUE",
    "ALTER TABLE infra_grants ALTER COLUMN clipboard SET DEFAULT FALSE",
    """CREATE TABLE IF NOT EXISTS infra_user_policy (
        user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
        networks JSONB NOT NULL DEFAULT '[]'::jsonb)""",
    """CREATE TABLE IF NOT EXISTS infra_settings (
        key VARCHAR(40) PRIMARY KEY,
        value JSONB NOT NULL)""",
]

# Built-in alert rules (all servers), created once; an administrator edits or disables them.
DEFAULT_RULES = [
    ("down", ">", 0, 30, "critical"),            # value 1 = unreachable
    ("cpu", ">", 90, 300, "warning"),
    ("mem", ">", 92, 300, "warning"),
    ("disk", ">", 90, 0, "warning"),            # fullest filesystem
    ("disk", ">", 97, 0, "critical"),
    ("inodes", ">", 90, 0, "warning"),
    ("swap", ">", 50, 300, "warning"),
    ("load", ">", 2, 600, "warning"),           # load1 per core
    ("iowait", ">", 30, 300, "warning"),
    ("failed_services", ">", 0, 60, "warning"),
]
DEFAULT_SETTINGS: Dict[str, Any] = {
    "allow_terminal": False,          # remote sessions: SSH terminal, files (SFTP), Windows / VNC desktops; every session audited
    "allowed_networks": [],           # CIDRs every remote-session target must resolve into (empty = no network limit)
    "record_sessions": False,         # keep a recording of desktop sessions (guacd)
    # an open session whose access cannot be checked (database, DNS or Redis not answering) is ended after this many
    # seconds; 0 = at the first failed check. A refusal (grant removed, network no longer allowed) ends it at once anyway.
    "revalidation_grace_s": 30,
    # whether a session may open when its opening cannot be recorded:
    #   strict      only when the event is in the database
    #   durable     when it is in the database or in the local audit spool (replayed into the database later)
    #   best_effort always (the event may be lost; counted in the audit health)
    "audit_policy": "durable",
    "allow_process_control": False,   # send signals to processes
    "allow_service_control": False,   # start / stop / restart services
    "history_hours": 24,
}
METRICS = ("down", "cpu", "mem", "disk", "inodes", "swap", "load", "iowait", "failed_services", "temp")
SECRET_COLS = ("secret", "key_secret", "passphrase_secret")


def row(r) -> Dict[str, Any]:
    d = dict(r._mapping)
    for k in ("tags", "inventory", "value", "log_paths", "protocols", "networks"):
        if isinstance(d.get(k), str):
            try:
                d[k] = json.loads(d[k])
            except ValueError:
                pass
    for k in ("created_at", "updated_at", "started_at", "resolved_at", "acked_at"):
        if d.get(k) is not None and hasattr(d[k], "timestamp"):
            d[k] = d[k].timestamp()
    return d


def public(server: Dict[str, Any]) -> Dict[str, Any]:
    """A server as the browser sees it: never a secret, only whether one is set."""
    out = {k: v for k, v in server.items() if k not in SECRET_COLS}
    out["has_password"] = bool(server.get("secret"))
    out["has_key"] = bool(server.get("key_secret"))
    inv = dict(out.get("inventory") or {})
    inv.pop("users", None)                      # uid -> name map: internal, only for the process table
    out["inventory"] = inv
    return out


class Store:
    def __init__(self, engine: AsyncEngine):
        self.engine = engine

    async def ensure_schema(self) -> None:
        async with self.engine.begin() as c:
            await c.execute(text(f"SELECT pg_advisory_xact_lock({LOCK})"))
            for s in SCHEMA:
                await c.execute(text(s))
            n = (await c.execute(text("SELECT count(*) FROM infra_alert_rules"))).scalar()
            if not n:
                for m, op, th, f, sev in DEFAULT_RULES:
                    await c.execute(text("INSERT INTO infra_alert_rules (metric, op, threshold, for_s, severity) VALUES (:m,:o,:t,:f,:s)"),
                                    dict(m=m, o=op, t=th, f=f, s=sev))

    async def all(self, sql: str, **p) -> List[Dict[str, Any]]:
        async with self.engine.connect() as c:
            return [row(r) for r in (await c.execute(text(sql), p))]

    async def one(self, sql: str, **p) -> Optional[Dict[str, Any]]:
        async with self.engine.connect() as c:
            r = (await c.execute(text(sql), p)).first()
            return row(r) if r else None

    async def exec(self, sql: str, **p) -> Optional[Dict[str, Any]]:
        async with self.engine.begin() as c:
            res = await c.execute(text(sql), p)
            try:
                r = res.first()
            except Exception:
                return None
            return row(r) if r else None

    # ---- servers
    async def servers(self) -> List[Dict[str, Any]]:
        return await self.all("SELECT * FROM infra_servers ORDER BY lower(name)")

    async def server(self, sid: int) -> Optional[Dict[str, Any]]:
        return await self.one("SELECT * FROM infra_servers WHERE id = :i", i=sid)

    async def settings(self) -> Dict[str, Any]:
        out = dict(DEFAULT_SETTINGS)
        for r in await self.all("SELECT key, value FROM infra_settings"):
            if r["key"] in out:
                out[r["key"]] = r["value"]
        return out

    async def set_settings(self, vals: Dict[str, Any]) -> Dict[str, Any]:
        async with self.engine.begin() as c:
            for k, v in vals.items():
                if k in DEFAULT_SETTINGS:
                    await c.execute(text("INSERT INTO infra_settings (key, value) VALUES (:k, CAST(:v AS JSONB)) "
                                         "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value"), dict(k=k, v=json.dumps(v)))
        return await self.settings()

    async def rules(self) -> List[Dict[str, Any]]:
        return await self.all("SELECT * FROM infra_alert_rules ORDER BY metric, threshold")
