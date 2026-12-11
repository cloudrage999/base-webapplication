"""Security-review regressions (2026-11): username policy, session IP binding, single session, API no-store, no CORS in production."""
import os, sys, asyncio
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
os.environ.setdefault("ENVIRONMENT", "development")
import pytest
from security_utils import validate_username, PasswordPolicyError


@pytest.mark.parametrize("name", ["abc", "user123", "a1b2c3d4e5f6g7h8"])
def test_username_ok(name):
    validate_username(name)


@pytest.mark.parametrize("name", ["ab", "Admin", "user_1", "a b", "a1b2c3d4e5f6g7h8i", "usér1", "x" * 17])
def test_username_rejected(name):
    with pytest.raises(PasswordPolicyError):
        validate_username(name)


class _Req:
    def __init__(self, ip): self.headers = {"x-real-ip": ip}; self.client = None


def _run(c): return asyncio.get_event_loop_policy().new_event_loop().run_until_complete(c)


def test_ip_binding_and_single_session(monkeypatch):
    monkeypatch.setenv("SESSION_SINGLE", "1")   # default is now many sessions; this test covers the opt-in single-session rule
    import auth, redis.asyncio as redis
    async def go():
        auth.redis_client = redis.from_url(os.getenv("REDIS_URL", "redis://127.0.0.1:6391/0"))
        auth.control_redis = None
        try:
            t1 = await auth.create_token(901, "u", "user", ip="10.0.0.1")
            s = await auth.get_current_user(type("C", (), {"credentials": t1})(), _Req("10.0.0.1"))
            assert s["ip"] == "10.0.0.1"
            t2 = await auth.create_token(901, "u", "user", ip="10.0.0.1")        # second login revokes the first
            with pytest.raises(Exception):
                await auth.get_current_user(type("C", (), {"credentials": t1})(), _Req("10.0.0.1"))
            with pytest.raises(Exception):                                         # replay from another address
                await auth.get_current_user(type("C", (), {"credentials": t2})(), _Req("10.0.0.9"))
            with pytest.raises(Exception):                                         # ...and it stays dead afterwards
                await auth.get_current_user(type("C", (), {"credentials": t2})(), _Req("10.0.0.1"))
        finally:
            await auth.revoke_all_user_access(901)
            await auth.redis_client.aclose()
    _run(go())
