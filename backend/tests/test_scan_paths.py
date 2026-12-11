"""list_sessions / create_session sweep keep their behaviour with the large SCAN COUNT."""
import os, sys, asyncio, json
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://x:x@127.0.0.1/x")
os.environ.setdefault("JWT_SECRET", "x" * 40)
from cryptography.fernet import Fernet
os.environ.setdefault("ENCRYPTION_KEY", Fernet.generate_key().decode())
import redis.asyncio as aioredis
import session_manager as SM

def test_list_sessions_returns_only_this_users_sessions():
    async def go():
        r = aioredis.Redis(host="127.0.0.1", port=6390, db=9, decode_responses=True)
        await r.flushdb()
        for i in range(2000):                       # unrelated keyspace noise
            await r.set(f"order_data:1:H:{i}", "{}")
        await r.set("trading_session:5:HUB_A", json.dumps({"hub_name": "HUB_A", "user_id": 5}))
        await r.set("trading_session:5:HUB_B", json.dumps({"hub_name": "HUB_B", "user_id": 5}))
        await r.set("trading_session:6:HUB_A", json.dumps({"hub_name": "HUB_A", "user_id": 6}))
        sm = SM.TradingSessionManager(r)
        got = await sm.list_sessions(5)
        assert sorted(s["hub_name"] for s in got) == ["HUB_A", "HUB_B"] and all(s["user_id"] == 5 for s in got)
        assert await sm.list_sessions(99) == []
        await r.flushdb(); await r.aclose()
    asyncio.run(go())
