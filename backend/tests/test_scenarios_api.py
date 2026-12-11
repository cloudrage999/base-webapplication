"""HTTP layer of Design Scenarios, in-process (httpx ASGI transport) on a real Postgres."""
import asyncio, json, os, sys
import pytest

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
os.environ.setdefault("ENVIRONMENT", "development")
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://x:y@127.0.0.1:1/z")

import httpx
from fastapi import FastAPI
from pg_helper import TempPg
from auth import get_current_user
from scenarios import api as scn_api
from scenarios.runner import Service, Deps
from scenarios.store import Store
from scenarios.fakehub import make_order_0001, price_field
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

_pg = TempPg()
pytestmark = pytest.mark.skipif(not _pg.url, reason="no PostgreSQL available")


def teardown_module(_):
    _pg.stop()


def orders(n, qty=100):
    return [make_order_0001(side="AV"[i % 2], qty=qty, price=price_field(10.0 + (i % 3) * 0.1)) for i in range(n)]


async def client_for(user):
    eng = create_async_engine(_pg.url, poolclass=NullPool)
    st = Store(eng)
    await st.ensure_schema()
    scn_api.init(Service(st, Deps(db_url=_pg.url)))
    app = FastAPI()
    app.include_router(scn_api.router)
    app.dependency_overrides[get_current_user] = lambda: user
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


async def wait(c, url, key="status", done=("done", "error", "cancelled"), n=300):
    for _ in range(n):
        r = (await c.get(url)).json()
        assert key in r, f"{url}: {r}"
        if r[key] in done:
            return r
        await asyncio.sleep(0.1)
    raise AssertionError(f"timeout on {url}: {r}")


def run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


