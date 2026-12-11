"""Per-user / per-hub rate limiting (app/rate_limit.py)."""
import asyncio
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
import rate_limit as rl  # noqa: E402


class Clock:
    """Fake monotonic clock; sleep() advances it, so shaping tests run instantly and exactly."""
    def __init__(self):
        self.t = 1000.0
        self.slept = []

    def now(self):
        return self.t

    async def sleep(self, s):
        self.slept.append(s)
        self.t += s


def limiter(clock, **kw):
    lim = rl.SendLimiter("hub:1", lambda: None, now=clock.now, sleep=clock.sleep)
    lim.configure(kw.get("user", 0), kw.get("burst", 0), kw.get("hub", 0), kw.get("mode", "shape"))
    return lim


def test_effective_is_lower_of_nonzero():
    assert rl.effective(0, 0) == 0
    assert rl.effective(15, 0) == 15
    assert rl.effective(0, 50) == 50
    assert rl.effective(15, 50) == 15
    assert rl.effective(100, 50) == 50


def test_bucket_refill_and_burst():
    c = Clock()
    b = rl.TokenBucket(10, 0, c.now)       # 10/s, burst 10
    assert b.take(25) == 10
    assert b.take(1) == 0
    c.t += 0.5
    assert b.take(100) == 5
    c.t += 100
    assert b.take(100) == 10               # never above the burst


def test_unlimited_passes_everything():
    c = Clock()
    lim = limiter(c)
    assert not lim.active
    assert asyncio.run(lim.admit(5000)) == 5000
    assert c.slept == []


def test_shape_waits_and_sends_everything_at_the_configured_rate():
    c = Clock()
    lim = limiter(c, user=10, mode="shape")
    t0 = c.t
    assert asyncio.run(lim.admit(35)) == 35          # 10 now (burst) + 25 more at 10/s
    assert c.t - t0 == pytest.approx(2.5, abs=0.05)
    assert lim.snapshot()["admitted"] == 35 and lim.refused == 0


def test_shape_gives_up_after_max_wait_and_refuses_the_rest():
    c = Clock()
    lim = limiter(c, user=10, mode="shape")
    got = asyncio.run(lim.admit(1000, max_wait=2.0))
    assert 28 <= got <= 32                            # burst 10 + about 2 s * 10/s
    assert lim.refused == 1000 - got
    assert c.t - 1000.0 <= 2.01


def test_refuse_mode_never_waits():
    c = Clock()
    lim = limiter(c, user=10, mode="refuse")
    assert asyncio.run(lim.admit(25)) == 10
    assert c.slept == []
    assert asyncio.run(lim.admit(5)) == 0
    c.t += 1
    assert asyncio.run(lim.admit(5)) == 5


def test_burst_setting_is_the_bucket_size():
    c = Clock()
    lim = limiter(c, user=10, burst=50, mode="refuse")
    assert asyncio.run(lim.admit(80)) == 50


def test_reconfigure_keeps_tokens_and_applies_new_rate():
    c = Clock()
    lim = limiter(c, user=10, mode="refuse")
    assert asyncio.run(lim.admit(10)) == 10
    lim.configure(100, 0, 0, "refuse")                # limit raised live
    c.t += 0.1
    assert asyncio.run(lim.admit(100)) == 10
    lim.configure(0, 0, 0, "refuse")                  # limit removed live
    assert not lim.active and asyncio.run(lim.admit(1000)) == 1000


def test_hub_limit_without_redis_uses_a_local_bucket_and_counts_the_fallback():
    c = Clock()

    class Broken:
        async def eval(self, *a):
            raise ConnectionError("redis down")

    lim = rl.SendLimiter("hub:1", lambda: Broken(), now=c.now, sleep=c.sleep)
    lim.configure(0, 0, 20, "refuse")
    assert asyncio.run(lim.admit(50)) == 20
    assert lim.redis_fallbacks >= 1


def test_user_tokens_are_returned_when_the_hub_grants_less():
    c = Clock()
    lim = limiter(c, user=100, hub=10, mode="refuse")
    assert asyncio.run(lim.admit(50)) == 10           # hub allows 10
    # the 40 user tokens that were taken but not used must be back: next call is limited by the hub only
    c.t += 1
    assert asyncio.run(lim.admit(10)) == 10
    assert lim._user.tokens > 60


def _redis_url():
    return os.environ.get("TEST_REDIS_URL") or "redis://127.0.0.1:6390/0"


@pytest.fixture
def redis_client():
    import redis.asyncio as aredis
    try:
        import socket
        socket.create_connection(("127.0.0.1", 6390), 0.3).close()
    except OSError:
        if not os.environ.get("TEST_REDIS_URL"):
            pytest.skip("no Redis on 6390")
    return aredis.from_url(_redis_url(), decode_responses=True)


