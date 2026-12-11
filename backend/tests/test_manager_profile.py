"""MMTPManager: rate-limit admission on every send path, config-change awareness, merged event history, fault arming."""
import asyncio
import os
import sys
from types import SimpleNamespace as NS

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
os.environ.setdefault("ENVIRONMENT", "development")
import config_awareness as ca  # noqa: E402
import rate_limit as rl  # noqa: E402
from mmtp_service.diag import EventLog, FaultPlan  # noqa: E402


def hub_cfg(**kw):
    base = dict(server_ip="10.0.0.1", sender_port=1, receiver_port=2, sender_username="S", receiver_username="R",
                sender_password_encrypted="e1", receiver_password_encrypted="e2", window_size=None, rate_limit=0, rate_burst=0,
                hub_rate_limit=0, rate_mode="shape", allow_fault_injection=False, profile="custom", hub_name="h1")
    base.update(kw)
    return NS(**base)


class FakeSender:
    ready_to_send = True

    def __init__(self):
        self.batches = []
        self.session = NS(faults=FaultPlan(), events=EventLog())

    async def send_orders_batch(self, pairs):
        self.batches.append(list(pairs))
        return [(True, "BRK") for _ in pairs]

    async def send_order_with_counter(self, oid, app):
        self.batches.append([(oid, app)])
        return True, "BRK"

    async def send_raw_batch(self, items, layouts):
        self.batches.append(list(items))
        return [(True, "") for _ in items]


class WS:
    def __init__(self):
        self.sent = []

    async def send_to_user(self, uid, msg):
        self.sent.append((uid, msg))


@pytest.fixture
def mgr(monkeypatch):
    import app_config
    import mmtp_manager as mm
    cfg = {"USER_RATE_LIMIT_MAX": "0", "HUB_RATE_LIMIT_MAX": "0", "FAULT_INJECTION_ENABLED": "false"}

    async def fake_get(key, use_cache=True):
        return cfg[key] if key in cfg else "0"
    monkeypatch.setattr(app_config, "get_config", fake_get)
    monkeypatch.setattr(mm.app_config_module, "get_config", fake_get)
    ws = WS()
    monkeypatch.setitem(sys.modules, "main", NS(websocket_manager=ws))
    m = mm.MMTPManager()
    m._cfg, m._ws = cfg, ws
    return m


def put_session(m, **cfgkw):
    c = hub_cfg(**cfgkw)
    s = FakeSender()
    sess = {"sender": s, "receiver": None, "user_id": 7, "hub_name": "h1", "send_lock": asyncio.Lock(), "pending_orders": {},
            "limiter": rl.SendLimiter("10.0.0.1:1:S", lambda: None), "applied": ca.snapshot(c), "config_version": ca.version(ca.snapshot(c)),
            "stale": [], "events": EventLog(), "limits_ts": 0.0}
    m.sessions["7_h1"] = sess
    return sess, s


def run(coro):
    return asyncio.run(coro)


def test_no_limit_is_a_straight_pass_through(mgr):
    sess, s = put_session(mgr)
    assert run(mgr._admit(sess, 5000)) == 5000


def test_refuse_mode_limits_the_prefix_and_warns_once(mgr):
    sess, s = put_session(mgr, rate_limit=10, rate_mode="refuse")
    assert run(mgr._admit(sess, 25)) == 10
    assert run(mgr._admit(sess, 25)) == 0
    evs = sess["events"].since(0)[0]
    assert [e["kind"] for e in evs] == ["rate_limited"]            # throttled: one notice, not one per call
    assert len(mgr._ws.sent) == 1 and mgr._ws.sent[0][1]["type"] == "rate_limited"
    assert mgr._ws.sent[0][1]["refused"] == 15


def test_admin_ceiling_caps_the_hub_setting_and_applies_without_reconnect(mgr):
    sess, s = put_session(mgr, rate_limit=100, rate_mode="refuse")
    mgr._cfg["USER_RATE_LIMIT_MAX"] = "20"
    run(mgr._configure_limiter(sess))
    assert sess["limiter"].user_rate == 20
    assert run(mgr._admit(sess, 100)) == 20
    mgr._cfg["USER_RATE_LIMIT_MAX"] = "0"
    run(mgr._configure_limiter(sess))
    assert sess["limiter"].user_rate == 100


def test_send_orders_batch_sends_only_the_admitted_prefix(mgr):
    sess, s = put_session(mgr, rate_limit=3, rate_mode="refuse")
    ids = [f"{i:016d}" for i in range(1, 7)]
    res = run(mgr.send_orders_batch(7, "h1", ids, [f"m{i}" for i in range(6)]))
    assert [ok for ok, _ in res] == [True, True, True, False, False, False]
    assert [oid for oid, _ in s.batches[0]] == ids[:3]                 # nothing beyond the limit reached the wire
    assert set(sess["pending_orders"]) == set(ids[:3])                  # refused orders are not left pending


