"""Performance baseline: tab switch times and main-thread long tasks (>50 ms) with Market View charts live."""
from ui import *
import json
with Session() as s:
    pg=s.login()
    pg.evaluate("""()=>{window.__lt=[];new PerformanceObserver(l=>l.getEntries().forEach(e=>window.__lt.push(Math.round(e.duration)))).observe({entryTypes:['longtask']})}""")
    tabs=['dashboard','orders','marketView','generateOrders','scenarios','team','monitoring','configuration','admin','logs']
    res={}
    for rnd in (1,2):
        for t in tabs:
            t0=pg.evaluate("performance.now()")
            pg.click(f'#tab-{t}')
            pg.wait_for_function(f"!document.querySelector('#panel-{t}').hidden")
            pg.evaluate("new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)))")
            res.setdefault(t,[]).append(round(pg.evaluate("performance.now()")-t0))
    print('tab switch ms (1st visit, 2nd visit):', json.dumps(res))
    pg.click('#tab-marketView'); pg.fill('#panel-marketView input[placeholder^="e.g. IRO1"]','IRO1FOLD0001'); pg.click('#panel-marketView button:has-text("Load")'); pg.wait_for_timeout(2000)
    pg.click('#panel-marketView button:has-text("Charts")'); pg.evaluate("window.__lt.length=0"); pg.wait_for_timeout(20000)
    lt=pg.evaluate("window.__lt"); print('long tasks in 20 s with charts live:', len(lt), 'max ms', max(lt) if lt else 0, 'sum ms', sum(lt))
    m=pg.evaluate("performance.memory ? Math.round(performance.memory.usedJSHeapSize/1e6) : null"); print('js heap MB', m)
    print(s.errors[:3], s.failed[:3])
