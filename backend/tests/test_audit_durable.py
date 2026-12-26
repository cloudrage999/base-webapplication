"""Durable, hash-chained audit log (audit_log.py) against a real PostgreSQL:

  * every event lands in the database with a hash chain that verify_chain() accepts;
  * an edited, deleted or inserted row is detected, and verification names the first broken row;
  * when PostgreSQL does not answer, the event goes to the spool file and is replayed later, in order, into the chain;
  * when neither works the event is counted as lost (and the call still does not raise);
  * concurrent writers (several tasks) still form one valid chain;
  * the correlation id of the request is written with the event and returned as X-Request-ID.
"""
import asyncio
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
from pg_helper import TempPg  # noqa: E402

_pg = TempPg()
pytestmark = pytest.mark.skipif(not _pg.url, reason="no PostgreSQL available")
os.environ.setdefault("DATABASE_URL", _pg.url or "postgresql+asyncpg://x:y@127.0.0.1:1/z")
os.environ.setdefault("JWT_SECRET", "x")
os.environ.setdefault("ENVIRONMENT", "development")


def teardown_module(_):
    _pg.stop()


@pytest.fixture
def audit(monkeypatch, tmp_path):
    """audit_log wired to this module's own database and a temporary spool folder."""
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    import audit_log
    from models import Base
    from sqlalchemy.pool import NullPool
    eng = create_async_engine(_pg.url, poolclass=NullPool)        # every asyncio.run() is a new event loop
    monkeypatch.setattr(audit_log, "AsyncSessionLocal", async_sessionmaker(eng, expire_on_commit=False))
    monkeypatch.setattr(audit_log, "SPOOL_DIR", str(tmp_path / "spool"))
    monkeypatch.setattr(audit_log, "RETRY_DELAYS", (0.01,))
    monkeypatch.setattr(audit_log, "health", {k: (None if k.startswith("last") else 0) for k in audit_log.health})

    async def reset():
        async with eng.begin() as c:
            await c.run_sync(Base.metadata.create_all)
            from sqlalchemy import text
            await c.execute(text("TRUNCATE audit_log RESTART IDENTITY"))
    asyncio.run(reset())
    yield audit_log, eng
    asyncio.run(eng.dispose())


def _sql(eng, q, **kw):
    from sqlalchemy import text

    async def go():
        async with eng.begin() as c:
            r = await c.execute(text(q), kw)
            return r.fetchall() if r.returns_rows else None
    return asyncio.run(go())


def test_events_form_a_chain_and_tampering_is_detected(audit):
    al, eng = audit

    async def write():
        for i in range(5):
            assert await al.write_audit(7, "dana", "remote_session_open", f"event {i}", "10.0.0.5", "warning",
                                        category="session", target="web-1", outcome="success", session_id=f"s{i}") == "db"
    asyncio.run(write())
    ok = asyncio.run(al.verify_chain())
    assert ok["ok"] and ok["checked"] == 5 and ok["head"] and ok["unchained_rows"] == 0
    rows = _sql(eng, "SELECT id, prev_hash, row_hash, category, target, session_id FROM audit_log ORDER BY id")
    assert rows[0][1] is None and all(rows[i][1] == rows[i - 1][2] for i in range(1, 5)), "each row points at the previous one"
    assert rows[2][3:] == ("session", "web-1", "s2")

    _sql(eng, "UPDATE audit_log SET detail = 'nothing happened' WHERE id = 3")
    bad = asyncio.run(al.verify_chain())
    assert not bad["ok"] and bad["first_bad_id"] == 3, "an edited row is found"

    _sql(eng, "UPDATE audit_log SET detail = 'event 2' WHERE id = 3")
    assert asyncio.run(al.verify_chain())["ok"], "back to the original text: the chain is whole again"

    _sql(eng, "DELETE FROM audit_log WHERE id = 4")
    gone = asyncio.run(al.verify_chain())
    assert not gone["ok"] and gone["first_bad_id"] == 5, "a deleted row breaks the link of the next one"


def test_an_inserted_row_is_detected(audit):
    al, eng = audit
    asyncio.run(al.write_audit(1, "admin", "user_created", "created bob"))
    head = _sql(eng, "SELECT row_hash FROM audit_log ORDER BY id DESC LIMIT 1")[0][0]
    _sql(eng, "INSERT INTO audit_log (user_id, username, event_type, detail, created_at, prev_hash, row_hash) "
              "VALUES (NULL, 'admin', 'user_deleted', 'forged', now(), :p, :h)", p=head, h="0" * 64)
    res = asyncio.run(al.verify_chain())
    assert not res["ok"] and res["first_bad_id"] == 2


