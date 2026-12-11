"""One subscription (server + port + login) = one user at a time; the newer user wins and the older one is told why."""
import asyncio, os, sys, types
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://x:y@127.0.0.1:1/z")
os.environ.setdefault("JWT_SECRET", "x")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
import fakeredis.aioredis as fr
import auth
import mmtp_manager as MM


def cfg(ip="10.0.0.1", sp=5001, su="SUB1", rp=5002, ru="SUB1R"):
    return types.SimpleNamespace(server_ip=ip, sender_port=sp, sender_username=su, receiver_port=rp, receiver_username=ru)


def test_keys_follow_port_and_login_case_insensitively():
    a, b = set(MM.MMTPManager._sub_keys(cfg())), set(MM.MMTPManager._sub_keys(cfg(su="sub1", ru="OTHER")))
    assert a & b                                                     # same sender login on the same port collides, even if the receiver differs
    assert not a & set(MM.MMTPManager._sub_keys(cfg(su="X", ru="Y")))
    assert not a & set(MM.MMTPManager._sub_keys(cfg(ip="10.0.0.2")))  # other hub server
    assert len(MM.MMTPManager._sub_keys(cfg(rp=0, ru=""))) == 1      # sender-only hub


def test_second_user_displaces_first_across_processes_and_release_frees_it(monkeypatch):
    async def go():
        r = fr.FakeRedis(decode_responses=True)
        monkeypatch.setattr(auth, "ctl", lambda: r)
        sent, ended = [], []
        monkeypatch.setattr(MM, "_main", types.SimpleNamespace(
            websocket_manager=types.SimpleNamespace(send_to_user=lambda uid, m: _rec(sent, uid, m)),
            session_manager=types.SimpleNamespace(end_session=lambda u, h, reason="": _rec(ended, u, h))))
        old_proc, new_proc = MM.MMTPManager(), MM.MMTPManager()
        old_proc._INSTANCE, new_proc._INSTANCE = "backend-A", "backend-B"
        old_proc.sessions["1_H"] = {"user_id": 1, "hub_name": "H", "config": cfg(), "sender": None, "receiver": None}
        keys = MM.MMTPManager._sub_keys(cfg())
        await old_proc._claim_subs(1, "H", keys, "alice", "10.0.0.1")
        await asyncio.sleep(0.2)                                     # let the listener subscribe
        await new_proc._claim_subs(2, "H2", keys, "bob", "10.0.0.1")   # another backend, same subscription
        for _ in range(40):
            if "1_H" not in old_proc.sessions:
                break
            await asyncio.sleep(0.05)
        assert "1_H" not in old_proc.sessions
        assert any(uid == 1 and m.get("reason") == "hub_takeover" and "bob" in m["message"] for uid, m in sent)
        assert await r.get(keys[0]) == "backend-B|2|H2"              # bob holds it now
        await old_proc._release_subs(1, "H", keys)                  # alice's late release must not free bob's claim
        assert await r.get(keys[0]) == "backend-B|2|H2"
        await new_proc._release_subs(2, "H2", keys)
        assert await r.get(keys[0]) is None
        for p in (old_proc, new_proc):
            if p._listener:
                p._listener.cancel()
    asyncio.run(go())


async def _rec(lst, *a):
    lst.append(a if len(a) != 2 or not isinstance(a[1], dict) else a)
    return True
