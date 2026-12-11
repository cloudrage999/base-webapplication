"""Comparison report details that matter to a reader: noise is not flagged, short runs still draw, runs with one name are told apart."""
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
from scenarios import report as R


def _tl(p99, sent=30):
    return {"stats": {"sent": sent, "received": sent, "latency_ms": {"p50": p99 / 2, "p90": p99 * .9, "p99": p99, "max": p99}}, "series": {"sent": [sent]}}


def test_sub_millisecond_latency_change_is_not_flagged():
    html = R.metrics_html(_tl(0.72), _tl(1.01))
    row = [r for r in html.split("<tr>") if "Latency p99" in r][0]
    assert 'class="bad"' not in row and "within noise" in row


def test_real_latency_regression_is_flagged():
    row = [r for r in R.metrics_html(_tl(10.0), _tl(25.0)).split("<tr>") if "Latency p99" in r][0]
    assert 'class="bad"' in row


def test_one_second_run_still_draws_points_and_round_ticks():
    svg = R._chart("Orders sent per second", "orders/s", [("A", "#00f", [30]), ("B", "#f00", [30])])
    assert svg.count("<circle") == 2
    labels = [t.split(">")[1].split("<")[0] for t in svg.split('text-anchor="end"')[1:]]
    assert labels == ["0", "10", "20", "30"]


def test_same_named_runs_are_told_apart():
    a = {"run_name": "S v1", "run_id": "aaaaaaaa-1", "started_at": "2026-11-29T21:55:13"}
    b = {"run_name": "S v1", "run_id": "bbbbbbbb-2", "started_at": "2026-11-29T21:55:14"}
    assert R._run_label(a, b) != R._run_label(b, a) and "#aaaaaaaa" in R._run_label(a, b)
    assert R._run_label({"run_name": "X", "run_id": "1"}, {"run_name": "Y", "run_id": "2"}) == "X"


def test_nice_step():
    assert [R._nice_step(x) for x in (7.5, 0.3, 120, 1)] == [10, 0.5, 200, 1]
