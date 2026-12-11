"""Infrastructure Center: parsers (modern and very old kernels), the collection script, algorithm profiles, input validation,
the collector cycle (with a fake transport) and alert hysteresis."""
import asyncio
import os
import subprocess
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
from infra import engine as E  # noqa: E402
from infra import parse as P  # noqa: E402
from infra import script as S  # noqa: E402
from infra import transport as T  # noqa: E402

# ---- old-kernel samples (CentOS 5.11, kernel 2.6.18: no MemAvailable, 8-field /proc/stat, redhat-release) ----------------------
CENTOS5_MEM = """MemTotal:      4040676 kB
MemFree:        512000 kB
Buffers:        100000 kB
Cached:        1500000 kB
SwapCached:          0 kB
Active:        2000000 kB
Inactive:      1000000 kB
SwapTotal:     2096472 kB
SwapFree:      2096472 kB
Dirty:             120 kB
"""
CENTOS5_STAT_A = "cpu  1000 0 500 8000 100 10 20 0\ncpu0 500 0 250 4000 50 5 10 0\ncpu1 500 0 250 4000 50 5 10 0\nctxt 100000\nprocesses 5000\nprocs_running 1\nprocs_blocked 0\n"
CENTOS5_STAT_B = "cpu  1300 0 600 8500 100 10 20 0\ncpu0 650 0 300 4250 50 5 10 0\ncpu1 650 0 300 4250 50 5 10 0\nctxt 101000\nprocesses 5010\nprocs_running 2\nprocs_blocked 0\n"


def test_meminfo_estimates_available_on_old_kernels():
    m = P.meminfo(CENTOS5_MEM)
    assert m["available_estimated"] is True
    assert m["available"] == (512000 + 100000 + 1500000) * 1024
    assert 0 < m["used_pct"] < 100
    assert m["swap_pct"] == 0.0


def test_meminfo_modern_uses_memavailable():
    m = P.meminfo("MemTotal: 1000 kB\nMemFree: 100 kB\nMemAvailable: 600 kB\nBuffers: 0 kB\nCached: 0 kB\nSwapTotal: 0 kB\nSwapFree: 0 kB\n")
    assert m["available"] == 600 * 1024 and m["used_pct"] == 40.0 and not m["available_estimated"]
    assert m["swap_pct"] == 0.0                                 # no swap: 0 %, not a division by zero


def test_cpu_breakdown_from_8_field_stat_and_counter_reset():
    a, _, _ = P.cpu_counters(CENTOS5_STAT_A)
    b, _, _ = P.cpu_counters(CENTOS5_STAT_B)
    br = P.cpu_breakdown(a, b)
    assert br["user"] == 33.33 and br["system"] == 11.11 and br["idle"] == 55.56 and br["busy"] == 44.44
    assert P.cpu_breakdown(b, a) is None                        # a counter that went down (reboot): no value, never negative


def test_os_detection_old_and_new():
    assert P._os('NAME="Ubuntu"\nVERSION_ID="24.04"\n') == ("Ubuntu", "24.04")
    assert P._os("CentOS release 5.11 (Final)") == ("CentOS", "5.11")
    assert P._os("Red Hat Enterprise Linux Server release 6.10 (Santiago)") == ("Red Hat Enterprise Linux Server", "6.10")
    assert P._os("7.11") == ("Debian", "7.11")


def test_process_names_with_spaces_and_parentheses():
    line = "4242 (my (odd) proc) S 1 4242 4242 0 -1 4194560 100 0 0 0 250 50 0 0 20 0 3 0 12345 104857600 2560 18446744073709551615"
    p = P.proc_stats(line)[4242]
    assert p["name"] == "my (odd) proc" and p["ppid"] == 1 and p["ticks"] == 300 and p["threads"] == 3 and p["rss_pages"] == 2560


