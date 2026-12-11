// Checks the pro chart's pure parts (scales, indicators, drawings) with plain Node: `node scripts/check-prochart.mjs`.
// Bundled on the fly with the esbuild that Vite already ships, so it needs no test framework.
import { build } from 'esbuild'
import assert from 'node:assert/strict'
import { mkdtempSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join, dirname } from 'node:path'
import { fileURLToPath, pathToFileURL } from 'node:url'

const root = join(dirname(fileURLToPath(import.meta.url)), '..', 'src', 'features', 'marketview', 'pro')
const out = join(mkdtempSync(join(tmpdir(), 'prochart-')), 'mod.mjs')
const entry = `export * from ${JSON.stringify(join(root, 'scale.ts'))}; export * from ${JSON.stringify(join(root, 'indicators.ts'))}; export * from ${JSON.stringify(join(root, 'drawings.ts'))}; export { inkOn } from ${JSON.stringify(join(root, 'render.ts'))}`
const entryFile = out.replace('mod.mjs', 'entry.ts'); writeFileSync(entryFile, entry)
await build({ entryPoints: [entryFile], bundle: true, format: 'esm', platform: 'node', outfile: out, logLevel: 'error' })
const m = await import(pathToFileURL(out).href)

let n = 0
const test = (name, fn) => { fn(); n++; console.log('ok', name) }
const near = (a, b, eps = 1e-9) => assert.ok(Math.abs(a - b) <= eps, `${a} != ${b}`)
const C = (cs) => cs.map((c, i) => ({ t: i * 60000, o: c, h: c, l: c, c, n: 1 }))

