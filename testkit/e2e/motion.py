"""No jump when switching tabs: every tab's sub-tab bar starts at the same place on screen (the bar is the first thing in a
tab: no title card above it). The tabs are read from the page, so a product's own tabs are checked too.
    python3 testkit/e2e/motion.py            exit 1 when a bar is out of line; screenshots in /tmp/e2e/motion
"""
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
from ui import Session  # noqa: E402

OUT = '/tmp/e2e/motion'
NAV_JS = r"""() => [...document.querySelectorAll('[id^="tab-"]')].filter(b => b.offsetParent && !b.closest('main')).map(b => b.id.slice(4))"""
BAR_JS = r"""() => { const b = [...document.querySelectorAll('main .sub-tabs')].find(e => e.offsetParent && e.getBoundingClientRect().height > 0)
  if (!b) return null; const r = b.getBoundingClientRect(); return { x: Math.round(r.left), y: Math.round(r.top), h: Math.round(r.height) } }"""
TOLERANCE = 2      # px


def main():
    os.makedirs(OUT, exist_ok=True)
    ctl = int(os.environ.get('REDIS_DB', '0')) + 1
    os.system(f'redis-cli -p 6379 -n {ctl} --scan --pattern "login_*" | xargs -r redis-cli -p 6379 -n {ctl} del >/dev/null')
    bars, bad = {}, []
    with Session() as s:
        pg = s.login()
        tabs = pg.evaluate(NAV_JS)
        for _ in range(2):                                   # twice: the second pass is what a person sees switching back and forth
            for t in tabs:
                pg.click(f'#tab-{t}'); pg.mouse.move(900, 600); pg.wait_for_timeout(1400)
                b = pg.evaluate(BAR_JS)
                if b:
                    bars[t] = b
                pg.screenshot(path=f'{OUT}/{t}.png')
        if s.errors:
            bad.append(f'console errors: {s.errors[:3]}')
    if bars:
        ys = {}
        for t, b in bars.items():
            ys.setdefault((b['x'], b['y']), []).append(t)
        ref = max(ys, key=lambda k: len(ys[k]))              # where most bars are
        for t, b in bars.items():
            ok = abs(b['x'] - ref[0]) <= TOLERANCE and abs(b['y'] - ref[1]) <= TOLERANCE
            print(f"  {' ok ' if ok else 'FAIL'} {t:<16} bar at x={b['x']} y={b['y']} h={b['h']}")
            if not ok:
                bad.append(f'{t}: bar at ({b["x"]},{b["y"]}), the others at {ref}')
    for t in tabs:
        if t not in bars:
            print(f'   --  {t:<16} no sub-tab bar')
    print(f"\n{len(bars)} tab(s) with a bar, {len(bad)} case(s) with bad motion" + (f': {bad}' if bad else ''))
    sys.exit(1 if bad else 0)


if __name__ == '__main__':
    main()
