"""Market View book: what still rests (QTOT - QNGOM), who holds the whole book, and the random account sample of Generate Orders."""
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
import asyncio
import oracle_refdata as o
import order_generator as og


class C:
    user = "u"; password = "p"; dsn = "d"; privileged = False


def _fake(rows_by_table, has_qngom=True, price=100.0, seen=None):
    async def fake(creds, sql, params=None, arraysize=None, transform=None, info=None):
        if seen is not None:
            seen.append(sql)
        if "NSC_TVALDYN" in sql:
            return [(price,)]
        if "NSC_TOCD" in sql:
            return []
        if "QNGOM" in sql and not has_qngom:
            raise o.OracleQueryError("ORA-00904: \"QNGOM\": invalid identifier")
        for t, rows in rows_by_table.items():
            if t in sql:
                return rows(sql)
        return []
    return fake


def test_book_shows_what_still_rests(monkeypatch):
    # CVAL, POMSAI, QTOT, NCPTEOMSB, QNGOM, ROWID
    buy = lambda sql: [("IRO1X", 100.0, 1000, "ACC1", 400, "R1"), ("IRO1X", 99.0, 500, "ACC2", None, "R2")]
    sell = lambda sql: [("IRO1X", 101.0, 300, "ACC3", 300, "R3")]
    monkeypatch.setattr(o, "_execute_query", _fake({"NSC_TOMA": buy, "NSC_TOMV": sell}))
    b = asyncio.run(o.get_order_book(C(), "IRO1X", 20, 20, include_stops=False))
    assert [r["quantity"] for r in b["buy_orders"]] == [600, 500]           # 1000 - 400 traded; nothing traded yet
    assert b["buy_orders"][0]["total"] == 1000 and b["buy_orders"][0]["client"] == "ACC1"
    assert b["sell_orders"][0]["quantity"] == 0                             # fully traded but not yet flagged X: nothing rests


def test_book_without_qngom_keeps_the_total(monkeypatch):
    buy = lambda sql: [("IRO1X", 100.0, 1000, "ACC1", "R1")]
    monkeypatch.setattr(o, "_execute_query", _fake({"NSC_TOMA": buy, "NSC_TOMV": lambda sql: []}, has_qngom=False))
    b = asyncio.run(o.get_order_book(C(), "IRO1X", 20, 20, include_stops=False))
    assert b["buy_orders"][0]["quantity"] == 1000 and "total" not in b["buy_orders"][0] and b["has_client_column"]


def test_holders_cover_the_whole_book(monkeypatch):
    seen = []
    # 30 clients on the buy side: the biggest 24 by name, the other 6 summed
    buy = lambda sql: [(f"ACC{i:02d}", 1000 - i * 10, 1 + i % 2) for i in range(30)]
    sell = lambda sql: [("ACC00", 50, 1), ("-", 20, 1)]
    monkeypatch.setattr(o, "_execute_query", _fake({"NSC_TOMA": buy, "NSC_TOMV": sell}, seen=seen))
    h = asyncio.run(o.get_book_holders(C(), "IRO1X"))
    assert h["buy"]["clients"] == 30 and len(h["buy"]["top"]) == 24 and h["buy"]["rest"]["clients"] == 6
    assert h["buy"]["total"] == sum(1000 - i * 10 for i in range(30))
    assert abs(h["buy"]["top"][0]["qty"] / h["buy"]["total"] - 1000 / h["buy"]["total"]) < 1e-9
    q = [s for s in seen if "GROUP BY" in s]
    assert q and all("QTOT - NVL(QNGOM, 0)" in s and "IMAJOM" in s and "POMSAI BETWEEN" in s for s in q)   # remaining, live orders, same band
    assert all("ROWNUM" not in s for s in q)                                    # never only the first rows


def test_holders_fall_back_to_total_without_qngom(monkeypatch):
    monkeypatch.setattr(o, "_execute_query", _fake({"NSC_TOMA": lambda sql: [("A", 10, 1)], "NSC_TOMV": lambda sql: []}, has_qngom=False))
    h = asyncio.run(o.get_book_holders(C(), "IRO1X"))
    assert h["buy"]["total"] == 10 and h["sell"]["total"] == 0


def test_unfiltered_account_pool_is_a_random_sample(monkeypatch):
    seen = []

    async def fake(creds, sql, params=None, **k):
        seen.append(sql)
        return [("ACC1",), ("ACC2",)]
    monkeypatch.setattr(o, "_execute_query", fake)
    asyncio.run(o.search_accounts(C(), "", 1000))
    assert "ORDER BY DBMS_RANDOM.VALUE" in seen[-1] and "ROWNUM <= 1000" in seen[-1]
    asyncio.run(o.search_accounts(C(), "acc", 10))
    assert "DBMS_RANDOM" not in seen[-1]


def test_clients_are_used_evenly():
    pool = [f"A{i:03d}" for i in range(37)]
    acc, _ = og.plan_accounts(pool, 0, "A" * 370, 7)
    counts = {a: acc.count(a) for a in pool}
    assert set(counts.values()) == {10}                                     # every client exactly 10 times in 370 orders
