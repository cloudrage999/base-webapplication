"""Order hot path, end to end through the application: generate N real SLE-0001 orders (order generator, simulated Oracle
reference data), bulk-send them over the user's hub session to the hub simulator (tools/fakehub), and measure send rate
and how fast the hub's answers are processed (job status + session stats). Needs the test stack (testkit/stack.sh up).
    python tools/loadtest/orders_bench.py [count=20000]
"""
import json, os, sys, time
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "testkit")); from lib import Api
N = int(sys.argv[1]) if len(sys.argv) > 1 else 20000
a = Api(); a.login(); c = a.call
c('POST', '/api/sessions/create', {'hub_name': 'fakehub1'})
MODE = os.getenv('MODE', 'buy')
spec = {'order_mode': MODE, 'count': N, 'instrument': 'IRO1TAMN0001', 'datetime': '2026-12-04T09:00:00', 'broker': 'BRK001', 'name_prefix': 'LT',
        'account_mode': {'mode': 'auto'}, 'price': {'mode': 'manual', 'value': 5200}, 'price_decimals': 0, 'quantity': {'mode': 'manual', 'value': 100}}
t0 = time.time()
raw = c('POST', '/api/order-generator/generate', spec, raw=True)
if isinstance(raw, dict):
    raise SystemExit(f"generation failed: {raw}")
lines = [l[362:] for l in raw.decode('latin-1').splitlines() if len(l) > 362]   # like the UI: the 362-char admin prefix is not sent
tg = time.time() - t0
print(f"generated {len(lines)} orders in {tg:.2f} s ({len(lines) / tg:,.0f}/s)")
before_stats = c('GET', '/api/sessions/fakehub1/stats') or {}
t1 = time.time()
job = c('POST', '/api/orders/send_bulk', {'hub_name': 'fakehub1', 'messages': lines})
if '_error' in job:
    raise SystemExit(f"bulk send refused: {job}")
jid = job.get('job_id')
last = {}
while time.time() - t1 < 600:
    st = c('GET', f'/api/orders/send_bulk/{jid}/status')
    last = st
    if st.get('status') in ('done', 'completed', 'finished', 'error', 'cancelled'):
        break
    time.sleep(0.25)
ts = time.time() - t1
print(f"bulk send: {json.dumps({k: last.get(k) for k in ('status', 'sent', 'total', 'failed', 'error') if k in last})} in {ts:.2f} s -> {len(lines) / ts:,.0f} orders/s")
# answers: wait until the session has seen responses for (nearly) all orders
base = before_stats
t2 = time.time(); st2 = {}
while time.time() - t2 < 180:
    st2 = c('GET', '/api/sessions/fakehub1/stats') or {}
    got = sum(st2.get(k, 0) for k in ('accepted', 'rejected', 'executed')) - sum(base.get(k, 0) for k in ('accepted', 'rejected', 'executed'))
    if got >= len(lines):
        break
    time.sleep(0.2)
tr = time.time() - t1
print(f"answers processed: {got} in {tr:.2f} s after the send started -> {got / tr:,.0f} answered orders/s; session stats {st2}")
json.dump({'orders': len(lines), 'generate_s': round(tg, 3), 'send_s': round(ts, 3), 'send_rate': round(len(lines) / ts), 'job': last, 'answered_s': round(tr, 3), 'answered_rate': round(got / tr)},
          open('/tmp/orders_bench.json', 'w'), indent=1)
