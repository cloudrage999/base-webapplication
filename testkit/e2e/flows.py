"""What people do in the platform's tabs, in the real browser, on the test stack (testkit/stack.sh up). A product adds its
own flows in its own suites.
    python3 testkit/e2e/flows.py            exit 1 when a flow fails; screenshots in /tmp/e2e/flows
"""
import os, re, sys, time, traceback
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
from ui import Session  # noqa: E402
from lib import Api     # noqa: E402

OUT = '/tmp/e2e/flows'
results = []


def flow(fn):
    def run(s, ctx):
        name = fn.__name__
        t0 = time.time()
        s.errors.clear()
        try:
            note = fn(s, ctx) or ''
            errs = [e for e in s.errors if 'favicon' not in e]
            if errs:
                raise AssertionError(f'console errors: {errs[:3]}')
            results.append((name, True, f'{note} ({time.time() - t0:.1f} s)'))
            print(f'  ok   {name}: {note}')
        except Exception as e:
            results.append((name, False, f'{e.__class__.__name__}: {e}'))
            print(f'  FAIL {name}: {e.__class__.__name__}: {str(e)[:300]}')
            traceback.print_exc(limit=2)
        finally:
            try:
                s.page.screenshot(path=f'{OUT}/{name}.png')
                s.page.keyboard.press('Escape')
            except Exception:
                pass
    return run


def tab(pg, t, wait=2000):
    pg.click(f'#tab-{t}')
    pg.mouse.move(900, 450)                          # off the sidebar, which widens while hovered
    pg.wait_for_timeout(wait)


def toasts(pg):
    return [t.replace('\n', ' | ')[:200] for t in pg.locator('[data-sonner-toast]').all_inner_texts()]


@flow
def team_chat(s, ctx):
    pg = s.page; tab(pg, 'team', 2000)
    pg.locator('button[aria-label^="Team chat"]').first.click(); pg.wait_for_timeout(1500)
    panel = pg.locator('section[aria-label="Team chat"]')
    panel.get_by_text('Administrators', exact=True).first.click(); pg.wait_for_timeout(1500)
    msg = f'e2e hello {int(time.time())}'
    box = panel.locator('textarea[placeholder="Message…"]')
    box.fill(msg); box.press('Enter'); pg.wait_for_timeout(2000)
    assert panel.locator(f'text={msg}').count() >= 1, 'the message did not appear'
    return 'message sent and shown in the conversation'


@flow
def logs_filter_and_export(s, ctx):
    pg = s.page; tab(pg, 'logs', 2500)
    rows = pg.locator('main table tbody tr').count()
    assert rows > 0, 'no audit events listed'
    with pg.expect_download(timeout=30000) as dl:
        pg.locator('button:has-text("Export CSV")').click()
    path = f'{OUT}/audit.csv'; dl.value.save_as(path)
    lines = open(path, encoding='utf-8-sig').read().splitlines()
    assert len(lines) > 1 and ',' in lines[0], 'empty export'
    return f'{rows} events on screen; CSV with {len(lines) - 1} rows'


@flow
def configuration_settings(s, ctx):
    """Configuration > Settings: plain words in groups; change a number through its dialog, refuse a bad one, put the
    default back; Secrets lists the stack's passwords by name, never their values."""
    pg = s.page; api = ctx['api']; tab(pg, 'configuration', 2500)
    pg.click('#cfg-tab-system'); pg.wait_for_timeout(1500)
    groups = pg.eval_on_selector_all('[data-setting-group]', 'els => els.map(e => e.dataset.settingGroup)')
    assert groups[:4] == ['Sign-in', 'Team Workspace storage', 'Backups', 'Audit log'], groups
    assert 'REDIS_URL' not in pg.inner_text('main'), 'an install setting is editable on the page'
    row = pg.locator('[data-setting="BACKUP_INTERVAL_HOURS"]')
    assert 'Time between automatic backups' in row.inner_text() and '6 hours' in row.inner_text(), row.inner_text()
    row.get_by_role('button', name='Change Time between automatic backups').click(); pg.wait_for_timeout(600)
    box = pg.get_by_role('dialog').locator('input[type=number]')
    box.fill('0'); pg.wait_for_timeout(200)
    assert pg.get_by_role('dialog').get_by_role('button', name='Save', exact=True).is_disabled(), 'a value out of range can be saved'
    box.fill('12'); pg.get_by_role('dialog').get_by_role('button', name='Save', exact=True).click(); pg.wait_for_timeout(1500)
    cfg = {r['key']: r for r in api.call('GET', '/api/admin/config')['config']}
    assert cfg['BACKUP_INTERVAL_HOURS']['value'] == '12', cfg['BACKUP_INTERVAL_HOURS']
    assert '12 hours' in row.inner_text() and 'changed' in row.inner_text(), row.inner_text()
    row.get_by_role('button', name='Change Time between automatic backups').click(); pg.wait_for_timeout(600)
    pg.get_by_role('dialog').get_by_role('button', name='Use the default').click()
    pg.get_by_role('dialog').get_by_role('button', name='Save', exact=True).click(); pg.wait_for_timeout(1500)
    cfg = {r['key']: r for r in api.call('GET', '/api/admin/config')['config']}
    assert cfg['BACKUP_INTERVAL_HOURS']['value'] == '6', cfg['BACKUP_INTERVAL_HOURS']
    mfa = pg.locator('[data-setting="MFA_REQUIRED"]')
    mfa.get_by_role('button', name='Change Two-step sign-in required for').click(); pg.wait_for_timeout(600)
    radios = pg.get_by_role('dialog').get_by_role('radio')
    assert radios.count() == 3 and pg.get_by_role('dialog').get_by_role('radio', name='Nobody (optional for everyone)').get_attribute('aria-checked') == 'true'
    pg.get_by_role('dialog').get_by_role('button', name='Cancel').click(); pg.wait_for_timeout(500)
    pg.click('#cfg-tab-secrets'); pg.wait_for_timeout(1500)
    body = pg.inner_text('main')
    assert 'Database password' in body and 'Encryption key' in body, 'the secrets are not listed by name'
    return 'groups shown; 6 -> 12 -> default 6 hours saved through the dialog; 0 refused; secrets listed'


@flow
def monitoring_live(s, ctx):
    pg = s.page; tab(pg, 'monitoring', 3000)
    body = pg.inner_text('main')
    assert 'postgresql' in body.lower() and 'redis' in body.lower(), 'the built-in health checks are not shown'
    return 'built-in health shown (PostgreSQL, Redis)'


@flow
def admin_users(s, ctx):
    pg = s.page; tab(pg, 'admin', 2500)
    body = pg.inner_text('main')
    assert 'dana' in body, 'the user list does not show the test user'
    return 'users listed'


def main():
    os.makedirs(OUT, exist_ok=True)
    ctl = int(os.environ.get('REDIS_DB', '0')) + 1
    os.system(f'redis-cli -p 6379 -n {ctl} --scan --pattern "login_*" | xargs -r redis-cli -p 6379 -n {ctl} del >/dev/null')
    api = Api(); api.login()
    ctx = {'api': api}
    with Session() as s:
        s.login()
        for f in (team_chat, logs_filter_and_export, configuration_settings, monitoring_live, admin_users):
            f(s, ctx)
    bad = [r for r in results if not r[1]]
    print(f'\n{len(results) - len(bad)} of {len(results)} flows passed')
    sys.exit(1 if bad else 0)


if __name__ == '__main__':
    main()
