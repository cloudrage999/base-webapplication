"""scenario_ci.py against a stub server: exit codes and JUnit output."""
import json, os, sys, threading
from http.server import BaseHTTPRequestHandler, HTTPServer
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import scenario_ci


def _serve(results):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a): pass
        def _j(self, o, code=200):
            b = json.dumps(o).encode(); self.send_response(code); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
        def do_POST(self):
            self.rfile.read(int(self.headers.get("Content-Length", 0)))
            self._j({"access_token": "t"} if "login" in self.path else {"id": 7})
        def do_GET(self):
            if self.path.endswith("/groups"): self._j({"groups": [{"id": 3, "name": "nightly"}]})
            else: self._j({"status": "done", "suite": results, "results": results})
    s = HTTPServer(("127.0.0.1", 0), H); threading.Thread(target=s.serve_forever, daemon=True).start()
    return s


def run(results, tmp_path, *extra):
    s = _serve(results)
    os.environ["MS_PASSWORD"] = "x"
    try:
        return scenario_ci.main(["--url", f"http://127.0.0.1:{s.server_port}", "--user", "ci", "--junit", str(tmp_path / "j.xml"), *extra])
    finally:
        s.shutdown()


def test_pass_and_fail(tmp_path):
    ok = [{"name": "a", "state": "pass"}, {"name": "b", "state": "no_baseline"}]
    assert run(ok, tmp_path, "--group", "nightly") == 0
    assert 'failures="0"' in (tmp_path / "j.xml").read_text()
    bad = ok + [{"name": "c", "state": "fail", "diff_orders": 2}]
    assert run(bad, tmp_path, "--scenarios", "1,2,3") == 1
    assert 'failures="1"' in (tmp_path / "j.xml").read_text()
    assert run(ok, tmp_path, "--group", "missing") == 2
