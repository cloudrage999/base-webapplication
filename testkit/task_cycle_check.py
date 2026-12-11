"""Team cycle end to end: an admin assigns a test task, the tester shares a result file as an asset, submits it with evidence,
the admin opens the evidence and approves. Also: an asset of another group is refused; only the assignee/admin may submit."""
import json, os, sys, time, urllib.request, urllib.error
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__))); from lib import Api, BASE
ok_all = True
def ok(c, m):
    global ok_all; ok_all &= bool(c); print(('PASS ' if c else 'FAIL ') + m)
admin = Api(); admin.login(); A = admin.call
TESTER, PW = 'cycletester', 'Cycle#Tester2026x'
us = A('GET', '/api/admin/users'); us = us.get('users', us) if isinstance(us, dict) else us
if not any(u['username'] == TESTER for u in us):
    A('POST', '/api/admin/users', {'username': TESTER, 'password': PW + 'tmp', 'role': 'user'})
    t = Api(); r = t.call('POST', '/api/auth/login', {'username': TESTER, 'password': PW + 'tmp'}); t.tok = r.get('access_token')
    t.call('POST', '/api/auth/change-password', {'current_password': PW + 'tmp', 'new_password': PW})
tester = Api(); r = tester.call('POST', '/api/auth/login', {'username': TESTER, 'password': PW}); tester.tok = r.get('access_token'); T = tester.call
ok(tester.tok, 'tester signed in')
stamp = int(time.time())
us = A('GET', '/api/admin/users'); us = us.get('users', us) if isinstance(us, dict) else us
tester_id = next(u['id'] for u in us if u['username'] == TESTER)
g = A('POST', '/api/workspace/groups', {'name': f'QA cycle {stamp}', 'members': [{'username': TESTER, 'role': 'Tester'}]})
other = A('POST', '/api/workspace/groups', {'name': f'Other {stamp}', 'members': []})
gid = g['id']; ok(gid, f'group created with the tester as Tester ({gid})')
task = A('POST', f'/api/workspace/groups/{gid}/tasks', {'title': 'Regression: limit orders after the hub update', 'assignee_id': tester_id,
                                                         'priority': 'high', 'description': 'Run the limit-order scenario and attach the results.'})
ok(task.get('id') and task.get('assignee_name') == TESTER, 'admin assigned the task to the tester')
notes = T('GET', '/api/workspace/notifications')
items = notes.get('items', notes) if isinstance(notes, dict) else notes
ok(any('assigned you task' in (n.get('text') or n.get('message') or '') for n in items), 'tester was notified of the assignment')
mine = T('GET', f'/api/workspace/tasks?group_id={gid}'); mine = mine.get('items', mine) if isinstance(mine, dict) else mine
ok(any(x['id'] == task['id'] for x in mine), 'tester sees the task')

def upload(api, gid, name, data):
    req = urllib.request.Request(BASE + f'/api/workspace/groups/{gid}/items/upload?kind=file&title={name}&filename={name}', data=data, method='POST',
                                 headers={'Authorization': f'Bearer {api.tok}', 'Content-Type': 'application/octet-stream'})
    try:
        return json.loads(urllib.request.urlopen(req).read())
    except urllib.error.HTTPError as e:
        return {'_error': e.code, '_body': e.read().decode()[:200]}
report = b'run,orders,accepted,rejected,trades\nlimit-regression,5000,4930,70,2211\n'
item = upload(tester, gid, 'limit-regression-results.csv', report)
ok(item.get('id'), f"tester shared the result file to the group library (asset #{item.get('id')})")
foreign = upload(admin, other['id'], 'foreign.csv', b'x')
cmp_runs = A('GET', '/api/dbcompare/overview').get('recent_runs') or []
ev = [{'type': 'asset', 'ref': str(item['id']), 'label': 'limit-regression-results.csv'}]
if cmp_runs: ev.append({'type': 'comparison', 'ref': str(cmp_runs[0]['id']), 'label': 'db check'})
bad = T('POST', f"/api/workspace/tasks/{task['id']}/submit", {'note': 'done', 'evidence': [{'type': 'asset', 'ref': str(foreign['id'])}]})
ok(bad.get('_error') == 422, "an asset of another group is refused (422)")
sub = T('POST', f"/api/workspace/tasks/{task['id']}/submit", {'note': '4930/5000 accepted, 70 rejected (expected 70).', 'evidence': ev})
ok(sub.get('status') == 'review' and any(e['type'] == 'asset' for e in sub.get('evidence', [])), 'tester submitted the result with the asset as evidence')
anotes = A('GET', '/api/workspace/notifications'); aitems = anotes.get('items', anotes) if isinstance(anotes, dict) else anotes
ok(any('submitted a result' in (n.get('text') or n.get('message') or '') for n in aitems), 'admin was notified of the submission')
got = A('GET', f"/api/workspace/items/{item['id']}/download", raw=True)
ok(got == report, 'admin downloads the shared asset (same bytes)')
rv = A('POST', f"/api/workspace/tasks/{task['id']}/review", {'decision': 'approve', 'note': 'Good, matches the expected rejects.'})
ok(rv.get('status') == 'done', 'admin approved: task done')
tn = T('GET', '/api/workspace/notifications'); titems = tn.get('items', tn) if isinstance(tn, dict) else tn
ok(any('approved' in (n.get('text') or n.get('message') or '') for n in titems), 'tester was notified of the approval')
print('ALL TASK CYCLE CHECKS PASSED' if ok_all else 'SOME CHECKS FAILED'); sys.exit(0 if ok_all else 1)
