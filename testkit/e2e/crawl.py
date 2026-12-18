"""Every tab and sub-tab in the real browser (testkit/stack.sh up first). The tabs are read from the page itself (the
#tab-<id> buttons of the navigation), so a product's own tabs are crawled without listing them here.

For each screen: console errors, uncaught page errors, failed requests (any 5xx; 4xx unless listed below) and a page wider
than the window (layout broken). One screenshot per screen in /tmp/e2e/shots.
    python3 testkit/e2e/crawl.py [--tab <id>]      exit 1 when something is wrong
"""
import json, os, re, sys, time
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
from ui import Session  # noqa: E402

NAV_JS = r"""() => [...document.querySelectorAll('[id^="tab-"]')].filter(b => b.offsetParent && !b.closest('main'))
  .map(b => b.id.slice(4))"""
# answers that are part of normal operation, not faults (path regex -> status)
EXPECTED_4XX = [
    (r'/api/auth/me$', {401}),                                   # the login page asks once before signing in
    (r'/api/remote/servers/\d+/files', {403}),
]
OUT = '/tmp/e2e'
SHOTS = os.path.join(OUT, 'shots')

LAYOUT_JS = r"""() => ({ sw: document.documentElement.scrollWidth, cw: document.documentElement.clientWidth })"""
SUBTABS_JS = r"""() => [...document.querySelectorAll('main [role=tablist] [role=tab]')]
  .filter(b => b.offsetParent && !b.disabled && b.id).map(b => ({ id: b.id, label: (b.textContent || '').trim().slice(0, 40), sel: b.getAttribute('aria-selected') === 'true' }))"""


def main():
    only = sys.argv[sys.argv.index('--tab') + 1] if '--tab' in sys.argv else None
    os.makedirs(SHOTS, exist_ok=True)
    report, problems = [], 0
    ctl = int(os.environ.get('REDIS_DB', '0')) + 1                    # failed-login locks live in the control Redis
    os.system(f'redis-cli -p 6379 -n {ctl} --scan --pattern "login_*" | xargs -r redis-cli -p 6379 -n {ctl} del >/dev/null')
    with Session() as s:
        pg = s.login()
        seen_resp = []
        pg.on('response', lambda r: seen_resp.append((r.status, r.url)) if r.status >= 400 else None)
        lang = 'en'
        if True:
            tabs = pg.evaluate(NAV_JS)
            print(f'  tabs: {", ".join(tabs)}')
            for tab in tabs:
                if only and tab != only:
                    continue
                if not pg.locator(f'#tab-{tab}').count():
                    report.append({'screen': tab, 'problems': ['tab button missing']}); problems += 1
                    continue
                visited = set()

                def record(name):
                    nonlocal problems
                    pg.mouse.move(5, 300)                                       # no hover card over the screen
                    pg.wait_for_timeout(1300)
                    errs = [e for e in s.errors]; s.errors.clear()
                    resp = list(seen_resp); seen_resp.clear()
                    bad_resp = []
                    for st, url in resp:
                        path = re.sub(r'^https?://[^/]+', '', url).split('?')[0]
                        if st >= 500 or not any(re.search(rx, path) and st in codes for rx, codes in EXPECTED_4XX):
                            bad_resp.append(f'{st} {path}')
                    lay = pg.evaluate(LAYOUT_JS)
                    out = []
                    if errs: out += [f'console: {e}' for e in errs[:5]]
                    if bad_resp: out += [f'http: {r}' for r in sorted(set(bad_resp))[:8]]
                    if lay['sw'] > lay['cw'] + 4: out.append(f"page wider than the window ({lay['sw']} > {lay['cw']})")
                    fn = name.replace('/', '_')[:90]
                    pg.screenshot(path=os.path.join(SHOTS, fn + '.png'))
                    report.append({'screen': name, 'problems': out})
                    print(f"  {'FAIL' if out else ' ok '} {name}" + (f'  {out}' if out else ''))
                    problems += len(out)

                s.errors.clear(); seen_resp.clear()
                pg.click(f'#tab-{tab}')
                record(tab)

                def explore(path, before, depth=0):
                    """depth first: the sub-tabs on screen, and inside each one the sub-tabs that newly appear (Monitoring >
                    Infrastructure > Access). Siblings are left to the level that found them."""
                    nonlocal problems
                    if depth > 3:
                        return
                    now = [t for t in pg.evaluate(SUBTABS_JS) if not t['id'].startswith('tab-')]
                    here = {t['id'] for t in now}
                    for t in now:
                        if t['id'] in visited or t['id'] in before:
                            continue
                        visited.add(t['id'])
                        try:
                            pg.click(f'#{t["id"]}', timeout=3000)
                        except Exception as e:
                            report.append({'screen': f'{tab}/{t["id"]}', 'problems': [f'cannot click: {e.__class__.__name__}']}); problems += 1
                            continue
                        record(f'{tab}/{t["id"]}')
                        explore(f'{path}/{t["id"]}', before | here, depth + 1)
                explore(tab, set())
    json.dump(report, open(os.path.join(OUT, 'crawl.json'), 'w'), ensure_ascii=False, indent=1)
    screens = len(report)
    print(f'\n{screens} screens, {problems} problem(s). Report: {OUT}/crawl.json')
    sys.exit(1 if problems else 0)


if __name__ == '__main__':
    main()
