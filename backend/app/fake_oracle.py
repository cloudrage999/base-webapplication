"""A stand-in for the Oracle database, for trying the app without one.

Switched on ONLY by the environment variable FAKE_ORACLE=1 (oracle_refdata._execute_query hands every statement to
``run`` below).  Never active unless that variable is set.  The data lives in an in-memory SQLite database that is
seeded at start-up and then moves on its own (prices drift, orders come and go), so Market View looks alive.

It understands exactly the statement shapes the application sends (ROWNUM wrappers, ROWIDTOCHAR(ROWID), CHARTOROWID,
NULLS LAST, SYS_CONTEXT ... FROM DUAL, the ALL_* dictionary views, USER) and nothing else.
"""
from __future__ import annotations

import os
import random
import re
import sqlite3
import threading
from typing import List, Optional

ENABLED = os.environ.get("FAKE_ORACLE", "").strip().lower() in ("1", "true", "yes", "on")
OWNER = "MARKET"

_lock = threading.RLock()
_db: Optional[sqlite3.Connection] = None
_stop = threading.Event()

INSTRUMENTS = [
    ("IRO1FOLD0001", "Foolad", 4100), ("IRO1MSMI0001", "Mobarakeh Steel", 3900), ("IRO1BANK0001", "Bank Mellat", 1850),
    ("IRO1PTRO0001", "Petrochemical", 21500), ("IRO1SIPA0001", "Saipa", 2250), ("IRO1IKCO0001", "Iran Khodro", 3100),
    ("IRO1TAMN0001", "Tamin", 5200), ("IRO1MKBT0001", "Mobin", 12800), ("IRO1SHPN0001", "Pars Oil", 8400),
    ("IRO1HAFZ0001", "Hafez Bank", 960),
]
ACCOUNTS = [f"ACC{n:04d}" for n in range(100, 160)]
BROKERS = ["BRK001", "BRK002", "BRK003", "BRK004"]

_TABLES = {
    "NSC_TVALREF": [("CVAL", "VARCHAR2"), ("SINTEPB", "NUMBER"), ("SINTEPH", "NUMBER"), ("QMAXAC", "NUMBER"), ("QMAXVT", "NUMBER")],
    "NSC_TVALDYN": [("CVAL", "VARCHAR2"), ("PAVTDRCOTVAL", "NUMBER"), ("PDRCOTVAL", "NUMBER")],
    "NSC_TCCBROKER": [("CIDADC", "VARCHAR2")],
    "NSC_TCCINVESTACCT": [("NCPTEOMSB", "VARCHAR2"), ("CIDADC", "VARCHAR2")],
    "NSC_TCCPOSITIONS": [("CISIN", "VARCHAR2"), ("NCPTEOMSB", "VARCHAR2"), ("CIDADC", "VARCHAR2"), ("SHORTSELLPOS", "NUMBER"), ("OWNERSHIPPOS", "NUMBER")],
    "NSC_TOMA": [("CVAL", "VARCHAR2"), ("POMSAI", "NUMBER"), ("QTOT", "NUMBER"), ("NCPTEOMSB", "VARCHAR2"), ("IMAJOM", "VARCHAR2"), ("IPRI", "NUMBER")],
    "NSC_TOMV": [("CVAL", "VARCHAR2"), ("POMSAI", "NUMBER"), ("QTOT", "NUMBER"), ("NCPTEOMSB", "VARCHAR2"), ("IMAJOM", "VARCHAR2"), ("IPRI", "NUMBER")],
    "NSC_TOCD": [("CVAL", "VARCHAR2"), ("PDCHOM", "NUMBER"), ("QTOT", "NUMBER"), ("NCPTEOMSB", "VARCHAR2"), ("ISENSOM", "VARCHAR2"),
                 ("IMAJOM", "VARCHAR2"), ("IPRI", "NUMBER")],
    # the real NSC_TTRAN columns the charts use (schema confirmed 2026-11); DTRAN is the trade DATE, HTRAN the TIMESTAMP(6) trade time
    "NSC_TTRAN": [("CVAL", "VARCHAR2"), ("DTRAN", "DATE"), ("PTRAN", "NUMBER"), ("QNGTRAN", "NUMBER"), ("HTRAN", "TIMESTAMP(6)"), ("IANU", "CHAR")],
}
_COMMENTS = {"CVAL": "Instrument code (ISIN)", "POMSAI": "Order price", "QTOT": "Total quantity", "NCPTEOMSB": "Investor account",
             "IMAJOM": "Order state ('X' = executed)", "ISENSOM": "Side: A buy, V sell", "PAVTDRCOTVAL": "NEXT-TO-LAST PRICE",
             "PDRCOTVAL": "LAST TRADED PRICE", "DTRAN": "DATE OF TRADE", "PTRAN": "TRADE PRICE", "QNGTRAN": "TRADE QUANTITY",
             "HTRAN": "TRADE TIME", "IANU": "CANCELLATION FLAG"}


