"""Design Scenarios engine: grading, fingerprints, comparison, rules, explorer -- driven by the built-in
simulated hub (clean and mutated), so the tester is itself tested (plan section 9)."""
import asyncio, os, random, sys
import numpy as np
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
os.environ.setdefault("ENVIRONMENT", "development")
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://x:y@127.0.0.1:1/z")

from scenarios import engine as E
from scenarios.engine import Policy, OrderTable, Grade
from scenarios.evidence import RunRecorder, encode_chunk, decode_chunk, rows_of
from scenarios.fakehub import SimHub, make_order_0001, price_field


def build_scenario(seed=7):
    rnd = random.Random(seed)
    cohorts = []
    def cohort(n, gen):
        cohorts.append([gen() for _ in range(n)])
    isins = ["FR0000000001", "FR0000000002", "FR0000000003"]
    cohort(1500, lambda: make_order_0001(isin=rnd.choice(isins), side=rnd.choice("AV"), qty=rnd.randint(1, 500),
                                         price=price_field(round(rnd.uniform(9.5, 10.5), 2))))     # crossing flow
    cohort(200, lambda: make_order_0001(isin=isins[0], side="A", qty=rnd.randint(1_000_001, 2_000_000), price=price_field(10)))  # too big
    cohort(150, lambda: make_order_0001(isin=isins[0], side="V", qty=10, price=price_field(rnd.uniform(1001, 2000))))          # above band
    cohort(100, lambda: make_order_0001(isin=isins[1], side="V", qty=10, price=price_field(rnd.uniform(901, 999))))            # clean accepts, mutated rejects
    msgs = [m for c in cohorts for m in c]
    return msgs, [len(c) for c in cohorts]


def run_sim(msgs, sizes, variant="clean", policy=None, start_seq=1):
    hub = SimHub(variant, start_seq=start_seq)
    items = [("%016d" % (i + 1), m) for i, m in enumerate(msgs)]
    table = OrderTable.from_messages(msgs, sizes)
    rows = list(hub.respond(items))
    return table, rows, E.grade_rows(table, ((p, t, d) for p, t, d in rows), policy)


@pytest.fixture(scope="module")
def sc():
    return build_scenario()


def test_layer1_outcomes_and_rules_on_clean_hub(sc):
    msgs, sizes = sc
    table, rows, g = run_sim(msgs, sizes)
    st = g.state(table)
    off = np.cumsum([0] + sizes)
    assert (st[off[1]:off[2]] == E.REJECTED).all() and (g.code[off[1]:off[2]] == 102).all()
    assert (st[off[2]:off[3]] == E.REJECTED).all() and (g.code[off[2]:off[3]] == 103).all()
    assert (st[off[3]:off[4]] != E.REJECTED).all()
    rules = [
        {"kind": "state", "cohort": 1, "state": "rejected", "code": "102"},
        {"kind": "state", "cohort": 2, "state": "rejected", "code": "103"},
        {"kind": "state", "cohort": 3, "state": "rejected", "min_pct": 0, "max_pct": 0},
        {"kind": "count", "cohort": 1, "state": "rejected", "count": 200},
        {"kind": "echo"}, {"kind": "fill_qty"}, {"kind": "fill_price"},
        {"kind": "aggregate", "cohort": 0, "metric": "fills", "op": ">=", "value": 1},
    ]
    res = E.evaluate_rules(g, table, rules)
    assert all(r["pass"] for r in res), [r for r in res if not r["pass"]]
    assert res[4]["checked"] > 1000


def test_rules_fail_when_expectation_is_wrong(sc):
    msgs, sizes = sc
    table, rows, g = run_sim(msgs, sizes)
    res = E.evaluate_rules(g, table, [{"kind": "state", "cohort": 1, "state": "filled"},
                                      {"kind": "count", "cohort": 1, "state": "rejected", "count": 199},
                                      {"kind": "bogus"}])
    assert [r["pass"] for r in res] == [False, False, False]
    assert res[0]["examples"] and res[2]["detail"].startswith("invalid rule")


def test_two_clean_runs_are_identical_despite_volatile_fields(sc):
    msgs, sizes = sc
    _, _, a = run_sim(msgs, sizes)
    _, _, b = run_sim(msgs, sizes)
    c = E.compare_grades(a, b)
    assert c["identical"] and c["diff_orders"] == 0


def test_volatile_fields_matter_only_if_policy_says_so(sc):
    msgs, sizes = sc
    t, rows, _ = run_sim(msgs, sizes)
    # re-time every response: change the response-time field HMsgRepoN of 0172 (offset 84..90)
    bumped = [(p, mt, (d[:84] + "235959" + d[90:]) if mt == "0172" else d) for p, mt, d in rows]
    strict = Policy({"HMsgRepoN": {"mode": "exact"}})
    a = E.grade_rows(t, rows, strict)
    b = E.grade_rows(t, bumped, strict)
    assert E.compare_grades(a, b)["diff_orders"] > 0
    assert E.compare_grades(E.grade_rows(t, rows), E.grade_rows(t, bumped))["identical"]
    # a pattern policy accepts any value that fits
    pat = Policy({"0172.HMsgRepoN": {"mode": "pattern", "pattern": r"\d{6}"}})
    assert E.compare_grades(E.grade_rows(t, rows, pat), E.grade_rows(t, bumped, pat))["identical"]


