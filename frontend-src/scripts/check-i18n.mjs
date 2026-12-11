// Persian coverage check, no browser needed: `node scripts/check-i18n.mjs [--write-baseline] [--list]`.
//
// The Persian screen is made by src/lib/i18n.ts, which swaps the English text of the page for the entry in src/i18n/fa.json
// (exact text, or the same text with a number, or "A · B" / "Label: value" made of known parts). This script finds the
// English a person can see -- JSX text, title / placeholder / aria-label / alt, menu and option labels, toasts and dialogs --
// with the TypeScript parser, and reports what has no Persian entry.
//
// It also checks fa.json itself: valid JSON, no key twice, no empty value, {n} kept, Persian text in every value.
// Fails when a string that is NOT in the baseline (src/i18n/fa.missing-baseline.json) has no translation: new screens must
// come with their Persian strings; old gaps are listed in the baseline and shrink as they are translated.
import ts from 'typescript'
import { readFileSync, writeFileSync, readdirSync, statSync, existsSync } from 'node:fs'
import { join, dirname, relative } from 'node:path'
import { fileURLToPath } from 'node:url'

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..')
const SRC = join(ROOT, 'src')
const FA = join(SRC, 'i18n', 'fa.json')
const BASELINE = join(SRC, 'i18n', 'fa.missing-baseline.json')
const args = new Set(process.argv.slice(2))
let problems = 0
const fail = (m) => { problems++; console.log('FAIL', m) }

// ---------------------------------------------------------------------------------------------------------- fa.json itself
const raw = readFileSync(FA, 'utf8')
const dict = {}
{
  const seen = new Map()
  let parsed
  try { parsed = JSON.parse(raw) } catch (e) { fail(`fa.json is not valid JSON: ${e.message}`); process.exit(1) }
  // duplicate keys: JSON.parse keeps the last one silently
  const keyRe = /^\s{2}("(?:[^"\\]|\\.)*")\s*:/gm
  let m
  while ((m = keyRe.exec(raw))) { const k = JSON.parse(m[1]); seen.set(k, (seen.get(k) || 0) + 1) }
  for (const [k, n] of seen) if (n > 1) fail(`fa.json: "${k}" appears ${n} times`)
  for (const [k, v] of Object.entries(parsed)) {
    if (typeof v !== 'string' || !v.trim()) { fail(`fa.json: empty value for "${k}"`); continue }
    if (k.includes('{n}') !== v.includes('{n}')) fail(`fa.json: {n} kept on one side only: "${k}"`)
    if (/[A-Za-z]{3,}/.test(k) && v.toLowerCase() !== k.toLowerCase() && !/[\u0600-\u06FF]/.test(v)) fail(`fa.json: no Persian in the value of "${k}"`)   // v === k: kept in English on purpose (Esc, VWAP)
    dict[k] = v
  }
}

