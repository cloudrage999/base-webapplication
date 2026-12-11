#!/usr/bin/env python3
"""
migrate.py -- forward-only SQL migrations for the Market Simulator database.

WHY THIS EXISTS
  backend/schema.sql is mounted into postgres' /docker-entrypoint-initdb.d, which
  Postgres runs ONLY when the data directory is empty (the very first start).
  Once a deployment has real users/configs in its volume, a changed schema.sql is
  never applied again -- so a release that needs a new column or table would run
  new code against an old schema. This runner closes that gap WITHOUT touching
  data: it applies only the migrations the database has not seen yet.

HOW IT WORKS
  * Migrations are plain .sql files in <this folder>/migrations/, named
    NNNN_description.sql (0001_, 0002_, ...) and applied in filename order.
  * Applied versions are recorded in the table schema_migrations (version,
    checksum, applied_at). A migration never runs twice.
  * Each migration runs in ONE transaction together with its bookkeeping row:
    it either fully applies or leaves the database exactly as it was.
    (First line `-- migrate:no-transaction` opts out, for statements Postgres
    forbids inside a transaction, e.g. CREATE INDEX CONCURRENTLY.)
  * A Postgres advisory lock serializes concurrent runners (the 4 backends, or a
    deploy script racing a manual run) -- only one applies, the others wait and
    then find nothing to do.
  * BASELINE: version "0000_baseline" stands for backend/schema.sql. On a database
    that already has the core tables (every deployment made before this runner
    existed) it is only STAMPED as applied, never re-run. On a completely empty
    database the schema file (--schema / $SCHEMA_FILE) is executed instead.
  * A migration file that was edited after it was applied is refused (checksum
    mismatch): history must stay append-only. Fix forward with a new file.

USAGE
  python3 migrate.py            apply pending migrations
  python3 migrate.py --status   show applied / pending, change nothing
  Connection: $DATABASE_URL (postgresql+asyncpg://... is accepted as-is). If the URL has no password,
  it is taken from $POSTGRES_PASSWORD_FILE / $POSTGRES_PASSWORD (as the backend does).
  Exit codes: 0 ok, 1 failure, 3 --status found pending migrations.
"""
import argparse
import asyncio
import hashlib
import os
import re
import sys
from pathlib import Path

import asyncpg

LOCK_KEY = 727274101          # arbitrary app-wide constant for pg_advisory_lock
BASELINE = "0000_baseline"
CORE_TABLE = "public.users"   # exists in every deployment made from schema.sql
NO_TX_MARK = "-- migrate:no-transaction"


def _db_password() -> str:
    """Same sources as backend/app/config.py: the file named by POSTGRES_PASSWORD_FILE (Docker secret), else
    POSTGRES_PASSWORD. The hardened compose file keeps the password OUT of DATABASE_URL."""
    path = os.environ.get("POSTGRES_PASSWORD_FILE")
    if path:
        try:
            return Path(path).read_text(encoding="utf-8").strip()
        except OSError as e:
            sys.exit(f"POSTGRES_PASSWORD_FILE={path} is unreadable: {e}")
    return os.environ.get("POSTGRES_PASSWORD", "")


def _with_password(url: str, password: str) -> str:
    """user@host -> user:pw@host. A URL that already carries a password (or has no user) is left alone."""
    if not password or "://" not in url:
        return url
    from urllib.parse import quote
    scheme, rest = url.split("://", 1)
    authority, sep, tail = rest.partition("/")
    if "@" not in authority:
        return url
    userinfo, host = authority.rsplit("@", 1)
    if ":" in userinfo or not userinfo:
        return url
    return f"{scheme}://{userinfo}:{quote(password, safe='')}@{host}{sep}{tail}"


def _dsn() -> str:
    url = os.environ.get("DATABASE_URL", "")
    if not url:
        sys.exit("DATABASE_URL is not set")
    url = re.sub(r"^postgres(ql)?\+\w+://", "postgresql://", url)
    return _with_password(url, _db_password())


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8-sig")


def _checksum(sql: str) -> str:
    return hashlib.sha256(sql.replace("\r\n", "\n").encode()).hexdigest()


def _discover(mig_dir: Path):
    files = sorted(p for p in mig_dir.glob("*.sql") if re.match(r"^\d{4}_", p.name))
    versions = [p.stem for p in files]
    if len(set(versions)) != len(versions):
        sys.exit("duplicate migration versions in " + str(mig_dir))
    return files


