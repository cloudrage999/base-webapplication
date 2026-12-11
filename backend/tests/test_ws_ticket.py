"""One-time WebSocket tickets: single use, short life, same nginx routing prefix as the session token."""
import asyncio, os, re, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
import redis.asyncio as aioredis
import ws_ticket


def run(c): return asyncio.new_event_loop().run_until_complete(c)


async def _r():
    r = aioredis.from_url("redis://127.0.0.1:6390/9", decode_responses=True)
    await r.flushdb()
    return r


def test_ticket_is_single_use_and_keeps_routing_prefix():
    async def go():
        r = await _r()
        tok = "3.42.abcDEF_-123456"
        t = await ws_ticket.issue(r, tok, '{"user_id": 42, "username": "ann", "role": "user"}')
        assert t and t.startswith("3.42.") and t != tok
        # nginx's slot/route maps must still match a ticket exactly as they match a token
        assert re.match(r"^(?P<ws>[1-4])\.\d+\.[A-Za-z0-9_-]+$", t)
        assert (await ws_ticket.redeem(r, t))["user_id"] == 42
        assert await ws_ticket.redeem(r, t) is None            # second use: dead
        assert await ws_ticket.redeem(r, "3.42.nonsense") is None
    run(go())


def test_ticket_expires_and_racing_redeems_have_one_winner():
    async def go():
        r = await _r()
        t = await ws_ticket.issue(r, "7.1.zzzzzzzzzzzz", '{"user_id": 1}')
        assert 0 < await r.ttl("wsticket:" + t) <= ws_ticket.TTL
        got = await asyncio.gather(*(ws_ticket.redeem(r, t) for _ in range(20)))
        assert sum(1 for g in got if g) == 1
        t2 = await ws_ticket.issue(r, "7.1.zzzzzzzzzzzz", '{"user_id": 1}')
        await r.expire("wsticket:" + t2, 1); await asyncio.sleep(1.2)
        assert await ws_ticket.redeem(r, t2) is None
    run(go())


def test_legacy_and_dotless_tokens():
    assert ws_ticket.ticket_for("42.rand").startswith("42.")      # legacy "<uid>.<random>"
    assert ws_ticket.ticket_for("nodots") is None                  # caller falls back to the token form
