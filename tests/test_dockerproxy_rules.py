"""The Docker API filter used by the exporter/self-healing: list+inspect allowed, POST restart allowed, everything else 403.
Runs the REAL haproxy against a fake Docker socket (skipped when haproxy is not installed)."""
import os, shutil, socket, subprocess, tempfile, threading, time, http.server, socketserver
import pytest

CFG = os.path.join(os.path.dirname(__file__), "..", "docker", "monitoring", "dockerproxy", "haproxy.cfg")
pytestmark = pytest.mark.skipif(not shutil.which("haproxy"), reason="haproxy not installed")


class _H(http.server.BaseHTTPRequestHandler):
    seen = []
    def _r(self):
        _H.seen.append((self.command, self.path)); self.send_response(204 if self.command == "POST" else 200)
        self.send_header("Content-Length", "2"); self.end_headers()
        if self.command != "POST": self.wfile.write(b"[]")
    do_GET = do_POST = do_DELETE = do_PUT = _r
    def log_message(self, *a): pass


class _U(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True


def _port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


@pytest.fixture(scope="module")
def proxy():
    d = tempfile.mkdtemp(); sock = os.path.join(d, "d.sock")
    srv = _U(sock, _H); threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = _port()
    cfg = open(CFG).read().replace("0.0.0.0:2375", f"127.0.0.1:{port}").replace("$SOCKET_PATH", sock).replace('"${LOG_LEVEL}"', "info")
    cfg = "\n".join(l for l in cfg.splitlines() if "errorfile" not in l) + "\n"
    p = os.path.join(d, "h.cfg"); open(p, "w").write(cfg)
    chk = subprocess.run(["haproxy", "-c", "-f", p], capture_output=True, text=True)
    assert chk.returncode == 0, chk.stderr
    proc = subprocess.Popen(["haproxy", "-db", "-f", p], env={**os.environ, "ALLOW_RESTARTS": "1"}, stderr=subprocess.DEVNULL)
    for _ in range(100):
        try: socket.create_connection(("127.0.0.1", port), 0.1).close(); break
        except OSError: time.sleep(0.05)
    yield port
    proc.terminate(); srv.shutdown()


def _req(port, method, path):
    import http.client
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=5); c.request(method, path); r = c.getresponse(); r.read(); c.close(); return r.status


def test_allowed(proxy):
    assert _req(proxy, "GET", "/containers/json?all=1") == 200
    assert _req(proxy, "GET", "/v1.43/containers/abc123/json") == 200
    assert _req(proxy, "POST", "/containers/abc123/restart?t=20") == 204


def test_everything_else_refused(proxy):
    for m, p in [("POST", "/containers/create"), ("POST", "/containers/abc/exec"), ("POST", "/containers/abc/kill"), ("POST", "/containers/abc/stop"),
                 ("DELETE", "/containers/abc"), ("GET", "/images/json"), ("GET", "/info"), ("POST", "/containers/abc/restart/../exec"),
                 ("GET", "/containers/abc/logs"), ("POST", "/exec/abc/start")]:
        assert _req(proxy, m, p) == 403, (m, p)


def test_binds_ipv4_only():
    """haproxy must not bind IPv6 (:::2375): it exits on hosts with IPv6 disabled and dockerproxy crash-loops."""
    import re
    binds = re.findall(r"^\s*bind\s+(\S+)", open(CFG).read(), re.M)
    assert binds == ["0.0.0.0:2375"], binds
    assert "BIND_CONFIG" not in open(CFG).read().replace("# ", "").split("bind", 1)[1].split("\n", 1)[0]
