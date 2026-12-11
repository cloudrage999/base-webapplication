"""HubdReceiver: processed responses skip the Python gate/respd path; push config reaches hubd."""
import asyncio, os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
os.environ.setdefault("ENVIRONMENT", "development")
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://x:y@127.0.0.1:1/z")
from mmtp_service import hubd_client


def mk(**kw):
    return hubd_client.HubdReceiver("h", 1, "U", "p", on_message_callback=kw.pop("cb", None),
                                    session_id="1_h_receiver", owner="user_1", **kw)


def test_processed_goes_to_on_processed_only():
    raw, done = [], []
    r = mk(cb=lambda *a: raw.append(a), push_provider=lambda: None, on_processed=lambda *a: done.append(a))
    r._deliver({"order_id": "0000000000000150", "app_data": "0000000000000150" + "0105x", "message_type": "0105", "processed": True})
    r._deliver({"order_id": "0000000000000151", "app_data": "0000000000000151" + "0105x", "message_type": "0105"})
    assert [d[0] for d in done] == ["0000000000000150"] and done[0][2] == "0105"
    assert [x[0] for x in raw] == ["0000000000000151"]
    assert r.responses_processed == 2


def test_push_config_sent_once_then_on_change(monkeypatch):
    calls = []
    cfgs = [None, {"prefix": "p:", "stats": "s", "ttl": 9, "start_counter": 5}]

    async def fake_req(method, path, **kw):
        calls.append((method, path, kw["json"]))
        return {"active": True}

    monkeypatch.setattr(hubd_client, "_req", fake_req)
    r = mk(cb=lambda *a: None, push_provider=lambda: cfgs[0], on_processed=lambda *a: None)

    async def go():
        t = asyncio.create_task(r._push_cfg_loop())
        await asyncio.sleep(0.3)
        assert calls == []          # start counter unknown: nothing pushed, backend keeps processing
        cfgs[0] = cfgs[1]
        await asyncio.sleep(0.5)
        t.cancel()
    asyncio.run(go())
    assert calls == [("POST", "/v1/sessions/1_h_receiver/push", cfgs[1])] and r.push_active


def test_push_not_available_stops_retrying(monkeypatch):
    n = []

    async def fake_req(method, path, **kw):
        n.append(1)
        return {"active": False}
    monkeypatch.setattr(hubd_client, "_req", fake_req)
    r = mk(cb=lambda *a: None, push_provider=lambda: {"prefix": "p:", "stats": "s", "ttl": 9, "start_counter": 1}, on_processed=lambda *a: None)
    asyncio.run(asyncio.wait_for(r._push_cfg_loop(), 3))
    assert n == [1] and not r.push_active
