"""Design Scenarios end to end on a real Postgres: versions, simulated-hub runs, grading, certification,
baselines, regression detection, campaigns, reports.  The simulated hub stands in for a real one."""
from datetime import datetime as _dt, timezone as _tz


def _utc_today():
    """The product compares expiry dates in UTC; so must the test (local midnight differs from UTC midnight)."""
    return _dt.now(_tz.utc).date()


import asyncio, json, os, random, sys
import pytest

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
os.environ.setdefault("ENVIRONMENT", "development")
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://x:y@127.0.0.1:1/z")

from pg_helper import TempPg
from scenarios import analysis, runner
from scenarios.runner import Service, Deps, ScnError
from scenarios.store import Store
from scenarios.fakehub import make_order_0001, price_field
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

_pg = TempPg()
pytestmark = pytest.mark.skipif(not _pg.url, reason="no PostgreSQL available (set SCN_TEST_DB_URL)")


def teardown_module(_):
    _pg.stop()


USER = {"user_id": 1, "username": "alice", "role": "user"}
OTHER = {"user_id": 2, "username": "bob", "role": "user"}
ADMIN = {"user_id": 3, "username": "root", "role": "admin"}


def cohorts(seed=3):
    rnd = random.Random(seed)
    isin = ["FR0000000001", "FR0000000002"]
    a = [make_order_0001(isin=rnd.choice(isin), side=rnd.choice("AV"), qty=rnd.randint(1, 300), price=price_field(round(rnd.uniform(9.5, 10.5), 2))) for _ in range(800)]
    b = [make_order_0001(isin=isin[0], side="A", qty=2_000_000, price=price_field(10)) for _ in range(50)]
    c = [make_order_0001(isin=isin[1], side="V", qty=10, price=price_field(rnd.uniform(901, 999))) for _ in range(60)]
    return [{"name": "crossing flow", "messages": a, "source": "generate", "seed": seed},
            {"name": "too big", "messages": b}, {"name": "price 901-999", "messages": c}]


RULES = [{"kind": "state", "cohort": 1, "state": "rejected", "code": "102", "label": "oversize rejected"},
         {"kind": "echo"}, {"kind": "fill_qty"}, {"kind": "fill_price"}]


@pytest.fixture()
def svc():
    async def make():
        eng = create_async_engine(_pg.url, poolclass=NullPool)
        st = Store(eng)
        await st.ensure_schema()
        await st.ensure_schema()                 # idempotent
        events = []
        s = Service(st, Deps(audit=lambda u, e, d: events.append((u["username"], e, d)), db_url=_pg.url))
        s.events = events
        return s
    return asyncio.run(make())


def run(coro):
    return asyncio.get_event_loop_policy().new_event_loop().run_until_complete(coro)


async def new_scenario(s, name, user=USER):
    sc = await s.store.create_scenario(user["user_id"], user["username"], name)
    await s.create_version(sc, user, cohorts(), RULES, None, None, "first")
    return await s.store.get_scenario(sc["id"])