// ------------------------------------------------------------------------------- the same matching rules as src/lib/i18n.ts
const norm = (s) => s.replace(/\s+/g, ' ').trim()
const SEPARATORS = [' · ', ': ', ' — ', ' - ', ' → ', ' / ']
function known(core, depth = 0) {
  if (dict[core]) return true
  if (/^(Fold|Expand|Show the runs of|Open your profile \()/.test(core)) return true
  const num = core.match(/^([\d.,]+%?)\s+(.+)$/); if (num && dict[num[2]]) return true
  const numEnd = core.match(/^(.+?)\s+([\d.,]+)$/); if (numEnd && dict[numEnd[1]]) return true
  const withN = core.replace(/\d+/, '{n}'); if (withN !== core && dict[withN]) return true
  if (depth < 2) for (const sep of SEPARATORS) {
    if (!core.includes(sep)) continue
    const parts = core.split(sep).map((p) => p.trim()).filter(Boolean)
    if (parts.length > 1 && parts.every((p) => known(p, depth + 1) || !/[A-Za-z]{3,}/.test(p))) return true
  }
  return false
}
// worth translating: words a person reads (not code, ids, units, file names, URLs, keyboard keys)
function wanted(s) {
  if (!/[A-Za-z]{3,}/.test(s)) return false
  if (/^[A-Za-z][A-Za-z0-9]*(_[A-Za-z0-9]+)*\s*\(\d+\)(\s*—\s*derived)?$/.test(s)) return false    // protocol field names: "CIdNgSai (8) — derived"
  if (/^[A-Z][a-z]+[A-Z][A-Za-z0-9]*$/.test(s)) return false            // PascalCase protocol / type names
  if (/^[A-Za-z0-9_]+$/.test(s) && (s.match(/[A-Z]/g) || []).length >= 2) return false   // one token with inner capitals: CValISIN, IPv6
  if (/^\(DESCRIPTION=/.test(s)) return false                             // an Oracle connect descriptor example
  if (/^[\w.-]+\.(tsx?|json|csv|txt|log|sql|sh|py|png|svg|pdf|docx|xlsx|zip)$/i.test(s)) return false
  if (/^(https?:|\/api\/|\/|#|\.|--?)/.test(s)) return false
  if (/^[A-Z0-9_]{2,}$/.test(s)) return false                        // ENV_NAMES, SQL keywords, codes
  if (/^[a-z]+([A-Z][a-z]+)+$/.test(s)) return false                  // camelCase identifiers
  if (/^[a-z0-9_.:-]+$/.test(s) && !s.includes(' ')) return false      // lowercase tokens: keys, ids, css
  if (/^(Ctrl|Shift|Alt|Cmd|Esc|Enter|Tab)(\+|$)/.test(s)) return false
  return true
}

// -------------------------------------------------------------------------------------------- find the visible English
const ATTRS = new Set(['title', 'placeholder', 'aria-label', 'alt', 'label', 'description', 'emptyText', 'confirmLabel', 'cancelLabel', 'sub', 'help', 'hint', 'tip', 'subtitle', 'caption', 'note', 'desc', 'heading', 'body', 'detail', 'value'])
const PROPS = new Set(['label', 'title', 'message', 'description', 'confirmLabel', 'cancelLabel', 'placeholder', 'hint', 'empty', 'help', 'sub', 'tip', 'desc', 'note', 'caption', 'subtitle', 'detail', 'body', 'heading', 'what'])
const CALLS = new Set(['success', 'error', 'info', 'warning', 'message', 'loading'])         // toast.success('...')
const found = new Map()                                                                      // text -> first place seen
const ENT = { '&amp;': '&', '&lt;': '<', '&gt;': '>', '&quot;': '"', '&apos;': "'", '&nbsp;': ' ', '&rarr;': '→', '&larr;': '←', '&middot;': '·', '&hellip;': '…', '&times;': '×', '&mdash;': '—', '&ndash;': '–' }
const add = (text, file, node, sf) => {
  const t = norm(text.replace(/&[a-z]+;/g, (e) => ENT[e] ?? e))
  if (!t || !wanted(t) || t.length > 400) return
  if (!found.has(t)) found.set(t, `${relative(ROOT, file)}:${sf.getLineAndCharacterOfPosition(node.getStart(sf)).line + 1}`)
}
const strOf = (n) => (n && (ts.isStringLiteral(n) || ts.isNoSubstitutionTemplateLiteral(n)) ? n.text : null)
// every string a value can turn out to be: 'A', c ? 'A' : 'B', x ?? 'A', x || 'A', ('A')
function strings(n, out = []) {
  if (!n) return out
  const s = strOf(n); if (s != null) { out.push([s, n]); return out }
  if (ts.isParenthesizedExpression(n)) return strings(n.expression, out)
  if (ts.isConditionalExpression(n)) { strings(n.whenTrue, out); strings(n.whenFalse, out); return out }
  if (ts.isBinaryExpression(n) && [ts.SyntaxKind.QuestionQuestionToken, ts.SyntaxKind.BarBarToken, ts.SyntaxKind.AmpersandAmpersandToken].includes(n.operatorToken.kind)) {
    if (n.operatorToken.kind !== ts.SyntaxKind.AmpersandAmpersandToken) strings(n.left, out)
    strings(n.right, out); return out
  }
  return out
}

function walkFile(file) {
  const sf = ts.createSourceFile(file, readFileSync(file, 'utf8'), ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX)
  const visit = (n) => {
    if (ts.isJsxText(n)) add(n.text, file, n, sf)
    else if (ts.isJsxAttribute(n) && ATTRS.has(n.name.getText(sf))) {
      const init = n.initializer
      for (const [s, at] of strings(init && ts.isJsxExpression(init) ? init.expression : init)) add(s, file, at, sf)
    } else if (ts.isJsxExpression(n) && n.parent && (ts.isJsxElement(n.parent) || ts.isJsxFragment(n.parent))) {
      for (const [s, at] of strings(n.expression)) add(s, file, at, sf)                        // {'Text'}, {x ? 'On' : 'Off'}, {a && 'Note'}
    } else if (ts.isPropertyAssignment(n) && PROPS.has(n.name.getText(sf).replace(/['"]/g, ''))) {
      for (const [s, at] of strings(n.initializer)) add(s, file, at, sf)
    } else if (ts.isCallExpression(n) && ts.isPropertyAccessExpression(n.expression) && n.expression.expression.getText(sf) === 'toast'
      && CALLS.has(n.expression.name.getText(sf))) {
      for (const [s, at] of strings(n.arguments[0])) add(s, file, at, sf)
    }
    ts.forEachChild(n, visit)
  }
  visit(sf)
}
const SKIP_DIRS = new Set(['i18n', '__tests__', 'test', 'mocks'])
// Not translated on purpose: the exchange's own specification text (field / enum descriptions quoted from the NSC/MMTP documents,
// shown next to the raw protocol values they explain).
const SKIP_FILES = new Set(['features/orders/docEnums.ts', 'lib/fonts.ts'])   // fonts.ts: font family names
function walkDir(d) {
  for (const f of readdirSync(d)) {
    const p = join(d, f)
    if (SKIP_FILES.has(relative(SRC, p).split('\\').join('/'))) continue
    if (statSync(p).isDirectory()) { if (!SKIP_DIRS.has(f)) walkDir(p) } else if (/\.tsx$/.test(f) || (/\.ts$/.test(f) && !/\.d\.ts$/.test(f))) walkFile(p)
  }
}
walkDir(SRC)

const missing = [...found.keys()].filter((t) => !known(t)).sort()
const pct = ((1 - missing.length / Math.max(1, found.size)) * 100).toFixed(1)
console.log(`fa.json: ${Object.keys(dict).length} entries. Visible English strings found: ${found.size}; translated: ${found.size - missing.length} (${pct}%).`)

if (args.has('--write-baseline')) {
  writeFileSync(BASELINE, JSON.stringify(missing, null, 0).replace(/","/g, '",\n"').replace(/^\[/, '[\n').replace(/\]$/, '\n]') + '\n')
  console.log(`baseline written: ${missing.length} strings`)
}
const baseline = new Set(existsSync(BASELINE) ? JSON.parse(readFileSync(BASELINE, 'utf8')) : [])
const fresh = missing.filter((t) => !baseline.has(t))
const fixed = [...baseline].filter((t) => !missing.includes(t))
if (args.has('--list')) for (const t of missing) console.log(`  ${found.get(t)}  ${t}`)
for (const t of fresh) fail(`no Persian for "${t}"  (${found.get(t)}): add it to src/i18n/fa.json`)
if (fixed.length) console.log(`${fixed.length} baseline strings are translated now: run with --write-baseline to shrink the baseline.`)
console.log(problems ? `i18n: ${problems} problem(s)` : `i18n: OK (${missing.length} known gaps in the baseline)`)
process.exit(problems ? 1 : 0)
