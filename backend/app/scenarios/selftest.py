"""Self-test of the engine against the built-in simulated hub (no database, no real hub).

The plan's "how the tester itself is tested": a clean hub must reproduce itself exactly; a mutated hub (a changed
reject rule, a different fill price) must be flagged -- exactly those differences and nothing else; a hub that is
not fresh must show up in the cleanliness probe.  Used by CI and by the "Self-test" button of the tab.
"""
from __future__ import annotations

import random
import time
from typing import List

import numpy as np

from . import engine as E
from .fakehub import SimHub, make_order_0001, price_field


def _scenario(n_flow=1200, seed=11):
    rnd = random.Random(seed)
    isins = ["FR0000000001", "FR0000000002", "FR0000000003"]
    flow = [make_order_0001(isin=rnd.choice(isins), side=rnd.choice("AV"), qty=rnd.randint(1, 400), price=price_field(round(rnd.uniform(9.5, 10.5), 2))) for _ in range(n_flow)]
    big = [make_order_0001(isin=isins[0], side="A", qty=rnd.randint(1_000_001, 3_000_000), price=price_field(10)) for _ in range(100)]
    high = [make_order_0001(isin=isins[0], side="V", qty=10, price=price_field(rnd.uniform(1001, 2000))) for _ in range(80)]
    band = [make_order_0001(isin=isins[1], side="V", qty=10, price=price_field(rnd.uniform(901, 999))) for _ in range(60)]
    return flow + big + high + band, [len(flow), len(big), len(high), len(band)]


def _run(msgs, sizes, variant="clean", start_seq=1):
    hub = SimHub(variant, start_seq=start_seq)
    table = E.OrderTable.from_messages(msgs, sizes)
    rows = list(hub.respond([("%016d" % (i + 1), m) for i, m in enumerate(msgs)]))
    return table, rows, E.grade_rows(table, rows)


def run_selftest() -> dict:
    t0 = time.perf_counter()
    msgs, sizes = _scenario()
    off = np.cumsum([0] + sizes)
    checks: List[dict] = []

    def check(name: str, ok: bool, detail: str = ""):
        checks.append({"name": name, "ok": bool(ok), "detail": detail})

    table, rows_a, ga = _run(msgs, sizes)
    st = ga.state(table)
    check("oversize orders are all rejected with code 000102", (st[off[1]:off[2]] == E.REJECTED).all() and (ga.code[off[1]:off[2]] == 102).all())
    check("orders above the price band are all rejected with code 000103", (st[off[2]:off[3]] == E.REJECTED).all() and (ga.code[off[2]:off[3]] == 103).all())
    res = E.evaluate_rules(ga, table, [{"kind": "echo"}, {"kind": "fill_qty"}, {"kind": "fill_price"},
                                       {"kind": "state", "cohort": 1, "state": "rejected", "code": "102"}])
    check("Layer 2 rules (echo, fill quantity, fill price) hold on the clean hub", all(r["pass"] for r in res), "; ".join(r["detail"] for r in res if not r["pass"]))

    _, _, gb = _run(msgs, sizes)
    check("two runs on clean hubs are identical (volatile dates/times ignored)", E.compare_grades(ga, gb)["identical"])

    _, rows_m, gm = _run(msgs, sizes, "mutated")
    cmp = E.compare_grades(ga, gm)
    pos = {int(p) for p in cmp["positions"]}
    band = set(range(int(off[3]), int(off[4])))
    check("the mutated hub is flagged", not cmp["identical"], f"{cmp['diff_orders']} orders differ")
    classes = E.diff_classes(E.collect(rows_a, pos), E.collect(rows_m, pos), sorted(pos))
    sig = [c for c in classes if c["key"] == "signature|0172|0144"]
    check("the changed reject rule is found: exactly the 901-999 orders went from accepted to rejected", bool(sig) and sig[0]["count"] == len(band) and band <= pos,
          sig[0]["description"] if sig else "")
    check("the different fill price is found as a PTran change", any(c["kind"] == "field" and "PTran" in c["description"] for c in classes))
    check("nothing else is flagged (oversize and above-band cohorts are untouched)", not (pos & set(range(int(off[1]), int(off[3])))))

    _, _, gd = _run(msgs, sizes, start_seq=5000)
    check("a hub that is not fresh is exposed by the cleanliness probe", ga.meta["probe"]["min_nseq"] == 1 and gd.meta["probe"]["min_nseq"] == 5000,
          f"fresh starts at {ga.meta['probe']['min_nseq']}, dirty at {gd.meta['probe']['min_nseq']}")

    ex = E.explore(ga, table, "qty")
    ci = [i for i, c in enumerate(ex["columns"]) if c.startswith("rejected 000102")]
    big = [r for r in ex["rows"] if r["label"].startswith("1,000,000")]
    check("the outcome explorer shows the quantity boundary (everything from 1,000,000 up is rejected)",
          bool(ci and big) and big[0]["counts"][ci[0]] == big[0]["total"])
    ok = all(c["ok"] for c in checks)
    return {"ok": ok, "checks": checks, "orders": len(msgs), "seconds": round(time.perf_counter() - t0, 2),
            "note": "Checked against the built-in simulated hub only; it says nothing about the real hub."}