def _now() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S.%f')


def _tick(p: float) -> int:
    return 10 if p < 5000 else 50 if p < 20000 else 100


def _seed(c: sqlite3.Connection, rnd: random.Random) -> None:
    for t, cols in _TABLES.items():
        c.execute(f"CREATE TABLE {t} (" + ", ".join(f"{n} {'INTEGER' if ty == 'NUMBER' else 'TEXT'}" for n, ty in cols) + ")")
    c.execute("CREATE TABLE all_tables (owner TEXT, table_name TEXT)")
    c.execute("CREATE TABLE all_views (owner TEXT, view_name TEXT)")
    c.execute("CREATE TABLE all_tab_columns (owner TEXT, table_name TEXT, column_name TEXT, data_type TEXT, data_length INT, "
              "data_precision INT, data_scale INT, nullable TEXT, column_id INT)")
    c.execute("CREATE TABLE all_col_comments (owner TEXT, table_name TEXT, column_name TEXT, comments TEXT)")
    # the rest of the dictionary the Visual Query Builder reads (table comments, foreign keys: none in the simulator)
    c.execute("CREATE TABLE all_tab_comments (owner TEXT, table_name TEXT, comments TEXT)")
    c.execute("CREATE TABLE all_constraints (owner TEXT, constraint_name TEXT, constraint_type TEXT, table_name TEXT, r_owner TEXT, r_constraint_name TEXT)")
    c.execute("CREATE TABLE all_cons_columns (owner TEXT, constraint_name TEXT, column_name TEXT, position INT)")
    for t, cols in _TABLES.items():
        c.execute("INSERT INTO all_tables VALUES (?,?)", (OWNER, t))
        for i, (n, ty) in enumerate(cols, 1):
            c.execute("INSERT INTO all_tab_columns VALUES (?,?,?,?,?,?,?,?,?)",
                      (OWNER, t, n, ty, 22 if ty == "NUMBER" else 40, 18 if ty == "NUMBER" else None, 0 if ty == "NUMBER" else None, "Y", i))
            c.execute("INSERT INTO all_col_comments VALUES (?,?,?,?)", (OWNER, t, n, _COMMENTS.get(n)))
    c.execute("INSERT INTO all_views VALUES (?,?)", (OWNER, "NSC_VORDERS"))
    c.execute("INSERT INTO all_tab_columns VALUES (?,?,?,?,?,?,?,?,?)", (OWNER, "NSC_VORDERS", "CVAL", "VARCHAR2", 40, None, None, "Y", 1))
    for b in BROKERS:
        c.execute("INSERT INTO NSC_TCCBROKER VALUES (?)", (b,))
    for a in ACCOUNTS:
        c.execute("INSERT INTO NSC_TCCINVESTACCT VALUES (?,?)", (a, rnd.choice(BROKERS)))
    for isin, _name, px in INSTRUMENTS:
        c.execute("INSERT INTO NSC_TVALREF VALUES (?,?,?,?,?)", (isin, round(px * 0.95), round(px * 1.05), 500000, 500000))
        c.execute("INSERT INTO NSC_TVALDYN VALUES (?,?,?)", (isin, px, px))
        for a in rnd.sample(ACCOUNTS, 12):
            c.execute("INSERT INTO NSC_TCCPOSITIONS VALUES (?,?,?,?,?)", (isin, a, rnd.choice(BROKERS), rnd.choice([0, 0, 100, 500]), rnd.randrange(0, 20000, 100)))
        _rebuild_book(c, isin, px, rnd)
        for _ in range(8):
            c.execute("INSERT INTO NSC_TTRAN VALUES (?,?,?,?,?,?)", (isin, _now()[:10], px + rnd.randrange(-3, 4) * _tick(px), rnd.randrange(100, 5000, 100), _now(), " "))
    # a few stop orders and a few already-executed rows (must stay off the book)
    for isin, _n, px in INSTRUMENTS[:4]:
        c.execute("INSERT INTO NSC_TOCD VALUES (?,?,?,?,?,?,?)", (isin, px + 5 * _tick(px), 1000, rnd.choice(ACCOUNTS), "A", " ", 1))
        c.execute("INSERT INTO NSC_TOCD VALUES (?,?,?,?,?,?,?)", (isin, px - 5 * _tick(px), 2000, rnd.choice(ACCOUNTS), "V", " ", 2))
        c.execute("INSERT INTO NSC_TOMA VALUES (?,?,?,?,?,?)", (isin, px, 100, rnd.choice(ACCOUNTS), "X", 0))


