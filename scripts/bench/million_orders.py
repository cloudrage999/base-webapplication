#!/usr/bin/env python3
"""End-to-end throughput test through the REAL app against tools/hubd's `fakehub` (both hub endpoints, no real hub/engine).

  1. go build -o fakehub ./cmd/fakehub   (in tools/hubd)         2. ./fakehub -engine-rate 0 &       (0 = unlimited engine)
  3. BENCH_URL=http://127.0.0.1:8000 BENCH_USER=admin BENCH_PASS=... python3 scripts/bench/million_orders.py [TOTAL] [CHUNK]

Creates/reuses a hub config named FAKEHUB (127.0.0.1:20010 / :20020), connects, uploads TOTAL lines of a valid 0001 order, sends them
in CHUNK-sized bulk jobs (the server caps one job at BULK_BATCH_MAX=250000) and watches the app's own stats until every response is back.
Prints send rate, response rate and the time until the LAST response was applied."""
import os, sys, time, json
import httpx

URL = os.environ.get("BENCH_URL", "http://127.0.0.1:8000"); USER = os.environ.get("BENCH_USER", "admin"); PW = os.environ.get("BENCH_PASS", "")
TOTAL = int(sys.argv[1]) if len(sys.argv) > 1 else 1_000_000; CHUNK = int(sys.argv[2]) if len(sys.argv) > 2 else 250_000
HUB = "FAKEHUB"; c = httpx.Client(base_url=URL, timeout=httpx.Timeout(600, connect=10))
r = c.post("/api/auth/login", json={"username": USER, "password": PW}); r.raise_for_status()
H = {"Authorization": "Bearer " + r.json()["access_token"]}; c.headers.update(H)

c.post("/api/config/hub", json={"hub_name": HUB, "server_ip": "127.0.0.1", "sender_port": 20010, "receiver_port": 20020,
        "sender_username": "SENDER1", "sender_password": "pass1234", "receiver_username": "RECV1", "receiver_password": "pass1234"})
r = c.post("/api/hub/connect", json={"hub_name": HUB}); print("connect:", r.status_code, r.text[:120]); r.raise_for_status()

st = c.get("/api/messages/structure/0001").json()
fields = {f["name"]: (f.get("default") or "") for f in st["fields"] if f.get("name")}
fields.update({"CFon": "0001", "DSaiOM": "20260101", "NSeqOM": "0", "CValISIN": "FR0000000001", "ISensOM": "A", "QTitTotOM": "100",
               "YPLimSaiOM": "L", "PLimSaiOM": "1000", "YValiOM": "J", "CIdAdfEmet": "BENCH"})
b = c.post("/api/messages/build", json={"message_type": "0001", "fields": fields}); b.raise_for_status()
line = b.json()["raw_message"]; print("order line length", len(line), "type", line[16:20])

def gen():
    data = (line + "\n").encode()
    for i in range(0, TOTAL, 10000):
        yield data * min(10000, TOTAL - i)
t0 = time.time()
up = c.post("/api/batch/upload_raw", params={"hub_name": HUB, "filename": "million.txt"}, content=gen(), headers={"Content-Type": "application/octet-stream"})
print(f"upload {TOTAL} lines: {up.status_code} in {time.time()-t0:.1f}s", up.text[:140]); up.raise_for_status()

c.post("/api/hubmetrics/reset")
sent_total = 0; t_send0 = time.time(); resp_seen = 0
def hub_stats():
    r = c.get("/api/hubmetrics/live"); return r.json() if r.status_code == 200 else {}
for start in range(0, TOTAL, CHUNK):
    n = min(CHUNK, TOTAL - start)
    r = c.post("/api/orders/send_bulk_batch", json={"hub_name": HUB, "start": start, "count": n, "prefix": 0}); r.raise_for_status()
    job = r.json()["job_id"]; t1 = time.time()
    while True:
        j = c.get(f"/api/orders/send_bulk/{job}/status").json()
        if j.get("status") in ("done", "completed", "error", "cancelled"):
            break
        time.sleep(1)
    dt = time.time() - t1
    if j.get("status") != "done":
        print(f"  chunk {start//CHUNK+1}: JOB {j.get('status')}: {j.get('error')}"); sys.exit(2)
    sent_total += n
    print(f"  chunk {start//CHUNK+1}: {n} orders in {dt:.1f}s = {n/dt:,.0f}/s  (includes preparing the orders: ids, Redis records)", flush=True)
t_sent = time.time() - t_send0
print(f"ALL SENT: {sent_total} orders in {t_sent:.1f}s = {sent_total/t_sent:,.0f} orders/s end-to-end into the hub")

# wait for the responses: the app's own live metrics count what it has received AND applied
last = (-1, time.time()); m = {}
while True:
    m = hub_stats().get("metrics", {}); got = m.get("received", 0)
    if got >= TOTAL: break
    if got != last[0]: last = (got, time.time())
    elif time.time() - last[1] > 30: print("STALLED: no new response for 30 s at", got); break
    time.sleep(1)
t_all = time.time() - t_send0
lat = (m.get("latency_ms") or {}).get("accepted", {})
print(f"RESPONSES: {m.get('received')} of {TOTAL} received by the app, last one {t_all:.1f}s after the first order = {m.get('received',0)/t_all:,.0f} responses/s sustained")
print("app live metrics: sent_per_s=%s recv_per_s=%s pending_max=%s" % (m.get("throughput", {}).get("sent_per_s"), m.get("throughput", {}).get("recv_per_s"), m.get("pending_max")))
print("order->confirmation latency ms: p50=%s p90=%s p99=%s max=%s" % (lat.get("p50"), lat.get("p90"), lat.get("p99"), lat.get("max")))
