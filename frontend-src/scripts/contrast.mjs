// WCAG AA contrast check for the theme's text/surface pairs.
// Usage: node scripts/contrast.mjs   (exit code 1 if any required pair fails)
const lum = (h) => {
  h = h.replace('#', '')
  const [r, g, b] = [0, 2, 4].map((i) => parseInt(h.slice(i, i + 2), 16) / 255).map((c) => (c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4))
  return 0.2126 * r + 0.7152 * g + 0.0722 * b
}
const cr = (a, b) => {
  const [x, y] = [lum(a), lum(b)].sort((p, q) => q - p)
  return (x + 0.05) / (y + 0.05)
}
const light = { bg: '#ffffff', muted: '#eceeff', fg: '#090e2d', gray400: '#5b6694', gray500: '#4a5584', success: '#047857', info: '#0e7490', warning: '#c2185b', danger: '#d42020', primary: '#7c3aed', sent: '#6d28d9', accepted: '#047857', rejected: '#be123c', executed: '#0e7490', pending: '#3a4470' }
const dark = { bg: '#111a2e', muted: '#17223a', fg: '#e2e8f0', gray400: '#94a3b8', gray500: '#a3b1c6', success: '#4ade80', info: '#2dd4bf', warning: '#f472b6', danger: '#f87171', primary: '#a78bfa', sent: '#a78bfa', accepted: '#4ade80', rejected: '#fb7185', executed: '#22d3ee', pending: '#94a3b8' }
let bad = 0
for (const [name, t] of [['light', light], ['dark', dark]]) {
  for (const surf of ['bg', 'muted']) {
    for (const k of Object.keys(t).filter((k) => !['bg', 'muted'].includes(k))) {
      const r = cr(t[k], t[surf])
      const ok = r >= 4.5
      if (!ok) bad++
      console.log(`${ok ? 'PASS' : 'FAIL'} ${name.padEnd(5)} ${k.padEnd(9)} on ${surf.padEnd(5)} ${r.toFixed(2)}`)
    }
  }
}
// white text on solid fills (buttons / chips)
for (const [k, c] of Object.entries({ success: '#047857', info: '#0e7490', warning: '#db2777', danger: '#dc2626', primary: '#6d28d9', amber700: '#b45309', blue600: '#2563eb' })) {
  const r = cr('#ffffff', c)
  if (r < 4.5) bad++
  console.log(`${r >= 4.5 ? 'PASS' : 'FAIL'} white-on-${k.padEnd(9)} ${r.toFixed(2)}`)
}
process.exit(bad ? 1 : 0)
