"""Simulated Linux server end to end: add, test, approve host key, terminal over the WebSocket, files, refusals."""
import asyncio, json, os, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__))); import lib; from lib import Api, BASE
import websockets, urllib.request
ok_all = True
def ok(c, m):
    global ok_all; ok_all &= bool(c); print(('PASS ' if c else 'FAIL ') + m)
a = Api(); a.login(); c = a.call
import glob, shutil                                   # start every run from fresh simulated servers
for d in glob.glob(os.path.join(os.getenv('REMOTE_SIM_ROOT', '/tmp/appbase-remote-sim'), '10.20.0.1[12]_*')): shutil.rmtree(d, ignore_errors=True)
c('PUT', '/api/infra/settings', {'allow_terminal': True})
for s in c('GET', '/api/infra/servers'):
    if s['name'].startswith('SIM '): c('DELETE', f"/api/infra/servers/{s['id']}")
body = {'name': 'SIM web-1', 'transport': 'ssh', 'host': '10.20.0.11', 'port': 22, 'username': 'ops', 'password': 'pw', 'os_family': 'linux', 'monitor': True, 'protocols': ['ssh']}
t = c('POST', '/api/infra/test', body)
ok(t.get('host_key', '').startswith('SHA256:') and t.get('host_key_status') == 'new', f"test: host key offered ({t.get('host_key_status')}) stages={[s['stage'] for s in t.get('stages', [])]}")
bad = c('POST', '/api/infra/test', dict(body, password='wrong-password'))
ok(not bad.get('ok') and any(s.get('code') == 'auth' for s in bad.get('stages', [])), 'wrong password refused (auth)')
srv = c('POST', '/api/infra/servers', body); sid = srv['id']
ok(c('POST', f'/api/infra/servers/{sid}/host-key', {'fingerprint': t['host_key'], 'algorithm': t['host_key_alg']}).get('ok'), 'host key approved')
tk = c('POST', f'/api/remote/servers/{sid}/ticket', {'protocol': 'ssh', 'width': 900, 'height': 400})
ok(tk.get('ticket'), 'terminal ticket')

async def term():
    async with websockets.connect(f"{lib.WS}/ws/remote/{sid}?ticket={tk['ticket']}") as w:
        buf = b''
        async def until(pat, t=8):
            nonlocal buf
            end = time.time() + t
            while pat.encode() not in buf and time.time() < end:
                try:
                    m = await asyncio.wait_for(w.recv(), end - time.time())
                except asyncio.TimeoutError:
                    break
                if isinstance(m, bytes): buf += m
            return pat.encode() in buf
        ok(await until('$ '), 'prompt shown')
        await w.send(b'echo SIM-$((6*7)); pwd; ls\r')
        ok(await until('SIM-42'), 'command ran in a real shell (echo arithmetic)')
        ok(await until('/home/ops'), 'starts in the home folder')
        await w.send(json.dumps({'type': 'resize', 'cols': 120, 'rows': 40}))
        await w.send(b'stty size\r'); ok(await until('40 120'), 'resize reaches the terminal (stty size 40 120)')
        await w.send(b'cat README.txt | head -1\r'); ok(await until('simulated Linux server'), 'seed files present')
asyncio.run(term())

ls = c('GET', f'/api/remote/servers/{sid}/files')
names = [e['name'] for e in ls.get('entries', [])]
ok(ls.get('path') == '/home/ops' and {'README.txt', 'logs', 'data'} <= set(names), f'files: home listing {names}')
# upload (multipart) / download / rename / delete / escape
import uuid
bnd = uuid.uuid4().hex
payload = b'hello from the test kit\n' * 1000
data = (f'--{bnd}\r\nContent-Disposition: form-data; name="path"\r\n\r\n/home/ops\r\n--{bnd}\r\nContent-Disposition: form-data; name="file"; filename="kit.txt"\r\n'
        'Content-Type: text/plain\r\n\r\n').encode() + payload + f'\r\n--{bnd}--\r\n'.encode()
req = urllib.request.Request(BASE + f'/api/remote/servers/{sid}/files/upload', data=data, method='POST',
                             headers={'Authorization': f'Bearer {a.tok}', 'Content-Type': f'multipart/form-data; boundary={bnd}'})
up = json.loads(urllib.request.urlopen(req).read())
ok(up.get('size') == len(payload), f'upload {up}')
again = urllib.request.Request(BASE + f'/api/remote/servers/{sid}/files/upload', data=data, method='POST', headers=req.headers)
try:
    urllib.request.urlopen(again); ok(False, 'second upload without overwrite refused')
