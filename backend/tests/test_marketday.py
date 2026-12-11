"""Orders carry their own time (DHSaiOmAdf); streaming the file with times; moving a staged file to a hub; the market day simulation."""
import asyncio, os, sys, time
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
sys.path.insert(0, os.path.dirname(__file__))
from test_batch_types import ADMIN, _mk, make_order_0001, X
import numpy as np
import marketday as MD


def timed_order(i, hhmmss):
    m = ADMIN + make_order_0001(f"ORD{i:013d}", qty=100)
    o = 362 + X.SLE_OTIME["0001"]
    return m[:o] + "20261116" + hhmmss + m[o + 14:]


def hh(s):
    return f"{s // 3600:02d}{s % 3600 // 60:02d}{s % 60:02d}"


async def store(sm, lines, user=1, hub="h"):
    lay = X.detect_layout(lines[:600])
    table = X.TypeTable(); table.unknown = 0
    await sm.begin_batch_file(user, hub)
    ids, ts = X.process_block(lines, lay, table)
    cs, n = sm.BATCH_CHUNK, 0
    for i in range(0, len(lines), cs):
        await sm.append_batch_chunk(user, hub, n, lines[i:i + cs], sm.pack_aux(ids[i:i + cs], ts[i:i + cs])); n += 1
    v = ts[ts != X.NONE_T]
    await sm.finish_batch_file(user, hub, "f.txt", len(lines), n, 0, {"typed": 1, "types": table.items, "unknown": table.unknown, "vlayout": lay.doc(),
                                                                       "times": {"first_ms": int(v[0]), "last_ms": int(v[-1]), "source": "order time"} if len(v) else None})