def test_send_order_with_counter_is_refused_over_the_limit(mgr):
    sess, s = put_session(mgr, rate_limit=1, rate_mode="refuse")
    first = run(mgr.send_order_with_counter(7, "h1", "0000000000000001", "x" * 227))
    second = run(mgr.send_order_with_counter(7, "h1", "0000000000000002", "x" * 227))
    assert second == (False, "")
    assert "0000000000000002" not in sess["pending_orders"]
    assert first == (True, "BRK") and len(s.batches) == 1       # only the first order reached the wire


def test_live_config_change_applies_rate_now_and_flags_connection_changes(mgr):
    sess, s = put_session(mgr)
    d = run(mgr.apply_config_change(7, "h1", hub_cfg(rate_limit=15, rate_mode="refuse", profile="cap")))
    assert d["reconnect"] == [] and "rate_limit" in d["live"]
    assert sess["limiter"].user_rate == 15 and sess["limiter"].mode == "refuse"
    assert sess["stale"] == [] and mgr._ws.sent == []
    d = run(mgr.apply_config_change(7, "h1", hub_cfg(rate_limit=15, rate_mode="refuse", profile="cap", sender_port=99, window_size=50)))
    assert set(d["reconnect"]) == {"sender_port", "window_size"}
    assert set(sess["stale"]) == {"sender_port", "window_size"}
    note = mgr._ws.sent[-1][1]
    assert note["type"] == "hub_config_stale" and note["hub_name"] == "h1" and "reconnect" in note["message"].lower()
    # the badge in the hub list
    assert set(mgr.stale_fields(7, hub_cfg(sender_port=99, window_size=50))) == {"sender_port", "window_size"}
    assert mgr.stale_fields(7, hub_cfg()) == []
    assert mgr.stale_fields(8, hub_cfg()) is None                      # another user has no session
    # saving the original values again clears it
    run(mgr.apply_config_change(7, "h1", hub_cfg(rate_limit=15, rate_mode="refuse", profile="cap")))
    assert sess["stale"] == []


def test_apply_config_change_without_a_live_session_is_a_noop(mgr):
    assert run(mgr.apply_config_change(7, "nope", hub_cfg())) is None


def test_events_are_merged_with_independent_cursors(mgr):
    sess, s = put_session(mgr)
    sess["events"].add("info", "config_live", "x")
    s.session.events.add("info", "tcp", "connected")
    r = type("R", (), {})()
    r.session = NS(events=EventLog(), faults=FaultPlan())
    r.session.events.add("error", "conx_nack", "refused", 3, "UNKNOWN_MEMBER", "check the username")
    sess["receiver"] = r
    out = run(mgr.session_events(7, "h1", {}))
    assert {e["source"] for e in out["events"]} == {"manager", "sender", "receiver"}
    again = run(mgr.session_events(7, "h1", out["cursor"]))
    assert again["events"] == []
    s.session.events.add("info", "ready", "ready")
    nxt = run(mgr.session_events(7, "h1", out["cursor"]))
    assert [e["kind"] for e in nxt["events"]] == ["ready"]
    assert run(mgr.session_events(8, "h1", {})) is None


def test_arm_fault_needs_permission_and_records_who_did_it(mgr):
    sess, s = put_session(mgr)
    with pytest.raises(PermissionError):
        run(mgr.arm_fault(7, "h1", "sender", "skip_seq"))
    s.session.faults.allowed = True
    res = run(mgr.arm_fault(7, "h1", "sender", "skip_seq"))
    assert res["armed"] == {"skip_seq": 1}
    assert any(e["kind"] == "fault" for e in sess["events"].since(0)[0])
    with pytest.raises(KeyError):
        run(mgr.arm_fault(8, "h1", "sender", "skip_seq"))
    with pytest.raises(ValueError):
        run(mgr.arm_fault(7, "h1", "receiver", "skip_seq"))        # no receiver on this hub


def test_faults_need_both_the_global_switch_and_the_hub_optin(mgr):
    assert run(mgr._faults_allowed(hub_cfg(allow_fault_injection=True))) is False       # global switch off
    mgr._cfg["FAULT_INJECTION_ENABLED"] = "true"
    assert run(mgr._faults_allowed(hub_cfg(allow_fault_injection=False))) is False      # hub did not opt in
    assert run(mgr._faults_allowed(hub_cfg(allow_fault_injection=True))) is True


def test_refusal_detail_prefers_the_explained_message(mgr):
    from mmtp_manager import MMTPManager
    assert MMTPManager._refusal_detail(NS(connect_error="X: bad", start_error=None), None) == ": X: bad"
    assert MMTPManager._refusal_detail(None, NS(connect_error=None, start_error="Y")) == ": Y"
    assert MMTPManager._refusal_detail(None, None) == ""
