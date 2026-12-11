"""AKHQ per-user access: cookie -> identity headers -> claims."""
import os, sys, json
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://x:y@127.0.0.1:1/z")
os.environ.setdefault("JWT_SECRET", "x")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
import pytest
fakeredis = pytest.importorskip("fakeredis")
from fastapi import FastAPI
from fastapi.testclient import TestClient
import auth, kafka_access


@pytest.fixture
def env(monkeypatch):
    rc = fakeredis.FakeAsyncRedis(decode_responses=True)
    monkeypatch.setattr(auth, "redis_client", rc)
    monkeypatch.setenv("AKHQ_CLAIMS_TOKEN", "tok")
    app = FastAPI()
    app.include_router(kafka_access.router)
    @app.get("/seed/{tok}")
    async def seed(tok: str):
        await rc.set(f"session:{tok}", "{}", ex=100); return {}
    @app.get("/unseed/{tok}")
    async def unseed(tok: str):
        await rc.delete(f"session:{tok}"); return {}
    async def fake_user():
        return {"user_id": 7, "username": "ali ce", "role": "user"}
    app.dependency_overrides[kafka_access.get_current_user] = fake_user
    return app, rc


def _ck(r):
    return r.headers["set-cookie"].split("ms_akhq=",1)[1].split(";",1)[0]


def _open(c, app_token="T1"):
    return c.post("/api/kafka/session", headers={"Authorization": f"Bearer {app_token}"})


def test_user_flow(env):
    app, rc = env
    c = TestClient(app, base_url="https://t"); c.get("/seed/T1")
    r = _open(c); assert r.status_code == 200
    assert "HttpOnly" in r.headers["set-cookie"] and "Path=/akhq/" in r.headers["set-cookie"]
    a = c.get("/internal/akhq-auth", headers={"Cookie": "ms_akhq=" + _ck(r)})
    assert a.status_code == 204
    user = a.headers["x-akhq-user"]; assert user == "ali_ce.u7" and a.headers["x-akhq-group"] == "ms-user-7"
    cl = c.post("/internal/akhq-claims", headers={"Authorization": "Bearer tok"}, json={"username": user})
    g = cl.json()["groups"]["ms-user-7"][0]
    assert g["patterns"] == ["^user_7_hub_.*$"] and g["role"] == "ms-topic-reader"
    import re
    assert re.match(g["patterns"][0], "user_7_hub_h1_0172") and not re.match(g["patterns"][0], "user_70_hub_h_x")


def test_logout_revokes(env):
    app, rc = env
    c = TestClient(app, base_url="https://t"); c.get("/seed/T1")
    r = _open(c)
    c.get("/unseed/T1")
    assert c.get("/internal/akhq-auth", headers={"Cookie": "ms_akhq=" + _ck(r)}).status_code == 401


def test_no_cookie_and_bad_token(env):
    app, rc = env
    c = TestClient(app)
    assert c.get("/internal/akhq-auth").status_code == 401
    assert c.get("/internal/akhq-auth", headers={"Cookie": "ms_akhq=nope"}).status_code == 401
    assert c.post("/internal/akhq-claims", json={"username": "x.u1"}).status_code == 401
    assert c.post("/internal/akhq-claims", headers={"Authorization": "Bearer x"}, json={}).status_code == 401


def test_unknown_or_forged_principal_gets_nothing(env):
    app, rc = env
    c = TestClient(app)
    h = {"Authorization": "Bearer tok"}
    assert c.post("/internal/akhq-claims", headers=h, json={"username": "evil.u1"}).json() == {"groups": {}}


def test_admin_sees_all(env):
    assert kafka_access.build_claims(1, "admin")["groups"]["ms-admin"] == [{"role": "reader", "patterns": [".*"], "clusters": [".*"]}]


def test_claims_only_use_roles_akhq_0_25_knows():
    """Regression: 'logged in but has no role' came from claims naming roles AKHQ does not have
    ("topic-reader", "admin"). Roles must be built-in AKHQ roles or defined in docker/akhq/application.yml."""
    import pathlib, yaml
    cfg = yaml.safe_load((pathlib.Path(__file__).resolve().parents[2] / "docker" / "akhq" / "application.yml").read_text())
    defined = set(cfg["akhq"]["security"].get("roles", {}))
    builtin = {"reader", "topic-admin", "topic-data-admin", "consumer-group-admin", "connect-cluster-reader",
               "connector-admin", "schema-admin", "node-admin", "acl-reader", "ksqldb-admin"}
    for claims in (kafka_access.build_claims(5, "user"), kafka_access.build_claims(1, "admin")):
        for entries in claims["groups"].values():
            for e in entries:
                assert e["role"] in defined | builtin, e["role"]
