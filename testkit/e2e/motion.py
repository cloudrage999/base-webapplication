"""Tab motion probe: records, every animation frame, the tab highlights and tab buttons while a tab is switched or hovered, and
reports movement a person sees as jagged or shaky:
  - a highlight that starts at the first tab or at zero size and slides/grows to the selected one
  - a highlight that overshoots (moves past its end and comes back) or changes direction
  - tab buttons or the strip that move or resize during the switch (layout jumps, scrollbars appearing)
    python3 testkit/e2e/motion.py            exit 1 when a case moves badly
"""
import json, os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
from ui import Session  # noqa: E402

SAMPLER = r"""(ms) => new Promise(done => {
  const frames = []; const t0 = performance.now();
  const snap = () => {
    const strips = [...document.querySelectorAll('[role=tablist]')].filter(s => s.offsetParent);
    frames.push({ t: performance.now() - t0, strips: strips.map(s => {
      const r = s.getBoundingClientRect(); const hl = s.querySelector(':scope > span[aria-hidden]');
      const h = hl ? hl.getBoundingClientRect() : null;
      return { id: s.getAttribute('aria-label'), x: r.x, y: r.y, w: r.width, h: r.height,
               hl: h ? { x: h.x - r.x + s.scrollLeft, y: h.y - r.y, w: h.width, h: h.height, o: getComputedStyle(hl).opacity } : null,
               sel: (() => { const b = s.querySelector(':scope > [role=tab][aria-selected=true]'); if (!b) return null; const q = b.getBoundingClientRect(); return q.x - r.x + s.scrollLeft })(),
               tabs: [...s.querySelectorAll(':scope > [role=tab]')].map(b => { const q = b.getBoundingClientRect(); return [Math.round(q.x), Math.round(q.y), Math.round(q.width)] }) } }) });
    if (performance.now() - t0 < ms) requestAnimationFrame(snap); else done(frames);
  };
  requestAnimationFrame(snap);
})"""


def analyse(frames, name):
    issues = []
    byid = {}
    for f in frames:
        for s in f['strips']:
            byid.setdefault(s['id'], []).append((f['t'], s))
    for sid, seq in byid.items():
        if sid == 'Main sections':
            continue
        # strip moving / resizing, buttons jumping
        xs = {(round(s['x']), round(s['y']), round(s['w']), round(s['h'])) for _, s in seq}
        if len(xs) > 1:
            issues.append(f'[{sid}] the strip moved/resized {len(xs) - 1} times: {sorted(xs)[:3]}')
        tabsets = {json.dumps(s['tabs']) for _, s in seq}
        if len(tabsets) > 1:
            issues.append(f'[{sid}] tab buttons moved during the switch ({len(tabsets)} layouts)')
        hl = [(t, s['hl']) for t, s in seq if s['hl'] and float(s['hl']['o']) > 0.05]
        if len(hl) < 2:
            continue
        first, last = hl[0][1], hl[-1][1]
        if first['w'] < 4 and last['w'] > 4:
            issues.append(f'[{sid}] highlight grew from zero width')
        # direction changes / overshoot on x and w
        for key in ('x', 'w', 'y', 'h'):
            vals = [round(h[key], 1) for _, h in hl]
            moves = [b - a for a, b in zip(vals, vals[1:]) if abs(b - a) > 0.4]
            flips = sum(1 for a, b in zip(moves, moves[1:]) if a * b < 0)
            if flips:
                issues.append(f'[{sid}] highlight {key} changes direction {flips} time(s) (overshoot/shake): {vals[:12]}')
        sel0 = seq[0][1].get('sel')
        if sel0 is not None and abs(first['x'] - sel0) > 8:
            issues.append(f'[{sid}] highlight did not start on the selected tab ({first["x"]:.0f} vs {sel0:.0f}): it slides in')
    print(('  ok   ' if not issues else '  BAD  ') + name)
    for i in issues:
        print('         ' + i)
    return issues


def nav(pg, tab):
    pg.click(f'#tab-{tab}'); pg.mouse.move(900, 600); pg.wait_for_timeout(1200)


def run(pg, name, prepare, act, ms=900):
    prepare()
    pg.wait_for_timeout(500)
    pg.evaluate("(ms) => { window.__rec = (" + SAMPLER + ")(ms) }", ms)      # starts recording, does not wait
    act()
    frames = pg.evaluate("() => window.__rec")
    return analyse(frames, name)


def hover(pg, sel):
    box = pg.locator(sel).bounding_box()
    pg.mouse.move(box['x'] + box['width'] / 2, box['y'] + box['height'] / 2, steps=4)


def main():
    bad = 0
    os.system('redis-cli -p 6379 -n 1 --scan --pattern "login_*" | xargs -r redis-cli -p 6379 -n 1 del >/dev/null')
    with Session() as s:
        pg = s.login()
        cases = [
            ('Generate Orders: Fields & Generate -> Advanced',
             lambda: (nav(pg, 'generateOrders'), pg.click('#gen-tab-fields'), pg.mouse.move(900, 600)), lambda: hover(pg, '#gen-tab-advanced')),
            ('Configuration opens with Infrastructure secrets selected',
             lambda: (nav(pg, 'configuration'), pg.click('#cfg-tab-secrets'), pg.mouse.move(900, 600), pg.wait_for_timeout(600), nav(pg, 'dashboard')), lambda: (pg.click('#tab-configuration'), pg.mouse.move(900, 600))),
            ('Configuration: hover over the strip after opening',
             lambda: (nav(pg, 'configuration'),), lambda: hover(pg, '#cfg-tab-secrets')),
            ('Database Compare: hover Administration',
             lambda: (nav(pg, 'dbcompare'),), lambda: hover(pg, '#database-compare-sections-tab-admin')),
            ('Team: hover Me & settings',
             lambda: (nav(pg, 'team'),), lambda: hover(pg, '#team-tab-profile')),
            ('Monitoring: -> Deep dive',
             lambda: (nav(pg, 'monitoring'), pg.click('#mon-tab-live'), pg.mouse.move(900, 600)), lambda: hover(pg, '#mon-tab-deep')),
            ('Infrastructure: rail Servers -> Alerts', lambda: (nav(pg, 'monitoring'), pg.click('#mon-tab-infra'), pg.mouse.move(900, 600), pg.click('#infra-view-tab-servers'), pg.mouse.move(900, 600)), lambda: hover(pg, '#infra-view-tab-alerts')),
            ('Generate Orders: Advanced rail Build -> Live feed', lambda: (nav(pg, 'generateOrders'), pg.click('#gen-tab-advanced'), pg.mouse.move(900, 600), pg.click('#advanced-mode-tab-build'), pg.mouse.move(900, 600)), lambda: hover(pg, '#advanced-mode-tab-feed')),
        ]
        for name, prep, act in cases:
            try:
                bad += bool(run(pg, name, prep, act))
            except Exception as e:
                print('  ERR  ', name, e.__class__.__name__, str(e)[:160]); bad += 1
    print(f'\n{bad} case(s) with bad motion')
    sys.exit(1 if bad else 0)


if __name__ == '__main__':
    main()
