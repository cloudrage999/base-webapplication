"""Python engine <-> bundled loopback hub (real wire, real Go binary): explained refusals, event history, loopback
responses, and one-shot protocol faults reaching the hub.

Skipped unless the loopback binary exists. Build:  cd tools/hubd && go build -o /tmp/loopback ./cmd/loopback  (or LOOPBACK_BIN=...)
"""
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

LOOPBACK = os.environ.get("LOOPBACK_BIN") or shutil.which("loopback") or "/tmp/loopback"
pytestmark = pytest.mark.skipif(not os.path.exists(LOOPBACK), reason="loopback binary not built")


def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


class Loop:
    """A loopback hub process; .stats is the last stats line it printed."""
    def __init__(self, mode="ack", accounts=None, delay="0s"):
        self.pin, self.pout = free_port(), free_port()
        env = dict(os.environ)
        args = [LOOPBACK, "-in", f"127.0.0.1:{self.pin}", "-out", f"127.0.0.1:{self.pout}", "-mode", mode, "-delay", delay]
        if accounts:
            args += ["-accounts", accounts]
        self.p = subprocess.Popen(args, stdout=subprocess.PIPE, text=True, env=env)
        self.p.stdout.readline()
        self.stats = {}
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        for line in self.p.stdout:
            self.stats = {k: int(v) for k, v in re.findall(r"(\w+)=(\d+)", line)}

    def stop(self):
        self.p.terminate()
        try:
            self.p.wait(5)
        except subprocess.TimeoutExpired:
            self.p.kill()


@pytest.fixture
def loop():
    h = Loop()
    yield h
    h.stop()


def order(i, typ="0001"):
    return f"{i:016d}{typ}" + "A" * 207


async def until(cond, secs=6.0):
    t = time.monotonic() + secs
    while time.monotonic() < t:
        if cond():
            return True
        await asyncio.sleep(0.05)
    return False


def kinds(sender):
    return [e["kind"] for e in sender.session.events.since(0)[0]]


def test_sender_connects_and_records_events(loop):
    from mmtp_service.dynamic_sender import DynamicMMTPSender

    async def go():
        s = DynamicMMTPSender("127.0.0.1", loop.pin, "USER1", "pw", window_size=100)
        assert await s.connect()
        evs = kinds(s)
        for k in ("tcp", "conx_ack", "start_ack"):
            assert k in evs, evs
        res = await s.send_orders_batch([(f"{i:016d}", order(i)) for i in range(1, 6)])
        assert all(ok for ok, _ in res)
        assert await until(lambda: loop.stats.get("in") == 5)
        await s.disconnect()
    asyncio.run(go())


def test_loopback_returns_responses_to_the_python_receiver(loop):
    from mmtp_service.dynamic_receiver import DynamicMMTPReceiver
    from mmtp_service.dynamic_sender import DynamicMMTPSender
    seen = []

    async def go():
        r = DynamicMMTPReceiver("127.0.0.1", loop.pout, "USER1", "pw", on_message_callback=lambda oid, app, mt: seen.append((oid, mt)))
        assert await r.connect()
        assert (await r.wait_until_started(5))[0]
        s = DynamicMMTPSender("127.0.0.1", loop.pin, "USER1", "pw", window_size=100)
        assert await s.connect()
        await s.send_orders_batch([(f"{i:016d}", order(i)) for i in range(1, 11)])
        assert await until(lambda: len(seen) == 10), seen
        assert [m for _, m in seen] == ["0172"] * 10
        assert [o for o, _ in seen] == [f"{i:016d}" for i in range(1, 11)]
        await s.disconnect()
        await r.disconnect()
    asyncio.run(go())


