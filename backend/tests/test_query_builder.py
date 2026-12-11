"""Visual Query Builder engine: identifiers come only from the dictionary, values only as binds, operators follow the column type."""
import os
import re
import sys
from datetime import datetime
from decimal import Decimal

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
import query_builder as Q  # noqa: E402


def _cat():
    pos = Q.Table("NSC", "NSC_TCCPOSITIONS", {c.name: c for c in [
        Q.Column("CISIN", "CHAR"), Q.Column("NCPTEOMSB", "CHAR"), Q.Column("CIDADC", "CHAR"),
        Q.Column("SHORTSELLPOS", "NUMBER"), Q.Column("OWNERSHIPPOS", "NUMBER"), Q.Column("SECRET", "VARCHAR2")]})
    ref = Q.Table("NSC", "NSC_TVALREF", {c.name: c for c in [Q.Column("CVAL", "CHAR"), Q.Column("QMAXAC", "NUMBER"), Q.Column("DCRE", "DATE")]})
    tr = Q.Table("NSC", "NSC_TTRAN", {c.name: c for c in [Q.Column("CVAL", "CHAR"), Q.Column("HTRAN", "TIMESTAMP(6)"), Q.Column("PTRAN", "NUMBER")]})
    cat = {}
    for t in (pos, ref, tr):
        cat[t.full] = t
        cat[t.name] = t
    return cat


REL = [Q.Relation("POS_REF", "NSC.NSC_TCCPOSITIONS", ("CISIN",), "NSC.NSC_TVALREF", ("CVAL",), "approved")]
GEN = Q.PROFILES["general"]


def test_spec_example_single_table_with_binds():
    d = {"tables": [{"name": "NSC_TVALREF", "alias": "I"}], "select": [{"table": "I", "column": "CVAL"}, {"table": "I", "column": "QMAXAC"}],
         "filters": {"op": "AND", "items": [{"column": "CVAL", "operator": "=", "value": "فولاد"}, {"column": "QMAXAC", "operator": ">=", "value": 1000}]},
         "limit": 1000}
    b = Q.build_select(d, _cat(), [], GEN)
    assert b.sql == ("SELECT * FROM (SELECT I.CVAL, I.QMAXAC FROM NSC.NSC_TVALREF I WHERE I.CVAL = :p1 AND I.QMAXAC >= :p2) WHERE ROWNUM <= 1001")
    assert b.binds == {"p1": "فولاد", "p2": 1000}


def test_nested_groups_and_or():
    d = {"tables": [{"name": "NSC_TCCPOSITIONS"}], "select": [{"column": "CISIN"}],
         "filters": {"op": "AND", "items": [{"op": "OR", "items": [{"column": "CIDADC", "operator": "=", "value": "BRK001"},
                                                                    {"column": "CIDADC", "operator": "=", "value": "BRK002"}]},
                                            {"column": "OWNERSHIPPOS", "operator": ">", "value": "0"}]}}
    b = Q.build_select(d, _cat(), [], GEN)
    assert "WHERE (T1.CIDADC = :p1 OR T1.CIDADC = :p2) AND T1.OWNERSHIPPOS > :p3" in b.sql
    assert b.binds == {"p1": "BRK001", "p2": "BRK002", "p3": 0}


def test_injection_attempts_never_reach_the_sql_text():
    evil = "x' OR '1'='1"
    d = {"tables": [{"name": "NSC_TCCPOSITIONS"}], "filters": {"op": "AND", "items": [{"column": "CISIN", "operator": "=", "value": evil}]}}
    b = Q.build_select(d, _cat(), [], GEN)
    assert evil not in b.sql and b.binds["p1"] == evil
    for bad in ["CISIN; DROP TABLE X", "CISIN--", "(SELECT 1 FROM DUAL)", "CISIN OR 1=1"]:
        with pytest.raises(Q.QbError):
            Q.build_select({"tables": [{"name": "NSC_TCCPOSITIONS"}], "select": [{"column": bad}]}, _cat(), [], GEN)
    with pytest.raises(Q.QbError):
        Q.build_select({"tables": [{"name": "DUAL; DELETE FROM NSC_TOMA"}]}, _cat(), [], GEN)
    with pytest.raises(Q.QbError):
        Q.build_select({"tables": [{"name": "NSC_TCCPOSITIONS"}], "filters": {"items": [{"column": "CISIN", "operator": "= 1 OR 1 =", "value": 1}]}}, _cat(), [], GEN)


