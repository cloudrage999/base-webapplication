"""Database Compare end to end on two real PostgreSQL schemas with known differences (run dbcompare_seed.py first):
connections, discovery, suggested mapping, approval, preflight, a run, exact counts per class, paging, field level, review."""
import sys, time, json, uuid, os
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')); from lib import Api
a = Api(); a.login(); c = a.call
def ok(cond, msg):
    print(('PASS ' if cond else 'FAIL ') + msg)
    if not cond: raise SystemExit(1)
name = 'E2E ' + uuid.uuid4().hex[:6]
p = c('POST', '/api/dbcompare/projects', {'name': name, 'description': 'end-to-end test', 'tags': ['test']}); pid = p['id']
base = {'host': '127.0.0.1', 'port': 5432, 'database': 'trading_db', 'username': 'trading', 'tls': {'mode': 'disable'}}
cs = c('POST', f'/api/dbcompare/projects/{pid}/connections', {'name': 'Shop source', 'engine': 'postgres', 'environment': 'test', 'params': {**base, 'schemas': ['shop_src']}, 'password': 'trading'})
ct = c('POST', f'/api/dbcompare/projects/{pid}/connections', {'name': 'Shop target', 'engine': 'postgres', 'environment': 'development', 'params': {**base, 'schemas': ['shop_tgt']}, 'password': 'trading'})
ok('secret' not in cs and cs['has_password'], 'password never returned')
t = c('POST', f"/api/dbcompare/connections/{cs['id']}/test"); ok(t['ok'] and t['identity']['product'] == 'PostgreSQL', f"test connection: {t.get('identity', {}).get('version')} warnings={t.get('warnings')}")
bad = c('POST', '/api/dbcompare/connections/test', {'engine': 'postgres', 'params': {**base, 'port': 5999}, 'password': 'x', 'project_id': pid}); ok(not bad['ok'] and bad['stage'] == 'network', f"unreachable port diagnosed: {bad['error']['code']}")
bad = c('POST', '/api/dbcompare/connections/test', {'engine': 'postgres', 'params': base, 'password': 'wrong', 'project_id': pid}); print('  (local server trusts 127.0.0.1, password not checked)' if bad['ok'] else 'PASS wrong password diagnosed')
r_ = c('POST', '/api/dbcompare/connections/test', {'engine': 'postgres', 'params': base, 'password': 'x'}); ok(r_.get('_error') == 422, 'unsaved test without a project is refused')
ds_ = c('POST', f"/api/dbcompare/connections/{cs['id']}/discover", {}); dt_ = c('POST', f"/api/dbcompare/connections/{ct['id']}/discover", {})
ok(ds_['tables'] == 2 and dt_['tables'] == 2, f"discovery: {ds_['tables']} + {dt_['tables']} tables")
again = c('POST', f"/api/dbcompare/connections/{cs['id']}/discover", {}); ok(again['unchanged'], 'rediscovery of an unchanged schema reuses the snapshot')
m = c('POST', f'/api/dbcompare/projects/{pid}/mappings', {'name': 'Shop', 'source_connection_id': cs['id'], 'target_connection_id': ct['id']})
pairs = c('POST', f"/api/dbcompare/mappings/{m['id']}/suggest-tables", {})['pairs']
print('  table pairs:', [(x['source']['table'], x['target']['table'], x['confidence']) for x in pairs])
ok(any(x['source']['table'] == 'customers' and x['target']['table'] == 'clients' for x in pairs), 'customers -> clients suggested')
datasets = []
for pr in pairs:
    side = lambda s: {'tables': [{'alias': 't0', 'schema': pr[s]['schema'], 'table': pr[s]['table']}], 'joins': []}
    sg = c('POST', f"/api/dbcompare/mappings/{m['id']}/suggest-columns", {'source': side('source'), 'target': side('target')})
    print('  ', pr['source']['table'], [(x['source']['column'], x['target']['column'], x['confidence']) for x in sg['columns']], 'key:', sg['key_reason'])
    for col in sg['columns']: col['status'] = 'accepted'
    if pr['source']['table'] == 'customers':   # the one pair the suggester rightly does not guess: mapped by hand
        sg['columns'].append({'id': 'cm_manual_notes', 'source': {'alias': 't0', 'column': 'notes'}, 'target': {'alias': 't0', 'column': 'remarks'},
                              'source_transform': [], 'target_transform': [], 'compare': True, 'mask': False, 'status': 'manual'})
    datasets.append({'id': pr['source']['table'], 'name': f"{pr['source']['table']} → {pr['target']['table']}", 'relation': '1:1', 'source': side('source'), 'target': side('target'),
                     'columns': sg['columns'], 'key': sg['key']})
