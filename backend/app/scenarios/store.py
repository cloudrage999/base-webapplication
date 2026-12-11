"""Postgres persistence for Design Scenarios (plain SQL through the app's async engine)."""
from __future__ import annotations

import json
import logging
import os
import zlib
from typing import Any, AsyncIterator, Dict, List, Optional, Sequence

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

logger = logging.getLogger(__name__)

_SCHEMA = os.path.join(os.path.dirname(__file__), "schema.sql")
_JSON_COLS = {"draft", "spec", "options", "blocks", "env", "summary", "rule_results", "verdict", "known_issue", "suite", "results", "timeline", "tl_stats", "items", "manual"}


def _row(r) -> Dict[str, Any]:
    d = dict(r._mapping)
    for k in _JSON_COLS & d.keys():
        if isinstance(d[k], str):
            d[k] = json.loads(d[k])
    return d


def _js(v) -> Optional[str]:
    return None if v is None else json.dumps(v, default=str)


class DuplicateScenarioName(Exception):
    pass


# Columns added after the first release. They are applied from code as well as from schema.sql, so a database whose schema file is older than
# the code (an update that did not carry schema.sql along) repairs itself instead of failing with "column ... does not exist".
_COLUMN_MIGRATIONS = [
    "ALTER TABLE scn_runs ADD COLUMN IF NOT EXISTS name VARCHAR(160) NOT NULL DEFAULT ''",
    "ALTER TABLE scn_runs ADD COLUMN IF NOT EXISTS description TEXT NOT NULL DEFAULT ''",
    "ALTER TABLE scn_runs ADD COLUMN IF NOT EXISTS kind VARCHAR(12) NOT NULL DEFAULT 'run'",
    "ALTER TABLE scn_runs ADD COLUMN IF NOT EXISTS timeline JSONB",
    "ALTER TABLE scn_runs ADD COLUMN IF NOT EXISTS manual JSONB",
    "ALTER TABLE scn_runs ADD COLUMN IF NOT EXISTS repeat_group VARCHAR(36)",
    "ALTER TABLE scn_runs ADD COLUMN IF NOT EXISTS base_run_id VARCHAR(36)",
    "ALTER TABLE scn_scenarios ADD COLUMN IF NOT EXISTS base_run_id VARCHAR(36)",
    "CREATE INDEX IF NOT EXISTS scn_runs_repeat_idx ON scn_runs (repeat_group)",
    "CREATE INDEX IF NOT EXISTS scn_runs_base_idx ON scn_runs (base_run_id)",
]


def _missing_column(e: Exception) -> bool:
    m = str(e).lower()
    return "does not exist" in m and ("column" in m or "undefinedcolumn" in m)


