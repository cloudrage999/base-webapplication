"""mmtp_manager.reattach_session: one takeover at a time (per process and across backends), the attach path is used, the
session's counters are kept (adopt_session), and every failure ends in False without side effects."""
import asyncio
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://x:x@127.0.0.1/x")
os.environ.setdefault("JWT_SECRET", "x" * 40)
from cryptography.fernet import Fernet  # noqa: E402
os.environ.setdefault("ENCRYPTION_KEY", Fernet.generate_key().decode())
os.environ.setdefault("ENVIRONMENT", "development")
os.makedirs("static", exist_ok=True)
import main as M  # noqa: E402,F401
import mmtp_manager as MM  # noqa: E402


class Lease:
    def __init__(self, held=None): self.d = {} if held is None else {"hubd:adopt:7_h": held}
    async def set(self, k, v, nx=False, ex=None):
        if nx and k in self.d:
            return None
        self.d[k] = v; return True
    async def get(self, k): return self.d.get(k)
    async def delete(self, k): self.d.pop(k, None)


class FakeDb:
    def __init__(self, cfg): self.cfg = cfg
    async def __aenter__(self): return self
    async def __aexit__(self, *a): return False
    async def execute(self, _q):
        cfg = self.cfg
        class R:
            def scalar_one_or_none(self): return cfg
        return R()


def _wire(monkeypatch, lease, cfg=object(), create_ok=True, delay=0.0):
    mgr = MM.MMTPManager()
    calls = {"create": [], "adopt": []}

    async def create(uid, hub, config, connecting_username="", attach=False):
        calls["create"].append((uid, hub, attach))
        await asyncio.sleep(delay)
        if not create_ok:
            raise MM._hubd_client.HubdNotAttachable("gone")
        mgr.sessions[f"{uid}_{hub}"] = {}

    monkeypatch.setattr(MM._hubd_client, "enabled", lambda: True)
    monkeypatch.setattr(MM.auth, "ctl", lambda: lease)
    monkeypatch.setattr(mgr, "create_session", create)
    import database
    monkeypatch.setattr(database, "AsyncSessionLocal", lambda: FakeDb(cfg))
    return mgr, calls


def test_takeover_uses_attach_and_keeps_counters(monkeypatch):
    class SM:
        async def adopt_session(self, uid, hub): calls["adopt"].append((uid, hub)); return True
    lease = Lease()
    mgr, calls = _wire(monkeypatch, lease)
    monkeypatch.setattr(MM._main, "session_manager", SM())
    assert asyncio.run(mgr.reattach_session(7, "h")) is True
    assert calls["create"] == [(7, "h", True)] and calls["adopt"] == [(7, "h")]
    assert lease.d == {}                                   # the lease is released


def test_concurrent_calls_take_over_once(monkeypatch):
    class SM:
        async def adopt_session(self, uid, hub): return True
    mgr, calls = _wire(monkeypatch, Lease(), delay=0.05)
    monkeypatch.setattr(MM._main, "session_manager", SM())

    async def go():
        return await asyncio.gather(*(mgr.reattach_session(7, "h") for _ in range(5)))
    assert asyncio.run(go()) == [True] * 5 and len(calls["create"]) == 1


def test_another_backend_holding_the_lease_wins(monkeypatch):
    lease = Lease(held="backend-2:1")
    mgr, calls = _wire(monkeypatch, lease)
    assert asyncio.run(mgr.reattach_session(7, "h")) is False and calls["create"] == []
    assert lease.d == {"hubd:adopt:7_h": "backend-2:1"}  # someone else's lease is never deleted


def test_failures_return_false(monkeypatch):
    mgr, calls = _wire(monkeypatch, Lease(), create_ok=False)
    assert asyncio.run(mgr.reattach_session(7, "h")) is False and "7_h" not in mgr.sessions
    mgr, calls = _wire(monkeypatch, Lease(), cfg=None)        # the hub configuration was deleted meanwhile
    assert asyncio.run(mgr.reattach_session(7, "h")) is False and calls["create"] == []
    monkeypatch.setattr(MM._hubd_client, "enabled", lambda: False)
    assert asyncio.run(mgr.reattach_session(7, "h")) is False  # without hubd there is nothing to take over
