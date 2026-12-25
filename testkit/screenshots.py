"""Screenshots for the README and the user guide, taken from the running test stack (bash testkit/stack.sh up).

    python3 testkit/screenshots.py [output folder, default docs/images]

Seeds a little sample data first (simulated servers, a team group with a note and a chat message), so the pictures
show a working system instead of empty pages. Everything it creates (servers web-1, web-2, db-1, win-desk-1, the Operations group, a few notes) is
safe to run again: it reuses what is already there.
"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(__file__))
import lib  # noqa: E402
from ui import Session  # noqa: E402

OUT = sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(__file__), '..', 'docs', 'images')
os.makedirs(OUT, exist_ok=True)


def seed():
    a = lib.Api(); a.login(); c = a.call
    c('PUT', '/api/infra/settings', {'allow_terminal': True})
    have = {s['name']: s for s in c('GET', '/api/infra/servers')}
    for name, host in (('web-1', '10.20.0.21'), ('web-2', '10.20.0.22'), ('db-1', '10.20.0.31')):
        if name in have:
            continue
        body = {'name': name, 'transport': 'ssh', 'host': host, 'port': 22, 'username': 'ops', 'password': 'pw',
                'os_family': 'linux', 'monitor': True, 'protocols': ['ssh'], 'tags': ['demo']}
        t = c('POST', '/api/infra/test', body)
        srv = c('POST', '/api/infra/servers', body)
        if t.get('host_key') and srv.get('id'):
            c('POST', f"/api/infra/servers/{srv['id']}/host-key", {'fingerprint': t['host_key'], 'algorithm': t['host_key_alg']})
    if 'win-desk-1' not in have:
        c('POST', '/api/infra/servers', {'name': 'win-desk-1', 'transport': 'ssh', 'host': '127.0.0.1', 'username': 'CORP\\ops',
                                         'password': 'pw', 'os_family': 'windows', 'monitor': False, 'protocols': ['rdp'], 'rdp_port': 3389})
    users = {u['username']: u for u in c('GET', '/api/admin/users')}
    servers = {x['name']: x for x in c('GET', '/api/infra/servers')}
    if 'dana' in users:
        for n, protos, files in (('web-1', ['ssh'], True), ('web-2', ['ssh'], False), ('win-desk-1', ['rdp'], False)):
            if n in servers:
                c('PUT', '/api/infra/access/grant', {'user_id': users['dana']['id'], 'server_id': servers[n]['id'], 'protocols': protos, 'files': files})
    groups = c('GET', '/api/workspace/groups')['items']
    if not any(x.get('name') == 'Operations' for x in groups):
        c('POST', '/api/workspace/groups', {'name': 'Operations', 'description': 'Servers, releases and on-call hand-overs'})
    gid = next(x['id'] for x in groups if x.get('kind') == 'admins')      # the group the administrator sees first
    if not c('GET', f'/api/workspace/groups/{gid}/items')['items']:
        for title, desc, text in (
                ('Release checklist', 'Before each update', 'Backups verified\nCertificates valid\nMonitoring alerts reviewed'),
                ('On-call hand-over', 'Week 52', 'web-2 disk at 46 %, watch the log volume\nNo open incidents'),
                ('Firewall request', 'Remote Access networks', 'Allow 10.20.0.0/24 for the support team')):
            c('POST', f'/api/workspace/groups/{gid}/items', {'kind': 'note', 'title': title, 'description': desc, 'payload': {'text': text}})
        c('POST', f'/api/workspace/groups/{gid}/items', {'kind': 'json', 'title': 'Alert thresholds', 'description': 'Exported settings',
                                                          'payload': {'cpu_pct': 90, 'disk_pct': 85, 'for_minutes': 5}})
    time.sleep(20)                           # let the Infrastructure Center collect a few readings


def shoot():
    with Session() as s:
        pg = s.page
        pg.goto(lib.BASE.replace(':8000', ':5173') + '/static/' if 'KIT_UI' not in os.environ else os.environ['KIT_UI'])
        pg.wait_for_timeout(2500)
        pg.screenshot(path=f'{OUT}/login.png')
        s.login()

        def tab(t, wait=2500):
            pg.click(f'#tab-{t}'); pg.mouse.move(1200, 600); pg.wait_for_timeout(wait)

        def sub(label, wait=2500):
            loc = pg.get_by_role('tab', name=label, exact=True)
            if loc.count() == 0:
                loc = pg.get_by_role('button', name=label, exact=True)
            loc.first.click(); pg.mouse.move(1200, 600); pg.wait_for_timeout(wait)

        def snap(name):
            pg.screenshot(path=f'{OUT}/{name}.png'); print('  ', name)

        tab('home'); snap('home')
        tab('team'); snap('team')
        sub('Library'); snap('team_library')
        tab('monitoring', 3500); snap('monitoring')
        sub('Infrastructure', 4000); snap('infra')
        sub('Remote Access', 2500); snap('remote_home')
        sub('Access', 2500); snap('ra_access')
        tab('configuration'); pg.click('#cfg-tab-system'); pg.wait_for_timeout(2000); snap('cfg_system')
        sub('Infrastructure secrets'); snap('cfg_secrets')
        tab('admin'); snap('admin')
        tab('logs'); snap('logs')
        pg.locator('button[aria-label^="Personalise"], button[title^="Personalise"]').first.click(); pg.wait_for_timeout(1500)
        snap('personalise')
        bad = [e for e in s.errors if 'favicon' not in e]
        if bad:
            print('console errors:', bad[:5])


def shrink():
    """Screenshots are kept in the repository: 1280 px wide, 256-colour palette (about a fifth of the size)."""
    from PIL import Image
    for f in sorted(os.listdir(OUT)):
        if f.endswith('.png'):
            p = os.path.join(OUT, f)
            im = Image.open(p).convert('RGB')
            if im.width > 1280:
                im = im.resize((1280, round(im.height * 1280 / im.width)), Image.LANCZOS)
            im.quantize(colors=256, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.FLOYDSTEINBERG).save(p)


if __name__ == '__main__':
    seed()
    shoot()
    shrink()
