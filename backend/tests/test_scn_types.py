import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
"""Order types 0001 / 0002 / 0003: which response codes mean accepted or rejected, which response fields are compared."""
import numpy as np

from scenarios import engine as E
from scenarios.fields import OrderFields, field_catalog, is_datetime, parse_expected, display_value


def test_policy_profile_selects_fields_per_order_type_and_leaves_dates_out_by_default():
    base = E.Policy()
    assert base._mode("0172", "DSaiOM")[0] == E.Policy.IGNORE and base._mode("0172", "QTitTotOM")[0] == E.Policy.EXACT
    pol = E.Policy(None, {"0001": {"mode": "selected", "fields": ["0172.QTitTotOM", "0172.DSaiOM"]}})
    assert pol._mode("0172", "QTitTotOM", "0001")[0] == E.Policy.EXACT
    assert pol._mode("0172", "DSaiOM", "0001")[0] == E.Policy.EXACT          # a date chosen on purpose is compared
    assert pol._mode("0172", "ISensOM", "0001")[0] == E.Policy.IGNORE
    assert pol._mode("0172", "ISensOM", "0002")[0] == E.Policy.EXACT          # other order types keep "all, without dates and times"
    assert pol._mode("0172", "DSaiOM", "0002")[0] == E.Policy.IGNORE
    assert pol.hash() != base.hash() and E.Policy(None, {"0001": {"mode": "all", "fields": []}}).hash() == base.hash()
    assert len(pol.compiled("0172", "0001")) == 2 and len(pol.compiled("0172", "0002")) > 2


def test_dates_and_times_come_from_the_message_definitions():
    cat = {f["name"]: f for f in field_catalog("0172")}
    assert cat["DSaiOM"]["datetime"] and not cat["QTitTotOM"]["datetime"]
    assert is_datetime("0172", "DSaiOM") and not is_datetime("0172", "ISensOM")


def test_cancel_orders_are_read_with_their_own_layout():
    msg = "REF0000000000001" + "0003" + "20261114" + "000001" + "BROKER01" + "FR0000000001" + "A"
    f = OrderFields(msg)
    assert (f.mt, f.isin, f.side, f.broker, f.qty) == ("0003", "FR0000000001", "A", "BROKER01", 0)


def test_accept_and_reject_codes_can_be_set_per_order_type():
    g = E.Grade(3)
    g.sig_names = ["", "0172", "0144", "0182"]
    g.sig[:] = [1, 2, 3]
    g.acc[:] = [1, 0, 0]
    g.rej[:] = [0, 1, 1]
    t = E.OrderTable(3)
    t.mtype[:] = [1, 1, 3]
    assert list(E.actual_pass_fail(g)) == [1, 2, 2]
    types = {"0001": {"accept": ["0144"], "reject": ["0172"]}, "0003": {"accept": ["0182"], "reject": ["0144"]}}
    # the 0001 orders are judged by the codes chosen for 0001; the 0003 order treats a 0182 as accepted
    assert list(E.actual_pass_fail(g, t, types)) == [2, 1, 1]


def test_expected_values_are_typed_the_way_people_read_them():
    assert parse_expected("p", "10.5") == "10500000" and display_value("p", "10500000") == "10.5"
    assert parse_expected("n", "000100") == "100" and parse_expected("a", " X ") == "X"


def test_type_outcome_is_the_weakest_expectation():
    t = E.OrderTable(4)
    t.mtype[:] = [1, 1, 2, 3]
    t.cohort[:] = [0, 0, 0, 0]
    t.cohort_sizes = [4]
    doc = E.validate_expected({"default": None, "cohorts": {}, "ranges": [[1, 1, "fail"]], "types": {"0001": {"outcome": "pass"}, "0003": {"outcome": "fail"}}}, 4, 1)
    assert list(E.expected_array(doc, t)) == [1, 2, 0, 2]


def test_validation_refuses_unknown_types_fields_and_odd_sql_names():
    for bad in ({"types": {"0009": {}}}, {"types": {"0001": {"compare": {"mode": "x"}}}}, {"db": [{"table": "T; DROP", "column": "C", "expected": "1"}]},
                {"db": [{"table": "T", "column": "C D", "expected": "1"}]}, {"order_fields": {"7": [{"msg": "0172", "field": "QTitTotOM", "value": "1"}]}}):
        try:
            E.validate_expected({"default": None, "cohorts": {}, "ranges": [], **bad}, 4, 1)
        except ValueError:
            continue
        raise AssertionError(bad)
    assert E.validate_expected({"db": [{"table": "owner.tab", "column": "col", "expected": "1"}]}, 4, 1)["db"][0]["table"] == "OWNER.TAB"