def test_full_flow_certify_baseline_detect_regression(svc):
    async def go():
        s = svc
        sc = await new_scenario(s, "flow")
        assert sc["current_version"] == 1
        # versions share the blob when only grading config changes
        v2 = await s.create_version(sc, USER, [{"name": "crossing flow"}, {"name": "too big"}, {"name": "price 901-999"}], RULES + [{"kind": "aggregate", "metric": "fills", "op": ">=", "value": 1}], None, None, "more rules")
        assert v2 == 2 and (await s.store.get_version(sc["id"], 2))["orders_from"] == 1
        assert len(await s.store.load_orders(sc["id"], 2)) == 910
        sc = await s.store.get_scenario(sc["id"])

        # design run on the clean simulator
        ref = await s.start_run(USER, sc, None, "sim-clean", None, "build-1", "design", await_done=True)
        r = await s.store.get_run(ref["run_id"])
        assert r["status"] == "done", r["error"]
        assert r["verdict"]["state"] == "no_baseline" and r["verdict"]["expectations"]["failed"] == 0
        assert r["summary"]["orders"] == 910 and r["responses"] > 910
        assert [rr["pass"] for rr in r["rule_results"]] == [True] * 5

        # certification: two clean runs agree
        cert = await s.start_certification(USER, sc, None, "sim-clean", None, "build-1")
        await s.wait_run(cert["run1"])
        for _ in range(100):
            c = await s.certification(sc["id"], cert["group"], USER)
            if c["state"] != "running":
                break
            await asyncio.sleep(0.1)
        assert c["state"] == "certified", c
        r1, r2 = [x["id"] for x in c["runs"]]
        with pytest.raises(ScnError):                       # single run needs the explicit flag
            await s.approve_baseline(USER, sc, r1, None, "ok")
        with pytest.raises(ScnError):
            await s.approve_baseline(USER, sc, r1, r2, "")  # a reason is required
        out = await s.approve_baseline(USER, sc, r1, r2, "reference build")
        assert out["certified"] and s.events[-1][1] == "scenario_baseline_approved"

        # same build again: passes against the baseline
        ref = await s.start_run(USER, sc, None, "sim-clean", None, "build-1b", "regression", await_done=True)
        r = await s.store.get_run(ref["run_id"])
        assert r["verdict"]["state"] == "pass" and r["verdict"]["baseline"] == "same", r["verdict"]
        assert ref["expected_total"] == r["responses"]

        # mutated build: expectations still hold, behaviour differs -> review, with difference classes
        ref = await s.start_run(USER, sc, None, "sim-mutated", None, "build-2", "regression", await_done=True)
        r = await s.store.get_run(ref["run_id"])
        v = r["verdict"]
        assert v["state"] in ("review", "incomplete"), v
        if v["state"] == "incomplete":                      # the mutated hub emits fewer responses: that is also a detected change
            assert r["responses"] != ref["expected_total"]
        else:
            assert v["diff_orders"] > 0
            keys = {c["key"] for c in v["comparison"]["classes"]}
            assert "signature|0172|0144" in keys

        # a hub that is not fresh is flagged instead of reporting false regressions
        ref = await s.start_run(USER, sc, None, "sim-clean", None, "build-3", "regression", {"sim_start_seq": 5000}, await_done=True)
        assert (await s.store.get_run(ref["run_id"]))["verdict"]["state"] == "env_not_clean"

        # known issue flow: a baseline that violates its own expectation needs an acknowledgement
        bad_rules = RULES + [{"kind": "count", "cohort": 2, "state": "rejected", "count": 60, "id": "wrong"}]
        await s.create_version(sc, USER, [{"name": "crossing flow"}, {"name": "too big"}, {"name": "price 901-999"}], bad_rules, None, None, "bad expectation")
        sc = await s.store.get_scenario(sc["id"])
        ref = await s.start_run(USER, sc, None, "sim-clean", None, "build-1", "design", await_done=True)
        rid = ref["run_id"]
        with pytest.raises(ScnError) as e:
            await s.approve_baseline(USER, sc, rid, None, "accept it", allow_uncertified=True)
        assert e.value.status == 409 and "known-issue" in str(e.value.detail)
        out = await s.approve_baseline(USER, sc, rid, None, "accept it", allow_uncertified=True,
                                       known_issue={"reference": "JIRA-1", "expires": "2099-01-01", "rules": ["wrong"]})
        # date far in the future is refused (max one year)
    with pytest.raises(ScnError) as ei:
        run(go())
    assert ei.value.status == 400 and "expiry" in str(ei.value.detail)


def test_known_issue_waiver_and_expiry(svc):
    async def go():
        from datetime import date, timedelta
        s = svc
        sc = await new_scenario(s, "ki")
        await s.create_version(sc, USER, [{"name": "a"}, {"name": "b"}, {"name": "c"}], RULES + [{"kind": "count", "cohort": 2, "state": "rejected", "count": 60, "id": "wrong"}], None, None, "x")
        sc = await s.store.get_scenario(sc["id"])
        rid = (await s.start_run(USER, sc, None, "sim-clean", None, "b", "design", await_done=True))["run_id"]
        soon = str(_utc_today() + timedelta(days=30))
        await s.approve_baseline(USER, sc, rid, None, "known", allow_uncertified=True, known_issue={"reference": "R-9", "expires": soon, "rules": ["wrong"]})
        r = await s.store.get_run((await s.start_run(USER, sc, None, "sim-clean", None, "b2", "regression", await_done=True))["run_id"])
        assert r["verdict"]["state"] == "pass" and r["verdict"]["expectations"]["waived"] == 1
        # expired waiver -> the failing rule counts again
        b = await s.store.active_baseline(sc["id"])
        ki = analysis.known_issue_status(b["known_issue"], today=_utc_today() + timedelta(days=40))
        assert ki["expired"] and not ki["active"]
        v = analysis.make_verdict([{"id": "wrong", "pass": False}], {**b, "known_issue": b["known_issue"]}, "same", {"identical": True, "diff_orders": 0},
                                  {"purpose": "regression", "responses": 5, "expected_total": 5}, {}, None)
        assert v["state"] == "pass"
        b2 = {**b, "known_issue": {**b["known_issue"], "expires": str(_utc_today() - timedelta(days=1))}}
        v = analysis.make_verdict([{"id": "wrong", "pass": False}], b2, "same", {"identical": True, "diff_orders": 0},
                                  {"purpose": "regression", "responses": 5, "expected_total": 5}, {}, None)
        assert v["state"] == "fail"
    run(go())


