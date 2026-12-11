"""Demand 3: clients are dealt evenly, with no back-to-back repeat, whatever the chunking."""
import collections, os, sys, types
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
import order_generator as G


def _deal(pool, n, sizes=(1, 5, 13)):
    out, st = [], 0
    for sz in sizes:
        e = min(n, st + sz)
        out += G.plan_accounts(pool, st, "A" * (e - st), 42)[0]; st = e
    return out + G.plan_accounts(pool, st, "A" * (n - st), 42)[0]


def test_even_and_no_back_to_back_repeats():
    for c in (2, 3, 7, 50, 997):
        pool = [f"B{i % 5:02d}ACC{i:05d}" for i in range(c)]
        n = c * 7 + 3
        acct = _deal(pool, n)
        cnt = collections.Counter(acct)
        assert len(cnt) == c and max(cnt.values()) - min(cnt.values()) <= 1
        assert all(a != b for a, b in zip(acct, acct[1:]))
        assert acct == G.plan_accounts(pool, 0, "A" * n, 42)[0]