cust = next(d for d in datasets if d['id'] == 'customers')
ok(len(cust['columns']) == 7 and len(cust['key']) == 1, 'all 7 customer columns mapped, key suggested')
mm = c('GET', f"/api/dbcompare/mappings/{m['id']}")
r = c('PUT', f"/api/dbcompare/mappings/{m['id']}/draft", {'draft': {'datasets': datasets}, 'draft_version': mm['draft_version']})
conf = c('PUT', f"/api/dbcompare/mappings/{m['id']}/draft", {'draft': {'datasets': datasets}, 'draft_version': mm['draft_version']})
ok('conflict' in str(conf).lower() or 'someone' in str(conf).lower(), 'stale draft save is refused (optimistic concurrency)')
v = c('POST', f"/api/dbcompare/mappings/{m['id']}/validate"); ok(v['ok'], f"validation ok (warnings: {len(v['warnings'])})")
ver = c('POST', f"/api/dbcompare/mappings/{m['id']}/versions", {'note': 'first', 'approve': True}); ok(ver['status'] == 'approved', f"version {ver['version']} approved")
vd = c('GET', f"/api/dbcompare/mapping-versions/{ver['id']}"); ok(vd['mapping_id'] == m['id'] and len(vd['doc']['datasets']) >= 1, 'version document served (frozen datasets)')
cfg = {'mapping_version_id': ver['id'], 'name': 'baseline', 'config': {'mode': 'full', 'policy': {'timestamp_precision': 'ms'}}}
pf = c('POST', '/api/dbcompare/runs/preflight', cfg); ok(pf['can_run'], f"preflight: est rows {pf['estimated_rows']}, warnings {pf['warnings']}")
run = c('POST', '/api/dbcompare/runs', {**cfg, 'idempotency_key': 'k-' + uuid.uuid4().hex})
t0 = time.time()
while True:
    rr = c('GET', f"/api/dbcompare/runs/{run['id']}")
    if rr['status'] in ('completed', 'completed_with_warnings', 'partially_completed', 'failed', 'cancelled'): break
    if time.time() - t0 > 180: break
    time.sleep(1)
print('  run status:', rr['status'], 'in', round(time.time() - t0, 1), 's', rr.get('error'))
by = {d['dataset_id']: d['counts'] for d in rr['datasets']}
cu, od = by.get('customers', {}), by.get('orders', {})
print('  customers:', {k: cu.get(k) for k in ('rows_source', 'rows_target', 'identical', 'identical_normalized', 'modified', 'missing_in_source', 'missing_in_target', 'duplicate_key', 'null_key')})
print('  orders   :', {k: od.get(k) for k in ('rows_source', 'rows_target', 'identical', 'identical_normalized', 'modified', 'duplicate_key', 'null_key', 'missing_in_source', 'missing_in_target')})
ok(rr['status'].startswith('completed'), 'run completed')
ok(cu.get('modified') == 50 and cu.get('missing_in_target') == 20 and cu.get('missing_in_source') == 15, 'customers: 50 modified, 20 missing in target, 15 missing in source')
ok(cu.get('identical', 0) + cu.get('identical_normalized', 0) == 19930, 'customers: 19,930 identical (after normalization)')
ok(od.get('duplicate_key') == 5 and od.get('null_key') == 5 and od.get('identical', 0) + od.get('identical_normalized', 0) == 4995, 'orders: 5 duplicate keys, 5 null keys, 4,995 identical')
ok(rr['consistency']['status'] == 'per_side' and len(rr['consistency']['epochs']) == 1, f"consistency recorded: {rr['consistency']['epochs'][0]['source']['snapshot_id']}")
diffs = c('GET', f"/api/dbcompare/runs/{run['id']}/differences?dataset_id=customers&diff_type=modified&limit=10")
ok(diffs['total'] == 50 and len(diffs['differences']) == 10 and diffs['next'], 'difference paging by cursor')
d0 = c('GET', f"/api/dbcompare/differences/{diffs['differences'][0]['id']}")
chg = [x for x in d0['columns'] if x.get('status') == 'different']
ok(len(chg) == 1 and d0['dataset']['meta']['columns'], f"field-level: changed column {chg[0]['id']} ({chg[0]['kind']})")
rv = c('POST', f"/api/dbcompare/differences/{d0['id']}/review", {'reviewed': True, 'disposition': 'expected', 'comment': 'seeded'}); ok(rv['reviewed'], 'review recorded')
open('/tmp/dbc_ids.json', 'w').write(json.dumps({'pid': pid, 'run': run['id'], 'mid': m['id'], 'ver': ver['id'], 'cs': cs['id'], 'ct': ct['id']}))