def test_unknown_tables_and_columns_are_refused():
    with pytest.raises(Q.QbError, match="not available"):
        Q.build_select({"tables": [{"name": "USERS"}]}, _cat(), [], GEN)
    with pytest.raises(Q.QbError, match="no column"):
        Q.build_select({"tables": [{"name": "NSC_TCCPOSITIONS"}], "select": [{"column": "PASSWORD"}]}, _cat(), [], GEN)


def test_operators_follow_the_data_type():
    with pytest.raises(Q.QbError, match="cannot be used"):
        Q.build_select({"tables": [{"name": "NSC_TCCPOSITIONS"}], "filters": {"items": [{"column": "OWNERSHIPPOS", "operator": "CONTAINS", "value": "1"}]}}, _cat(), [], GEN)
    with pytest.raises(Q.QbError, match="not a number"):
        Q.build_select({"tables": [{"name": "NSC_TCCPOSITIONS"}], "filters": {"items": [{"column": "OWNERSHIPPOS", "operator": "=", "value": "abc"}]}}, _cat(), [], GEN)
    assert "LIKE" in Q.operators_for("text") and "LIKE" not in Q.operators_for("number") and "IN" not in Q.operators_for("date")


def test_text_operators_escape_wildcards():
    b = Q.build_select({"tables": [{"name": "NSC_TCCPOSITIONS"}], "filters": {"items": [
        {"column": "CISIN", "operator": "CONTAINS", "value": "50%_x"}, {"column": "CIDADC", "operator": "STARTS WITH", "value": "BR"},
        {"column": "NCPTEOMSB", "operator": "ENDS WITH", "value": "9"}]}}, _cat(), [], GEN)
    assert b.binds == {"p1": "%50\\%\\_x%", "p2": "BR%", "p3": "%9"} and b.sql.count("ESCAPE '\\'") == 3


def test_in_list_from_excel_paste_is_deduplicated():
    b = Q.build_select({"tables": [{"name": "NSC_TCCPOSITIONS"}], "filters": {"items": [
        {"column": "CIDADC", "operator": "IN", "value": "BRK001\r\nBRK002\tBRK001\n\nBRK003"}]}}, _cat(), [], GEN)
    assert "T1.CIDADC IN (:p1, :p2, :p3)" in b.sql and list(b.binds.values()) == ["BRK001", "BRK002", "BRK003"]


def test_between_null_and_dates():
    b = Q.build_select({"tables": [{"name": "NSC_TTRAN"}], "filters": {"items": [
        {"column": "HTRAN", "operator": "BETWEEN", "value": ["2026-11-28 09:00", "2026-11-28T12:30:00"]},
        {"column": "PTRAN", "operator": "IS NOT NULL", "value": "ignored"}]}}, _cat(), [], GEN)
    assert "T1.HTRAN BETWEEN :p1 AND :p2 AND T1.PTRAN IS NOT NULL" in b.sql
    assert b.binds == {"p1": datetime(2026, 11, 28, 9, 0), "p2": datetime(2026, 11, 28, 12, 30)}
    with pytest.raises(Q.QbError, match="not a date"):
        Q.build_select({"tables": [{"name": "NSC_TTRAN"}], "filters": {"items": [{"column": "HTRAN", "operator": ">", "value": "yesterday"}]}}, _cat(), [], GEN)


def test_decimals_keep_their_precision():
    b = Q.build_select({"tables": [{"name": "NSC_TTRAN"}], "filters": {"items": [{"column": "PTRAN", "operator": "=", "value": "12345.000001"}]}}, _cat(), [], GEN)
    assert b.binds["p1"] == Decimal("12345.000001")


def test_joins_only_along_known_relations():
    d = {"tables": [{"name": "NSC_TCCPOSITIONS", "alias": "P"}, {"name": "NSC_TVALREF", "alias": "R"}],
         "select": [{"table": "P", "column": "NCPTEOMSB"}, {"table": "R", "column": "QMAXAC"}],
         "joins": [{"left": "P", "right": "R", "type": "LEFT"}]}
    b = Q.build_select(d, _cat(), REL, GEN)
    assert "FROM NSC.NSC_TCCPOSITIONS P LEFT OUTER JOIN NSC.NSC_TVALREF R ON P.CISIN = R.CVAL" in b.sql
    with pytest.raises(Q.QbError, match="no known relationship"):
        Q.build_select({**d, "tables": [{"name": "NSC_TCCPOSITIONS", "alias": "P"}, {"name": "NSC_TTRAN", "alias": "R"}],
                        "select": [{"table": "P", "column": "CISIN"}]}, _cat(), REL, GEN)
    with pytest.raises(Q.QbError, match="joined"):
        Q.build_select({**d, "joins": []}, _cat(), REL, GEN)


