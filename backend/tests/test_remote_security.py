"""Remote Access security (infra/remote.py, infra/transport.py):

  4.1  the address the access check vetted is the address connected to: SSH, SFTP and the jump host never resolve the name
       again (DNS rebinding between check and connection), IPv4 and IPv6, every answer of a name must be allowed;
  4.2  an open session whose access cannot be checked (database, DNS or Redis not answering) is NOT taken as allowed: it is
       closed after the grace period, recorded as such; a recovery inside the grace period lets it go on;
  4.3  a session opens only when its opening is recorded (audit_policy strict / durable / best_effort);
  4.4  one permission model for desktops: files into the desktop and the clipboard need their own rights, enforced in the
       gateway parameters and in what the browser may send; downloads, printing and audio input are never offered.
"""
import asyncio
import ipaddress
import os
import sys
import types

import pytest

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
os.environ.setdefault("JWT_SECRET", "x")
os.environ.setdefault("ENVIRONMENT", "development")

from test_infra import _FakeRedis, _FakeWS, _guard_env  # noqa: E402


# ---- 4.1 the vetted address is the one connected to ---------------------------------------------------------------------------
class _DNS:
    """getaddrinfo that answers what the test says, and can change its answer between two lookups (rebinding)."""

    def __init__(self, answers):
        self.answers, self.calls = list(answers), 0

    async def __call__(self, host, port, type=0, **kw):  # noqa: A002 - asyncio's signature
        self.calls += 1
        ans = self.answers[min(self.calls, len(self.answers)) - 1]
        if ans is None:
            raise OSError("no answer")
        return [(2 if ":" not in a else 10, 1, 6, "", (a, port)) for a in ans]


def _env(monkeypatch, servers, networks=(), mine=()):
    from infra import api as A, remote as RM

    class St:
        async def settings(self): return {"allow_terminal": True, "allowed_networks": list(networks)}
        async def server(self, sid): return servers.get(sid)
        async def one(self, q, **k): return {"networks": list(mine)} if "infra_user_policy" in q and mine else None
    monkeypatch.setattr(A, "St", lambda: St())

    async def grant(user, server): return {"protocols": ["ssh", "rdp"], "files": True, "desktop_files": False, "clipboard": False}
    monkeypatch.setattr(RM, "_grant", grant)
    return RM


def _loop_dns(monkeypatch, dns):
    loop = asyncio.new_event_loop()
    monkeypatch.setattr(loop, "getaddrinfo", dns)
    return loop


SRV = {1: {"id": 1, "name": "web-1", "host": "web-1.corp", "port": 22, "enabled": True, "transport": "ssh", "protocols": ["ssh"],
           "username": "ops", "host_key": "SHA256:abc"},
       2: {"id": 2, "name": "jump", "host": "jump.corp", "port": 22, "enabled": True, "transport": "ssh", "host_key": "SHA256:def",
           "username": "ops"}}


def test_the_vetted_address_is_pinned_and_a_rebinding_answer_cannot_redirect(monkeypatch):
    RM = _env(monkeypatch, {1: dict(SRV[1])}, networks=["10.0.0.0/8"])
    dns = _DNS([["10.0.0.5"], ["203.0.113.66"]])           # the second answer would point outside the allowed network
    loop = _loop_dns(monkeypatch, dns)
    srv, _ = loop.run_until_complete(RM._require({"user_id": 5, "role": "user"}, 1, "ssh"))
    assert srv["_addr"] == "10.0.0.5" and dns.calls == 1
    from infra import engine as E
    t = E.target_of(srv)
    assert t.addr == "10.0.0.5" and t.host == "web-1.corp", "connect to the address, keep the name"
    loop.close()


