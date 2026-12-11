"""Advanced message builder: cross fields only for a cross order, repeating groups with a chosen count."""
import asyncio, os, sys
import pytest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
from routers import msggen as G

run = asyncio.run


def tpl(fam, t, side="A", repeats=""):
    return run(G.template(fam, t, side, repeats, {}))


def build(fam, t, **kw):
    return run(G.build({"family": fam, "message_type": t, "values": {}, **kw}, {}))


@pytest.mark.parametrize("t", ["0001", "0002"])
def test_plain_orders_have_no_cross_fields(t):
    for side in ("A", "V", "MIX"):
        x = tpl("SLE", t, side)
        assert not any("cross" in f["key"] for f in x["fields"]) and x["size"] == 227
        assert build("SLE", t, side=side)["app_length"] == 227
    c = tpl("SLE", t, "2")
    assert sum("cross" in f["key"] for f in c["fields"]) == 11 and c["size"] == 311 and build("SLE", t, side="2")["app_length"] == 311


def test_the_side_chosen_is_the_default_of_the_side_field():
    assert tpl("SLE", "0001", "V")["defaults"]["ISensOM"] == "V" and tpl("SLE", "0001", "2")["defaults"]["ISensOM"] == "2"


@pytest.mark.parametrize("t", ["0103", "0105"])
def test_underlyings_follow_the_chosen_count(t):
    for n in (1, 3, 40):
        x = tpl("SLE", t, repeats=f'{{"AdonProdCpsTran": {n}}}')
        assert x["groups"][0]["count"] == n and x["groups"][0]["max"] == 40
        assert x["defaults"]["ZProdCpsTran"] == str(n).zfill(2)                       # "number of underlyings" follows the count
        assert sum(f["key"].startswith("AdonProdCpsTran[") for f in x["fields"]) % n == 0
        got = build("SLE", t, repeats={"AdonProdCpsTran": n})["app_length"]
        assert got == x["size"]
    assert build("SLE", "0105", repeats={"AdonProdCpsTran": 40})["app_length"] == 1627      # the registry's maximum
    assert build("SLE", "0105", repeats={"AdonProdCpsTran": 1})["app_length"] == 227 + 35


def test_default_is_one_occurrence_not_forty():
    x = tpl("SLE", "0105")
    assert x["groups"][0]["count"] == 1
    assert {f["key"].split(G.DELIM)[0] for f in x["fields"] if f["key"].startswith("AdonProdCpsTran[")} == {"AdonProdCpsTran[0]"}


def test_counts_are_clamped_and_validated():
    assert tpl("SLE", "0105", repeats='{"AdonProdCpsTran": 999}')["groups"][0]["count"] == 40
    assert tpl("SLE", "0105", repeats='{"AdonProdCpsTran": 0}')["groups"][0]["count"] == 1
    from fastapi import HTTPException
    with pytest.raises(HTTPException):
        tpl("SLE", "0105", repeats="not json")


def test_rlc_repeating_groups_keep_a_fixed_layout():
    for code in ("04", "39", "52", "53", "A5"):
        x = tpl("RLC", code, repeats='{"AHPhaGrcSea": 2, "ACapValIdxRecord": 2, "AMeLim": 2, "CProdCpsProdYCbn": 2, "AKProdCpsProdYCbn": 2}')
        assert x["groups"] and all(1 <= g["count"] <= g["max"] for g in x["groups"])
        assert build("RLC", code, repeats={g["name"]: 2 for g in x["groups"]})["app_length"] == G._Rlc.size(code)      # unused occurrences stay blank


def test_parsing_still_sees_every_occurrence():
    assert sum(f["key"].startswith("AdonProdCpsTran[") for f in G._Sle.fields("0105")) > 40          # full structure when no repeat counts are given
