"""Screenshots for the README and the user guide, taken from the running test stack (bash testkit/stack.sh up).

    python3 testkit/screenshots.py [output folder, default docs/images]

Seeds a little sample data first (a team group with a few notes), so the pictures show a working system instead of
empty pages. Safe to run again: it reuses what is already there.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(__file__))
import lib  # noqa: E402
from ui import Session  # noqa: E402

OUT = sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(__file__), '..', 'docs', 'images')
os.makedirs(OUT, exist_ok=True)


def seed():
    a = lib.Api(); a.login(); c = a.call
    groups = c('GET', '/api/workspace/groups')['items']
    if not any(x.get('name') == 'Operations' for x in groups):
        c('POST', '/api/workspace/groups', {'name': 'Operations', 'description': 'Releases and on-call hand-overs'})
    gid = next(x['id'] for x in groups if x.get('kind') == 'admins')      # the group the administrator sees first
    if not c('GET', f'/api/workspace/groups/{gid}/items')['items']:
        for title, desc, text in (
                ('Release checklist', 'Before each update', 'Backups verified\nCertificates valid\nMonitoring alerts reviewed'),
                ('On-call hand-over', 'Week 52', 'Disk at 46 %, watch the log volume\nNo open incidents'),
                ('Access request', 'New team member', 'Account for the support team, Team Workspace and Logs only')):
            c('POST', f'/api/workspace/groups/{gid}/items', {'kind': 'note', 'title': title, 'description': desc, 'payload': {'text': text}})
        c('POST', f'/api/workspace/groups/{gid}/items', {'kind': 'json', 'title': 'Alert thresholds', 'description': 'Exported settings',
                                                          'payload': {'cpu_pct': 90, 'disk_pct': 85, 'for_minutes': 5}})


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
        tab('configuration'); pg.click('#cfg-tab-system'); pg.wait_for_timeout(2000); snap('cfg_system')
        sub('Secrets'); snap('cfg_secrets')
        tab('admin'); snap('admin')
        tabs_btn = pg.get_by_role('button', name='Tabs', exact=True)
        if tabs_btn.count():
            tabs_btn.first.click(); pg.wait_for_timeout(1200); snap('admin_tabs'); pg.keyboard.press('Escape'); pg.wait_for_timeout(600)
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