def test_the_ssh_client_connects_to_the_address_not_the_name(monkeypatch):
    """The real SshTransport, with asyncssh's create_connection replaced: what host does it ask for?"""
    from infra import transport as T
    seen = []

    class _Conn:
        def get_extra_info(self, *_): return "SSH-2.0-test"

    async def create_connection(client, host, tunnel=None, **kw):
        seen.append((host, tunnel))
        return _Conn(), None
    fake = types.SimpleNamespace(create_connection=create_connection, SSHClient=object,
                                 import_private_key=lambda *a: None)
    monkeypatch.setattr(T, "_supported", lambda asyncssh, algs: {})
    monkeypatch.setitem(sys.modules, "asyncssh", fake)
    jump = T.Target(host="jump.corp", addr="10.1.0.2", host_key="SHA256:def", password="pw")
    t = T.Target(host="web-1.corp", addr="10.0.0.5", host_key="SHA256:abc", jump=jump, password="pw")
    asyncio.run(T.SshTransport(t).connect())
    assert seen[0][0] == "10.1.0.2", "the jump host is reached on its vetted address"
    assert seen[1][0] == "10.0.0.5" and seen[1][1] is not None, "the target is reached on its vetted address, through the jump host"
    seen.clear()
    asyncio.run(T.SshTransport(T.Target(host="web-1.corp", host_key="SHA256:abc", password="pw")).connect())
    assert seen[0][0] == "web-1.corp", "no vetted address (monitoring collection): the name, as before"


def test_the_jump_host_is_vetted_and_pinned_too(monkeypatch):
    servers = {1: dict(SRV[1], jump_id=2), 2: dict(SRV[2])}
    RM = _env(monkeypatch, servers, networks=["10.0.0.0/8"])
    loop = _loop_dns(monkeypatch, _DNS([["10.0.0.5"], ["10.1.0.2"]]))
    srv, _ = loop.run_until_complete(RM._require({"user_id": 5, "role": "user"}, 1, "ssh"))
    assert srv["_addr"] == "10.0.0.5" and srv["_jump"]["_addr"] == "10.1.0.2"
    from infra import engine as E
    t = E.target_of(srv, srv["_jump"])
    assert t.jump.addr == "10.1.0.2" and t.jump.host == "jump.corp"
    loop.close()

    loop = _loop_dns(monkeypatch, _DNS([["10.0.0.5"], ["192.168.7.7"]]))    # the jump host outside the networks
    with pytest.raises(Exception) as e:
        loop.run_until_complete(RM._require({"user_id": 5, "role": "user"}, 1, "ssh"))
    assert e.value.status_code == 403 and "jump" in e.value.detail
    loop.close()

    servers[2]["enabled"] = False
    loop = _loop_dns(monkeypatch, _DNS([["10.0.0.5"]]))
    with pytest.raises(Exception) as e:
        loop.run_until_complete(RM._require({"user_id": 5, "role": "user"}, 1, "ssh"))
    assert e.value.status_code == 409, "a disabled jump host is not silently skipped"
    loop.close()


def test_every_answer_must_be_allowed_ipv4_and_ipv6(monkeypatch):
    RM = _env(monkeypatch, {1: dict(SRV[1])}, networks=["10.0.0.0/8", "2001:db8:1::/48"])
    user = {"user_id": 5, "role": "user"}
    loop = _loop_dns(monkeypatch, _DNS([["2001:db8:1::10"]]))
    srv, _ = loop.run_until_complete(RM._require(user, 1, "ssh"))
    assert srv["_addr"] == "2001:db8:1::10", "IPv6 only: pinned to the IPv6 address"
    loop.close()
    loop = _loop_dns(monkeypatch, _DNS([["2001:db8:1::10", "10.0.0.7"]]))
    srv, _ = loop.run_until_complete(RM._require(user, 1, "ssh"))
    assert srv["_addr"] == "10.0.0.7", "both allowed: IPv4 first, deterministic"
    loop.close()
    loop = _loop_dns(monkeypatch, _DNS([["10.0.0.7", "2001:db8:ffff::1"]]))
    with pytest.raises(Exception) as e:
        loop.run_until_complete(RM._require(user, 1, "ssh"))
    assert e.value.status_code == 403, "one forbidden answer refuses the whole name (no 'pick the allowed one')"
    loop.close()


def test_per_person_networks_and_unresolvable_names(monkeypatch):
    RM = _env(monkeypatch, {1: dict(SRV[1])}, networks=["10.0.0.0/8"], mine=["10.0.0.0/24"])
    loop = _loop_dns(monkeypatch, _DNS([["10.0.9.9"]]))
    with pytest.raises(Exception) as e:
        loop.run_until_complete(RM._require({"user_id": 5, "role": "user"}, 1, "ssh"))
    assert e.value.status_code == 403 and "your account" in e.value.detail
    loop.close()
    loop = _loop_dns(monkeypatch, _DNS([None]))
    with pytest.raises(Exception) as e:
        loop.run_until_complete(RM._require({"user_id": 5, "role": "user"}, 1, "ssh"))
    assert e.value.status_code == 502 and e.value.headers["X-Error-Code"] == "dns"
    loop.close()


