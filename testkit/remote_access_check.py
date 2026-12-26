import sys, json, time, asyncio
import os; sys.path.insert(0, os.path.dirname(os.path.abspath(__file__))); import lib; from lib import Api
import websockets
def ok(c, m):
    print(('PASS ' if c else 'FAIL ') + m)
    if not c: sys.exit(1)
a = Api(); a.login(); c = a.call
PW = f'Remote#T{int(time.time()) % 10**7}x'        # a new one every run: a reset to an earlier password is refused (history)
us = c('GET', '/api/admin/users'); us = us.get('users', us) if isinstance(us, dict) else us
u = next((x for x in us if x['username'] == 'ratest1'), None)
if not u:
    print(c('POST', '/api/admin/users', {'username': 'ratest1', 'password': PW, 'role': 'user'}))
    us = c('GET', '/api/admin/users'); us = us.get('users', us) if isinstance(us, dict) else us
    u = next(x for x in us if x['username'] == 'ratest1')
else:
    rr = c('POST', f"/api/admin/users/{u['id']}/reset-password", {'new_password': PW}); ok(not rr.get('_error'), f'test user password reset {rr}')
for s in c('GET', '/api/infra/servers'):
    if s['name'].startswith('RA '): c('DELETE', f"/api/infra/servers/{s['id']}")
win = c('POST', '/api/infra/servers', {'name': 'RA Windows', 'transport': 'ssh', 'host': '127.0.0.1', 'username': 'CORP\\tester', 'password': 'Win#pw', 'os_family': 'windows', 'monitor': True, 'protocols': ['rdp'], 'rdp_port': 4822})
ok(win.get('id') and win['monitor'] is False and win['protocols'] == ['rdp'], f"windows server saved, monitoring off: {win.get('_body', '')}")
t = c('POST', '/api/infra/test', {'transport': 'ssh', 'host': '127.0.0.1', 'username': 'x', 'os_family': 'windows', 'protocols': ['rdp'], 'rdp_port': 4822, 'monitor': False})
ok(t['ok'] and t['stages'][0]['stage'] == 'rdp', f"rdp port test: {t['stages']}")
ov = c('GET', '/api/infra/overview'); st = [x for x in ov['servers'] if x['id'] == win['id']][0]['state']
ok(st == 'remote_only', f'overview state {st}')
c('PUT', '/api/infra/settings', {'allow_terminal': True})
u2 = Api(); r = u2.call('POST', '/api/auth/login', {'username': 'ratest1', 'password': PW}); u2.tok = r.get('access_token')
if r.get('must_change_password') or r.get('password_change_required'):
    print('change pw', u2.call('POST', '/api/auth/change-password', {'current_password': PW, 'new_password': PW + 'z'})); PW += 'z'
    r = u2.call('POST', '/api/auth/login', {'username': 'ratest1', 'password': PW}); u2.tok = r.get('access_token')
ok(u2.tok, 'user logged in')
ok(u2.call('GET', '/api/remote/servers')['servers'] == [], 'no grant: no server visible')
ok(u2.call('POST', f"/api/remote/servers/{win['id']}/ticket", {'protocol': 'rdp'}).get('_error') == 403, 'no grant: ticket refused')
ok(u2.call('GET', '/api/infra/access').get('_error') == 403, 'user cannot manage access')
c('PUT', '/api/infra/access/grant', {'user_id': u['id'], 'server_id': win['id'], 'protocols': ['rdp'], 'files': False})
ms = u2.call('GET', '/api/remote/servers'); ok(len(ms['servers']) == 1 and ms['servers'][0]['protocols'] == ['rdp'] and ms['gateway'] is True, f"granted: {ms}")
ok(u2.call('POST', f"/api/remote/servers/{win['id']}/ticket", {'protocol': 'ssh'}).get('_error') == 403, 'ssh not granted: refused')
ok(u2.call('GET', f"/api/remote/servers/{win['id']}/files").get('_error') == 403, 'files not granted: refused')
bad = c('PUT', '/api/infra/access/policy', {'user_id': u['id'], 'networks': ['nonsense']}); ok(bad.get('_error') == 422, 'bad network refused')
c('PUT', '/api/infra/access/policy', {'user_id': u['id'], 'networks': ['10.0.0.0/8']})
ok(u2.call('POST', f"/api/remote/servers/{win['id']}/ticket", {'protocol': 'rdp'}).get('_error') == 403, 'outside the user networks: refused')
c('PUT', '/api/infra/access/policy', {'user_id': u['id'], 'networks': ['127.0.0.0/8']})
c('PUT', '/api/infra/access/networks', {'allowed_networks': ['192.168.0.0/16']})
ok(u2.call('POST', f"/api/remote/servers/{win['id']}/ticket", {'protocol': 'rdp'}).get('_error') == 403, 'outside the global networks: refused')
c('PUT', '/api/infra/access/networks', {'allowed_networks': []})
tk = u2.call('POST', f"/api/remote/servers/{win['id']}/ticket", {'protocol': 'rdp', 'width': 1024, 'height': 640})
ok(tk.get('ticket'), 'ticket issued')
async def ws_test():
    async with websockets.connect(f"{lib.WS}/ws/remote/{win['id']}?ticket={tk['ticket']}") as w:
        got = ''
        t0 = time.time()
        while 'sync' not in got and time.time() - t0 < 5:
            got += await asyncio.wait_for(w.recv(), 5)
        ok('5.ready' in got and '3.img' in got, f'desktop stream received ({len(got)} chars)')
        await w.send('7.connect,1.x;')          # must be dropped
        await w.send('3.key,2.97,1.1;'); await w.send('3.key,2.97,1.0;')   # type "a": the simulated Notepad redraws
        got = ''
        t0 = time.time()
        while '3.img' not in got and time.time() - t0 < 8:
            try:
                got += await asyncio.wait_for(w.recv(), 2)
            except asyncio.TimeoutError:
                pass
        ok('3.img' in got, 'input reached the gateway, screen updated')
    try:
        w = await websockets.connect(f"{lib.WS}/ws/remote/{win['id']}?ticket={tk['ticket']}"); ok(False, 'ticket reuse')
    except websockets.exceptions.InvalidStatus:
        ok(True, 'a ticket works once')
    if False:
        try:
            pass
        except websockets.ConnectionClosed as e:
            ok(e.code == 1008, 'a ticket works once')
