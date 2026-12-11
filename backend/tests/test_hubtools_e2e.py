"""Real Python MMTP sender / receiver against the Go hubsim: raw send with chosen admin data, and a receiver-only feed.
Skipped unless /tmp/hubsim exists (cd tools/hubd && go build -o /tmp/hubsim ./cmd/hubsim)."""
import asyncio, os, re, shutil, socket, subprocess, sys, time
import pytest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://x:y@127.0.0.1:1/z")
os.environ.setdefault("JWT_SECRET", "x")
HUBSIM = os.environ.get("HUBSIM_BIN") or shutil.which("hubsim") or "/tmp/hubsim"
pytestmark = pytest.mark.skipif(not os.path.exists(HUBSIM), reason="hubsim binary not built")


def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


def start_hub(mode, **kw):
    port = free_port()
    args = [HUBSIM, "-mode", mode, "-addr", f"127.0.0.1:{port}"] + [x for k, v in kw.items() for x in (f"-{k.replace('_', '-')}", str(v))]
    p = subprocess.Popen(args, stdout=subprocess.PIPE, text=True)
    p.stdout.readline()
    return p, port


def test_python_sender_raw_batch_reaches_the_hub():
    from mmtp_service.dynamic_sender import DynamicMMTPSender
    hub, port = start_hub("consume")
    try:
        async def go():
            s = DynamicMMTPSender("127.0.0.1", port, "SIM", "pw", window_size=50)
            assert await s.connect()
            for _ in range(100):
                if s.ready_to_send:
                    break
                await asyncio.sleep(0.05)
            assert s.ready_to_send
            e0 = {"type": "E0", "fields": {"RouteData": "RC-RLC-5J"}}
            res = await s.send_raw_batch([(e0, "1" + "0" * 30 + "5J", ""), (None, " " * 16 + "0001" + "A" * 20, "ABC"), ({"type": "RAW", "raw": ""}, "x", "")])
            await asyncio.sleep(0.3)
            await s.disconnect()
            return res
        res = asyncio.run(go())
        assert [r[0] for r in res] == [True, True, False] and "empty" in res[2][1]
        deadline, got = time.time() + 5, 0
        while time.time() < deadline and got < 2:
            m = re.search(r"received=(\d+)", hub.stdout.readline())
            got = int(m.group(1)) if m else got
        assert got == 2
    finally:
        hub.terminate()


def test_receiver_only_feed_mode_collects_messages_without_order_matching():
    from mmtp_service.dynamic_receiver import DynamicMMTPReceiver
    import feed_tap
    hub, port = start_hub("feed", rate=100)
    try:
        tap = feed_tap.FeedTap(1, "h")

        async def go():
            r = DynamicMMTPReceiver("127.0.0.1", port, "SIM", "pw", on_message_callback=lambda _o, app, _t="": tap.add(app), feed_mode=True)
            assert await r.connect()
            started, why = await r.wait_until_started(5.0)
            assert started, why
            for _ in range(60):
                if tap.total >= 20:
                    break
                await asyncio.sleep(0.1)
            await r.disconnect()
        asyncio.run(go())
        assert tap.total >= 20 and tap.counts.get("SLE:0172", 0) >= 20
    finally:
        hub.terminate()


def _fake_main(monkeypatch):
    import types
    sent = []

    class WS:
        async def send_to_user(self, uid, msg): sent.append(msg)
    class KM:
        async def warm_topics(self, *a): return None
    class SM:
        _start_counter_cache = {}
        SESSION_TTL = 60
        async def initialize_counter(self, *a): return None
        def should_process_response_fast(self, *a): return None
        async def end_session(self, *a, **k): return {}
    m = types.ModuleType("main")
    m.websocket_manager, m.kafka_manager, m.session_manager = WS(), KM(), SM()
    m._scn_evidence = types.SimpleNamespace(ACTIVE={})
    monkeypatch.setitem(sys.modules, "main", m)
    return sent


def _cfg(**kw):
    import types
    base = dict(server_ip="127.0.0.1", sender_port=0, receiver_port=0, sender_username="", receiver_username="",
                sender_password_encrypted="", receiver_password_encrypted="")
    base.update(kw)
    return types.SimpleNamespace(**base)


def test_manager_receiver_only_and_sender_only_sessions(monkeypatch):
    import mmtp_manager as MM
    from config import settings
    monkeypatch.setattr(settings, "decrypt_password", lambda v: "pw")
    sent = _fake_main(monkeypatch)
    feed_hub, fport = start_hub("feed", rate=100)
    cons_hub, cport = start_hub("consume")
    try:
        async def go():
            mgr = MM.MMTPManager()
            async def _cfgget(k): return {"MMTP_WINDOW_SIZE": "50", "MMTP_START_WITH_NEXT_MESSAGE": "false", "MMTP_ADMIN_LAYOUTS": ""}.get(k, "")
            import app_config
            monkeypatch.setattr(app_config, "get_config", _cfgget)
            monkeypatch.setattr(MM.app_config_module, "get_config", _cfgget)
            # receiver-only
            await mgr.create_session(1, "rxonly", _cfg(receiver_port=fport, receiver_username="SIMRX", receiver_password_encrypted="x"))
            s = mgr.sessions["1_rxonly"]
            assert not s["sender"] and s["receiver"] and s["feed"] is not None
            for _ in range(60):
                if s["feed"].total >= 10:
                    break
                await asyncio.sleep(0.1)
            assert s["feed"].total >= 10
            assert await mgr.send_raw(1, "rxonly", [(None, "x", "")]) == [(False, "this hub configuration has no sender (receiver-only)")]
            await mgr.disconnect_session(1, "rxonly")
            # sender-only
            await mgr.create_session(2, "txonly", _cfg(sender_port=cport, sender_username="SIMTX", sender_password_encrypted="x"))
            t = mgr.sessions["2_txonly"]
            assert t["sender"] and not t["receiver"] and t["feed"] is None
            for _ in range(60):
                if t["sender"].ready_to_send:
                    break
                await asyncio.sleep(0.1)
            res = await mgr.send_raw(2, "txonly", [({"type": "E0", "fields": {"RouteData": "X"}}, "1" + "0" * 30 + "5J", "")])
            assert res == [(True, "")]
            assert await mgr.send_orders_batch(2, "txonly", ["0000000000000001"], [" " * 16 + "0001"]) is not None
            await mgr.disconnect_session(2, "txonly")
        asyncio.run(go())
    finally:
        feed_hub.terminate(); cons_hub.terminate()
