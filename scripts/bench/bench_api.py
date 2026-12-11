#!/usr/bin/env python3
"""Repeatable HTTP load benchmark (no hub/Oracle needed).  Usage:
  BENCH_URL=http://127.0.0.1:8000 BENCH_USER=admin BENCH_PASS=... python3 scripts/bench/bench_api.py [N] [CONCURRENCY]
Prints req/s and p50/p95/p99 per endpoint; exits 1 if a budget in scripts/bench/budget.json is exceeded."""
import asyncio, json, os, sys, time
import httpx
URL = os.environ.get("BENCH_URL", "http://127.0.0.1:8000"); N = int(sys.argv[1]) if len(sys.argv) > 1 else 1000; C = int(sys.argv[2]) if len(sys.argv) > 2 else 50
ENDPOINTS = [("GET", "/", None), ("GET", "/health", None), ("GET", "/api/messages/structure/0001", None), ("GET", "/api/auth/me", None)]
async def main():
    hdr = {}
    async with httpx.AsyncClient(base_url=URL, timeout=60, limits=httpx.Limits(max_connections=C * 2)) as c:
        r = await c.post("/api/auth/login", json={"username": os.environ.get("BENCH_USER", "admin"), "password": os.environ.get("BENCH_PASS", "")})
        if r.status_code == 200 and r.json().get("access_token"): hdr = {"Authorization": "Bearer " + r.json()["access_token"]}
        out = {}
        for m, p, body in ENDPOINTS:
            sem = asyncio.Semaphore(C); lat = []; codes = {}
            async def one():
                async with sem:
                    t = time.perf_counter(); r = await c.request(m, p, headers=hdr, json=body); lat.append(time.perf_counter() - t); codes[r.status_code] = codes.get(r.status_code, 0) + 1
            t0 = time.perf_counter(); await asyncio.gather(*[one() for _ in range(N)]); dt = time.perf_counter() - t0
            lat.sort(); q = lambda x: round(lat[min(len(lat) - 1, int(len(lat) * x))] * 1000, 1)
            out[p] = {"rps": round(N / dt), "p50": q(.5), "p95": q(.95), "p99": q(.99), "codes": codes}
            print(f"{p:36s} {out[p]['rps']:6d} req/s  p50={out[p]['p50']}ms p95={out[p]['p95']}ms p99={out[p]['p99']}ms {codes}")
    bud = os.path.join(os.path.dirname(__file__), "budget.json")
    if os.path.exists(bud):
        bad = [f"{p}: {k}={out[p][k]} > {v}" for p, b in json.load(open(bud)).items() if p in out for k, v in b.items() if out[p][k] > v]
        if bad: print("BUDGET EXCEEDED:\n " + "\n ".join(bad)); sys.exit(1)
asyncio.run(main())
