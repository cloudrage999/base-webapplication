"""The scenario report order by order (testkit/stack.sh up): expectations of every kind on the 30-order review scenario, two runs,
then the report must say for each order whether it did what was expected -- the answer (accepted / rejected), response field
values and database values -- per run, and whether the runs agree.
    python3 testkit/e2e/scenario_report_check.py        (report saved to /tmp/e2e/scenario_report.html)
"""
import os, re, sys, time
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
from lib import Api  # noqa: E402

ok = fail = 0


def check(name, cond, extra=''):
    global ok, fail
    ok += bool(cond); fail += not cond
    print(('  ok   ' if cond else '  FAIL ') + name + ('' if cond else f'  {extra}'))


def wait_run(a, rid, limit=120):
    t0 = time.time()
    while time.time() - t0 < limit:
        r = a.call('GET', f'/api/scenarios/runs/{rid}')
        if r.get('status') in ('done', 'error', 'failed', 'cancelled'):
            # analysis finishes just after the run
            for _ in range(30):
                r = a.call('GET', f'/api/scenarios/runs/{rid}')
                if r.get('verdict'):
                    break
                time.sleep(0.5)
            return r
        time.sleep(1)
    raise TimeoutError(rid)


def main():
    os.system('redis-cli -p 6379 -n 1 --scan --pattern "login_*" | xargs -r redis-cli -p 6379 -n 1 del >/dev/null')
    a = Api(); a.login()
    items = a.call('GET', '/api/scenarios')
    items = items.get('scenarios', items) if isinstance(items, dict) else items
    sc = next(x for x in items if (x.get('order_count') or 0) >= 25)
    sid = sc['id']
    print(f'scenario {sid} "{sc["name"]}", {sc["order_count"]} orders')
    # a first run, to read what one order really answers (its response fields)
    r0 = wait_run(a, a.call('POST', f'/api/scenarios/{sid}/runs', {'name': 'report check: discovery'})['run_id'])
    check('discovery run finished', r0.get('status') == 'done', r0.get('status'))
    resp = a.call('GET', f'/api/scenarios/{sid}/orders/0/responses?run={r0["id"]}')['responses']
    msg = resp[0]['msg']
    # a field that is the same on every run: sequence and message numbers grow with each run on the hub
    field = next((f for f in resp[0]['fields'] if f['name'] == 'CValISIN'), None) or next(
        f for f in resp[0]['fields'] if not f['datetime'] and f['value'] not in ('', None) and not re.match(r'^(NSeq|NMsg)', f['name']))
    print(f'order 1 answered {msg}; field {field["name"]} = {field["value"]!r}')
    expected = {
        'ranges': [[0, 19, 'pass'], [20, 24, 'fail']],                                     # 20 expected accepted, 5 expected rejected
        'order_fields': {'0': [{'msg': msg, 'field': field['name'], 'value': field['value']}],          # right value
                         '1': [{'msg': msg, 'field': field['name'], 'value': 'NOT-THIS'}]},             # wrong on purpose
        'db': [{'table': 'NSC_TVALREF', 'column': 'CVAL', 'key_column': 'CVAL', 'key_value': 'IRO1TAMN0001', 'expected': 'IRO1TAMN0001', 'after_order': 2},
               {'table': 'NSC_TVALREF', 'column': 'CVAL', 'key_column': 'CVAL', 'key_value': 'IRO1TAMN0001', 'expected': 'SOMETHING-ELSE', 'after_order': 3},
               {'table': 'NSC_TVALREF', 'column': 'CVAL', 'key_column': 'CVAL', 'key_value': 'IRO1FOLD0001', 'expected': 'IRO1FOLD0001'}],   # at the end
    }
    put = a.call('PUT', f'/api/scenarios/{sid}/expected', expected)
    check('expectations saved', 'expected' in put, put)
    a.call('POST', '/api/sessions/create', {'hub_name': 'fakehub1'})       # connected again after a backend restart; harmless when it is
    time.sleep(1)
    # on the hub (the fake one here): database values are read only by runs that talk to a hub
    runs = [wait_run(a, a.call('POST', f'/api/scenarios/{sid}/runs', {'name': f'report check {i + 1}', 'target': 'hub', 'hub_name': 'fakehub1'})['run_id']) for i in range(2)]
    check('two runs finished', all(r.get('status') == 'done' for r in runs), [r.get('status') for r in runs])
    ids = ','.join(r['id'] for r in runs)
    mx = a.call('GET', f'/api/scenarios/{sid}/outcomes?runs={ids}&only=judged&limit=200')
    o = {x['position']: x for x in mx['orders']}
    check('every order with an expectation is listed (25 + field/db orders)', mx['total'] >= 25, mx['total'])
    s0 = mx['runs'][0]
    check('per-run totals: judged / as expected / not as expected add up', s0['judged'] == s0['as_expected'] + s0['not_as_expected'], s0)
    c = o[0]['cells'][0]
    check('order 1: the right field value -> as expected', c['fields'] and c['fields'][0]['ok'] is True, c['fields'])
    c = o[1]['cells'][0]
    check('order 2: the wrong field value -> not as expected', c['match'] is False and c['fields'][0]['ok'] is False, c)
    c = o[1]['cells'][0]
    check('order 2: database value read after it, as expected', c['db'] and c['db'][0]['ok'] is True, c['db'])
    c = o[2]['cells'][0]
    check('order 3: database value differs -> not as expected', c['match'] is False and c['db'] and c['db'][0]['ok'] is False, c['db'])
    check('database value at the end is reported separately', s0['end_db'] and s0['end_db'][0]['ok'] is True, s0['end_db'])
    check('order 21 was expected rejected', o[20]['expected'] == 'fail', o[20]['expected'])
    html = a.call('GET', f'/api/scenarios/compare-report?runs={ids}', raw=True).decode()
    open('/tmp/e2e/scenario_report.html', 'w').write(html)
    check('report: order-by-order section', 'Each order: expected against what happened' in html)
    check('report: verdict per order', html.count('As expected') >= 1 and 'Not as expected' in html)
    check('report: response field line with ✓/✗', f'{msg}.{field["name"]}' in html and '✗' in html and '✓' in html)
    check('report: database lines', 'NSC_TVALREF.CVAL' in html and 'Database values at the end' in html)
    check('report: runs-agree column', 'Runs agree' in html)
    single = a.call('GET', f'/api/scenarios/runs/{runs[0]["id"]}/report', raw=True).decode()
    check('single-run report has the same section', 'Each order: expected against what happened' in single)
    a.call('PUT', f'/api/scenarios/{sid}/expected', {'default': None, 'cohorts': {}, 'ranges': [], 'types': {}, 'order_fields': {}, 'db': [], 'waits': {}})
    print(f'\n{ok} passed, {fail} failed')
    sys.exit(1 if fail else 0)


if __name__ == '__main__':
    main()
