"""Database adapters for Database Compare: PostgreSQL (asyncpg) and Oracle (python-oracledb, Thin or Thick mode: Thick, with an
Oracle Instant Client 19.x, also reaches Oracle 11.2).

An adapter knows how to: test a connection (structured diagnostics), discover metadata (from the catalogs, estimates
only -- never COUNT(*) on its own), open a read-consistent session (snapshot), stream rows through a bounded cursor,
and analyse a matching key on request. Adding an engine means adding one class with the same methods.
"""
from __future__ import annotations

import asyncio
import re
import socket
import time
from decimal import Decimal
from typing import Any, AsyncIterator, Dict, List, Optional, Sequence, Tuple

from .canon import family

SYSTEM_SCHEMAS_PG = ("pg_catalog", "information_schema", "pg_toast")


class AdapterError(Exception):
    """A failure with a stable code (auth, network, permission, timeout, snapshot_expired, sql, unsupported)."""

    def __init__(self, code: str, message: str, hint: str = "", retryable: bool = False):
        super().__init__(message)
        self.code, self.message, self.hint, self.retryable = code, message, hint, retryable

    def as_dict(self) -> Dict[str, Any]:
        return {"code": self.code, "message": self.message, "hint": self.hint, "retryable": self.retryable}


def _tcp_probe(host: str, port: int, timeout: float) -> Optional[AdapterError]:
    try:
        socket.getaddrinfo(host, port)
    except socket.gaierror:
        return AdapterError("dns", f"The host name {host!r} could not be resolved.", "Check the host name or use an IP address.")
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return None
    except socket.timeout:
        return AdapterError("network", f"No answer from {host}:{port} within {timeout:g} s.", "A firewall may be dropping the connection, or the port is wrong.", True)
    except OSError as e:
        return AdapterError("network", f"{host}:{port} refused the connection ({e.strerror or e}).", "Is the database listening on that port?", True)


def _parse_type(native: str) -> Tuple[Optional[int], Optional[int], Optional[int]]:
    """(length, precision, scale) from a PostgreSQL format_type() string."""
    m = re.search(r"\((\d+)(?:\s*,\s*(\d+))?\)", native or "")
    if not m:
        return None, None, None
    a, b = int(m.group(1)), (int(m.group(2)) if m.group(2) else None)
    base = native.split("(")[0].strip().lower()
    if base in ("numeric", "decimal"):
        return None, a, (b if b is not None else 0)
    if base.startswith("timestamp") or base.startswith("time"):
        return None, a, None
    return a, None, None


class Adapter:
    engine = "base"
    dialect = "postgres"

    def __init__(self, params: Dict[str, Any], password: str):
        self.p, self.password = params, password
        self.connect_timeout = float(params.get("connect_timeout_s") or 10)
        self.query_timeout = float(params.get("query_timeout_s") or 0) or None

    async def close(self) -> None: ...