def _rebuild_book(c: sqlite3.Connection, isin: str, px: float, rnd: random.Random) -> None:
    c.execute("DELETE FROM NSC_TOMA WHERE CVAL=? AND IMAJOM<>'X'", (isin,))
    c.execute("DELETE FROM NSC_TOMV WHERE CVAL=? AND IMAJOM<>'X'", (isin,))
    t = _tick(px)
    for lvl in range(1, 16):
        for _ in range(rnd.randint(1, 3)):
            c.execute("INSERT INTO NSC_TOMA VALUES (?,?,?,?,?,?)", (isin, px - lvl * t, rnd.randrange(100, 8000, 100), rnd.choice(ACCOUNTS), " ", rnd.randrange(1, 10**6)))
            c.execute("INSERT INTO NSC_TOMV VALUES (?,?,?,?,?,?)", (isin, px + lvl * t, rnd.randrange(100, 8000, 100), rnd.choice(ACCOUNTS), " ", rnd.randrange(1, 10**6)))


def _walk() -> None:
    rnd = random.Random()
    while not _stop.wait(1.5):
        with _lock:
            c = _db
            if c is None:
                return
            for isin, _n, base in INSTRUMENTS:
                row = c.execute("SELECT PAVTDRCOTVAL FROM NSC_TVALDYN WHERE CVAL=?", (isin,)).fetchone()
                px = float(row[0]) + rnd.choice([-1, 0, 0, 1]) * _tick(base)
                px = min(max(px, base * 0.95), base * 1.05)
                c.execute("UPDATE NSC_TVALDYN SET PAVTDRCOTVAL=?, PDRCOTVAL=? WHERE CVAL=?", (px, px, isin))
                c.execute("INSERT INTO NSC_TTRAN VALUES (?,?,?,?,?,?)", (isin, _now()[:10], px, rnd.randrange(100, 3000, 100), _now(), " "))
                _rebuild_book(c, isin, px, rnd)


def _conn() -> sqlite3.Connection:
    global _db
    with _lock:
        if _db is None:
            _db = sqlite3.connect(":memory:", check_same_thread=False)
            _db.create_function("TO_CHAR", 1, lambda v: None if v is None else str(v))
            _seed(_db, random.Random(7))
            threading.Thread(target=_walk, name="fake-oracle-walk", daemon=True).start()
        return _db