def test_sampler_process_cpu_and_pid_reuse():
    inv = {"clk_tck": 100, "page_size": 4096, "cpus": 2, "users": {"0": "root"}, "boot_time": 1000}
    sm = P.Sampler()
    mk = lambda ticks, start: {"pstat": f"7 (job) R 1 7 7 0 -1 0 0 0 0 0 {ticks} 0 0 0 20 0 1 0 {start} 1000 10", "powner": "7 0"}  # noqa: E731
    assert sm.processes(mk(100, 50), inv, now=10.0)[0]["cpu"] is None          # first sample: no rate yet
    p = sm.processes(mk(250, 50), inv, now=11.0)[0]                            # 150 ticks in 1 s = 1.5 cores
    assert p["cpu"] == 150.0 and p["cpu_norm"] == 75.0 and p["user"] == "root" and p["rss"] == 40960
    assert sm.processes(mk(10, 999), inv, now=12.0)[0]["cpu"] is None          # same pid, new process: not a negative rate


def test_network_rate_ignores_wrapped_counter():
    hdr = "Inter-|Receive\n face |bytes\n"
    row = lambda rx, tx: f"  eth0: {rx} 10 0 0 0 0 0 0 {tx} 10 0 0 0 0 0 0\n"  # noqa: E731
    sm = P.Sampler()
    base = {"stat": CENTOS5_STAT_A, "mem": CENTOS5_MEM}
    sm.fast({**base, "net": hdr + row(1000, 500)}, {}, now=0.0)
    f = sm.fast({**base, "stat": CENTOS5_STAT_B, "net": hdr + row(3000, 1500)}, {}, now=2.0)
    assert f["net_rx_bps"] == 1000.0 and f["net_tx_bps"] == 500.0 and f["cpu"]["busy"] == 44.44
    f = sm.fast({**base, "net": hdr + row(10, 10)}, {}, now=4.0)                # interface restarted
    assert f["net"][0].get("rx_bps") is None


def test_filesystems_skip_pseudo_and_duplicates():
    mounts = "/dev/sda1 / ext4 rw 0 0\ntmpfs /run tmpfs rw 0 0\n/dev/sda1 /var/lib/docker/x ext4 rw 0 0\n/dev/sr0 /media/cd iso9660 ro 0 0\n"
    df = ("Filesystem 1024-blocks Used Available Capacity Mounted on\n/dev/sda1 1000 900 100 90% /\ntmpfs 10 0 10 0% /run\n"
          "/dev/sda1 1000 900 100 90% /var/lib/docker/x\n/dev/sr0 500 500 0 100% /media/cd\n")
    fs = P.filesystems(mounts, df, "")
    assert [f["mount"] for f in fs] == ["/", "/media/cd"]
    assert fs[0]["used_pct"] == 90.0 and fs[1]["read_only"] is True


def test_listening_ports_and_tcp_states():
    assert P.tcp_states("  12 01\n   3 0A\n   1 06\n") == {"established": 12, "listen": 3, "time_wait": 1}
    ports = P.listening("00000000:0016 0100007F:1538 u00000000:0035")
    assert {"proto": "tcp", "port": 22, "scope": "all"} in ports and {"proto": "tcp", "port": 5432, "scope": "local"} in ports
    assert {"proto": "udp", "port": 53, "scope": "all"} in ports


def test_sysv_and_systemd_services():
    sv = P.services_sysv("crond 0\nhttpd 3\nmysqld 1\n", "crond 0:off 1:off 2:on 3:on\nhttpd 0:off 3:off\n")
    by = {s["name"]: s for s in sv}
    assert by["crond"]["active"] == "active" and by["crond"]["enabled"] == "enabled"
    assert by["httpd"]["active"] == "inactive" and by["mysqld"]["failed"]
    sd = P.services_systemd("ssh.service loaded active running OpenBSD Secure Shell server\nx.service loaded failed failed X\n", "ssh.service enabled enabled\n")
    assert sd[0]["description"].startswith("OpenBSD") and sd[0]["enabled"] == "enabled" and sd[1]["failed"]


