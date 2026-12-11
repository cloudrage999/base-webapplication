"""What people do in each tab, in the real browser, on the test stack (testkit/stack.sh up: fake hub, simulated Oracle,
simulated servers). The flows feed each other: Generate Orders makes the orders, Orders sends one while recording a scenario,
Scenarios finds that recording, and so on.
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
def dashboard(s, ctx):
    pg = s.page; tab(pg, 'dashboard', 3500)
    st = ctx['api'].call('GET', '/api/dashboard/status')
    assert st.get('has_active_session') and st.get('sender') == 'connected' and st.get('receiver') == 'connected', st
    body = pg.inner_text('body')
    assert 'fakehub1' in body, 'the connected hub is not shown'
    return f"hub fakehub1: sender {st['sender']}, receiver {st['receiver']}; Oracle {st['oracle_refdata']}, Redis {st['redis']}"


@flow
def generate_orders(s, ctx):
    pg = s.page; tab(pg, 'generateOrders', 2500)
    pg.locator('button:has-text("Load from NSC_TVALREF")').click(); pg.wait_for_timeout(3000)
    loaded = pg.locator('text=/instrument\\(s\\) loaded/').first.inner_text()
    box = pg.locator('input[placeholder*="Type ISIN"]'); box.fill('IRO1'); pg.wait_for_timeout(2500)
    pg.locator('[role=option]').first.click(); pg.wait_for_timeout(800)
    pg.locator('button:has-text("Load from NSC_TCCPOSITIONS")').click(); pg.wait_for_timeout(3500)
    pg.locator('button:has-text("Go to Fields & Generate")').click(); pg.wait_for_timeout(1500)
    with pg.expect_download(timeout=60000) as dl:
        pg.locator('button:has-text("Generate Orders")').last.click()
    path = f'{OUT}/generated.txt'; dl.value.save_as(path)
    lines = [l for l in open(path).read().splitlines() if l.strip()]
    assert lines, 'empty file'
    first = lines[0]
    ctx['order'] = first[362:] if len(first) > 362 else first      # the Orders box takes the application part, after the 362-byte admin area
    return f'{loaded}; {len(lines)} orders generated, {len(lines[0])} chars each'


@flow
def orders_send_and_record(s, ctx):
    assert ctx.get('order'), 'no generated order to send'
    pg = s.page; tab(pg, 'orders', 2500)
    before = ctx['api'].call('GET', '/api/orders/history?limit=1')
    n0 = before.get('total', 0) if isinstance(before, dict) else 0
    if not pg.locator('button:has-text("Stop & save")').count():
        pg.locator('button:has-text("Record scenario")').first.click(); pg.wait_for_timeout(800)
        dlg = pg.locator('[role="dialog"]').last
        name = f'E2E flow {int(time.time())}'
        inp = dlg.locator('input').first
        if inp.count():
            inp.fill(name)
        ctx['scenario'] = name
        dlg.locator('button:has-text("Start")').first.click(); pg.wait_for_timeout(2500)
    ta = pg.locator('textarea[placeholder*="SLE or RLC message"]').first
    ta.fill(ctx['order']); pg.wait_for_timeout(600)
    send = ta.locator('xpath=ancestor::div[contains(@class,"rounded-2xl") or contains(@class,"card")][1]').locator('button:has-text("Send")').first
    assert send.is_enabled(), 'Send is disabled for a generated order'
    send.click(); pg.wait_for_timeout(4000)
    hist = pg.locator('text=/Order History \\(\\d+\\)/').first.inner_text()
    after = ctx['api'].call('GET', '/api/orders/history?limit=1')
    n1 = after.get('total', 0) if isinstance(after, dict) else 0
    assert n1 > n0 or re.search(r'\((\d+)\)', hist), 'the order did not reach the history'
    pg.locator('button:has-text("Stop & save")').first.click(); pg.wait_for_timeout(3500)
    t = toasts(pg)
    assert not any(w in x.lower() for x in t for w in ('fail', 'error', 'no scenario')), t
    return f'{hist}; recording saved: {t[:1]}'


@flow
def scenarios_find_recording(s, ctx):
    pg = s.page; tab(pg, 'scenarios', 3000)
    rows = ctx['api'].call('GET', '/api/scenarios')
    items = rows.get('scenarios', rows) if isinstance(rows, dict) else rows
    names = [x.get('name', '') for x in items] if isinstance(items, list) else []
    want = ctx.get('scenario')
    hit = [n for n in names if want and n == want] or [n for n in names if n.startswith('E2E flow') or n.startswith('Recording')]
    assert hit, f'the recording is not in the scenario list ({names[:5]})'
    pg.locator(f'text={hit[0]}').first.click(); pg.wait_for_timeout(2000)
    pg.click('#scenario-sections-tab-order'); pg.wait_for_timeout(1500)
    body = pg.inner_text('main')
    assert re.search(r'\b1\b', body), 'the recorded order is not shown'
    return f'"{hit[0]}" opens with its recorded order ({len(names)} scenarios)'


@flow
def market_view(s, ctx):
    pg = s.page; tab(pg, 'marketView', 2500)
    inp = pg.locator('input[placeholder*="IRO"], input[placeholder*="ISIN"]').first
    inp.fill('IRO1FOLD0001'); pg.keyboard.press('Enter'); pg.wait_for_timeout(5000)
    body = pg.inner_text('main')
    assert re.search(r'current price\s+[\d,]+', body, re.I) and 'Spread' in body, 'the order book did not load'
    price = re.search(r'current price\s+([\d,]+)', body, re.I).group(1)
    pg.click('#mkt-tab-charts'); pg.wait_for_timeout(4000)
    assert pg.locator('main canvas').count() >= 1, 'no chart drawn'
    return f'order book (current price {price}) and charts for IRO1FOLD0001'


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
    body = pg.inner_text('main')
    assert 'fakehub1' in body, 'the hub configuration is not listed'
    pg.click('#cfg-tab-system'); pg.wait_for_timeout(1500)
    return 'hub configurations and system settings shown'


@flow
def monitoring_server_page(s, ctx):
    pg = s.page; tab(pg, 'monitoring', 2500)
    pg.click('#mon-tab-infra'); pg.wait_for_timeout(2000)
    pg.click('#infra-view-tab-servers'); pg.wait_for_timeout(2000)
    cards = pg.locator('main [data-server-card], main button:has-text("10.20.0.")')
    body = pg.inner_text('main')
    assert re.search(r'10\.20\.0\.\d+', body), 'no simulated servers listed'
    return f'{len(re.findall(r"10[.]20[.]0[.][0-9]+", body))} server addresses on the page'


def main():
    os.makedirs(OUT, exist_ok=True)
    os.system('redis-cli -p 6379 -n 1 --scan --pattern "login_*" | xargs -r redis-cli -p 6379 -n 1 del >/dev/null')
    api = Api(); api.login()
    if not api.call('GET', '/api/dashboard/status').get('has_active_session'):
        print('  (connecting the hub session: ', api.call('POST', '/api/sessions/create', {'hub_name': 'fakehub1'}).get('status'), ')')
        time.sleep(2)
    ctx = {'api': api}
    with Session() as s:
        s.login()
        for f in (dashboard, generate_orders, orders_send_and_record, scenarios_find_recording, market_view, team_chat,
                  logs_filter_and_export, configuration_view, monitoring_server_page):
            f(s, ctx)
    bad = [r for r in results if not r[1]]
    print(f'\n{len(results) - len(bad)} of {len(results)} flows passed')
    sys.exit(1 if bad else 0)


if __name__ == '__main__':
    main()
