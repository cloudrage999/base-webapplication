"""What people do in the platform's tabs, in the real browser, on the test stack (testkit/stack.sh up: simulated servers,
desktop gateway stand-in). A product adds its own flows in its own suites.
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
def configuration_view(s, ctx):
    pg = s.page; tab(pg, 'configuration', 2500)
    pg.click('#cfg-tab-system'); pg.wait_for_timeout(1500)
    body = pg.inner_text('main')
    assert 'BACKUP_RETENTION_DAYS' in body or 'Backup' in body, 'the system settings are not listed'
    return 'system settings shown'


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
        for f in (team_chat, logs_filter_and_export, configuration_view, monitoring_live, admin_users):
            f(s, ctx)
    bad = [r for r in results if not r[1]]
    print(f'\n{len(results) - len(bad)} of {len(results)} flows passed')
    sys.exit(1 if bad else 0)


if __name__ == '__main__':
    main()
