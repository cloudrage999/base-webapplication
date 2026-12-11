# tools/ -- measure before you rewrite
* `mockhub/` (Go): minimal MMTP hub for the sender side. `-ack-latency` models the hub's SYNC-ACK delay.
* `bench_sender.py`: drives the real `MMTPSession` against it.

    cd tools/mockhub && go build -o ../../mockhub . && cd ../..
    ./mockhub -ack-latency 20ms &  python3 tools/bench_sender.py --seconds 8 --latency-label 20ms

Results here (one core, 600-byte messages, window 4000, mock hub on loopback): ~140k msg/s at 0-5 ms ack
latency, ~103k at 20 ms, ~23k at 100 ms. The harness busy-waits while the window is full, so its CPU % is
only meaningful in the low-latency rows. SEND SIDE ONLY: receiving/parsing responses, Redis and WebSocket
work are not measured here.


## v3 additions
* `bench_recv_frames.py` -- receive framing cost of the real MMTPSession (no network): ~2.8 us/msg.
* `bench_recv_state.py` -- the Redis response state machine, Python vs Go: `RESPD_ADDR=127.0.0.1:7171 python tools/bench_recv_state.py 30000 500`
  (start respd first: `cd tools/respd && go build -o respd . && RESPD_LISTEN=127.0.0.1:7171 REDIS_ADDR=127.0.0.1:6379 REDIS_DB=1 ./respd`).
* `respd/` -- Go worker (see OPERATIONS.md section 2). `dockerhealth/` -- Go container-health exporter.
