"""NSC_TTRAN is understood from its dictionary columns, whatever the exact names are."""
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
import trades_history as T

C = lambda *a: {n: {"type": t, "comment": c} for n, t, c in a}


def test_the_stand_in_layout_is_recognised():
    m = T.detect(C(("CVAL", "VARCHAR2", None), ("PRICE", "NUMBER", None), ("QTY", "NUMBER", None), ("DTRAN", "TIMESTAMP", None)))
    assert (m["isin"], m["time"], m["price"], m["qty"]) == ("CVAL", "DTRAN", "PRICE", "QTY") and "error" not in m


def test_comments_in_the_dictionary_decide_when_names_do_not():
    m = T.detect(C(("C1", "VARCHAR2", "ISIN of the instrument"), ("X7", "DATE", "Trade time"), ("N3", "NUMBER", "Price of the trade"), ("N4", "NUMBER", "Traded quantity")))
    assert (m["isin"], m["time"], m["price"], m["qty"]) == ("C1", "X7", "N3", "N4")


def test_french_style_names():
    m = T.detect(C(("CVAL", "VARCHAR2", None), ("HEURE_TRAN", "TIMESTAMP(6)", None), ("PRIX", "NUMBER", None), ("QTE", "NUMBER", None)))
    assert (m["time"], m["price"], m["qty"]) == ("HEURE_TRAN", "PRIX", "QTE")


def test_no_time_column_says_so_and_lists_the_columns():
    m = T.detect(C(("CVAL", "VARCHAR2", None), ("PRICE", "NUMBER", None), ("QTY", "NUMBER", None)))
    assert "time" in m["error"] and [c["name"] for c in m["columns"]] == ["CVAL", "PRICE", "QTY"]


def test_unreadable_dictionary():
    assert "could not be read" in T.detect({})["error"]


def test_unsafe_names_never_reach_sql():
    import pytest
    with pytest.raises(ValueError):
        T._safe("PRICE; DROP TABLE X")


REAL = C(("CVAL", "CHAR(12)", "INSTRUMENT ID"), ("DTRAN", "DATE", "DATE OF TRADE"), ("NTRAN", "NUMBER", "TRADE SEQUENCE NUMBER"),
         ("PTRAN", "NUMBER", "TRADE PRICE"), ("QNGTRAN", "NUMBER", "TRADE QUANTITY"), ("HTRAN", "TIMESTAMP(6)", "TRADE TIME"),
         ("IANU", "CHAR(1)", "CANCELLATION FLAG"), ("CVALSTRAT", "CHAR(12)", "INSTRUMENT ID STRATEGY"), ("PTRANSTRAT", "NUMBER", None),
         ("DOMAC", "DATE", "DATE OF BUY ORDER"), ("HINSERT", "TIMESTAMP(6)", None))


def test_the_real_nsc_ttran_layout_uses_the_trade_time_not_the_trade_date():
    m = T.detect(REAL)
    assert (m["isin"], m["time"], m["price"], m["qty"], m["cancel"]) == ("CVAL", "HTRAN", "PTRAN", "QNGTRAN", "IANU") and "error" not in m


def test_a_timestamp_beats_a_date_when_both_look_like_the_time():
    m = T.detect(C(("CODE", "VARCHAR2", "instrument"), ("D1", "DATE", "date of trade"), ("H1", "TIMESTAMP(6)", "trade time"),
                   ("P", "NUMBER", "price"), ("Q", "NUMBER", "quantity")))
    assert m["time"] == "H1"


def test_cancellation_flags():
    # 'A' = cancelled, 'X' = executed (a real trade that must stay in the candles)
    assert T.CANCELLED == frozenset({"A"}) and "X" not in T.CANCELLED and " " not in T.CANCELLED


def test_database_offset_is_read_or_falls_back_to_utc(monkeypatch):
    import asyncio
    from datetime import timedelta
    import oracle_refdata as ora

    class Cr:
        user, password, dsn = "u", "p", "d"

    async def tehran(creds, sql, params=None, **k):
        return [("+03:30",)]
    monkeypatch.setattr(ora, "_execute_query", tehran)
    T._tz.clear()
    assert asyncio.run(T.db_tz(Cr())).utcoffset(None) == timedelta(hours=3, minutes=30)

    async def broken(creds, sql, params=None, **k):
        raise RuntimeError("ORA-00942")
    monkeypatch.setattr(ora, "_execute_query", broken)
    T._tz.clear()
    assert asyncio.run(T.db_tz(Cr())).utcoffset(None) == timedelta(0)
    monkeypatch.setenv("MV_ORACLE_UTC_OFFSET", "-05:00")
    T._tz.clear()
    assert asyncio.run(T.db_tz(Cr())).utcoffset(None) == timedelta(hours=-5)
    T._tz.clear()