def _rid(n: int) -> str:
    return "AAAFAKE%011d" % n


_SYS = re.compile(r"SYS_CONTEXT\(", re.I)


def translate(sql: str) -> str:
    s = sql
    s = re.sub(r"ROWIDTOCHAR\(ROWID\)", "printf('AAAFAKE%011d', rowid)", s, flags=re.I)
    s = re.sub(r"\bNVL\(", "IFNULL(", s, flags=re.I)
    s = re.sub(r"\bGREATEST\(", "MAX(", s, flags=re.I)
    s = re.sub(r"\bDBMS_RANDOM\.VALUE\b", "RANDOM()", s, flags=re.I)
    s = re.sub(rf"\b{OWNER}\.(?=[A-Za-z])", "", s)            # OWNER.TABLE -> TABLE (one schema in the simulator)
    s = re.sub(r"ROWID\s*=\s*CHARTOROWID\(\s*:(\w+)\s*\)", r"rowid = CAST(SUBSTR(:\1, 8) AS INTEGER)", s, flags=re.I)
    s = re.sub(r"MIN\(OWNER\)\s+KEEP\s*\(DENSE_RANK FIRST ORDER BY.*?\)\s*FROM", "MIN(OWNER) FROM", s, flags=re.I | re.S)
    s = re.sub(r"\bUSER\b", f"'{OWNER}'", s)
    # `... ) WHERE ROWNUM <= n` at the very end -> LIMIT n
    s = re.sub(r"\bWHERE\s+ROWNUM\s*<=\s*(\d+)\s*$", r"LIMIT \1", s.strip(), flags=re.I)
    # a ROWNUM cap left inside the statement (the person's own query): drop it and cap the whole result instead
    m = re.search(r"\bROWNUM\s*(<=|<)\s*(\d+)", s, re.I)
    if m:
        n = int(m.group(2)) - (1 if m.group(1) == "<" else 0)
        s = re.sub(r"\bWHERE\s+ROWNUM\s*(<=|<)\s*\d+\s+AND\b", "WHERE", s, flags=re.I)
        s = re.sub(r"\s+AND\s+ROWNUM\s*(<=|<)\s*\d+", "", s, flags=re.I)
        s = re.sub(r"\bWHERE\s+ROWNUM\s*(<=|<)\s*\d+", "", s, flags=re.I)
        if not re.search(r"\bLIMIT\s+\d+\s*$", s, re.I):
            s = f"{s} LIMIT {n}"
    return s


def run(sql: str, params: Optional[dict] = None, info: Optional[dict] = None) -> List[tuple]:
    if _SYS.search(sql) and re.search(r"\bFROM\s+DUAL\b", sql, re.I):
        if info is not None:
            info["version"] = "19.0.0.0.0 (simulated)"
        return [(OWNER, "FAKEPDB", "fakeora", "FAKEDB")]
    if not re.match(r"^\s*(select|with)\b", sql, re.I):
        raise RuntimeError("ORA-00900: invalid SQL statement (the simulated database is read-only)")
    q = translate(sql)
    c = _conn()
    with _lock:
        try:
            cur = c.execute(q, params or {})
            if info is not None:
                info["version"] = "19.0.0.0.0 (simulated)"
                if cur.description:
                    info["columns"] = [d[0].upper() for d in cur.description]
            rows = cur.fetchall()
        except sqlite3.OperationalError as e:
            m = str(e)
            if m.startswith("no such column"):
                raise RuntimeError(f"ORA-00904: invalid identifier ({m})")
            if m.startswith("no such table"):
                raise RuntimeError(f"ORA-00942: table or view does not exist ({m})")
            raise RuntimeError(f"ORA-00933: {m}")
    return [tuple(r) for r in rows]


def reset() -> None:
    """Test helper: drop the in-memory database so the next call re-seeds it."""
    global _db
    with _lock:
        _db = None
