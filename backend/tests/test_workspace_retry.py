"""Team Workspace used to stay disabled until restart when Postgres was not ready at startup."""
import asyncio, sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "app"))
from workspace import wiring, api


def test_setup_failure_is_retried_on_demand(monkeypatch):
    calls = {"n": 0}

    class FakeStore:
        def __init__(self, engine): pass
        async def ensure_schema(self):
            calls["n"] += 1
            if calls["n"] == 1:
                raise RuntimeError("connection refused")

    async def noop_sync_all(): return {}
    monkeypatch.setattr(wiring, "Store", FakeStore)
    monkeypatch.setattr(wiring.defaults, "sync_all", noop_sync_all)
    monkeypatch.setattr(wiring.defaults, "init", lambda e: None)
    monkeypatch.setattr(wiring.chat, "configure", lambda *a, **k: None)
    monkeypatch.setattr(wiring, "store", None); monkeypatch.setattr(api, "_store", None)
    monkeypatch.setattr(wiring, "_retry_at", 0.0); monkeypatch.setattr(wiring, "_retry_lock", None)

    async def go():
        assert await wiring.setup(engine=object()) is None
        assert "connection refused" in wiring.last_error
        st = await wiring.ensure_ready()
        assert st is not None and api._store is st
    asyncio.run(go())
    assert calls["n"] == 2
