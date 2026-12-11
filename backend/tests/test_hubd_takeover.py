"""A backend dies; another takes its user's hub session over without dropping the hub connection (hubd keeps it).

Python hubd_client  <->  real hubd  <->  real hubsim hubs. The "crash" stops the first backend's clients WITHOUT the
graceful close (exactly what a killed process does); the second backend attaches to the same hubd sessions.
Checked: no new START handshake, sequence numbers continue, every response the hub sent while no backend was
reading is delivered (cursor checkpoint), a failed takeover never closes the live session, and nothing is taken
over that does not match. Skipped unless the binaries exist (see test_hubd_e2e.py for how to build them).
"""
import asyncio
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(__file__))
from test_hubd_e2e import HUBD, HUBSIM, order, stack_impl  # noqa: E402

pytestmark = pytest.mark.skipif(not (os.path.exists(HUBD) and os.path.exists(HUBSIM)), reason="hubd/hubsim binaries not built")


@pytest.fixture
def stack():
    yield from stack_impl()


class FakeRedis:
    """The two calls the cursor checkpoint makes, kept in memory."""
    def __init__(self): self.d = {}
    async def set(self, k, v, ex=None): self.d[k] = str(v)
    async def get(self, k): return self.d.get(k)
    async def delete(self, k): self.d.pop(k, None)


def _crash(client):
    """What a killed backend leaves behind: its tasks stop, nothing is said to hubd."""
    for t in (getattr(client, "_poll_task", None), getattr(client, "_stats_task", None), getattr(client, "_push_task", None)):
        if t:
            t.cancel()


def test_sender_takeover_keeps_the_connection_and_sequence(stack):
    ps, _, _ = stack
    from mmtp_service import hubd_client
    from mmtp_service.hubd_client import HubdSender

    async def go():
        a = HubdSender("127.0.0.1", ps, "SIM", "pw", window_size=200, session_id="7_h_sender", owner="user_7")
        assert await a.connect()
        res = await a.send_orders_batch([(f"{i:016d}", order(i)) for i in range(1, 101)])
        assert all(ok for ok, _ in res)
        _crash(a)

        b = HubdSender("127.0.0.1", ps, "SIM", "pw", window_size=200, session_id="7_h_sender", owner="user_7")
        b.attach = True
        starts = []
        b.set_start_ack_callback(starts.append)       # the manager does not set it on a takeover; even if set, attach must not START
        assert await b.connect()
        assert b.keep_remote and b.ready_to_send
        assert b.session.last_sequence_number == 100   # the same hub session: no new START, sequence continues
        res = await b.send_orders_batch([(f"{i:016d}", order(i)) for i in range(101, 201)])
        assert all(ok for ok, _ in res)
        await asyncio.sleep(1.3)
        assert b.session.last_sequence_number == 200
        b.keep_remote = False                          # registered by the manager -> a real disconnect closes it
        await b.disconnect()
        with pytest.raises(hubd_client.HubdError):
            await hubd_client._req("GET", "/v1/sessions/7_h_sender")

    asyncio.run(go())


def test_receiver_takeover_resumes_at_the_checkpoint_without_loss(stack):
    _, pr, _ = stack
    from mmtp_service import hubd_client
    from mmtp_service.hubd_client import HubdReceiver
    store = FakeRedis()
    hubd_client.set_checkpoint_store(store)
    seen_a, seen_b = [], []

    async def go():
        a = HubdReceiver("127.0.0.1", pr, "RCV", "pw", on_message_callback=lambda oid, app, mt: seen_a.append(int(oid)),
                         session_id="7_h_receiver", owner="user_7")
        assert await a.connect()
        for _ in range(100):
            if len(seen_a) >= 40:
                break
            await asyncio.sleep(0.05)
        _crash(a)
        await asyncio.sleep(1.0)                       # ~200 responses arrive while no backend reads them

        b = HubdReceiver("127.0.0.1", pr, "RCV", "pw", on_message_callback=lambda oid, app, mt: seen_b.append(int(oid)),
                         session_id="7_h_receiver", owner="user_7")
        b.attach = True
        assert await b.connect()
        for _ in range(100):
            if len(seen_b) >= 260:
                break
            await asyncio.sleep(0.05)
        b.keep_remote = False
        await b.disconnect()
        assert hubd_client.cursor_key("7_h_receiver") not in store.d   # a real disconnect forgets the checkpoint

    try:
        asyncio.run(go())
    finally:
        hubd_client.set_checkpoint_store(None)
    assert seen_a and seen_b
    allseen = sorted(set(seen_a) | set(seen_b))
    assert allseen == list(range(1, allseen[-1] + 1)), "a response was lost across the takeover"
    assert seen_b[0] <= seen_a[-1] + 1                 # resumed where A stopped, not at the newest response
    assert len(set(seen_a) & set(seen_b)) <= 5         # and not from the beginning either


def test_failed_takeover_leaves_the_live_session_alone(stack):
    ps, pr, _ = stack
    from mmtp_service import hubd_client
    from mmtp_service.hubd_client import HubdReceiver, HubdSender

    async def go():
        a = HubdSender("127.0.0.1", ps, "SIM", "pw", window_size=200, session_id="8_h_sender", owner="user_8")
        assert await a.connect()
        _crash(a)
        # a hub configuration that changed (another address) must not be taken over
        wrong = HubdSender("127.0.0.1", pr, "SIM", "pw", window_size=200, session_id="8_h_sender", owner="user_8")
        wrong.attach = True
        assert not await wrong.connect()
        await wrong.disconnect()                       # what create_session does after a failed role
        view = await hubd_client._req("GET", "/v1/sessions/8_h_sender")
        assert view["stats"]["physical"]               # still alive: a failed takeover never closes it
        # nothing to take over
        ghost = HubdReceiver("127.0.0.1", pr, "RCV", "pw", session_id="9_h_receiver", owner="user_9")
        ghost.attach = True
        assert not await ghost.connect()
        with pytest.raises(hubd_client.HubdError):
            await hubd_client._req("GET", "/v1/sessions/9_h_receiver")   # and attach never opens a new one
        await hubd_client._req("DELETE", "/v1/sessions/8_h_sender")

    asyncio.run(go())
