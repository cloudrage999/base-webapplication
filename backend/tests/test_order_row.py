import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
import asyncio, pytest
import oracle_refdata as o


class C:
    user = "u"; password = "p"; dsn = "d"; privileged = False


def test_row_and_meta(monkeypatch):
    calls = []

    async def fake(creds, sql, params=None, arraysize=None, transform=None, info=None):
        calls.append(sql)
        if "ALL_TAB_COLUMNS" in sql:
            return [("CVAL", "VARCHAR2", 12, None, None, "N", 1, "instrument"), ("QTOT", "NUMBER", 22, 12, 0, "Y", 2, None)]
        info["columns"] = ["CVAL", "QTOT"]
        return [("IRO1X", 5)]

    monkeypatch.setattr(o, "_execute_query", fake)
    o._meta_cache.clear()
    r = asyncio.run(o.get_order_row(C(), "nsc_toma", "AAAbbbCCCdddEEEfff"))
    assert r["found"] and r["values"] == ["IRO1X", 5]
    assert r["columns"][0]["comment"] == "instrument" and r["columns"][1]["precision"] == 12


def test_rejects_bad_input():
    with pytest.raises(o.OracleQueryError):
        asyncio.run(o.get_order_row(C(), "USERS", "AAAbbbCCCdddEEEfff"))
    with pytest.raises(o.OracleQueryError):
        asyncio.run(o.get_order_row(C(), "NSC_TOMA", "x' OR 1=1"))
