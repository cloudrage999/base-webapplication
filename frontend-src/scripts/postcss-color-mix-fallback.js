/**
 * PostCSS: a plain-colour fallback for every color-mix() declaration, for browsers older than Chrome/Edge 111, Firefox 113,
 * Safari 16.2 (Windows 7/8.1 stop at Chrome 109). Those browsers drop a declaration they cannot parse, so a border, focus ring or
 * row tint written with color-mix() simply vanished there.
 *
 * For each declaration that uses color-mix() a copy is placed in front of it with every color-mix(in <space>, A p%, B q%)
 * replaced by its dominant colour (A when A's share is at least 50%, otherwise B). Modern browsers read both and keep the
 * second (the exact mix), so nothing changes for them. Custom properties (--x) cannot use that trick (an old browser accepts any
 * tokens there and fails later), so for them the fallback goes into @supports not (color: color-mix(...)).
 */
const NEEDLE = 'color-mix('
const SUPPORTS = 'not (color: color-mix(in srgb, red 50%, blue))'

/** Splits on top-level commas (ignoring those inside parentheses). */
function splitTop(s) {
  const out = []
  let depth = 0, start = 0
  for (let i = 0; i < s.length; i++) {
    const c = s[i]
    if (c === '(') depth++
    else if (c === ')') depth--
    else if (c === ',' && depth === 0) { out.push(s.slice(start, i)); start = i + 1 }
  }
  out.push(s.slice(start))
  return out.map((x) => x.trim())
}

/** `A 30%` -> { color: 'A', pct: 30 }; `A` -> { color: 'A', pct: null } */
function part(s) {
  const m = /^(.*?)\s+(\d+(?:\.\d+)?)%$/s.exec(s) || /^(\d+(?:\.\d+)?)%\s+(.*)$/s.exec(s)
  if (!m) return { color: s, pct: null }
  return /^\d/.test(m[1]) ? { color: m[2].trim(), pct: Number(m[1]) } : { color: m[1].trim(), pct: Number(m[2]) }
}

function dominant(args) {
  const parts = splitTop(args)
  if (parts.length !== 3) return null                 // not `in <space>, A, B`: leave it alone
  const a = part(parts[1]), b = part(parts[2])
  const pa = a.pct != null ? a.pct : b.pct != null ? 100 - b.pct : 50
  return pa >= 50 ? a.color : b.color
}

/** Replaces every color-mix(...) (innermost first, so nested mixes work) by its dominant colour. Returns null if unsure. */
export function fallbackValue(value) {
  let v = value
  for (let guard = 0; guard < 50; guard++) {
    const at = v.toLowerCase().lastIndexOf(NEEDLE)
    if (at < 0) return v
    let depth = 0, end = -1
    for (let i = at + NEEDLE.length - 1; i < v.length; i++) {
      if (v[i] === '(') depth++
      else if (v[i] === ')' && --depth === 0) { end = i; break }
    }
    if (end < 0) return null
    const pick = dominant(v.slice(at + NEEDLE.length, end))
    if (pick == null) return null
    v = v.slice(0, at) + pick + v.slice(end + 1)
  }
  return null
}

const plugin = () => ({
  postcssPlugin: 'color-mix-fallback',
  OnceExit(root, { AtRule }) {
    root.walkDecls((decl) => {
      if (!decl.value.toLowerCase().includes(NEEDLE)) return
      const parent = decl.parent
      if (!parent || parent.type !== 'rule') return
      if (parent.parent?.type === 'atrule' && parent.parent.name === 'supports' && parent.parent.params === SUPPORTS) return
      const fb = fallbackValue(decl.value)
      if (fb == null || fb === decl.value) return
      if (decl.prop.startsWith('--')) {
        const at = new AtRule({ name: 'supports', params: SUPPORTS })
        const rule = parent.clone({ nodes: [] })
        rule.append(decl.clone({ value: fb }))
        at.append(rule)
        parent.after(at)
      } else {
        const prev = decl.prev()
        if (prev && prev.type === 'decl' && prev.prop === decl.prop && prev.value === fb) return
        decl.cloneBefore({ value: fb })
      }
    })
  },
})
plugin.postcss = true
export default plugin
