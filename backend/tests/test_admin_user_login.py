"""A user created in the admin panel must be able to log in with the password the admin typed (real Postgres + Redis)."""
import asyncio, os, sys, types
import pytest

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
from pg_helper import TempPg

_pg = TempPg()
pytestmark = pytest.mark.skipif(not _pg.url, reason="no PostgreSQL available")
os.environ["DATABASE_URL"] = _pg.url or "postgresql+asyncpg://x:y@127.0.0.1:1/z"
os.environ.setdefault("JWT_SECRET", "x")
os.environ.setdefault("ENVIRONMENT", "development")


def teardown_module(_):
    _pg.stop()


def test_admin_created_user_can_log_in(monkeypatch):
    import httpx
    import redis.asyncio as aioredis
    from fastapi import FastAPI
    from prometheus_client import Counter
    import auth
    from deps import require_admin
    stub = types.ModuleType("main")
    stub.LOGIN_RESULTS = Counter("t_login_total", "x", ["outcome"])
    stub._DUMMY_PASSWORD_HASH = "$2b$12$1Cc3Red6h4pyjtBK4wXaEuFC9baXSlWWosDh3zUylt9vhXogSxrN6"
    monkeypatch.setitem(sys.modules, "main", stub)
    from routers import admin, auth as auth_router
    from database import engine
    from models import Base

    async def go():
        # connections pooled by earlier tests belong to their (closed) event loops: start from an empty pool, without closing them
        await engine.dispose(close=False)
        async with engine.begin() as c:
            await c.run_sync(Base.metadata.create_all)
        r = aioredis.from_url(os.environ.get("TEST_REDIS_URL", "redis://127.0.0.1:6390/2"), decode_responses=True)
        await r.flushdb()
        monkeypatch.setattr(auth, "control_redis", r)
        app = FastAPI()
        app.include_router(admin.router); app.include_router(auth_router.router)
        app.dependency_overrides[require_admin] = lambda: {"user_id": 1, "username": "admin", "role": "admin"}
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
            for name, pw in (("alice", "Tulip&Granite47"), ("bob42", "Another#Pass99xx"), ("carol", "Zebra-Quartz-81!")):
                cr = await c.post("/api/admin/users", json={"username": name, "password": pw, "role": "user"})
                assert cr.status_code == 201, cr.text
                lr = await c.post("/api/auth/login", json={"username": name, "password": pw})
                assert lr.status_code == 200, (name, lr.status_code, lr.text)
                assert lr.json()["must_change_password"] is True
            # a trailing space or a capitalised first letter (phone keyboards) still logs the right account in; a wrong password does not
            for typed in ("alice ", " alice", "Alice"):
                assert (await c.post("/api/auth/login", json={"username": typed, "password": "Tulip&Granite47"})).status_code == 200, typed
            assert (await c.post("/api/auth/login", json={"username": "alice", "password": "wrong-password-1"})).status_code == 401
            # the read-only diagnostic used on servers (manage.sh login-check)
            sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
            import login_check
            assert await login_check.main("alice", False) == 0
            assert await login_check.main("Alice", False) == 1       # case differs: reported as a near match, rc 1
        await r.aclose()
        await engine.dispose()
    asyncio.run(go())
