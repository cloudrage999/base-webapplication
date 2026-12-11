"""Hub Lab: histogram accuracy, wire/recv stamping, assertions, bounds, isolation."""
import os, sys, random, asyncio, time
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
import numpy as np
import pytest
import lab


def test_histogram_percentiles_match_numpy():
    random.seed(1)
    xs = [int(random.lognormvariate(14.5, 1.0)) for _ in range(50000)]   # ~2 ms median, heavy tail
    h = lab.Hist()
    for x in xs:
        h.add(x)
    for q in (.5, .9, .99, .999):
        exact = float(np.percentile(xs, q * 100)) / 1e6
        got = h.pct(q)
        assert abs(got - exact) / exact < 0.03, (q, got, exact)
    s = h.summary()
    assert s["count"] == 50000
    assert s["max"] == pytest.approx(max(xs) / 1e6, rel=1e-3)


def _ids(a, b):
    return [f"{i:016d}" for i in range(a, b)]


def test_latency_is_recv_minus_wire_not_prep():
    acc = lab.LabAccumulator(1)
    # two chunks, written 10 ms apart; prep time is irrelevant to the figures
    acc.on_sent(_ids(0, 100), 1_000_000_000)
    acc.on_sent(_ids(100, 200), 1_010_000_000)
    # one socket read at t=1.0125 s delivers a response for each chunk
    acc.on_response(f"{5:016d}", "0172", "", 1_012_500_000)      # 12.5 ms after chunk 1
    acc.on_response(f"{150:016d}", "0172", "", 1_012_500_000)    # 2.5 ms after chunk 2
    m = acc.snapshot()
    a = m["latency_ms"]["accepted"]
    assert a["count"] == 2
    assert a["min"] == pytest.approx(2.5, rel=0.02)
    assert a["max"] == pytest.approx(12.5, rel=0.02)
    assert m["sent"] == 200 and m["received"] == 2 and m["unanswered"] == 198


def test_unknown_order_ignored_and_groups_split():
    acc = lab.LabAccumulator(1)
    acc.on_sent(_ids(0, 4), 1_000_000)
    acc.on_response("9999999999999999", "0172", "", 5_000_000)   # not ours (backlog)
    acc.on_response(f"{0:016d}", "0172", "", 2_000_000)
    acc.on_response(f"{1:016d}", "0144", "x" * 24 + "000123" + "e" * 71, 3_000_000)
    acc.on_response(f"{1:016d}", "0147", "", 3_000_000)
    acc.on_response(f"{0:016d}", "0105", "", 9_000_000)
    m = acc.snapshot()
    assert m["received"] == 4
    assert m["latency_ms"]["accepted"]["count"] == 1
    assert m["latency_ms"]["rejected"]["count"] == 2
    assert m["latency_ms"]["executed"]["count"] == 1
    assert m["rejects"]["by_type"] == {"0144": 1, "0147": 1}
    assert m["rejects"]["by_reason"] == {"000123": 1}
    assert m["by_type"]["0105"]["count"] == 1


def test_wire_memory_is_bounded(monkeypatch):
    monkeypatch.setattr(lab, "WIRE_CAP", 1000)
    acc = lab.LabAccumulator(1)
    for k in range(10):
        acc.on_sent(_ids(k * 500, k * 500 + 500), 1_000 + k)
    assert len(acc.wire) <= 1000 + 500 and len(acc.wire) >= 400


def _metrics_for(acc):
    return acc.snapshot()


def test_assertion_all_orders_answered_pass_and_fail():
    scen = {"assertions": [{"id": "a", "type": "all_orders_answered", "params": {"max_ms": 50}}]}
    track, late = lab.scenario_prep(scen)
    # pass
    acc = lab.LabAccumulator(1); acc.reset(track, late)
    acc.on_sent(_ids(0, 10), 0)
    for i in range(10):
        acc.on_response(f"{i:016d}", "0172" if i % 2 else "0144", "", 5_000_000)
    r = lab.evaluate(scen["assertions"], acc.snapshot(), acc)[0]
    assert r["passed"] and r["observed"] == 0
    # fail: one unanswered, one late
    acc.reset(track, late)
    acc.on_sent(_ids(0, 10), 0)
    for i in range(8):
        acc.on_response(f"{i:016d}", "0172", "", 5_000_000)
    acc.on_response(f"{8:016d}", "0172", "", 80_000_000)           # 80 ms > 50 ms
    r = lab.evaluate(scen["assertions"], acc.snapshot(), acc)[0]
    assert not r["passed"] and r["observed"] == 2
    assert r["offenders"]["unanswered"] == [f"{9:016d}"]
    assert r["offenders"]["slowest"][0]["order"] == f"{8:016d}"


