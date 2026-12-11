import os, sys, datetime as dt
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://x:y@127.0.0.1:1/z")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
from scenarios import report

T0 = dt.datetime(2026, 10, 23, 8, 0, 0)


def _run(state="fail", **kw):
    r = {"id": "r1", "name": "nightly <b>", "version": 3, "target": "hub", "hub_name": "H1", "username": "ann", "status": "done", "started_at": T0,
         "finished_at": T0 + dt.timedelta(seconds=42), "order_count": 100, "sent": 100, "responses": 100, "expected_total": 100,
         "rule_results": [{"id": "a", "label": "all accepted", "pass": True, "detail": ""}, {"id": "b", "label": "no <script>", "pass": False, "detail": "3 rejected"}],
         "summary": {"outcomes": [{"state": "accepted", "code": None, "count": 97}, {"state": "rejected", "code": "000123", "count": 3}],
                     "cohorts": [{"index": 0, "orders": 100, "outcomes": [], "fills": 5, "filled_qty": 50, "vwap": 10.5}]},
         "verdict": {"state": state, "cohorts": [{"index": 0, "name": "burst", "state": "fail"}], "complete": True}}
    r.update(kw); return r


def test_report_is_readable_and_escaped():
    rep = report.build(_run(), "My scenario")
    assert rep["verdict"]["label"] == "FAIL" and rep["seconds"] == 42.0 and rep["expectations"] == {**rep["expectations"], "total": 2, "failed": 1}
    h = report.render_html(rep)
    assert "FAIL" in h and "3 rejected" in h and "000123" in h and "(1 of 2 hold)" in h
    assert "<script>" not in h and "no &lt;script&gt;" in h
    assert "nightly &lt;b&gt;" in h


def test_unfinished_and_unknown_states_do_not_crash():
    rep = report.build({"id": "x", "status": "error", "error": "hub down", "started_at": T0, "version": 1}, "S")
    assert rep["verdict"]["label"] == "ERROR" and "hub down" in report.render_html(rep)
    assert report.build(_run(state="weird"), "S")["verdict"]["label"] == "WEIRD"


def test_comparison_deltas():
    a, b = _run(state="pass"), _run(state="review")
    b["summary"]["outcomes"][1]["count"] = 5
    rep = report.build_comparison(a, b, {"identical": False, "diff_orders": 2, "classes": []}, "S")
    d = {(x["state"], x["code"]): x["delta"] for x in rep["outcome_deltas"]}
    assert d[("rejected", "000123")] == 2 and d[("accepted", None)] == 0
    h = report.render_html(rep)
    assert "DIFFERENT" in h and "2 order(s)" in h