async def run(args) -> int:
    mig_dir = Path(args.dir)
    files = _discover(mig_dir) if mig_dir.is_dir() else []
    conn = await asyncpg.connect(_dsn())
    try:
        await conn.fetchval("SELECT pg_advisory_lock($1)", LOCK_KEY)
        await conn.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations ("
            " version text PRIMARY KEY, checksum text NOT NULL,"
            " applied_at timestamptz NOT NULL DEFAULT now(), note text)"
        )
        applied = {r["version"]: r["checksum"] for r in await conn.fetch(
            "SELECT version, checksum FROM schema_migrations")}

        # ---- baseline ---------------------------------------------------
        if BASELINE not in applied:
            has_core = await conn.fetchval("SELECT to_regclass($1) IS NOT NULL", CORE_TABLE)
            schema = Path(args.schema) if args.schema else None
            if has_core:
                if args.status:
                    print(f"  would stamp {BASELINE} (existing schema detected)")
                else:
                    await conn.execute(
                        "INSERT INTO schema_migrations(version, checksum, note) VALUES ($1,$2,$3)",
                        BASELINE, "-", "stamped: schema already present")
                    print(f"  stamped {BASELINE} (existing schema detected, nothing executed)")
                    applied[BASELINE] = "-"
            elif schema and schema.is_file():
                sql = _read(schema)
                if args.status:
                    print(f"  would apply {BASELINE} from {schema}")
                else:
                    async with conn.transaction():
                        await conn.execute(sql)
                        await conn.execute(
                            "INSERT INTO schema_migrations(version, checksum, note) VALUES ($1,$2,$3)",
                            BASELINE, _checksum(sql), "applied from schema file")
                    print(f"  applied {BASELINE} from {schema}")
                    applied[BASELINE] = _checksum(sql)
            else:
                print("ERROR: empty database and no schema file (--schema / $SCHEMA_FILE) to build it from",
                      file=sys.stderr)
                return 1

        # ---- verify history, collect pending ------------------------------
        pending = []
        for f in files:
            sql = _read(f)
            ver = f.stem
            if ver in applied:
                if applied[ver] != _checksum(sql):
                    print(f"ERROR: {f.name} was modified after it was applied "
                          f"(checksum mismatch). Never edit an applied migration; add a new one.",
                          file=sys.stderr)
                    return 1
            else:
                pending.append((ver, f, sql))
        known = {f.stem for f in files} | {BASELINE}
        for ver in applied:
            if ver not in known:
                print(f"  note: database has {ver}, which this release does not contain "
                      f"(rolled back to an older release?)")

        if args.status:
            for ver in sorted(applied):
                print(f"  applied  {ver}")
            for ver, _f, _s in pending:
                print(f"  PENDING  {ver}")
            return 3 if pending else 0

        # ---- apply ---------------------------------------------------------
        for ver, f, sql in pending:
            print(f"  applying {ver} ...", flush=True)
            first = sql.lstrip().splitlines()[0] if sql.strip() else ""
            try:
                if first.strip().lower() == NO_TX_MARK:
                    await conn.execute(sql)
                    await conn.execute(
                        "INSERT INTO schema_migrations(version, checksum) VALUES ($1,$2)", ver, _checksum(sql))
                else:
                    async with conn.transaction():
                        await conn.execute(sql)
                        await conn.execute(
                            "INSERT INTO schema_migrations(version, checksum) VALUES ($1,$2)", ver, _checksum(sql))
            except Exception as e:  # noqa: BLE001 -- report and stop, DB unchanged for this file
                print(f"ERROR: migration {ver} failed and was rolled back: {e}", file=sys.stderr)
                return 1
            print(f"  applied  {ver}")
        print(f"migrations up to date ({len(applied) + len(pending)} recorded)")
        return 0
    finally:
        try:
            await conn.fetchval("SELECT pg_advisory_unlock($1)", LOCK_KEY)
        finally:
            await conn.close()


def main():
    here = Path(__file__).resolve().parent
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dir", default=os.environ.get("MIGRATIONS_DIR", str(here / "migrations")))
    ap.add_argument("--schema", default=os.environ.get("SCHEMA_FILE", str(here / "schema.sql")))
    ap.add_argument("--status", action="store_true")
    sys.exit(asyncio.run(run(ap.parse_args())))


if __name__ == "__main__":
    main()