def test_assertion_p99_reject_rate_throughput_fills():
    scen = {"assertions": [
        {"type": "p99_under", "params": {"group": "accepted", "ms": 10}},
        {"type": "reject_rate_under", "params": {"pct": 5}},
        {"type": "throughput_over", "params": {"per_second": 1e9}},
        {"type": "fills_within_quantity"},
    ]}
    track, late = lab.scenario_prep(scen)
    assert track
    acc = lab.LabAccumulator(1); acc.reset(track, late)
    acc.on_sent(_ids(0, 100), 0)
    for i in range(100):
        acc.on_response(f"{i:016d}", "0172", " " * 47 + f"{100:012d}", 20_000_000 if i >= 98 else 1_000_000 + i * 1000)
    for i in range(10):
        acc.on_response(f"{i:016d}", "0144", "", 2_000_000)
    # order 0 fills 60 + 60 > 100 -> violation; order 1 fills 100 -> fine
    pad = lambda q: " " * 49 + f"{q:012d}"
    acc.on_response(f"{0:016d}", "0105", pad(60), 3_000_000)
    acc.on_response(f"{0:016d}", "0105", pad(60), 3_000_000)
    acc.on_response(f"{1:016d}", "0105", pad(100), 3_000_000)
    res = lab.evaluate(scen["assertions"], acc.snapshot(), acc)
    by = {r["type"]: r for r in res}
    assert not by["p99_under"]["passed"] and by["p99_under"]["observed"] > 10      # 2 of 100 slow -> the 99th value is slow
    assert not by["reject_rate_under"]["passed"] and by["reject_rate_under"]["observed"] == 10.0   # 10 of 100
    assert not by["throughput_over"]["passed"]
    assert not by["fills_within_quantity"]["passed"] and by["fills_within_quantity"]["observed"] == 1


def test_assertion_mutations_are_detected():
    """Flip each evaluator's comparison; the pass/fail fixtures must notice."""
    import inspect
    src = inspect.getsource(lab.evaluate)
    for old, new in (("v <= lim", "v > lim"), ("pct <= lim", "pct > lim"), ("v >= lim", "v < lim"), ("v == 0", "v != 0")):
        assert old in src
        ns = {}
        mutated = src.replace(old, new, 1)
        exec(compile("import math\n" + mutated, "m", "exec"), vars(lab) | ns, ns)
        ev = ns["evaluate"]
        acc = lab.LabAccumulator(1); acc.reset(True, [])
        acc.on_sent(_ids(0, 10), 0)
        for i in range(10):
            acc.on_response(f"{i:016d}", "0172", " " * 47 + f"{5:012d}", 1_000_000)
        a = [{"type": "p99_under", "params": {"group": "accepted", "ms": 10}},
             {"type": "reject_rate_under", "params": {"pct": 5}},
             {"type": "throughput_over", "params": {"per_second": 1}},
             {"type": "fills_within_quantity"}]
        orig = [r["passed"] for r in lab.evaluate(a, acc.snapshot(), acc)]
        mut = [r["passed"] for r in ev(a, acc.snapshot(), acc)]
        assert orig != mut, f"mutation {old!r} not detected"


def test_run_lifecycle_and_user_isolation():
    a1, a2 = lab.accumulator(101), lab.accumulator(202)
    r = lab.start_run(101, "n", "HUB", {"assertions": [{"type": "p99_under", "params": {"ms": 5}}]}, 0)
    a1.on_sent(_ids(0, 3), 0); a1.on_response(f"{0:016d}", "0172", "", 1_000_000)
    assert a2.sent == 0 and a2.run is None
    doc = lab.finish_run(101)
    assert doc["run_id"] == r["run_id"] and doc["status"] == "completed" and doc["passed"] is True
    assert lab.finish_run(101) is None
    assert lab.run_summary(doc)["assertions_total"] == 1
    assert doc["metrics"]["sent"] == 3
    assert "group,count" in lab.runs_to_csv(doc)


def test_sender_hook_passes_only_written_ids_with_single_wire_stamp(monkeypatch):
    from mmtp_service.dynamic_sender import DynamicMMTPSender
    s = DynamicMMTPSender("127.0.0.1", 1, "u", "p")
    got = []
    s.lab_sink = lambda ids, ns: got.append((list(ids), ns))

    class FakeSession:
        is_logically_connected = True
        last_wire_ns = 0
        async def send_data_messages_batch(self, pairs):
            self.last_wire_ns = 123456789
            return [True] * (len(pairs) - 1) + [False]          # window cut the last one
    s.session = FakeSession()
    monkeypatch.setattr(DynamicMMTPSender, "ready_to_send", property(lambda self: True), raising=False)
    orders = [(f"{i:016d}", f"{i:016d}0001" + " " * 207) for i in range(5)] + [("short", "x")]
    res = asyncio.run(s.send_orders_batch(orders))
    assert got == [([f"{i:016d}" for i in range(4)], 123456789)]
    assert res[-1][0] is False


def test_single_order_send_feeds_the_lab_and_capture_tap(monkeypatch):
    """Recording a scenario while sending ONE order (single-send path) used to capture nothing: only the batch path fed the tap."""
    import asyncio
    from mmtp_service.dynamic_sender import DynamicMMTPSender
    s = DynamicMMTPSender("127.0.0.1", 1, "u", "p")
    got = []
    s.lab_sink = lambda ids, ns: got.append((list(ids), ns))

    class FakeSession:
        is_logically_connected = True
        ok = True
        async def send_data_message(self, admin, app):
            return self.ok
    s.session = FakeSession()
    monkeypatch.setattr(DynamicMMTPSender, "ready_to_send", property(lambda self: True), raising=False)
    oid = "0000000000000001"
    assert asyncio.run(s.send_order_with_counter(oid, oid + "0001" + " " * 207))[0] is True
    assert len(got) == 1 and got[0][0] == [oid] and got[0][1] > 0
    s.session.ok = False                                        # a failed write is not reported as sent
    assert asyncio.run(s.send_order_with_counter("0000000000000002", "0000000000000002" + "0001" + " " * 207))[0] is False
    assert len(got) == 1
