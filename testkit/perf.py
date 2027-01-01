"""Performance baseline: tab switch times (first and second visit) and main-thread long tasks (> 50 ms) while idle on Home.
The tabs are read from the page, so a product's own tabs are measured too."""
from ui import Session
import json
with Session() as s:
    pg = s.login()
    pg.evaluate("""()=>{window.__lt=[];new PerformanceObserver(l=>l.getEntries().forEach(e=>window.__lt.push(Math.round(e.duration)))).observe({entryTypes:['longtask']})}""")
    tabs = pg.evaluate("""() => [...document.querySelectorAll('[id^="tab-"]')].filter(b => b.offsetParent && !b.closest('main')).map(b => b.id.slice(4))""")
    res = {}
    for rnd in (1, 2):
        for t in tabs:
            t0 = pg.evaluate("performance.now()")
            pg.click(f'#tab-{t}')
            pg.wait_for_function(f"!document.querySelector('#panel-{t}').hidden")
            pg.evaluate("new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)))")
            res.setdefault(t, []).append(round(pg.evaluate("performance.now()") - t0))
    print('tab switch ms (1st visit, 2nd visit):', json.dumps(res))
    pg.click('#tab-home'); pg.evaluate("window.__lt.length=0"); pg.wait_for_timeout(20000)
    lt = pg.evaluate("window.__lt"); print('long tasks in 20 s on Home:', len(lt), 'max ms', max(lt) if lt else 0, 'sum ms', sum(lt))
    m = pg.evaluate("performance.memory ? Math.round(performance.memory.usedJSHeapSize/1e6) : null"); print('js heap MB', m)
    print(s.errors[:3], s.failed[:3])
