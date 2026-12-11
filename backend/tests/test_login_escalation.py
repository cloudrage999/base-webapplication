"""Escalating lockout (10 s, 30 s, 90 s ... capped) and the self-hosted picture captcha."""
import asyncio, os, sys, re
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://x:y@127.0.0.1:1/z")
os.environ.setdefault("JWT_SECRET", "x")
import redis.asyncio as aioredis
import security_utils as su


def test_lockout_triples_on_repeat_and_resets_on_success():
    async def go():
        r = aioredis.from_url(os.environ.get("TEST_REDIS_URL", "redis://127.0.0.1:6390/1"), decode_responses=True)
        await r.flushdb()
        waits = []
        for _ in range(4):
            for _i in range(3):
                await su.register_failed_login(r, "u|1.2.3.4")
            waits.append(await r.ttl("login_locked:u|1.2.3.4"))
            await r.delete("login_locked:u|1.2.3.4")           # simulate the wait passing
        assert waits[0] <= 10 and 20 < waits[1] <= 30 and 80 < waits[2] <= 90 and 200 < waits[3] <= 270, waits
        await su.reset_login_attempts(r, "u|1.2.3.4")
        for _i in range(3):
            await su.register_failed_login(r, "u|1.2.3.4")
        assert await r.ttl("login_locked:u|1.2.3.4") <= 10     # a successful login forgives the history
        await r.aclose()
    asyncio.run(go())


def test_picture_captcha_never_sends_the_code_and_is_one_shot_bound_and_limited():
    import base64
    import captcha_image as C

    async def go():
        r = aioredis.from_url(os.environ.get("TEST_REDIS_URL", "redis://127.0.0.1:6390/1"), decode_responses=True)
        await r.flushdb()
        cid, img = await su.generate_simple_captcha(r, "10.0.0.1")
        assert img.startswith("data:image/png;base64,")
        png = base64.b64decode(img.split(",", 1)[1])
        stored = await r.get(f"simple_captcha:{cid}")
        assert png[:8] == b"\x89PNG\r\n\x1a\n" and b"<svg" not in png                        # pixels only: no shapes to parse
        assert len(stored.split("|")[1]) == 64                                                  # only a digest is kept

        await r.flushdb()                                                                       # now with a known code
        orig = C.new_code
        C.new_code = lambda: "AC34K"
        try:
            cid, _img = await su.generate_simple_captcha(r, "10.0.0.1")
            assert not await su.verify_simple_captcha(r, cid, "ac34k", "10.0.0.2")             # another address cannot use it
            cid, _img = await su.generate_simple_captcha(r, "10.0.0.1")
            assert await su.verify_simple_captcha(r, cid, " ac3 4k ", "10.0.0.1")               # case and spaces do not matter
            assert not await su.verify_simple_captcha(r, cid, "AC34K", "10.0.0.1")              # one shot: never twice
            cid, _img = await su.generate_simple_captcha(r, "10.0.0.1")
            res = await asyncio.gather(*[su.verify_simple_captcha(r, cid, "AC34K", "10.0.0.1") for _ in range(8)])
            assert sum(res) == 1                                                                # parallel replays: exactly one wins
            cid, _img = await su.generate_simple_captcha(r, "10.0.0.1")
            assert not await su.verify_simple_captcha(r, cid, "AC34X", "10.0.0.1")
            assert not await su.verify_simple_captcha(r, "x" * 200, "AC34K", "10.0.0.1")
        finally:
            C.new_code = orig
        await r.flushdb()
        for _ in range(su.CAPTCHA_ISSUE_PER_MINUTE):
            await su.generate_simple_captcha(r, "10.0.0.7")
        try:
            await su.generate_simple_captcha(r, "10.0.0.7")
            raise AssertionError("not limited")
        except su.CaptchaRateLimited:
            pass
        await r.aclose()
    asyncio.run(go())


def test_pictures_differ_every_time_and_cover_the_alphabet():
    import struct, zlib
    import captcha_image as C
    assert C.render("AC34K") != C.render("AC34K")
    for ch in C.ALPHABET:
        png = C.render(ch * C.LENGTH)
        assert png[:8] == b"\x89PNG\r\n\x1a\n"
        w, h = struct.unpack(">II", png[16:24])
        assert (w, h) == (C.WIDTH * C.SCALE, C.HEIGHT * C.SCALE)
        idat = png[33 + 8:-12]                                     # IHDR is 25 bytes, then the IDAT chunk
        raw = zlib.decompress(idat)
        assert len(raw) == h * (1 + w * 3)                         # a complete RGB picture
        assert ch.encode() * C.LENGTH not in png                   # the code is not in the file
    assert len({C.new_code() for _ in range(200)}) > 190
