"""Optional orphaned-hub-session reaper: off by default, never touches sessions with a browser or running work."""
import os, sys, asyncio, time
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://x:x@127.0.0.1/x")
os.environ.setdefault("JWT_SECRET", "x" * 40)
from cryptography.fernet import Fernet
os.environ.setdefault("ENCRYPTION_KEY", Fernet.generate_key().decode())
os.environ.setdefault("ENVIRONMENT", "development")
os.makedirs("static", exist_ok=True)
import main as M


def one_pass(monkeypatch, minutes, sessions, ws_users=(), gone=None, busy_bulk=None):
    ended, disc = [], []
    async def fake_cfg(key): return str(minutes)
    async def fake_disc(uid, hub): disc.append((uid, hub))
    async def fake_end(uid, hub, reason=""): ended.append((uid, hub, reason))
    monkeypatch.setattr(M.app_config_module, "get_config", fake_cfg)
    monkeypatch.setattr(M.mmtp_manager, "sessions", {k: object() for k in sessions})
    monkeypatch.setattr(M.mmtp_manager, "disconnect_session", fake_disc)
    import types
    monkeypatch.setattr(M, "session_manager", types.SimpleNamespace(end_session=fake_end))
    monkeypatch.setattr(M.websocket_manager, "connections", {str(u): [object()] for u in ws_users})
    monkeypatch.setattr(M.websocket_manager, "gone_at", dict(gone or {}))
    import bulk_send_service as _bss
    monkeypatch.setattr(_bss, "get_active_job_id", lambda u, h: busy_bulk)
    monkeypatch.setattr(M.audit_log, "write_audit_background", lambda *a, **k: None)
    calls = {"n": 0}
    real_sleep = asyncio.sleep
    async def fake_sleep(_):
        calls["n"] += 1
        if calls["n"] > 1:
            raise asyncio.CancelledError
        await real_sleep(0)
    monkeypatch.setattr(M.asyncio, "sleep", fake_sleep)
    try:
        asyncio.run(M._orphan_session_reaper())
    except asyncio.CancelledError:
        pass
    return disc, ended


OLD = time.monotonic() - 3600


def test_off_by_default(monkeypatch):
    disc, _ = one_pass(monkeypatch, 0, ["7_h"], gone={7: OLD})
    assert disc == []


def test_orphan_is_disconnected(monkeypatch):
    disc, ended = one_pass(monkeypatch, 10, ["7_hubA"], gone={7: OLD})
    assert disc == [(7, "hubA")] and ended[0][2] == "orphaned_no_browser"


def test_recent_gone_browser_and_open_browser_are_kept(monkeypatch):
    assert one_pass(monkeypatch, 10, ["7_h"], gone={7: time.monotonic() - 30})[0] == []
    assert one_pass(monkeypatch, 10, ["7_h"], ws_users=[7], gone={7: OLD})[0] == []


def test_running_bulk_send_protects(monkeypatch):
    assert one_pass(monkeypatch, 10, ["7_h"], gone={7: OLD}, busy_bulk="job1")[0] == []
