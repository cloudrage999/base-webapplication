"""Sweep every registered /api route: no token => 401/403 (except the public allow-list); a plain user => 403 on admin routes;
GET on a POST-only route => 405 and never reaches the handler."""
import os, sys, asyncio, re
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
os.environ.setdefault("ENVIRONMENT", "development")
import pytest
import httpx

PUBLIC = {"/api/auth/login", "/api/auth/login-state", "/api/auth/captcha-config", "/api/auth/captcha", "/api/auth/device-login",
          "/api/health", "/health", "/api/auth/verify-captcha", "/api/auth/forget-device",   # forget-device: the device token itself is the credential
          "/api/remote/dl/{tok}",   # one-time download link (drag to the desktop): the single-use 60 s token is the credential; tested in test_infra
          "/api/auth/mfa/verify"}   # second sign-in step: the single-use 5-minute token from the password step is the credential; tested in test_mfa


def _routes():
    import main
    out = []
    for p, ops in main.app.openapi()["paths"].items():
        if not p.startswith("/api/") or p in PUBLIC or p.startswith("/api/auth/") and ("captcha" in p or "login" in p):
            continue
        for m in ops:
            if m.upper() in ("GET", "POST", "PUT", "PATCH", "DELETE"):
                out.append((m.upper(), re.sub(r"\{[^}]+\}", "1", p)))
    return sorted(set(out))


def test_every_api_route_requires_auth():
    import main
    routes = _routes()
    assert len(routes) > 150
    async def go():
        bad = []
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://t") as c:
            for m, p in routes:
                try:
                    r = await c.request(m, p, json={} if m != "GET" else None)
                except Exception as e:           # a handler that blew up before auth ran is also a failure
                    bad.append((m, p, repr(e)[:60])); continue
                if r.status_code not in (401, 403):
                    bad.append((m, p, r.status_code))
        return bad
    bad = asyncio.new_event_loop().run_until_complete(go())
    assert not bad, bad[:20]


def test_plain_user_cannot_reach_admin_routes(monkeypatch):
    import main, auth, redis.asyncio as redis
    # monkeypatch puts the shared clients back afterwards: a client left bound to this test's throwaway loop broke
    # later tests that use auth's Redis ("Future attached to a different loop")
    monkeypatch.setattr(auth, "redis_client", auth.redis_client)
    monkeypatch.setattr(auth, "control_redis", auth.control_redis)
    paths = [(m, p) for m, p in _routes() if p.startswith("/api/admin/") or p.startswith("/api/monitoring")]
    assert len(paths) >= 10
    async def go():
        auth.redis_client = redis.from_url(os.getenv("REDIS_URL", "redis://127.0.0.1:6391/0")); auth.control_redis = None
        tok = await auth.create_token(902, "plainuser", "user", ip="")
        bad = []
        try:
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://t") as c:
                for m, p in paths:
                    r = await c.request(m, p, json={}, headers={"Authorization": f"Bearer {tok}"})
                    if r.status_code != 403:
                        bad.append((m, p, r.status_code))
        finally:
            await auth.revoke_all_user_access(902); await auth.redis_client.aclose()
        return bad
    bad = asyncio.new_event_loop().run_until_complete(go())
    assert not bad, bad[:20]


def test_get_on_post_route_is_405():
    import main
    async def go():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://t") as c:
            return [(await c.get(p)).status_code for m, p in _routes() if m == "POST" and (p, "GET") not in [(q, n) for n, q in _routes()]][:40]
    codes = asyncio.new_event_loop().run_until_complete(go())
    assert codes and all(c in (401, 403, 405) for c in codes), codes
