"""Response-rule tests for TradingSessionManager (needs a Redis on
TEST_REDIS_URL, default redis://127.0.0.1:6390/1 -- DB 1 is flushed).

Run:  cd backend && pytest tests -q
"""
import asyncio, os, sys, json
import pytest

os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://x:y@127.0.0.1:1/z")
os.environ.setdefault("JWT_SECRET", "x")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))

import redis.asyncio as aioredis
from session_manager import TradingSessionManager

U, H = 7, "hub"


def run(coro):
    return asyncio.run(coro)


async def _setup(n=3):
    rc = aioredis.from_url(os.environ.get("TEST_REDIS_URL", "redis://127.0.0.1:6390/1"), decode_responses=True)
    await rc.flushdb()
    sm = TradingSessionManager(rc)
    sm._start_counter_cache[f"{U}_{H}"] = 0   # session initialised, nothing is backlog
    ids = [f"{i:016d}" for i in range(1, n + 1)]
    await sm.store_orders_batch(U, H, [{"order_id": i, "order_data": "RAW" + i, "message_type": "0001"} for i in ids])
    return rc, sm, ids


async def _state(rc, oid):
    d = json.loads(await rc.get(f"order_data:{U}:{H}:{oid}"))
    st = await rc.hgetall(f"session_stats:{U}:{H}")
    return d, {k: int(v) for k, v in st.items()}


def resp(oid, t):
    return (oid, oid + t + " " * 40, t)


def test_raw_order_data_lives_in_the_sidecar_and_readers_get_it_back():
    async def t():
        rc, sm, ids = await _setup()
        d, st = await _state(rc, ids[0])
        assert "raw_order_data" not in d and "raw_response_data" not in d      # slim record
        full = await sm.get_order_by_id(U, H, ids[0])
        assert full["raw_order_data"] == "RAW" + ids[0] and full["user_id"] == U and full["hub_name"] == H
        hist = await sm.get_order_history(U, H, 10)
        assert sorted(h["raw_order_data"] for h in hist) == sorted("RAW" + i for i in ids)
        assert st == {"sent": 3, "pending": 3}
    run(t())


def test_accept_then_two_fills():
    async def t():
        rc, sm, ids = await _setup()
        out = await sm.process_responses_batch(U, H, [resp(ids[0], "0172"), resp(ids[0], "0105"), resp(ids[0], "0105")])
        assert [o[2] for o in out] == ["0172", "0105", "0105"]
        d, st = await _state(rc, ids[0])
        assert d["status"] == "executed" and len(d["responses"]) == 3
        assert (st["accepted"], st["executed"], st["pending"]) == (1, 2, 2)
    run(t())


def test_duplicate_0172_not_counted_or_broadcast():
    async def t():
        rc, sm, ids = await _setup()
        await sm.process_responses_batch(U, H, [resp(ids[0], "0172")])
        out = await sm.process_responses_batch(U, H, [resp(ids[0], "0172")])
        assert out == []
        d, st = await _state(rc, ids[0])
        assert st["accepted"] == 1 and len(d["responses"]) == 1
    run(t())


def test_reject_pair_counts_once_and_pending_once():
    async def t():
        rc, sm, ids = await _setup()
        out = await sm.process_responses_batch(U, H, [resp(ids[0], "0144"), resp(ids[0], "0147")])
        assert len(out) == 2                      # both shown in history
        d, st = await _state(rc, ids[0])
        assert d["status"] == "rejected"
        assert st["rejected"] == 1 and st["pending"] == 2   # 3 sent - 1 left pending, NOT -2
    run(t())


def test_lone_0144_and_lone_0182_reject_the_order():
    async def t():
        rc, sm, ids = await _setup()
        await sm.process_responses_batch(U, H, [resp(ids[0], "0144"), resp(ids[1], "0182")])
        d0, _ = await _state(rc, ids[0]); d1, st = await _state(rc, ids[1])
        assert d0["status"] == "rejected" and d1["status"] == "rejected"
        assert st["rejected"] == 2 and st["pending"] == 1
    run(t())


def test_info_0103_does_not_leave_pending_then_accept_decrements_once():
    async def t():
        rc, sm, ids = await _setup()
        await sm.process_responses_batch(U, H, [resp(ids[0], "0103")])
        d, st = await _state(rc, ids[0])
        assert d["status"] == "pending" and st["pending"] == 3
        await sm.process_responses_batch(U, H, [resp(ids[0], "0172")])
        d, st = await _state(rc, ids[0])
        assert d["status"] == "accepted" and st["pending"] == 2
    run(t())


def test_one_batch_equals_many_single_batches():
    async def t():
        seq = [resp("%016d" % 1, "0172"), resp("%016d" % 2, "0147"), resp("%016d" % 1, "0105"),
               resp("%016d" % 3, "0172"), resp("%016d" % 2, "0144"), resp("%016d" % 3, "0105"),
               resp("%016d" % 3, "0105"), resp("%016d" % 1, "0172")]
        rc, sm, ids = await _setup()
        await sm.process_responses_batch(U, H, seq)
        ds = [await _state(rc, i) for i in ids]
        rc2, sm2, _ = await _setup()
        for r in seq:
            await sm2.process_responses_batch(U, H, [r])
        ds2 = [await _state(rc2, i) for i in ids]
        strip = lambda d: {k: v for k, v in d.items() if k not in ("responded_at", "sent_at") } | {
            "responses": [{k: v for k, v in x.items() if k != "received_at"} for x in d["responses"]]}
        assert [strip(d) for d, _ in ds] == [strip(d) for d, _ in ds2]
        assert ds[-1][1] == ds2[-1][1]
    run(t())


def test_legacy_single_path_matches_batched():
    async def t():
        rc, sm, ids = await _setup()
        for r in [resp(ids[0], "0172"), resp(ids[0], "0105"), resp(ids[1], "0144"), resp(ids[1], "0147")]:
            await sm.update_order_response(U, H, r[0], r[2], r[1])
        _, st_legacy = await _state(rc, ids[0])
        rc2, sm2, _ = await _setup()
        await sm2.process_responses_batch(U, H, [resp(ids[0], "0172"), resp(ids[0], "0105"), resp(ids[1], "0144"), resp(ids[1], "0147")])
        _, st_batch = await _state(rc2, ids[0])
        assert st_legacy == st_batch
    run(t())


def test_unknown_nonnumeric_and_backlog_ignored():
    async def t():
        rc, sm, ids = await _setup()
        sm._start_counter_cache[f"{U}_{H}"] = 2          # ids below 2 are backlog
        out = await sm.process_responses_batch(U, H, [
            resp("%016d" % 999, "0172"),                 # not our order
            ("HUBSYSTEMMSG", "x", "0172"),               # non-numeric
            (None, "x", "0172"),
            resp(ids[0], "0172"),                        # below start_counter
            resp(ids[1], "0172")])                       # ok
        assert [o[0] for o in out] == [ids[1]]
    run(t())