def test_hub_bucket_is_shared_between_limiters_through_redis(redis_client):
    """Two sessions (two backend processes) on the same hub login draw from ONE bucket."""
    async def go():
        key = f"pytest-{os.getpid()}"
        await redis_client.delete(f"ratelimit:hub:{key}")
        a = rl.SendLimiter(key, lambda: redis_client)
        b = rl.SendLimiter(key, lambda: redis_client)
        a.configure(0, 0, 100, "refuse")
        b.configure(0, 0, 100, "refuse")
        ga, gb = await a.admit(70), await b.admit(70)
        assert ga == 70 and gb == 30                  # 100 in the shared bucket, not 200
        await redis_client.delete(f"ratelimit:hub:{key}")
        await redis_client.aclose()
    asyncio.run(go())


# ---- rules: per hub, per user, send and receive -------------------------------------------------------------------------
RULES = {"hubs": {
    "*": {"mode": "shape", "burst": 0, "hub": {"send": 1000, "recv": None}, "default_user": {"send": None, "recv": 500}, "users": {}},
    "HUB-A": {"mode": "refuse", "burst": 20, "hub": {"send": 200, "recv": 300}, "default_user": {"send": 50, "recv": None},
              "users": {"7": {"send": 10, "recv": 0}, "8": {"send": 0, "recv": 5}}},
}}


def test_resolve_user_override_beats_hub_default_beats_all_hubs():
    assert rl.resolve(RULES, "HUB-A", 7, "send")[0] == 10          # explicit user on this hub
    assert rl.resolve(RULES, "HUB-A", 9, "send")[0] == 50          # hub's default user
    assert rl.resolve(RULES, "HUB-A", 8, "send")[0] == 0           # explicit 0 = unlimited, beats the default 50
    assert rl.resolve(RULES, "HUB-B", 9, "recv")[0] == 500         # hub without its own entry: the "*" entry


def test_resolve_receive_is_independent_and_inherits():
    assert rl.resolve(RULES, "HUB-A", 7, "recv")[0] == 0           # user 7: recv 0 = unlimited
    assert rl.resolve(RULES, "HUB-A", 9, "recv")[0] == 500         # inherited from "*" default_user
    assert rl.resolve(RULES, "HUB-A", 9, "recv")[1] == 300         # hub total, receive
    assert rl.resolve(RULES, "HUB-A", 9, "send")[1] == 200         # hub total, send


def test_resolve_mode_burst_and_unknown_hub():
    assert rl.resolve(RULES, "HUB-A", 1, "send")[2:] == (20, "refuse")
    assert rl.resolve(RULES, "HUB-Z", 1, "send")[1:] == (1000, 0, "shape")
    assert rl.resolve({}, "X", 1, "send") == (0, 0, 0, "shape")


def test_validate_rules_rejects_bad_input():
    with pytest.raises(ValueError):
        rl.validate_rules({"hubs": {"A": {"mode": "burn"}}})
    with pytest.raises(ValueError):
        rl.validate_rules({"hubs": {"A": {"hub": {"send": "many"}}}})
    with pytest.raises(ValueError):
        rl.validate_rules({"hubs": {"A": {"users": {"bob": {"send": 1}}}}})
    ok = rl.validate_rules({"hubs": {"A": {"users": {"3": {"send": "5"}}}}})
    assert ok["hubs"]["A"]["users"]["3"] == {"send": 5, "recv": None}


def test_receive_pacing_waits_without_dropping():
    c = Clock()
    lim = rl.SendLimiter("hub:r", lambda: None, now=c.now, sleep=c.sleep)
    lim.direction = "recv"
    lim.configure(10, 10, 0, "shape")

    async def go():
        return await lim.admit(30, max_wait=None)
    assert asyncio.run(go()) == 30                                  # nothing is dropped...
    assert c.t - 1000.0 >= 1.9                                      # ...it is paced: 30 at 10/s with a burst of 10 takes about 2 s


def test_receive_pacing_stops_when_session_is_gone():
    c = Clock()
    lim = rl.SendLimiter("hub:r", lambda: None, now=c.now, sleep=c.sleep)
    lim.configure(1, 1, 0, "shape")
    alive = iter([True, False, False])

    async def go():
        return await lim.admit(100, max_wait=None, alive=lambda: next(alive, False))
    assert asyncio.run(go()) < 100


