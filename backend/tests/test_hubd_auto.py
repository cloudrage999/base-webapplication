"""hubd on by default: new sessions use it only while it answers, otherwise the in-process Python sessions."""
import asyncio, os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
from mmtp_service import hubd_client as H


def _reset():
    H._health.update(ok=None, at=0.0)
    H._client = None


def test_off_values_disable_and_a_dead_hubd_means_in_process(monkeypatch):
    for v in ("off", "OFF", "0", "none", ""):
        monkeypatch.setenv("HUBD_URL", v)
        assert not H.enabled()
    monkeypatch.setenv("HUBD_URL", "http://127.0.0.1:9")          # nothing listens there
    monkeypatch.delenv("HUBD_TOKEN_FILE", raising=False)
    _reset()

    async def go():
        t = asyncio.get_running_loop().time()
        assert H.enabled() and not await H.available()
        assert asyncio.get_running_loop().time() - t < 3            # the connect path is never held up long
        t = asyncio.get_running_loop().time()
        assert not await H.available()                                # cached: no second probe
        assert asyncio.get_running_loop().time() - t < 0.05
    asyncio.run(go())
    _reset()


def test_a_live_hubd_is_used(monkeypatch):
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    class Ok(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200 if self.path == "/healthz" else 404); self.end_headers(); self.wfile.write(b'{"ok":true}')

        def log_message(self, *a):
            pass
    srv = HTTPServer(("127.0.0.1", 0), Ok)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setenv("HUBD_URL", f"http://127.0.0.1:{srv.server_address[1]}")
    monkeypatch.delenv("HUBD_TOKEN_FILE", raising=False)
    _reset()
    try:
        assert asyncio.run(H.available())
    finally:
        srv.shutdown()
        _reset()
