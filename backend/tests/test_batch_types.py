"""Message types of a stored file: counted at upload, selected later, only the selected lines are sliced / counted (real Redis)."""
import asyncio, os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://x:x@127.0.0.1/x")
os.environ.setdefault("JWT_SECRET", "x" * 40)
from cryptography.fernet import Fernet
os.environ.setdefault("ENCRYPTION_KEY", Fernet.generate_key().decode())
os.environ.setdefault("ENVIRONMENT", "development")
import numpy as np
import redis.asyncio as redis
import msgindex as X
import rlc_message_parser as R
from scenarios.fakehub import make_order_0001
from scenarios.fields import build
from session_manager import TradingSessionManager

PORT = int(os.getenv("TEST_REDIS_PORT", "6391"))
ADMIN = " " * 362


def sle_order(i):
    return ADMIN + make_order_0001(f"ORD{i:013d}", qty=100 + i)


def sle_ack(i, hhmmss):
    return ADMIN + build("0172", {"LRfIntAdfMsg": f"ORD{i:013d}", "CFon": "0172", "DSaiOM": "20261115", "HMsgRepoN": hhmmss}, 289)


def rlc(code, hhmmss, ms="000"):
    return ADMIN + R.build_message(code, {"YMsgRLC": code, "HEvenRLC": hhmmss, "ZMlsHEvenRLC": ms})


def make_file():
    """order, ack, RLC trade, order, RLC price, ... in time order across midnight is NOT included (kept separate below)."""
    L, kinds = [], []
    t = 9 * 3600
    for i in range(1, 41):
        hh = lambda s: f"{s // 3600:02d}{s % 3600 // 60:02d}{s % 60:02d}"
        L += [rlc("03", hh(t), "100"), sle_order(i), sle_ack(i, hh(t + 1)), rlc("02", hh(t + 1), "500"), "garbage line"]
        kinds += ["RLC03", "SLE0001", "SLE0172", "RLC02", "?"]
        t += 7 if i % 10 else 600           # a long pause every 10 orders
    return L, kinds


async def _mk():
    r = redis.Redis(port=PORT, decode_responses=True)
    await r.flushdb()
    return r, TradingSessionManager(r)


async def store(sm, lines, user=1, hub="h"):
    """what main._ingest_batch does, in miniature"""
    cs = sm.BATCH_CHUNK
    lay = X.detect_layout(lines[:600])
    table = X.TypeTable(); table.unknown = 0
    await sm.begin_batch_file(user, hub)
    ids, ts = X.process_block(lines, lay, table)
    n = 0
    for i in range(0, len(lines), cs):
        await sm.append_batch_chunk(user, hub, n, lines[i:i + cs], sm.pack_aux(ids[i:i + cs], ts[i:i + cs])); n += 1
    await sm.finish_batch_file(user, hub, "f.txt", len(lines), n, 0, {"typed": 1, "types": table.items, "unknown": table.unknown, "vlayout": lay.doc()})


def test_counts_selection_slice_and_times():
    async def go():
        r, sm = await _mk()
        sm.BATCH_CHUNK = 7
        lines, kinds = make_file()
        await store(sm, lines)
        info = await sm.batch_types(1, "h")
        by = {(t["family"], t["code"]): t for t in info["types"]}
        assert by[("SLE", "0001")]["count"] == 40 and by[("SLE", "0172")]["count"] == 40 and by[("RLC", "03")]["count"] == 40
        assert info["types"][-1]["code"] == "?" and info["types"][-1]["count"] == 40
        assert by[("SLE", "0001")]["checked"] and not by[("RLC", "03")]["checked"]          # orders are pre-selected, nothing else
        res = await sm.select_batch_types(1, "h", [by[("SLE", "0001")]["id"]])
        assert res["selected"] == 40 and res["applied"] and res["timed"]
        meta = await sm.get_batch_meta(1, "h")
        assert meta["total_orders"] == 40 and meta["raw_total"] == len(lines)
        got = await sm.get_batch_slice(1, "h", 0, 100)
        assert got == [l for l, k in zip(lines, kinds) if k == "SLE0001"]
        assert await sm.get_batch_slice(1, "h", 9, 3) == got[9:12]                       # across a chunk border
        # times: orders take the time of the nearest earlier timed line (the RLC before each); pauses of 600 s every 10 orders
        rel = np.frombuffer(await (await _bin(sm)).get(sm._bk(1, "h", ":selt")), "<u4")
        assert len(rel) == 40 and rel[0] == 0 and (np.diff(rel.astype(np.int64)) >= 0).all()
        assert rel[10] - rel[9] >= 600_000 - 10 and rel[1] - rel[0] == 7000
        # index bookkeeping keeps working on the selected view, and the file itself is untouched
        await sm.update_batch_index(1, "h", 5)
        assert (await sm.get_batch_meta(1, "h"))["total_orders"] == 40
        await sm.select_batch_types(1, "h", None)
        assert (await sm.get_batch_meta(1, "h"))["total_orders"] == len(lines)
        assert await sm.get_batch_slice(1, "h", 0, 5) == lines[:5]
        # several types
        res = await sm.select_batch_types(1, "h", [by[("SLE", "0001")]["id"], by[("RLC", "02")]["id"]])
        assert res["selected"] == 80
        await sm.clear_batch_file(1, "h")
        assert await r.keys("batch_file:1:h*") == []
        await r.aclose()
    asyncio.run(go())


async def _bin(sm):
    from order_store import _binary
    return _binary(sm.redis)


def test_midnight_and_stamp_layout():
    t = np.array([86_399_000, 86_399_500, 100, 200, X.NONE_T, 300], np.uint32)
    out, carry = X.day_unwrap(t, (-1, 0))
    assert list(out) == [86_399_000, 86_399_500, 86_400_100, 86_400_200, -1, 86_400_300] and carry == (300, 1)
    f, last = X.fill_forward(out, -1)
    assert list(f) == [86_399_000, 86_399_500, 86_400_100, 86_400_200, 86_400_200, 86_400_300]
    lines = [f"09:00:0{i}.250 IN  " + ADMIN + make_order_0001(f"ORD{i:013d}") for i in range(1, 9)]
    lay = X.detect_layout(lines)
    assert lay.stamp == (0, 12) and lay.offs[0] == 17 + 362
    tb = X.TypeTable(); tb.unknown = 0
    ids, ts = X.process_block(lines, lay, tb)
    assert list(ts[:2]) == [32_401_250, 32_402_250] and tb.items[0]["count"] == 8
