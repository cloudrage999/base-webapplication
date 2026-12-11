"""End-to-end: Python hubd_client  <->  real hubd binary  <->  real hubsim hub (all Go).

Skipped unless the binaries exist. Build them with:  cd tools/hubd && go build -o /tmp/hubd . && go build -o /tmp/hubsim ./cmd/hubsim
(or point HUBD_BIN / HUBSIM_BIN at them).
"""
import asyncio, os, re, shutil, socket, subprocess, sys, time
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
os.environ.setdefault("ENVIRONMENT", "development")
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://x:y@127.0.0.1:1/z")

HUBD = os.environ.get("HUBD_BIN") or shutil.which("hubd") or "/tmp/hubd"
HUBSIM = os.environ.get("HUBSIM_BIN") or shutil.which("hubsim") or "/tmp/hubsim"
pytestmark = pytest.mark.skipif(not (os.path.exists(HUBD) and os.path.exists(HUBSIM)), reason="hubd/hubsim binaries not built")


def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


def start_hub(mode, **kw):
    port = free_port()
    args = [HUBSIM, "-mode", mode, "-addr", f"127.0.0.1:{port}"] + [x for k, v in kw.items() for x in (f"-{k.replace('_', '-')}", str(v))]
    p = subprocess.Popen(args, stdout=subprocess.PIPE, text=True)
    p.stdout.readline()
    return p, port


def stack_impl():
    """The hubs + hubd under test (shared with test_hubd_takeover.py)."""
    procs = []
    hub_s, ps = start_hub("consume", ack_latency="1ms"); procs.append(hub_s)
    hub_r, pr = start_hub("feed", rate=200); procs.append(hub_r)
    hp = free_port()
    d = subprocess.Popen([HUBD], env={**os.environ, "HUBD_LISTEN": f"127.0.0.1:{hp}", "HUBD_TOKEN": "tok"}, stderr=subprocess.DEVNULL)
    procs.append(d)
    for _ in range(100):
        try:
            socket.create_connection(("127.0.0.1", hp), 0.1).close(); break
        except OSError:
            time.sleep(0.05)
    os.environ["HUBD_URL"] = f"http://127.0.0.1:{hp}"
    os.environ["HUBD_TOKEN"] = "tok"
    from mmtp_service import hubd_client
    hubd_client._client = None
    yield ps, pr, hub_s
    for p in reversed(procs):   # hubd first: it logs out of the hub gracefully, so the hub must still be up
        p.terminate()
        try:
            p.wait(10)
        except subprocess.TimeoutExpired:
            p.kill()
    hubd_client._client = None


@pytest.fixture
def stack():
    yield from stack_impl()


def order(i):
    return f"{i:016d}0001" + "A" * 207


def test_sender_window_and_stats(stack):
    ps, _, hub_s = stack
    from mmtp_service.hubd_client import HubdSender

    async def go():
        s = HubdSender("127.0.0.1", ps, "SIM", "pw", window_size=200, session_id="1_h_sender", owner="user_1")
        got_start = []
        s.set_start_ack_callback(lambda n: got_start.append(n))
        assert await s.connect()
        assert s.ready_to_send and got_start == [1]
        res = await s.send_orders_batch([(f"{i:016d}", order(i)) for i in range(1, 3001)])
        assert len(res) == 3000 and all(ok for ok, _ in res), sum(1 for ok, _ in res if not ok)
        await asyncio.sleep(1.5)  # stats refresh
        assert s.session.last_sequence_number == 3000
        assert s.session.sync_rtt_count > 0
        assert s.get_stats()["via"] == "hubd"
        # invalid order id is rejected individually
        res = await s.send_orders_batch([("bad", "x"), (f"{3001:016d}", order(3001))])
        assert [ok for ok, _ in res] == [False, True]
        await s.disconnect()
        assert not s.session.is_physically_connected

    asyncio.run(go())
    out = subprocess.run(["curl", "-s", "-H", "Authorization: Bearer tok", os.environ["HUBD_URL"] + "/metrics"], capture_output=True, text=True).stdout
    assert 'hubd_sessions 0' in out


def test_receiver_delivers_like_python_receiver(stack):
    _, pr, _ = stack
    from mmtp_service.hubd_client import HubdReceiver
    seen = []

    async def go():
        r = HubdReceiver("127.0.0.1", pr, "RCV", "pw", on_message_callback=lambda oid, app, mt: seen.append((oid, mt, app)),
                         session_id="1_h_receiver", owner="user_1")
        assert await r.connect()
        assert await r.wait_until_started(5) == (True, None)
        for _ in range(100):
            if len(seen) >= 30:
                break
            await asyncio.sleep(0.1)
        await r.disconnect()
        return r

    r = asyncio.run(go())
    assert len(seen) >= 30
    oid, mt, app = seen[0]
    assert oid == "0000000000000001" and mt == "0172" and app.startswith("0000000000000001" + "0172")  # leading zeros preserved, as in DynamicMMTPReceiver