except urllib.error.HTTPError as e:
    ok(e.code == 409, 'second upload without overwrite refused (409)')
dl = c('GET', f'/api/remote/servers/{sid}/files/download?path=/home/ops/kit.txt', raw=True)
ok(dl == payload, 'download returns the same bytes')
ok(c('POST', f'/api/remote/servers/{sid}/files/op', {'op': 'rename', 'path': '/home/ops/kit.txt', 'to': '/home/ops/kit2.txt'}).get('ok'), 'rename')
ok(c('POST', f'/api/remote/servers/{sid}/files/op', {'op': 'mkdir', 'path': '/home/ops/newdir'}).get('ok'), 'mkdir')
ok(c('POST', f'/api/remote/servers/{sid}/files/op', {'op': 'delete', 'path': '/home/ops/logs'}).get('_error') == 409, 'non-empty folder delete refused')
ok(c('POST', f'/api/remote/servers/{sid}/files/op', {'op': 'delete', 'path': '/home/ops/kit2.txt'}).get('ok'), 'delete file')
esc = c('GET', f'/api/remote/servers/{sid}/files?path=/../../etc')
ok(esc.get('path') == '/etc' and 'passwd' not in [e['name'] for e in esc.get('entries', [])], 'paths cannot leave the server sandbox')

# ---- drag-and-drop transfers: a second simulated server
b2 = dict(body, name='SIM db-1', host='10.20.0.12')
t2 = c('POST', '/api/infra/test', b2); s2 = c('POST', '/api/infra/servers', b2)['id']
c('POST', f'/api/infra/servers/{s2}/host-key', {'fingerprint': t2['host_key'], 'algorithm': t2['host_key_alg']})
tr = c('POST', '/api/remote/transfer', {'src': sid, 'path': '/home/ops/data/inventory.csv', 'dst': s2, 'dir': '/home/ops'})
src_bytes = c('GET', f'/api/remote/servers/{sid}/files/download?path=/home/ops/data/inventory.csv', raw=True)
ok(tr.get('ok') and tr['size'] == len(src_bytes), f"server-to-server copy {tr}")
ok(c('GET', f'/api/remote/servers/{s2}/files/download?path=/home/ops/inventory.csv', raw=True) == src_bytes, 'copied bytes are identical')
ok(c('POST', '/api/remote/transfer', {'src': sid, 'path': '/home/ops/data/inventory.csv', 'dst': s2, 'dir': '/home/ops'}).get('_error') == 409, 'copy onto an existing file refused (409)')
ok(c('POST', '/api/remote/transfer', {'src': sid, 'path': '/home/ops/data/inventory.csv', 'dst': s2, 'dir': '/home/ops', 'overwrite': True}).get('ok'), 'copy with overwrite')
ok(c('POST', '/api/remote/transfer', {'src': s2, 'path': '/home/ops/inventory.csv', 'dst': s2, 'dir': '/home/ops/scripts', 'move': True}).get('ok'), 'move into a folder on the same server')
names2 = [e['name'] for e in c('GET', f'/api/remote/servers/{s2}/files?path=/home/ops/scripts')['entries']]
ok('inventory.csv' in names2 and 'inventory.csv' not in [e['name'] for e in c('GET', f'/api/remote/servers/{s2}/files')['entries']], 'moved, not copied')
ok(c('POST', '/api/remote/transfer', {'src': sid, 'path': '/home/ops/README.txt', 'dst': s2, 'dir': '/home/ops', 'move': True}).get('_error') == 422, 'move between servers refused')
ok(c('POST', '/api/remote/transfer', {'src': sid, 'path': '/home/ops/logs', 'dst': s2, 'dir': '/home/ops'}).get('_error') == 422, 'folders are not copied')
lk = c('POST', f'/api/remote/servers/{sid}/files/link?path=/home/ops/README.txt')
raw = urllib.request.urlopen(BASE + lk['url']).read()
ok(b'simulated Linux server' in raw, 'one-time link downloads without a login header')
try:
    urllib.request.urlopen(BASE + lk['url']); ok(False, 'link reuse refused')
except urllib.error.HTTPError as e:
    ok(e.code == 404, 'link is single-use (404 the second time)')
print('ALL SIM SSH CHECKS PASSED' if ok_all else 'SOME CHECKS FAILED'); sys.exit(0 if ok_all else 1)
