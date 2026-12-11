# Throughput tests

`bench_api.py` – HTTP latency / req-per-second of several endpoints (see its header).

`million_orders.py` + `tools/hubd/cmd/fakehub` – end-to-end test of the REAL app against a fake hub that plays both hub endpoints
(order port: accepts orders and answers SYNC-REQ; response port: pushes one SLE-0172 confirmation per order with its own SYNC window).

    cd tools/hubd && go build -o /tmp/fakehub ./cmd/fakehub
    /tmp/fakehub -exit-when-idle -idle-secs 40 &              # -engine-rate 5000 models a slow engine; 0 = unlimited
    BENCH_URL=http://127.0.0.1:8000 BENCH_USER=admin BENCH_PASS=... python3 scripts/bench/million_orders.py 1000000 250000

The app's hub "FAKEHUB" is created automatically (127.0.0.1 ports 20010/20020). One bulk job is capped at BULK_BATCH_MAX (250 000), hence chunks.

## Results (2026-11-06, sandbox: 2 shared vCPUs running the app, Redis, Postgres, the fake hub and the load driver; in-process Python MMTP sessions)
| scenario | orders | sent into hub | responses back | latency order->confirmation |
|-|-|-|-|-|
| unlimited engine | 1 000 000 | 18.7k/s end to end (chunks 17.6-20.6k/s incl. preparing ids + Redis records) | 18.7k/s sustained, 1 000 000 of 1 000 000, 0 sequence errors | p50 2.9 ms, p99 8.5 ms |
| engine limited to 5 000/s | 100 000 | 24k/s (burst up to 49k/s) | 4.5-5k/s (the engine's rate), all 100 000 arrived | p50 9.2 s (queue in the engine) |

Reading: with a hub that answers as fast as it is asked, the app sends AND receives ~19-20k orders/s on two shared cores; with a 5k engine the send side
runs ahead at 20k+ and responses come back at exactly the engine's rate - the same shape as the production observation (send ~20k, receive ~5k).
Real hardware, the real hub's multi-message responses (0172 then 0105/0144 ...) and hubd/respd offload will change the absolute numbers.