class Store:
    def __init__(self, engine: AsyncEngine):
        self.engine = engine
        self._healed = False

    async def heal_columns(self) -> None:
        async with self.engine.begin() as c:
            await c.execute(text("SELECT pg_advisory_xact_lock(7731001)"))
            for s in _COLUMN_MIGRATIONS:
                await c.execute(text(s))
        logger.warning("Design Scenarios: missing database columns were added")

    async def ensure_schema(self) -> None:
        with open(_SCHEMA, encoding="utf-8") as f:
            sql = f.read()
        stmts = [s.strip() for s in sql.split(";\n") if s.strip() and not all(l.startswith("--") for l in s.strip().splitlines())]
        async with self.engine.begin() as c:
            await c.execute(text("SELECT pg_advisory_xact_lock(7731001)"))   # several backends start at once
            for s in stmts:
                await c.execute(text(s))
            for s in _COLUMN_MIGRATIONS:
                await c.execute(text(s))

    async def _all(self, sql: str, **p) -> List[Dict[str, Any]]:
        try:
            async with self.engine.connect() as c:
                return [_row(r) for r in (await c.execute(text(sql), p)).all()]
        except Exception as e:
            if self._healed or not _missing_column(e):
                raise
            self._healed = True
            await self.heal_columns()
            async with self.engine.connect() as c:
                return [_row(r) for r in (await c.execute(text(sql), p)).all()]

    async def _one(self, sql: str, **p) -> Optional[Dict[str, Any]]:
        rows = await self._all(sql, **p)
        return rows[0] if rows else None

    async def _exec(self, sql: str, **p) -> int:
        try:
            async with self.engine.begin() as c:
                return (await c.execute(text(sql), p)).rowcount
        except Exception as e:
            if self._healed or not _missing_column(e):
                raise
            self._healed = True
            await self.heal_columns()
            async with self.engine.begin() as c:
                return (await c.execute(text(sql), p)).rowcount

    # ---- scenarios ------------------------------------------------------------------------------------
    async def list_scenarios(self, user_id: int, is_admin: bool) -> List[dict]:
        where = "" if is_admin else "AND (s.owner_id = :u OR s.shared)"
        return await self._all(f"""
            SELECT s.id, s.owner_id, s.owner_name, s.name, s.description, s.shared, s.current_version, s.base_run_id, s.updated_at, s.created_at,
                   (SELECT order_count FROM scn_versions v WHERE v.scenario_id = s.id AND v.version = s.current_version) AS order_count,
                   (SELECT COUNT(*) FROM scn_runs r WHERE r.scenario_id = s.id) AS runs,
                   (SELECT b.id FROM scn_baselines b WHERE b.scenario_id = s.id AND b.active ORDER BY b.approved_at DESC LIMIT 1) AS baseline_id,
                   (SELECT b.version FROM scn_baselines b WHERE b.scenario_id = s.id AND b.active ORDER BY b.approved_at DESC LIMIT 1) AS baseline_version,
                   (SELECT b.certified FROM scn_baselines b WHERE b.scenario_id = s.id AND b.active ORDER BY b.approved_at DESC LIMIT 1) AS baseline_certified,
                   (SELECT r.verdict FROM scn_runs r WHERE r.scenario_id = s.id AND r.status = 'done' ORDER BY r.started_at DESC LIMIT 1) AS last_verdict
            FROM scn_scenarios s WHERE NOT s.archived {where} ORDER BY s.updated_at DESC""", u=user_id)

    async def get_scenario(self, sid: int) -> Optional[dict]:
        return await self._one("SELECT * FROM scn_scenarios WHERE id = :i", i=sid)

    async def create_scenario(self, owner_id: int, owner_name: str, name: str, description: str = "") -> dict:
        """Raises DuplicateScenarioName when the owner already has a scenario of that name -- whatever the unique index is called
        (a database created by an older schema has an auto-generated name such as scn_scenarios_owner_id_name_key, which the old
        string match on 'scn_scenarios_owner_name_unique' missed, so Finish recording failed with the raw index error)."""
        try:
            async with self.engine.begin() as c:
                r = (await c.execute(text("""INSERT INTO scn_scenarios (owner_id, owner_name, name, description)
                    VALUES (:o, :n, :name, :d) RETURNING *"""), dict(o=owner_id, n=owner_name, name=name, d=description))).first()
        except Exception as e:
            msg = str(e).lower()
            if ("duplicate key" in msg or "unique" in msg) and "scn_scenarios" in msg:
                raise DuplicateScenarioName(name) from e
            raise
        return _row(r)

    async def update_scenario(self, sid: int, **fields) -> None:
        allowed = {"name", "description", "shared", "archived", "draft", "base_run_id"}
        sets, p = [], {"i": sid}
        for k, v in fields.items():
            if k not in allowed:
                raise ValueError(k)
            sets.append(f"{k} = CAST(:{k} AS JSONB)" if k == "draft" else f"{k} = :{k}")
            p[k] = _js(v) if k == "draft" else v
        if sets:
            await self._exec(f"UPDATE scn_scenarios SET {', '.join(sets)}, updated_at = NOW() WHERE id = :i", **p)

    async def delete_scenario(self, sid: int) -> None:
        # baselines reference runs without cascade on purpose (a baseline must never lose its evidence silently)
        await self._exec("DELETE FROM scn_baselines WHERE scenario_id = :i", i=sid)
        await self._exec("DELETE FROM scn_scenarios WHERE id = :i", i=sid)

    # ---- versions -------------------------------------------------------------------------------------
    async def add_version(self, sid: int, spec: dict, orders: Optional[Sequence[str]], order_count: int, spec_hash: str,
                          orders_hash: str, note: str, user: str) -> int:
        blob = zlib.compress("\n".join(orders).encode("latin-1", "replace"), 3) if orders is not None else None
        async with self.engine.begin() as c:
            await c.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": 7731100 + sid})
            cur = (await c.execute(text("SELECT current_version FROM scn_scenarios WHERE id = :i FOR UPDATE"), {"i": sid})).scalar_one()
            v = cur + 1
            ofrom = None
            if blob is None:
                holder = (await c.execute(text("SELECT COALESCE(orders_from, version) FROM scn_versions WHERE scenario_id = :i AND version = :v"),
                                          {"i": sid, "v": cur})).scalar()
                if holder is None:
                    raise ValueError("a first version needs orders")
                ofrom = holder
            await c.execute(text("""INSERT INTO scn_versions (scenario_id, version, spec, orders_blob, orders_from, order_count, spec_hash, orders_hash, note, created_by)
                VALUES (:i, :v, CAST(:spec AS JSONB), :blob, :ofrom, :n, :sh, :oh, :note, :by)"""),
                dict(i=sid, v=v, spec=_js(spec), blob=blob, ofrom=ofrom, n=order_count, sh=spec_hash, oh=orders_hash, note=note, by=user))
            await c.execute(text("UPDATE scn_scenarios SET current_version = :v, updated_at = NOW() WHERE id = :i"), {"v": v, "i": sid})
        return v

    async def get_version(self, sid: int, version: int) -> Optional[dict]:
        return await self._one("""SELECT id, scenario_id, version, spec, orders_from, order_count, spec_hash, orders_hash, note, created_by, created_at
                                  FROM scn_versions WHERE scenario_id = :i AND version = :v""", i=sid, v=version)

    async def list_versions(self, sid: int) -> List[dict]:
        return await self._all("""SELECT version, order_count, spec_hash, orders_hash, note, created_by, created_at, orders_from
                                  FROM scn_versions WHERE scenario_id = :i ORDER BY version DESC""", i=sid)

    async def load_orders(self, sid: int, version: int) -> List[str]:
        r = await self._one("""SELECT COALESCE(v.orders_from, v.version) AS holder FROM scn_versions v WHERE scenario_id = :i AND version = :v""", i=sid, v=version)
        if not r:
            raise KeyError("no such version")
        async with self.engine.connect() as c:
            blob = (await c.execute(text("SELECT orders_blob FROM scn_versions WHERE scenario_id = :i AND version = :h"),
                                    {"i": sid, "h": r["holder"]})).scalar_one()
        return zlib.decompress(blob).decode("latin-1").split("\n") if blob else []

    # ---- runs -----------------------------------------------------------------------------------------
    async def create_run(self, run: dict) -> None:
        cols = ["id", "scenario_id", "version", "user_id", "username", "hub_name", "target", "build_label", "purpose",
                "campaign_id", "certify_group", "repeat_group", "status", "phase", "order_count", "expected_total", "options", "env",
                "name", "description", "kind", "base_run_id"]
        vals = ", ".join(f"CAST(:{c} AS JSONB)" if c in _JSON_COLS else f":{c}" for c in cols)
        p = {c: (_js(run.get(c)) if c in _JSON_COLS else run.get(c)) for c in cols}
        p["build_label"] = p["build_label"] or ""
        p["name"] = (p["name"] or "")[:160]
        p["description"] = p["description"] or ""
        p["kind"] = p["kind"] or "run"
        p["phase"] = p["phase"] or ""
        p["order_count"] = p["order_count"] or 0
        await self._exec(f"INSERT INTO scn_runs ({', '.join(cols)}) VALUES ({vals})", **p)

    async def update_run(self, run_id: str, **fields) -> None:
        allowed = {"status", "phase", "error", "sent", "responses", "expected_total", "blocks", "env", "summary", "rule_results",
                   "verdict", "evidence_bytes", "evidence_chunks", "finished_at", "build_label", "order_count", "timeline", "name", "description", "manual", "base_run_id"}
        sets, p = [], {"i": run_id}
        for k, v in fields.items():
            if k not in allowed:
                raise ValueError(k)
            if k == "finished_at":
                sets.append("finished_at = NOW()")
                continue
            sets.append(f"{k} = CAST(:{k} AS JSONB)" if k in _JSON_COLS else f"{k} = :{k}")
            p[k] = _js(v) if k in _JSON_COLS else v
        if sets:
            await self._exec(f"UPDATE scn_runs SET {', '.join(sets)} WHERE id = :i", **p)

    async def get_run(self, run_id: str) -> Optional[dict]:
        return await self._one("SELECT * FROM scn_runs WHERE id = :i", i=run_id)

    async def list_runs(self, sid: Optional[int] = None, campaign_id: Optional[int] = None, limit: int = 50) -> List[dict]:
        w, p = [], {"l": limit}
        if sid is not None:
            w.append("scenario_id = :s"); p["s"] = sid
        if campaign_id is not None:
            w.append("campaign_id = :c"); p["c"] = campaign_id
        return await self._all(f"""SELECT id, scenario_id, version, user_id, username, hub_name, target, build_label, purpose, campaign_id,
            certify_group, status, phase, error, order_count, sent, responses, expected_total, verdict, evidence_bytes, started_at, finished_at,
            name, description, kind, repeat_group, manual, base_run_id, timeline->'stats' AS tl_stats, (options->>'viewdata') AS from_file
            FROM scn_runs {'WHERE ' + ' AND '.join(w) if w else ''} ORDER BY started_at DESC LIMIT :l""", **p)

    async def set_run_times(self, run_id: str, started_epoch: float) -> None:
        await self._exec("UPDATE scn_runs SET started_at = to_timestamp(:t) WHERE id = :i", t=started_epoch, i=run_id)

    async def get_timeline(self, run_id: str) -> Optional[dict]:
        r = await self._one("SELECT timeline FROM scn_runs WHERE id = :i", i=run_id)
        return r["timeline"] if r else None

    async def delete_run(self, run_id: str) -> None:
        await self._exec("UPDATE scn_runs SET base_run_id = NULL WHERE base_run_id = :i", i=run_id)
        await self._exec("UPDATE scn_scenarios SET base_run_id = NULL WHERE base_run_id = :i", i=run_id)
        await self._exec("DELETE FROM scn_runs WHERE id = :i", i=run_id)

    # ---- expected behaviour -------------------------------------------------------------------------
    async def get_expected(self, sid: int, version: int) -> Optional[dict]:
        r = await self._one("SELECT data FROM scn_expected WHERE scenario_id = :s AND version = :v", s=sid, v=version)
        d = r["data"] if r else None
        return json.loads(d) if isinstance(d, str) else d

    async def put_expected(self, sid: int, version: int, data: Optional[dict], by: str) -> None:
        if data is None:
            await self._exec("DELETE FROM scn_expected WHERE scenario_id = :s AND version = :v", s=sid, v=version)
            return
        await self._exec("""INSERT INTO scn_expected (scenario_id, version, data, updated_by) VALUES (:s, :v, CAST(:d AS JSONB), :u)
                            ON CONFLICT (scenario_id, version) DO UPDATE SET data = EXCLUDED.data, updated_by = EXCLUDED.updated_by, updated_at = NOW()""",
                         s=sid, v=version, d=_js(data), u=by)

    async def scenario_facts(self, sid: int) -> dict:
        """Counts and links for the Details dialog."""
        r = await self._one("""SELECT
            (SELECT COUNT(*) FROM scn_versions WHERE scenario_id = :s) AS versions,
            (SELECT COUNT(*) FROM scn_runs WHERE scenario_id = :s) AS runs,
            (SELECT COUNT(*) FROM scn_runs WHERE scenario_id = :s AND status = 'done') AS runs_done,
            (SELECT hub_name FROM scn_runs WHERE scenario_id = :s ORDER BY (kind = 'capture') DESC, started_at ASC LIMIT 1) AS captured_on,
            (SELECT MAX(started_at) FROM scn_runs WHERE scenario_id = :s) AS last_run_at""", s=sid)
        used = await self._all("""SELECT s.id, s.name FROM scn_scenarios s
            WHERE s.id <> :s AND (s.base_run_id IN (SELECT id FROM scn_runs WHERE scenario_id = :s)
               OR s.id IN (SELECT r.scenario_id FROM scn_runs r WHERE r.base_run_id IN (SELECT id FROM scn_runs WHERE scenario_id = :s)))""", s=sid)
        r = dict(r or {})
        r["baseline_for"] = used
        return r

    async def prune_runs(self, sid: int, keep: int) -> int:
        """Keep every baseline's runs plus the newest `keep` runs per scenario."""
        return await self._exec("""DELETE FROM scn_runs WHERE scenario_id = :s AND id NOT IN (
              SELECT run_id FROM scn_baselines WHERE scenario_id = :s UNION SELECT run2_id FROM scn_baselines WHERE scenario_id = :s AND run2_id IS NOT NULL
              UNION (SELECT id FROM scn_runs WHERE scenario_id = :s ORDER BY started_at DESC LIMIT :k))
              AND status IN ('done','error','cancelled')""", s=sid, k=keep)

    # ---- evidence -------------------------------------------------------------------------------------
    async def put_chunk(self, run_id: str, kind: str, seq: int, nrows: int, blob: bytes) -> None:
        await self._exec("""INSERT INTO scn_evidence (run_id, kind, seq, nrows, data) VALUES (:r, :k, :s, :n, :d)
                            ON CONFLICT (run_id, kind, seq) DO UPDATE SET data = EXCLUDED.data, nrows = EXCLUDED.nrows""",
                         r=run_id, k=kind, s=seq, n=nrows, d=blob)

    async def chunk_seqs(self, run_id: str, kind: str) -> List[int]:
        return [r["seq"] for r in await self._all("SELECT seq FROM scn_evidence WHERE run_id = :r AND kind = :k ORDER BY seq", r=run_id, k=kind)]

    async def get_chunk(self, run_id: str, kind: str, seq: int) -> bytes:
        async with self.engine.connect() as c:
            return bytes((await c.execute(text("SELECT data FROM scn_evidence WHERE run_id = :r AND kind = :k AND seq = :s"),
                                          {"r": run_id, "k": kind, "s": seq})).scalar_one())

    async def iter_chunks(self, run_id: str, kind: str = "responses") -> AsyncIterator[bytes]:
        for s in await self.chunk_seqs(run_id, kind):
            yield await self.get_chunk(run_id, kind, s)

    async def delete_evidence(self, run_id: str, kind_prefix: str) -> None:
        await self._exec("DELETE FROM scn_evidence WHERE run_id = :r AND kind LIKE :k", r=run_id, k=kind_prefix + "%")

    # ---- baselines ------------------------------------------------------------------------------------
    async def add_baseline(self, b: dict) -> int:
        async with self.engine.begin() as c:
            await c.execute(text("UPDATE scn_baselines SET active = FALSE WHERE scenario_id = :s AND active"), {"s": b["scenario_id"]})
            r = (await c.execute(text("""INSERT INTO scn_baselines (scenario_id, version, run_id, run2_id, certified, build_label, approved_by,
                    reason, known_issue, policy_hash, summary)
                VALUES (:scenario_id, :version, :run_id, :run2_id, :certified, :build_label, :approved_by, :reason,
                        CAST(:known_issue AS JSONB), :policy_hash, CAST(:summary AS JSONB)) RETURNING id"""),
                {**{k: b.get(k) for k in ("scenario_id", "version", "run_id", "run2_id", "certified", "build_label", "approved_by", "reason", "policy_hash")},
                 "known_issue": _js(b.get("known_issue")), "summary": _js(b.get("summary"))})).scalar_one()
        return r

    async def list_baselines(self, sid: int) -> List[dict]:
        return await self._all("SELECT * FROM scn_baselines WHERE scenario_id = :s ORDER BY approved_at DESC, id DESC", s=sid)

    async def active_baseline(self, sid: int) -> Optional[dict]:
        return await self._one("SELECT * FROM scn_baselines WHERE scenario_id = :s AND active ORDER BY approved_at DESC, id DESC LIMIT 1", s=sid)

    async def get_baseline(self, bid: int) -> Optional[dict]:
        return await self._one("SELECT * FROM scn_baselines WHERE id = :i", i=bid)

    async def retire_baseline(self, bid: int) -> None:
        await self._exec("UPDATE scn_baselines SET active = FALSE WHERE id = :i", i=bid)

    # ---- campaigns ------------------------------------------------------------------------------------
    async def create_campaign(self, c: dict) -> dict:
        async with self.engine.begin() as cn:
            r = (await cn.execute(text("""INSERT INTO scn_campaigns (owner_id, owner_name, name, build_label, hub_name, target, suite, options)
                VALUES (:o, :on, :n, :b, :h, :t, CAST(:suite AS JSONB), CAST(:opt AS JSONB)) RETURNING *"""),
                dict(o=c["owner_id"], on=c["owner_name"], n=c["name"], b=c.get("build_label", ""), h=c.get("hub_name"), t=c.get("target", "hub"),
                     suite=_js(c["suite"]), opt=_js(c.get("options") or {})))).first()
        return _row(r)

    async def update_campaign(self, cid: int, **fields) -> None:
        allowed = {"status", "results", "current_index", "summary", "error", "started_at", "finished_at"}
        sets, p = [], {"i": cid}
        for k, v in fields.items():
            if k not in allowed:
                raise ValueError(k)
            if k in ("started_at", "finished_at"):
                sets.append(f"{k} = NOW()")
                continue
            sets.append(f"{k} = CAST(:{k} AS JSONB)" if k in _JSON_COLS else f"{k} = :{k}")
            p[k] = _js(v) if k in _JSON_COLS else v
        if sets:
            await self._exec(f"UPDATE scn_campaigns SET {', '.join(sets)} WHERE id = :i", **p)

    async def get_campaign(self, cid: int) -> Optional[dict]:
        return await self._one("SELECT * FROM scn_campaigns WHERE id = :i", i=cid)

    async def list_campaigns(self, user_id: int, is_admin: bool, limit: int = 50) -> List[dict]:
        w = "" if is_admin else "WHERE owner_id = :u"
        return await self._all(f"SELECT * FROM scn_campaigns {w} ORDER BY created_at DESC LIMIT :l", u=user_id, l=limit)

    # ---- groups ---------------------------------------------------------------------------------------
    async def list_groups(self, user_id: int, is_admin: bool) -> List[dict]:
        w = "" if is_admin else "WHERE owner_id = :u OR shared"
        return await self._all(f"SELECT * FROM scn_groups {w} ORDER BY updated_at DESC", u=user_id)

    async def get_group(self, gid: int) -> Optional[dict]:
        return await self._one("SELECT * FROM scn_groups WHERE id = :i", i=gid)

    async def create_group(self, owner_id: int, owner_name: str, name: str, description: str, items: list, shared: bool) -> dict:
        async with self.engine.begin() as c:
            r = (await c.execute(text("""INSERT INTO scn_groups (owner_id, owner_name, name, description, items, shared)
                VALUES (:o, :on, :n, :d, CAST(:it AS JSONB), :s) RETURNING *"""),
                dict(o=owner_id, on=owner_name, n=name, d=description, it=_js(items), s=shared))).first()
        return _row(r)

    async def update_group(self, gid: int, **f) -> None:
        sets, p = [], {"i": gid}
        for k in ("name", "description", "items", "shared"):
            if k in f and f[k] is not None:
                sets.append(f"{k} = CAST(:{k} AS JSONB)" if k == "items" else f"{k} = :{k}")
                p[k] = _js(f[k]) if k == "items" else f[k]
        if sets:
            await self._exec(f"UPDATE scn_groups SET {', '.join(sets)}, updated_at = NOW() WHERE id = :i", **p)

    async def delete_group(self, gid: int) -> None:
        await self._exec("DELETE FROM scn_groups WHERE id = :i", i=gid)

    # ---- restart housekeeping -------------------------------------------------------------------------
    async def sweep_interrupted(self, instance: str) -> int:
        n = await self._exec("""UPDATE scn_runs SET status = 'error', phase = 'error', finished_at = NOW(),
                error = 'Interrupted: the backend restarted while this run was in progress'
              WHERE status IN ('queued','running') AND options->>'instance' = :i""", i=instance)
        m = await self._exec("""UPDATE scn_campaigns SET status = 'error', finished_at = NOW(),
                error = 'Interrupted: the backend restarted while this campaign was in progress'
              WHERE status IN ('queued','running','awaiting_reset') AND options->>'instance' = :i""", i=instance)
        return n + m
