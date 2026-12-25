"""Real nginx (the repo's own map/upstream/location text) in front of two tiny backends running the real SlotFailoverMiddleware and
placement against a real Redis: slot 1 is dead, slot 2 alive.  Proves the dead slot's user is moved, writes are never replayed,
a merely restarting slot keeps its user, and the new token then routes straight to the live slot.
Skipped without nginx / uvicorn / Redis."""
import json, os, re, shutil, socket, subprocess, sys, tempfile, textwrap, time
import pytest
import redis as sync_redis

ROOT = os.path.join(os.path.dirname(__file__), "..", "..")
APP = os.path.join(ROOT, "backend", "app")
NGINX = shutil.which("nginx")
pytestmark = pytest.mark.skipif(not NGINX, reason="nginx not installed")


def free():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


def wait(port, n=80):
    for _ in range(n):
        try:
            socket.create_connection(("127.0.0.1", port), 0.2).close(); return
        except OSError:
            time.sleep(0.1)
    raise RuntimeError(f"port {port} never opened")


APP_PY = textwrap.dedent('''
    import os, sys, json
    sys.path.insert(0, %(app)r)
    os.environ.update(DATABASE_URL="postgresql+asyncpg://x:x@127.0.0.1/x", JWT_SECRET="x"*40, ENVIRONMENT="development")
    import redis.asyncio as aioredis, auth
    from fastapi import FastAPI, Request
    from slot_failover import SlotFailoverMiddleware
    auth.redis_client = aioredis.from_url("redis://127.0.0.1:6390/11", decode_responses=True)
    app = FastAPI()
    app.add_middleware(SlotFailoverMiddleware)
    @app.get("/who")
    async def who(request: Request):
        return {"slot": os.environ["BACKEND_SLOT"], "auth": request.headers.get("authorization")}
    @app.post("/write")
    async def write():
        return {"slot": os.environ["BACKEND_SLOT"], "wrote": True}
''')


@pytest.fixture(scope="module")
def stack():
    if not shutil.which("uvicorn") and subprocess.run([sys.executable, "-c", "import uvicorn"], capture_output=True).returncode:
        pytest.skip("uvicorn missing")
    r = sync_redis.Redis(port=6390, db=11, decode_responses=True); r.flushdb()
    tmp = tempfile.mkdtemp()
    open(f"{tmp}/tinyapp.py", "w").write(APP_PY % {"app": APP})
    conf = open(os.path.join(ROOT, "docker", "nginx.conf")).read()
    maps = conf[conf.index("map $http_authorization $bearer_token"):conf.index("limit_req_zone  $binary_remote_addr zone=auth_zone")]
    maps = re.sub(r"server backend_(\d):8000", lambda m: f"server 127.0.0.1:{9100 + int(m.group(1))}", maps)
    loc = conf[conf.index("    location / {\n        set $route_key $bearer_route;"):conf.index("    location /internal/ { return 404; }")]
    port = free()
    ports = {1: free(), 2: free(), 3: free(), 4: free()}       # only slot 2 is ever started: 1, 3, 4 refuse connections
    for n in ports:
        maps = maps.replace(f"127.0.0.1:910{n}", f"127.0.0.1:{ports[n]}")
    ngx = f"pid {tmp}/n.pid; error_log {tmp}/e.log; events {{}} http {{ access_log off;\n{maps}\nserver {{ listen {port};\n{loc}\n}} }}"
    open(f"{tmp}/n.conf", "w").write(ngx)
    ok = subprocess.run([NGINX, "-t", "-c", f"{tmp}/n.conf"], capture_output=True, text=True)
    assert ok.returncode == 0, ok.stderr
    procs = []
    uv = [sys.executable, "-m", "uvicorn", "tinyapp:app", "--host", "127.0.0.1", "--log-level", "warning"]
    p2 = subprocess.Popen(uv + ["--port", str(ports[2])], cwd=tmp, env=dict(os.environ, BACKEND_SLOT="2", PLACEMENT_SLOTS="1,2"), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    procs.append(p2); wait(ports[2])
    procs.append(subprocess.Popen([NGINX, "-c", f"{tmp}/n.conf"]))
    wait(port)
    yield port, r
    for p in procs:
        p.terminate()
    subprocess.run([NGINX, "-c", f"{tmp}/n.conf", "-s", "stop"], capture_output=True)
    shutil.rmtree(tmp, ignore_errors=True)


def req(port, method, token):
    import urllib.request, urllib.error
    rq = urllib.request.Request(f"http://127.0.0.1:{port}/{'who' if method == 'GET' else 'write'}", method=method, data=b"{}" if method == "POST" else None,
                                headers={"Authorization": f"Bearer {token}"})
    try:
        with urllib.request.urlopen(rq, timeout=15) as r:
            return r.status, json.loads(r.read()), r.headers
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}"), e.headers


def test_dead_slot_user_is_moved_to_a_live_slot(stack):
    port, r = stack
    old = "1.5.oldtokenAAAAAAAAAAAA"
    r.set(f"session:{old}", json.dumps({"user_id": 5, "username": "ann", "role": "user"}), ex=3600)
    r.set("placement:hb:2", json.dumps({"sessions": 0, "uids": [], "ws": 0, "lag_ms": 0}), ex=30)      # slot 2 alive, slot 1 has NO heartbeat
    # a write for the dead slot is never replayed elsewhere
    st, body, _ = req(port, "POST", old)
    assert st == 503 and body["code"] == "slot_down"
    # a read is retried once, the session moves, the response carries the new token
    st, body, h = req(port, "GET", old)
    assert st == 200, body
    new = h["X-Session-Token"]
    assert re.match(r"^2\.5\.[A-Za-z0-9_-]+$", new) and body["auth"] == f"Bearer {new}" and body["slot"] == "2"
    assert r.exists(f"session:{new}") and 0 < r.ttl(f"session:{old}") <= 120          # old token only lives a grace period
    # the new token goes straight to slot 2 (no failover header needed), writes work again
    st, body, h = req(port, "GET", new)
    assert st == 200 and "X-Session-Token" not in h and body["slot"] == "2"
    st, body, _ = req(port, "POST", new)
    assert st == 200 and body["wrote"]


def test_a_restarting_slot_keeps_its_user(stack):
    port, r = stack
    tok = "1.6.restartingAAAAAAAA"
    r.set(f"session:{tok}", json.dumps({"user_id": 6, "username": "bob", "role": "user"}), ex=3600)
    r.set("placement:hb:1", json.dumps({"sessions": 1, "uids": [6], "ws": 1, "lag_ms": 0}), ex=30)     # heartbeat still fresh: slot is only restarting
    st, body, h = req(port, "GET", tok)
    assert st == 503 and body["code"] == "slot_down" and "X-Session-Token" not in h
    assert not r.exists(f"session:2.6.{tok.split('.')[-1]}")
    r.delete("placement:hb:1")
