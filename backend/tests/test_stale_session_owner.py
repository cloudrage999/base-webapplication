"""Regression: a request that lands on the WRONG backend (nginx failover under load)
must never end a live session whose hub sockets belong to another backend."""
import os, sys, asyncio
from datetime import datetime, timedelta
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://x:x@127.0.0.1/x")
os.environ.setdefault("JWT_SECRET", "x" * 40)
from cryptography.fernet import Fernet
os.environ.setdefault("ENCRYPTION_KEY", Fernet.generate_key().decode())
os.environ.setdefault("ENVIRONMENT", "development")
os.makedirs("static", exist_ok=True)
import main as M
from session_manager import INSTANCE_ID

OLD = (datetime.utcnow() - timedelta(minutes=5)).isoformat()

def sd(owner, status="active", created=OLD):
    d = {"hub_name": "h", "status": status, "created_at": created}
    if owner is not None:
        d["owner"] = owner
    return d

def stale(d):
    return asyncio.get_event_loop().run_until_complete(M._is_stale_session(7, d)) if False else asyncio.run(M._is_stale_session(7, d))

def test_foreign_owner_is_never_reaped():
    M.mmtp_manager.sessions.pop("7_h", None)
    assert stale(sd("some-other-backend")) is False

def test_unowned_legacy_session_is_never_reaped():
    M.mmtp_manager.sessions.pop("7_h", None)
    assert stale(sd(None)) is False

def test_own_ghost_session_is_reaped():
    M.mmtp_manager.sessions.pop("7_h", None)
    assert stale(sd(INSTANCE_ID)) is True

def test_own_live_session_is_not_reaped():
    M.mmtp_manager.sessions["7_h"] = {}
    try:
        assert stale(sd(INSTANCE_ID)) is False
    finally:
        M.mmtp_manager.sessions.pop("7_h", None)

def test_young_session_has_grace_period():
    M.mmtp_manager.sessions.pop("7_h", None)
    assert stale(sd(INSTANCE_ID, created=datetime.utcnow().isoformat())) is False


# --- connecting again after a backend restart -------------------------------------------------------------------------
import json
import pytest
import routers.session as RS


class _Redis:
    def __init__(self, rec): self.rec = rec
    async def get(self, key): return json.dumps(self.rec) if self.rec else None
    async def delete(self, key): self.rec = None


class _SM:
    def __init__(self, rec): self.redis = _Redis(rec); self.ended = []
    async def end_session(self, uid, hub, reason=""): self.ended.append((uid, hub, reason)); self.redis.rec = None


class _ReachedConnect(Exception):
    pass


def _create(monkeypatch, rec):
    sm = _SM(rec)
    monkeypatch.setattr(M, "session_manager", sm)
    def _db():
        raise _ReachedConnect()          # past the "already active" check: about to load the hub config and connect
    monkeypatch.setattr(RS, "AsyncSessionLocal", _db)
    M.mmtp_manager.sessions.pop("7_h", None)
    return sm, asyncio.run(RS.create_session({"hub_name": "h"}, {"user_id": 7, "username": "u"}))


def test_create_after_restart_connects_again(monkeypatch):
    """Redis still says 'active' (written before the restart) but this backend holds no connection: connect anew,
    instead of answering 'already_active' and leaving the user with a session that cannot send."""
    with pytest.raises(_ReachedConnect):
        _create(monkeypatch, {**sd(INSTANCE_ID), "session_id": "s1"})


def test_create_keeps_a_session_owned_by_another_backend(monkeypatch):
    sm, r = _create(monkeypatch, {**sd("some-other-backend"), "session_id": "s1"})
    assert r["status"] == "already_active" and sm.ended == []


# --- the owner's backend is gone (2026-11): take the session over, or end it so the user can reconnect ---------------
import json as _json
import placement as _pl


class _HB:
    """Heartbeats as placement.live_slots reads them."""
    def __init__(self, hosts):
        self.d = {_pl.hb_key(i + 1): _json.dumps({"sessions": 0, "host": h} if h is not None else {"sessions": 0}) for i, h in enumerate(hosts)}
    async def get(self, k): return self.d.get(k)


def _setup(monkeypatch, hosts, reattach_ok):
    calls = []
    async def fake_reattach(uid, hub):
        calls.append((uid, hub)); return reattach_ok
    M.mmtp_manager.sessions.pop("7_h", None)
    import routers.session as RS
    monkeypatch.setattr(RS.auth, "ctl", lambda: _HB(hosts) if hosts is not None else None)
    monkeypatch.setattr(RS.mmtp_manager, "reattach_session", fake_reattach)
    return calls


def test_dead_owner_session_is_taken_over(monkeypatch):
    calls = _setup(monkeypatch, [INSTANCE_ID, "backend-2"], reattach_ok=True)
    assert stale(sd("backend-3")) is False and calls == [(7, "h")]


def test_dead_owner_session_without_hubd_is_ended(monkeypatch):
    # it used to show "connected" forever after a failover; now it is ended and the user can reconnect
    calls = _setup(monkeypatch, [INSTANCE_ID, "backend-2"], reattach_ok=False)
    assert stale(sd("backend-3")) is True and calls == [(7, "h")]


def test_live_owner_is_never_touched(monkeypatch):
    calls = _setup(monkeypatch, [INSTANCE_ID, "backend-3"], reattach_ok=True)
    assert stale(sd("backend-3")) is False and calls == []


def test_owner_status_unknown_is_never_touched(monkeypatch):
    for hosts in (None, [], [INSTANCE_ID, None]):            # no Redis, no heartbeat, an older backend without "host"
        calls = _setup(monkeypatch, hosts, reattach_ok=True)
        assert stale(sd("backend-3")) is False and calls == [], hosts


def test_restarted_backend_takes_its_own_session_back(monkeypatch):
    calls = _setup(monkeypatch, [INSTANCE_ID], reattach_ok=True)
    assert stale(sd(INSTANCE_ID)) is False and calls == [(7, "h")]
    calls = _setup(monkeypatch, [INSTANCE_ID], reattach_ok=True)
    assert stale(sd(INSTANCE_ID, created=datetime.utcnow().isoformat())) is False and calls == []   # grace: no takeover attempt


def test_owner_alive_reads_heartbeats():
    run = lambda c: asyncio.run(c)
    assert run(_pl.owner_alive(_HB(["a", "b"]), "b")) is True
    assert run(_pl.owner_alive(_HB(["a", "b"]), "c")) is False
    assert run(_pl.owner_alive(_HB([]), "c")) is None
    assert run(_pl.owner_alive(_HB(["a", None]), "c")) is None
    assert run(_pl.owner_alive(None, "c")) is None
    assert run(_pl.owner_alive(_HB(["a"]), "")) is None