def test_refused_login_is_explained():
    h = Loop(accounts="GOOD=pw")
    try:
        from mmtp_service.dynamic_sender import DynamicMMTPSender

        async def go():
            s = DynamicMMTPSender("127.0.0.1", h.pin, "NOPE", "pw", window_size=100)
            assert not await s.connect(timeout_s=3)
            assert "UNKNOWN_MEMBER" in s.connect_error and "subscriber id" in s.connect_error
            ev = [e for e in s.session.events.since(0)[0] if e["kind"] == "conx_nack"][0]
            assert ev["code"] == 3 and ev["name"] == "UNKNOWN_MEMBER" and ev["hint"]
            s2 = DynamicMMTPSender("127.0.0.1", h.pin, "GOOD", "wrong", window_size=100)
            assert not await s2.connect(timeout_s=3)
            assert "INVALID_MEMBER" in s2.connect_error
        asyncio.run(go())
    finally:
        h.stop()


def test_faults_are_refused_unless_allowed(loop):
    from mmtp_service.dynamic_sender import DynamicMMTPSender

    async def go():
        s = DynamicMMTPSender("127.0.0.1", loop.pin, "U", "pw", window_size=100)
        assert await s.connect()
        with pytest.raises(PermissionError):
            s.session.faults.arm("skip_seq")
        s.session.faults.allowed = True
        with pytest.raises(ValueError):
            s.session.faults.arm("no_such_fault")
        with pytest.raises(ValueError):
            s.session.faults.arm("wrong_start_id")      # hubd-only
        await s.disconnect()
    asyncio.run(go())


@pytest.mark.parametrize("fault,expect", [("skip_seq", "seqerr"), ("dup_seq", "seqerr")])
def test_sequence_faults_reach_the_hub_and_the_error_is_explained(loop, fault, expect):
    from mmtp_service.dynamic_sender import DynamicMMTPSender

    async def go():
        s = DynamicMMTPSender("127.0.0.1", loop.pin, "U", "pw", window_size=100)
        assert await s.connect()
        s.session.faults.allowed = True
        s.session.faults.arm(fault)
        assert s.session.faults.armed() == {fault: 1}
        await s.send_orders_batch([(f"{i:016d}", order(i)) for i in range(1, 4)])
        assert await until(lambda: loop.stats.get("seqerr", 0) >= 1), loop.stats
        assert await until(lambda: "err_ind" in kinds(s)), kinds(s)
        ev = [e for e in s.session.events.since(0)[0] if e["kind"] == "err_ind"][0]
        assert ev["code"] in (1, 2) and ev["hint"]
        assert any(e["kind"] == "fault" for e in s.session.events.since(0)[0])
        assert s.session.faults.armed() == {}                 # one-shot
        await s.disconnect()
    asyncio.run(go())


def test_bad_etx_and_bad_field_are_reported_by_the_hub(loop):
    from mmtp_service.dynamic_sender import DynamicMMTPSender

    async def go():
        s = DynamicMMTPSender("127.0.0.1", loop.pin, "U", "pw", window_size=100)
        assert await s.connect()
        s.session.faults.allowed = True
        s.session.faults.arm("bad_etx")
        await s.send_orders_batch([(f"{1:016d}", order(1))])
        assert await until(lambda: "err_ind" in kinds(s)), kinds(s)
        ev = [e for e in s.session.events.since(0)[0] if e["kind"] == "err_ind"][0]
        assert ev["name"] == "INVALID_MESSAGE"
        assert loop.stats.get("in", 0) == 0                    # the damaged frame was not taken as an order
        await s.disconnect()
    asyncio.run(go())


def test_heartbeat_mute_and_one_shot_semantics():
    from mmtp_service.diag import FaultPlan
    p = FaultPlan()
    p.allowed = True
    p.arm("dup_seq")
    p.arm("dup_seq")
    assert p.take("dup_seq") and p.take("dup_seq") and not p.take("dup_seq")
    assert not p.muted()
    p.arm("mute_heartbeat", 1)
    assert p.muted()
    with pytest.raises(ValueError):
        p.arm("skip_seq", 0, role="receiver")
