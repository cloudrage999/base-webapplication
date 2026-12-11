import os, sys
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://x:y@127.0.0.1:1/z")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
import monitoring_api as m
from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest


@pytest.fixture(autouse=True)
def _fresh_cache():
    m._cache.clear(); m._inflight.clear()
    yield
    m._cache.clear(); m._inflight.clear()


def _app(role, monkeypatch):
    seen = []
    async def fake_q(client, expr):
        seen.append(expr); return [{"labels": {}, "value": 1.0}]
    monkeypatch.setattr(m, "_q", fake_q)
    app = FastAPI(); app.include_router(m.router)
    app.dependency_overrides[m.get_current_user] = lambda: {"user_id": 7, "role": role}
    return TestClient(app), seen


def test_non_admin_is_refused(monkeypatch):
    c, seen = _app("user", monkeypatch)
    assert c.get("/api/monitoring/snapshot").status_code == 403
    assert seen == []


def test_admin_gets_infra(monkeypatch):
    c, seen = _app("admin", monkeypatch)
    j = c.get("/api/monitoring/snapshot").json()
    assert j["scope"] == "admin" and "containers_health" in j["data"] and j["grafana"] == "/grafana/"


def test_prometheus_down_is_reported_not_raised(monkeypatch):
    async def bad(client, expr): return None
    monkeypatch.setattr(m, "_q", bad)
    app = FastAPI(); app.include_router(m.router)
    app.dependency_overrides[m.get_current_user] = lambda: {"user_id": 1, "role": "admin"}
    assert TestClient(app).get("/api/monitoring/snapshot").json()["available"] is False


def test_admins_share_one_snapshot_and_down_is_not_retried_every_poll(monkeypatch):
    calls = []
    async def counting(client, expr):
        calls.append(expr); return [{"labels": {}, "value": 1.0}]
    monkeypatch.setattr(m, "_q", counting)
    app = FastAPI(); app.include_router(m.router)
    app.dependency_overrides[m.get_current_user] = lambda: {"user_id": 1, "role": "admin"}
    c = TestClient(app)
    for _ in range(5):
        assert c.get("/api/monitoring/snapshot").json()["available"] is True
    assert len(calls) == len(m.ADMIN_QUERIES)           # five polls (any admins) inside FRESH_S: one round of queries

    m._cache.clear(); calls.clear()
    async def down(client, expr):
        calls.append(expr); return None
    monkeypatch.setattr(m, "_q", down)
    for _ in range(3):
        assert c.get("/api/monitoring/snapshot").json()["available"] is False
    assert len(calls) == len(m.ADMIN_QUERIES)           # Prometheus down: asked once, not on every poll


def test_cache_expires(monkeypatch):
    calls = []
    async def counting(client, expr):
        calls.append(expr); return [{"labels": {}, "value": 1.0}]
    monkeypatch.setattr(m, "_q", counting)
    monkeypatch.setattr(m, "FRESH_S", 0.0)
    app = FastAPI(); app.include_router(m.router)
    app.dependency_overrides[m.get_current_user] = lambda: {"user_id": 1, "role": "admin"}
    c = TestClient(app)
    c.get("/api/monitoring/snapshot"); c.get("/api/monitoring/snapshot")
    assert len(calls) == 2 * len(m.ADMIN_QUERIES)