def test_mutated_hub_is_flagged_and_only_what_changed(sc):
    msgs, sizes = sc
    table, rows_a, ga = run_sim(msgs, sizes, "clean")
    _, rows_b, gb = run_sim(msgs, sizes, "mutated")
    cmp = E.compare_grades(ga, gb)
    assert not cmp["identical"]
    pos = set(int(p) for p in cmp["positions"])
    off = np.cumsum([0] + sizes)
    band = set(range(off[3], off[4]))                     # cohort 3: accepted -> rejected
    assert band <= pos
    classes = E.diff_classes(E.collect(rows_a, pos), E.collect(rows_b, pos), sorted(pos))
    descs = [c["description"] for c in classes]
    sig = [c for c in classes if c["key"] == "signature|0172|0144"]
    assert sig and sig[0]["count"] == len(band)                       # the changed reject rule
    fld = [c for c in classes if c["kind"] == "field" and "PTran" in c["description"]]
    assert fld, descs                                                  # the different fill price
    # nothing else differs: cohorts 1 (too big) and 2 (above band) are untouched
    assert not (pos & set(range(off[1], off[3])))
    # and every flagged order is explained by one of the two mutations
    explained = set(band)
    for c in fld:
        explained |= set(c["positions"])
    assert pos <= explained or len(fld[0]["positions"]) == 2000       # positions list is capped at 2000/class


def test_cleanliness_probe_exposes_a_hub_that_is_not_fresh(sc):
    msgs, sizes = sc
    _, _, fresh = run_sim(msgs, sizes)
    _, _, dirty = run_sim(msgs, sizes, start_seq=5000)
    assert fresh.meta["probe"]["min_nseq"] == 1 and dirty.meta["probe"]["min_nseq"] == 5000
    # host order numbers are exact by default, so a dirty hub also shows up as a real difference
    assert not E.compare_grades(fresh, dirty)["identical"]


def test_explorer_finds_the_quantity_boundary(sc):
    msgs, sizes = sc
    table, _, g = run_sim(msgs, sizes)
    out = E.explore(g, table, "qty")
    cols = out["columns"]
    big = [r for r in out["rows"] if r["label"].startswith("1,000,000")][0]
    assert any(c.startswith("rejected 000102") for c in cols)
    ci = [i for i, c in enumerate(cols) if c.startswith("rejected 000102")][0]
    assert big["counts"][ci] == big["total"]                           # everything >= 1,000,000 is rejected
    small = [r for r in out["rows"] if r["label"] == "1..9"][0]
    assert small["counts"][ci] == 0
    side = E.explore(g, table, "side")
    assert {r["label"] for r in side["rows"]} == {"A", "V"}
    with pytest.raises(ValueError):
        E.explore(g, table, "nope")


def test_summary_and_grade_roundtrip(sc):
    msgs, sizes = sc
    table, _, g = run_sim(msgs, sizes)
    s = E.summarize(g, table)
    assert s["orders"] == len(msgs) and len(s["cohorts"]) == 4
    assert sum(o["count"] for o in s["outcomes"]) == len(msgs)
    g2 = Grade.from_bytes(g.to_bytes())
    assert (g2.fp == g.fp).all() and g2.sig_names == g.sig_names and g2.meta == g.meta and g2.cohort_agg == g.cohort_agg
    assert E.compare_grades(g, g2)["identical"]


def test_compare_refuses_different_shapes(sc):
    msgs, sizes = sc
    _, _, a = run_sim(msgs, sizes)
    _, _, b = run_sim(msgs[:100], [100])
    with pytest.raises(ValueError):
        E.compare_grades(a, b)
    t, rows, _ = run_sim(msgs, sizes)
    with pytest.raises(ValueError):
        E.compare_grades(a, E.grade_rows(t, rows, Policy({"NSeqOM": {"mode": "ignore"}})))


def test_policy_validation():
    with pytest.raises(ValueError):
        Policy({"X": {"mode": "weird"}})
    with pytest.raises(Exception):
        Policy({"X": {"mode": "pattern", "pattern": "("}})


def test_evidence_codec_and_recorder_pairing(sc):
    rows = [(5, 12, "0172", "A" * 289), (0, 13, "0105", "B" * 227), (9, 99, "0144", "é" * 3)]
    back = list(decode_chunk(encode_chunk(rows)))
    assert [(a, b, c) for a, b, c, _ in back] == [(5, 12, "0172"), (0, 13, "0105"), (9, 99, "0144")]
    assert back[2][3] == "é" * 3

    async def go():
        stored = {}
        async def sink(seq, n, _, blob):
            stored[seq] = blob
        r = RunRecorder("t", sink, chunk_rows=10)
        r.add_ids(0, ["%016d" % i for i in range(100, 150)])        # positions 0..49 = ids 100..149
        r.add_ids(50, ["%016d" % i for i in range(300, 330)])       # positions 50..79 = ids 300..329
        for i in [100, 149, 150, 299, 300, 329, 330, 125]:
            r.on_response("%016d" % i, "0172", "x")
        r.on_response("not-a-number", "0172", "x")
        r.on_response("0000000000000000", "0172", "x")
        info = await r.close()
        assert info["responses"] == 5
        got = [p for p, _, _ in rows_of(stored[k] for k in sorted(stored))]
        assert got == [0, 49, 50, 79, 25]
        r.on_response("%016d" % 101, "0172", "x")                    # after close: ignored
        assert r.count == 5
    asyncio.run(go())


def test_recorder_splits_non_consecutive_ids():
    async def go():
        async def sink(*a): pass
        r = RunRecorder("t", sink)
        r.add_ids(0, ["0000000000000010", "0000000000000011", "0000000000000020"])
        assert r.blocks == [(10, 2, 0), (20, 1, 2)]
    asyncio.run(go())
