import os, sys, asyncio, time
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import oracle_refdata as o


class FakeOra:
    POOL_GETMODE_WAIT = 0
    POOL_GETMODE_TIMEDWAIT = 3
    calls = 0
    @classmethod
    def create_pool(cls, **kw):
        cls.calls += 1
        raise RuntimeError("ORA-01017: invalid username/password")


def test_failed_login_is_not_retried_within_cooldown(monkeypatch):
    monkeypatch.setattr(o, "oracledb", FakeOra)
    o._login_failures.clear(); o._oracle_pools.clear()
    creds = o.UserOracleCredentials("127.0.0.1", 1521, "svc", None, "u", "bad")
    async def go():
        for _ in range(5):
            try: await o._get_pool(creds)
            except RuntimeError: pass
        assert FakeOra.calls == 1                       # four polls did NOT hit Oracle again
        o.forget_login_failure(creds)
        try: await o._get_pool(creds)
        except RuntimeError: pass
        assert FakeOra.calls == 2                       # explicit retry goes through
    asyncio.run(go())