# ==================================================================================================================================
class PostgresAdapter(Adapter):
    engine = "postgres"
    dialect = "postgres"

    def __init__(self, params, password):
        super().__init__(params, password)
        self.conn = None
        self.tx = None

    async def _connect(self):
        import asyncpg
        ssl: Any = None
        mode = (self.p.get("tls") or {}).get("mode", "prefer")
        if mode in ("require", "verify-ca", "verify-full"):
            import ssl as _ssl
            ctx = _ssl.create_default_context(cafile=(self.p.get("tls") or {}).get("ca_file") or None)
            if mode == "require":
                ctx.check_hostname = False
                ctx.verify_mode = _ssl.CERT_NONE
            elif mode == "verify-ca":
                ctx.check_hostname = False
            ssl = ctx
        elif mode == "disable":
            ssl = False
        try:
            self.conn = await asyncpg.connect(host=self.p["host"], port=int(self.p.get("port") or 5432), user=self.p["username"],
                                              password=self.password, database=self.p["database"], timeout=self.connect_timeout,
                                              ssl=ssl, server_settings={"application_name": "marketsim-dbcompare"},
                                              command_timeout=self.query_timeout)
        except asyncpg.InvalidPasswordError:
            raise AdapterError("auth", "The user name or password was rejected.", "Rotate the credentials of this connection.")
        except asyncpg.InvalidCatalogNameError:
            raise AdapterError("not_found", f"The database {self.p.get('database')!r} does not exist on this server.")
        except (OSError, asyncio.TimeoutError) as e:
            raise AdapterError("network", f"Could not reach {self.p['host']}:{self.p.get('port') or 5432} ({e}).", "Check host, port and firewall.", True)
        except Exception as e:
            raise AdapterError("connect", f"Connection failed: {e}")
        return self.conn

    async def close(self):
        if self.conn is not None:
            try:
                if self.tx is not None:
                    await self.tx.rollback()
            except Exception:
                pass
            try:
                await self.conn.close(timeout=5)
            except Exception:
                pass
            self.conn = self.tx = None

    async def test(self) -> Dict[str, Any]:
        t0 = time.perf_counter()
        probe = await asyncio.to_thread(_tcp_probe, self.p["host"], int(self.p.get("port") or 5432), self.connect_timeout)
        if probe:
            return {"ok": False, "stage": "network", "error": probe.as_dict(), "latency_ms": round((time.perf_counter() - t0) * 1000)}
        try:
            c = await self._connect()
            row = await c.fetchrow("SELECT version() AS v, current_database() AS db, current_user AS u, inet_server_addr()::text AS addr, "
                                   "current_setting('server_version_num')::int AS num, current_setting('transaction_read_only') AS ro, "
                                   "pg_is_in_recovery() AS replica")
            readable = await c.fetchval("SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                                        "WHERE c.relkind IN ('r','v','m','p') AND n.nspname NOT IN ('pg_catalog','information_schema') "
                                        "AND has_table_privilege(c.oid, 'SELECT')")
            writable = await c.fetchval("SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                                        "WHERE c.relkind IN ('r','p') AND n.nspname NOT IN ('pg_catalog','information_schema') "
                                        "AND (has_table_privilege(c.oid, 'INSERT') OR has_table_privilege(c.oid, 'UPDATE') OR has_table_privilege(c.oid, 'DELETE'))")
        except AdapterError as e:
            return {"ok": False, "stage": "auth" if e.code == "auth" else "connect", "error": e.as_dict(), "latency_ms": round((time.perf_counter() - t0) * 1000)}
        finally:
            await self.close()
        warnings = []
        if writable:
            warnings.append(f"This account can change data in {writable} table(s). Use a read-only account: the studio only reads.")
        if not readable:
            warnings.append("This account cannot read any table.")
        return {"ok": True, "stage": "ready", "latency_ms": round((time.perf_counter() - t0) * 1000),
                "identity": {"product": "PostgreSQL", "version": row["v"].split(" on ")[0], "version_num": row["num"], "database": row["db"],
                             "user": row["u"], "server": row["addr"] or self.p["host"], "replica": row["replica"]},
                "permissions": {"readable_tables": readable, "writable_tables": writable, "read_only_session": row["ro"] == "on"},
                "warnings": warnings}

    async def discover(self, schemas: Optional[Sequence[str]] = None) -> Tuple[Dict[str, Any], Dict[str, Any]]:
        c = await self._connect()
        try:
            ident = await c.fetchrow("SELECT version() AS v, current_database() AS db, current_user AS u")
            flt = list(schemas or self.p.get("schemas") or [])
            q_where = "n.nspname NOT IN ('pg_catalog','information_schema') AND n.nspname NOT LIKE 'pg\\_toast%' AND n.nspname NOT LIKE 'pg\\_temp%'"
            args: list = []
            if flt:
                q_where += " AND n.nspname = ANY($1::text[])"
                args.append(flt)
            rels = await c.fetch(
                "SELECT c.oid, n.nspname AS schema, c.relname AS name, c.relkind::text AS kind, obj_description(c.oid, 'pg_class') AS comment, "
                "GREATEST(c.reltuples, 0)::bigint AS est_rows, CASE WHEN c.relkind IN ('r','m','p') THEN pg_total_relation_size(c.oid) END AS est_bytes, "
                "c.relkind = 'p' AS partitioned, has_table_privilege(c.oid, 'SELECT') AS readable "
                f"FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace WHERE c.relkind IN ('r','v','m','p','f') AND NOT c.relispartition AND {q_where} "
                "ORDER BY 2, 3", *args)
            oids = [r["oid"] for r in rels]
            cols = await c.fetch(
                "SELECT a.attrelid AS oid, a.attname AS name, a.attnum AS ordinal, format_type(a.atttypid, a.atttypmod) AS type, NOT a.attnotnull AS nullable, "
                "pg_get_expr(d.adbin, d.adrelid) AS dflt, col_description(a.attrelid, a.attnum) AS comment, a.attidentity <> '' AS identity, "
                "a.attgenerated <> '' AS generated FROM pg_attribute a LEFT JOIN pg_attrdef d ON d.adrelid = a.attrelid AND d.adnum = a.attnum "
                "WHERE a.attrelid = ANY($1::oid[]) AND a.attnum > 0 AND NOT a.attisdropped ORDER BY a.attrelid, a.attnum", oids)
            cons = await c.fetch(
                "SELECT conrelid AS oid, contype::text AS contype, conname, conkey, confrelid, confkey FROM pg_constraint WHERE conrelid = ANY($1::oid[]) AND contype IN ('p','u','f')", oids)
            idx = await c.fetch(
                "SELECT i.indrelid AS oid, ic.relname AS name, i.indisunique AS uniq, i.indkey::int2[] AS keys FROM pg_index i JOIN pg_class ic ON ic.oid = i.indexrelid "
                "WHERE i.indrelid = ANY($1::oid[])", oids)
        finally:
            await self.close()
        by_oid: Dict[int, Dict[str, Any]] = {}
        names: Dict[int, Dict[int, str]] = {}
        out: Dict[str, Any] = {"schemas": []}
        schema_map: Dict[str, List[Dict[str, Any]]] = {}
        oid_name = {r["oid"]: (r["schema"], r["name"]) for r in rels}
        for r in rels:
            t = {"name": r["name"], "kind": {"r": "table", "p": "table", "v": "view", "m": "materialized_view", "f": "foreign_table"}[r["kind"]],
                 "comment": r["comment"] or "", "est_rows": int(r["est_rows"]) if r["kind"] in ("r", "p", "m") else None,
                 "est_bytes": r["est_bytes"], "partitioned": r["partitioned"], "readable": r["readable"],
                 "columns": [], "pk": [], "uniques": [], "fks": [], "indexes": []}
            by_oid[r["oid"]] = t
            names[r["oid"]] = {}
            schema_map.setdefault(r["schema"], []).append(t)
        for r in cols:
            ln, pr, sc = _parse_type(r["type"])
            by_oid[r["oid"]]["columns"].append({"name": r["name"], "ordinal": r["ordinal"], "type": r["type"], "family": family(r["type"], "postgres", sc),
                                                "length": ln, "precision": pr, "scale": sc, "nullable": r["nullable"], "default": r["dflt"],
                                                "comment": r["comment"] or "", "identity": r["identity"], "generated": r["generated"]})
            names[r["oid"]][r["ordinal"]] = r["name"]
        for r in cons:
            t = by_oid[r["oid"]]
            keys = [names[r["oid"]].get(k) for k in (r["conkey"] or [])]
            if r["contype"] == "p":
                t["pk"] = keys
            elif r["contype"] == "u":
                t["uniques"].append(keys)
            elif r["contype"] == "f" and r["confrelid"] in oid_name:
                rs, rt = oid_name[r["confrelid"]]
                t["fks"].append({"name": r["conname"], "columns": keys, "ref_schema": rs, "ref_table": rt,
                                 "ref_columns": [names.get(r["confrelid"], {}).get(k) for k in (r["confkey"] or [])]})
        for r in idx:
            t = by_oid[r["oid"]]
            t["indexes"].append({"name": r["name"], "unique": r["uniq"], "columns": [names[r["oid"]].get(k, "(expression)") for k in (r["keys"] or [])]})
        out["schemas"] = [{"name": s, "tables": ts} for s, ts in sorted(schema_map.items())]
        identity = {"product": "PostgreSQL", "version": ident["v"].split(" on ")[0], "database": ident["db"], "user": ident["u"], "server": self.p["host"]}
        return identity, out

    # ---- reading ----
    async def begin_snapshot(self, consistent: bool = True) -> Dict[str, Any]:
        c = await self._connect()
        if consistent:
            self.tx = c.transaction(isolation="repeatable_read", readonly=True)
        else:
            self.tx = c.transaction(isolation="read_committed", readonly=True)
        await self.tx.start()
        try:
            snap = await c.fetchval("SELECT pg_current_snapshot()::text")
        except Exception:
            snap = await c.fetchval("SELECT txid_current_snapshot()::text")
        ts = await c.fetchval("SELECT now()")
        return {"engine": "postgres", "strategy": "repeatable_read" if consistent else "read_committed", "snapshot_id": snap,
                "snapshot_at": ts.isoformat(), "consistent": consistent}

    async def estimate(self, from_sql: str, where: str, params: list) -> Optional[int]:
        """Planner estimate (EXPLAIN, no execution) of the rows a dataset reads."""
        try:
            plan = await self.conn.fetchval(f"EXPLAIN (FORMAT JSON) SELECT 1 FROM {from_sql}{' WHERE ' + where if where else ''}", *params)
            import json as _j
            p = _j.loads(plan) if isinstance(plan, str) else plan
            return int(p[0]["Plan"]["Plan Rows"])
        except Exception:
            return None

    async def stream(self, sql: str, params: list, fetch: int = 5000) -> AsyncIterator[List[tuple]]:
        import asyncpg
        try:
            cur = await self.conn.cursor(sql, *params)
            while True:
                rows = await cur.fetch(fetch)
                if not rows:
                    return
                yield [tuple(r.values()) for r in rows]
        except asyncpg.exceptions.InsufficientPrivilegeError as e:
            raise AdapterError("permission", f"Permission denied: {e}", "Grant SELECT on the tables of this dataset.")
        except asyncpg.exceptions.QueryCanceledError as e:
            raise AdapterError("timeout", f"The query was cancelled ({e}).", "Raise the query timeout of the connection.", True)
        except (asyncpg.exceptions.UndefinedTableError, asyncpg.exceptions.UndefinedColumnError) as e:
            raise AdapterError("schema_drift", f"{e}", "The schema changed since discovery: refresh it and review the mapping.")
        except (asyncpg.exceptions.ConnectionDoesNotExistError, OSError) as e:
            raise AdapterError("network", f"The connection was lost while reading ({e}).", "", True)
        except asyncpg.PostgresError as e:
            raise AdapterError("sql", f"{type(e).__name__}: {e}")

    async def analyze_key(self, from_sql: str, key_exprs: List[str], where: str, params: list, sample_pct: Optional[float]) -> Dict[str, Any]:
        tbl = from_sql
        if sample_pct:
            # TABLESAMPLE applies to a plain table only; logical datasets are analysed in full (with the user's consent)
            if " JOIN " not in from_sql.upper():
                tbl = f"{from_sql} TABLESAMPLE SYSTEM ({float(sample_pct):g})"
        k = ", ".join(key_exprs)
        nulls = " OR ".join(f"{e} IS NULL" for e in key_exprs)
        w = f" WHERE {where}" if where else ""
        sql = (f"SELECT count(*) AS total, count(*) FILTER (WHERE {nulls}) AS null_keys, "
               f"count(*) - count(DISTINCT ({k})) FILTER (WHERE NOT ({nulls})) - count(*) FILTER (WHERE {nulls}) AS duplicate_rows FROM {tbl}{w}")
        c = await self._connect()
        try:
            r = await c.fetchrow(sql, *params)
        finally:
            await self.close()
        return {"total": r["total"], "null_keys": r["null_keys"], "duplicate_rows": max(0, r["duplicate_rows"]), "sampled": bool(sample_pct)}


