"""End-to-end hubd -> respd push: Python HubdReceiver <-> real hubd <-> real respd <-> redis, hub = hubsim.

Skipped unless /tmp/hubd, /tmp/hubsim, /tmp/respd exist and redis answers on 6390
(cd tools/hubd && go build -o /tmp/hubd . && go build -o /tmp/hubsim ./cmd/hubsim; cd ../respd && go build -o /tmp/respd .)."""
import asyncio, json, os, socket, subprocess, sys, time
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
os.environ.setdefault("ENVIRONMENT", "development")
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://x:y@127.0.0.1:1/z")
BIN = {n: os.environ.get(n.upper() + "_BIN", f"/tmp/{n}") for n in ("hubd", "hubsim", "respd")}


def _redis():
    try:
        import redis
        r = redis.Redis(port=6390); r.ping(); return r
    except Exception:
        return None


pytestmark = pytest.mark.skipif(not all(os.path.exists(p) for p in BIN.values()) or _redis() is None,
                                reason="hubd/hubsim/respd binaries or redis:6390 missing")


def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


def wait_port(p):
    for _ in range(100):
        try:
            socket.create_connection(("127.0.0.1", p), 0.1).close(); return
        except OSError:
            time.sleep(0.05)
    raise RuntimeError("port never opened")


def test_push_applies_in_redis_and_forwards_only_new_orders():
    r = _redis()
    prefix, stats = "order_data:91:hX:", "session_stats:91:hX"
    r.delete(stats)
    for i in range(1, 31):
        r.set(f"{prefix}{i:016d}", json.dumps({"status": "pending", "counted_types": [], "responses": []}))
    procs = []
    try:
        pr = free_port(); hub = subprocess.Popen([BIN["hubsim"], "-mode", "feed", "-addr", f"127.0.0.1:{pr}", "-rate", "200"], stdout=subprocess.PIPE, text=True)
        procs.append(hub); hub.stdout.readline()
        rp = free_port()
        procs.append(subprocess.Popen([BIN["respd"]], env={**os.environ, "REDIS_ADDR": "127.0.0.1:6390", "RESPD_LISTEN": f"127.0.0.1:{rp}",
                                                              "RESPD_METRICS_PORT": str(free_port())}, stderr=subprocess.DEVNULL))
        hp = free_port()
        procs.append(subprocess.Popen([BIN["hubd"]], env={**os.environ, "HUBD_LISTEN": f"127.0.0.1:{hp}", "HUBD_TOKEN": "tok",
                                                             "RESPD_ADDR": f"127.0.0.1:{rp}"}, stderr=subprocess.DEVNULL))
        wait_port(rp); wait_port(hp)
        os.environ["HUBD_URL"] = f"http://127.0.0.1:{hp}"; os.environ["HUBD_TOKEN"] = "tok"
        from mmtp_service import hubd_client
        hubd_client._client = None
        raw, done = [], []

        async def go():
            rcv = hubd_client.HubdReceiver(
                "127.0.0.1", pr, "RCV", "pw", on_message_callback=lambda *a: raw.append(a),
                session_id="91_hX_receiver", owner="user_91",
                push_provider=lambda: {"prefix": prefix, "stats": stats, "ttl": 600, "start_counter": 5},
                on_processed=lambda *a: done.append(a))
            assert await rcv.connect()
            for _ in range(100):
                if len(done) >= 20:
                    break
                await asyncio.sleep(0.1)
            await rcv.disconnect()
            return rcv
        rcv = asyncio.run(go())
        assert rcv.push_active
        assert len(done) >= 20
        # hubsim sends 0172 for ids 1,2,3,... ; ids < 5 are backlog (gated by hubd), ids 5.. are accepted
        ids = [int(d[0]) for d in done if int(d[0]) <= 30]
        assert ids and min(ids) >= 5
        for i in set(ids):
            rec = json.loads(r.get(f"{prefix}{i:016d}"))
            assert rec["status"] == "accepted" and rec["counted_types"] == ["0172"], (i, rec)
        for i in (1, 2, 3, 4):
            assert json.loads(r.get(f"{prefix}{i:016d}"))["status"] == "pending"
        assert int(r.hget(stats, "accepted") or 0) >= len(set(ids))
        # the early responses (before the config was pushed) may have come raw; none of them may be lost
        for oid, _, mt in raw:
            assert mt == "0172"
    finally:
        for p in reversed(procs):   # hubd first: it logs out of the hub gracefully, so the hub must still be up
            p.terminate()
            try:
                p.wait(10)
            except subprocess.TimeoutExpired:
                p.kill()
        hubd_client._client = None
