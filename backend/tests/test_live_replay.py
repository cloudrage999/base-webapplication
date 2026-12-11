import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
"""Live market replay: schedule from the file's times, speed, gap cap, as-fast-as-possible, and the paced sender itself."""
import asyncio, time, types


def _run(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


import numpy as np
import pytest

from scenarios import runner as R, viewdata as VD


def _ctx(ms, **o):
    return types.SimpleNamespace(options={"order_ms_z": VD.pack_times(ms), **o}, messages=[f"m{i}" for i in range(len(ms))])


def test_pack_roundtrip_and_schedule():
    ms = [0, 10, 12, 500, 1500, 1503, 90000]
    assert list(VD.unpack_times(VD.pack_times(ms))) == ms
    c = _ctx(ms, max_gap_s=2)
    s = R._live_schedule(c, {})
    assert list(np.round(s, 3)) == [0, 0.01, 0.012, 0.5, 1.5, 1.503, 3.503]      # the 88.5 s pause is cut to 2 s
    assert list(np.round(R._live_schedule(c, {"time_scale": 10}), 4))[3] == 0.05     # x10 is ten times faster
    assert list(np.round(R._live_schedule(c, {"time_scale": 0.5}), 3))[3] == 1.0     # x0.5 is twice as slow
    assert R._live_schedule(c, {"live": False}) is None and R._live_schedule(c, {"time_scale": 0}) is None
    assert R._live_schedule(types.SimpleNamespace(options={}, messages=["a"]), {}) is None   # recordings are not live replays
    assert R._live_schedule(types.SimpleNamespace(options={"order_ms_z": VD.pack_times([0, 5])}, messages=["a"]), {}) is None  # count mismatch


class _Store:
    async def update_run(self, *a, **k): pass


def _svc(sent_log, cancelled=lambda: False):
    svc = R.Service.__new__(R.Service)
    svc.store = _Store()
    svc._cancel = {}
    svc._cancelled = lambda rid: cancelled()
    jobs = {}

    async def send_bulk(uid, hub, msgs, on_prepared):
        jid = f"j{len(sent_log)}"
        sent_log.append((time.monotonic(), list(msgs)))
        on_prepared(0, [f"{len(sent_log):016d}"] * len(msgs))
        jobs[jid] = {"status": "done", "sent": len(msgs)}
        return {"job_id": jid}
    svc.deps = R.Deps(send_bulk=send_bulk, job_status=lambda j: jobs.get(j), cancel_job=lambda j: True)
    return svc


class _Rec:
    count = 0
    def add_ids(self, *a): pass


def test_paced_sender_keeps_time_differences_and_coalesces():
    ms = [0, 5, 8, 200, 400, 405]
    ctx = _ctx(ms)
    log = []
    svc = _svc(log)
    sched = R._live_schedule(ctx, {"time_scale": 2})        # twice as fast
    t0 = time.monotonic()
    n = _run(svc._send_paced({"id": "r", "user_id": 1, "hub_name": "h"}, ctx, _Rec(), sched, None))
    assert n == 6 and [len(m) for _, m in log] == [3, 1, 2]      # 0/5/8 ms leave together, 405 rides with 400
    gaps = [log[1][0] - log[0][0], log[2][0] - log[1][0]]
    assert 0.08 < gaps[0] < 0.16 and 0.08 < gaps[1] < 0.16, gaps   # 200 ms and 200 ms at x2 -> 100 ms each


def test_paced_sender_cancels_during_a_long_wait():
    ctx = _ctx([0, 60_000])
    state = {"stop": False}
    log = []
    svc = _svc(log, cancelled=lambda: state["stop"])

    async def go():
        t = asyncio.ensure_future(svc._send_paced({"id": "r", "user_id": 1, "hub_name": "h"}, ctx, _Rec(), R._live_schedule(ctx, {"max_gap_s": 60}), None))
        await asyncio.sleep(0.3); state["stop"] = True
        with pytest.raises(R._Cancelled):
            await asyncio.wait_for(t, 1.0)
    _run(go())
    assert len(log) == 1


def test_run_on_hub_live_then_waits_quiet_and_ends():
    ms = [0, 20, 40]
    ctx = _ctx(ms, quiet_s=0.4)
    ctx.spec = {"cohorts": []}
    log = []
    svc = _svc(log)
    svc.live_tl = {}
    async def pp(*a): pass
    svc.deps.pause_push = pp
    rec = types.SimpleNamespace(count=0, last_at=0.0, add_ids=lambda *a: None)
    run = {"id": "r", "user_id": 1, "hub_name": "h", "options": {}, "expected_total": None}
    from scenarios.evidence import ACTIVE
    t0 = time.monotonic()
    try:
        paused = _run(svc._run_on_hub(run, ctx, rec, "k"))
    finally:
        ACTIVE.pop("k", None)               # _execute does this in a real run
    took = time.monotonic() - t0
    assert paused and sum(len(m) for _, m in log) == 3
    assert 0.4 <= took < 1.5, took            # the last order is out at ~40 ms, then the quiet window, then the run ends
