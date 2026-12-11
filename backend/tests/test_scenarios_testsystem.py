"""The test-system layer: perf rules with per-burst verdicts, manual pass/fail, repeat N times (stability), N-run comparison,
and that all of it survives package export/import.  Runs on the simulated hub and a real Postgres."""
import asyncio, os, sys
import pytest

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
os.environ.setdefault("ENVIRONMENT", "development")
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://x:y@127.0.0.1:1/z")

from pg_helper import TempPg
from scenarios.runner import Service, Deps, ScnError
from scenarios.store import Store
from scenarios import api as scn_api
from test_scenarios_service import cohorts, RULES, USER
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

_pg = TempPg()
pytestmark = pytest.mark.skipif(not _pg.url, reason="no PostgreSQL available (set SCN_TEST_DB_URL)")


def teardown_module(_):
    _pg.stop()


async def _svc():
    st = Store(create_async_engine(_pg.url, poolclass=NullPool))
    await st.ensure_schema()
    s = Service(st, Deps(audit=lambda u, e, d: None, db_url=_pg.url))
    scn_api.init(s)
    return s


def test_perf_rules_manual_repeat_compare_package():
    async def go():
        s = await _svc()
        sc = await s.store.create_scenario(1, "alice", "ts")
        rules = RULES + [{"kind": "perf", "metric": "unanswered", "op": "<=", "value": 0, "label": "every order answered"},
                         {"kind": "perf", "metric": "p99_ms", "op": "<=", "value": 0.0000001, "cohort": 0, "label": "impossible latency"}]
        await s.create_version(sc, USER, cohorts(), rules, None, None, "v1")
        sc = await s.store.get_scenario(sc["id"])
        with pytest.raises(ScnError):
            await s.create_version(sc, USER, cohorts(), [{"kind": "perf", "metric": "nope", "value": 1}], None, None, "bad")

        r1 = (await s.start_run(USER, sc, None, "sim-clean", None, "", await_done=True))["run_id"]
        run = await s.store.get_run(r1)
        assert run["status"] == "done", run.get("error")
        v = run["verdict"]
        assert [c["name"] for c in v["cohorts"]][-1] == "whole run" and len(v["cohorts"]) == 4 and len(v["bursts"]) == 3
        assert v["state"] == "fail", v["state"]
        assert any(not x["pass"] for x in run["rule_results"] if x.get("kind") == "perf")     # the impossible rule fails
        assert v["cohorts"][0]["state"] == "fail", v["cohorts"]

        # manual verdict: whole run and one burst, never overwritten by re-analysis
        run["manual"] = await s.set_manual(USER, run, None, "pass", "reviewed: latency is fine")
        run["manual"] = await s.set_manual(USER, run, 0, "review", "")
        with pytest.raises(ScnError):
            await s.set_manual(USER, run, None, "maybe")
        eff = s.effective_state(await s.store.get_run(r1))
        assert eff["source"] == "manual" and eff["state"] == "pass" and eff["auto"] == v["state"]
        await s.set_manual(USER, run, None, None)
        assert s.effective_state(await s.store.get_run(r1))["source"] == "automatic"

        # repeat 3 times: same orders -> identical outcomes, stable
        out = await s.start_repeat(USER, sc, None, 3, "sim-clean", None, "", None, name="rep")
        for _ in range(300):
            await asyncio.sleep(0.2)
            sm = await s.repeat_summary(sc["id"], out["group"])
            if sm["state"] != "running" and len(sm["runs"]) == 3:
                break
        assert len(sm["runs"]) == 3 and all(r["status"] == "done" for r in sm["runs"]), sm
        assert sm["outcomes_identical"] is True
        assert sm["metrics"]["duration_s"] is not None
        assert sm["state"] in ("stable", "flaky")
        with pytest.raises(ScnError):
            await s.start_repeat(USER, sc, None, 1, "sim-clean", None, "", None)

        # comparison of several runs in one call
        ids = [r1] + [r["id"] for r in sm["runs"]][:2]
        cmp = await s.compare_many(sc["id"], ids)
        assert [r["id"] for r in cmp["runs"]] == ids
        assert all(len(r["cohorts"]) == 4 and r["stats"] for r in cmp["runs"])

        # export -> import keeps the manual verdict
        await s.set_manual(USER, await s.store.get_run(r1), None, "fail", "regression")
        doc = await scn_api._run_package(r1)
        assert doc["run"]["manual"]["run"]["state"] == "fail"
        sc2 = await s.store.create_scenario(1, "alice", "ts2")
        await s.create_version(sc2, USER, cohorts(), rules, None, None, "v1")
        rid2 = await scn_api._import_run(await s.store.get_scenario(sc2["id"]), USER, 1, doc)
        assert (await s.store.get_run(rid2))["manual"]["run"]["note"] == "regression"
    asyncio.run(go())
