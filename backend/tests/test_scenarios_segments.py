import os, sys, types
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
from scenarios.capture import split_segments, Capture
from scenarios.runner import _segments_of
from scenarios.timeline import Timeline

S = 10 ** 9


def test_pauses_split_and_files_name_segments():
    w = [("a0", S)] + [(f"b{i}", 10 * S + i * 1000) for i in range(5)] + [(f"c{i}", 30 * S) for i in range(3)]
    segs = split_segments(w, 2 * S, [], [(0, "one.csv"), (9 * S, "million.csv"), (29 * S, "ten.csv")], [], 0)
    assert [(s["name"], len(s["ids"])) for s in segs] == [("one.csv", 1), ("million.csv", 5), ("ten.csv", 3)]
    assert [s["gap_ms"] for s in segs] == [0, 9000, 20000 - 0]


def test_explicit_send_break_splits_without_pause():
    w = [(f"x{i}", i * 1000) for i in range(6)]
    segs = split_segments(w, 2 * S, [2500], [], [(2400, "manual")], 0)
    assert [len(s["ids"]) for s in segs] == [3, 3] and segs[1]["name"] == "manual"


def test_segment_cap():
    w = [(f"x{i}", i * 10 * S) for i in range(500)]
    assert len(split_segments(w, S, [], [], [], 0)) == 200


def _ctx(counts, segs, n=None):
    return types.SimpleNamespace(messages=["m"] * (n if n is not None else sum(counts)), options={"segments": segs},
                                 spec={"cohorts": [{"name": f"c{i}", "count": c} for i, c in enumerate(counts)]})


def test_runner_reproduces_recorded_bursts_and_gaps():
    ctx = _ctx([1, 5], [{"count": 1, "gap_ms": 0}, {"count": 5, "gap_ms": 4000}])
    assert _segments_of(ctx, {}) == [(0, 1, 0.0, "c0"), (1, 5, 4.0, "c1")]
    assert _segments_of(ctx, {"time_scale": 2.0})[1][2] == 2.0            # 2x faster pauses
    assert _segments_of(ctx, {"reproduce_timing": False}) == [(0, 6, 0.0, "all orders")]
    assert _segments_of(ctx, {"max_gap_s": 1})[1][2] == 1.0


def test_edited_scenario_falls_back_to_one_burst():
    ctx = _ctx([1, 5], [{"count": 1, "gap_ms": 0}, {"count": 4, "gap_ms": 4000}])    # counts no longer match
    assert _segments_of(ctx, {}) == [(0, 6, 0.0, "all orders")]


def test_markers_and_limits_in_capture():
    c = Capture({"user_id": 1, "username": "u"}, "hub", "n", "", None, max_seconds=60, max_responses=1000, gap_s=2)
    c.add_marker("file", "orders.csv", 10)
    c.add_marker("send", "orders.csv", 10)
    st = c.status()
    assert st["max_seconds"] == 60 and st["remaining_s"] <= 60 and st["markers"] == 2
    doc = c.tl.to_doc(live=True)
    assert [m["kind"] for m in doc["markers"]] == ["file", "send"] and doc["markers"][0]["count"] == 10
