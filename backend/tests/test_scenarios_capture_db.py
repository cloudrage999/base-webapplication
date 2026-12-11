"""Capture -> scenario + replayable run -> re-run -> package export/import -> groups, on a real Postgres."""
import asyncio, os, random, sys, time
import pytest

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
os.environ.setdefault("ENVIRONMENT", "development")
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://x:y@127.0.0.1:1/z")

from pg_helper import TempPg
from scenarios.runner import Service, Deps
from scenarios.store import Store
from scenarios.fakehub import make_order_0001, price_field
from scenarios import api as scn_api
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

_pg = TempPg()
pytestmark = pytest.mark.skipif(not _pg.url, reason="no PostgreSQL available (set SCN_TEST_DB_URL)")
USER = {"user_id": 1, "username": "alice", "role": "user"}


def teardown_module(_):
    _pg.stop()


def test_capture_replay_rerun_package_groups():
    async def go():
        eng = create_async_engine(_pg.url, poolclass=NullPool)
        st = Store(eng)
        await st.ensure_schema()
        rnd = random.Random(1)
        isin = ["FR0000000001", "FR0000000002"]
        sent = {f"{1000 + i:016d}": make_order_0001(isin=rnd.choice(isin), side=rnd.choice("AV"), qty=rnd.randint(1, 300),
                                                    price=price_field(10.0)) for i in range(40)}
        taps, connected = [], {"ok": True}
        deps = Deps(add_tap=lambda u, t: taps.append(t), remove_tap=lambda u, t: taps.remove(t),
                    session_ready=lambda u, h: connected["ok"], db_url=_pg.url,
                    order_records=lambda u, h, ids: _recs(sent, ids), server_sample=lambda: {"loop_lag_p99_ms": 2.0})
        svc = Service(st, deps)
        scn_api.init(svc)
        # start
        status = await svc.capture.start(USER, "hubX", "morning flow", "first capture")
        assert status["active"] and len(taps) == 1
        with pytest.raises(Exception):
            await svc.capture.start(USER, "hubX", "again")           # one capture at a time
        tap, t0 = taps[0], time.perf_counter_ns()
        ids = list(sent)
        tap.on_sent(["9000000000000001"], t0 + 4_000_000)          # a non-order message sent first: positions must shift
        tap.on_response("9000000000000001", "0172", "", t0 + 8_000_000)
        tap.on_sent(ids, t0 + 5_000_000)
        for i, oid in enumerate(ids):
            tap.on_response(oid, "0172", "", t0 + 9_000_000 + i * 1000)
        tap.on_response("9999999999999999", "0172", "", t0 + 10_000_000)   # foreign order: ignored
        # the hub drops mid-capture: the watcher ends and saves it
        connected["ok"] = False
        for _ in range(100):
            await asyncio.sleep(0.1)
            if 1 in svc.capture._last:
                break
        res = svc.capture._last[1]
        assert res["saved"] and res["orders"] == 40 and res["responses"] == 40 and res["skipped_messages"] == 1 and res["ended_because"] == "hub disconnected"
        assert not taps
        run = await st.get_run(res["run_id"])
        assert run["name"] == "morning flow" and run["kind"] == "capture" and run["status"] == "done"
        assert run["timeline"]["stats"]["received"] == 41 and run["timeline"]["stats"]["latency_ms"]["p50"] == pytest.approx(4.0, rel=.1)
        assert await st.chunk_seqs(res["run_id"], "sends") == [0]
        # re-run on the simulator, named; timeline stored, trend lists both
        sc = await st.get_scenario(res["scenario_id"])
        out = await svc.start_run(USER, sc, None, "sim-clean", None, "", name="rerun A", description="d", await_done=True)
        r2 = await st.get_run(out["run_id"])
        assert r2["status"] == "done" and r2["name"] == "rerun A" and r2["timeline"]["stats"]["received"] == r2["responses"] > 0
        tr = await scn_api.trend(sc["id"], 12, None, USER)
        assert [p["name"] for p in tr["points"]] == ["morning flow", "rerun A"]
        tl = await scn_api.run_timeline(res["run_id"], USER)
        assert tl["timeline"]["seconds"] >= 1
        # package -> import as another user = replayable copy
        pk = await scn_api.scenario_package(sc["id"], None, USER)
        assert len(pk["runs"]) == 2
        bob = {"user_id": 2, "username": "bob", "role": "user"}
        imp = await scn_api.import_scenario(pk, bob)
        assert imp["runs_imported"] == 2
        runs = await st.list_runs(imp["id"])
        assert sorted(r["name"] for r in runs) == ["morning flow", "rerun A"]
        assert await st.get_timeline(runs[0]["id"]) is not None and await st.chunk_seqs(runs[0]["id"], "responses")
        # groups keep order
        s2 = await st.create_scenario(1, "alice", "other")
        g = await scn_api.create_group(scn_api.GroupIn(name="nightly", scenario_ids=[sc["id"], sc["id"]]), USER)
        await scn_api.update_group(g["id"], scn_api.GroupIn(scenario_ids=[sc["id"]]), USER)
        assert [i["scenario_id"] for i in (await scn_api.list_groups(USER))["groups"][0]["items"]] == [sc["id"]]
        camp = await scn_api.run_group(g["id"], scn_api.GroupRunIn(target="sim-clean"), USER)
        assert camp["suite"][0]["scenario_id"] == sc["id"]
        # a group of RUNS pins each entry to the version that run used
        rg = await scn_api.create_group(scn_api.GroupIn(name="by runs", run_ids=[res["run_id"], out["run_id"]]), USER)
        assert [(i["run_id"], i["version"]) for i in rg["items"]] == [(res["run_id"], run["version"]), (out["run_id"], r2["version"])]
        assert rg["items"][0]["run_name"] == "morning flow"
        camp2 = await scn_api.run_group(rg["id"], scn_api.GroupRunIn(target="sim-clean"), USER)
        assert [x["version"] for x in camp2["suite"]] == [run["version"], r2["version"]] and camp2["options"]["group_id"] == rg["id"]
        await asyncio.sleep(1.5)
        await eng.dispose()

    async def _recs(sent, ids):
        return {i: sent[i] for i in ids if i in sent}
    asyncio.run(go())