def test_sftp_connections_are_not_shared_across_vetted_addresses(monkeypatch):
    from infra import remote as RM, engine as E
    made = []

    class Tr:
        def __init__(self, addr): self.addr, self.conn = addr, self

        async def connect(self): pass

        async def start_sftp_client(self): return ("sftp", self.addr)

        async def close(self): pass
    monkeypatch.setattr(E, "make_transport", lambda server, jump=None: made.append(server["_addr"]) or Tr(server["_addr"]))
    RM._sftp_pool.clear()
    a = asyncio.run(RM._sftp(dict(SRV[1], _addr="10.0.0.5")))
    b = asyncio.run(RM._sftp(dict(SRV[1], _addr="10.0.0.5")))
    c = asyncio.run(RM._sftp(dict(SRV[1], _addr="10.0.0.6")))
    assert a == b == ("sftp", "10.0.0.5") and c == ("sftp", "10.0.0.6") and made == ["10.0.0.5", "10.0.0.6"]
    RM._drop_sftp(1)
    assert not RM._sftp_pool
    RM._sftp_pool.clear()


def test_dns_change_during_an_open_session_is_recorded_and_the_session_stays_on_its_address(monkeypatch):
    allowed = {"v": True, "server": {"_addr": "10.0.0.8"}}
    RM, r, audits = _guard_env(monkeypatch, allowed)

    async def main():
        t = asyncio.create_task(RM._guarded(_FakeWS(), {"user_id": 5}, {"id": 1, "name": "s", "_addr": "10.0.0.5"}, "ssh",
                                            lambda: asyncio.sleep(0.4)))
        await asyncio.wait_for(t, 2)
    asyncio.run(main())
    assert audits.count("remote_session_dns_changed") == 1, "noted once, not on every check"


# ---- 4.2 fail-closed revalidation -------------------------------------------------------------------------------------------------
def test_a_failing_check_ends_the_session_after_the_grace_period(monkeypatch):
    allowed = {"v": True}
    RM, r, audits = _guard_env(monkeypatch, allowed, settings={"revalidation_grace_s": 0})
    ws = _FakeWS()

    async def main():
        t = asyncio.create_task(RM._guarded(ws, {"user_id": 5}, {"id": 1, "name": "s"}, "ssh", lambda: asyncio.sleep(30)))
        await asyncio.sleep(0.08)
        allowed["v"] = "boom"                                  # the database stops answering
        await asyncio.wait_for(t, 2)
    asyncio.run(main())
    assert "could not be checked" in ws.sent[-1] and "closed for safety" in ws.sent[-1]
    assert "remote_session_check_failed" in audits and "remote_session_ended_unverified" in audits
    assert audits[-1] == "remote_session_close"


def test_a_short_outage_inside_the_grace_period_does_not_end_it(monkeypatch):
    allowed = {"v": True}
    RM, r, audits = _guard_env(monkeypatch, allowed, settings={"revalidation_grace_s": 5})

    async def main():
        t = asyncio.create_task(RM._guarded(_FakeWS(), {"user_id": 5}, {"id": 1, "name": "s"}, "ssh", lambda: asyncio.sleep(0.6)))
        await asyncio.sleep(0.08)
        allowed["v"] = "nodns"                                 # DNS does not answer for a moment
        await asyncio.sleep(0.15)
        allowed["v"] = True
        await asyncio.wait_for(t, 2)
    asyncio.run(main())
    assert "remote_session_check_failed" in audits and "remote_session_check_recovered" in audits
    assert "remote_session_ended_unverified" not in audits and "remote_session_ended" not in audits


def test_a_redis_outage_counts_as_unknown_not_as_allowed(monkeypatch):
    allowed = {"v": True}
    RM, r, audits = _guard_env(monkeypatch, allowed, settings={"revalidation_grace_s": 0})

    async def broken(*a):
        raise ConnectionError("redis down")
    ws = _FakeWS()

    async def main():
        t = asyncio.create_task(RM._guarded(ws, {"user_id": 5}, {"id": 1, "name": "s"}, "ssh", lambda: asyncio.sleep(30)))
        await asyncio.sleep(0.05)
        r.mget = broken                                        # an administrator's End could not be seen any more
        await asyncio.wait_for(t, 2)
    asyncio.run(main())
    assert "session registry (Redis)" in ws.sent[-1] and "remote_session_ended_unverified" in audits


