"""Expected behaviour per order (pass = 0172, fail = 0144/0147) and the multi-run report."""
import os, sys
import numpy as np
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
from scenarios import engine as E, report
from test_scenarios_engine import build_scenario, run_sim


@pytest.fixture(scope="module")
def graded():
    msgs, sizes = build_scenario()
    table, rows, g = run_sim(msgs, sizes)
    return table, g, sizes


def test_validate_and_array(graded):
    table, g, sizes = graded
    d = E.validate_expected({"default": "pass", "cohorts": {"1": "fail", "2": "fail"}, "ranges": [[0, 4, "fail"]]}, table.n, len(sizes))
    exp = E.expected_array(d, table)
    off = np.cumsum([0] + sizes)
    assert (exp[0:5] == E.EXP_FAIL).all() and (exp[5:off[1]] == E.EXP_PASS).all()
    assert (exp[off[1]:off[3]] == E.EXP_FAIL).all() and (exp[off[3]:] == E.EXP_PASS).all()
    assert E.expected_counts(exp)["unset"] == 0


def test_validation_errors(graded):
    table, g, sizes = graded
    for bad in ({"default": "maybe"}, {"cohorts": {"9": "pass"}}, {"ranges": [[5, 2, "pass"]]}, {"ranges": [[0, table.n, "pass"]]}):
        with pytest.raises(ValueError):
            E.validate_expected(bad, table.n, len(sizes))
    assert E.validate_expected({"default": None, "cohorts": {}, "ranges": []}, table.n, len(sizes)) is None


def test_evaluate_matches_what_the_hub_did(graded):
    table, g, sizes = graded
    act = E.actual_pass_fail(g)
    # an expectation copied from the actual behaviour always holds
    exp = act.copy()
    assert E.evaluate_expected(g, table, exp)["pass"]
    # cohort 1 (too big) is rejected by the hub: expecting pass there is a violation, expecting fail is fine
    off = np.cumsum([0] + sizes)
    d_ok = E.validate_expected({"cohorts": {"1": "fail"}}, table.n, len(sizes))
    assert E.evaluate_expected(g, table, E.expected_array(d_ok, table))["pass"]
    d_bad = E.validate_expected({"cohorts": {"1": "pass"}}, table.n, len(sizes))
    r = E.evaluate_expected(g, table, E.expected_array(d_bad, table))
    assert not r["pass"] and r["violations"] == sizes[1] and r["expected_pass_got_other"] == sizes[1] and r["examples"][0] == off[1]


def test_unset_orders_are_not_judged(graded):
    table, g, sizes = graded
    r = E.evaluate_expected(g, table, np.zeros(table.n, np.uint8))
    assert r["pass"] and r["checked"] == 0


def _run(i, **kw):
    d = {"id": f"r{i}", "scenario_id": 1, "name": f"run {i}", "hub_name": "HUB", "status": "done", "order_count": 10, "started_at": None,
         "finished_at": None, "verdict": {"state": "pass"}, "rule_results": [], "summary": {"outcomes": [{"state": "RESTING", "code": None, "count": 10}], "cohorts": []},
         "timeline": {"stats": {"p50_ms": 3, "p99_ms": 9}}}
    d.update(kw)
    return d


def test_multi_report_rows_and_html():
    base, runs = _run(0), [_run(1), _run(2, verdict={"state": "review"})]
    rep = report.build_multi(base, runs, {1: "Scenario <A>"}, {"r1": {"identical": True, "diff_orders": 0}, "r2": {"identical": False, "diff_orders": 4}})
    assert [r["diff_orders"] for r in rep["rows"]] == [0, 4] and rep["rows"][1]["state"] == "review"
    html = report.render_html(rep)
    assert "Scenario &lt;A&gt;" in html and "base" in html and "<script" not in html
    assert report.render_html(report.build_multi(None, runs, {1: "S"}, {}))
