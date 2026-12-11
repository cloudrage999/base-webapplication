"""Multi-factor sign-in in the real browser, end to end, on the test stack (testkit/stack.sh up):
profile set-up with the QR code, sign-in with a code, a wrong code, a recovery code, the admin policy forcing enrolment of a new
account, the admin badge / reset, and the Persian screen. Repeatable: it creates its own accounts (mfaui*) and puts the policy back.
Run:  python3 testkit/mfa_ui_check.py      (screenshots in /tmp/shots/mfa_*.png)"""
import json, os, sys, time, urllib.request, random, string
sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'backend', 'app'))
import mfa                      # noqa: E402  (the backend's own TOTP code, stdlib only)
from ui import Session, URL     # noqa: E402

API = os.environ.get('API_URL', 'http://127.0.0.1:8000')
ADMIN, ADMIN_PW = 'admin', 'Test#Admin2026x'
ok = fail = 0


def check(name, cond, extra=''):
    global ok, fail
    if cond:
        ok += 1; print('  ok  ', name)
    else:
        fail += 1; print('  FAIL', name, extra)


def api(method, path, body=None, token=None):
    req = urllib.request.Request(API + path, method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={'Content-Type': 'application/json', **({'Authorization': 'Bearer ' + token} if token else {})})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, json.loads(r.read() or b'null')
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b'null')


def clear_locks():
    os.system('redis-cli -p 6379 -n 1 --scan --pattern "login_*" | xargs -r redis-cli -p 6379 -n 1 del >/dev/null')