def test_hub_key_includes_direction_so_send_and_receive_do_not_share_a_bucket():
    seen = []

    class R:
        async def eval(self, lua, n, key, *a):
            seen.append(key)
            return [a[2], 0]
    c = Clock()
    for d in ("send", "recv"):
        lim = rl.SendLimiter("H", lambda: R(), now=c.now, sleep=c.sleep)
        lim.direction = d
        lim.configure(0, 0, 10, "shape")
        asyncio.run(lim.admit(1))
    assert seen == ["ratelimit:hub:H:send", "ratelimit:hub:H:recv"]


def test_manager_refuses_excess_sends_and_paces_nothing_when_unlimited(monkeypatch):
    import json as _json
    import app_config
    import mmtp_manager as mm

    class Sender:
        ready_to_send = True

        async def send_orders_batch(self, pairs):
            return [(True, oid) for oid, _ in pairs]

    async def fake_get(key, use_cache=True):
        return _json.dumps({"hubs": {"H": {"mode": "refuse", "burst": 3, "default_user": {"send": 3}}}}) if key == "RATE_LIMITS" else ""
    monkeypatch.setattr(app_config, "get_config", fake_get)

    async def no_ws(*a, **k):
        return None
    import types
    monkeypatch.setattr(mm, "_main", types.SimpleNamespace(websocket_manager=types.SimpleNamespace(send_to_user=no_ws)))
    from mmtp_service.diag import EventLog

    def mk(uid, hub):
        return {"user_id": uid, "hub_name": hub, "sender": Sender(), "pending_orders": {}, "send_lock": asyncio.Lock(), "events": EventLog(),
                "applied": {}, "limits_ts": 0.0, "limiter": rl.SendLimiter(hub, lambda: None)}
    mgr = mm.MMTPManager()
    sess = mk(5, "H")
    mgr.sessions["5_H"] = sess

    async def go():
        res = await mgr.send_orders_batch(5, "H", [f"o{i}" for i in range(10)], ["m"] * 10)
        other = mk(6, "NOLIMIT")
        mgr.sessions["6_NOLIMIT"] = other
        free = await mgr.send_orders_batch(6, "NOLIMIT", [f"p{i}" for i in range(10)], ["m"] * 10)
        return res, free
    res, free = asyncio.run(go())
    assert [ok for ok, _ in res].count(True) == 3                    # 3 per second allowed, the other 7 refused
    assert sorted(sess["pending_orders"]) == ["o0", "o1", "o2"]      # refused orders were never registered as pending
    assert all(ok for ok, _ in free)                                 # a hub without a rule is untouched
    assert {r["direction"] for r in mgr.rate_snapshot()} == {"send", "recv"}


def test_admin_ceilings_and_fault_switch_are_validated():
    import app_config as ac
    for key in ("USER_RATE_LIMIT_MAX", "HUB_RATE_LIMIT_MAX"):
        assert ac.normalize_value(key, " 15 ") == "15" and ac.normalize_value(key, "0") == "0"
        for bad in ("abc", "-5", "1.5", "99999999"):
            try:
                ac.normalize_value(key, bad)
                assert False, (key, bad)
            except ValueError:
                pass
    assert ac.normalize_value("FAULT_INJECTION_ENABLED", "TRUE") == "true"
    try:
        ac.normalize_value("FAULT_INJECTION_ENABLED", "yes")
        assert False
    except ValueError:
        pass


def test_admin_rule_burst_can_tighten_the_config_burst():
    import rate_limit as rlm
    assert rlm.effective(25, 10) == 10 and rlm.effective(0, 10) == 10 and rlm.effective(25, 0) == 25


def test_system_config_values_that_would_break_a_restart_are_refused():
    import app_config as ac
    assert ac.normalize_value("REDIS_URL", "redis://redis:6379/0") == "redis://redis:6379/0"
    assert ac.normalize_value("REDIS_URL", "rediss://:pw@h:6380/2")
    for bad in ("not a url", "http://x", "redis://", "redis://h:99999999/0", "redis://h:6379/abc", ""):
        try:
            ac.normalize_value("REDIS_URL", bad)
            assert False, bad
        except ValueError:
            pass
    assert ac.normalize_value("KAFKA_BOOTSTRAP_SERVERS", "a:9092, b:9093") == "a:9092,b:9093"
    for bad in ("", "; rm -rf", "a:99999", "a b:1"):
        try:
            ac.normalize_value("KAFKA_BOOTSTRAP_SERVERS", bad)
            assert False, bad
        except ValueError:
            pass
    assert ac.normalize_value("MMTP_ADMIN_LAYOUTS", "") == ""
    for bad in ("{bad", "[1]"):
        try:
            ac.normalize_value("MMTP_ADMIN_LAYOUTS", bad)
            assert False, bad
        except ValueError:
            pass