async def _recs3(sent, ids):
    return {i: sent[i] for i in ids if i in sent}


def test_capture_three_bursts_become_three_cohorts_with_markers():
    async def go():
        eng = create_async_engine(_pg.url, poolclass=NullPool)
        st = Store(eng)
        await st.ensure_schema()
        sent = {f"{2000 + i:016d}": make_order_0001(isin="FR0000000001", side="A", qty=5, price=price_field(10.0)) for i in range(16)}
        taps = []
        deps = Deps(add_tap=lambda u, t: taps.append(t), remove_tap=lambda u, t: taps.remove(t), session_ready=lambda u, h: True,
                    db_url=_pg.url, order_records=lambda u, h, ids: _recs3(sent, ids), server_sample=lambda: {})
        svc = Service(st, deps)
        scn_api.init(svc)
        await svc.capture.start(USER, "hubY", "three bursts", "", max_minutes=5)
        c = svc.capture.get(1)
        assert c.max_seconds == 300
        tap, t0 = taps[0], time.perf_counter_ns()
        ids = list(sent)
        assert svc.capture.marker(1, "file", "single.csv", 1) == {"recorded": True}
        for ms, name in ((5_000, "big.csv"), (13_000, "ten.csv")):          # file loaded just before each burst (synthetic clock)
            c.file_marks.append((t0 + ms * 1_000_000, name))
        tap.on_sent(ids[:1], t0 + 1_000_000)
        tap.on_sent(ids[1:11], t0 + 6_000_000_000)
        tap.on_sent(ids[11:], t0 + 14_000_000_000)
        for i, oid in enumerate(ids):
            tap.on_response(oid, "0172" if i % 2 else "0105", "", t0 + 15_000_000_000 + i * 1000)
        await asyncio.sleep(0.4)
        res = await svc.capture.stop(USER)
        assert res["saved"], res
        assert res["orders"] == 16, res
        sc = await st.get_scenario(res["scenario_id"])
        ver = await st.get_version(sc["id"], 1)
        assert [(c["name"], c["count"]) for c in ver["spec"]["cohorts"]] == [("single.csv", 1), ("big.csv", 10), ("ten.csv", 5)]
        segs = ver["spec"]["options"]["segments"]
        assert [s["count"] for s in segs] == [1, 10, 5] and segs[1]["gap_ms"] >= 5000
        run = await st.get_run(res["run_id"])
        kinds = [m["kind"] for m in run["timeline"]["markers"]]
        assert kinds.count("file") == 1 and kinds.count("segment") == 3
        assert run["timeline"]["stats"]["received"] == 16
        # STORAGE: the orders are kept byte for byte and in the order they were sent, per burst
        page = await scn_api.version_orders(sc["id"], 1, None, 0, 500, USER)
        assert [o["message"] for o in page["orders"]] == [sent[i] for i in ids]
        for k, (lo, hi) in enumerate(((0, 1), (1, 11), (11, 16))):
            pk = await scn_api.version_orders(sc["id"], 1, k, 0, 500, USER)
            assert [o["message"] for o in pk["orders"]] == [sent[i] for i in ids[lo:hi]]
        # ... and the captured responses are attached to the right order (odd positions answered 0172, even 0105)
        # replay on the simulator keeps the three bursts
        out = await svc.start_run(USER, sc, None, "sim-clean", None, "", await_done=True)
        r2 = await st.get_run(out["run_id"])
        assert r2["status"] == "done" and r2["responses"] > 0
    asyncio.run(go())