# ==================================================================================================================================
class OracleAdapter(Adapter):
    engine = "oracle"
    dialect = "oracle"

    def __init__(self, params, password):
        super().__init__(params, password)
        self.conn = None

    def _dsn(self) -> str:
        if self.p.get("alias"):
            return self.p["alias"]
        host, port = self.p["host"], int(self.p.get("port") or 1521)
        proto = "tcps" if (self.p.get("tls") or {}).get("mode") in ("require", "verify-ca", "verify-full") else "tcp"
        if self.p.get("service_name"):
            return f"(DESCRIPTION=(ADDRESS=(PROTOCOL={proto})(HOST={host})(PORT={port}))(CONNECT_DATA=(SERVICE_NAME={self.p['service_name']})))"
        return f"(DESCRIPTION=(ADDRESS=(PROTOCOL={proto})(HOST={host})(PORT={port}))(CONNECT_DATA=(SID={self.p['sid']})))"

    async def _connect(self):
        import oracledb
        from oracle_refdata import ensure_oracle_client
        thick = ensure_oracle_client() == "thick"      # decided once per process; asyncio is Thin-only, so Thick runs in a thread
        try:
            if thick:
                raw = await asyncio.wait_for(asyncio.to_thread(oracledb.connect, user=self.p["username"], password=self.password, dsn=self._dsn()), self.connect_timeout)
                self.conn = _ThreadConn(raw)
            else:
                self.conn = await asyncio.wait_for(oracledb.connect_async(user=self.p["username"], password=self.password, dsn=self._dsn()), self.connect_timeout)
        except asyncio.TimeoutError:
            raise AdapterError("network", f"No answer from the Oracle listener within {self.connect_timeout:g} s.", "Check host, port and firewall.", True)
        except oracledb.Error as e:
            raise _ora_error(e)
        if self.query_timeout:
            self.conn.call_timeout = int(self.query_timeout * 1000)

        def handler(cursor, md):
            # exact numbers (never binary floats for NUMBER), LOBs as plain values (bounded by the fetch size)
            if md.type_code is oracledb.DB_TYPE_NUMBER:
                return cursor.var(Decimal, arraysize=cursor.arraysize)
            if md.type_code in (oracledb.DB_TYPE_CLOB, oracledb.DB_TYPE_NCLOB):
                return cursor.var(oracledb.DB_TYPE_LONG, arraysize=cursor.arraysize)
            if md.type_code is oracledb.DB_TYPE_BLOB:
                return cursor.var(oracledb.DB_TYPE_LONG_RAW, arraysize=cursor.arraysize)
            return None
        self.conn.outputtypehandler = handler
        return self.conn

    async def close(self):
        if self.conn is not None:
            try:
                await self.conn.rollback()
            except Exception:
                pass
            try:
                await self.conn.close()
            except Exception:
                pass
            self.conn = None

    async def _q(self, sql: str, params: Optional[dict] = None) -> List[dict]:
        with self.conn.cursor() as cur:
            cur.arraysize = 2000
            await cur.execute(sql, params or {})
            names = [d[0].lower() for d in cur.description]
            return [dict(zip(names, r)) for r in await cur.fetchall()]

    async def test(self) -> Dict[str, Any]:
        t0 = time.perf_counter()
        if not self.p.get("alias"):
            probe = await asyncio.to_thread(_tcp_probe, self.p["host"], int(self.p.get("port") or 1521), self.connect_timeout)
            if probe:
                return {"ok": False, "stage": "network", "error": probe.as_dict(), "latency_ms": round((time.perf_counter() - t0) * 1000)}
        try:
            await self._connect()
            v = (await self._q("SELECT banner AS v FROM v$version WHERE banner LIKE 'Oracle%'") or [{"v": self.conn.version}])[0]["v"]
        except AdapterError as e:
            return {"ok": False, "stage": "auth" if e.code == "auth" else "connect", "error": e.as_dict(), "latency_ms": round((time.perf_counter() - t0) * 1000)}
        except Exception:
            v = f"Oracle Database {getattr(self.conn, 'version', '')}"
        try:
            who = (await self._q("SELECT SYS_CONTEXT('USERENV','DB_NAME') AS db, SYS_CONTEXT('USERENV','SESSION_USER') AS u, "
                                 "SYS_CONTEXT('USERENV','SERVER_HOST') AS host, SYS_CONTEXT('USERENV','DATABASE_ROLE') AS role FROM dual"))[0]
            try:
                readable = (await self._q("SELECT COUNT(*) AS n FROM all_tables WHERE owner NOT IN (SELECT username FROM all_users WHERE oracle_maintained = 'Y')"))[0]["n"]
            except Exception:                                         # Oracle 11.2: no ORACLE_MAINTAINED column, exclude the usual system schemas
                readable = (await self._q("SELECT COUNT(*) AS n FROM all_tables WHERE owner NOT IN ('SYS','SYSTEM','OUTLN','DBSNMP','XDB','MDSYS','CTXSYS','ORDSYS',"
                                          "'ORDDATA','OLAPSYS','WMSYS','EXFSYS','APEX_030200','SYSMAN','FLOWS_FILES','APPQOSSYS','ORACLE_OCM','DIP','LBACSYS')"))[0]["n"]
            writable = (await self._q("SELECT COUNT(*) AS n FROM user_tab_privs_recd WHERE privilege IN ('INSERT','UPDATE','DELETE')"))[0]["n"]
            own = (await self._q("SELECT COUNT(*) AS n FROM user_tables"))[0]["n"]
            scn_ok = await self._scn() is not None
        except Exception as e:
            await self.close()
            return {"ok": False, "stage": "query", "error": {"code": "permission", "message": str(e)[:300], "hint": "Grant SELECT on the data dictionary views (ALL_*)."},
                    "latency_ms": round((time.perf_counter() - t0) * 1000)}
        finally:
            await self.close()
        warnings = []
        if writable or own:
            warnings.append("This account owns tables or can change data in others. Use a read-only account: the studio only reads.")
        if not scn_ok:
            warnings.append("The account cannot read the SCN (V$DATABASE or DBMS_FLASHBACK): runs use a READ ONLY transaction without an SCN reference.")
        return {"ok": True, "stage": "ready", "latency_ms": round((time.perf_counter() - t0) * 1000),
                "identity": {"product": "Oracle", "version": v, "database": who["db"], "user": who["u"], "server": who["host"] or self.p.get("host"), "role": who["role"]},
                "permissions": {"readable_tables": readable, "writable_tables": writable, "owns_tables": own, "scn_readable": scn_ok}, "warnings": warnings}

    async def _scn(self) -> Optional[int]:
        for q in ("SELECT current_scn AS scn FROM v$database", "SELECT DBMS_FLASHBACK.GET_SYSTEM_CHANGE_NUMBER AS scn FROM dual"):
            try:
                r = await self._q(q)
                if r and r[0]["scn"] is not None:
                    return int(r[0]["scn"])
            except Exception:
                continue
        return None

    async def discover(self, schemas: Optional[Sequence[str]] = None):
        await self._connect()
        try:
            owners = [s.upper() for s in (schemas or self.p.get("schemas") or [])] or [(await self._q("SELECT USER AS u FROM dual"))[0]["u"]]
            binds = {f"o{i}": o for i, o in enumerate(owners)}
            inl = ", ".join(f":{k}" for k in binds)
            tabs = await self._q(f"SELECT owner, table_name AS name, 'table' AS kind, num_rows, avg_row_len, partitioned FROM all_tables WHERE owner IN ({inl}) AND nested = 'NO' "
                                 f"AND secondary = 'N' UNION ALL SELECT owner, view_name, 'view', NULL, NULL, 'NO' FROM all_views WHERE owner IN ({inl}) "
                                 f"UNION ALL SELECT owner, mview_name, 'materialized_view', NULL, NULL, 'NO' FROM all_mviews WHERE owner IN ({inl})", binds)
            col_sql = (f"SELECT owner, table_name, column_name AS name, column_id AS ordinal, data_type, data_length, char_length, data_precision, data_scale, "
                       f"nullable, data_default AS dflt, {{ident}} FROM all_tab_columns WHERE owner IN ({inl}) ORDER BY owner, table_name, column_id")
            try:
                cols = await self._q(col_sql.format(ident="identity_column"), binds)
            except Exception:                                         # Oracle 11.2 has no identity columns
                cols = await self._q(col_sql.format(ident="'NO' AS identity_column"), binds)
            tcom = await self._q(f"SELECT owner, table_name, comments FROM all_tab_comments WHERE owner IN ({inl}) AND comments IS NOT NULL", binds)
            ccom = await self._q(f"SELECT owner, table_name, column_name, comments FROM all_col_comments WHERE owner IN ({inl}) AND comments IS NOT NULL", binds)
            cons = await self._q(f"SELECT c.owner, c.table_name, c.constraint_name, c.constraint_type, c.r_owner, c.r_constraint_name, cc.column_name, cc.position "
                                 f"FROM all_constraints c JOIN all_cons_columns cc ON cc.owner = c.owner AND cc.constraint_name = c.constraint_name "
                                 f"WHERE c.owner IN ({inl}) AND c.constraint_type IN ('P','U','R') ORDER BY c.owner, c.constraint_name, cc.position", binds)
            idx = await self._q(f"SELECT i.table_owner AS owner, i.table_name, i.index_name, i.uniqueness, ic.column_name, ic.column_position FROM all_indexes i "
                                f"JOIN all_ind_columns ic ON ic.index_owner = i.owner AND ic.index_name = i.index_name WHERE i.table_owner IN ({inl}) "
                                f"ORDER BY i.index_name, ic.column_position", binds)
            seg = {}
            try:
                for r in await self._q(f"SELECT owner, segment_name, SUM(bytes) AS b FROM dba_segments WHERE owner IN ({inl}) GROUP BY owner, segment_name", binds):
                    seg[(r["owner"], r["segment_name"])] = int(r["b"])
            except Exception:
                pass                                   # DBA_SEGMENTS needs a privilege; sizes then come from statistics
            ident = (await self._q("SELECT SYS_CONTEXT('USERENV','DB_NAME') AS db, USER AS u FROM dual"))[0]
            version = getattr(self.conn, "version", "")
        finally:
            await self.close()
        tables: Dict[Tuple[str, str], Dict[str, Any]] = {}
        for t in tabs:
            k = (t["owner"], t["name"])
            if k in tables:
                continue                            # a materialized view also appears as a table
            nr = int(t["num_rows"]) if t["num_rows"] is not None else None
            est_b = seg.get(k) or (int(t["num_rows"] * t["avg_row_len"]) if t["num_rows"] is not None and t["avg_row_len"] else None)
            tables[k] = {"name": t["name"], "kind": t["kind"], "comment": "", "est_rows": nr, "est_bytes": est_b, "partitioned": t["partitioned"] == "YES",
                         "readable": True, "columns": [], "pk": [], "uniques": [], "fks": [], "indexes": []}
        for c in cols:
            t = tables.get((c["owner"], c["table_name"]))
            if not t:
                continue
            dt = c["data_type"]
            native = dt if dt.startswith("TIMESTAMP") else (f"{dt}({c['data_precision']},{c['data_scale']})" if dt == "NUMBER" and c["data_precision"] is not None
                                                            else (f"{dt}({c['char_length'] or c['data_length']})" if dt in ("VARCHAR2", "NVARCHAR2", "CHAR", "NCHAR", "RAW") else dt))
            t["columns"].append({"name": c["name"], "ordinal": c["ordinal"], "type": native, "family": family(dt, "oracle", c["data_scale"]),
                                 "length": c["char_length"] or None, "precision": c["data_precision"], "scale": c["data_scale"], "nullable": c["nullable"] == "Y",
                                 "default": (str(c["dflt"]).strip() if c["dflt"] is not None else None), "comment": "", "identity": c.get("identity_column") == "YES", "generated": False})
        for r in tcom:
            if (r["owner"], r["table_name"]) in tables:
                tables[(r["owner"], r["table_name"])]["comment"] = r["comments"]
        for r in ccom:
            t = tables.get((r["owner"], r["table_name"]))
            for col in (t or {}).get("columns", []):
                if col["name"] == r["column_name"]:
                    col["comment"] = r["comments"]
        groups: Dict[Tuple[str, str], Dict[str, Any]] = {}
        for r in cons:
            g = groups.setdefault((r["owner"], r["constraint_name"]), {"owner": r["owner"], "table": r["table_name"], "type": r["constraint_type"], "cols": [],
                                                                         "r_owner": r["r_owner"], "r_name": r["r_constraint_name"]})
            g["cols"].append(r["column_name"])
        for (owner, name), g in groups.items():
            t = tables.get((owner, g["table"]))
            if not t:
                continue
            if g["type"] == "P":
                t["pk"] = g["cols"]
            elif g["type"] == "U":
                t["uniques"].append(g["cols"])
            elif g["type"] == "R":
                ref = groups.get((g["r_owner"], g["r_name"]))
                if ref:
                    t["fks"].append({"name": name, "columns": g["cols"], "ref_schema": ref["owner"], "ref_table": ref["table"], "ref_columns": ref["cols"]})
        ix: Dict[Tuple[str, str, str], Dict[str, Any]] = {}
        for r in idx:
            e = ix.setdefault((r["owner"], r["table_name"], r["index_name"]), {"name": r["index_name"], "unique": r["uniqueness"] == "UNIQUE", "columns": []})
            e["columns"].append(r["column_name"])
        for (owner, tname, _), e in ix.items():
            if (owner, tname) in tables:
                tables[(owner, tname)]["indexes"].append(e)
        sch: Dict[str, list] = {}
        for (owner, _), t in sorted(tables.items()):
            sch.setdefault(owner, []).append(t)
        identity = {"product": "Oracle", "version": version, "database": ident["db"], "user": ident["u"], "server": self.p.get("host") or self.p.get("alias")}
        return identity, {"schemas": [{"name": s, "tables": ts} for s, ts in sch.items()]}

    async def begin_snapshot(self, consistent: bool = True) -> Dict[str, Any]:
        await self._connect()
        scn = None
        if consistent:
            with self.conn.cursor() as cur:
                await cur.execute("SET TRANSACTION READ ONLY NAME 'marketsim-dbcompare'")
            scn = await self._scn()
        now = (await self._q("SELECT SYSTIMESTAMP AS ts FROM dual"))[0]["ts"]
        return {"engine": "oracle", "strategy": "read_only_transaction" if consistent else "statement_level", "snapshot_id": f"SCN {scn}" if scn else None,
                "snapshot_at": now.isoformat() if hasattr(now, "isoformat") else str(now), "consistent": consistent,
                "note": "" if scn or not consistent else "SCN not readable by this account; consistency comes from the READ ONLY transaction"}

    async def estimate(self, from_sql: str, where: str, params: list) -> Optional[int]:
        return None

    async def stream(self, sql: str, params: list, fetch: int = 5000) -> AsyncIterator[List[tuple]]:
        import oracledb
        binds = {f"p{i + 1}": v for i, v in enumerate(params)}
        try:
            with self.conn.cursor() as cur:
                cur.arraysize = fetch
                cur.prefetchrows = fetch + 1
                await cur.execute(sql, binds)
                while True:
                    rows = await cur.fetchmany(fetch)
                    if not rows:
                        return
                    yield rows
        except oracledb.Error as e:
            raise _ora_error(e)

    async def analyze_key(self, from_sql: str, key_exprs: List[str], where: str, params: list, sample_pct: Optional[float]) -> Dict[str, Any]:
        tbl = from_sql
        if sample_pct and " JOIN " not in from_sql.upper():
            parts = from_sql.rsplit(" ", 1)          # "schema.table alias" -> "schema.table SAMPLE(p) alias"
            tbl = f"{parts[0]} SAMPLE({float(sample_pct):g}) {parts[1]}" if len(parts) == 2 else f"{from_sql} SAMPLE({float(sample_pct):g})"
        k = " || '|' || ".join(f"TO_CHAR({e})" for e in key_exprs) if len(key_exprs) > 1 else key_exprs[0]
        nulls = " OR ".join(f"{e} IS NULL" for e in key_exprs)
        w = f" WHERE {where}" if where else ""
        sql = (f"SELECT COUNT(*) AS total, SUM(CASE WHEN {nulls} THEN 1 ELSE 0 END) AS null_keys, "
               f"COUNT(*) - COUNT(DISTINCT CASE WHEN NOT ({nulls}) THEN {k} END) - SUM(CASE WHEN {nulls} THEN 1 ELSE 0 END) AS duplicate_rows FROM {tbl}{w}")
        await self._connect()
        try:
            r = (await self._q(sql, {f"p{i + 1}": v for i, v in enumerate(params)}))[0]
        finally:
            await self.close()
        return {"total": int(r["total"] or 0), "null_keys": int(r["null_keys"] or 0), "duplicate_rows": max(0, int(r["duplicate_rows"] or 0)), "sampled": bool(sample_pct),
                "note": "composite keys are counted through their text form" if len(key_exprs) > 1 else ""}


