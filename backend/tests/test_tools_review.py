import os, sys, asyncio
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://x:y@127.0.0.1:1/z")
os.environ.setdefault("JWT_SECRET", "x")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
import redis.asyncio as aioredis
import auth, oracle_refdata as o


def test_session_index_written_and_revoked(monkeypatch):
    async def go():
        r = aioredis.from_url("redis://localhost:6390/0", decode_responses=True)
        await r.flushdb()
        monkeypatch.setattr(auth, "control_redis", r)
        monkeypatch.setattr(auth, "redis_client", r)
        import placement
        async def slot(*a, **k): return 1
        monkeypatch.setattr(placement, "pick_slot", slot)
        monkeypatch.setenv("SESSION_SINGLE", "0")      # this test is about the per-user index, not the one-session rule
        t1 = await auth.create_token(42, "u", "user")
        t2 = await auth.create_token(42, "u", "user")
        assert await r.smembers("user_sessions:42") == {t1, t2}
        assert await r.exists(f"session:{t1}")
        await r.aclose()
    asyncio.run(go())


class C:
    user = "u"; password = "p"; dsn = "d"; privileged = False


def test_positions_never_uncapped_and_no_analytic_count(monkeypatch):
    seen = []
    async def fake(creds, sql, params=None, arraysize=None, transform=None, info=None):
        seen.append(sql)
        return transform([]) if transform else []
    monkeypatch.setattr(o, "_execute_query", fake)
    r = asyncio.run(o.query_positions(C(), "", limit=0))
    assert "ROWNUM <=" in seen[0] and "COUNT(*) OVER" not in seen[0]
    assert r["rows"] == [] and r["capped"] is False


def test_positions_columnar_format_matches_object_format(monkeypatch):
    raw = [(" IRO1 ", "123456 ", "B01", None, 7), ("IRO2", "999", "B02", 3, 9)]
    async def fake(creds, sql, params=None, arraysize=None, transform=None, info=None):
        return transform(raw) if transform else raw
    monkeypatch.setattr(o, "_execute_query", fake)
    objs = asyncio.run(o.query_positions(C(), "", limit=10))["rows"]
    cols = asyncio.run(o.query_positions(C(), "", limit=10, columnar=True))["rows"]
    assert cols == [["IRO1", "123456", "B01", "0", "7"], ["IRO2", "999", "B02", "3", "9"]]
    for a, b in zip(objs, cols):            # the browser rebuilds the same object from the compact row
        assert (a["cisin"], a["account"], a["broker"], a["short_sell_pos"], a["ownership_pos"]) == tuple(b)
        assert int(a["available_qty"]) == int(b[4]) - int(b[3]) and a["eligible_for_sell"] == (int(b[4]) > int(b[3]))


def test_huge_oracle_numbers_stay_exact_and_travel_as_strings(monkeypatch):
    big_ss, big_ow = 999999997000000002, 999999999999999999       # from the real table: a double would turn these into ...000 / 1e18
    async def fake(creds, sql, params=None, arraysize=None, transform=None, info=None, exact_numbers=True):
        rows = [("IRO1", "ACC1", "B01", big_ss, big_ow)]
        return transform(rows) if transform else rows
    monkeypatch.setattr(o, "_execute_query", fake)
    r = asyncio.run(o.query_positions(C(), "", limit=10, columnar=True))["rows"][0]
    assert r[3] == "999999997000000002" and r[4] == "999999999999999999"
    d = asyncio.run(o.query_positions(C(), "", limit=10))["rows"][0]
    assert d["available_qty"] == str(big_ow - big_ss) and d["eligible_for_sell"] is True
    s = asyncio.run(o.search_positions(C(), "ACC"))[0]
    assert s["short_sell_pos"] == "999999997000000002" and s["ownership_pos"] == "999999999999999999"
    assert o.wire_int(2 ** 53) == str(2 ** 53) and o.wire_int(2 ** 53 - 1) == 2 ** 53 - 1 and o.wire_int(12.5) == 12.5
    assert o._exact_num(__import__("decimal").Decimal("999999999999999999")) == 999999999999999999
    assert o._exact_num(__import__("decimal").Decimal("12.50")) == 12.5 and o._exact_num(None) is None
