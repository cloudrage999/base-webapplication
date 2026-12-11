"""Seed two schemas with known differences for the comparison studio tests. Prints the expected classification."""
import asyncio, random, datetime as dt
from decimal import Decimal
import asyncpg

URL = 'postgresql://trading:trading@127.0.0.1:5432/trading_db'
N = 20000

async def main():
    c = await asyncpg.connect(URL)
    await c.execute("DROP SCHEMA IF EXISTS shop_src CASCADE; DROP SCHEMA IF EXISTS shop_tgt CASCADE; CREATE SCHEMA shop_src; CREATE SCHEMA shop_tgt")
    await c.execute("""
    CREATE TABLE shop_src.customers (id INTEGER PRIMARY KEY, name VARCHAR(100) NOT NULL, email VARCHAR(200), balance NUMERIC(12,2), created_at TIMESTAMP, active BOOLEAN, notes TEXT);
    COMMENT ON TABLE shop_src.customers IS 'Customer master data';
    CREATE TABLE shop_tgt.clients (client_id INTEGER PRIMARY KEY, full_name VARCHAR(120) NOT NULL, email_address VARCHAR(200), balance NUMERIC(14,4), created TIMESTAMP(3), is_active BOOLEAN, remarks TEXT);
    CREATE TABLE shop_src.orders (order_id BIGINT PRIMARY KEY, customer_id INTEGER REFERENCES shop_src.customers(id), amount NUMERIC(14,4), status VARCHAR(20), placed_at TIMESTAMPTZ);
    CREATE TABLE shop_tgt.orders (order_id BIGINT, customer_id INTEGER, amount NUMERIC(14,2), status VARCHAR(20), placed_at TIMESTAMPTZ);
    CREATE INDEX ON shop_tgt.orders (order_id);
    """)
    rnd = random.Random(42)
    base = dt.datetime(2026, 1, 1, 9, 0, 0)
    src, tgt = [], []
    exp = dict(identical=0, identical_normalized=0, modified=0, missing_in_source=0, missing_in_target=0)
    for i in range(1, N + 1):
        name = f"Customer {i:05d}"; email = f"user{i}@example.com"; bal = Decimal(rnd.randint(0, 10_000_000)) / 100
        ts = base + dt.timedelta(seconds=i * 37, microseconds=(i * 7919) % 1_000_000)
        row = (i, name, email, bal, ts, i % 3 != 0, None if i % 5 else f"note {i}")
        src.append(row)
        kind = 'same'
        if i % 400 == 0:  # 50 modified balances
            t = (i, name, email, bal + Decimal('0.01'), ts, row[5], row[6]); kind = 'mod'
        elif i % 997 == 0:  # missing in target (20 rows; 400*k collisions excluded above)
            exp['missing_in_target'] += 1; continue
        else:
            # target timestamps are stored at millisecond precision -> equal at 'ms' policy, normalized (raw differs)
            t = (i, name, email, bal, ts, row[5], row[6])
        if kind == 'mod':
            exp['modified'] += 1
        tgt.append(t)
    for j in range(N + 1, N + 16):   # 15 extra in target
        tgt.append((j, f"Customer {j:05d}", f"user{j}@example.com", Decimal('1.00'), base, True, None)); exp['missing_in_source'] += 1
    await c.copy_records_to_table('customers', schema_name='shop_src', records=src)
    await c.copy_records_to_table('clients', schema_name='shop_tgt', records=tgt)
    # orders: duplicates and null keys in target (no primary key there)
    so, to = [], []
    for k in range(1, 5001):
        amt = Decimal(rnd.randint(100, 9_999_999)) / 100
        when = dt.datetime(2026, 2, 1, tzinfo=dt.timezone.utc) + dt.timedelta(minutes=k)
        so.append((k, (k % N) + 1, amt, 'FILLED' if k % 7 else 'CANCELLED', when))
        to.append((k, (k % N) + 1, amt, 'FILLED' if k % 7 else 'CANCELLED', when))
    for k in (10, 20, 30, 40, 50):
        to.append((k, (k % N) + 1, Decimal('1.00'), 'FILLED', dt.datetime(2026, 2, 1, tzinfo=dt.timezone.utc)))   # duplicate keys
    for k in range(5):
        to.append((None, 1, Decimal('5.00'), 'FILLED', dt.datetime(2026, 2, 1, tzinfo=dt.timezone.utc)))           # null keys
    await c.copy_records_to_table('orders', schema_name='shop_src', records=so)
    await c.copy_records_to_table('orders', schema_name='shop_tgt', records=to)
    await c.execute("ANALYZE shop_src.customers; ANALYZE shop_tgt.clients; ANALYZE shop_src.orders; ANALYZE shop_tgt.orders")
    await c.close()
    print("customers expected:", exp, "rows src", len(src), "tgt", len(tgt))
    print("orders expected: duplicate_key 5, null_key 5, identical", 5000 - 5)

asyncio.run(main())