class _ThreadCursor:
    """The async cursor API the adapter uses, over a synchronous Thick-mode cursor (each call runs in a worker thread)."""

    def __init__(self, cur):
        object.__setattr__(self, "_c", cur)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        try:
            self._c.close()
        except Exception:
            pass

    def __getattr__(self, name):
        return getattr(self._c, name)

    def __setattr__(self, name, value):
        setattr(self._c, name, value)

    async def execute(self, sql, params=None):
        return await asyncio.to_thread(self._c.execute, sql, params or {})

    async def fetchall(self):
        return await asyncio.to_thread(self._c.fetchall)

    async def fetchmany(self, n):
        return await asyncio.to_thread(self._c.fetchmany, n)

    async def fetchone(self):
        return await asyncio.to_thread(self._c.fetchone)


class _ThreadConn:
    """The async connection API the adapter uses, over a synchronous Thick-mode connection."""

    def __init__(self, conn):
        object.__setattr__(self, "_c", conn)

    def __getattr__(self, name):
        return getattr(self._c, name)

    def __setattr__(self, name, value):
        setattr(self._c, name, value)

    def cursor(self):
        return _ThreadCursor(self._c.cursor())

    async def rollback(self):
        await asyncio.to_thread(self._c.rollback)

    async def close(self):
        await asyncio.to_thread(self._c.close)


