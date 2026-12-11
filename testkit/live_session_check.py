"""Live sessions end to end (real backend + stand-in guacd): admin sees the session, ends it; revoking the grant ends it."""
import sys, asyncio, time
import os; sys.path.insert(0, os.path.dirname(os.path.abspath(__file__))); from lib import Api
import websockets
def ok(c, m):
    print(('PASS ' if c else 'FAIL ') + m)
    if not c: sys.exit(1)
a = Api(); a.login(); c = a.call
us = c('GET', '/api/admin/users'); us = us.get('users', us) if isinstance(us, dict) else us
u = next(x for x in us if x['username'] == 'ratest1')
win = next(s for s in c('GET', '/api/infra/servers') if s['name'] == 'win-desk-1')
c('PUT', '/api/infra/settings', {'allow_terminal': True})
c('PUT', '/api/infra/access/grant', {'user_id': u['id'], 'server_id': win['id'], 'protocols': ['rdp'], 'files': False})
u2 = Api(); r = u2.call('POST', '/api/auth/login', {'username': 'ratest1', 'password': 'Remote#Test2026xz'}); u2.tok = r.get('access_token')
ok(u2.tok, 'user logged in')

async def session(action, label, expect):
    tk = u2.call('POST', f"/api/remote/servers/{win['id']}/ticket", {'protocol': 'rdp', 'width': 1024, 'height': 640})
    ok(tk.get('ticket'), f'{label}: ticket')
    async with websockets.connect(f"ws://127.0.0.1:8000/ws/remote/{win['id']}?ticket={tk['ticket']}", max_size=None) as w:
        await asyncio.wait_for(w.recv(), 5)
        await asyncio.sleep(0.5)
        live = c('GET', '/api/infra/access/sessions')['sessions']
        mine = [x for x in live if x['username'] == 'ratest1' and x['server_id'] == win['id']]
        ok(len(mine) == 1 and mine[0]['protocol'] == 'rdp', f'{label}: listed as live ({len(live)} live)')
        t0 = time.time(); action(mine[0]['id'])
        last, closed = '', False
        try:
            while time.time() - t0 < 25:
                m = await asyncio.wait_for(w.recv(), 25)
                if isinstance(m, str) and 'Session ended' in m: last = m
        except websockets.ConnectionClosed:
            closed = True
        ok(closed and expect in last and time.time() - t0 < 5, f'{label}: ended in {time.time() - t0:.1f} s with "{last[-80:]}"')
    await asyncio.sleep(0.5)
    ok(not [x for x in c('GET', '/api/infra/access/sessions')['sessions'] if x['username'] == 'ratest1'], f'{label}: gone from the live list')

asyncio.run(session(lambda sid: ok(c('POST', f'/api/infra/access/sessions/{sid}/end').get('ok'), 'admin End accepted'), 'admin end', 'Ended by an administrator'))
asyncio.run(session(lambda sid: c('PUT', '/api/infra/access/grant', {'user_id': u['id'], 'server_id': win['id'], 'protocols': [], 'files': False}), 'grant removed', 'do not have this kind of access'))
ok(u2.call('POST', f"/api/remote/servers/{win['id']}/ticket", {'protocol': 'rdp'}).get('_error') == 403, 'after revoke: new ticket refused')
ok(c('POST', '/api/infra/access/sessions/deadbeef/end').get('_error') == 404, 'ending an unknown session: 404')
ok(u2.call('GET', '/api/infra/access/sessions').get('_error') == 403, 'a normal user cannot list live sessions')
print('ALL LIVE-SESSION CHECKS PASSED')
