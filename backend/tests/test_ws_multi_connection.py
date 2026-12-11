"""Same account open in two browsers: both must receive pushes, and closing one
must not silence the other (2026-10). WebSocketManager is exercised in isolation
(its source is lifted out of main.py so the test needs no DB/Redis/Oracle)."""
import os, re, sys, json, asyncio, logging
SRC = open(os.path.join(os.path.dirname(__file__), "..", "app", "ws_manager.py"), encoding="utf-8", errors="replace").read()
m = re.search(r"^class WebSocketManager:.*?(?=^websocket_manager = WebSocketManager\(\))", SRC, re.S | re.M)
ns = {"os": os, "asyncio": asyncio, "time": __import__("time"), "logger": logging.getLogger("t"), "Dict": __import__("typing").Dict, "Optional": __import__("typing").Optional,
      "WebSocket": object, "_fast_dumps_str": json.dumps}
exec(m.group(0), ns)
WebSocketManager = ns["WebSocketManager"]


class FakeWS:
    def __init__(self, fail=False):
        self.sent, self.fail, self.accepted = [], fail, False
    async def accept(self): self.accepted = True
    async def send_text(self, t):
        if self.fail: raise RuntimeError("boom")
        self.sent.append(json.loads(t))


def run(c): return asyncio.run(c)
RESP = lambda i: {"type": "order_response", "id": i}


def test_two_sockets_both_receive():
    async def go():
        mgr = WebSocketManager(); a, b = FakeWS(), FakeWS()
        await mgr.connect(1, a); await mgr.connect(1, b)
        mgr.send_many_to_user(1, [RESP(1), RESP(2)])
        await asyncio.sleep(0.05)
        assert a.sent == b.sent and a.sent[0]["type"] == "batch" and len(a.sent[0]["messages"]) == 2
    run(go())


def test_closing_one_does_not_silence_the_other():
    async def go():
        mgr = WebSocketManager(); a, b = FakeWS(), FakeWS()
        await mgr.connect(1, a); await mgr.connect(1, b)
        mgr.disconnect(1, a)                    # first browser closed
        assert "1" in mgr.connections
        mgr.send_many_to_user(1, [RESP(1)])
        await asyncio.sleep(0.05)
        assert b.sent and not a.sent
        mgr.disconnect(1, b)
        assert "1" not in mgr.connections and "1" not in mgr._buffers
    run(go())


def test_users_stay_isolated():
    async def go():
        mgr = WebSocketManager(); a, b = FakeWS(), FakeWS()
        await mgr.connect(1, a); await mgr.connect(2, b)
        mgr.send_many_to_user(1, [RESP(1)])
        await asyncio.sleep(0.05)
        assert a.sent and not b.sent
    run(go())


def test_control_messages_go_out_unbatched_and_in_order():
    async def go():
        mgr = WebSocketManager(); a = FakeWS()
        await mgr.connect(1, a)
        mgr.send_many_to_user(1, [RESP(1), RESP(2)])
        await mgr.send_to_user(1, {"type": "bulk_send_progress", "n": 5})
        await asyncio.sleep(0.05)
        assert [x["type"] for x in a.sent] == ["batch", "bulk_send_progress"]
    run(go())


def test_dead_socket_is_dropped_survivor_keeps_working():
    async def go():
        mgr = WebSocketManager(); dead, ok = FakeWS(fail=True), FakeWS()
        await mgr.connect(1, dead); await mgr.connect(1, ok)
        mgr.send_many_to_user(1, [RESP(1)])
        await asyncio.sleep(0.05)
        assert ok.sent and mgr.connections["1"] == [ok]
    run(go())


def test_slow_browser_buffer_is_bounded_and_control_messages_survive():
    async def go():
        mgr = WebSocketManager(); mgr._MAX_BUFFER = 100
        await mgr.connect(1, FakeWS())
        mgr._flush_pending["1"] = True                       # a flush is "in flight": nothing drains the buffer
        mgr._buffers["1"].append({"type": "bulk_send_progress", "n": 1})   # control frame queued first
        for i in range(200):
            await mgr.send_to_user(1, {"type": "order_response", "id": i})
        buf = mgr._buffers["1"]
        assert len(buf) <= 100 + 25 + 1, len(buf)                              # bounded (cap + 25% slack)
        assert mgr.dropped_total > 0
        assert buf[0]["type"] == "bulk_send_progress"                          # control frame never shed
        assert buf[-1]["id"] == 199                                            # newest responses are the ones kept
    run(go())