def test_whole_tab_through_http():
    async def go():
        alice = {"user_id": 11, "username": "alice", "role": "user"}
        c = await client_for(alice)
        r0 = await c.get("/api/scenarios/status"); assert r0.status_code == 200, r0.text
        assert r0.json()["targets"] == ["hub", "sim-clean", "sim-mutated"]
        r = await c.post("/api/scenarios", json={"name": "http flow", "description": "d"})
        assert r.status_code == 201, r.text
        sid = r.json()["id"]
        assert (await c.post("/api/scenarios", json={"name": "http flow"})).status_code == 409
        # orders, a cohort expectation and a field policy in one version
        v = await c.post(f"/api/scenarios/{sid}/versions", json={
            "cohorts": [{"name": "mixed", "messages": orders(300)}, {"name": "huge", "messages": orders(20, qty=5_000_000)}],
            "rules": [{"kind": "state", "cohort": 1, "state": "rejected", "code": "102"}, {"kind": "echo"}],
            "policy": {"NMsgRepoN": {"mode": "ignore"}}, "note": "first"})
        assert v.status_code == 201 and v.json()["version"] == 1, v.text
        bad = await c.post(f"/api/scenarios/{sid}/versions", json={"cohorts": [{"name": "x", "messages": ["short"]}]})
        assert bad.status_code == 400 and "0001" in bad.text
        lst = (await c.get("/api/scenarios")).json()["scenarios"]
        assert lst[0]["name"] == "http flow" and lst[0]["order_count"] == 320
        page = (await c.get(f"/api/scenarios/{sid}/versions/1/orders?cohort=1&limit=5")).json()
        assert page["total"] == 20 and len(page["orders"]) == 5 and page["orders"][0]["qty"] == 5_000_000

        rid = (await c.post(f"/api/scenarios/{sid}/runs", json={"target": "sim-clean", "build_label": "b1"})).json()["run_id"]
        run1 = await wait(c, f"/api/scenarios/runs/{rid}")
        assert run1["status"] == "done" and run1["verdict"]["state"] == "no_baseline", run1
        assert all(x["pass"] for x in run1["rule_results"])
        ex = (await c.get(f"/api/scenarios/runs/{rid}/explore?dim=qty")).json()
        assert ex["total"] == 320 and any(col.startswith("rejected 000102") for col in ex["columns"])
        o = (await c.get(f"/api/scenarios/runs/{rid}/orders?state=rejected&limit=3")).json()
        assert o["total"] == 20 and o["orders"][0]["responses"][0]["type"] == "0144" and o["orders"][0]["responses"][0]["fields"]["CEr"] == "102"
        assert (await c.get(f"/api/scenarios/runs/{rid}/orders?state=bogus")).status_code == 400
        props = (await c.get(f"/api/scenarios/runs/{rid}/proposals")).json()["rules"]
        assert any(p["kind"] == "state" and p["cohort"] == 1 for p in props)

        # certification over HTTP -> baseline
        cert = (await c.post(f"/api/scenarios/{sid}/certify", json={"target": "sim-clean", "build_label": "b1"})).json()
        st = await wait(c, f"/api/scenarios/{sid}/certifications/{cert['group']}", key="state", done=("certified", "differs", "failed"))
        assert st["state"] == "certified"
        r1, r2 = [x["id"] for x in st["runs"]]
        assert (await c.post(f"/api/scenarios/{sid}/baselines", json={"run_id": r1, "reason": "single run"})).status_code == 409
        ok = await c.post(f"/api/scenarios/{sid}/baselines", json={"run_id": r1, "run2_id": r2, "reason": "reference build"})
        assert ok.status_code == 201 and ok.json()["certified"]

        # mutated build -> report through junit/json via a campaign
        camp = (await c.post("/api/scenarios/campaigns", json={"name": "nightly", "scenario_ids": [sid], "target": "sim-mutated", "build_label": "b2"})).json()
        cd = await wait(c, f"/api/scenarios/campaigns/{camp['id']}")
        assert cd["status"] == "done"
        junit = await c.get(f"/api/scenarios/campaigns/{camp['id']}/report?format=junit")
        assert junit.status_code == 200 and "<testsuite" in junit.text
        js = (await c.get(f"/api/scenarios/campaigns/{camp['id']}/report")).json()
        assert js["ok"] is False or cd["results"][0]["state"] in ("pass", "no_baseline")
        hist = (await c.get(f"/api/scenarios/{sid}/history")).json()["points"]
        assert len(hist) >= 3

        # export / import round trip
        doc = (await c.get(f"/api/scenarios/{sid}/export")).json()
        imp = await c.post("/api/scenarios/import", json=doc)
        assert imp.status_code == 201 and imp.json()["name"] == "http flow (2)"
        again = (await c.get(f"/api/scenarios/{imp.json()['id']}/versions/1/orders?limit=1")).json()
        assert again["total"] == 320
        want = (await c.get(f"/api/scenarios/{sid}/expected")).json()
        got = (await c.get(f"/api/scenarios/{imp.json()['id']}/expected")).json()
        assert got["expected"] == want["expected"] and got["counts"] == want["counts"]      # expected results travel with the scenario
        assert (await c.post("/api/scenarios/import", json={"format": "other"})).status_code == 400

        # privacy: another user cannot see it until shared
        bob = await client_for({"user_id": 12, "username": "bob", "role": "user"})
        assert (await bob.get(f"/api/scenarios/{sid}")).status_code == 403
        assert all(x["id"] != sid for x in (await bob.get("/api/scenarios")).json()["scenarios"])
        assert (await c.patch(f"/api/scenarios/{sid}", json={"shared": True})).status_code == 200
        assert (await bob.get(f"/api/scenarios/{sid}")).status_code == 200
        assert (await bob.delete(f"/api/scenarios/{sid}")).status_code == 403
        # the draft autosave
        assert (await c.put(f"/api/scenarios/{sid}/draft", json={"cohorts": []})).status_code == 200
        assert (await c.get(f"/api/scenarios/{sid}")).json()["draft"] == {"cohorts": []}
        st = (await c.post("/api/scenarios/selftest")).json()
        assert st["ok"] and len(st["checks"]) >= 8
        assert (await c.delete(f"/api/scenarios/{sid}")).status_code == 200
        assert (await c.get(f"/api/scenarios/{sid}")).status_code == 404
    run(go())


