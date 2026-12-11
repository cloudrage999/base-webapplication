"""Every tab and sub-tab in the real browser, in English and Persian (testkit/stack.sh up first).

For each screen: console errors, uncaught page errors, failed requests (any 5xx; 4xx unless listed below), a page wider than the
window (layout broken), and - in Persian - English text left on the screen. One screenshot per screen in /tmp/e2e/shots.
    python3 testkit/e2e/crawl.py [--lang en|fa|both] [--tab <id>]      exit 1 when something is wrong
"""
import json, os, re, sys, time
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
from ui import Session  # noqa: E402

TABS = ['dashboard', 'orders', 'marketView', 'generateOrders', 'scenarios', 'dbcompare', 'team', 'monitoring',
        'configuration', 'admin', 'logs']
# answers that are part of normal operation, not faults (path regex -> status)
EXPECTED_4XX = [
    (r'/api/auth/me$', {401}),                                   # the login page asks once before signing in
    (r'/api/oracle/', {400, 409, 424}),                          # a screen asks before a database is configured
    (r'/api/market/', {400, 409, 424}),
    (r'/api/sessions/active', {404}),
    (r'/api/remote/servers/\d+/files', {403}),
]
OUT = '/tmp/e2e'
SHOTS = os.path.join(OUT, 'shots')

UNTRANSLATED_JS = r"""() => {
  const bad = new Set(); const w = document.createTreeWalker(document.querySelector('main') || document.body, NodeFilter.SHOW_TEXT);
  let n; while ((n = w.nextNode())) {
    const p = n.parentElement; if (!p || p.closest('script,style,code,pre,svg,canvas,textarea,input,.xterm,[data-no-i18n],[dir=ltr]:not(html),.font-mono,.num,table td')) continue;
    if (!p.offsetParent && getComputedStyle(p).position !== 'fixed') continue;             // not visible
    const t = n.textContent.replace(/\s+/g, ' ').trim();
    if (/[A-Za-z]{4,}/.test(t) && !/[؀-ۿ]/.test(t) && t.split(' ').length >= 2) bad.add(t.slice(0, 120));
  }
  return [...bad] }"""
LAYOUT_JS = r"""() => ({ sw: document.documentElement.scrollWidth, cw: document.documentElement.clientWidth })"""
SUBTABS_JS = r"""() => [...document.querySelectorAll('main [role=tablist] [role=tab]')]
  .filter(b => b.offsetParent && !b.disabled && b.id).map(b => ({ id: b.id, label: (b.textContent || '').trim().slice(0, 40), sel: b.getAttribute('aria-selected') === 'true' }))"""


def main():
    langs = ['en', 'fa']
    if '--lang' in sys.argv:
        v = sys.argv[sys.argv.index('--lang') + 1]
        langs = ['en', 'fa'] if v == 'both' else [v]
    only = sys.argv[sys.argv.index('--tab') + 1] if '--tab' in sys.argv else None
    os.makedirs(SHOTS, exist_ok=True)
    report, problems = [], 0
    os.system('redis-cli -p 6379 -n 1 --scan --pattern "login_*" | xargs -r redis-cli -p 6379 -n 1 del >/dev/null')
    with Session() as s:
        pg = s.login()
        seen_resp = []
        pg.on('response', lambda r: seen_resp.append((r.status, r.url)) if r.status >= 400 else None)
        for lang in langs:
            pg.evaluate(f"localStorage.setItem('marketSimLang_v1', '{lang}')"); pg.reload(); pg.wait_for_timeout(2500)
            for tab in TABS:
                if only and tab != only:
                    continue
                if not pg.locator(f'#tab-{tab}').count():
                    report.append({'lang': lang, 'screen': tab, 'problems': ['tab button missing']}); problems += 1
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
                    untr = pg.evaluate(UNTRANSLATED_JS) if lang == 'fa' else []
                    fn = f"{lang}-{name}".replace('/', '_')[:90]
                    pg.screenshot(path=os.path.join(SHOTS, fn + '.png'))
                    report.append({'lang': lang, 'screen': name, 'problems': out, 'untranslated': untr[:30]})
                    flag = 'FAIL' if out else ('warn' if untr else ' ok ')
                    print(f'  {flag} {lang} {name}' + (f'  {out}' if out else '') + (f'  [{len(untr)} English texts]' if untr else ''))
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
                            report.append({'lang': lang, 'screen': f'{tab}/{t["id"]}', 'problems': [f'cannot click: {e.__class__.__name__}']}); problems += 1
                            continue
                        record(f'{tab}/{t["id"]}')
                        explore(f'{path}/{t["id"]}', before | here, depth + 1)
                explore(tab, set())
        pg.evaluate("localStorage.setItem('marketSimLang_v1', 'en')")
    json.dump(report, open(os.path.join(OUT, 'crawl.json'), 'w'), ensure_ascii=False, indent=1)
    screens = len(report)
    untr = sum(1 for r in report if r.get('untranslated'))
    print(f'\n{screens} screens, {problems} problem(s), {untr} Persian screens with English text left. Report: {OUT}/crawl.json')
    sys.exit(1 if problems else 0)


if __name__ == '__main__':
    main()
