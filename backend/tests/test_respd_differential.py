"""respd (Go) must be indistinguishable from the in-process state machine: same broadcast list, same stored
records, same counters -- over randomized response sequences including duplicates, rejects, unknown orders and
several responses for one order inside a batch.  Needs a Go toolchain and Redis (TEST_REDIS_URL, db 1)."""
import asyncio, json, os, random, shutil, socket, subprocess, sys, time
import pytest

os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://x:y@127.0.0.1:1/z")
os.environ.setdefault("JWT_SECRET", "x")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
import redis.asyncio as aioredis
import respd_client
from session_manager import TradingSessionManager

U, H = 9, "hub"
SRC = os.path.join(os.path.dirname(__file__), "..", "..", "tools", "respd")


@pytest.fixture(scope="module")
def respd_addr(tmp_path_factory):
    if not shutil.which("go"):
        pytest.skip("no Go toolchain")
    binp = str(tmp_path_factory.mktemp("respd") / "respd")
    r = subprocess.run(["go", "build", "-o", binp, "."], cwd=SRC, capture_output=True, text=True)
    if r.returncode:
        pytest.fail(r.stderr)
    s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
    env = dict(os.environ, RESPD_LISTEN=f"127.0.0.1:{port}", REDIS_ADDR="127.0.0.1:6390", REDIS_DB="1",
               RESPD_METRICS_PORT=str(port + 1))
    p = subprocess.Popen([binp], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(50):
        try:
            socket.create_connection(("127.0.0.1", port), 0.2).close(); break
        except OSError:
            time.sleep(0.1)
    yield f"127.0.0.1:{port}"
    p.terminate()


async def _fresh(n):
    rc = aioredis.from_url(os.environ.get("TEST_REDIS_URL", "redis://127.0.0.1:6390/1"), decode_responses=True)
    await rc.flushdb()
    sm = TradingSessionManager(rc)
    sm._start_counter_cache[f"{U}_{H}"] = 0
    ids = [f"{i:016d}" for i in range(1, n + 1)]
    await sm.store_orders_batch(U, H, [{"order_id": i, "order_data": "RAW" + i + "\"q\"\\ é \n\t \u2028 {[,:]}", "message_type": "0001"} for i in ids])
    return rc, sm, ids


async def _dump(rc, ids):
    recs = {i: json.loads(await rc.get(f"order_data:{U}:{H}:{i}")) for i in ids}
    st = await rc.hgetall(f"session_stats:{U}:{H}")
    # received_at/responded_at are the clock of each call: compare everything else
    for r in recs.values():
        for x in r["responses"]:
            x.pop("received_at")
        r.pop("responded_at"); r.pop("sent_at")
    return recs, {k: int(v) for k, v in st.items()}


def _batches(ids, seed):
    rnd = random.Random(seed)
    types = ["0172", "0105", "0144", "0147", "0182", "0103", "0172", "0105"]
    out = []
    for _ in range(30):
        b = []
        for _ in range(rnd.randint(1, 120)):
            oid = rnd.choice(ids + ["0000000000099999"])          # some orders do not exist
            t = rnd.choice(types)
            b.append((oid, oid + t + "payload-é-\"q\"\\ " + "x" * rnd.randint(0, 50), t))
        out.append(b)
    return out


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_respd_matches_python(respd_addr, seed, monkeypatch):
    async def run(use_go):
        monkeypatch.setattr(respd_client, "_ADDR", respd_addr if use_go else "")
        monkeypatch.setattr(respd_client, "_client", None)
        monkeypatch.setattr(respd_client, "MIN_BATCH", 1)
        rc, sm, ids = await _fresh(40)
        outs = []
        for b in _batches(ids, seed):
            outs.append(await sm.process_responses_batch(U, H, b))
        d = await _dump(rc, ids)
        if use_go:
            assert respd_client.get_client().calls == 30 - sum(1 for b in _batches(ids, seed) if not b)
        await rc.aclose()
        return outs, d
    py = asyncio.run(run(False))
    go = asyncio.run(run(True))
    assert go[0] == py[0], "broadcast lists differ"
    assert go[1][1] == py[1][1], "stats counters differ"
    assert go[1][0] == py[1][0], "stored order records differ"


def test_unavailable_respd_falls_back(monkeypatch):
    async def run():
        monkeypatch.setattr(respd_client, "_ADDR", "127.0.0.1:1")
        monkeypatch.setattr(respd_client, "_client", None)
        monkeypatch.setattr(respd_client, "MIN_BATCH", 1)
        rc, sm, ids = await _fresh(3)
        out = await sm.process_responses_batch(U, H, [(ids[0], ids[0] + "0172" + " " * 20, "0172")])
        assert len(out) == 1
        assert respd_client.get_client().fallbacks == 1
        out = await sm.process_responses_batch(U, H, [(ids[1], ids[1] + "0172" + " " * 20, "0172")])  # breaker open: no 2nd connect
        assert len(out) == 1 and respd_client.get_client().fallbacks == 1
        await rc.aclose()
    asyncio.run(run())
