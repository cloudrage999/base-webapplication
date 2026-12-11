"""routecache must choose exactly the route FastAPI chooses (order, literal vs pattern, nested routers, mounts, 404/405),
and edge.ApiEdge must add no-store headers and write the change audit once."""
import asyncio, os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
import httpx
from fastapi import APIRouter, FastAPI
from starlette.responses import PlainTextResponse
from starlette.routing import Mount


def make_app():
    app = FastAPI()
    r = APIRouter(prefix="/api/runs")

    @r.get("/preflight")
    async def preflight(): return "preflight"

    @r.get("/{rid}")
    async def run(rid: str): return f"run {rid}"

    @r.post("/{rid}")
    async def run_post(rid: str): return f"post {rid}"
    inner = APIRouter(prefix="/deep")

    @inner.get("/{a}/x/{b}")
    async def deep(a: str, b: str): return f"deep {a} {b}"
    r.include_router(inner)
    app.include_router(r)

    @app.get("/api/items/special")
    async def special(): return "special"

    @app.get("/api/items/{i}")
    async def item(i: int): return f"item {i}"
    app.router.routes.append(Mount("/static", app=PlainTextResponse("static")))
    return app


PATHS = [("GET", "/api/runs/preflight"), ("GET", "/api/runs/7"), ("POST", "/api/runs/7"), ("DELETE", "/api/runs/7"),
         ("GET", "/api/runs/deep/1/x/2"), ("GET", "/api/items/special"), ("GET", "/api/items/5"), ("GET", "/api/items/abc"),
         ("GET", "/static/a.js"), ("GET", "/nope"), ("GET", "/api/runs/preflight")]


async def run_all(app):
    out = []
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        for _ in range(3):                                  # repeated: the second and third pass are cache hits
            for m, p in PATHS:
                r = await c.request(m, p)
                out.append((m, p, r.status_code, r.text))
    return out


def test_cached_routing_matches_fastapi_exactly():
    import routecache
    plain = asyncio.run(run_all(make_app()))
    app = make_app()
    assert routecache.install(app)
    cached = asyncio.run(run_all(app))
    assert cached == plain
    assert ("GET", "/api/runs/preflight", 200, '"preflight"') in cached       # the literal route wins over /{rid}
    assert any(x[:3] == ("DELETE", "/api/runs/7", 405) for x in cached)        # method not allowed still answered


def test_route_added_later_is_seen():
    import routecache, time
    app = make_app(); routecache.install(app)
    asyncio.run(run_all(app))

    @app.get("/api/late")
    async def late(): return "late"
    time.sleep(1.1)                                         # the routes version is re-checked once a second
    async def go():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
            return (await c.get("/api/late")).text
    assert asyncio.run(go()) == '"late"'


def test_api_edge_headers_and_change_audit(monkeypatch):
    import audit_log, edge
    written = []
    monkeypatch.setattr(audit_log, "write_audit_background", lambda *a, **k: written.append(a))
    app = FastAPI()

    @app.get("/api/x")
    async def x(): return {"ok": 1}

    @app.post("/api/y")
    async def y(request: __import__("fastapi").Request):
        request.state.audit_user = {"user_id": 3, "username": "u"}
        return {"ok": 1}

    @app.post("/api/z")
    async def z(request: __import__("fastapi").Request):
        request.state.audit_user = {"user_id": 3, "username": "u"}
        audit_log.request_marker.get()["n"] = 1          # the endpoint wrote its own entry
        return {"ok": 1}
    app.add_middleware(edge.ApiEdge)

    async def go():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
            a = await c.get("/api/x"); await c.post("/api/y"); await c.post("/api/z")
            return a
    a = asyncio.run(go())
    assert a.headers["cache-control"] == "no-store" and a.headers["pragma"] == "no-cache"
    assert [w[2] for w in written] == ["api_change"] and "POST /api/y -> 200" in written[0][3]