test('index <-> x round trip', () => {
  const v = { spacing: 10, rightOffset: 3 }
  for (const i of [0, 5.5, 99]) near(m.xToIndex(m.indexToX(i, 100, 800, v), 100, 800, v), i)
  near(m.indexToX(99, 100, 800, v), 800 - 3.5 * 10)        // newest candle 3.5 widths in from the right
})
test('visible range only covers what is on screen', () => {
  const r = m.visibleRange(10000, 800, { spacing: 8, rightOffset: 0 })
  assert.ok(r.to === 9999 && r.to - r.from <= 103, JSON.stringify(r))
})
test('zoom keeps the candle under the pointer in place', () => {
  const v = { spacing: 8, rightOffset: 4 }, x = 300
  const before = m.xToIndex(x, 500, 800, v), z = m.zoomAt(v, 1.5, x, 500, 800)
  near(m.xToIndex(x, 500, 800, z), before, 1e-6); assert.equal(z.spacing, 12)
})
test('zoom and pan are clamped', () => {
  assert.equal(m.zoomAt({ spacing: 60, rightOffset: 0 }, 2, 10, 50, 800).spacing, 60)
  const far = m.panBy({ spacing: 8, rightOffset: 0 }, -1e6, 50, 800)   // drag far left = into the future
  assert.ok(m.indexToX(49, 50, 800, far) >= 0, 'newest candle still on screen')
  const back = m.panBy({ spacing: 8, rightOffset: 0 }, 1e6, 50, 800)
  assert.ok(m.indexToX(0, 50, 800, back) <= 800, 'oldest candle still on screen')
})
test('price <-> y round trip, linear and log', () => {
  const r = { lo: 10, hi: 1000 }
  for (const log of [false, true]) for (const p of [10, 55.5, 1000]) near(m.yToPrice(m.priceToY(p, r, 5, 300, log), r, 5, 300, log), p, 1e-7)
})
test('flat price still gets a band; ticks are nice', () => {
  const r = m.fitRange(100, 100); assert.ok(r.lo < 100 && r.hi > 100)
  assert.deepEqual(m.priceTicks({ lo: 0.3, hi: 9.7 }, 240, 48), [2, 4, 6, 8])
  assert.equal(m.decimalsFor(0.05), 2); assert.equal(m.decimalsFor(5), 0)
})
test('sma / ema / rsi / macd / bollinger / vwap', () => {
  const c = C([1, 2, 3, 4, 5, 6, 7, 8, 9, 10])
  const s = m.sma(c, 3); assert.ok(Number.isNaN(s[1])); near(s[2], 2); near(s[9], 9)
  const e = m.ema(c, 3); near(e[2], 2); near(e[3], 3); near(e[9], 9)    // EMA of a straight line lags by the same as SMA
  const r = m.rsi(C([1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16]), 14); near(r[14], 100); near(r[15], 100)
  const r2 = m.rsi(C(Array.from({ length: 30 }, (_, i) => 10 + (i % 2))), 14); assert.ok(r2[29] > 40 && r2[29] < 60)
  const md = m.macd(C(Array.from({ length: 60 }, () => 5))); near(md.line[59], 0); near(md.hist[59], 0)
  const b = m.bollinger(C([5, 5, 5, 5, 5]), 5, 2); near(b.up[4], 5); near(b.lo[4], 5)
  const vw = m.vwap([{ t: 0, o: 1, h: 1, l: 1, c: 1, n: 1, v: 1 }, { t: 1, o: 3, h: 3, l: 3, c: 3, n: 1, v: 3 }]); near(vw[1], 2.5)
  const ha = m.heikinAshi(C([1, 2])); near(ha[1].o, 1)
})
test('time <-> index for drawings, including past the ends', () => {
  const c = C([1, 1, 1, 1]) // t = 0, 60k, 120k, 180k
  near(m.timeToIndex(90000, c, 60000), 1.5); near(m.timeToIndex(300000, c, 60000), 5); near(m.timeToIndex(-60000, c, 60000), -1)
  for (const i of [-2, 0.25, 2.5, 7]) near(m.timeToIndex(m.indexToTime(i, c, 60000), c, 60000), i)
})
test('hit test: handles before bodies, newest on top, misses are null', () => {
  const ds = [
    { id: 'a', kind: 'trend', a: { t: 0, p: 0 }, b: { t: 0, p: 0 }, color: '#2962ff' },
    { id: 'b', kind: 'hline', a: { t: 0, p: 0 }, b: { t: 0, p: 0 }, color: '#2962ff' },
  ]
  const proj = (d) => d.id === 'a' ? { ax: 10, ay: 10, bx: 110, by: 110 } : { ax: 0, ay: 200, bx: 0, by: 200 }
  assert.deepEqual(m.hitTest(ds, proj, 11, 9, 800), { id: 'a', part: 'a' })
  assert.deepEqual(m.hitTest(ds, proj, 60, 61, 800), { id: 'a', part: 'body' })
  assert.deepEqual(m.hitTest(ds, proj, 400, 203, 800), { id: 'b', part: 'body' })
  assert.equal(m.hitTest(ds, proj, 400, 50, 800), null)
})
test('saved drawings: malformed entries are dropped, storage errors are swallowed', () => {
  const store = new Map(); globalThis.localStorage = { getItem: (k) => store.get(k) ?? null, setItem: (k, v) => store.set(k, v), removeItem: (k) => store.delete(k) }
  const good = { id: 'x', kind: 'rect', a: { t: 1, p: 2 }, b: { t: 3, p: 4 }, color: '#ff9800' }
  m.saveDrawings('IR1', [good]); assert.deepEqual(m.loadDrawings('IR1'), [good])
  store.set('ms.prochart.drawings.v1:IR2', JSON.stringify([good, { id: 1 }, { ...good, color: 'red;}' }, { ...good, kind: 'evil' }]))
  assert.deepEqual(m.loadDrawings('IR2'), [good])
  store.set('ms.prochart.drawings.v1:IR3', '{not json'); assert.deepEqual(m.loadDrawings('IR3'), [])
  globalThis.localStorage = { getItem: () => { throw new Error('blocked') }, setItem: () => { throw new Error('full') }, removeItem: () => {} }
  assert.deepEqual(m.loadDrawings('IR1'), []); m.saveDrawings('IR1', [good])
})
test('time labels land on round clock steps that are whole candles', () => {
  assert.equal(m.timeLabelStepMs(15000, 8), 300000)          // 15 s candles 8 px apart: a label every 5 min (20 candles = 160 px)
  assert.equal(m.timeLabelStepMs(60000, 8), 900000)          // 1 min candles: every 15 min
  assert.equal(m.timeLabelStepMs(60000, 60), 120000)         // zoomed in: every 2 min
  assert.equal(m.timeLabelStepMs(3600000, 2), 172800000)     // 1 h candles very zoomed out: every 2 days
  for (const [p, s] of [[1000, 1.5], [5000, 30], [900000, 8], [1800000, 3]]) { const st = m.timeLabelStepMs(p, s); assert.ok(st % p === 0 && (st / p) * s >= 90, `${p} ${s} -> ${st}`) }
})
test('tag text stays readable on light and dark tags', () => {
  assert.equal(m.inkOn('rgb(74,222,128)'), '#0b1020')      // light green (dark theme)
  assert.equal(m.inkOn('rgb(21,128,61)'), '#ffffff')       // dark green (light theme)
  assert.equal(m.inkOn('#2962ff'), '#ffffff'); assert.equal(m.inkOn('#ff9800'), '#0b1020')
})
console.log(`\n${n} checks passed`)
