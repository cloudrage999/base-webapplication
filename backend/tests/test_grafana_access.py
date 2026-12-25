"""Grafana is admin-only: cookie minted for admins, re-checked live on every request."""
import os, sys, json
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://x:y@127.0.0.1:1/z")
os.environ.setdefault("JWT_SECRET", "x")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
import pytest
fakeredis = pytest.importorskip("fakeredis")
from fastapi import FastAPI
from fastapi.testclient import TestClient
import auth, grafana_access


@pytest.fixture
def env(monkeypatch):
    rc = fakeredis.FakeAsyncRedis(decode_responses=True)
    monkeypatch.setattr(auth, "redis_client", rc)
    app = FastAPI()
    app.include_router(grafana_access.router)
    who = {"u": {"user_id": 1, "username": "Boss One", "role": "admin"}}

    @app.get("/seed/{tok}/{role}")
    async def seed(tok: str, role: str):
        await rc.set(f"session:{tok}", json.dumps({"user_id": 1, "role": role}), ex=100); return {}

    async def fake_user():
        return who["u"]
    app.dependency_overrides[grafana_access.get_current_user] = fake_user
    return app, rc, who


def _cookie(r):
    return r.headers["set-cookie"].split("appbase_grafana=", 1)[1].split(";", 1)[0]


def test_admin_flow_and_revocation(env):
    app, rc, who = env
    c = TestClient(app, base_url="https://t"); c.get("/seed/T1/admin")
    r = c.post("/api/monitoring/grafana-session", headers={"Authorization": "Bearer T1"})
    assert r.status_code == 200 and "Path=/grafana/" in r.headers["set-cookie"] and "HttpOnly" in r.headers["set-cookie"]
    ck = {"Cookie": "appbase_grafana=" + _cookie(r)}
    a = c.get("/internal/grafana-auth", headers=ck)
    assert a.status_code == 204 and a.headers["x-grafana-user"] == "Boss_One"
    # demoted in the meantime -> locked out at once and the cookie is gone
    c.get("/seed/T1/user")
    assert c.get("/internal/grafana-auth", headers=ck).status_code == 401
    c.get("/seed/T1/admin")
    assert c.get("/internal/grafana-auth", headers=ck).status_code == 401


def test_logout_revokes(env):
    app, rc, who = env
    c = TestClient(app, base_url="https://t"); c.get("/seed/T2/admin")
    ck = {"Cookie": "appbase_grafana=" + _cookie(c.post("/api/monitoring/grafana-session", headers={"Authorization": "Bearer T2"}))}
    assert c.get("/internal/grafana-auth", headers=ck).status_code == 204
    import asyncio; asyncio.get_event_loop_policy().new_event_loop().run_until_complete(rc.delete("session:T2"))
    assert c.get("/internal/grafana-auth", headers=ck).status_code == 401


def test_non_admin_cannot_mint_and_junk_cookie_denied(env):
    app, rc, who = env
    who["u"] = {"user_id": 5, "username": "bob", "role": "user"}
    c = TestClient(app, base_url="https://t")
    assert c.post("/api/monitoring/grafana-session", headers={"Authorization": "Bearer X"}).status_code == 403
    assert c.get("/internal/grafana-auth").status_code == 401
    assert c.get("/internal/grafana-auth", headers={"Cookie": "appbase_grafana=" + "a" * 500}).status_code == 401
    assert c.get("/internal/grafana-auth", headers={"Cookie": "appbase_grafana=nope"}).status_code == 401
