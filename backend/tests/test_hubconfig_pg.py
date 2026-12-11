"""Hub config save/list against a REAL PostgreSQL (profile columns, admin-only fault opt-in, live-session notification).

Needs a database that already has schema.sql (+ migrations) loaded:  TEST_PG_URL=postgresql://user@host:port/db
Skipped otherwise. Runs in a subprocess so the app binds to that database regardless of what other tests imported.
"""
import os
import subprocess
import sys
import textwrap

import pytest

URL = os.environ.get("TEST_PG_URL")
pytestmark = pytest.mark.skipif(not URL, reason="TEST_PG_URL not set")

SCRIPT = textwrap.dedent('''
    import asyncio, os, sys
    sys.path.insert(0, os.path.join(os.environ["BACKEND"], "app"))
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from sqlalchemy import text
    import database
    from auth import get_current_user
    from routers import hubconfig
    from mmtp_manager import mmtp_manager
    import config_awareness as ca, rate_limit as rl
    from mmtp_service.diag import EventLog
    from types import SimpleNamespace as NS

    import subprocess
    def psql(q):
        r = subprocess.run(["psql", os.environ["PLAIN_URL"], "-Atq", "-c", q], capture_output=True, text=True)
        assert r.returncode == 0, r.stderr
        return [tuple(l.split("|")) for l in r.stdout.splitlines() if l]

    uid = int(psql("insert into users (username, password_hash, role) values ('hc_test', 'x', 'user') "
                   "on conflict (username) do update set role='user' returning id")[0][0])
    psql(f"delete from hub_configs where user_id={uid}")
    user = {"user_id": uid, "username": "hc_test", "role": "user"}
    app = FastAPI(); app.include_router(hubconfig.router)
    app.dependency_overrides[get_current_user] = lambda: user
    tc = TestClient(app); c = tc.__enter__()      # one event loop for every request (asyncpg pool is loop-bound)
    base = dict(hub_name="hubone", server_ip="10.1.1.1", sender_port=20010, receiver_port=20020, sender_username="SND",
                receiver_username="RCV", sender_password="pw123456", receiver_password="pw654321")
    def row():
        w, a, b_, h, m, p, f = psql("select coalesce(window_size::text,''), rate_limit, rate_burst, hub_rate_limit, rate_mode, profile, "
                                    f"allow_fault_injection from hub_configs where user_id={uid} and hub_name='hubone'")[0]
        return (int(w) if w else None, int(a), int(b_), int(h), m, p, f == "t")

    r = c.post("/api/config/hub", json={**base, "profile": "cap"}); assert r.status_code == 200, r.text
    assert tuple(row()) == (50, 15, 15, 0, "shape", "cap", False), row()
    r = c.post("/api/config/hub", json={**base, "profile": "cap", "window_size": 80, "rate_limit": 0, "hub_rate_limit": 300, "rate_mode": "refuse"})
    assert r.status_code == 200, r.text
    assert tuple(row()) == (80, 0, 15, 300, "refuse", "cap", False), row()
    # untouched profile fields on an old client (nothing sent) -> custom defaults
    r = c.post("/api/config/hub", json=base); assert r.status_code == 200
    assert tuple(row()) == (None, 0, 0, 0, "shape", "custom", False), row()
    # non-admin cannot switch fault injection on
    c.post("/api/config/hub", json={**base, "allow_fault_injection": True}); assert row()[6] is False
    user["role"] = "admin"
    c.post("/api/config/hub", json={**base, "allow_fault_injection": True}); assert row()[6] is True
    # ... and a later non-admin save does not switch it off by accident
    user["role"] = "user"
    c.post("/api/config/hub", json={**base, "allow_fault_injection": False}); assert row()[6] is True
    # validation
    for bad in ({"rate_mode": "burst"}, {"window_size": 0}, {"rate_limit": -1}, {"profile": "nope"}):
        assert c.post("/api/config/hub", json={**base, **bad}).status_code == 422, bad
    # list + get return the profile; no live session -> session_stale is None
    lst = c.get("/api/config/hubs")
    item = [h for h in lst.json() if h["hub_name"] == "hubone"][0]
    assert item and item["profile"] == "custom" and item["rate_mode"] == "shape" and item["session_stale"] is None, lst.text

    # a LIVE session: rate edits apply at once, connection edits mark it stale
    cfg = tc.portal.call(hubconfig._load_hub, uid, "hubone")
    snap = ca.snapshot(cfg)
    ws_sent = []
    class WS:
        async def send_to_user(self, u, m): ws_sent.append(m)
    sys.modules["main"] = NS(websocket_manager=WS())
    mmtp_manager.sessions[f"{uid}_hubone"] = {"sender": None, "receiver": None, "user_id": uid, "hub_name": "hubone", "applied": dict(snap),
        "limiter": rl.SendLimiter("k"), "stale": [], "events": EventLog(), "limits_ts": 0.0, "config_version": ca.version(snap)}
    r = c.post("/api/config/hub", json={**base, "rate_limit": 25}); assert r.status_code == 200, r.text
    ls = r.json()["live_session"]; assert ls == {"reconnect": [], "live": ["rate_limit"]}, ls
    assert mmtp_manager.sessions[f"{uid}_hubone"]["limiter"].user_rate == 25
    r = c.post("/api/config/hub", json={**base, "rate_limit": 25, "sender_port": 20011}); ls = r.json()["live_session"]
    assert ls["reconnect"] == ["sender_port"], ls
    assert ws_sent and ws_sent[-1]["type"] == "hub_config_stale"
    item = [h for h in c.get("/api/config/hubs").json() if h["hub_name"] == "hubone"][0]
    assert item["session_stale"] == ["sender_port"], item
    del mmtp_manager.sessions[f"{uid}_hubone"]
    psql(f"delete from hub_configs where user_id={uid}")
    tc.__exit__(None, None, None)
    print("HUBCONFIG-PG-OK")
''')


def test_hub_config_round_trip_against_postgres():
    env = {**os.environ, "DATABASE_URL": URL.replace("postgresql://", "postgresql+asyncpg://"), "BACKEND": os.path.join(os.path.dirname(__file__), ".."),
           "ENVIRONMENT": "development", "PLAIN_URL": URL}
    r = subprocess.run([sys.executable, "-W", "ignore", "-c", SCRIPT], env=env, capture_output=True, text=True, timeout=120)
    assert "HUBCONFIG-PG-OK" in r.stdout, (r.stdout[-1500:], r.stderr[-3000:])
