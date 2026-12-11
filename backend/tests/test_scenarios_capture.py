"""Timeline (per-second metrics) and the capture tap contract, without a database."""
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
import pytest
from scenarios.timeline import Timeline
import lab


def test_timeline_counts_latency_and_groups():
    tl = Timeline(lambda: {"loop_lag_p99_ms": 1.5})
    t0 = tl.t0_ns
    ids = [f"{i:016d}" for i in range(100)]
    tl.on_sent(ids, t0 + 10_000_000)
    for i in ids[:90]:
        tl.on_response(i, "0172", "", t0 + 14_000_000)       # 4 ms
    for i in ids[90:]:
        tl.on_response(i, "0144", "", t0 + 1_020_000_000)    # ~1 s later: next second, 1010 ms
    tl.on_response("zzz", "0172", "", t0 + 20_000_000)       # not ours
    tl.sample_server()
    d = tl.to_doc()
    assert d["stats"]["sent"] == 100 and d["stats"]["received"] == 100 and d["stats"]["unanswered"] == 0
    assert d["series"]["acc"][0] == 90 and d["series"]["rej"][1] == 10
    assert d["series"]["p50"][0] == pytest.approx(4.0, rel=.05)
    assert d["stats"]["latency_ms"]["max"] == pytest.approx(1010.0, rel=.01)
    assert d["types"][1] == {"0144": 10}
    assert d["seconds"] == 2


def test_accumulator_taps_receive_events():
    acc = lab.accumulator(9201)
    seen = []

    class Tap:
        def on_sent(self, ids, w): seen.append(("s", len(ids)))
        def on_response(self, oid, mt, data, r): seen.append(("r", oid))
    t = Tap()
    acc.taps.append(t)
    acc.on_sent(["1", "2"], 1)
    acc.on_response("1", "0172", "", 2)
    acc.taps.remove(t)
    acc.on_sent(["3"], 3)
    assert seen == [("s", 2), ("r", "1")]
