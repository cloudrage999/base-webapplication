"""Hub metrics endpoint (replaces the Hub Lab runs API: runs/replay now live in Design Scenarios)."""
import os, sys, asyncio
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://x:x@127.0.0.1/x")
os.environ.setdefault("JWT_SECRET", "x" * 40)
from cryptography.fernet import Fernet
os.environ.setdefault("ENCRYPTION_KEY", Fernet.generate_key().decode())
os.environ.setdefault("ENVIRONMENT", "development")
import pytest
import main, lab


def test_hubmetrics_live_series_and_reset():
    u = {"user_id": 9101}
    acc = lab.accumulator(9101)
    acc.reset()
    acc.on_sent([f"{i:016d}" for i in range(50)], 1_000_000_000)
    for i in range(50):
        acc.on_response(f"{i:016d}", "0172", "", 1_003_000_000)
    out = asyncio.run(main.hubmetrics_live(0, u))
    assert out["metrics"]["received"] == 50
    assert out["metrics"]["latency_ms"]["accepted"]["p50"] == pytest.approx(3.0, rel=.03)
    assert sum(b["recv"] for b in out["series"]) >= 50 and out["series"][-1]["p50"] == pytest.approx(3.0, rel=.03)
    assert asyncio.run(main.hubmetrics_live(out["now"] + 5, u))["series"] == []
    asyncio.run(main.hubmetrics_reset(u))
    assert asyncio.run(main.hubmetrics_live(0, u))["metrics"]["received"] == 0