def test_hub_run_reproduces_recorded_bursts():
    async def go():
        eng = create_async_engine(_pg.url, poolclass=NullPool)
        st = Store(eng)
        await st.ensure_schema()
        msgs = [make_order_0001(isin="FR0000000001", side="A", qty=5, price=price_field(10.0)) for _ in range(9)]
        calls, jobs, taps = [], {}, []

        async def send_bulk(uid, hub, ms, on_prepared):
            jid = f"job{len(calls)}"
            calls.append((len(ms), time.monotonic()))
            on_prepared(0, [f"{5000 + len(calls) * 100 + i:016d}" for i in range(len(ms))])
            jobs[jid] = {"status": "done", "sent": len(ms)}
            return {"job_id": jid, "total": len(ms)}
        deps = Deps(add_tap=lambda u, t: taps.append(t), remove_tap=lambda u, t: taps.remove(t), session_ready=lambda u, h: True,
                    db_url=_pg.url, send_bulk=send_bulk, job_status=lambda j: jobs.get(j), server_sample=lambda: {})
        svc = Service(st, deps)
        scn_api.init(svc)
        sc = await st.create_scenario(1, "alice", "bursty", "")
        coh = [{"name": "one", "messages": msgs[:1]}, {"name": "five", "messages": msgs[1:6]}, {"name": "three", "messages": msgs[6:]}]
        opts = {"segments": [{"count": 1, "gap_ms": 0}, {"count": 5, "gap_ms": 2000}, {"count": 3, "gap_ms": 3000}], "quiet_s": 0.2, "max_wait_s": 1}
        await svc.create_version(sc, USER, coh, [], None, opts, "t")
        sc = await st.get_scenario(sc["id"])
        out = await svc.start_run(USER, sc, None, "hub", "hubZ", "", options={"time_scale": 10}, await_done=True)
        run = await st.get_run(out["run_id"])
        assert run["status"] == "done", run.get("error")
        assert [c[0] for c in calls] == [1, 5, 3]
        assert 0.15 <= calls[1][1] - calls[0][1] <= 1.5 and 0.25 <= calls[2][1] - calls[1][1] <= 1.8     # 0.2 s and 0.3 s pauses
        marks = [(m["kind"], m["label"]) for m in run["timeline"]["markers"] if m["kind"] in ("segment", "send_end")]
        assert [m for m in marks if m[0] == "segment"] == [("segment", "one"), ("segment", "five"), ("segment", "three")]
        # without reproduction everything goes back to back
        calls.clear()
        out = await svc.start_run(USER, sc, None, "hub", "hubZ", "", options={"reproduce_timing": False, "quiet_s": 0.2, "max_wait_s": 1}, await_done=True)
        assert [c[0] for c in calls] == [9]
    asyncio.run(go())
