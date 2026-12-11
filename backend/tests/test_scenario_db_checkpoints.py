"""Expected database values read right after a given order (and its responses), not only at the end of the run."""
import asyncio, os, sys, types
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
import pytest
from scenarios import engine as E, runner as R, dbcheck


def test_after_order_is_validated():
    out = E.validate_db([{"table": "pos", "column": "qty", "expected": "5", "after_order": "3"}, {"table": "pos", "column": "qty", "expected": "6"}])
    assert out[0]["after_order"] == 3 and "after_order" not in out[1]
    with pytest.raises(ValueError):
        E.validate_db([{"table": "pos", "column": "qty", "expected": "5", "after_order": "x"}])
    with pytest.raises(ValueError):
        E.validate_db([{"table": "pos", "column": "qty", "expected": "5", "after_order": -2}])


def _service(plan_entries, events):
    class Store:
        async def get_expected(self, sid, ver): return {"db": plan_entries}
        async def update_run(self, rid, **kw):
            if "manual" in kw: events.append(("stored", kw["manual"]["db_check"]))
    svc = object.__new__(R.Service)
    svc.store = Store(); svc.live_tl = {}
    svc._cancelled = lambda rid: False
    sent = []
    async def send_bulk(uid, hub, msgs, cb):
        events.append(("sent", len(msgs))); sent.append(len(msgs)); return {"job_id": len(sent)}
    svc.deps = types.SimpleNamespace(send_bulk=send_bulk, job_status=lambda j: {"status": "done", "sent": sent[-1]}, pause_push=None, cancel_job=None)
    return svc


def test_checkpoint_splits_the_burst_and_reads_between(monkeypatch):
    events = []
    async def fake_run_checks(uid, entries, **kw):
        events.append(("db", entries[0].get("after_order")))
        return {"ok": True, "error": None, "results": [{"result": "pass", "after_order": None, "expected": "1", "actual": ["1"]}]}
    monkeypatch.setattr(dbcheck, "run_checks", fake_run_checks)
    svc = _service([{"table": "T", "column": "C", "expected": "1", "after_order": 3}, {"table": "T", "column": "C", "expected": "1"}], events)
    rec = types.SimpleNamespace(run_id="r1", count=0, last_at=0.0, add_ids=lambda *a: None)
    ctx = types.SimpleNamespace(messages=["m"] * 5, options={"quiet_s": 0.01}, spec={"cohorts": []})
    run = {"id": "r1", "user_id": 1, "hub_name": "h", "scenario_id": 1, "version": 1, "options": {"quiet_s": 0.01}, "expected_total": None}
    from scenarios import evidence
    try:
        asyncio.run(svc._run_on_hub(run, ctx, rec, "k"))
    finally:
        evidence.ACTIVE.pop("k", None)          # never leave a fake recorder in the global registry
    order = [e for e in events if e[0] != "stored"]
    assert order == [("sent", 3), ("db", 3), ("sent", 2), ("db", None)]
    stored = [e for e in events if e[0] == "stored"][0][1]
    assert stored["ok"] and [r["after_order"] for r in stored["results"]] == [3, None]


def test_wait_after_an_order_sleeps_then_reads_the_database(monkeypatch):
    """"Wait after this order" (seconds): the run sleeps that long after sending order 2, THEN reads the expected database value; the other orders are not delayed."""
    import time
    events = []
    async def fake_run_checks(uid, entries, **kw):
        events.append(("db", round(time.monotonic() - t_start, 1)))
        return {"ok": True, "error": None, "results": [{"result": "pass", "after_order": None, "expected": "1", "actual": ["1"]}]}
    monkeypatch.setattr(dbcheck, "run_checks", fake_run_checks)
    svc = _service([{"table": "T", "column": "C", "expected": "1", "after_order": 2}], events)
    async def get_expected(sid, ver): return {"db": [{"table": "T", "column": "C", "expected": "1", "after_order": 2}], "waits": {"1": 0.6}}
    svc.store.get_expected = get_expected
    rec = types.SimpleNamespace(run_id="r2", count=0, last_at=0.0, add_ids=lambda *a: None)
    ctx = types.SimpleNamespace(messages=["m"] * 4, options={"quiet_s": 0.01}, spec={"cohorts": []})
    run = {"id": "r2", "user_id": 1, "hub_name": "h", "scenario_id": 1, "version": 1, "options": {"quiet_s": 0.01}, "expected_total": None}
    from scenarios import evidence
    t_start = time.monotonic()
    try:
        asyncio.run(svc._run_on_hub(run, ctx, rec, "k2"))
    finally:
        evidence.ACTIVE.pop("k2", None)
    dbs = [e for e in events if e[0] == "db"]
    assert dbs and dbs[0][1] >= 0.6, dbs                                                  # the read came after the wait
    assert [e for e in events if e[0] == "sent"] == [("sent", 2), ("sent", 2)]           # sending was cut at the wait, the rest followed


def test_waits_are_validated():
    assert E.validate_waits({"0": 1.5, "2": 0}, 3) == {"0": 1.5}
    with pytest.raises(ValueError):
        E.validate_waits({"9": 1}, 3)
    with pytest.raises(ValueError):
        E.validate_waits({"0": 601}, 3)


def test_a_where_clause_becomes_a_guarded_select():
    out = E.validate_db([{"table": "nsc_tccpositions", "column": "qty", "where": "CCPT = 'A1'", "expected": "5", "after_order": 2}])[0]
    assert out["table"] == "NSC_TCCPOSITIONS" and out["where"] == "CCPT = 'A1'" and out["query"].startswith("SELECT qty FROM nsc_tccpositions WHERE")
    assert E.validate_db([out])[0]["where"] == "CCPT = 'A1'"                              # saved entries survive being saved again
    with pytest.raises(ValueError):
        E.validate_db([{"table": "T", "column": "C", "where": "1=1; DROP TABLE X", "expected": "1"}])
