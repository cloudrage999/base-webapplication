"""End-to-end: generate_orders() through the Redis-Streams distributor and the REAL Go worker must produce exactly the
lines the local Python path produces. Spawns its own redis-server and builds tools/genworker; skipped if either is missing."""
import asyncio, os, shutil, socket, subprocess, sys, time
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
os.environ.setdefault("ENVIRONMENT", "development")
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://x:y@127.0.0.1:1/z")
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
pytestmark = pytest.mark.skipif(not (shutil.which("redis-server") and shutil.which("go")), reason="redis-server or go missing")


def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


class FakeRef:
    async def get_instrument(self, isin):
        return {"min_price": 10, "max_price": 200, "max_qty_buy": 5000, "max_qty_sell": 4000}

    async def search_accounts(self, q, limit=0):
        return []


def spec(count=12500, mode="mixed", pool=None):
    return {"order_mode": mode, "count": count, "instrument": "FR0000120073", "datetime": "2026-10-21T09:30:00",
            "price": {"mode": "manual", "value": 101.25}, "quantity": {"mode": "manual", "value": 250},
            "accounts_pool": pool or ["ABC0000000000001"], "price_decimals": 2, "price_qtick": 0.25,
            "name_prefix": "T", "field_overrides": {"AdonCompOmAplKL_CBIC_CVilMbr": "98"}}


@pytest.fixture()
def stack(tmp_path):
    import redis.asyncio as aredis
    port = free_port()
    rs = subprocess.Popen(["redis-server", "--port", str(port), "--save", "", "--appendonly", "no"], stdout=subprocess.DEVNULL)
    exe = tmp_path / "genworker"
    subprocess.run(["go", "build", "-o", str(exe), "."], cwd=os.path.join(ROOT, "tools", "genworker"), check=True,
                   env=dict(os.environ, CGO_ENABLED="0"))
    spool = tmp_path / "spool"; spool.mkdir()
    for _ in range(100):
        try:
            socket.create_connection(("127.0.0.1", port), 0.1).close(); break
        except OSError:
            time.sleep(0.05)
    wk = subprocess.Popen([str(exe)], env=dict(os.environ, REDIS_ADDR=f"127.0.0.1:{port}", GEN_SPOOL_DIR=str(spool),
                                              GENWORKER_HTTP=f"127.0.0.1:{free_port()}", GENWORKER_CONCURRENCY="2"))
    yield port, str(spool), aredis, wk
    wk.terminate(); rs.terminate(); wk.wait(5); rs.wait(5)


def _run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


def test_go_workers_produce_the_same_lines_as_local_python(stack, monkeypatch):
    port, spool, aredis, wk = stack
    import auth, order_generator as og, gen_dispatch
    monkeypatch.setenv("GEN_SPOOL_DIR", spool)
    monkeypatch.setattr(gen_dispatch, "_alive_cache", (0.0, 0))

    async def go():
        r = aredis.Redis(port=port, decode_responses=True)
        monkeypatch.setattr(auth, "ctl", lambda: r)
        for _ in range(100):                                           # wait for the worker heartbeat
            if await gen_dispatch.live_capacity(r):
                break
            gen_dispatch._alive_cache = (0.0, 0)
            await asyncio.sleep(0.1)
        assert await gen_dispatch.live_capacity(r) >= 1, "worker never reported a heartbeat"
        remote = [0]
        file_chunks = []

        async def fsink(path):
            file_chunks.append(path); remote[0] += 1
            lines = gen_dispatch.read_lines(path); os.unlink(path); sink_lines.extend(lines); return len(lines)

        async def lsink(lines):
            sink_lines.extend(lines)

        for mode in ("buy", "mixed", "cross"):
            sink_lines = []
            await og.generate_orders(spec(mode=mode), FakeRef(), line_sink=lsink, file_sink=fsink)
            via_go = list(sink_lines)
            monkeypatch.setenv("GEN_WORKERS", "off")
            local, _w = await og.generate_orders(spec(mode=mode), FakeRef())
            monkeypatch.delenv("GEN_WORKERS")
            gen_dispatch._alive_cache = (0.0, 0)
            if mode != "mixed":                                        # mixed shuffles sides randomly in both paths
                assert via_go == local, mode
            assert len(via_go) == len(local) == 12500
            assert {len(x) for x in via_go} <= {589, 673}
        # many clients: Go and Python must deal exactly the same client to every order (balanced, same seed), and use every client evenly
        pool = [f"{b}00000000000{i:03d}" for b in ("ABC", "XYZ") for i in range(6)]
        for mode in ("buy", "cross"):
            sink_lines = []
            sp = dict(spec(mode=mode, pool=pool), account_seed=987654321)
            await og.generate_orders(sp, FakeRef(), line_sink=lsink, file_sink=fsink)
            via_go = list(sink_lines)
            monkeypatch.setenv("GEN_WORKERS", "off")
            local, _w = await og.generate_orders(dict(sp), FakeRef())
            monkeypatch.delenv("GEN_WORKERS")
            gen_dispatch._alive_cache = (0.0, 0)
            assert via_go == local, mode
            used = {a: sum(a in ln for ln in local) for a in pool}
            assert max(used.values()) - min(used.values()) <= (2 if mode == "cross" else 1), (mode, used)
        assert remote[0] >= 3, "chunks did not come back from the Go worker"
        left = [f for f in os.listdir(spool)]
        assert left == [], f"spool not cleaned: {left}"
        assert await r.keys("genjob:*") == [] and await r.keys("genq:*") == []
        await r.aclose()

    _run(go())


def test_falls_back_to_local_when_no_worker_is_alive(stack, monkeypatch):
    port, spool, aredis, wk = stack
    import auth, order_generator as og, gen_dispatch
    wk.terminate(); wk.wait(5)
    monkeypatch.setenv("GEN_SPOOL_DIR", spool)

    async def go():
        r = aredis.Redis(port=port, decode_responses=True)
        await r.delete("genworker:hb:" + os.uname().nodename)
        for k in await r.keys("genworker:hb:*"):
            await r.delete(k)
        monkeypatch.setattr(auth, "ctl", lambda: r)
        gen_dispatch._alive_cache = (0.0, 0)
        lines, _ = await og.generate_orders(spec(count=11000, mode="sell"), FakeRef())
        assert len(lines) == 11000
        await r.aclose()

    _run(go())
