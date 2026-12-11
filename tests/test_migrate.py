"""Real-Postgres tests for backend/scripts/migrate.py (uses the pgserver pip package)."""
import os, subprocess, sys, tempfile, textwrap
from pathlib import Path
import pytest

pgserver = pytest.importorskip("pgserver")
SCRIPT = Path(__file__).resolve().parents[1] / "backend" / "scripts" / "migrate.py"
SCHEMA = "CREATE TABLE IF NOT EXISTS users (id serial primary key, username text);\n"


@pytest.fixture(scope="module")
def pg(tmp_path_factory):
    srv = pgserver.get_server(tmp_path_factory.mktemp("pgdata"))
    yield srv
    srv.cleanup()


@pytest.fixture()
def db(pg):
    import uuid
    name = "t_" + uuid.uuid4().hex[:8]
    pg.psql(f"CREATE DATABASE {name};")
    uri = pg.get_uri().rsplit("/", 1)
    base = pg.get_uri()
    # swap database name in URI: ...@/postgres?host=... -> ...@/<name>?host=...
    url = base.replace("/postgres?", f"/{name}?") if "/postgres?" in base else base.rsplit("/", 1)[0] + "/" + name
    return name, url, pg


def run(url, mig, schema=None, *extra):
    env = dict(os.environ, DATABASE_URL=url)
    cmd = [sys.executable, str(SCRIPT), "--dir", str(mig)] + (["--schema", str(schema)] if schema else []) + list(extra)
    return subprocess.run(cmd, env=env, capture_output=True, text=True)


def q(url, sql):
    import asyncio, asyncpg
    async def go():
        c = await asyncpg.connect(url)
        try:
            return await c.fetch(sql)
        finally:
            await c.close()
    return asyncio.run(go())


def mig_dir(tmp_path, files):
    d = tmp_path / "migrations"; d.mkdir()
    for n, s in files.items():
        (d / n).write_text(textwrap.dedent(s))
    return d


def test_legacy_db_is_stamped_not_rerun_then_pending_applied(db, tmp_path):
    name, url, pg = db
    q(url, "CREATE TABLE users (id serial primary key, username text, keep text)")   # pre-existing deployment
    q(url, "INSERT INTO users(username, keep) VALUES ('alice','important')")
    d = mig_dir(tmp_path, {"0001_add_theme.sql": "ALTER TABLE users ADD COLUMN ui_theme text DEFAULT 'system';"})
    r = run(url, d)
    assert r.returncode == 0, r.stderr
    assert "stamped 0000_baseline" in r.stdout and "applied  0001_add_theme" in r.stdout
    rows = q(url, "SELECT username, keep, ui_theme FROM users")
    assert rows[0]["keep"] == "important" and rows[0]["ui_theme"] == "system"     # data intact
    r2 = run(url, d)                                                              # idempotent
    assert r2.returncode == 0 and "applying" not in r2.stdout


def test_empty_db_builds_from_schema(db, tmp_path):
    _, url, _ = db
    schema = tmp_path / "schema.sql"; schema.write_text(SCHEMA)
    d = mig_dir(tmp_path, {"0001_x.sql": "ALTER TABLE users ADD COLUMN x int;"})
    r = run(url, d, schema)
    assert r.returncode == 0, r.stderr
    assert q(url, "SELECT count(*) c FROM information_schema.columns WHERE table_name='users' AND column_name='x'")[0]["c"] == 1


def test_empty_db_without_schema_fails(db, tmp_path):
    _, url, _ = db
    d = mig_dir(tmp_path, {})
    r = run(url, d, tmp_path / "missing.sql")
    assert r.returncode == 1 and "empty database" in r.stderr


def test_failed_migration_rolls_back_and_records_nothing(db, tmp_path):
    _, url, _ = db
    q(url, "CREATE TABLE users (id serial primary key)")
    d = mig_dir(tmp_path, {"0001_bad.sql": "ALTER TABLE users ADD COLUMN good int; SELECT 1/0;"})
    r = run(url, d)
    assert r.returncode == 1 and "rolled back" in r.stderr
    cols = q(url, "SELECT column_name FROM information_schema.columns WHERE table_name='users'")
    assert "good" not in [c["column_name"] for c in cols]
    assert [r_["version"] for r_ in q(url, "SELECT version FROM schema_migrations")] == ["0000_baseline"]


def test_edited_applied_migration_is_refused(db, tmp_path):
    _, url, _ = db
    q(url, "CREATE TABLE users (id serial primary key)")
    d = mig_dir(tmp_path, {"0001_a.sql": "ALTER TABLE users ADD COLUMN a int;"})
    assert run(url, d).returncode == 0
    (d / "0001_a.sql").write_text("ALTER TABLE users ADD COLUMN a int; -- sneaky edit")
    r = run(url, d)
    assert r.returncode == 1 and "checksum mismatch" in r.stderr


def test_status_reports_pending_with_exit_3(db, tmp_path):
    _, url, _ = db
    q(url, "CREATE TABLE users (id serial primary key)")
    d = mig_dir(tmp_path, {"0001_a.sql": "SELECT 1;"})
    r = run(url, d, None, "--status")
    assert r.returncode == 3 and "PENDING  0001_a" in r.stdout
    assert q(url, "SELECT to_regclass('schema_migrations') IS NOT NULL AS e")[0]["e"] is True  # table only
    assert q(url, "SELECT count(*) c FROM schema_migrations")[0]["c"] == 0                    # nothing recorded


def test_concurrent_runners_apply_each_migration_once(db, tmp_path):
    _, url, _ = db
    q(url, "CREATE TABLE users (id serial primary key)")
    q(url, "CREATE TABLE counter (n int)")
    d = mig_dir(tmp_path, {"0001_count.sql": "SELECT pg_sleep(0.5); INSERT INTO counter VALUES (1);"})
    env = dict(os.environ, DATABASE_URL=url)
    procs = [subprocess.Popen([sys.executable, str(SCRIPT), "--dir", str(d)], env=env,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) for _ in range(4)]
    outs = [p.communicate() for p in procs]
    assert all(p.returncode == 0 for p in procs), outs
    assert q(url, "SELECT count(*) c FROM counter")[0]["c"] == 1


def test_no_transaction_marker(db, tmp_path):
    _, url, _ = db
    q(url, "CREATE TABLE users (id serial primary key, a int)")
    d = mig_dir(tmp_path, {"0001_idx.sql": "-- migrate:no-transaction\nCREATE INDEX CONCURRENTLY idx_users_a ON users(a);"})
    r = run(url, d)
    assert r.returncode == 0, r.stderr
    assert q(url, "SELECT count(*) c FROM pg_indexes WHERE indexname='idx_users_a'")[0]["c"] == 1