# ---- the script itself ---------------------------------------------------------------------------------------------------------
def test_script_is_valid_posix_sh_and_runs_here():
    full = S.build(["inventory", "fast", "procs", "slow", "failed"])
    assert subprocess.run(["sh", "-n", "-c", full]).returncode == 0
    out = subprocess.run(["sh", "-c", full], capture_output=True, text=True, timeout=30).stdout
    sec = S.split(out)
    for k in ("stat", "mem", "load", "net", "disk", "pstat", "df", "host", "clk"):
        assert k in sec, k
    inv = P.inventory(sec)
    assert inv["cpus"] and inv["clk_tck"]


@pytest.mark.parametrize("bad", ["x; rm -rf /", "$(id)", "a b", "", "-rf", "`x`", "a\nb", "a" * 200])
def test_service_names_are_validated(bad):
    with pytest.raises(ValueError):
        S.service_action("systemd", bad, "restart")


def test_actions_and_signals_are_allowlisted():
    with pytest.raises(ValueError):
        S.service_action("systemd", "nginx", "disable")
    with pytest.raises(ValueError):
        S.signal(1, "SEGV")
    with pytest.raises(ValueError):
        S.signal(0, "TERM")
    with pytest.raises(ValueError):
        S.log_tail("relative/path", 10)
    assert "'/var/log/a b'" in S.log_tail("/var/log/a b", 10)      # quoted, never interpreted
    assert "systemctl restart nginx@1.service" in S.service_action("systemd", "nginx@1.service", "restart")


# ---- SSH algorithm profiles ----------------------------------------------------------------------------------------------------
def test_legacy_algorithms_only_for_legacy_profile():
    modern, legacy = T.algorithms("modern"), T.algorithms("legacy")
    weak = {"diffie-hellman-group1-sha1", "ssh-rsa", "aes128-cbc", "3des-cbc", "hmac-sha1", "hmac-md5", "ssh-dss"}
    assert not weak & set(sum(modern.values(), []))
    assert weak <= set(sum(legacy.values(), []))
    for k in modern:                                               # modern algorithms stay first: the strongest common one wins
        assert legacy[k][:len(modern[k])] == modern[k]
    with pytest.raises(ValueError):
        T.algorithms("anything")


def test_unapproved_host_key_never_gets_a_transport():
    with pytest.raises(T.TransportError) as e:
        E.make_transport({"transport": "ssh", "host": "h", "port": 22, "username": "u", "host_key": ""})
    assert e.value.code == "hostkey_new"
    assert not E.collectable({"transport": "ssh", "enabled": True, "host_key": ""})
    assert E.collectable({"transport": "local", "enabled": True, "host_key": ""})


def test_error_classification():
    import socket
    assert T._classify(socket.gaierror("x")).code == "dns"
    assert T._classify(ConnectionRefusedError()).code == "refused"
    assert T._classify(asyncio.TimeoutError()).code == "timeout"
    assert T._classify(type("PermissionDenied", (Exception,), {})("Permission denied")).code == "auth"
    assert T._classify(type("KeyExchangeFailed", (Exception,), {})("No matching kex algorithm")).code == "algorithms"


def test_tcp_probe_refused_port():
    async def go():
        with pytest.raises(T.TransportError) as e:
            await T.tcp_probe("127.0.0.1", 1, 2.0)
        return e.value.code
    assert asyncio.run(go()) == "refused"


# ---- collector cycle + alerts with a fake transport (no Redis, no database) ----------------------------------------------------
class FakeTransport:
    kind = "fake"

    def __init__(self):
        self.calls = []

    async def run(self, script, timeout=None):
        self.calls.append(script)
        return subprocess.run(["sh", "-c", script], capture_output=True, text=True, timeout=30).stdout

    async def close(self):
        pass


