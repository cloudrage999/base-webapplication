"""Tab access per person (Admin Panel > User Management > Tabs), testkit/stack.sh up:
the admin hides tabs for a test user; the user's /me and app show exactly the others; a change while the user is signed in applies at
once (the tab on screen moves to one the person has); administrators cannot be restricted and one tab always stays visible.
    python3 testkit/e2e/tab_access_check.py
"""
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
from lib import Api  # noqa: E402
from ui import Session, URL  # noqa: E402

ok_n = fail_n = 0


def check(name, cond, extra=''):
    global ok_n, fail_n
    ok_n += bool(cond); fail_n += not cond
    print(('  ok   ' if cond else '  FAIL ') + name + ('' if cond else f'  {extra}'))


def main():
    ctl = int(os.environ.get('REDIS_DB', '0')) + 1
    os.system(f'redis-cli -p 6379 -n {ctl} --scan --pattern "login_*" | xargs -r redis-cli -p 6379 -n {ctl} del >/dev/null')
    a = Api(); a.login(); c = a.call
    import time as _t
    PW = f'Tabs#T{int(_t.time()) % 10**7}x'           # a new one every run: a reset to an earlier password is refused (password history)
    us = c('GET', '/api/admin/users'); us = us.get('users', us) if isinstance(us, dict) else us
    u = next((x for x in us if x['username'] == 'tabtest1'), None)
    if not u:
        c('POST', '/api/admin/users', {'username': 'tabtest1', 'password': PW, 'role': 'user'})
        us = c('GET', '/api/admin/users'); us = us.get('users', us) if isinstance(us, dict) else us
        u = next(x for x in us if x['username'] == 'tabtest1')
    else:
        rr = c('POST', f"/api/admin/users/{u['id']}/reset-password", {'new_password': PW})
        check('test user password reset', not rr.get('_error'), rr)
    # sign the user in once (first sign-in asks for a new password)
    u2 = Api(); r = u2.call('POST', '/api/auth/login', {'username': 'tabtest1', 'password': PW}); u2.tok = r.get('access_token')
    if r.get('must_change_password'):
        u2.call('POST', '/api/auth/change-password', {'current_password': PW, 'new_password': PW + 'z'}); PW += 'z'
        r = u2.call('POST', '/api/auth/login', {'username': 'tabtest1', 'password': PW}); u2.tok = r.get('access_token')
    check('test user signed in', bool(u2.tok), r)

    d = c('GET', '/api/admin/tab-access')
    H = d.get('tabs', [])                                 # the tabs that can be hidden (the product's own, Team Workspace, Logs)
    check('the admin sees the tabs and the people', 'logs' in H and any(x['id'] == u['id'] for x in d.get('users', [])), d)
    r = c('PUT', f"/api/admin/tab-access/{u['id']}", {'hidden': ['logs', 'nonsense']})
    check('hide Logs (unknown ids dropped)', r.get('hidden') == ['logs'], r)
    check("the user's /me lists it", u2.call('GET', '/api/auth/me').get('hidden_tabs') == ['logs'])
    lg = u2.call('GET', '/api/logs?limit=5')
    check('the server refuses the Logs API for that person (403 tab_off)', isinstance(lg, dict) and lg.get('_error') == 403, lg)
    check('a shared part still answers (own profile)', not (u2.call('GET', '/api/workspace/profile') or {}).get('_error'))
    check('a user cannot change tab access', u2.call('GET', '/api/admin/tab-access').get('_error') == 403)
    check('hiding every tab is refused', c('PUT', f"/api/admin/tab-access/{u['id']}", {'hidden': H}).get('_error') == 400)
    me = next(x for x in d['users'] if x['username'] == os.environ.get('KIT_USER', 'admin'))
    check('an administrator cannot be restricted', c('PUT', f"/api/admin/tab-access/{me['id']}", {'hidden': ['logs']}).get('_error') == 400)
    check("the admin's own /me hides nothing", c('GET', '/api/auth/me').get('hidden_tabs') == [])
    other = next(t for t in H if t != 'logs')            # a tab that stays visible

    NAV = '[role=tablist][aria-label="Main sections"] [role=tab]'
    with Session() as s:
        pg = s.page; pg.goto(URL); pg.wait_for_timeout(1500)
        pg.fill('input[autocomplete="username"], input[name="username"], #username', 'tabtest1')
        pg.fill('input[type="password"]', PW); pg.keyboard.press('Enter'); pg.wait_for_timeout(3500)
        ids = pg.eval_on_selector_all(NAV, 'els => els.map(e => e.id)')
        check('the app shows the other tabs only', 'tab-logs' not in ids and 'tab-home' in ids and f'tab-{other}' in ids, ids)
        c('PUT', f"/api/admin/tab-access/{u['id']}", {'hidden': []}); pg.wait_for_timeout(3000)
        ids = pg.eval_on_selector_all(NAV, 'els => els.map(e => e.id)')
        check('shown again at once when the admin allows it', 'tab-logs' in ids, ids)
        pg.click('#tab-logs'); pg.mouse.move(900, 500); pg.wait_for_timeout(1200)
        # the admin hides the tab this person is on, while they are signed in
        c('PUT', f"/api/admin/tab-access/{u['id']}", {'hidden': ['logs']})
        pg.wait_for_timeout(3000)
        ids2 = pg.eval_on_selector_all(NAV, 'els => els.map(e => e.id)')
        sel = pg.eval_on_selector(f'{NAV}[aria-selected=true]', 'e => e.id')
        check('a change applies at once: the tab is gone and the screen moved to another tab', 'tab-logs' not in ids2 and sel != 'tab-logs', (ids2, sel))
        s.shot('tab_access_user')
        errs = [e for e in s.errors if 'tabs' in e.lower()]
        check('no errors in the browser', not errs, errs)
        pg.reload(); pg.wait_for_timeout(3500)
        ids3 = pg.eval_on_selector_all(NAV, 'els => els.map(e => e.id)')
        check('after a reload the same tabs', 'tab-logs' not in ids3, ids3)

    r = c('PUT', f"/api/admin/tab-access/{u['id']}", {'hidden': []})
    check('back to every tab', r.get('hidden') == [])
    lg = u2.call('GET', '/api/logs?limit=5')
    check('the Logs API answers again once the tab is on', not (isinstance(lg, dict) and lg.get('_error')), lg)

    # the administrator's side: the Tabs button in the person's row of User Management, its dialog, Save
    with Session() as s:
        pg = s.login(); pg.click('#tab-admin'); pg.wait_for_timeout(2500)
        pg.fill('input[placeholder*="Search users"]', 'tabtest1'); pg.wait_for_timeout(800)
        row = pg.locator('tr', has_text='tabtest1').first
        btn = row.get_by_role('button', name='Tabs', exact=True)
        check('the person\'s row has a Tabs button saying "All tabs"', btn.count() == 1 and 'All tabs' in btn.inner_text(), btn.count())
        admin_row = pg.locator('tr', has_text=os.environ.get('KIT_USER', 'admin')).first
        pg.fill('input[placeholder*="Search users"]', os.environ.get('KIT_USER', 'admin')); pg.wait_for_timeout(800)
        check('an administrator\'s row says "all tabs" and has no button', 'all tabs' in admin_row.inner_text().lower() and admin_row.get_by_role('button', name='Tabs', exact=True).count() == 0)
        pg.fill('input[placeholder*="Search users"]', 'tabtest1'); pg.wait_for_timeout(800)
        btn.click(); pg.wait_for_timeout(800)
        dlg = pg.locator('[data-tab-permissions]')
        sw = dlg.locator('[role=switch][data-tab="logs"]')
        check('the dialog lists the tabs as switches, all on', dlg.count() == 1 and sw.get_attribute('aria-checked') == 'true' and dlg.locator('[role=switch]').count() == len(H))
        sw.click(); pg.wait_for_timeout(300)
        check('a click turns Logs off', sw.get_attribute('aria-checked') == 'false')
        s.shot('tab_permissions_dialog')
        dlg.get_by_role('button', name='Save', exact=True).click(); pg.wait_for_timeout(1500)
        saved = next((x['hidden'] for x in c('GET', '/api/admin/tab-access')['users'] if x['id'] == u['id']), None)
        check('Save stores it on the server', saved == ['logs'], saved)
        check('the dialog closed and the button says "1 off"', pg.locator('[data-tab-permissions]').count() == 0 and '1 off' in btn.inner_text(), btn.inner_text())
        btn.click(); pg.wait_for_timeout(800)
        dlg.get_by_role('button', name='Turn every tab on').click(); dlg.get_by_role('button', name='Save', exact=True).click(); pg.wait_for_timeout(1500)
        saved = next((x['hidden'] for x in c('GET', '/api/admin/tab-access')['users'] if x['id'] == u['id']), None)
        check('"Turn every tab on" and Save: every tab again', saved == [], saved)
        btn.click(); pg.wait_for_timeout(600)
        for t in H:
            dlg.locator(f'[role=switch][data-tab="{t}"]').click(); pg.wait_for_timeout(150)
        on = dlg.locator('[role=switch][aria-checked=true]').count()
        check('the last tab cannot be switched off', on == 1, on)
        dlg.get_by_role('button', name='Cancel').click(); pg.wait_for_timeout(500)
        saved = next((x['hidden'] for x in c('GET', '/api/admin/tab-access')['users'] if x['id'] == u['id']), None)
        check('Cancel changes nothing', saved == [], saved)
        errs = [e for e in s.errors if 'favicon' not in e]
        check('no errors in the browser', not errs, errs[:3])
    print(f'\n{ok_n} passed, {fail_n} failed')
    sys.exit(1 if fail_n else 0)


if __name__ == '__main__':
    main()
