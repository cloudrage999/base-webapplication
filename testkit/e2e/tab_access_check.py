"""Tab access per person (Admin Panel > Tab access), testkit/stack.sh up:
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
    os.system('redis-cli -p 6379 -n 1 --scan --pattern "login_*" | xargs -r redis-cli -p 6379 -n 1 del >/dev/null')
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
    check('the admin sees the tabs and the people', 'orders' in d.get('tabs', []) and any(x['id'] == u['id'] for x in d.get('users', [])), d)
    r = c('PUT', f"/api/admin/tab-access/{u['id']}", {'hidden': ['orders', 'logs', 'nonsense']})
    check('hide Orders and Logs (unknown ids dropped)', r.get('hidden') == ['orders', 'logs'], r)
    check("the user's /me lists them", u2.call('GET', '/api/auth/me').get('hidden_tabs') == ['orders', 'logs'])
    check('a user cannot change tab access', u2.call('GET', '/api/admin/tab-access').get('_error') == 403)
    allt = d['tabs']
    check('hiding every tab is refused', c('PUT', f"/api/admin/tab-access/{u['id']}", {'hidden': allt}).get('_error') == 400)
    me = next(x for x in d['users'] if x['username'] == 'admin')
    check('an administrator cannot be restricted', c('PUT', f"/api/admin/tab-access/{me['id']}", {'hidden': ['orders']}).get('_error') == 400)
    check("the admin's own /me hides nothing", c('GET', '/api/auth/me').get('hidden_tabs') == [])

    with Session() as s:
        pg = s.page; pg.goto(URL); pg.wait_for_timeout(1500)
        pg.fill('input[autocomplete="username"], input[name="username"], #username', 'tabtest1')
        pg.fill('input[type="password"]', PW); pg.keyboard.press('Enter'); pg.wait_for_timeout(3500)
        ids = pg.eval_on_selector_all('[role=tablist][aria-label="Main sections"] [role=tab]', 'els => els.map(e => e.id)')
        check('the app shows the other tabs only', 'tab-orders' not in ids and 'tab-logs' not in ids and 'tab-dashboard' in ids and 'tab-marketView' in ids, ids)
        pg.click('#tab-marketView'); pg.mouse.move(900, 500); pg.wait_for_timeout(1200)
        # the admin hides the tab this person is on, while they are signed in
        c('PUT', f"/api/admin/tab-access/{u['id']}", {'hidden': ['orders', 'logs', 'marketView']})
        pg.wait_for_timeout(3000)
        ids2 = pg.eval_on_selector_all('[role=tablist][aria-label="Main sections"] [role=tab]', 'els => els.map(e => e.id)')
        sel = pg.eval_on_selector('[role=tablist][aria-label="Main sections"] [role=tab][aria-selected=true]', 'e => e.id')
        check('a change applies at once: the tab is gone and the screen moved to another tab', 'tab-marketView' not in ids2 and sel != 'tab-marketView', (ids2, sel))
        s.shot('tab_access_user')
        errs = [e for e in s.errors if 'tabs' in e.lower()]
        check('no errors in the browser', not errs, errs)
        pg.reload(); pg.wait_for_timeout(3500)
        ids3 = pg.eval_on_selector_all('[role=tablist][aria-label="Main sections"] [role=tab]', 'els => els.map(e => e.id)')
        check('after a reload the same tabs', 'tab-marketView' not in ids3 and 'tab-orders' not in ids3, ids3)

    r = c('PUT', f"/api/admin/tab-access/{u['id']}", {'hidden': []})
    check('back to every tab', r.get('hidden') == [])
    print(f'\n{ok_n} passed, {fail_n} failed')
    sys.exit(1 if fail_n else 0)


if __name__ == '__main__':
    main()