class FakeStore:
    def __init__(self):
        self.alerts = {}
        self.n = 0

    async def one(self, sql, **p):
        return None

    async def exec(self, sql, **p):
        if sql.startswith("INSERT INTO infra_alerts"):
            self.n += 1
            self.alerts[self.n] = "firing"
            return {"id": self.n}
        if "SET state = 'resolved'" in sql:
            self.alerts[p["i"]] = "resolved"
        return None


def test_collector_cycle_and_alert_hysteresis():
    async def go():
        srv = {"id": 1, "name": "local", "transport": "local", "enabled": True, "interval_s": 5}
        c = E.Collector(srv)
        c.transport = FakeTransport()
        r1 = await c.cycle(live=True, want_procs=True)
        assert c.inv.get("clk_tck") and r1["procs"] and c.slow.get("filesystems") is not None
        await asyncio.sleep(0.3)
        r2 = await c.cycle(live=True, want_procs=True)
        assert r2["fast"]["cpu"] is not None and "@@host" not in c.transport.calls[1]   # inventory not repeated every cycle
        s = E.summarize(c, r2["fast"])
        assert s["cpu"] is not None and s["mem"] is not None
        eng = E.Engine(FakeStore(), lambda: None)
        eng.rules = [{"id": 9, "metric": "cpu", "op": ">", "threshold": 50, "for_s": 0, "severity": "warning", "server_id": None}]
        await eng._alerts(1, c, {"cpu": 80}, down=False)
        assert eng.firing == {(9, 1): 1}
        await eng._alerts(1, c, {"cpu": 10}, down=False)          # one good cycle: still firing (no flapping)
        assert (9, 1) in eng.firing
        await eng._alerts(1, c, {"cpu": 10}, down=False)          # second good cycle: resolved
        assert eng.firing == {} and eng.store.alerts[1] == "resolved"
        eng.rules = [{"id": 3, "metric": "down", "op": ">", "threshold": 0, "for_s": 0, "severity": "critical", "server_id": None}]
        await eng._alerts(1, c, {}, down=True)
        assert (3, 1) in eng.firing
    asyncio.run(go())


def test_minute_rollup():
    c = E.Collector({"id": 1, "name": "x", "transport": "local", "enabled": True})
    pt = lambda t, cpu, disk: [t, cpu, 50, 0, 1, 0, 0, 0, 0, 0, disk, 10]  # noqa: E731
    eng = E.Engine(FakeStore(), lambda: None)
    assert eng._minute(c, pt(60.0, 10, 40)) is None
    assert eng._minute(c, pt(90.0, 30, 60)) is None
    m = eng._minute(c, pt(121.0, 99, 10))
    assert m[0] == 60 and m[1] == 20.0 and m[10] == 60          # average CPU, maximum disk


def test_addresses_from_ifconfig_old_and_new_and_hostname():
    old = "eth0      Link encap:Ethernet  HWaddr 00:16:3E:00:00:01\n          inet addr:10.1.2.3  Bcast:10.1.2.255  Mask:255.255.255.0\nlo        Link encap:Local Loopback\n          inet addr:127.0.0.1  Mask:255.0.0.0\n"
    new = "ens3: flags=4163<UP>  mtu 1500\n        inet 192.168.1.5  netmask 255.255.255.0\n        inet6 fe80::1  prefixlen 64\n"
    assert P.iface_meta("", old)["eth0"]["addresses"] == ["10.1.2.3"]
    assert P.iface_meta("", new)["ens3"]["addresses"] == ["192.168.1.5", "fe80::1"]
    assert P.iface_meta("", "2: eth0    inet 10.0.0.2/24 brd 10.0.0.255 scope global eth0")["eth0"]["addresses"] == ["10.0.0.2/24"]
    assert P.iface_meta("", "#hostname\n10.0.0.9 172.17.0.1 ")["*"]["addresses"] == ["10.0.0.9", "172.17.0.1"]