def test_order_time_from_body_and_streaming():
    t0 = 9 * 3600
    lines = [timed_order(i, hh(t0 + [0, 0, 1, 5, 5, 6, 30][i % 7] + 40 * (i // 7))) for i in range(30)]
    c = X.classify(lines[3], X.Layout((362, 0)))
    assert c[:2] == ("SLE", "0001") and c[3] == (t0 + 5) * 1000

    async def go():
        r, sm = await _mk(); sm.BATCH_CHUNK = 8
        await store(sm, lines)
        got = [(l, m) async for l, m in sm.iter_timed(1, "h")]
        flat = [x for l, _ in got for x in l]; ms = np.concatenate([m for _, m in got])
        assert flat == lines and ms[0] == 0 and (np.diff(ms) >= 0).all() and ms[3] == 5000 and ms[6] == 30000
        inf = MD.info(await sm.get_batch_meta(1, "h", raw=True))
        assert inf["timed"] and inf["lines"] == 30
        # the same through a selection
        ids = [it["id"] for it in (await sm.batch_types(1, "h"))["types"] if it["code"] == "0001"]
        await sm.select_batch_types(1, "h", ids)
        got2 = [(l, m) async for l, m in sm.iter_timed(1, "h")]
        assert [x for l, _ in got2 for x in l] == lines and list(np.concatenate([m for _, m in got2])) == list(ms)
        # moving a staged file to a hub
        assert await sm.rebind_batch(1, "h", "hub2") and not await sm.get_batch_meta(1, "h", raw=True)
        m2 = await sm.get_batch_meta(1, "hub2", raw=True)
        assert m2 and m2["sel"]["count"] == 30
        assert len(await sm.get_batch_slice(1, "hub2", 25, 10)) == 5
        assert not await sm.rebind_batch(1, "nothing", "x")
    asyncio.run(go())


def test_market_day_paces_by_file_differences(monkeypatch):
    t0 = 9 * 3600
    secs = [0, 0, 1, 1, 2, 4]                 # six orders: 2 at once, then pauses of 1 s, 0, 1, 2
    lines = [timed_order(i, hh(t0 + s)) for i, s in enumerate(secs)]
    sent = []; jobs = {}

    async def fake_start(uid, hub, msgs, on_prepared=None):
        j = f"j{len(sent)}"; sent.append((time.monotonic(), list(msgs))); jobs[j] = {"status": "done"}
        return {"job_id": j, "total": len(msgs)}
    monkeypatch.setattr(MD.BS, "start_bulk_send", fake_start)
    monkeypatch.setattr(MD.BS, "get_job", lambda j: jobs.get(j))

    async def go():
        r, sm = await _mk(); sm.BATCH_CHUNK = 4
        await store(sm, lines)
        assert (await MD.start(sm, 1, "h", speed=10))["total"] == 6
        for _ in range(300):
            if MD.status(1, "h")["status"] != "running":
                break
            await asyncio.sleep(0.02)
        st = MD.status(1, "h")
        assert st["status"] == "done" and st["sent"] == 6, st
        assert [len(m) for _, m in sent] == [2, 2, 1, 1]
        gaps = [round(sent[i + 1][0] - sent[i][0], 1) for i in range(3)]
        assert gaps == [0.1, 0.1, 0.2], gaps            # 1 s, 1 s, 2 s at x10
        # no time in the orders: nothing to copy, so it is Send All (everything at once)
        sent.clear(); await store(sm, [ADMIN + make_order_0001(f"ORD00000000000{i:02d}", qty=1) for i in range(7)], hub="h2")
        assert (await MD.start(sm, 1, "h2"))["total"] == 7
        for _ in range(100):
            if MD.status(1, "h2")["status"] != "running": break
            await asyncio.sleep(0.02)
        assert MD.status(1, "h2")["status"] == "done" and [len(m) for _, m in sent] == [7]
        sent.clear(); await store(sm, lines)
        await MD.start(sm, 1, "h", speed=0.01)           # very slow: stop during the first wait
        await asyncio.sleep(0.2); assert MD.stop(1, "h")
        await asyncio.sleep(0.4)
        assert MD.status(1, "h")["status"] == "stopped" and sum(len(m) for _, m in sent) == 2
    asyncio.run(go())


def test_restamp_preserving_time_differences_keeps_the_index_in_step():
    t0 = 9 * 3600
    secs = [0, 0, 3, 3, 10, 70]
    lines = [timed_order(i, hh(t0 + s)) for i, s in enumerate(secs)]
    plain = X  # noqa: F841

    async def go():
        r, sm = await _mk(); sm.BATCH_CHUNK = 4
        await store(sm, lines)
        # keep the differences: day moves to 08:30:00 on another date
        await sm.restamp_batch(1, "h", "20270102", "20270102083000", None, True)
        got = [(l, m) async for l, m in sm.iter_timed(1, "h")]
        flat = [x for l, _ in got for x in l]
        assert [x[362 + 538 - 362:362 + 538 - 362 + 14] for x in flat] == ["20270102083000", "20270102083000", "20270102083003", "20270102083003", "20270102083010", "20270102083110"]
        assert list(np.concatenate([m for _, m in got])) == [s * 1000 for s in secs]
        # ignore them: every order gets the same time -> no differences left
        await sm.restamp_batch(1, "h", "20270102", "20270102083000", None, False)
        got = [m async for _, m in sm.iter_timed(1, "h")]
        assert all(int(x) == 0 for m in got for x in m)
    asyncio.run(go())


def test_market_day_same_time_tags_acts_like_send_all_and_speed_up_mid_run(monkeypatch):
    sent = []; jobs = {}

    async def fake_start(uid, hub, msgs, on_prepared=None):
        j = f"j{len(sent)}"; sent.append((time.monotonic(), list(msgs))); jobs[j] = {"status": "done"}
        return {"job_id": j, "total": len(msgs)}
    monkeypatch.setattr(MD.BS, "start_bulk_send", fake_start)
    monkeypatch.setattr(MD.BS, "get_job", lambda j: jobs.get(j))
    t0 = 9 * 3600

    async def wait(hub):
        for _ in range(600):
            if MD.status(1, hub)["status"] != "running": break
            await asyncio.sleep(0.02)

    async def go():
        r, sm = await _mk(); sm.BATCH_CHUNK = 4
        # every order has the same time tag: no differences -> one flood, like Send All
        await store(sm, [timed_order(i, hh(t0)) for i in range(25)])
        await MD.start(sm, 1, "h"); await wait("h")
        assert sum(len(m) for _, m in sent) == 25 and max(sent[-1][0] - sent[0][0], 0) < 0.5
        # only the orders: a selection of types replays just those, keeping THEIR differences
        sent.clear()
        secs = [0, 1, 2, 3, 4, 5, 6, 7]
        await store(sm, [timed_order(i, hh(t0 + s)) for i, s in enumerate(secs)], hub="h3")
        await MD.start(sm, 1, "h3", speed=1.0)
        await asyncio.sleep(0.35)
        assert MD.set_speed(1, "h3", 1000)                  # speed up while it runs: the remaining pauses all but vanish
        t_change = time.monotonic()
        await wait("h3")
        assert MD.status(1, "h3")["status"] == "done" and sum(len(m) for _, m in sent) == 8
        assert time.monotonic() - t_change < 1.5, "it should have finished almost at once after the speed-up (1 s pauses would take 7 s)"
    asyncio.run(go())
