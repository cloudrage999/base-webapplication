"""bench_sender.py -- drive the REAL MMTPSession (sender side) against tools/mockhub and report
messages/s, client CPU per message, and SYNC round-trip. Usage:
    ./mockhub -ack-latency 20ms &      python3 tools/bench_sender.py --seconds 8 --window 4000
Tells you whether the ceiling is the hub's ack latency (window-bound) or this client's CPU."""
import argparse, asyncio, os, sys, time
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend", "app"))
from mmtp_service.mmtp_session import MMTPSession, SessionConfig, SessionDataSide

async def main(a):
    s = MMTPSession()
    s.set_session_config(SessionConfig(data_side=SessionDataSide.SENDER, window_size=a.window))
    started = asyncio.Event()
    async def on_start(msg_id, nxt):
        await s.send_start_ack(msg_id, 1); started.set()
    s.register_callback("start_request_received", lambda m, n: asyncio.create_task(on_start(m, n)))
    assert await s.connect_to_server(a.host, a.port), "cannot reach mock hub"
    await s.send_logical_connection_request("BENCH", "PASS", [])
    await asyncio.wait_for(started.wait(), 5)
    admin, app = b"A" * 80, b"X" * 520          # ~600 byte messages like production
    sent = 0; cpu0 = time.process_time(); t0 = time.perf_counter()
    while time.perf_counter() - t0 < a.seconds:
        room = min(s.allowed_next_batch_size, a.batch)
        if room <= 0:
            await asyncio.sleep(0); continue          # window full: wait for SYNC-ACK
        res = await s.send_data_messages_batch([(admin, app)] * room)
        sent += sum(res)
    dt = time.perf_counter() - t0; cpu = time.process_time() - cpu0
    n = max(1, s.sync_rtt_count)
    print(f"ack-latency target: {a.latency_label:>6} | sent {sent/dt:9,.0f} msg/s | client CPU {100*cpu/dt:5.1f}% of one core "
          f"| {1e6*cpu/max(sent,1):6.1f} us CPU/msg | sync RTT avg {s.sync_rtt_sum_ms/n:6.1f} ms (n={s.sync_rtt_count})")
    await s.disconnect_physical_connection()

p = argparse.ArgumentParser()
p.add_argument("--host", default="127.0.0.1"); p.add_argument("--port", type=int, default=20010)
p.add_argument("--seconds", type=float, default=6); p.add_argument("--window", type=int, default=4000)
p.add_argument("--batch", type=int, default=500); p.add_argument("--latency-label", dest="latency_label", default="?")
asyncio.run(main(p.parse_args()))