def test_db_own_query_and_schema_browser():
    import asyncio
    from scenarios import dbcheck
    from scenarios.engine import validate_db
    assert validate_db([{"query": "select qty from pos where id = 1;", "expected": "10"}])[0]["query"] == "select qty from pos where id = 1"
    for bad in ("delete from t", "select * from t for update", "select 1 from dual; drop table t", "select dbms_lock.sleep(5) from dual", "  "):
        try:
            validate_db([{"query": bad, "expected": "1"}])
        except ValueError:
            continue
        raise AssertionError(bad)
    seen = []

    async def fake(creds, sql, params=None):
        seen.append((sql, params))
        if "all_tab_columns" in sql:
            return [("QTY", "NUMBER")]
        if "all_tables" in sql:
            return [("TCC", "POSITIONS", "table")]
        return [(10,), (10.0,)]
    res = asyncio.run(dbcheck.check_one(None, validate_db([{"query": "SELECT qty FROM pos", "expected": "10"}])[0], fake))
    assert res["result"] == "pass" and "ROWNUM" in seen[-1][0] and seen[-1][1] is None
    assert asyncio.run(dbcheck.find_tables(None, "posi", fake))[0]["name"] == "TCC.POSITIONS"
    assert asyncio.run(dbcheck.find_columns(None, "tcc.positions", fake)) == [{"column": "QTY", "type": "NUMBER"}]
    try:
        asyncio.run(dbcheck.find_tables(None, "p", fake))
    except ValueError:
        pass
    else:
        raise AssertionError("short search accepted")


def test_viewdata_file_becomes_orders_and_answers():
    from scenarios import viewdata as VD
    from scenarios.fakehub import make_order_0001
    from scenarios.fields import build
    o1, o2 = make_order_0001("ORD0000000000001"), make_order_0001("ORD0000000000002", side="V")
    r1 = build("0172", {"LRfIntAdfMsg": "ORD0000000000001", "CFon": "0172", "DSaiOM": "20261114", "NSeqOM": "1", "YMajOmNSC": "A", "CValISIN": "FR0000000001", "QTitTotOM": "100"}, 150)
    stray = build("0172", {"LRfIntAdfMsg": "NOSUCHORDER00001", "CFon": "0172"}, 150)
    admin = " " * 362
    text = "\n".join([f"09:00:00.000 IN  {o1}", f"09:00:00.250 OUT {r1}", admin + o2, f"09:00:01.500 {stray}", "garbage line", ""])
    p = VD.parse(text)
    assert len(p["orders"]) == 2 and p["orders"][1] == o2 and p["sends"][0] == 0 and p["timed"]
    assert [(r[0], r[1], r[2]) for r in p["rows"]] == [(0, 250, "0172")]
    assert p["unmatched"] == 1 and p["unreadable"] == 1
    assert VD.summary(p)["by_type"]["0001"] == 2


def test_viewdata_bursts_keep_the_long_pauses():
    from scenarios.viewdata import segments_from
    t = [0, 10, 20, 5000, 5010, 9000, 9001, 9002, 100000]
    s = segments_from(t, k=3)
    assert [x["count"] for x in s] == [3, 5, 1] and s[1]["gap_ms"] == 4980 and s[2]["gap_ms"] == 90998
    assert len(segments_from(t, k=300)) == 4 and segments_from([]) == [] and segments_from([7])[0]["count"] == 1


def test_order_edit_writes_fixed_width_fields():
    from scenarios.api import FieldEdit, _patch_message
    from scenarios.runner import ScnError
    from scenarios.fakehub import make_order_0001
    m = make_order_0001("ORD0000000000001", qty=101)
    out = _patch_message(m, [FieldEdit(offset=47, length=12, value="777")])
    assert len(out) == len(m) and out[47:59] == "000000000777" and out[:47] == m[:47] and out[59:] == m[59:]
    assert _patch_message(m, [FieldEdit(offset=103, length=8, value="BRK7")])[103:111] == "BRK7    "
    for bad in (FieldEdit(offset=47, length=12, value="1" * 13), FieldEdit(offset=len(m) - 2, length=5, value="1")):
        try:
            _patch_message(m, [bad]); raise AssertionError("accepted")
        except ScnError:
            pass
