"""Python hubd_client <-> real hubd <-> bundled loopback hub: explained refusals, events and fault injection through the daemon."""
import asyncio
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
os.environ.setdefault("ENVIRONMENT", "development")
HUBD = os.environ.get("HUBD_BIN") or shutil.which("hubd") or "/tmp/hubd"
LOOPBACK = os.environ.get("LOOPBACK_BIN") or shutil.which("loopback") or "/tmp/loopback"
pytestmark = pytest.mark.skipif(not (os.path.exists(HUBD) and os.path.exists(LOOPBACK)), reason="hubd/loopback binaries not built")


def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


class Stack:
    def __init__(self, allow_faults, accounts=None):
        self.pin, self.pout, hp = free_port(), free_port(), free_port()
        args = [LOOPBACK, "-in", f"127.0.0.1:{self.pin}", "-out", f"127.0.0.1:{self.pout}"]
        if accounts:
            args += ["-accounts", accounts]
        self.loop = subprocess.Popen(args, stdout=subprocess.PIPE, text=True)
        self.loop.stdout.readline()
        self.stats = {}
        threading.Thread(target=self._read, daemon=True).start()
        env = {**os.environ, "HUBD_LISTEN": f"127.0.0.1:{hp}", "HUBD_TOKEN": "tok"}
        if allow_faults:
            env["HUBD_ALLOW_FAULTS"] = "1"
        self.hubd = subprocess.Popen([HUBD], env=env, stderr=subprocess.DEVNULL)
        for _ in range(100):
            try:
                socket.create_connection(("127.0.0.1", hp), 0.1).close(); break
            except OSError:
                time.sleep(0.05)
        os.environ["HUBD_URL"] = f"http://127.0.0.1:{hp}"
        os.environ["HUBD_TOKEN"] = "tok"
        from mmtp_service import hubd_client
        hubd_client._client = None

    def _read(self):
        for line in self.loop.stdout:
            self.stats = {k: int(v) for k, v in re.findall(r"(\w+)=(\d+)", line)}

    def stop(self):
        for p in (self.hubd, self.loop):
            p.terminate()
            try:
                p.wait(8)
            except subprocess.TimeoutExpired:
                p.kill()
        from mmtp_service import hubd_client
        hubd_client._client = None


@pytest.fixture
def stack():
    s = Stack(allow_faults=True)
    yield s
    s.stop()


def order(i):
    return f"{i:016d}0001" + "A" * 207


async def until(cond, secs=6.0):
    t = time.monotonic() + secs
    while time.monotonic() < t:
        if cond():
            return True
        await asyncio.sleep(0.05)
    return False


def test_loopback_round_trip_through_hubd(stack):
    from mmtp_service.hubd_client import HubdReceiver, HubdSender
    seen = []

    async def go():
        r = HubdReceiver("127.0.0.1", stack.pout, "U", "pw", on_message_callback=lambda oid, app, mt: seen.append((oid, mt)),
                         session_id="1_h_receiver", owner="user_1")
        assert await r.connect() and (await r.wait_until_started(5))[0]
        s = HubdSender("127.0.0.1", stack.pin, "U", "pw", window_size=200, session_id="1_h_sender", owner="user_1")
        assert await s.connect()
        res = await s.send_orders_batch([(f"{i:016d}", order(i)) for i in range(1, 51)])
        assert all(ok for ok, _ in res)
        assert await until(lambda: len(seen) == 50), len(seen)
        assert all(mt == "0172" for _, mt in seen)
        await s.disconnect(); await r.disconnect()
    asyncio.run(go())


def test_refused_login_is_explained_through_hubd():
    st = Stack(allow_faults=False, accounts="GOOD=pw")
    try:
        from mmtp_service.hubd_client import HubdSender

        async def go():
            s = HubdSender("127.0.0.1", st.pin, "NOPE", "pw", window_size=100, session_id="2_h_sender", owner="user_2")
            assert not await s.connect()
            assert "UNKNOWN_MEMBER" in s.connect_error and "What to do" in s.connect_error
        asyncio.run(go())
    finally:
        st.stop()


def test_events_and_fault_through_hubd(stack):
    from mmtp_service.hubd_client import HubdSender

    async def go():
        s = HubdSender("127.0.0.1", stack.pin, "U", "pw", window_size=200, session_id="3_h_sender", owner="user_3")
        s.allow_faults = True
        assert await s.connect()
        ev = (await s.events(0))["events"]
        assert {"conx_ack", "start_ack", "ready"} <= {e["kind"] for e in ev}
        res = await s.fault("skip_seq")
        assert res["armed"] == {"skip_seq": 1}
        await s.send_orders_batch([(f"{i:016d}", order(i)) for i in range(1, 4)])
        assert await until(lambda: stack.stats.get("seqerr", 0) >= 1), stack.stats
        evs = (await s.events(0))["events"]
        assert any(e["kind"] == "err_ind" and e["code"] == 1 and e["hint"] for e in evs), [e["kind"] for e in evs]
        assert any(e["kind"] == "fault" for e in evs)
        await s.disconnect()
    asyncio.run(go())


def test_session_without_optin_cannot_be_faulted(stack):
    from mmtp_service.hubd_client import HubdError, HubdSender

    async def go():
        s = HubdSender("127.0.0.1", stack.pin, "U", "pw", window_size=200, session_id="4_h_sender", owner="user_4")
        assert await s.connect()                         # allow_faults left False
        with pytest.raises(HubdError) as e:
            await s.fault("skip_seq")
        assert " 403 " in str(e.value)
        await s.disconnect()
    asyncio.run(go())


def test_daemon_switch_off_refuses_even_an_opted_in_session():
    st = Stack(allow_faults=False)
    try:
        from mmtp_service.hubd_client import HubdSender

        async def go():
            s = HubdSender("127.0.0.1", st.pin, "U", "pw", window_size=100, session_id="5_h_sender", owner="user_5")
            s.allow_faults = True
            assert not await s.connect()                  # hubd answers 403 at open
            assert "403" in (s.connect_error or "") or "fault" in (s.connect_error or "").lower()
        asyncio.run(go())
    finally:
        st.stop()
