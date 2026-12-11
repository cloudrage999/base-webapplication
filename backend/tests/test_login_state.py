"""GET /api/auth/login-state: the login page learns after a reload that a captcha is required / the address is locked."""
import asyncio, os, sys
import pytest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
os.environ.setdefault("JWT_SECRET", "x"); os.environ.setdefault("ENVIRONMENT", "development")
import redis.asyncio as aioredis
import security_utils as su


def test_state_follows_failures_and_resets():
    async def go():
        from fakeredis import aioredis as _fa
        r = _fa.FakeRedis(decode_responses=True)
        ip = "203.0.113.77"
        await r.delete(*[k async for k in r.scan_iter("login_*@ip|%s*" % ip)] or ["x"])
        g = await su.check_login_gate(r, "", ip)
        assert not g.captcha_required and not g.locked
        await su.note_login_failure(r, "someone", ip)
        g = await su.check_login_gate(r, "", ip)          # no username known on a fresh page load
        assert g.captcha_required and not g.locked
        for _ in range(su.LOGIN_IP_MAX_ATTEMPTS): await su.note_login_failure(r, "x%d" % _, ip)
        g = await su.check_login_gate(r, "", ip)
        assert g.locked and g.lock_ttl > 0
        await su.note_login_success(r, "someone", ip, captcha_passed=True)
        for k in [k async for k in r.scan_iter("login_*%s*" % ip)]: await r.delete(k)
        await r.aclose()
    asyncio.run(go())