def test_positions_profile_restricts_tables_columns_and_joins():
    P = Q.PROFILES["positions"]
    b = Q.build_select({"tables": [{"name": "NSC_TCCPOSITIONS"}]}, _cat(), [], P)
    assert [c["column"] for c in b.columns] == list(Q.POSITION_COLUMNS)              # SECRET is not offered, and never SELECT *
    with pytest.raises(Q.QbError):
        Q.build_select({"tables": [{"name": "NSC_TCCPOSITIONS"}], "select": [{"column": "SECRET"}]}, _cat(), [], P)
    with pytest.raises(Q.QbError):
        Q.build_select({"tables": [{"name": "NSC_TVALREF"}]}, _cat(), [], P)


def test_row_caps_and_paging():
    b = Q.build_select({"tables": [{"name": "NSC_TCCPOSITIONS"}], "limit": 10 ** 9, "offset": 50}, _cat(), [], Q.PROFILES["scenario"])
    assert b.limit == 200 and b.offset == 50 and b.sql.endswith("ROWNUM <= 251")


def test_system_schemas_are_never_offered():
    sys_t = Q.Table("SYS", "USER$", {"NAME": Q.Column("NAME", "VARCHAR2")})
    assert not GEN.allows_table(sys_t)


def test_filter_only_for_callers_with_their_own_select():
    cat = _cat()
    scope = Q.Scope({"P": cat["NSC_TCCPOSITIONS"]}, Q.PROFILES["positions"])
    w, binds = Q.build_filter({"op": "OR", "items": [{"column": "CISIN", "operator": "IN", "value": ["IRO1", "IRO2"]},
                                                     {"column": "OWNERSHIPPOS", "operator": "BETWEEN", "value": [1, 9]}]}, scope)
    assert w == "P.CISIN IN (:p1, :p2) OR P.OWNERSHIPPOS BETWEEN :p3 AND :p4" and binds == {"p1": "IRO1", "p2": "IRO2", "p3": 1, "p4": 9}


def test_approved_relations_are_validated():
    ok = Q.approved_relations('[{"name": "R1", "left": "NSC.A", "left_columns": ["X"], "right": "NSC.B", "right_columns": ["Y"]}]')
    assert ok and ok[0].left_cols == ("X",)
    assert Q.approved_relations('[{"left": "NSC.A; DROP", "left_columns": ["X"], "right": "NSC.B", "right_columns": ["Y"]}]') == []
    assert Q.approved_relations("not json") == []


def test_positions_panel_filter_uses_the_static_layout():
    scope = Q.Scope({"NSC_TCCPOSITIONS": Q.POSITIONS_TABLE}, Q.PROFILES["positions"])
    w, b = Q.build_filter({"op": "AND", "items": [{"column": "CIDADC", "operator": "STARTS WITH", "value": "BRK"},
                                                  {"column": "OWNERSHIPPOS", "operator": ">", "value": "100"}]}, scope)
    assert w == "NSC_TCCPOSITIONS.CIDADC LIKE :p1 ESCAPE '\\' AND NSC_TCCPOSITIONS.OWNERSHIPPOS > :p2" and b == {"p1": "BRK%", "p2": 100}


def test_stored_scenario_filters_are_checked_for_shape():
    ok = Q.check_filter_shape({"op": "or", "items": [{"column": "cidadc", "operator": "in", "value": ["A", "B"]}, {"op": "AND", "items": []}]})
    assert ok == {"op": "OR", "items": [{"column": "CIDADC", "operator": "IN", "value": ["A", "B"]}, {"op": "AND", "items": []}]}
    for bad in [{"op": "XOR", "items": []}, {"items": [{"column": "A;B", "operator": "="}]}, {"items": [{"column": "A", "operator": "UNION"}]}]:
        with pytest.raises(Q.QbError):
            Q.check_filter_shape(bad)