def test_a_refusal_still_ends_the_session_at_once_whatever_the_grace(monkeypatch):
    allowed = {"v": True}
    RM, r, audits = _guard_env(monkeypatch, allowed, settings={"revalidation_grace_s": 300})
    ws = _FakeWS()

    async def main():
        t = asyncio.create_task(RM._guarded(ws, {"user_id": 5}, {"id": 1, "name": "s"}, "ssh", lambda: asyncio.sleep(30)))
        await asyncio.sleep(0.08)
        allowed["v"] = False
        await asyncio.wait_for(t, 1)
    asyncio.run(main())
    assert "You do not have this kind of access" in ws.sent[-1] and "remote_session_ended" in audits


# ---- 4.3 a session that cannot be recorded does not open -------------------------------------------------------------------------
@pytest.mark.parametrize("policy,where,opens", [
    ("durable", "db", True), ("durable", "spool", True), ("durable", "lost", False),
    ("strict", "db", True), ("strict", "spool", False), ("strict", "lost", False),
    ("best_effort", "lost", True),
])
def test_audit_policy_decides_whether_a_session_opens(monkeypatch, policy, where, opens):
    RM, r, audits = _guard_env(monkeypatch, {"v": True}, settings={"audit_policy": policy}, audit_to=where)
    ran = {"n": 0}

    async def run():
        ran["n"] += 1
    ws = _FakeWS()
    asyncio.run(RM._guarded(ws, {"user_id": 5}, {"id": 1, "name": "s"}, "ssh", run))
    assert bool(ran["n"]) is opens
    if not opens:
        assert "could not be recorded" in ws.sent[-1] and "remote_session_refused_unaudited" in audits
        assert RM.LIVE_KEY not in r.h, "a refused session is never registered as live"
    else:
        assert audits[0] == "remote_session_open" and audits[-1] == "remote_session_close"


# ---- 4.4 one permission model for desktops ----------------------------------------------------------------------------------------
def test_capabilities_come_from_the_grant_only():
    from infra import remote as RM
    off = ["ssh", "rdp"]
    assert RM._caps(["rdp"], False, False, False, off)["desktop_files"] is False
    assert RM._caps(["rdp"], False, True, True, off) == {"protocols": ["rdp"], "files": False, "desktop_files": True,
                                                           "clipboard": True, "expires_at": None}
    assert RM._caps(["vnc"], False, True, True, ["vnc"])["desktop_files"] is False, "no session drive on VNC"
    assert RM._caps(["ssh"], True, True, True, off)["clipboard"] is False, "desktop rights mean nothing without a desktop"
    assert RM._caps(["ssh"], True, False, False, ["rdp"]) is None, "nothing the server offers"


def _ins(*a):
    return [str(x) for x in a]


def test_the_browser_cannot_send_files_or_clipboard_without_the_right():
    from infra import remote as RM
    none, both = {}, {"desktop_files": True, "clipboard": True}
    for info, ok in ((none, False), (both, True)):
        streams: set = set()
        assert RM.allowed_from_browser(_ins("file", 3, "application/pdf", "secret.pdf"), info, streams) is ok
        assert RM.allowed_from_browser(_ins("blob", 3, "JVBERi0="), info, streams) is ok, "data of the dropped file"
        assert RM.allowed_from_browser(_ins("end", 3), info, streams) is ok
        assert RM.allowed_from_browser(_ins("clipboard", 4, "text/plain"), info, streams) is ok
        assert RM.allowed_from_browser(_ins("blob", 4, "aGk="), info, streams) is ok
    streams = set()
    assert RM.allowed_from_browser(_ins("blob", 9, "AAAA"), both, streams) is False, "data on a stream that was never opened"
    assert RM.allowed_from_browser(_ins("end", 9), both, streams) is False
    assert RM.allowed_from_browser(_ins("file", 5, "x/y", "a"), both, streams) and RM.allowed_from_browser(_ins("end", 5), both, streams)
    assert RM.allowed_from_browser(_ins("blob", 5, "AAAA"), both, streams) is False, "a closed stream cannot be reused"
    for op in ("select", "connect", "args", "pipe", "argv", "put", "get"):
        assert RM.allowed_from_browser(_ins(op, 1, "x"), both, set()) is False
    assert RM.allowed_from_browser(_ins("key", 65, 1), none, set()) and RM.allowed_from_browser(_ins("mouse", 1, 2, 0), none, set())
    assert RM.allowed_from_browser(_ins("file"), both, set()) is False, "malformed"