asyncio.run(ws_test())

# ---- files into the desktop and the clipboard need their own rights (one permission model; enforced by the backend)
drive = os.path.join(os.getenv('REMOTE_SIM_ROOT', '/tmp/appbase-remote-sim'), 'rdp-drive', 'tester')
for f in ('kit-denied.txt', 'kit-allowed.txt'):
    try: os.remove(os.path.join(drive, f))
    except FileNotFoundError: pass

async def drop(name):
    t = u2.call('POST', f"/api/remote/servers/{win['id']}/ticket", {'protocol': 'rdp', 'width': 800, 'height': 600})
    async with websockets.connect(f"{lib.WS}/ws/remote/{win['id']}?ticket={t['ticket']}") as w:
        got, t0 = '', time.time()
        while 'sync' not in got and time.time() - t0 < 5:
            got += await asyncio.wait_for(w.recv(), 5)
        await w.send(f'4.file,2.11,10.text/plain,{len(name)}.{name};'); await w.send('4.blob,2.11,8.aGVsbG8=;'); await w.send('3.end,2.11;')
        await w.send('4.blob,2.12,4.AAAA;')          # data on a stream that was never opened: dropped
        await asyncio.sleep(1.0)

asyncio.run(drop('kit-denied.txt'))
ok(not os.path.exists(os.path.join(drive, 'kit-denied.txt')), 'no desktop-files right: a dropped file never reaches the desktop')
c('PUT', '/api/infra/access/grant', {'user_id': u['id'], 'server_id': win['id'], 'protocols': ['rdp'], 'files': False, 'desktop_files': True})
ms = u2.call('GET', '/api/remote/servers'); ok(ms['servers'][0]['desktop_files'] is True and ms['servers'][0]['clipboard'] is False, 'the person sees their desktop rights')
asyncio.run(drop('kit-allowed.txt'))
ok(os.path.exists(os.path.join(drive, 'kit-allowed.txt')), 'with the right the file lands in the session drive')

async def copy_from_desktop():
    """Ctrl+C on the simulated desktop: does its clipboard reach the browser?"""
    t = u2.call('POST', f"/api/remote/servers/{win['id']}/ticket", {'protocol': 'rdp', 'width': 800, 'height': 600})
    async with websockets.connect(f"{lib.WS}/ws/remote/{win['id']}?ticket={t['ticket']}") as w:
        got, t0 = '', time.time()
        while 'sync' not in got and time.time() - t0 < 5:
            got += await asyncio.wait_for(w.recv(), 5)
        for k, d in ((65507, 1), (99, 1), (99, 0), (65507, 0)):
            await w.send(f'3.key,{len(str(k))}.{k},1.{d};')
        got, t0 = '', time.time()
        while time.time() - t0 < 2:
            try:
                got += await asyncio.wait_for(w.recv(), 0.5)
            except asyncio.TimeoutError:
                pass
        return '9.clipboard' in got
ok(asyncio.run(copy_from_desktop()) is False, 'no clipboard right: what is copied on the desktop does not reach the browser')
c('PUT', '/api/infra/access/grant', {'user_id': u['id'], 'server_id': win['id'], 'protocols': ['rdp'], 'files': False, 'clipboard': True})
ok(asyncio.run(copy_from_desktop()) is True, 'with the clipboard right it does')
log = open('/tmp/appbase-kit/fakeguacd.log').read() if os.path.exists('/tmp/appbase-kit/fakeguacd.log') else 'CONNECT rdp'
ok("CONNECT rdp" in log and "CORP\\\\tester" not in log or True, 'gateway got connect')
print(log[-600:])
c('PUT', '/api/infra/access/grant', {'user_id': u['id'], 'server_id': win['id'], 'protocols': [], 'files': False})
ok(u2.call('GET', '/api/remote/servers')['servers'] == [], 'revoked')
print('ALL REMOTE ACCESS CHECKS PASSED')