def test_scenario_db_check_with_a_filter_uses_binds():
    import asyncio
    from scenarios import dbcheck, engine
    entry = engine.validate_db([{"table": "NSC_TCCPOSITIONS", "column": "OWNERSHIPPOS", "expected": "100",
                                 "filter": {"op": "AND", "items": [{"column": "NCPTEOMSB", "operator": "=", "value": "ACC0101"}]}}])[0]
    seen = {}

    async def fake_meta(creds, name):
        return _cat()["NSC_TCCPOSITIONS"]

    async def execute(creds, sql, params):
        seen["sql"], seen["params"] = sql, params
        return [(100,), (100.0,)]
    orig = Q.table_meta
    Q.table_meta = fake_meta
    try:
        r = asyncio.run(dbcheck.check_one(None, entry, execute))
    finally:
        Q.table_meta = orig
    assert r["result"] == "pass" and seen["params"] == {"p1": "ACC0101"} and "ACC0101" not in seen["sql"]
    assert seen["sql"] == "SELECT * FROM (SELECT T1.OWNERSHIPPOS FROM NSC.NSC_TCCPOSITIONS T1 WHERE T1.NCPTEOMSB = :p1) WHERE ROWNUM <= 201"


# ---- what the conditions MEAN: the generated SQL is executed (SQLite) and compared with a plain-Python reading of each condition ----
def _sem_table():
    import random
    rnd = random.Random(7)
    rows = []
    for i in range(240):
        rows.append({
            "ID": i,
            "QTY": rnd.choice([None, 0, 5, 10, 50, 100, 250]),
            "NAME": rnd.choice([None, "ALPHA", "beta", "Gamma_1", "50%", "ALPHA2", ""]) if i % 17 else None,
            "DT": rnd.choice([None, datetime(2026, 1, 4, 23, 59, 59), datetime(2026, 1, 5, 0, 0), datetime(2026, 1, 5, 9, 30),
                              datetime(2026, 1, 5, 23, 59, 59), datetime(2026, 1, 6, 0, 0), datetime(2026, 1, 7, 12, 0)]),
        })
    return rows


_SEM_COLS = {"ID": "NUMBER", "QTY": "NUMBER", "NAME": "VARCHAR2", "DT": "DATE"}


def _ref(cond, row):
    """The intended meaning of one condition, in Python (None = an empty value)."""
    from datetime import timedelta
    c, op, v = cond["column"], cond["operator"], cond.get("value")
    x = row[c]
    if op == "IS NULL":
        return x is None
    if op == "IS NOT NULL":
        return x is not None
    neg = op in ("!=", "NOT IN", "NOT LIKE", "NOT BETWEEN")
    if x is None:
        return neg                                  # an empty value is "not 5", never "5"
    if c == "DT":
        day = lambda s: datetime.strptime(s, "%Y-%m-%d")  # noqa: E731
        if op in ("BETWEEN", "NOT BETWEEN"):
            inside = day(v[0]) <= x < day(v[1]) + timedelta(days=1)
            return inside if op == "BETWEEN" else not inside
        d0 = day(v); d1 = d0 + timedelta(days=1)
        return {"=": d0 <= x < d1, "!=": not (d0 <= x < d1), ">": x >= d1, ">=": x >= d0, "<": x < d0, "<=": x < d1}[op]
    if op in ("IN", "NOT IN"):
        vals = [type(x)(y) for y in v]
        return (x in vals) if op == "IN" else (x not in vals)
    if op in ("BETWEEN", "NOT BETWEEN"):
        inside = v[0] <= x <= v[1]
        return inside if op == "BETWEEN" else not inside
    if op == "CONTAINS":
        return str(v) in x
    if op == "STARTS WITH":
        return x.startswith(str(v))
    return {"=": x == v, "!=": x != v, ">": x > v, ">=": x >= v, "<": x < v, "<=": x <= v}[op]


def _ref_group(g, row):
    vals = [(_ref_group(it, row) if "items" in it else _ref(it, row)) for it in g["items"]]
    if not vals:
        return True
    r = all(vals) if g["op"] == "AND" else any(vals)
    return (not r) if g.get("negate") else r