# ---- Database Compare: Oracle Thick mode runs the synchronous driver behind the async adapter API ----------------------------
def test_oracle_thick_thread_facade():
    from dbcompare.adapters import _ThreadConn

    class Cur:
        arraysize = 100
        def __init__(self): self.rows, self.closed = [(1,), (2,), (3,)], False
        def execute(self, sql, p): self.sql = sql
        def fetchmany(self, n): out, self.rows = self.rows[:n], self.rows[n:]; return out
        def fetchall(self): out, self.rows = self.rows, []; return out
        def close(self): self.closed = True
        description = [("N",)]

    class Conn:
        version = "11.2.0.4.0"
        def cursor(self): self.c = Cur(); return self.c
        def rollback(self): self.rb = True
        def close(self): self.cl = True

    async def go():
        raw = Conn()
        c = _ThreadConn(raw)
        c.call_timeout = 5000
        assert raw.call_timeout == 5000 and c.version == "11.2.0.4.0"
        with c.cursor() as cur:
            cur.arraysize = 2
            await cur.execute("SELECT 1 FROM dual")
            assert await cur.fetchmany(2) == [(1,), (2,)] and await cur.fetchmany(2) == [(3,)] and cur.description == [("N",)]
            assert raw.c.arraysize == 2
        assert raw.c.closed
        await c.rollback(); await c.close()
        assert raw.rb and raw.cl
    asyncio.run(go())


def test_oracle_client_search_includes_system_path():
    import oracle_refdata as O
    dirs = O._client_dirs()
    assert dirs[-1] is None and all(d is None or os.path.isdir(d) for d in dirs)


# ---- Remote Access: the Guacamole tunnel's parser / encoder and what the browser may send ----------------------------------------
def test_guac_parser_and_encoder_roundtrip():
    from infra import remote as RM
    p = RM.GuacParser()
    raw = RM.enc("key", 65307, 1).decode() + RM.enc("clipboard", "1", "text/plain").decode() + RM.enc("blob", "1", "aGVsbG8=").decode()
    assert p.feed(raw[:7]) == []                                   # a partial instruction waits for the rest
    out = p.feed(raw[7:])
    assert out == [["key", "65307", "1"], ["clipboard", "1", "text/plain"], ["blob", "1", "aGVsbG8="]]
    assert RM.enc("size", 1024, 768, 96) == b"4.size,4.1024,3.768,2.96;"
    assert p.feed("4.name,3.اسم;") == [["name", "اسم"]]            # lengths count characters, not bytes
    with pytest.raises(ValueError):
        RM.GuacParser().feed("x.key;")


def test_browser_cannot_reconfigure_the_session():
    from infra import remote as RM
    for op in ("select", "connect", "args", "size", "key"):
        assert (op in RM.CLIENT_OK) == (op in ("size", "key"))


def test_guac_params_come_from_the_server_record(monkeypatch):
    from infra import remote as RM
    import config
    monkeypatch.setattr(config.settings, "decrypt_password", lambda v: "pw-" + v, raising=False)
    srv = {"id": 3, "host": "10.1.1.5", "rdp_port": 3390, "username": "CORP\\bob", "secret": "x", "rdp_domain": "CORP", "rdp_security": "nla", "rdp_ignore_cert": False}
    p = RM.guac_params(srv, "rdp", {"width": 1280, "height": 720, "dpi": 96, "user_id": 7}, record=False)
    assert p["hostname"] == "10.1.1.5" and p["port"] == "3390" and p["password"] == "pw-x" and p["security"] == "nla" and p["ignore-cert"] == "false"
    assert p["drive-path"].endswith("user-7") and p["disable-download"] == "true" and "recording-path" not in p