def test_access_rules_and_validation(svc):
    async def go():
        s = svc
        sc = await new_scenario(s, "private")
        with pytest.raises(ScnError) as e:
            await s.scenario_for(sc["id"], OTHER)
        assert e.value.status == 403
        await s.store.update_scenario(sc["id"], shared=True)
        assert (await s.scenario_for(sc["id"], OTHER))["id"] == sc["id"]
        with pytest.raises(ScnError):
            await s.scenario_for(sc["id"], OTHER, edit=True)
        assert (await s.scenario_for(sc["id"], ADMIN, edit=True))["id"] == sc["id"]
        lst = await s.store.list_scenarios(OTHER["user_id"], False)
        assert [x["name"] for x in lst] == ["private"]
        with pytest.raises(ScnError):                                    # only 0001 orders
            await s.create_version(sc, USER, [{"name": "x", "messages": ["0" * 16 + "0002" + " " * 220]}], None, None, None)
        with pytest.raises(ScnError):
            await s.create_version(sc, USER, [{"name": "x", "messages": cohorts()[0]["messages"][:3]}], [{"kind": "state", "cohort": 5, "state": "filled"}], None, None)
        with pytest.raises(ScnError):
            await s.create_version(sc, USER, [{"name": "x", "messages": cohorts()[0]["messages"][:3]}], [{"kind": "nope"}], None, None)
        with pytest.raises(ScnError) as e:
            await s.start_run(USER, sc, None, "hub", "h1", "b")           # no active connection
        assert "connect" in str(e.value.detail)
        with pytest.raises(ScnError):
            await s.start_run(USER, sc, None, "mars", None, "b")
    run(go())


def test_campaign_two_builds_report_and_compare(svc):
    async def go():
        s = svc
        scs = [await new_scenario(s, f"camp{i}") for i in range(2)]
        for sc in scs:                                    # baselines on the clean build
            rid = (await s.start_run(USER, sc, None, "sim-clean", None, "v1", "design", await_done=True))["run_id"]
            await s.approve_baseline(USER, sc, rid, None, "ref", allow_uncertified=True)

        async def campaign(name, target, build):
            c = await s.start_campaign(USER, name, [x["id"] for x in scs], build, target, None)
            for _ in range(300):
                c = await s.store.get_campaign(c["id"])
                if c["status"] in ("done", "error", "cancelled"):
                    return c
                await asyncio.sleep(0.1)
            raise AssertionError("campaign did not finish")
        a = await campaign("nightly A", "sim-clean", "v1")
        assert a["status"] == "done", a["error"]
        assert a["summary"]["passed"] == 2 and a["summary"]["pass_ratio"] == 1.0
        b = await campaign("nightly B", "sim-mutated", "v2")
        assert b["status"] == "done" and b["summary"]["passed"] == 0
        assert {r["state"] for r in b["results"]} <= {"review", "incomplete"}
        cmp = await s.compare_campaigns(a, b)
        assert cmp["changed"] + cmp["not_comparable"] == 2 and cmp["identical"] == 0
        xml = runner.junit_xml(b)
        assert xml.startswith("<?xml") and 'failures="2"' in xml or 'errors="2"' in xml
        assert 'tests="2"' in runner.junit_xml(a) and 'failures="0"' in runner.junit_xml(a)
        trend = await s.store.list_runs(scs[0]["id"])
        assert {t["purpose"] for t in trend} >= {"design", "regression"}
        with pytest.raises(ScnError):
            await s.start_campaign(USER, "x", [], "b", "sim-clean", None)
        with pytest.raises(ScnError):
            await s.start_campaign(USER, "x", [scs[0]["id"]], "b", "sim-clean", None, reset_mode="hook")   # no hook configured
    run(go())


