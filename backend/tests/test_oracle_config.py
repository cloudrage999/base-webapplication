"""Oracle connection options: descriptor building, endpoint parsing, validation, thin-mode probe errors."""
import asyncio, os, socket, sys, threading
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://x:y@127.0.0.1:1/z")
os.environ.setdefault("ORACLE_CLIENT_MODE", "thin")
import oracledb
import oracle_refdata as o

U = o.UserOracleCredentials


def parses(dsn):
    cp = oracledb.ConnectParams()
    cp.parse_connect_string(dsn)
    return cp


def test_service_sid_and_auto():
    c = U("10.0.0.5", 1521, "ORCLPDB", None, "u", "p")
    assert "(SERVICE_NAME=ORCLPDB)" in c.dsn and parses(c.dsn).service_name == "ORCLPDB"
    c = U("10.0.0.5", 1521, "ORCLPDB", "ORCL", "u", "p")                  # auto: SID wins (historical behaviour)
    assert parses(c.dsn).sid == "ORCL"
    c = U("10.0.0.5", 1521, "ORCLPDB", "ORCL", "u", "p", connect_type="service")
    assert parses(c.dsn).service_name == "ORCLPDB"
    with pytest.raises(ValueError):
        U("h", 1521, "x", None, "u", "p", connect_type="sid")


def test_tls_wallet_and_timeout():
    c = U("db.corp", 2484, "svc", None, "u", "p", protocol="tcps", wallet_location="/opt/wallet", connect_timeout=5)
    assert parses(c.dsn).protocol == "tcps" and "MY_WALLET_DIRECTORY=/opt/wallet" in c.dsn and "CONNECT_TIMEOUT=5" in c.dsn


@pytest.mark.parametrize("bad", ["a;b", "a)(b", "a b", "", "x" * 200])
def test_injection_rejected(bad):
    with pytest.raises(ValueError):
        U("h", 1521, bad, None, "u", "p")
    with pytest.raises(ValueError):
        U("h)(HOST=evil", 1521, "svc", None, "u", "p")


def test_dsn_override_and_endpoints():
    c = U("", 0, "", None, "u", "p", connect_type="dsn", dsn_override="scan1.corp:1521,scan2.corp:1522/svc")
    assert c.endpoints() == [("scan1.corp", 1521), ("scan2.corp", 1522)]
    assert o.dsn_endpoints("tcps://h.example:2484/svc") == [("h.example", 2484)]
    assert o.dsn_endpoints("MYALIAS") == []
    d = "(DESCRIPTION=(ADDRESS_LIST=(ADDRESS=(PROTOCOL=TCP)(HOST=a)(PORT=1521))(ADDRESS=(PROTOCOL=TCP)(HOST=b)(PORT=1522)))(CONNECT_DATA=(SERVICE_NAME=s)))"
    assert U("", 0, "", None, "u", "p", connect_type="dsn", dsn_override=d).endpoints() == [("a", 1521), ("b", 1522)]
    with pytest.raises(ValueError):
        U("", 0, "", None, "u", "p", connect_type="dsn", dsn_override="a\nb")


def test_auth_modes_and_pool_key():
    a = U("h", 1521, "svc", None, "sys", "p", auth_mode="sysdba")
    b = U("h", 1521, "svc", None, "sys", "p")
    assert a.privileged and not b.privileged and a.pool_key() != b.pool_key()
    assert a.auth_const() == oracledb.AUTH_MODE_SYSDBA
    with pytest.raises(ValueError):
        U("h", 1521, "svc", None, "u", "p", auth_mode="root")


def test_long_identifiers_fit():
    c = U("oracle-production-01.corp.example.com", 1521, "S" * 60, None, "U" * 60, "P" * 100)
    assert c.user == "U" * 60 and "oracle-production-01.corp.example.com" in c.dsn


def test_probe_reports_refused_and_thin_error_with_hint():
    async def go():
        r = await o.test_connection(U("127.0.0.1", 1, "svc", None, "u", "p"))
        assert r["status"] == "refused"
        srv = socket.socket(); srv.bind(("127.0.0.1", 0)); srv.listen(5)
        threading.Thread(target=lambda: [srv.accept()[0].close() for _ in range(3)], daemon=True).start()
        r = await o.test_connection(U("127.0.0.1", srv.getsockname()[1], "svc", None, "u", "p", connect_timeout=3))
        assert r["status"] == "oracle_error" and r["detail"]
        srv.close()
    asyncio.run(go())


def test_client_info_and_hints():
    ci = o.client_info()
    assert ci["driver_mode"] == "thin" and "12.1" in ci["reaches"]
    assert "SYSDBA" in o._hint("ORA-28009: connection as SYS should be as SYSDBA")
    assert "Thick" in o._hint("DPY-3010: connections to this database server version are not supported")


def test_all_sql_developer_roles():
    for r in ("default", "sysdba", "sysoper", "sysbackup", "sysdg", "syskm", "sysasm"):
        assert U("h", 1521, "svc", None, "u", "p", auth_mode=r).auth_const() is not None
