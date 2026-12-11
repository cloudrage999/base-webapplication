// Checks the SSH terminal's screen model (src/features/infra/vt.ts) with plain Node: `node scripts/check-terminal.mjs`.
// Bundled on the fly with the esbuild that Vite already ships, so it needs no test framework.
import { build } from 'esbuild'
import { mkdtempSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join, dirname } from 'node:path'
import { fileURLToPath, pathToFileURL } from 'node:url'

const src = join(dirname(fileURLToPath(import.meta.url)), '..', 'src', 'features', 'infra', 'vt.ts')
const out = join(mkdtempSync(join(tmpdir(), 'vt-')), 'vt.mjs')
await build({ entryPoints: [src], bundle: true, format: 'esm', platform: 'node', outfile: out, logLevel: 'error' })
const { Screen, keyToSeq } = await import(pathToFileURL(out).href)
const txt = (s) => s.lines.map((l) => l.map((c) => c.ch).join('').trimEnd())
let ok = 0, bad = 0
const eq = (a, b, m) => { if (JSON.stringify(a) === JSON.stringify(b)) ok++; else { bad++; console.log('FAIL', m, JSON.stringify(a), '!=', JSON.stringify(b)) } }
let s = new Screen(10, 3)
s.write('hello\r\nworld')
eq(txt(s), ['hello', 'world', ''], 'crlf')
s.write('\r\nline3\r\nline4')
eq(txt(s), ['world', 'line3', 'line4'], 'scroll'); eq(s.scrollback.length, 1, 'scrollback')
s.write('\x1b[2J\x1b[1;1HAB\x1b[2;3HC')
eq(txt(s), ['AB', '  C', ''], 'cup+clear')
s.write('\x1b[1;1H\x1b[K'); eq(txt(s)[0], '', 'erase line')
s = new Screen(10, 2); s.write('abcdefghijKL'); eq(txt(s), ['abcdefghij', 'KL'], 'wrap')
s = new Screen(10, 2); s.write('\x1b[1;31mR\x1b[0mn'); eq([s.lines[0][0].fg, s.lines[0][0].at, s.lines[0][1].fg], [1, 1, -1], 'sgr')
s.write('\x1b[38;5;200mX\x1b[38;2;1;2;3mY'); eq([s.lines[0][2].fg, s.lines[0][3].fg], [200, 256 + 0x010203], 'sgr 256/rgb')
s = new Screen(10, 3); s.write('main'); s.write('\x1b[?1049h'); eq(txt(s), ['', '', ''], 'alt on'); s.write('top'); s.write('\x1b[?1049l'); eq(txt(s)[0], 'main', 'alt off restores')
s = new Screen(10, 4); s.write('1\r\n2\r\n3\r\n4'); s.write('\x1b[2;3r\x1b[3;1H\n'); eq(txt(s), ['1', '3', '', '4'], 'scroll region')
s = new Screen(10, 1); s.write('abcdef\x1b[1;2H\x1b[2P'); eq(txt(s)[0], 'adef', 'delete chars')
s.write('\x1b[1;2H\x1b[2@'); eq(txt(s)[0], 'a  def', 'insert chars')
s = new Screen(10, 2); s.write('\x1b]0;title\x07ok'); eq(txt(s)[0], 'ok', 'osc ignored')
s = new Screen(10, 2); s.write('ab\bc'); eq(txt(s)[0], 'ac', 'backspace')
s = new Screen(20, 5); s.write('x'); s.resize(8, 3); eq([s.cols, s.rows, txt(s)[0]], [8, 3, 'x'], 'resize')
eq(keyToSeq({ key: 'c', ctrlKey: true, altKey: false, metaKey: false, shiftKey: false }, false), '\x03', 'ctrl-c')
eq(keyToSeq({ key: 'ArrowUp', ctrlKey: false, altKey: false, metaKey: false, shiftKey: false }, true), '\x1bOA', 'app arrow')
eq(keyToSeq({ key: 'Enter', ctrlKey: false, altKey: false, metaKey: false, shiftKey: false }, false), '\r', 'enter')
// fuzz: random bytes never throw and dimensions stay fixed
s = new Screen(30, 8)
for (let i = 0; i < 2000; i++) { let t = ''; for (let j = 0; j < 40; j++) t += String.fromCharCode(Math.random() < 0.2 ? 27 : Math.floor(Math.random() * 128)); t += ['\x1b[', '\x1b[?', ';', 'H', 'J', 'm', 'r', 'L', 'M', 'P', '@'][i % 11]; s.write(t) }
eq([s.lines.length, s.lines.every((l) => l.length === 30)], [8, true], 'fuzz shape')
console.log(`terminal: ${ok} passed, ${bad} failed`)
if (bad) process.exit(1)