def _ora_error(e: Exception) -> AdapterError:
    msg = str(e)
    if "DPY-3010" in msg or ("DPY-6005" in msg and "DPY-3010" in msg):
        from oracle_refdata import client_info
        ci = client_info()
        return AdapterError("version", "This database is older than Oracle 12.1: only Thick mode (Oracle Instant Client 19.x) can reach it.",
                            f"This backend runs in {ci['driver_mode']} mode. {ci.get('note') or ''} "
                            "Install an Instant Client 19.x (the Docker image includes one) or set ORACLE_INSTANT_CLIENT_DIR, then restart the backend.")
    m = re.search(r"(ORA|DPY)-(\d+)", msg)
    code = f"{m.group(1)}-{m.group(2)}" if m else ""
    if code in ("ORA-01017", "ORA-28000", "ORA-28001"):
        return AdapterError("auth", "The user name or password was rejected, the account is locked, or the password expired.", "Rotate the credentials of this connection.")
    if code in ("ORA-12514", "ORA-12505"):
        return AdapterError("not_found", "The listener does not know this service name / SID.", "Check the service name or SID.")
    if code in ("ORA-12541", "ORA-12543", "ORA-12170", "DPY-6005", "DPY-4011"):
        return AdapterError("network", f"The Oracle listener could not be reached ({code}).", "Check host, port and firewall.", True)
    if code == "ORA-01555":
        return AdapterError("snapshot_expired", "The read snapshot is too old (ORA-01555): undo for it was overwritten.", "Raise UNDO_RETENTION or narrow the comparison; the run cannot continue on live data.")
    if code in ("ORA-00942", "ORA-01031"):
        return AdapterError("permission", f"Missing privilege or object ({code}).", "Grant SELECT on the tables of this dataset.")
    if code == "ORA-00904":
        return AdapterError("schema_drift", msg[:300], "The schema changed since discovery: refresh it and review the mapping.")
    if code in ("DPY-4024", "ORA-03156", "ORA-01013"):
        return AdapterError("timeout", f"The query timed out ({code}).", "Raise the query timeout of the connection.", True)
    if code in ("ORA-03113", "ORA-03114", "ORA-03135", "DPY-4011"):
        return AdapterError("network", f"The connection was lost ({code}).", "", True)
    return AdapterError("sql", msg[:500])