def test_guac_params_pin_to_the_vetted_address(monkeypatch):
    from infra import remote as RM
    import config
    monkeypatch.setattr(config.settings, "decrypt_password", lambda v: v, raising=False)
    base = {"id": 3, "host": "win.corp", "_addr": "10.1.1.5", "rdp_port": 3389, "username": "u", "secret": "", "rdp_security": "any"}
    info = {"width": 800, "height": 600, "dpi": 96, "user_id": 1}
    assert RM.guac_params(dict(base, rdp_ignore_cert=True), "rdp", info, False)["hostname"] == "10.1.1.5"
    assert RM.guac_params(dict(base, rdp_ignore_cert=False), "rdp", info, False)["hostname"] == "win.corp"   # certificate needs the name
    assert RM.guac_params(dict(base, vnc_port=5900), "vnc", info, False)["hostname"] == "10.1.1.5"
    assert RM.guac_params({k: v for k, v in base.items() if k != "_addr"}, "vnc", info, False)["hostname"] == "win.corp"


def test_jump_host_must_be_inside_the_global_networks(monkeypatch):
    import asyncio
    from infra import remote as RM, api as A
    servers = {1: {"id": 1, "name": "target", "host": "10.0.0.5", "port": 22, "enabled": True, "jump_id": 2, "protocols": ["ssh"]},
               2: {"id": 2, "name": "jump", "host": "192.168.50.1", "port": 22, "enabled": True}}
    class St:
        async def settings(self): return {"allow_terminal": True, "allowed_networks": ["10.0.0.0/8"]}
        async def server(self, sid): return servers.get(sid)
        async def one(self, *a, **k): return None
    monkeypatch.setattr(A, "St", lambda: St())
    async def grant(user, server): return {"protocols": ["ssh"], "files": False}
    monkeypatch.setattr(RM, "_grant", grant)
    user = {"user_id": 5, "role": "user"}
    with pytest.raises(Exception) as e:
        asyncio.run(RM._require(user, 1, "ssh"))
    assert "jump" in str(getattr(e.value, "detail", e.value))
    servers[2]["host"] = "10.9.9.9"
    srv, _ = asyncio.run(RM._require(user, 1, "ssh"))
    assert srv["_addr"] == "10.0.0.5"


def test_network_parsing_rejects_garbage():
    from infra import remote as RM
    assert [str(n) for n in RM._nets(["10.0.0.0/8", "bad", "192.168.1.10"])] == ["10.0.0.0/8", "192.168.1.10/32"]
    assert RM._check_nets(["10.1.2.3/8"]) == ["10.0.0.0/8"]
    with pytest.raises(Exception):
        RM._check_nets(["10.0.0.0/33"])


def test_admin_is_not_offered_a_server_with_nothing_to_open():
    import asyncio
    from infra import remote as RM
    admin = {"user_id": 1, "role": "admin"}
    local = {"id": 1, "transport": "local", "protocols": ["ssh"]}
    assert asyncio.run(RM._grant(admin, local)) is None
    win = {"id": 2, "transport": "ssh", "protocols": ["rdp"]}
    assert asyncio.run(RM._grant(admin, win)) == {"protocols": ["rdp"], "files": False, "expires_at": None}


class _FakeRedis:
    def __init__(self): self.h, self.k = {}, {}
    async def hset(self, n, k, v): self.h.setdefault(n, {})[k] = v
    async def hdel(self, n, k): self.h.get(n, {}).pop(k, None)
    async def hget(self, n, k): return self.h.get(n, {}).get(k)
    async def hgetall(self, n): return dict(self.h.get(n, {}))
    async def get(self, k): return self.k.get(k)
    async def mget(self, *ks): return [self.k.get(k) for k in ks]
    async def incr(self, k): self.k[k] = str(int(self.k.get(k) or 0) + 1)
    async def set(self, k, v, ex=None): self.k[k] = v
    async def delete(self, k): self.k.pop(k, None)


class _FakeWS:
    def __init__(self): self.sent = []
    async def send_text(self, t): self.sent.append(t)


