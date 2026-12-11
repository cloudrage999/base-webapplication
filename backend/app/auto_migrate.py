"""Apply pending database migrations when the backend starts.

WHY: schema.sql only runs on a brand-new Postgres volume, and `scripts/migrate.py` used to run only from `manage.sh update/migrate` or the
native installer.  Anyone who simply recreated the containers on an existing database got new code on an old schema (for example
"column hub_configs.window_size does not exist" after the rate-limit release).  Running the same, already-proven runner here closes that gap.

SAFETY: scripts/migrate.py is forward-only, runs each file in one transaction, records it in schema_migrations, refuses an edited
migration, and serializes concurrent runners with a Postgres advisory lock - so several backends starting together are fine.
Disable with AUTO_MIGRATE=0 (then run ./manage.sh migrate yourself).  A failure is logged loudly and does not stop the backend."""
from __future__ import annotations

import argparse
import asyncio
import importlib.util
import logging
import os
from pathlib import Path

logger = logging.getLogger(__name__)

_CANDIDATES = (
    os.environ.get("MIGRATE_SCRIPT", ""),
    "/opt/scripts/migrate.py",                                              # the Docker image
    str(Path(__file__).resolve().parent.parent / "scripts" / "migrate.py"),  # a source checkout / native install
    str(Path(__file__).resolve().parent / "scripts" / "migrate.py"),
)


def _find() -> Path | None:
    for c in _CANDIDATES:
        if c and Path(c).is_file():
            return Path(c)
    return None


# Safety net: the columns the rate-limit / profile / fault-injection release needs. The same statements are in migrations/0002 and schema.sql;
# running them again is a no-op (IF NOT EXISTS), but it keeps the backend working even if a deployment copied the code and forgot the migration file.
_ENSURE = (
    "ALTER TABLE hub_configs ADD COLUMN IF NOT EXISTS window_size INTEGER",
    "ALTER TABLE hub_configs ADD COLUMN IF NOT EXISTS rate_limit INTEGER NOT NULL DEFAULT 0",
    "ALTER TABLE hub_configs ADD COLUMN IF NOT EXISTS rate_burst INTEGER NOT NULL DEFAULT 0",
    "ALTER TABLE hub_configs ADD COLUMN IF NOT EXISTS hub_rate_limit INTEGER NOT NULL DEFAULT 0",
    "ALTER TABLE hub_configs ADD COLUMN IF NOT EXISTS rate_mode VARCHAR(10) NOT NULL DEFAULT 'shape'",
    "ALTER TABLE hub_configs ADD COLUMN IF NOT EXISTS profile VARCHAR(20) NOT NULL DEFAULT 'custom'",
    "ALTER TABLE hub_configs ADD COLUMN IF NOT EXISTS allow_fault_injection BOOLEAN NOT NULL DEFAULT FALSE",
)


async def ensure_columns() -> bool:
    """Idempotent column check/creation through the app's own engine (under an advisory lock). Never raises."""
    try:
        from sqlalchemy import text

        import database
        async with database.engine.begin() as c:
            await c.execute(text("SELECT pg_advisory_xact_lock(727274102)"))
            have = {r[0] for r in (await c.execute(text(
                "SELECT column_name FROM information_schema.columns WHERE table_name='hub_configs'"))).all()}
            if not have:
                return True                                   # no such table here (a test database): nothing to do
            missing = [st for st in _ENSURE if st.split("ADD COLUMN IF NOT EXISTS ")[1].split()[0] not in have]
            for st in missing:
                await c.execute(text(st))
            if missing:
                logger.warning("added %d missing hub_configs column(s) (migration 0002 was not in this deployment)", len(missing))
        return True
    except Exception as e:  # noqa: BLE001
        logger.error("could not verify the hub_configs columns: %s", e)
        return False


async def run_pending(timeout: float = 120.0) -> bool:
    """True when the database is up to date (or auto-migration is off); False when something failed."""
    if os.environ.get("AUTO_MIGRATE", "1").strip().lower() in ("0", "false", "no", "off"):
        logger.info("AUTO_MIGRATE=0: not applying database migrations at startup")
        return True
    ok = await _run_migrations(timeout)
    return (await ensure_columns()) and ok


class _MigrateExit(Exception):
    """migrate.py called sys.exit()."""


async def _no_exit(coro):
    # sys.exit() inside a task is a BaseException that asyncio re-raises out of the event loop (Python 3.11+): wait_for() never sees
    # it and the whole backend stopped at start-up. Turned into an ordinary exception HERE, inside the task, it is handled like any
    # other migration failure: logged, startup continues.
    try:
        return await coro
    except SystemExit as e:
        raise _MigrateExit(str(e)) from None


async def _run_migrations(timeout: float) -> bool:
    script = _find()
    if script is None:
        logger.warning("database migrations not applied: migrate.py was not found (set MIGRATE_SCRIPT)")
        return False
    try:
        spec = importlib.util.spec_from_file_location("ms_migrate", script)
        mod = importlib.util.module_from_spec(spec)          # type: ignore[arg-type]
        spec.loader.exec_module(mod)                          # type: ignore[union-attr]
        args = argparse.Namespace(dir=os.environ.get("MIGRATIONS_DIR", str(script.parent / "migrations")), schema=None, status=False)
        rc = await asyncio.wait_for(_no_exit(mod.run(args)), timeout)
    except (SystemExit, _MigrateExit) as e:                   # migrate.py exits on a missing DATABASE_URL / password file
        logger.error("database migration could not start: %s", e)
        return False
    except Exception as e:  # noqa: BLE001 - never block startup, but say it clearly
        logger.error("database migration failed: %s", e)
        return False
    if rc != 0:
        logger.error("database migration reported a problem (exit %s). Run './manage.sh migrate' to see it. "
                     "Features that need the new columns (hub rate limits / profiles) will fail until it is fixed.", rc)
        return False
    return True
