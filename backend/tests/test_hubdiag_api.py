"""HTTP layer of the hub diagnostics endpoints (explain, info, events, faults) with a stubbed manager."""
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
os.environ.setdefault("ENVIRONMENT", "development")
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from auth import get_current_user  # noqa: E402
from routers import hubdiag, hubconfig  # noqa: E402


@pytest.fixture
def client(monkeypatch):
    app = FastAPI()
    app.include_router(hubdiag.router)
    app.include_router(hubconfig.router)
    user = {"user_id": 7, "username": "u", "role": "user"}
    app.dependency_overrides[get_current_user] = lambda: user
    calls = []

    class M:
        def session_info(self, uid, hub):
            return None if hub == "none" else {"hub_name": hub, "faults_allowed": True, "stale": [], "rate": {}}

        async def session_events(self, uid, hub, after):
            return None if hub == "none" else {"events": [{"id": 1, "kind": "tcp"}], "cursor": after}

        async def arm_fault(self, uid, hub, role, fault, param=0):
            calls.append((uid, hub, role, fault, param))
            if hub == "none":
                raise KeyError("no live session for this hub")
            if fault == "forbidden":
                raise PermissionError("x")
            if fault == "bad":
                raise ValueError("unknown fault 'bad'")
            return {"ok": True, "armed": {fault: 1}}
    monkeypatch.setattr(hubdiag, "mmtp_manager", M())
    monkeypatch.setattr(hubdiag.audit_log, "write_audit_background", lambda *a, **k: calls.append(("audit", a, k)))
    c = TestClient(app)
    c.user, c.calls = user, calls
    return c


def test_explain_all_and_one(client):
    assert set(client.get("/api/hub/explain").json()) == {"conx_nack", "start_nack", "dcnx", "err_ind"}
    r = client.get("/api/hub/explain", params={"kind": "start_nack", "code": 3})
    assert r.json()["name"] == "MESSAGE_ID_NOT_FOUND"
    assert client.get("/api/hub/explain", params={"kind": "start_nack"}).status_code == 400
    assert client.get("/api/hub/explain", params={"kind": "x", "code": 1}).status_code == 400


def test_info_and_events_404_without_a_session(client):
    assert client.get("/api/session/info", params={"hub_name": "h"}).status_code == 200
    assert client.get("/api/session/info", params={"hub_name": "none"}).status_code == 404
    r = client.get("/api/session/events", params={"hub_name": "h", "sender": 5})
    assert r.status_code == 200 and r.json()["cursor"] == {"manager": 0, "sender": 5, "receiver": 0}
    assert client.get("/api/session/events", params={"hub_name": "none"}).status_code == 404


def test_fault_is_admin_only(client):
    r = client.post("/api/session/fault", json={"hub_name": "h", "fault": "skip_seq"})
    assert r.status_code == 403 and "administrator" in r.json()["detail"]
    assert client.calls == []                                   # never reached the manager


def test_fault_as_admin_validates_and_audits(client):
    client.user["role"] = "admin"
    ok = client.post("/api/session/fault", json={"hub_name": "h", "fault": "skip_seq", "role": "sender"})
    assert ok.status_code == 200 and ok.json()["armed"] == {"skip_seq": 1}
    assert any(c[0] == "audit" for c in client.calls)
    assert client.post("/api/session/fault", json={"hub_name": "h"}).status_code == 400
    assert client.post("/api/session/fault", json={"hub_name": "h", "fault": "x", "role": "boss"}).status_code == 400
    assert client.post("/api/session/fault", json={"hub_name": "h", "fault": "x", "param": "abc"}).status_code == 400
    assert client.post("/api/session/fault", json={"hub_name": "none", "fault": "skip_seq"}).status_code == 404
    r = client.post("/api/session/fault", json={"hub_name": "h", "fault": "forbidden"})
    assert r.status_code == 403 and "FAULT_INJECTION_ENABLED" in r.json()["detail"]
    assert client.post("/api/session/fault", json={"hub_name": "h", "fault": "bad"}).status_code == 400


def test_fault_catalog_enabled_only_for_admins(client):
    r = client.get("/api/session/faults", params={"hub_name": "h"}).json()
    assert r["enabled"] is False and len(r["faults"]) == 8
    client.user["role"] = "admin"
    assert client.get("/api/session/faults", params={"hub_name": "h"}).json()["enabled"] is True


def test_profiles_and_loopback_preset_endpoints(client):
    p = client.get("/api/config/hub-profiles").json()["profiles"]
    assert [x["name"] for x in p] == ["custom", "app", "cap"]
    lo = client.get("/api/config/hub-presets/loopback").json()
    assert lo["server_ip"] == "loopback" and lo["sender_port"] == 20010