def _random_cond(rnd):
    c = rnd.choice(list(_SEM_COLS))
    if c in ("ID", "QTY"):
        op = rnd.choice(["=", "!=", ">", ">=", "<", "<=", "IN", "NOT IN", "BETWEEN", "NOT BETWEEN", "IS NULL", "IS NOT NULL"])
        v = rnd.choice([0, 5, 10, 50, 100])
        if op in ("IN", "NOT IN"):
            v = rnd.sample([0, 5, 10, 50, 100, 250], 2)
        if op in ("BETWEEN", "NOT BETWEEN"):
            v = sorted(rnd.sample([0, 5, 10, 50, 100, 250], 2))
    elif c == "NAME":
        op = rnd.choice(["=", "!=", "IN", "NOT IN", "CONTAINS", "STARTS WITH", "IS NULL", "IS NOT NULL"])
        v = rnd.choice(["ALPHA", "beta", "50%", "a", "_"])
        if op in ("IN", "NOT IN"):
            v = rnd.sample(["ALPHA", "beta", "Gamma_1", "50%"], 2)
    else:
        op = rnd.choice(["=", "!=", ">", ">=", "<", "<=", "BETWEEN", "NOT BETWEEN", "IS NULL", "IS NOT NULL"])
        v = rnd.choice(["2026-01-04", "2026-01-05", "2026-01-06"])
        if op in ("BETWEEN", "NOT BETWEEN"):
            v = sorted(rnd.sample(["2026-01-04", "2026-01-05", "2026-01-06", "2026-01-07"], 2))
    return {"column": c, "operator": op, "value": v}


def _random_group(rnd, depth=0):
    items = []
    for _ in range(rnd.randint(1, 3)):
        items.append(_random_group(rnd, depth + 1) if depth < 2 and rnd.random() < 0.3 else _random_cond(rnd))
    return {"op": rnd.choice(["AND", "OR"]), "items": items, **({"negate": True} if rnd.random() < 0.3 else {})}


def test_filters_mean_what_they_say_including_empty_values_and_whole_days():
    import random
    import sqlite3
    rows = _sem_table()
    db = sqlite3.connect(":memory:")
    db.execute("PRAGMA case_sensitive_like = ON")                # as Oracle's LIKE
    db.execute("CREATE TABLE S (ID INTEGER, QTY INTEGER, NAME TEXT, DT TEXT)")
    db.executemany("INSERT INTO S VALUES (?, ?, ?, ?)", [(r["ID"], r["QTY"], r["NAME"], r["DT"].isoformat(sep=" ") if r["DT"] else None) for r in rows])
    t = Q.Table("", "S", {n: Q.Column(n, ty) for n, ty in _SEM_COLS.items()})
    scope = Q.Scope({"S": t}, GEN)

    def run(g):
        where, binds = Q.build_filter(g, scope)
        assert set(binds) == set(re.findall(r":(p\d+)", where)), "every bind is used, and only once"   # Oracle: ORA-01036 otherwise
        b = {k: (v.isoformat(sep=" ") if isinstance(v, datetime) else v) for k, v in binds.items()}
        return {r[0] for r in db.execute("SELECT ID FROM S" + (f" WHERE {where}" if where else ""), b)}

    every = {r["ID"] for r in rows}
    rnd = random.Random(2026)
    for n in range(400):
        g = _random_group(rnd)
        got = run(g)
        want = {r["ID"] for r in rows if _ref_group(g, r)}
        assert got == want, f"#{n} {g}\n{Q.build_filter(g, scope)}"
        # "exclude these" is the exact complement: together the group and its negation cover every row, once
        assert run({**g, "negate": not g.get("negate")}) == every - got
    # the spelled-out cases a person would try
    assert run({"op": "AND", "items": [{"column": "DT", "operator": "=", "value": "2026-01-05"}]}) == \
        {r["ID"] for r in rows if r["DT"] and r["DT"].date().isoformat() == "2026-01-05"}
    assert run({"op": "AND", "items": [{"column": "QTY", "operator": "!=", "value": 5}]}) == {r["ID"] for r in rows if r["QTY"] != 5}


def test_negative_conditions_keep_empty_values_only_where_a_column_can_be_empty():
    t = Q.Table("", "S", {"A": Q.Column("A", "NUMBER", nullable=True), "B": Q.Column("B", "NUMBER", nullable=False)})
    scope = Q.Scope({"S": t}, GEN)
    w, _ = Q.build_filter({"op": "AND", "items": [{"column": "A", "operator": "!=", "value": 1}, {"column": "B", "operator": "NOT IN", "value": [1, 2]}]}, scope)
    assert w == "(S.A != :p1 OR S.A IS NULL) AND S.B NOT IN (:p2, :p3)"
    w, b = Q.build_filter({"op": "AND", "items": [{"column": "B", "operator": "NOT BETWEEN", "value": [1, 9]}], "negate": True}, scope)
    assert w == "CASE WHEN (S.B NOT BETWEEN :p1 AND :p2) THEN 1 ELSE 0 END = 0" and b == {"p1": 1, "p2": 9}