def test_gateway_parameters_never_offer_download_printing_or_audio_input(monkeypatch):
    from infra import remote as RM
    import config
    monkeypatch.setattr(config.settings, "decrypt_password", lambda v: v, raising=False)
    srv = {"id": 3, "host": "w", "_addr": "10.0.0.9", "rdp_port": 3389, "username": "u", "secret": "", "rdp_security": "any"}
    full = {"width": 800, "height": 600, "dpi": 96, "user_id": 1, "desktop_files": True, "clipboard": True}
    for info in (full, {k: v for k, v in full.items() if k not in ("desktop_files", "clipboard")}):
        rdp = RM.guac_params(srv, "rdp", info, False)
        assert rdp["disable-download"] == "true" and rdp["enable-printing"] == "false" and rdp["enable-audio-input"] == "false"
        vnc = RM.guac_params(dict(srv, vnc_port=5900), "vnc", info, False)
        assert vnc["enable-sftp"] == "false"
    vnc = RM.guac_params(dict(srv, vnc_port=5900), "vnc", {"width": 8, "height": 6, "dpi": 96, "user_id": 1}, False)
    assert vnc["disable-copy"] == vnc["disable-paste"] == "true"


def test_the_websocket_hands_the_grant_to_the_desktop_session(monkeypatch):
    """remote_ws: the desktop session gets exactly the grant's rights, never more."""
    from infra import remote as RM, api as A
    got = {}

    async def redeem(t, sid): return {"user_id": 5, "username": "dana", "role": "user", "protocol": "rdp", "sid": sid,
                                      "width": 800, "height": 600, "dpi": 96}

    async def require(user, sid, proto): return {"id": sid, "name": "win"}, {"protocols": ["rdp"], "files": False,
                                                                                "desktop_files": False, "clipboard": True}

    async def guarded(ws, user, server, proto, run, *extra):          # products may pass session id, recording, stats
        got["run"] = run

    async def guac(ws, server, user, info):
        got["info"] = dict(info)
    monkeypatch.setattr(RM, "_redeem", redeem)
    monkeypatch.setattr(RM, "_require", require)
    monkeypatch.setattr(RM, "_guarded", guarded)
    monkeypatch.setattr(RM, "guac_session", guac)
    monkeypatch.setattr(A, "_store", object())

    class St:
        async def settings(self): return {"allow_terminal": True, "record_sessions": False}
    monkeypatch.setattr(A, "St", lambda: St())

    class WS:
        async def accept(self): pass

        async def close(self, code=1000): pass
    asyncio.run(RM.remote_ws(WS(), 4, "t"))
    asyncio.run(got["run"]())
    assert got["info"]["desktop_files"] is False and got["info"]["clipboard"] is True


def test_grant_api_stores_desktop_rights_only_where_they_apply(monkeypatch):
    from infra import remote as RM, api as A
    calls = []

    class St:
        async def exec(self, q, **k): calls.append(k)
    monkeypatch.setattr(A, "St", lambda: St())
    monkeypatch.setattr(A, "audit", lambda *a, **k: None)

    async def changed(): pass
    monkeypatch.setattr(A, "access_changed", changed)
    admin = {"user_id": 1, "role": "admin"}
    asyncio.run(RM.put_grant(RM.GrantIn(user_id=5, server_id=2, protocols=["ssh"], files=True, desktop_files=True, clipboard=True), admin))
    assert calls[-1]["df"] is False and calls[-1]["cb"] is False, "no desktop, no desktop rights"
    asyncio.run(RM.put_grant(RM.GrantIn(user_id=5, server_id=2, protocols=["vnc"], desktop_files=True, clipboard=True), admin))
    assert calls[-1]["df"] is False and calls[-1]["cb"] is True, "VNC: clipboard yes, session drive no"
    asyncio.run(RM.put_grant(RM.GrantIn(user_id=5, server_id=2, protocols=["rdp"], desktop_files=True), admin))
    assert calls[-1]["df"] is True and calls[-1]["cb"] is False, "clipboard is off unless asked for (deny by default)"


def test_ipaddress_helper_sorting_is_stable():
    from infra import remote as RM
    nets = RM._nets(["10.0.0.0/8", "2001:db8::/32"])
    assert ipaddress.ip_address("10.1.2.3") in nets[0]