def _guard_env(monkeypatch, allowed):
    from infra import remote as RM, api as A
    from fastapi import HTTPException
    r = _FakeRedis()
    monkeypatch.setattr(A, "R", lambda: r)
    monkeypatch.setattr(A, "audit", lambda *a, **k: audits.append(a[1]))
    monkeypatch.setattr(RM, "RECHECK_S", 0.05)
    monkeypatch.setattr(RM, "KILL_POLL_S", 0.02)
    audits = []
    async def req(user, sid, proto):
        v = allowed["v"]
        if v == "boom": raise RuntimeError("db hiccup")
        if not v: raise HTTPException(403, "You do not have this kind of access to this server")
        return ({}, {})
    monkeypatch.setattr(RM, "_require", req)
    return RM, r, audits


def test_open_session_is_ended_when_the_grant_is_removed(monkeypatch):
    import asyncio
    allowed = {"v": True}
    RM, r, audits = _guard_env(monkeypatch, allowed)
    ws, state = _FakeWS(), {}
    async def run():
        try:
            await asyncio.sleep(30)
        finally:
            state["cleaned"] = True
    async def main():
        t = asyncio.create_task(RM._guarded(ws, {"user_id": 5, "username": "u"}, {"id": 1, "name": "srv"}, "ssh", run))
        await asyncio.sleep(0.12)
        assert len(r.h[RM.LIVE_KEY]) == 1                    # registered while open
        allowed["v"] = "boom"; await asyncio.sleep(0.12)     # a hiccup does not end it
        assert not t.done()
        allowed["v"] = False
        await asyncio.wait_for(t, 2)
    asyncio.run(main())
    assert state["cleaned"] and r.h[RM.LIVE_KEY] == {}
    assert "Session ended: You do not have this kind of access" in ws.sent[-1]
    assert "remote_session_ended" in audits


def test_administrator_ends_a_live_session(monkeypatch):
    import asyncio
    RM, r, audits = _guard_env(monkeypatch, {"v": True})
    ws = _FakeWS()
    async def main():
        t = asyncio.create_task(RM._guarded(ws, {"user_id": 5}, {"id": 2, "name": "win"}, "rdp", lambda: asyncio.sleep(30)))
        await asyncio.sleep(0.03)
        sess = next(iter(r.h[RM.LIVE_KEY]))
        res = await RM.end_session(sess, user={"user_id": 1, "role": "admin"})
        assert res["ok"]
        lst = await RM.live_sessions(user={"user_id": 1, "role": "admin"})
        assert [s["id"] for s in lst["sessions"]] == [sess]
        await asyncio.wait_for(t, 2)
        assert (await RM.live_sessions(user={"user_id": 1, "role": "admin"}))["sessions"] == []
    asyncio.run(main())
    assert "Ended by an administrator" in ws.sent[-1] and "769" in ws.sent[-1]   # desktop: a Guacamole error instruction
    assert "remote_session_end_requested" in audits and "remote_session_ended" in audits


def test_session_that_ends_normally_leaves_no_registry_entry(monkeypatch):
    import asyncio
    RM, r, audits = _guard_env(monkeypatch, {"v": True})
    async def quick(): await asyncio.sleep(0.01)
    asyncio.run(RM._guarded(_FakeWS(), {"user_id": 5}, {"id": 3, "name": "x"}, "ssh", quick))
    assert r.h[RM.LIVE_KEY] == {} and "remote_session_ended" not in audits


def test_access_change_triggers_an_immediate_recheck(monkeypatch):
    import asyncio
    allowed = {"v": True}
    RM, r, audits = _guard_env(monkeypatch, allowed)
    monkeypatch.setattr(RM, "RECHECK_S", 60)            # the periodic check would not come in time
    async def main():
        t = asyncio.create_task(RM._guarded(_FakeWS(), {"user_id": 5}, {"id": 1, "name": "s"}, "ssh", lambda: asyncio.sleep(30)))
        await asyncio.sleep(0.05)
        allowed["v"] = False
        await asyncio.sleep(0.1); assert not t.done()   # nothing changed the generation yet
        from infra import api as A
        await A.access_changed()
        await asyncio.wait_for(t, 1)
    asyncio.run(main())
    assert "remote_session_ended" in audits


