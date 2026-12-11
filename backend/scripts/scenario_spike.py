#!/usr/bin/env python3
"""Phase 0 measurement spike for Design Scenarios (plan section 9).

Measures, on the built-in simulated hub only:
  * hot-path cost of the recorder per response, against an empty callback (what the receive path already pays)
  * storage: compressed bytes per response / per order
  * grading time (streaming grader), table build, fingerprint compare
  * peak RSS

It does NOT measure the live 70k msg/s receive path of a deployed backend with a real hub: it gives the
per-response cost, from which the share of one core at a given rate follows.  Run:
    python3 scripts/scenario_spike.py 100000 500000 1000000
"""
import asyncio, os, random, resource, sys, time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
os.environ.setdefault("ENVIRONMENT", "development")
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://x:y@127.0.0.1:1/z")

from scenarios import engine as E
from scenarios.evidence import RunRecorder
from scenarios.fakehub import SimHub, make_order_0001, price_field


def scenario(n, seed=1):
    rnd = random.Random(seed)
    isins = [f"FR{i:010d}" for i in range(1, 21)]
    msgs = []
    for _ in range(n):
        r = rnd.random()
        if r < 0.90:
            msgs.append(make_order_0001(isin=rnd.choice(isins), side=rnd.choice("AV"), qty=rnd.randint(1, 500), price=price_field(round(rnd.uniform(9.5, 10.5), 2))))
        elif r < 0.95:
            msgs.append(make_order_0001(isin=isins[0], side="A", qty=2_000_000, price=price_field(10)))
        else:
            msgs.append(make_order_0001(isin=isins[1], side="V", qty=10, price=price_field(5000)))
    return msgs


def rss_mb():
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024


async def one(n):
    print(f"\n=== {n:,} orders ===", flush=True)
    t = time.perf_counter(); msgs = scenario(n); t_gen = time.perf_counter() - t
    items = [("%016d" % (i + 1), m) for i, m in enumerate(msgs)]
    t = time.perf_counter(); rows = list(SimHub("clean").respond(items)); t_sim = time.perf_counter() - t
    print(f"orders built {t_gen:.1f}s, simulated hub {t_sim:.1f}s -> {len(rows):,} responses", flush=True)
    ids = ["%016d" % (i + 1) for i in range(n)]
    feed = [(ids[p], mt, d) for p, mt, d in rows]

    # baseline: what an empty on_response costs in the same loop
    noop = lambda a, b, c: None
    t = time.perf_counter()
    for a, b, c in feed:
        noop(a, b, c)
    base = time.perf_counter() - t

    stored = []
    async def sink(seq, k, _, blob): stored.append((seq, blob))
    rec = RunRecorder("spike", sink)
    rec.add_ids(0, ids)
    on = rec.on_response
    t = time.perf_counter()
    for a, b, c in feed:
        on(a, b, c)
    hot = time.perf_counter() - t           # includes _rotate() scheduling, excludes compression (runs in executor)
    t = time.perf_counter(); info = await rec.close(); t_flush = time.perf_counter() - t
    per = (hot - base) / len(feed) * 1e6
    raw = sum(len(d) for _, _, d in rows)
    comp = info["bytes"]
    print(f"recorder hot path: {hot / len(feed) * 1e6:.2f} us/response total, {per:.2f} us above an empty callback"
          f"  -> {per * 70_000 / 1e6 * 100:.1f}% of one core at 70k responses/s", flush=True)
    print(f"chunks flushed after the loop: {t_flush:.1f}s (compression runs in the thread pool, overlapping the feed in real use)")
    print(f"storage: raw {raw / 1e6:.0f} MB -> {comp / 1e6:.1f} MB ({raw / comp:.1f}x), {comp / n:.0f} bytes/order, {comp / len(feed):.0f} bytes/response")

    t = time.perf_counter(); table = E.OrderTable.from_messages(msgs, [n]); t_tab = time.perf_counter() - t
    t = time.perf_counter(); g = E.grade_rows(table, rows); t_grade = time.perf_counter() - t
    t = time.perf_counter(); s = E.summarize(g, table); t_sum = time.perf_counter() - t
    t = time.perf_counter(); blob = g.to_bytes(); g2 = E.Grade.from_bytes(blob); t_ser = time.perf_counter() - t
    t = time.perf_counter(); c = E.compare_grades(g, g2); t_cmp = time.perf_counter() - t
    print(f"order table {t_tab:.1f}s | grading {t_grade:.1f}s ({t_grade / len(rows) * 1e6:.1f} us/response) | summary {t_sum:.2f}s | "
          f"grade store+load {t_ser:.1f}s ({len(blob) / 1e6:.1f} MB) | fingerprint compare {t_cmp * 1000:.0f} ms (identical={c['identical']})")
    print(f"peak RSS so far {rss_mb():.0f} MB", flush=True)


if __name__ == "__main__":
    for n in map(int, sys.argv[1:] or ["100000"]):
        asyncio.run(one(n))
