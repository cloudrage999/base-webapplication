"""bench_recv_frames.py -- cost of the RECEIVE framing path in the real MMTPSession (frame scan -> _fast_data_message
-> data callback), without any network. Feeds N 600-byte DATA frames in realistic TCP read sizes.
Usage: python3 tools/bench_recv_frames.py [N]"""
import asyncio, collections, os, sys, time
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend", "app"))
from mmtp_service.mmtp_session import MMTPSession, SessionConfig, SessionDataSide, MMTPConstants

def frame(seq, oid, mt):
    admin = b"00" + b"%024d" % seq + b"x" * 10
    app = (b"%016d" % oid) + mt + b"P" * 480
    body = b"%08d%04d%04d" % (seq, len(admin), len(app)) + admin + app
    return b"\x02" + b"%04d" % (len(body) + 8) + b"23" + body + b"\x03"

async def main(n):
    s = MMTPSession()
    s.set_session_config(SessionConfig(data_side=SessionDataSide.RECEIVER, window_size=4000))
    s.is_logically_connected = True; s.start_request_ok = True; s.is_physically_connected = True
    q = collections.deque()
    def cb(admin, app, msg_id, app_str):           # same work as DynamicMMTPReceiver._on_data_received's hot part
        mt = app[16:20].decode("ascii", errors="replace").strip()
        q.append((app[0:16].decode("ascii").rstrip(), app_str, mt))
    s.register_callback("data_msg_received", cb)
    types = [b"0172", b"0105", b"0105"]
    blob = b"".join(frame(i + 1, i // 3 + 1, types[i % 3]) for i in range(n))
    CH = MMTPConstants.READ_BUFFER_SIZE            # the session reads this much per socket read
    t = time.perf_counter(); c = time.process_time()
    for i in range(0, len(blob), CH):
        s._input_buffer.extend(blob[i:i + CH]); await s._process_buffer()
    dt = time.perf_counter() - t; cpu = time.process_time() - c
    assert len(q) == n, (len(q), n)
    print(f"receive framing+callback: {n/dt:,.0f} msg/s per core  ({1e6*cpu/n:.2f} us/msg)")
asyncio.run(main(int(sys.argv[1]) if len(sys.argv) > 1 else 200000))
