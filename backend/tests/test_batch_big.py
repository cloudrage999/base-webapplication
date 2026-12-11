"""Very large order files: compressed chunk storage, raw-body ingest, server-side re-stamp (real Redis)."""
import asyncio, os, sys, re
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://x:x@127.0.0.1/x")
os.environ.setdefault("JWT_SECRET", "x" * 40)
from cryptography.fernet import Fernet
os.environ.setdefault("ENCRYPTION_KEY", Fernet.generate_key().decode())
os.environ.setdefault("ENVIRONMENT", "development")
import pytest
import redis.asyncio as redis
from session_manager import TradingSessionManager


def order(i, typ="0001", extra=0):
    admin = ("M0" + f"{i:06d}").ljust(362)
    body = (" " * 16 + typ).ljust(20)            # message type sits at offset 16..20 of the body
    body = body + "20200101" + "x" * (176 - 28) + "20200101000000" + "y" * (260 - 190) + ("z" * 14) + "q" * 60 + "w" * extra
    return admin + body


async def _mk():
    r = redis.Redis(port=6390, decode_responses=True)
    await r.flushdb()
    return r, TradingSessionManager(r)


def test_compressed_chunks_roundtrip_and_save_memory():
    async def go():
        r, sm = await _mk()
        sm.BATCH_CHUNK = 500
        lines = [order(i) for i in range(2000)]
        await sm.store_batch_file(1, "h", "f.txt", lines)
        assert (await sm.get_batch_meta(1, "h"))["zlib"] == 1
        raw = await r.get("batch_file:1:h:c0")
        assert raw.startswith("Z1:") and len(raw) < sum(map(len, lines[:500])) / 4        # at least 4x smaller than the plain text
        assert await sm.get_batch_slice(1, "h", 495, 12) == lines[495:507]                # across a chunk border
        assert (await sm.get_batch_file(1, "h"))["orders"] == lines
        # tiny chunks stay plain; a plain line that happens to start with the marker is still safe
        await sm.store_batch_file(1, "t", "t.txt", ["Z1:abc", "b"])
        assert await sm.get_batch_slice(1, "t", 0, 5) == ["Z1:abc", "b"]
        # a file written by the previous release (plain text chunks) is still readable
        await r.set("batch_file:1:old:c0", "a\nb\nc")
        await r.set("batch_file:1:old", '{"filename":"o","total_orders":3,"chunks":1,"chunk_size":5000,"current_index":0,"layout":2}')
        assert await sm.get_batch_slice(1, "old", 1, 5) == ["b", "c"]
        await r.aclose()
    asyncio.run(go())


def test_restamp_in_place_matches_browser_rules():
    async def go():
        r, sm = await _mk()
        sm.BATCH_CHUNK = 3
        lines = [order(0), order(1, "0002"), order(2, "0105"), order(3, extra=0), "short line", order(4)]
        await sm.store_batch_file(1, "h", "f.txt", lines)
        seen = []
        res = await sm.restamp_batch(1, "h", "20261028", "20261028093000", lambda d, t: seen.append((d, t)))
        assert res["patched"] == 4 and res["skipped"] == 2 and res["total"] == 6
        assert seen[-1] == (2, 2)
        out = (await sm.get_batch_file(1, "h"))["orders"]
        for i in (0, 1, 3, 5):
            assert out[i][382:390] == "20261028" and out[i][538:552] == "20261028093000" and len(out[i]) == len(lines[i])
            assert out[i][:382] == lines[i][:382]
        assert out[2] == lines[2] and out[4] == "short line"
        with pytest.raises(ValueError):
            await sm.restamp_batch(1, "nope", "20261028", "20261028093000")
        await r.aclose()
    asyncio.run(go())


def test_raw_ingest_streaming_crlf_and_blank_lines_and_cleanup(monkeypatch):
    import main
    from fastapi import HTTPException

    async def go():
        r, sm = await _mk()
        sm.BATCH_CHUNK = 4
        monkeypatch.setattr(main, "session_manager", sm)
        lines = [order(i) for i in range(11)]
        body = ("\r\n".join(lines) + "\r\n\r\n").encode()
        async def blocks():                                  # awkward block sizes: split inside lines and inside \r\n
            for i in range(0, len(body), 1001):
                yield body[i:i + 1001]
        res = await main._ingest_batch(7, "hub", "big.txt", blocks())
        assert res["total_orders"] == 11 and res["bytes"] == len(body)
        assert await sm.get_batch_slice(7, "hub", 0, 100) == lines
        # too big: refused, and no chunk keys are left behind
        monkeypatch.setattr(main, "BATCH_MAX_BYTES", 3000)
        async def blocks2():
            yield body
        with pytest.raises(HTTPException) as e:
            await main._ingest_batch(8, "hub", "x", blocks2())
        assert e.value.status_code == 413
        assert await r.keys("batch_file:8:hub*") == []
        await r.aclose()
    asyncio.run(go())