def code(secret, delta=0):
    return mfa.code_at(secret, int(time.time()) // 30 + delta)


def wait_new_step():
    """the server refuses a code twice (replay guard): wait for the next 30-second step when the next code is needed"""
    time.sleep(30 - time.time() % 30 + 0.5)


def ui_login(s, user, pw):
    pg = s.page
    pg.goto(URL); pg.wait_for_timeout(1200)
    if pg.locator('text=Not you? Use another account').count():
        pg.click('text=Not you? Use another account')
    pg.fill('#username', user); pg.fill('input[type="password"]', pw)
    pg.keyboard.press('Enter'); pg.wait_for_timeout(1800)
    return pg


def ui_logout(s):
    s.page.click('button[aria-label="Log out"]'); s.page.wait_for_timeout(1500)


def main():
    clear_locks()
    st, a = api('POST', '/api/auth/login', {'username': ADMIN, 'password': ADMIN_PW})
    assert st == 200 and a.get('access_token'), (st, a)
    T = a['access_token']
    api('PUT', '/api/admin/mfa-policy', {'policy': 'off'}, T)
    tag = ''.join(random.choice(string.ascii_lowercase) for _ in range(4))
    u1, u2 = f'mfaui{tag}', f'mfauitwo{tag}'
    pw0, pw1 = 'Tulip&Granite47', 'Granite&Tulip58x'
    for u in (u1, u2):
        st, _ = api('POST', '/api/admin/users', {'username': u, 'password': pw0, 'role': 'user'}, T)
        check(f'create {u}', st == 201, st)
    try:
        with Session() as s:
            pg = s.page
            print('-- profile set-up')
            ui_login(s, u1, pw0)
            pg.fill('#fpcCurrentPassword', pw0); pg.fill('#fpcNewPassword', pw1); pg.fill('#fpcConfirmPassword', pw1)
            pg.click('text=Set New Password'); pg.wait_for_timeout(2500)
            pg.click('button[data-tour="profile"]'); pg.wait_for_timeout(2000)
            card = pg.locator('[data-testid="mfa-card"]')
            check('profile shows the sign-in security card', card.count() == 1)
            check('it says off', card.locator('text=Multi-factor sign-in is off').count() == 1)
            card.locator('button:has-text("Set up")').click(); pg.wait_for_timeout(1500)
            check('QR code drawn', pg.locator('[data-testid="mfa-qr"] svg').count() == 1)
            secret = pg.locator('[data-testid="mfa-secret"]').inner_text().replace(' ', '')
            check('key shown', len(secret) == 32, secret)
            card.scroll_into_view_if_needed(); s.shot('mfa_1_setup')
            pg.fill('#mfaSetupCode', '000000'); pg.click('button:has-text("Turn on")'); pg.wait_for_timeout(1200)
            check('wrong code refused with a message', pg.locator('text=That code does not match').count() >= 1)
            pg.fill('#mfaSetupCode', code(secret)); pg.click('button:has-text("Turn on")'); pg.wait_for_timeout(1500)
            rec = pg.locator('[data-testid="mfa-recovery-codes"] li').all_inner_texts()
            check('10 recovery codes shown', len(rec) == 10, rec)
            s.shot('mfa_2_recovery')
            pg.click('text=I saved my codes, continue'); pg.wait_for_timeout(1200)
            check('card now says on', card.locator('text=Multi-factor sign-in is on').count() == 1)
            check('10 left', '10 recovery codes left' in card.inner_text())

            print('-- sign in with the second step')
            ui_logout(s)
            ui_login(s, u1, pw1)
            check('code step appears instead of the app', pg.locator('[data-testid="mfa-step"]').count() == 1)
            s.shot('mfa_3_step')
            pg.fill('#mfaCode', '123456'); pg.keyboard.press('Enter'); pg.wait_for_timeout(1200)
            check('wrong code: message, still on the step', pg.locator('text=Wrong code').count() >= 1 and pg.locator('[data-testid="mfa-step"]').count() == 1)
            wait_new_step()
            pg.fill('#mfaCode', code(secret)); pg.keyboard.press('Enter'); pg.wait_for_timeout(2500)
            check('signed in after the code', pg.locator('button[aria-label="Log out"]').count() == 1)

            print('-- recovery code')
            ui_logout(s); clear_locks()
            ui_login(s, u1, pw1)
            pg.fill('#mfaCode', rec[0].upper()); pg.keyboard.press('Enter'); pg.wait_for_timeout(2500)
            check('recovery code signs in', pg.locator('button[aria-label="Log out"]').count() == 1)
            pg.click('button[data-tour="profile"]'); pg.wait_for_timeout(1500)
            check('9 left', '9 recovery codes left' in pg.locator('[data-testid="mfa-card"]').inner_text())
            ui_logout(s); clear_locks()
            ui_login(s, u1, pw1)
            pg.fill('#mfaCode', rec[0]); pg.keyboard.press('Enter'); pg.wait_for_timeout(1500)
            check('a used recovery code is refused', pg.locator('button[aria-label="Log out"]').count() == 0)

            print('-- Persian screen')
            pg.locator('button:has-text("Back to the password")').click() if pg.locator('button:has-text("Back to the password")').count() else None
            clear_locks()
            lang = pg.locator('button:has-text("فا"), button:has-text("FA")').first
            if lang.count():
                lang.click(); pg.wait_for_timeout(800)
                pg.fill('#username', u1); pg.fill('input[type="password"]', pw1); pg.keyboard.press('Enter'); pg.wait_for_timeout(1800)
                txt = pg.locator('[data-testid="mfa-step"]').inner_text() if pg.locator('[data-testid="mfa-step"]').count() else ''
                check('code step translated', 'بررسی و ورود' in txt and 'کد ۶ رقمی' in txt, txt[:200])
                s.shot('mfa_4_step_fa')
                lang = pg.locator('button:has-text("EN"), button:has-text("En")').first
                if lang.count():
                    lang.click(); pg.wait_for_timeout(500)
            else:
                check('language switch found', False)

        print('-- policy forces enrolment of a new account')
        clear_locks()
        st, pol = api('PUT', '/api/admin/mfa-policy', {'policy': 'all'}, T)
        check('policy all', st == 200 and pol['policy'] == 'all', pol)
        with Session() as s:
            pg = s.page
            ui_login(s, u2, pw0)
            pg.fill('#fpcCurrentPassword', pw0); pg.fill('#fpcNewPassword', pw1); pg.fill('#fpcConfirmPassword', pw1)
            pg.click('text=Set New Password'); pg.wait_for_timeout(2000)
            check('enrolment dialog after the password change', pg.locator('text=Set up multi-factor sign-in').count() == 1)
            check('the app is not open yet', pg.locator('button[aria-label="Log out"]').count() == 0)
            pg.wait_for_selector('[data-testid="mfa-secret"]', timeout=5000)
            s.shot('mfa_5_enrol')
            sec2 = pg.locator('[data-testid="mfa-secret"]').inner_text().replace(' ', '')
            pg.fill('#mfaSetupCode', code(sec2)); pg.click('button:has-text("Turn on")'); pg.wait_for_timeout(1500)
            pg.click('text=I saved my codes, continue'); pg.wait_for_timeout(2500)
            check('app opens after enrolment', pg.locator('button[aria-label="Log out"]').count() == 1)
            check('no console errors', not s.errors, s.errors[:3])
    finally:
        api('PUT', '/api/admin/mfa-policy', {'policy': 'off'}, T)

    print('-- admin view and reset')
    with Session() as s:
        pg = s.login()
        pg.evaluate("window.dispatchEvent(new CustomEvent('app:navigate', { detail: 'admin' }))"); pg.wait_for_timeout(2000)
        check('policy bar shown', pg.locator('[data-testid="mfa-policy"]').count() == 1)
        pg.fill('input[placeholder="🔍 Search users..."]', u1); pg.wait_for_timeout(800)
        row = pg.locator('tr', has_text=u1).first          # the user table (Tab access below has a row per person too)
        check('2FA badge on the user', row.locator('text=2FA').count() == 1)
        s.shot('mfa_6_admin')
        row.click(button='right'); pg.wait_for_timeout(400)
        pg.click('text=Reset multi-factor sign-in…'); pg.wait_for_timeout(500)
        pg.locator('[role="alertdialog"] button:has-text("Reset"), [role="dialog"] button:has-text("Reset")').last.click(); pg.wait_for_timeout(1500)
        check('badge gone after reset', pg.locator('tr', has_text=u1).first.locator('text=2FA').count() == 0)
    clear_locks()
    st, r = api('POST', '/api/auth/login', {'username': u1, 'password': pw1})
    check('after the reset the password alone signs in', st == 200 and 'access_token' in r, r)
    for u in (u1, u2):
        users = api('GET', '/api/admin/users', token=T)[1]
        uid = next((x['id'] for x in users if x['username'] == u), None)
        if uid:
            api('DELETE', f'/api/admin/users/{uid}', token=T)
    print(f'\n{ok} passed, {fail} failed')
    sys.exit(1 if fail else 0)


if __name__ == '__main__':
    main()
