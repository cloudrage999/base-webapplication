"""Slot placement: least-loaded, sticky, health-aware, drain-aware, fail-open."""
import os, sys, asyncio
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
import redis.asyncio as aioredis
import placement as pl
import pytest, redis as _sync


@pytest.fixture(autouse=True)
def _clean_redis():
    _sync.from_url(os.getenv("TEST_REDIS_URL", "redis://127.0.0.1:6390/7")).flushdb()
    yield


def run(c): return asyncio.run(c)
def make():
    # placement is one Lua script now, so these tests need a real Redis (fakeredis has no Lua): the CI/test Redis on 6390
    r = aioredis.from_url(os.getenv("TEST_REDIS_URL", "redis://127.0.0.1:6390/7"), decode_responses=True)
    asyncio.get_event_loop_policy()  # noqa
    return r


def env(monkeypatch=None):
    os.environ["BACKEND_SLOT"] = "1"
    os.environ["PLACEMENT_SLOTS"] = "1,2,3,4"
    os.environ.pop("PLACEMENT_MODE", None)


async def beat(r, slot, sessions=0, uids=(), lag=0.0):
    await pl.publish_heartbeat(r, slot, {"sessions": sessions, "uids": list(uids), "ws": 0, "lag_ms": lag})


def test_disabled_without_slot_env():
    os.environ.pop("BACKEND_SLOT", None)
    async def go():
        r = make(); await beat(r, 1)
        assert await pl.pick_slot(r, 5) is None
    run(go())


def test_no_heartbeats_fails_open():
    env()
    async def go():
        assert await pl.pick_slot(make(), 5) is None      # caller issues a legacy token
    run(go())


def test_four_users_spread_over_four_slots():
    """The 9.4% problem: with hashing four heavy users usually collide; here they never do."""
    env()
    async def go():
        r = make()
        for s in (1, 2, 3, 4): await beat(r, s)
        got = [await pl.pick_slot(r, u) for u in (101, 102, 103, 104)]
        assert sorted(got) == [1, 2, 3, 4]
    run(go())


def test_prefers_slot_with_fewer_sessions():
    env()
    async def go():
        r = make()
        await beat(r, 1, sessions=3); await beat(r, 2, sessions=0); await beat(r, 3, sessions=2); await beat(r, 4, sessions=3)
        assert await pl.pick_slot(r, 7) == 2
    run(go())


def test_user_with_live_hub_session_goes_to_its_owner():
    env()
    async def go():
        r = make()
        await beat(r, 1, sessions=0); await beat(r, 2, sessions=9, uids=[42])
        assert await pl.pick_slot(r, 42) == 2          # even though slot 1 is emptier
    run(go())


def test_second_login_of_same_user_is_sticky():
    env()
    async def go():
        r = make()
        for s in (1, 2, 3, 4): await beat(r, s)
        first = await pl.pick_slot(r, 9)
        for s in (1, 2, 3, 4): await beat(r, s, sessions=(5 if s == first else 0))   # first slot now looks busy
        assert await pl.pick_slot(r, 9) == first        # still the same process for browser #2
    run(go())


def test_dead_slot_is_never_chosen_and_sticky_user_is_reassigned():
    env()
    async def go():
        r = make()
        for s in (1, 2, 3, 4): await beat(r, s)
        first = await pl.pick_slot(r, 11)
        await r.delete(pl.hb_key(first))                # backend crashed: heartbeat expired
        again = await pl.pick_slot(r, 11)
        assert again is not None and again != first
    run(go())


def test_draining_slot_gets_no_new_users_but_keeps_its_own():
    env()
    async def go():
        r = make()
        await beat(r, 1, sessions=0); await beat(r, 2, sessions=5, uids=[77])
        await r.sadd(pl.DRAIN_KEY, 1)
        assert await pl.pick_slot(r, 500) == 2          # new user avoids draining slot 1
        assert await pl.pick_slot(r, 77) == 2           # existing user stays
    run(go())


def test_login_burst_inside_one_heartbeat_interval_is_spread():
    env()
    async def go():
        r = make()
        for s in (1, 2, 3, 4): await beat(r, s)          # all look idle (stale view)
        got = [await pl.pick_slot(r, 1000 + i) for i in range(8)]
        counts = {s: got.count(s) for s in (1, 2, 3, 4)}
        assert max(counts.values()) == 2 and min(counts.values()) == 2, counts   # reservations balance a stale view
    run(go())


def test_token_format_roundtrip():
    assert pl.make_token(3, 42, "abc_DEF-123") == "3.42.abc_DEF-123"
    assert pl.make_token(None, 42, "abc") == "42.abc"


def test_concurrent_logins_of_one_user_get_one_slot():
    """The race the Lua script closes: N simultaneous logins for the SAME user must all land on the same slot."""
    env()
    async def go():
        r = make()
        for s in (1, 2, 3, 4): await beat(r, s)
        got = await asyncio.gather(*[pl.pick_slot(make(), 777) for _ in range(40)])
        assert len(set(got)) == 1 and got[0] in (1, 2, 3, 4)
    run(go())