def test_bases_expected_results_and_run_edits_through_http():
    async def go():
        u = {"user_id": 21, "username": "bob", "role": "user"}
        c = await client_for(u)
        ids = []
        for nm in ("base scenario", "candidate"):
            sid = (await c.post("/api/scenarios", json={"name": nm})).json()["id"]
            v = await c.post(f"/api/scenarios/{sid}/versions", json={"cohorts": [{"name": "ok", "messages": orders(30)}, {"name": "huge", "messages": orders(10, qty=5_000_000)}]})
            assert v.status_code == 201, v.text
            ids.append(sid)
        b_sid, c_sid = ids
        rb = (await c.post(f"/api/scenarios/{b_sid}/runs", json={"target": "sim-clean"})).json()["run_id"]
        assert (await wait(c, f"/api/scenarios/runs/{rb}"))["status"] == "done"
        # a base must be a finished run; the scenario default is copied onto new runs
        assert (await c.patch(f"/api/scenarios/{c_sid}", json={"base_run_id": "nope"})).status_code == 404
        assert (await c.patch(f"/api/scenarios/{c_sid}", json={"base_run_id": rb})).status_code == 200
        rc = (await c.post(f"/api/scenarios/{c_sid}/runs", json={"target": "sim-clean"})).json()["run_id"]
        run_c = await wait(c, f"/api/scenarios/runs/{rc}")
        assert run_c["base_run_id"] == rb
        # cross-scenario comparison by order position
        cmp = (await c.get(f"/api/scenarios/runs/{rb}/compare/{rc}")).json()
        assert cmp["identical"] is True
        d = (await c.get(f"/api/scenarios/{b_sid}/details")).json()
        assert d["orders"] == 40 and d["runs"] == 1 and d["baseline_for"] == [{"id": c_sid, "name": "candidate"}] and len(d["cohorts"]) == 2
        # rename / re-base / clear
        assert (await c.patch(f"/api/scenarios/runs/{rc}", json={"name": "renamed", "base_run_id": ""})).status_code == 200
        r2 = (await c.get(f"/api/scenarios/runs/{rc}")).json()
        assert r2["name"] == "renamed" and r2["base_run_id"] is None
        assert (await c.patch(f"/api/scenarios/runs/{rc}", json={"base_run_id": rc})).status_code == 400
        # expected results: hub accepts cohort 0, rejects cohort 1 (0144, code 102)
        e0 = (await c.get(f"/api/scenarios/{c_sid}/expected")).json()
        assert e0["expected"] is None and e0["orders"] == 40
        bad = await c.put(f"/api/scenarios/{c_sid}/expected", json={"default": "maybe"})
        assert bad.status_code == 400
        ok = await c.put(f"/api/scenarios/{c_sid}/expected", json={"cohorts": {"0": "pass", "1": "fail"}})
        assert ok.json()["counts"] == {"pass": 30, "fail": 10, "unset": 0}
        chk = (await c.get(f"/api/scenarios/runs/{rc}/expected-check")).json()
        assert chk["set"] and chk["result"]["pass"] and chk["mismatches"] == []
        await c.put(f"/api/scenarios/{c_sid}/expected", json={"cohorts": {"1": "pass"}, "ranges": [[0, 1, "fail"]]})
        chk = (await c.get(f"/api/scenarios/runs/{rc}/expected-check")).json()
        assert not chk["result"]["pass"] and chk["result"]["violations"] == 12 and chk["mismatches"][0]["got"].startswith("accepted")
        mx = (await c.get(f"/api/scenarios/{c_sid}/outcomes?runs={rc}&only=bad&limit=5")).json()
        assert mx["total"] == 12 and mx["expected_set"] and len(mx["orders"]) == 5 and mx["runs"][0]["mismatched"] == 12
        assert all(isinstance(o.get("request"), list) for o in mx["orders"])
        first = mx["orders"][0]
        assert first["expected"] in ("pass", "fail") and first["cells"][0]["match"] is False and first["order"]["isin"]
        assert (await c.get(f"/api/scenarios/{c_sid}/outcomes?runs=")).status_code == 400
        rp = await c.get(f"/api/scenarios/runs/{rc}/report")
        assert "Each order: expected against what happened" in rp.text and "Not as expected" in rp.text and "order(s) listed" in rp.text
        # adopting a run's behaviour, then a new run is judged against it automatically
        adopt = await c.post(f"/api/scenarios/{c_sid}/expected/from-run/{rc}")
        assert adopt.json()["counts"] == {"pass": 30, "fail": 10, "unset": 0}
        rd = (await c.post(f"/api/scenarios/{c_sid}/runs", json={"target": "sim-clean"})).json()["run_id"]
        run_d = await wait(c, f"/api/scenarios/runs/{rd}")
        assert any(x["id"] == "expected" and x["pass"] and x["checked"] == 40 for x in run_d["rule_results"]), run_d["rule_results"]
        rep = await c.get(f"/api/scenarios/compare-report?runs={rc},{rd}&base={rb}")
        assert rep.status_code == 200 and "Comparison report" in rep.text
        mx2 = (await c.get(f"/api/scenarios/{c_sid}/outcomes?runs={rc},{rd}&only=bad")).json()
        assert mx2["total"] == 0 and mx2["runs"][1]["mismatched"] == 0 and "the runs agree with each other" in rep.text
        # --- per order-type settings, expected response fields, per-order edits, expected database values
        cat = (await c.get("/api/scenarios/response-fields")).json()
        m172 = next(m for m in cat["messages"] if m["msg"] == "0172")
        assert any(f["name"] == "DSaiOM" and f["datetime"] for f in m172["fields"]) and any(f["name"] == "QTitTotOM" and not f["datetime"] for f in m172["fields"])
        cur = (await c.get(f"/api/scenarios/{c_sid}/expected")).json()
        assert cur["type_counts"]["0001"] == 40 and cur["type_counts"]["0003"] == 0
        marks = {k: cur["expected"][k] for k in ("default", "cohorts", "ranges")}
        rsp = (await c.get(f"/api/scenarios/{c_sid}/orders/0/responses?run={rd}")).json()
        qv = next(f["value"] for r_ in rsp["responses"] if r_["msg"] == "0172" for f in r_["fields"] if f["name"] == "QTitTotOM")
        assert qv
        types = {"0001": {"outcome": None, "accept": ["0172"], "reject": ["0144", "0147"], "compare": {"mode": "selected", "fields": [{"msg": "0172", "field": "QTitTotOM", "expected": None}]}}}
        put = await c.put(f"/api/scenarios/{c_sid}/expected", json={**marks, "types": types, "order_fields": {"0": [{"msg": "0172", "field": "QTitTotOM", "value": qv}]},
                                                                      "db": [{"table": "nsc_tccpositions", "column": "cval", "expected": "1", "key_column": "cid", "key_value": "7"}]})
        assert put.status_code == 200, put.text
        got = put.json()["expected"]
        assert got["db"][0]["table"] == "NSC_TCCPOSITIONS" and got["types"]["0001"]["compare"]["mode"] == "selected"
        chk = (await c.get(f"/api/scenarios/runs/{rd}/expected-check")).json()
        assert chk["field_checks"]["checked"] == 1 and chk["field_checks"]["mismatched_orders"] == 0
        # marks sent without the extras keep them; a wrong value is caught and shown against the actual one
        await c.put(f"/api/scenarios/{c_sid}/expected", json=marks)
        assert (await c.get(f"/api/scenarios/{c_sid}/expected")).json()["expected"]["db"]
        wrong = {"0": [{"msg": "0172", "field": "QTitTotOM", "value": "424242"}]}
        await c.put(f"/api/scenarios/{c_sid}/expected", json={**marks, "order_fields": wrong})
        chk = (await c.get(f"/api/scenarios/runs/{rd}/expected-check")).json()
        assert chk["field_checks"]["mismatched_orders"] == 1 and chk["field_checks"]["orders"][0]["items"][0]["actual"] == qv
        mxf = (await c.get(f"/api/scenarios/{c_sid}/outcomes?runs={rd}&only=bad")).json()
        assert mxf["total"] >= 1 and mxf["orders"][0]["position"] == 0 and mxf["orders"][0]["cells"][0]["fields"][0] == {"msg": "0172", "field": "QTitTotOM", "actual": qv, "expected": "424242", "ok": False}
        assert "Expected response field values" in (await c.get(f"/api/scenarios/runs/{rd}/report")).text
        # the person chose which fields count for 0001: nothing else is compared, dates included only when chosen
        await c.put(f"/api/scenarios/{c_sid}/expected", json={**marks, "types": types})
        for badbody in ({"types": {"0009": {}}}, {"types": {"0001": {"compare": {"mode": "selected", "fields": [{"msg": "0172", "field": "NoSuch"}]}}}},
                        {"db": [{"table": "a;drop table x", "column": "c", "expected": "1"}]}, {"order_fields": {"999": [{"msg": "0172", "field": "QTitTotOM", "value": "1"}]}}):
            assert (await c.put(f"/api/scenarios/{c_sid}/expected", json={**marks, **badbody})).status_code == 400, badbody
        # the database check: identifiers are validated, values are bound, rows are compared as text or numbers
        from scenarios import dbcheck

        async def fake(_c, sql, params=None):
            assert sql.startswith("SELECT * FROM (SELECT CVAL FROM NSC_TCCPOSITIONS WHERE CID = :kv) WHERE ROWNUM <=") and params == {"kv": "7"}
            return [("1.0",), (1,)]
        entry = got["db"][0]
        ok_ = await dbcheck.run_checks(1, [entry], execute=fake, creds=object())
        assert ok_["ok"] and ok_["results"][0]["result"] == "pass"

        async def other(_c, sql, params=None):
            return [("2",)]

        async def boom(_c, sql, params=None):
            raise RuntimeError("ORA-00942: table or view does not exist\nHelp: https://x")
        assert (await dbcheck.run_checks(1, [entry], execute=other, creds=object()))["results"][0]["actual"] == ["2"]
        res_err = (await dbcheck.run_checks(1, [entry], execute=boom, creds=object()))["results"][0]
        assert res_err["result"] == "error" and res_err["error"] == "ORA-00942: table or view does not exist"
        # deleting the base run clears the links
        assert (await c.delete(f"/api/scenarios/runs/{rb}")).status_code == 200
        assert (await c.get(f"/api/scenarios/runs/{rd}")).json()["base_run_id"] is None
        assert (await c.get(f"/api/scenarios/{c_sid}")).json()["base_run_id"] is None
        await c.aclose()
    run(go())


def test_store_repairs_missing_columns():
    """A database made by an older schema (no base_run_id) must repair itself instead of failing 'column does not exist'."""
    from sqlalchemy import text
    from scenarios.store import Store

    async def go():
        eng = create_async_engine(_pg.url, poolclass=NullPool)
        st = Store(eng)
        await st.ensure_schema()
        async with eng.begin() as c:
            await c.execute(text("DROP INDEX IF EXISTS scn_runs_base_idx"))
            await c.execute(text("ALTER TABLE scn_runs DROP COLUMN base_run_id"))
        assert await st.list_runs(limit=1) is not None         # selects base_run_id: heals, then works
        async with eng.connect() as c:
            assert (await c.execute(text("SELECT count(*) FROM information_schema.columns WHERE table_name='scn_runs' AND column_name='base_run_id'"))).scalar() == 1
        await eng.dispose()
    asyncio.run(go())
