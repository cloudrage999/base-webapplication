#!/usr/bin/env python3
"""Regenerates layout.json (the SLE field layout, read from the Python definitions so the two can never drift) and
testdata/golden.json (inputs + the exact lines the Python encoder produced) for the Go differential test.

    python3 scripts/gen_golden.py        (run from tools/genworker; needs backend/app importable)
"""
import json, os, random, sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "..", "backend", "app"))
import order_generator as og
from sle_message_parser import SLE0001_0002, SLE0001_0002_FIELDS_WITH_CROSS


def leaves(fields, base=0, path=()):
    out = []
    for f in fields:
        if "filler" in f.name.lower():
            continue
        off = base + f.offset
        occ = range(f.max_occurrences) if f.max_occurrences > 1 else [None]
        for o in occ:
            o_off = off + (o * f.length if o is not None else 0)
            p = path + ((f"{f.name}[{o}]",) if o is not None else (f.name,))
            if f.is_aggregate and f.aggregate_fields:
                out += leaves(f.aggregate_fields, o_off, p)
            else:
                out.append(["_".join(p), o_off, f.length])
    return out


layout = {
    "plain": {"size": SLE0001_0002.MIN_SIZE, "leaves": leaves(SLE0001_0002.FIELDS)},
    "cross": {"size": SLE0001_0002.MAX_SIZE, "leaves": leaves(SLE0001_0002_FIELDS_WITH_CROSS)},
    "admin_size": og.ADMIN_DATA_SIZE, "broker_off": og.BROKER_CODE_ADMIN_OFFSET, "broker_len": og.BROKER_CODE_ADMIN_LENGTH,
}
json.dump(layout, open(os.path.join(HERE, "..", "layout.json"), "w"), separators=(",", ":"))

random.seed(7)
cases = []


def case(name, sides, pool, overrides, *, pd=2, pq=1.0, sd=2, sq=1.0, pblank=False, sblank=False, prefix="ORD", off=0, qb=None, seedpool=None):
    n = len(sides)
    qty = [round(random.uniform(-5, 5000), random.choice([0, 1, 3])) for _ in range(n)]
    price = [round(random.uniform(0, 250), random.choice([0, 2, 4])) for _ in range(n)]
    stop = [round(random.uniform(0, 250), 2) for _ in range(n)]
    qty[0] = 0.5; qty[-1] = 2.5                                     # banker's rounding cases
    price[0] = 0.125; price[-1] = 10.5
    meta = dict(qty_bound_by_side=qb or {"buy": None, "sell": None}, price_decimals=pd, price_is_blank=pblank, price_qtick=pq,
                stop_price_decimals=sd, stop_price_is_blank=sblank, stop_price_qtick=sq, isin="FR0000120073",
                date_str="20261021", datetime_str="20261021093000", overrides=overrides, accounts_pool=pool, name_prefix=prefix)
    lines, warns = og._build_order_lines(list(sides), qty, price, stop, meta["qty_bound_by_side"], pd, pblank, pq, sd, sblank, sq,
                                         meta["isin"], meta["date_str"], meta["datetime_str"], overrides, pool, prefix, off)
    cases.append({"name": name, "meta": meta, "sides": "".join(sides), "qty": qty, "price": price, "stop": stop,
                  "counter_offset": off, "lines": lines, "warnings": warns})


one = ["ABC0000000000001"]
fixed = {"AdonCompOmAplKL_CBIC_CVilMbr": "98"}
case("buy-plain", ["A"] * 40, one, fixed)
case("sell-bounds", ["V"] * 40, one, fixed, qb={"buy": 100.0, "sell": 700.0}, pq=5.0, pd=3)
case("mixed", list("AVAVVA" * 8), one, fixed, off=5000, prefix="LONGPREFIX")
case("cross-single-account", ["2"] * 30, one, fixed)                         # warning path (one account only)
case("blank-prices", ["A", "V", "2"] * 5, one, fixed, pblank=True, sblank=True)
case("overrides", ["A", "V", "2"] * 6, one, {**fixed, "DSaiOM": "20990101", "QTitMinOM": "12", "YOM": "X", "AdonCompOmAplKL_CIdOmNg": "NG12",
                                              "LSaiOM_cross": "free", "AdonCompOmAplKL_CBIC_CSec": "", "YPLimSaiOM": ""}, qb={"buy": 50.0, "sell": 60.0})
case("no-pool", ["A", "2"] * 5, [], fixed)
case("decimals-0", ["A"] * 10, one, fixed, pd=0, sd=9, pq=10.0)
case("prefix-blank", ["V"] * 10, ["XYZ12"], fixed, prefix="")
case("non-ascii", ["A", "V", "2"] * 4, ["ÉCU0000000000001"], fixed)
json.dump(cases, open(os.path.join(HERE, "..", "testdata", "golden.json"), "w"))
print("layout leaves:", len(layout["plain"]["leaves"]), len(layout["cross"]["leaves"]), "cases:", len(cases))