def test_manual_reset_gate_for_campaigns(svc):
    async def go():
        s = svc
        sc = await new_scenario(s, "gate")
        # a "hub" target needs a session; fake one so the gate path is exercised, with the run itself on the simulator
        s.deps.session_ready = lambda u, h: True
        orig = s.start_run
        async def sim_start(user, sc_, version, target, hub, build, purpose="design", options=None, **kw):
            return await orig(user, sc_, version, "sim-clean", None, build, purpose, options, **kw)
        s.start_run = sim_start
        c = await s.start_campaign(USER, "gated", [sc["id"]], "b", "hub", "h1", reset_mode="manual")
        for _ in range(100):
            c = await s.store.get_campaign(c["id"])
            if c["status"] == "awaiting_reset":
                break
            await asyncio.sleep(0.05)
        assert c["status"] == "awaiting_reset" and c["current_index"] == 0
        assert s.confirm_reset(f"c{c['id']}") and not s.confirm_reset("nope")
        for _ in range(200):
            c = await s.store.get_campaign(c["id"])
            if c["status"] == "done":
                break
            await asyncio.sleep(0.05)
        assert c["status"] == "done" and c["results"][0]["state"] == "no_baseline"
    run(go())


def test_regrade_with_new_policy_needs_no_new_run(svc):
    async def go():
        s = svc
        sc = await new_scenario(s, "regrade")
        r1 = (await s.start_run(USER, sc, None, "sim-clean", None, "b", "certify", certify_group="g", await_done=True))["run_id"]
        r2 = (await s.start_run(USER, sc, None, "sim-clean", None, "b", "certify", certify_group="g", await_done=True))["run_id"]
        # a strict policy on a volatile time field makes the two clean runs differ ...
        strict = {"HMsgRepoN": {"mode": "exact"}, "DMsgRepoN": {"mode": "exact"}}
        await s.create_version(sc, USER, [{"name": "a"}, {"name": "b"}, {"name": "c"}], None, {"NMsgRepoN": {"mode": "ignore"}}, None, "ignore resp seq")
        sc = await s.store.get_scenario(sc["id"])
        ctx = await analysis.load_ctx(s.store, sc["id"], sc["current_version"])
        cmp = await analysis.compare_runs(s.store, ctx, r1, r2)
        assert cmp["identical"]
        # ... and a fresh version with a different policy regrades the same evidence
        await s.create_version(sc, USER, [{"name": "a"}, {"name": "b"}, {"name": "c"}], None, {"NMsgRepoN": {"mode": "ignore"}, "NSeqOM": {"mode": "ignore"}}, None, "p2")
        sc = await s.store.get_scenario(sc["id"])
        out = await s.approve_baseline(USER, sc, r1, r2, "regraded under v3")
        assert (await s.store.active_baseline(sc["id"]))["version"] == 3 and out["certified"]
    run(go())


def test_grading_in_a_worker_process(svc):
    import concurrent.futures
    async def go():
        s = svc
        sc = await new_scenario(s, "proc")
        with concurrent.futures.ProcessPoolExecutor(1) as pool:
            s.deps.pool = pool
            r = await s.store.get_run((await s.start_run(USER, sc, None, "sim-clean", None, "b", "design", await_done=True))["run_id"])
        assert r["status"] == "done" and r["summary"]["orders"] == 910, r["error"]
    run(go())


def test_restart_sweep_and_prune(svc):
    async def go():
        s = svc
        sc = await new_scenario(s, "sweep")
        await s.store.create_run({"id": "11111111-1111-1111-1111-111111111111", "scenario_id": sc["id"], "version": 1, "user_id": 1, "username": "alice",
                                  "target": "sim-clean", "purpose": "design", "status": "running", "options": {"instance": runner.INSTANCE}, "env": {}})
        await s.store.create_run({"id": "22222222-2222-2222-2222-222222222222", "scenario_id": sc["id"], "version": 1, "user_id": 1, "username": "alice",
                                  "target": "sim-clean", "purpose": "design", "status": "running", "options": {"instance": "another-backend"}, "env": {}})
        assert await s.sweep_interrupted() == 1
        assert (await s.store.get_run("11111111-1111-1111-1111-111111111111"))["status"] == "error"
        assert (await s.store.get_run("22222222-2222-2222-2222-222222222222"))["status"] == "running"
        await s.store.delete_scenario(sc["id"])
        assert await s.store.get_scenario(sc["id"]) is None
    run(go())