def test_database_down_the_event_is_spooled_and_replayed_in_order(audit, monkeypatch):
    al, eng = audit
    real = al._insert
    asyncio.run(al.write_audit(1, "admin", "before", "written while the database answers"))

    async def down(ev):
        raise ConnectionRefusedError("database unreachable")
    monkeypatch.setattr(al, "_insert", down)
    where = asyncio.run(al.write_audit(2, "dana", "remote_session_open", "while the database is down", category="session"))
    assert where == "spool" and al.health["spooled"] == 1 and "unreachable" in al.health["last_error"]
    assert al.spool_pending() == 1
    assert asyncio.run(al.replay_spool()) == 0 and al.spool_pending() == 1, "still down: nothing is lost, nothing moves"

    monkeypatch.setattr(al, "_insert", real)
    asyncio.run(al.write_audit(3, "erin", "after", "written when the database is back"))
    assert asyncio.run(al.replay_spool()) == 1 and al.spool_pending() == 0
    rows = _sql(eng, "SELECT event_type, username, category FROM audit_log ORDER BY id")
    assert [r[0] for r in rows] == ["before", "after", "remote_session_open"]
    assert rows[2][1:] == ("dana", "session")
    assert asyncio.run(al.verify_chain())["ok"], "replayed events join the chain"
    assert not [f for f in os.listdir(al.SPOOL_DIR) if not f.endswith(".bad")], "the spool folder is empty again"


def test_a_partial_replay_keeps_only_what_is_not_in_yet(audit, monkeypatch):
    al, eng = audit
    real = al._insert

    async def down(ev):
        raise OSError("down")
    monkeypatch.setattr(al, "_insert", down)
    for i in range(3):
        assert asyncio.run(al.write_audit(1, "admin", f"e{i}", "")) == "spool"
    calls = {"n": 0}

    async def flaky(ev):
        calls["n"] += 1
        if calls["n"] == 2:
            raise OSError("down again")
        await real(ev)
    monkeypatch.setattr(al, "_insert", flaky)
    assert asyncio.run(al.replay_spool()) == 1
    assert al.spool_pending() == 2, "the event that went in is not replayed a second time"
    monkeypatch.setattr(al, "_insert", real)
    assert asyncio.run(al.replay_spool()) == 2
    assert [r[0] for r in _sql(eng, "SELECT event_type FROM audit_log ORDER BY id")] == ["e0", "e1", "e2"]


def test_database_and_spool_both_unavailable_counts_the_event_as_lost(audit, monkeypatch):
    al, _ = audit

    async def down(ev):
        raise OSError("down")
    monkeypatch.setattr(al, "_insert", down)
    monkeypatch.setattr(al, "SPOOL_DIR", "/proc/no-such-place/spool")
    assert asyncio.run(al.write_audit(1, "admin", "x", "")) == "lost"
    assert al.health["lost"] == 1


def test_concurrent_writers_form_one_chain(audit):
    al, eng = audit

    async def many():
        await asyncio.gather(*(al.write_audit(i % 3, "u", "api_change", f"n{i}") for i in range(40)))
    asyncio.run(many())
    res = asyncio.run(al.verify_chain())
    assert res["ok"] and res["checked"] == 40


def test_correlation_id_is_returned_and_written_with_the_event(audit, monkeypatch):
    al, eng = audit
    import httpx
    from fastapi import FastAPI, Request
    from edge import ApiEdge

    app = FastAPI()

    @app.post("/api/thing")
    async def thing(request: Request):
        await al.write_audit(1, "admin", "thing_done", "")
        return {"ok": True}

    async def go():
        t = httpx.ASGITransport(app=ApiEdge(app))
        async with httpx.AsyncClient(transport=t, base_url="http://x") as c:
            given = await c.post("/api/thing", headers={"X-Request-ID": "deploy-2026-12-26-01"})
            made = await c.post("/api/thing")
            junk = await c.post("/api/thing", headers={"X-Request-ID": "a b<script>"})
        return given, made, junk
    given, made, junk = asyncio.run(go())
    assert given.headers["x-request-id"] == "deploy-2026-12-26-01"
    assert len(made.headers["x-request-id"]) == 16
    assert junk.headers["x-request-id"] != "a b<script>", "a malformed id is replaced, never echoed"
    cids = [r[0] for r in _sql(eng, "SELECT correlation_id FROM audit_log ORDER BY id")]
    assert cids == [given.headers["x-request-id"], made.headers["x-request-id"], junk.headers["x-request-id"]]


def test_deleting_a_user_keeps_the_chain_valid_and_unknown_users_are_kept_by_name(audit):
    al, eng = audit
    from models import User

    async def add_user():
        async with al.AsyncSessionLocal() as db:
            db.add(User(id=501, username="temp", password_hash="x"))
            await db.commit()
    asyncio.run(add_user())
    assert asyncio.run(al.write_audit(501, "temp", "login_success", "")) == "db"
    assert asyncio.run(al.write_audit(999, "ghost", "login_failed", "no such user id")) == "db", "an unknown user id is not an error"
    _sql(eng, "DELETE FROM users WHERE id = 501")
    rows = _sql(eng, "SELECT user_id, username FROM audit_log ORDER BY id")
    assert rows == [(None, "temp"), (None, "ghost")]
    assert asyncio.run(al.verify_chain())["ok"], "ON DELETE SET NULL does not break the chain"
