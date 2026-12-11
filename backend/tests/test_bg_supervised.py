import asyncio, sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
import bg


def test_restarts_after_crash_and_stops_on_return():
    async def go():
        calls = {"n": 0}

        async def flaky():
            calls["n"] += 1
            if calls["n"] < 3:
                raise RuntimeError("boom")
        orig = asyncio.sleep
        async def fast(d, *a, **k):
            await orig(0)
        asyncio.sleep = fast
        try:
            t = bg.supervised("t1", flaky)
            await t
        finally:
            asyncio.sleep = orig
        assert calls["n"] == 3 and t.done() and not bg.status()["t1"]
    asyncio.run(go())
