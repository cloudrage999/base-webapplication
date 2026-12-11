"""Load test for the Team features on a throw-away PostgreSQL (needs the postgres binaries; no Docker).
   python tools/loadtest/workspace_load.py [users=300] [groups=20] [seconds=20] [think_seconds=4]
Simulates `users` people, each in 2-3 groups, doing a realistic mix (open chat list, read messages, send, unread poll,
library list/upload/download, tasks) against the real routers through ASGI (no network), with the production pool sizes."""
import asyncio, os, random, statistics, sys, time
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "backend", "tests"))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "backend", "app"))
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://x:x@127.0.0.1/x"); os.environ.setdefault("JWT_SECRET", "x" * 40)
import httpx
from fastapi import FastAPI, Request
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from pg_helper import TempPg
from auth import get_current_user
from workspace import api as ws_api, chat, library, defaults
from workspace.store import Store

N = int(sys.argv[1]) if len(sys.argv) > 1 else 300
G = int(sys.argv[2]) if len(sys.argv) > 2 else 20
SECS = float(sys.argv[3]) if len(sys.argv) > 3 else 20
THINK = float(sys.argv[4]) if len(sys.argv) > 4 else 4.0      # mean seconds between actions of one person (a busy chat user: 2-6 s)
lat: dict = {}
errs: dict = {}
pushed = 0


async def fake_push(uid, msg):
    global pushed; pushed += 1


async def main():
    pg = TempPg()
    eng = create_async_engine(pg.url, pool_size=int(os.environ.get("DB_POOL_SIZE", 20)), max_overflow=int(os.environ.get("DB_MAX_OVERFLOW", 30)))
    async with eng.begin() as c:
        await c.execute(text("CREATE TABLE IF NOT EXISTS users (id INTEGER PRIMARY KEY, username VARCHAR(50) UNIQUE NOT NULL, role VARCHAR(20) DEFAULT 'user', is_active BOOLEAN DEFAULT TRUE)"))
        await c.execute(text("INSERT INTO users SELECT g, 'u' || g, CASE WHEN g = 1 THEN 'admin' ELSE 'user' END FROM generate_series(1, :n) g ON CONFLICT DO NOTHING"), dict(n=N))
    st = Store(eng); await st.ensure_schema(); ws_api.init(st); defaults.init(eng); chat.configure(fake_push, lambda: None)
    chat._rate = lambda uid: None          # the per-user limiter is exercised in the unit tests; here we measure capacity
    t0 = time.time()
    await defaults.sync_all()
    print(f"setup: {N} users, default groups in {time.time()-t0:.1f}s")
    # groups of ~N*2.5/G members each
    rnd = random.Random(1)
    async with eng.begin() as c:
        for g in range(G):
            gid = (await c.execute(text("INSERT INTO ws_groups (name, created_by, created_by_name) VALUES (:n, 1, 'u1') RETURNING id"), dict(n=f"load{g}"))).scalar()
            for u in rnd.sample(range(2, N + 1), min(N - 1, max(5, int(N * 2.5 / G)))):
                await c.execute(text("INSERT INTO ws_members (group_id, user_id, username, role) VALUES (:g, :u, :n, :r) ON CONFLICT DO NOTHING"), dict(g=gid, u=u, n=f"u{u}", r=rnd.choice(["Analyst", "Tester", "Maintainer"])))
    app = FastAPI()
    for r in (ws_api.router, library.router, chat.router):
        app.include_router(r)
    def who(request: Request):
        uid = int(request.headers["x-uid"])
        return {"user_id": uid, "username": f"u{uid}", "role": "admin" if uid == 1 else "user"}
    app.dependency_overrides[get_current_user] = who      # ONE app for everybody: building an app per user would burn the CPU we measure

    shared = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t", timeout=120)

    class UserClient:
        def __init__(self, uid): self.h = {"x-uid": str(uid)}
        def get(self, url, **k): return shared.get(url, headers=self.h, **k)
        def post(self, url, **k): return shared.post(url, headers=self.h, **k)

    def client(uid):
        return UserClient(uid)

    clients = {}
    async def timed(name, coro):
        t = time.perf_counter()
        try:
            r = await coro
            if r.status_code >= 500 or r.status_code == 429:
                errs[name] = errs.get(name, 0) + 1
        except Exception as e:
            errs[name] = errs.get(name, 0) + 1
        lat.setdefault(name, []).append((time.perf_counter() - t) * 1000)

    async def user(uid, end):
        c = clients.setdefault(uid, client(uid))
        rr = random.Random(uid)
        await asyncio.sleep(random.uniform(0, 2 * THINK))     # people do not all arrive in the same millisecond
        chans = (await c.get("/api/workspace/chat/channels")).json().get("groups", [])
        if not chans:
            return
        while time.time() < end:
            ch = rr.choice(chans)["id"]; k = rr.random()
            if k < 0.30:
                await timed("chat.send", c.post(f"/api/workspace/chat/g:{ch}/messages", json={"body": "hello " * rr.randint(1, 20)}))
            elif k < 0.50:
                await timed("chat.messages", c.get(f"/api/workspace/chat/g:{ch}/messages?limit=40"))
            elif k < 0.65:
                await timed("chat.unread", c.get("/api/workspace/chat/unread"))
            elif k < 0.72:
                await timed("chat.channels", c.get("/api/workspace/chat/channels"))
            elif k < 0.80:
                await timed("lib.list", c.get(f"/api/workspace/groups/{ch}/items"))
            elif k < 0.86:
                await timed("lib.upload", c.post(f"/api/workspace/groups/{ch}/items/upload?kind=orders_file&title=f{uid}", content=b"X" * 2000 * rr.randint(1, 50) + b"\n"))
            elif k < 0.90:
                await timed("chat.task", c.post(f"/api/workspace/chat/g/{ch}/task", json={"title": "t", "assignee": f"u{uid}"}))
            elif k < 0.95:
                await timed("ws.overview", c.get("/api/workspace/overview"))
            else:
                await timed("ws.tasks", c.get("/api/workspace/tasks?limit=50"))
            await asyncio.sleep(rr.uniform(0.5 * THINK, 1.5 * THINK))      # think time

    end = time.time() + SECS
    t0 = time.time()
    await asyncio.gather(*(user(u, end) for u in range(2, N + 1)))
    el = time.time() - t0
    tot = sum(len(v) for v in lat.values())
    print(f"\n{N} concurrent users, {el:.0f}s: {tot} requests = {tot/el:.0f} req/s, {pushed} chat pushes")
    print(f"{'endpoint':<14}{'n':>7}{'p50 ms':>9}{'p95 ms':>9}{'p99 ms':>9}{'max ms':>9}{'errors':>8}")
    for k, v in sorted(lat.items()):
        v.sort()
        q = lambda p: v[min(len(v) - 1, int(len(v) * p))]
        print(f"{k:<14}{len(v):>7}{q(.5):>9.0f}{q(.95):>9.0f}{q(.99):>9.0f}{v[-1]:>9.0f}{errs.get(k, 0):>8}")
    pg.stop()

asyncio.run(main())
