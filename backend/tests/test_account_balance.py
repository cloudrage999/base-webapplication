"""Clients are dealt out evenly: no client is used a second time before every other client has been used once."""
import os, sys
from collections import Counter
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
import order_generator as og

POOL = [f"{b}{i:04d}" for b in ("AAA", "BBB", "CCC") for i in range(40)]      # 120 clients, 3 brokers


def deal(n, start=0, sides=None, seed=7, pool=POOL):
    return og.plan_accounts(pool, start, sides or "A" * n, seed)


def test_first_n_orders_use_every_client_exactly_once():
    a, _ = deal(len(POOL))
    assert sorted(a) == sorted(POOL)


def test_whole_cycles_use_every_client_the_same_number_of_times():
    a, _ = deal(len(POOL) * 5)
    assert set(Counter(a).values()) == {5}


def test_counts_never_differ_by_more_than_one():
    for n in (1, 7, 119, 121, 250, 997):
        c = Counter(deal(n)[0])
        counts = list(c.values()) + [0] * (len(POOL) - len(c))
        assert max(counts) - min(counts) <= 1, n


def test_no_repeat_inside_a_cycle_even_across_a_chunk_boundary():
    whole, _ = deal(300)
    a, _ = deal(130, start=0); b, _ = deal(170, start=130)
    assert a + b == whole                                       # chunks are a pure function of (seed, index): any order, same cards
    assert len(set(whole[:120])) == 120 and len(set(whole[120:240])) == 120


def test_cycles_are_reshuffled():
    a, _ = deal(240)
    assert a[:120] != a[120:]


def test_cross_buyer_has_the_sellers_broker_and_is_another_account():
    sells, buys = deal(240, sides="2" * 240)
    for s, b in zip(sells, buys):
        assert b[:3] == s[:3] and b != s


def test_cross_seller_meets_different_buyers_in_later_cycles():
    sells, buys = deal(240, sides="2" * 240, pool=POOL)      # two cycles: every seller appears twice
    seen = {}
    for s, b in zip(sells, buys):
        seen.setdefault(s, set()).add(b)
    assert all(len(v) >= 2 for v in seen.values())


def test_single_account_broker_may_reuse_itself_and_is_flagged():
    pool = ["AAA0001", "BBB0001", "BBB0002"]
    assert og.cross_pool_warning(pool) and not og.cross_pool_warning(POOL)
    s, b = og.plan_accounts(pool, 0, "2" * 9, 1)
    assert all(x[:3] == y[:3] for x, y in zip(s, b))


def test_empty_pool_and_duplicates():
    assert og.plan_accounts([], 0, "AA", 1) == (["", ""], ["", ""])
    a, _ = og.plan_accounts(["X1", "X1", "X2"], 0, "AA", 1)
    assert sorted(a) == ["X1", "X2"]
