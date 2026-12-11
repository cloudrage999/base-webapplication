"""Load test of ONE backend slot over real HTTP + WebSocket: thousands of signed-in users doing what the browser does.

    python tools/loadtest/http_load.py --users 1000 --accounts 200 --seconds 60 [--think 2.5] [--base http://127.0.0.1:8000]

Each virtual user holds the live WebSocket (/ws/{id}, opened with a one-time ticket, like the browser) and, between
exponentially distributed pauses (mean --think seconds), makes the requests the UI makes: the 5-second polls of the
dashboard / recorder, unread counters, and page loads (scenarios, team, database compare). The mix was taken from the
requests a real browser makes on the busiest tabs. Accounts (lt_0001...) are created directly in PostgreSQL with one bcrypt
hash (DATABASE_URL), signed in once, and their tokens shared by the virtual users (several sessions per account are allowed).
Reports throughput, latency percentiles per endpoint, errors, WebSocket health and the backend's CPU / memory, and writes
a JSON result next to --out. Run it against a test stack only.
"""
import argparse
import asyncio
import json
import os
import random
import statistics
import time

import httpx
import websockets

MIX = [  # (weight, method, path)   -- weights ~ requests per minute of a user on the busiest tabs
    (25, "GET", "/api/scenarios/capture/status"),
    (25, "GET", "/api/hubmetrics/live"),
    (8, "GET", "/api/workspace/notifications/unread-count"),
    (8, "GET", "/api/workspace/chat/unread"),
    (5, "GET", "/api/dashboard/status"),
    (4, "GET", "/api/sessions/list"),
    (4, "GET", "/api/scenarios"),
    (3, "GET", "/api/workspace/overview"),
    (3, "GET", "/api/dbcompare/overview"),
    (3, "GET", "/api/workspace/tasks"),
    (3, "GET", "/api/health/pipeline"),
]
W = [m[0] for m in MIX]


def pct(xs, p):
    if not xs:
        return None
    xs = sorted(xs)
    return round(xs[min(len(xs) - 1, int(p / 100 * len(xs)))] * 1000, 1)


def backend_pid():
    for d in os.listdir("/proc"):
        if d.isdigit():
            try:
                cmd = open(f"/proc/{d}/cmdline", "rb").read().replace(b"\0", b" ")
            except OSError:
                continue
            if b"uvicorn" in cmd and b"main:app" in cmd:
                return int(d)
    return None


def cpu_ticks(pid):
    f = open(f"/proc/{pid}/stat").read().rsplit(")", 1)[1].split()
    return int(f[11]) + int(f[12])


def rss_mb(pid):
    for line in open(f"/proc/{pid}/status"):
        if line.startswith("VmRSS"):
            return int(line.split()[1]) / 1024
    return 0


