"""The /ws endpoint itself: ticket accepted once, token form accepted unless WS_REQUIRE_TICKET=1, wrong user refused."""
import json, os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://x:x@127.0.0.1/x")
os.environ.setdefault("JWT_SECRET", "x" * 40)
from cryptography.fernet import Fernet
os.environ.setdefault("ENCRYPTION_KEY", Fernet.generate_key().decode())
os.environ.setdefault("ENVIRONMENT", "development")
os.makedirs("static", exist_ok=True)
import pytest
import redis as sync_redis
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect
import main as M
import auth
import ws_ticket


class _SyncAsyncRedis:
    """Minimal async facade over a sync client so the endpoint (async) can run under TestClient's own loop."""
    def __init__(self, r): self.r = r
    async def get(self, k): return self.r.get(k)
    async def setex(self, k, t, v): return self.r.set(k, v, ex=t)
    async def set(self, k, v, ex=None, **kw): return self.r.set(k, v, ex=ex, **kw)
    async def execute_command(self, *a): return self.r.execute_command(*a)


def _client(monkeypatch):
    r = sync_redis.Redis(port=6390, db=10, decode_responses=True)
    r.flushdb()
    monkeypatch.setattr(auth, "redis_client", _SyncAsyncRedis(r))
    return TestClient(M.app), r


def _session(r, uid=5, token="1.5.tokenAAAAAAAAAA"):
    r.set(f"session:{token}", json.dumps({"user_id": uid, "username": "u", "role": "user", "must_change_password": False}), ex=60)
    return token


def _refused(c, url):
    with pytest.raises(WebSocketDisconnect):
        with c.websocket_connect(url) as ws:
            ws.receive_text()


def test_ticket_once_then_dead(monkeypatch):
    c, r = _client(monkeypatch)
    tok = _session(r)
    t = "1.5.ticketBBBBBBBBBB"
    r.set("wsticket:" + t, json.dumps({"user_id": 5, "username": "u", "role": "user"}), ex=30)
    with c.websocket_connect(f"/ws/5?ticket={t}") as ws:
        ws.send_text(json.dumps({"type": "ready_for_flush"}))
    _refused(c, f"/ws/5?ticket={t}")                        # replay
    _refused(c, "/ws/5?ticket=1.5.neverissued")


def test_wrong_user_and_token_fallback(monkeypatch):
    c, r = _client(monkeypatch)
    tok = _session(r)
    t = "1.5.ticketCCCCCCCCCC"
    r.set("wsticket:" + t, json.dumps({"user_id": 5}), ex=30)
    _refused(c, f"/ws/6?ticket={t}")                        # ticket of user 5 cannot open user 6's socket
    with c.websocket_connect(f"/ws/5?token={tok}"):          # old frontends keep working ...
        pass
    monkeypatch.setenv("WS_REQUIRE_TICKET", "1")             # ... until the operator switches the token form off
    _refused(c, f"/ws/5?token={tok}")
    _refused(c, "/ws/5")