def make(engine: str, params: Dict[str, Any], password: str) -> Adapter:
    if engine == "postgres":
        return PostgresAdapter(params, password)
    if engine == "oracle":
        return OracleAdapter(params, password)
    raise AdapterError("unsupported", f"Unsupported database engine {engine!r}")


_RESERVED_PARAM_KEYS = {"password", "secret"}


def clean_params(engine: str, p: Dict[str, Any]) -> Dict[str, Any]:
    """Validated connection parameters (never the password)."""
    from .filters import FilterError  # noqa: F401  (same error style)
    out: Dict[str, Any] = {}
    host = str(p.get("host") or "").strip()
    alias = str(p.get("alias") or "").strip()
    if engine == "oracle" and alias:
        if len(alias) > 2000 or "\x00" in alias:
            raise ValueError("the service alias is too long")
        out["alias"] = alias
    else:
        if not host or len(host) > 255 or not re.match(r"^[A-Za-z0-9._:\-\[\]]+$", host):
            raise ValueError("a valid host name or IP address is required")
        out["host"] = host
        port = int(p.get("port") or (5432 if engine == "postgres" else 1521))
        if not 1 <= port <= 65535:
            raise ValueError("the port must be between 1 and 65535")
        out["port"] = port
    user = str(p.get("username") or "").strip()
    if not user or len(user) > 128:
        raise ValueError("a user name is required")
    out["username"] = user
    if engine == "postgres":
        db = str(p.get("database") or "").strip()
        if not db or len(db) > 63:
            raise ValueError("a database name is required")
        out["database"] = db
    elif not alias:
        svc, sid = str(p.get("service_name") or "").strip(), str(p.get("sid") or "").strip()
        if not (svc or sid):
            raise ValueError("a service name or a SID is required")
        if svc and not re.match(r"^[A-Za-z0-9._$#\-]{1,128}$", svc) or sid and not re.match(r"^[A-Za-z0-9._$#\-]{1,64}$", sid):
            raise ValueError("invalid service name or SID")
        out["service_name" if svc else "sid"] = svc or sid
    tls = p.get("tls") or {}
    mode = tls.get("mode", "prefer" if engine == "postgres" else "disable")
    if mode not in ("disable", "prefer", "require", "verify-ca", "verify-full"):
        raise ValueError("unknown TLS mode")
    out["tls"] = {"mode": mode, **({"ca_file": str(tls["ca_file"])[:500]} if tls.get("ca_file") else {})}
    for k, lo, hi, d in (("connect_timeout_s", 1, 120, 10), ("query_timeout_s", 0, 86400, 0)):
        v = int(p.get(k) if p.get(k) is not None else d)
        if not lo <= v <= hi:
            raise ValueError(f"{k} must be between {lo} and {hi}")
        out[k] = v
    sch = p.get("schemas") or []
    if not isinstance(sch, list) or len(sch) > 50 or not all(isinstance(s, str) and re.match(r"^[A-Za-z0-9_$#]{1,128}$", s) for s in sch):
        raise ValueError("schemas must be a list of up to 50 schema names")
    out["schemas"] = sch
    return out