async def ensure_accounts(n, password):
    import asyncpg
    from passlib.context import CryptContext
    url = os.environ.get("DATABASE_URL", "postgresql://trading:trading@127.0.0.1:5432/trading_db").replace("+asyncpg", "")
    c = await asyncpg.connect(url)
    have = await c.fetchval("SELECT COUNT(*) FROM users WHERE username LIKE 'lt\\_%'")
    if have < n:
        h = CryptContext(schemes=["bcrypt"]).hash(password)
        await c.executemany("INSERT INTO users (username, password_hash, role, is_active, must_change_password) VALUES ($1, $2, 'user', TRUE, FALSE) "
                            "ON CONFLICT (username) DO NOTHING", [(f"lt_{i:04d}", h) for i in range(1, n + 1)])
    await c.close()


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--users", type=int, default=1000)
    ap.add_argument("--accounts", type=int, default=200)
    ap.add_argument("--seconds", type=float, default=60)
    ap.add_argument("--think", type=float, default=2.5)
    ap.add_argument("--ramp", type=float, default=20, help="seconds over which the users arrive")
    ap.add_argument("--base", default="http://127.0.0.1:8000")
    ap.add_argument("--no-ws", action="store_true")
    ap.add_argument("--out", default="/tmp/http_load_result.json")
    a = ap.parse_args()
    PW = "Load#Test2026xx"
    await ensure_accounts(a.accounts, PW)
    limits = httpx.Limits(max_connections=800, max_keepalive_connections=800)
    cli = httpx.AsyncClient(base_url=a.base, limits=limits, timeout=30)
    t0 = time.time()
    sem = asyncio.Semaphore(6)
    toks = []

    async def login(i):
        async with sem:
            r = await cli.post("/api/auth/login", json={"username": f"lt_{i:04d}", "password": PW})
            if r.status_code == 200:
                d = r.json()
                toks.append((d["access_token"], d.get("user", {}).get("id") or d.get("user_id")))
    await asyncio.gather(*(login(i) for i in range(1, a.accounts + 1)))
    print(f"signed in {len(toks)}/{a.accounts} accounts in {time.time() - t0:.1f} s", flush=True)
    if not toks:
        raise SystemExit("no account could sign in")
    lat = {p: [] for _, _, p in MIX}
    errs, status = {}, {}
    ws = {"open": 0, "failed": 0, "msgs": 0, "closed": 0}
    stop = time.time() + a.ramp + a.seconds
    measure_from = time.time() + a.ramp

    async def vu(k):
        await asyncio.sleep(random.random() * a.ramp)
        tok, uid = toks[k % len(toks)]
        h = {"Authorization": f"Bearer {tok}"}
        wtask = None
        if not a.no_ws and uid:
            async def hold():
                try:
                    t = (await cli.post("/api/auth/ws-ticket", headers=h)).json()["ticket"]
                    async with websockets.connect(a.base.replace("http", "ws") + f"/ws/{uid}?ticket={t}", max_size=None, open_timeout=20) as w:
                        ws["open"] += 1
                        try:
                            async for _ in w:
                                ws["msgs"] += 1
                        finally:
                            ws["open"] -= 1
                            ws["closed"] += 1
                except Exception:
                    ws["failed"] += 1
            wtask = asyncio.create_task(hold())
        while time.time() < stop:
            await asyncio.sleep(random.expovariate(1 / a.think))
            _, m, p = random.choices(MIX, W)[0]
            s = time.perf_counter()
            try:
                r = await cli.request(m, p, headers=h)
                d = time.perf_counter() - s
                if time.time() >= measure_from:
                    lat[p].append(d)
                    status[r.status_code] = status.get(r.status_code, 0) + 1
                    if r.status_code >= 400:
                        errs[f"{r.status_code} {p}"] = errs.get(f"{r.status_code} {p}", 0) + 1
            except Exception as e:
                if time.time() >= measure_from:
                    errs[f"{type(e).__name__} {p}"] = errs.get(f"{type(e).__name__} {p}", 0) + 1
        if wtask:
            wtask.cancel()

    pid = backend_pid()
    samples = []

    async def sampler():
        await asyncio.sleep(a.ramp)
        last, lt = cpu_ticks(pid), time.time()
        while time.time() < stop:
            await asyncio.sleep(2)
            c, t = cpu_ticks(pid), time.time()
            hs = time.perf_counter()
            try:
                await cli.get("/health")
            except Exception:
                pass
            samples.append({"cpu": (c - last) / os.sysconf("SC_CLK_TCK") / (t - lt) * 100, "rss": rss_mb(pid), "health_ms": (time.perf_counter() - hs) * 1000,
                            "ws_open": ws["open"]})
            last, lt = c, t
    tasks = [asyncio.create_task(vu(k)) for k in range(a.users)]
    smp = asyncio.create_task(sampler()) if pid else None
    await asyncio.gather(*tasks)
    if smp:
        await smp
    await cli.aclose()
    allv = [x for v in lat.values() for x in v]
    n_err = sum(errs.values())
    res = {
        "users": a.users, "accounts": len(toks), "seconds": a.seconds, "think_s": a.think, "requests": len(allv) + n_err,
        "rps": round((len(allv) + n_err) / a.seconds, 1), "error_rate_pct": round(100 * n_err / max(1, len(allv) + n_err), 3),
        "p50_ms": pct(allv, 50), "p95_ms": pct(allv, 95), "p99_ms": pct(allv, 99), "max_ms": pct(allv, 100),
        "status": status, "errors": errs,
        "ws": {"peak_open": max([s["ws_open"] for s in samples] or [ws["open"]]), "failed": ws["failed"], "messages": ws["msgs"]},
        "backend": {"cpu_avg_pct": round(statistics.mean([s["cpu"] for s in samples]), 1) if samples else None,
                    "cpu_max_pct": round(max([s["cpu"] for s in samples]), 1) if samples else None,
                    "rss_max_mb": round(max([s["rss"] for s in samples]), 1) if samples else None,
                    "health_p95_ms": pct([s["health_ms"] / 1000 for s in samples], 95)},
        "per_endpoint": {p: {"n": len(v), "p50_ms": pct(v, 50), "p95_ms": pct(v, 95), "p99_ms": pct(v, 99)} for p, v in lat.items()},
    }
    json.dump(res, open(a.out, "w"), indent=1)
    print(json.dumps({k: v for k, v in res.items() if k != "per_endpoint"}, indent=1))
    for p, v in sorted(res["per_endpoint"].items(), key=lambda kv: -(kv[1]["p95_ms"] or 0)):
        print(f"  {v['n']:>7}  p50 {v['p50_ms']!s:>7} ms  p95 {v['p95_ms']!s:>7} ms  p99 {v['p99_ms']!s:>7} ms  {p}")


if __name__ == "__main__":
    try:
        import uvloop
        uvloop.install()
    except ImportError:
        pass
    asyncio.run(main())
