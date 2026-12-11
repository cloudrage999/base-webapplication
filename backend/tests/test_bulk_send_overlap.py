"""Bulk send: storing and sending overlap (each chunk is sent as soon as it is stored).

The invariant that must never break: an order is stored in Redis BEFORE it is sent, so the hub's response can always find it.
Also: every order goes out exactly once, in the original order, with the id it was stored under; cancel, disconnect and a
storage failure stop the job with the right status, and storing stops (between chunks) once the send loop has stopped."""
import asyncio
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
import bulk_send_service as B  # noqa: E402


class _Sess:
    def __init__(self):
        self.allowed_next_batch_size = 4000


class _Sender:
    def __init__(self):
        self.ready_to_send = True
        self.session = _Sess()


class FakeSM:
    def __init__(self, fail_at=None, store_delay=0.0):
        self.counter = 0
        self.stored = set()
        self.fail_at = fail_at          # raise when storing the chunk that starts at this many stored orders
        self.store_delay = store_delay
        self.store_calls = 0

    async def get_next_counters_batch(self, user_id, hub, n):
        ids = [f"{self.counter + i + 1:016d}" for i in range(n)]
        self.counter += n
        return ids

    async def store_orders_batch(self, user_id, hub_name, orders):
        self.store_calls += 1
        if self.fail_at is not None and len(self.stored) >= self.fail_at:
            raise RuntimeError("redis down")
        await asyncio.sleep(self.store_delay)
        self.stored.update(o["order_id"] for o in orders)
        return None

    async def cancel_failed_orders(self, *a):
        return None


class FakeMMTP:
    def __init__(self, sm, disconnect_after=None):
        self.sm = sm
        self.sender = _Sender()
        self.sessions = {"1_h": {"sender": self.sender}}
        self.sent = []
        self.unstored_at_send = []
        self.disconnect_after = disconnect_after

    async def send_orders_batch(self, user_id, hub, ids, msgs):
        for i, m in zip(ids, msgs):
            if i not in self.sm.stored:
                self.unstored_at_send.append(i)
            self.sent.append((i, m))
        if self.disconnect_after is not None and len(self.sent) >= self.disconnect_after:
            self.sender.ready_to_send = False
        await asyncio.sleep(0)
        return [(True, None)] * len(ids)


class _WS:
    async def send_to_user(self, *a, **k):
        return None


class _Hist:
    @staticmethod
    def save_order_to_history(**k):
        return None


def _run(monkeypatch, n=2600, sm=None, mm=None, cancel_after=None):
    sm = sm or FakeSM(store_delay=0.002)
    mm = mm or FakeMMTP(sm)
    B.set_dependencies(sm, mm, _Hist, _WS(), None)

    async def _publish(job):
        return None

    async def _flag(job_id):
        return False
    monkeypatch.setattr(B.job_store, "publish", _publish)
    monkeypatch.setattr(B.job_store, "cancel_flag", _flag)
    msgs = [f"{i:016d}0001ORDER{i}" for i in range(n)]
    job_id = B._new_job(1, "h", n)
    B._active_key_to_job["1_h"] = job_id

    async def go():
        t = asyncio.create_task(B._run_bulk_send(job_id, 1, "h", msgs))
        if cancel_after is not None:
            while len(mm.sent) < cancel_after:
                await asyncio.sleep(0.001)
            B.request_cancel(job_id)
        await t
    asyncio.run(go())
    return B._jobs[job_id], sm, mm, msgs


def test_all_orders_sent_once_in_order_and_only_after_they_are_stored(monkeypatch):
    job, sm, mm, msgs = _run(monkeypatch)
    assert job["status"] == "done" and job["sent"] == len(msgs)
    assert [m for _, m in mm.sent] == msgs                                    # original order, each exactly once
    assert [i for i, _ in mm.sent] == [f"{k + 1:016d}" for k in range(len(msgs))]   # the id it was stored under
    assert mm.unstored_at_send == []                                         # never sent before stored


def test_sending_starts_before_everything_is_stored(monkeypatch):
    sm = FakeSM(store_delay=0.01)
    mm = FakeMMTP(sm)
    seen = []
    orig = mm.send_orders_batch

    async def spy(user_id, hub, ids, msgs):
        seen.append(len(sm.stored))
        return await orig(user_id, hub, ids, msgs)
    mm.send_orders_batch = spy
    job, *_ = _run(monkeypatch, n=5000, sm=sm, mm=mm)
    assert job["status"] == "done"
    assert seen[0] < 5000                     # the first chunk left while later chunks were still being stored


def test_storage_failure_stops_with_error_and_nothing_unstored_is_sent(monkeypatch):
    sm = FakeSM(fail_at=1000, store_delay=0.001)
    job, sm, mm, _ = _run(monkeypatch, sm=sm)
    assert job["status"] == "error" and "Preparation failed" in job["error"]
    assert mm.unstored_at_send == [] and len(mm.sent) <= 1000


def test_disconnect_stops_sending_and_storing(monkeypatch):
    sm = FakeSM(store_delay=0.005)
    mm = FakeMMTP(sm, disconnect_after=600)
    job, sm, mm, _ = _run(monkeypatch, n=20000, sm=sm, mm=mm)
    assert job["status"] == "error" and "disconnected" in job["error"]
    assert sm.store_calls < 40                # storing stopped soon after the loop did (40 chunks would be all of them)


def test_cancel_mid_send(monkeypatch):
    sm = FakeSM(store_delay=0.003)
    job, sm, mm, _ = _run(monkeypatch, n=20000, sm=sm, cancel_after=900)
    assert job["status"] == "cancelled"
    assert job["sent"] < 20000 and mm.unstored_at_send == []