def test_download_link_is_single_use_and_rechecks_the_grant(monkeypatch):
    import asyncio, json as _j
    from infra import remote as RM, api as A
    r = _FakeRedis()
    async def getdel(cmd, key):
        assert cmd == "GETDEL"
        return r.k.pop(key, None)
    r.execute_command = getdel
    monkeypatch.setattr(A, "R", lambda: r)
    seen = []
    async def fake_download(sid, path, user):
        seen.append((sid, path, user["user_id"])); return "stream"
    monkeypatch.setattr(RM, "download", fake_download)
    r.k["remote:dl:" + "t" * 32] = _j.dumps({"sid": 4, "path": "/home/ops/a.txt", "user_id": 9, "username": "u", "role": "user"})
    assert asyncio.run(RM.download_by_link("t" * 32)) == "stream" and seen == [(4, "/home/ops/a.txt", 9)]
    import pytest as _p
    with _p.raises(Exception):
        asyncio.run(RM.download_by_link("t" * 32))          # used: gone
    with _p.raises(Exception):
        asyncio.run(RM.download_by_link("short"))           # malformed token: never looked up


def test_slow_servers_get_more_time_and_transient_failures_retry(monkeypatch):
    # modern servers: the usual times; legacy (old, slow) servers: more; every retry doubles them (at most 4x)
    m, lg = T.Target(host="h", password="p"), T.Target(host="h", password="p", profile="legacy")
    assert T.SshTransport._times(m) == T.TIMEOUTS["modern"]
    assert T.SshTransport._times(lg)[1] > T.SshTransport._times(m)[1]
    assert T.SshTransport._times(m, 1) == tuple(2 * x for x in T.TIMEOUTS["modern"])
    assert T.SshTransport._times(m, 5) == tuple(4 * x for x in T.TIMEOUTS["modern"])
    # the modern algorithm set is not touched by any of this
    assert "ssh-rsa" not in T.algorithms("modern")["server_host_key_algs"] and "ssh-rsa" in T.algorithms("legacy")["server_host_key_algs"]

    calls = []

    async def no_sleep(_s):
        return None
    monkeypatch.setattr(T.asyncio, "sleep", no_sleep)

    def opener(codes):
        async def once(self, asyncssh, target, tunnel, attempt):
            calls.append(attempt)
            if attempt < len(codes):
                raise T.TransportError(codes[attempt], "x")
            return "conn", {}
        return once

    # no answer twice, then it answers: connected on the third try
    monkeypatch.setattr(T.SshTransport, "_open_once", opener(["timeout", "reset"]))
    tr = T.SshTransport(m)
    assert asyncio.run(tr._open(None, m)) == ("conn", {}) and calls == [0, 1, 2]
    # a wrong password is never retried
    calls.clear(); monkeypatch.setattr(T.SshTransport, "_open_once", opener(["auth"]))
    with pytest.raises(T.TransportError) as ei:
        asyncio.run(tr._open(None, m))
    assert ei.value.code == "auth" and calls == [0]
    # a changed host key is never retried either
    calls.clear(); monkeypatch.setattr(T.SshTransport, "_open_once", opener(["hostkey_changed"]))
    with pytest.raises(T.TransportError):
        asyncio.run(tr._open(None, m))
    assert calls == [0]
    # a connection test tries once more only; the message says how often and how long
    calls.clear(); monkeypatch.setattr(T.SshTransport, "_open_once", opener(["timeout"] * 9))
    t1 = T.Target(host="h", password="p", retries=1)
    with pytest.raises(T.TransportError) as ei:
        asyncio.run(T.SshTransport(t1)._open(None, t1))
    assert calls == [0, 1] and "tried 2 times" in ei.value.message
