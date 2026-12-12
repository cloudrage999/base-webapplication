// Theme skins: complete palettes on top of the light/dark token system in index.css. A skin forces light or dark (its surfaces
// are designed for one) and overrides surfaces, borders, primary colour and the page glow; status colours (green/amber/red)
// are never touched. Applied as html[data-skin="id"] so it beats :root / .dark and the accent override.
export interface Skin {
  id: string; label: string; emoji: string; note: string; dark: boolean
  bg: string; card: string; raised: string; muted: string; border: string; input: string
  primary: string; primaryDark: string; fill: string          // fill = "r g b" behind white text
  from: string; to: string; glow: [string, string, string]    // rgb triplets "r, g, b"
  gray?: string[]                                              // optional text scale 50..900 (light skins with a warm/cool cast)
  radius: string                                               // card / bar corner radius: the biggest "feel" difference after colour
  font: 'sans' | 'display' | 'mono'                            // typeface family
  tex: 'none' | 'grid' | 'dots' | 'lines'                      // faint page texture
}

type Rest = Omit<Skin, 'id' | 'label' | 'emoji' | 'note' | 'dark'>
const D = (id: string, label: string, emoji: string, note: string, o: Rest): Skin => ({ id, label, emoji, note, dark: true, ...o })
const L = (id: string, label: string, emoji: string, note: string, o: Rest): Skin => ({ id, label, emoji, note, dark: false, ...o })
const WARM = ['#fffaf2', '#fbf1e0', '#f2e3c8', '#e2cfa9', '#6a5a3c', '#5a4b30', '#47391f', '#34280f', '#241a07', '#150f02']
const COOL = ['#f2f9ff', '#e4f1fc', '#cfe4f6', '#b3d0e9', '#4a6580', '#3c566f', '#2d445c', '#1f3348', '#12222f', '#08131c']
const ROSE = ['#fff5f9', '#ffe8f1', '#fbd2e2', '#f2b3cc', '#7a3d57', '#682f49', '#52223a', '#3c1629', '#280b19', '#16040d']

// Ten themes, each a different personality (not a re-tint): surface depth, hue family, corner radius, typeface and texture all change.
export const SKINS: Skin[] = [
  D('midnight-navy', 'Midnight Navy', '🌌', 'Deep navy with electric-blue accents: the classic control-room dark', { radius: '1rem', font: 'sans', tex: 'dots',
    bg: '#050b1e', card: '#0b1733', raised: '#112347', muted: '#0e1d3c', border: '#1e3a73', input: '#2c5099', primary: '#5cb0ff', primaryDark: '#3b95f5', fill: '29 78 216', from: '#2563eb', to: '#06b6d4', glow: ['37, 99, 235', '6, 182, 212', '99, 102, 241'] }),
  D('graphite', 'Graphite', '🪨', 'Neutral charcoal, razor-sharp corners and one orange highlight: focused and quiet', { radius: '0.25rem', font: 'sans', tex: 'none',
    bg: '#0e0e10', card: '#18181b', raised: '#222226', muted: '#1f1f23', border: '#3a3a40', input: '#52525b', primary: '#ff9a3c', primaryDark: '#f97316', fill: '194 65 12', from: '#f97316', to: '#facc15', glow: ['249, 115, 22', '113, 113, 122', '250, 204, 21'] }),
  D('terminal', 'Terminal', '🖥️', 'Phosphor green on black in a monospaced face, square and technical', { radius: '0rem', font: 'mono', tex: 'lines',
    bg: '#000a03', card: '#031409', raised: '#06200f', muted: '#05190c', border: '#0f5a2a', input: '#16883f', primary: '#39ff7a', primaryDark: '#22e266', fill: '21 128 61', from: '#16a34a', to: '#065f46', glow: ['34, 197, 94', '16, 185, 129', '5, 150, 105'] }),
  D('amber-desk', 'Amber Desk', '🟧', 'Black glass with amber type, like a classic data terminal', { radius: '0.375rem', font: 'mono', tex: 'grid',
    bg: '#0b0700', card: '#161000', raised: '#211700', muted: '#1c1300', border: '#5c3f00', input: '#8a5d00', primary: '#ffb020', primaryDark: '#f59e0b', fill: '146 85 0', from: '#d97706', to: '#b45309', glow: ['245, 158, 11', '217, 119, 6', '180, 83, 9'] }),
  D('royal-violet', 'Royal Violet', '🔮', 'Rich purple depth, very round and soft', { radius: '1.5rem', font: 'display', tex: 'dots',
    bg: '#0d0620', card: '#190c38', raised: '#241250', muted: '#1f0f46', border: '#4a2a94', input: '#6a3fd0', primary: '#c39bff', primaryDark: '#a974ff', fill: '109 40 217', from: '#8b5cf6', to: '#ec4899', glow: ['139, 92, 246', '236, 72, 153', '168, 85, 247'] }),
  D('crimson', 'Crimson', '🟥', 'Black and deep red with a steel-grey counter-tone: serious and urgent', { radius: '0.5rem', font: 'display', tex: 'lines',
    bg: '#0e0506', card: '#1d0b0d', raised: '#2a1114', muted: '#240e11', border: '#6a1f26', input: '#9a2b35', primary: '#ff6b6b', primaryDark: '#ef4444', fill: '185 28 28', from: '#dc2626', to: '#475569', glow: ['220, 38, 38', '100, 116, 139', '251, 113, 133'] }),
  D('deep-ocean', 'Deep Ocean', '🌊', 'Teal-blue, not black: a lighter, calmer dark with aqua highlights', { radius: '1.25rem', font: 'sans', tex: 'none',
    bg: '#06353f', card: '#0a4753', raised: '#0e5b69', muted: '#0c505c', border: '#1b8296', input: '#2ba3b8', primary: '#6ff2e0', primaryDark: '#2dd4bf', fill: '15 118 110', from: '#14b8a6', to: '#0ea5e9', glow: ['45, 212, 191', '14, 165, 233', '103, 232, 249'] }),
  L('nordic-frost', 'Nordic Frost', '🧊', 'Pale glacier blue, airy and crisp', { radius: '0.75rem', font: 'sans', tex: 'grid', gray: COOL,
    bg: '#e7f2fc', card: '#ffffff', raised: '#ffffff', muted: '#dcebf8', border: '#b2d2ec', input: '#7fb2dc', primary: '#0b62b8', primaryDark: '#084b91', fill: '11 98 184', from: '#0ea5e9', to: '#4f46e5', glow: ['14, 165, 233', '79, 70, 229', '125, 211, 252'] }),
  L('ivory-ledger', 'Ivory Ledger', '📒', 'Warm cream paper with ink-brown text, like an accountant\'s ledger', { radius: '0.375rem', font: 'display', tex: 'lines', gray: WARM,
    bg: '#f6ecd6', card: '#fffbf1', raised: '#fffdf7', muted: '#f1e4c6', border: '#d9c28f', input: '#b99a55', primary: '#8a4b00', primaryDark: '#6b3a00', fill: '138 75 0', from: '#b45309', to: '#78350f', glow: ['180, 83, 9', '217, 119, 6', '161, 98, 7'] }),
  L('rose-quartz', 'Rose Quartz', '🌸', 'Soft blush pink with plum text, rounded and gentle', { radius: '1.5rem', font: 'display', tex: 'dots', gray: ROSE,
    bg: '#ffe9f2', card: '#ffffff', raised: '#ffffff', muted: '#ffdceb', border: '#f3b1cd', input: '#e27fad', primary: '#b8135e', primaryDark: '#93104b', fill: '184 19 94', from: '#ec4899', to: '#a855f7', glow: ['236, 72, 153', '168, 85, 247', '251, 146, 180'] }),
  L('high-contrast', 'High Contrast', '◐', 'Pure black and white with a yellow focus colour for maximum legibility', { radius: '0.125rem', font: 'sans', tex: 'none',
    bg: '#ffffff', card: '#ffffff', raised: '#ffffff', muted: '#efefef', border: '#000000', input: '#000000', primary: '#0000d6', primaryDark: '#00009e', fill: '0 0 214', from: '#0000d6', to: '#000000', glow: ['0, 0, 214', '0, 0, 0', '0, 0, 0'],
    gray: ['#ffffff', '#f2f2f2', '#dddddd', '#bbbbbb', '#2b2b2b', '#1f1f1f', '#141414', '#0a0a0a', '#050505', '#000000'] }),
]
// How each theme is SHAPED (colour alone does not change the feel): section pills, cards, nav highlight, primary buttons, spacing, heading case.
export interface SkinUi { pill: 'gradient' | 'solid' | 'outline' | 'soft' | 'rule' | 'block'; card: 'glow' | 'flat' | 'rim' | 'paper' | 'float'; nav: 'fill' | 'bar' | 'outline'; btn: 'gradient' | 'solid' | 'outline' | 'pill'; pad: string; caps: boolean }
export const SKIN_UI: Record<string, SkinUi> = {
  'midnight-navy': { pill: 'gradient', card: 'glow',  nav: 'fill',    btn: 'gradient', pad: '1.25rem', caps: false },
  'graphite':      { pill: 'solid',    card: 'flat',  nav: 'bar',     btn: 'solid',    pad: '1rem',    caps: true  },
  'terminal':      { pill: 'outline',  card: 'rim',   nav: 'outline', btn: 'outline',  pad: '.8rem',   caps: true  },
  'amber-desk':    { pill: 'solid',    card: 'rim',   nav: 'outline', btn: 'solid',    pad: '.9rem',   caps: true  },
  'royal-violet':  { pill: 'soft',     card: 'float', nav: 'fill',    btn: 'pill',     pad: '1.6rem',  caps: false },
  'crimson':       { pill: 'solid',    card: 'paper', nav: 'bar',     btn: 'solid',    pad: '1.1rem',  caps: true  },
  'deep-ocean':    { pill: 'soft',     card: 'float', nav: 'fill',    btn: 'pill',     pad: '1.5rem',  caps: false },
  'nordic-frost':  { pill: 'outline',  card: 'flat',  nav: 'bar',     btn: 'gradient', pad: '1.3rem',  caps: false },
  'ivory-ledger':  { pill: 'rule',     card: 'paper', nav: 'bar',     btn: 'solid',    pad: '1.2rem',  caps: false },
  'rose-quartz':   { pill: 'soft',     card: 'float', nav: 'fill',    btn: 'pill',     pad: '1.7rem',  caps: false },
  'high-contrast': { pill: 'block',    card: 'rim',   nav: 'outline', btn: 'solid',    pad: '1.25rem', caps: false },
}
export const skinUi = (id: string | undefined): SkinUi | undefined => (id ? SKIN_UI[id] : undefined)
export const skinById = (id: string | undefined) => SKINS.find((s) => s.id === id)

// ---- every theme in BOTH modes -------------------------------------------------------------------------------------------
// Each skin above is hand-tuned for one mode. Its opposite mode is derived from the same hue family so every theme can be
// used light or dark (the Auto / Light / Dark switch applies to all of them).
function hexHsl(h: string): [number, number, number] {
  const n = parseInt(h.slice(1), 16); const r = ((n >> 16) & 255) / 255, g = ((n >> 8) & 255) / 255, b = (n & 255) / 255
  const mx = Math.max(r, g, b), mn = Math.min(r, g, b), l = (mx + mn) / 2, d = mx - mn
  if (!d) return [0, 0, l * 100]
  const s = d / (1 - Math.abs(2 * l - 1))
  const hue = mx === r ? ((g - b) / d + (g < b ? 6 : 0)) : mx === g ? (b - r) / d + 2 : (r - g) / d + 4
  return [hue * 60, s * 100, l * 100]
}
function hsl(h: number, s: number, l: number): string {
  s = Math.min(100, Math.max(0, s)) / 100; l = Math.min(100, Math.max(0, l)) / 100
  const k = (n: number) => (n + h / 30) % 12, a = s * Math.min(l, 1 - l)
  const f = (n: number) => Math.round(255 * (l - a * Math.max(-1, Math.min(k(n) - 3, Math.min(9 - k(n), 1)))))
  return `#${[f(0), f(8), f(4)].map((x) => x.toString(16).padStart(2, '0')).join('')}`
}
const variantCache = new Map<string, Skin>()
/** The skin as it looks in the requested mode (the skin itself when that is its native mode). */
export function skinVariant(s: Skin, dark: boolean): Skin {
  if (s.dark === dark) return s
  const key = `${s.id}:${dark}`; const hit = variantCache.get(key); if (hit) return hit
  const [bh, bs] = hexHsl(s.dark ? s.card : s.bg)
  const [ph] = hexHsl(s.from)
  const hue = bs > 12 ? bh : ph, sat = Math.min(bs, 55)
  let v: Skin
  if (dark) {   // light skin -> dark
    const [, , pl] = hexHsl(s.from)
    v = { ...s, dark: true, gray: undefined,
      bg: hsl(hue, sat * 0.9, 6), card: hsl(hue, sat * 0.8, 11), raised: hsl(hue, sat * 0.8, 16), muted: hsl(hue, sat * 0.75, 14),
      border: hsl(hue, sat * 0.7, 28), input: hsl(hue, sat * 0.7, 40),
      primary: hsl(hexHsl(s.from)[0], Math.max(70, hexHsl(s.from)[1]), Math.max(66, pl + 18)), primaryDark: hsl(hexHsl(s.from)[0], 80, 58) }
  } else {      // dark skin -> light
    const [fh, fs] = hexHsl(s.fill.split(' ').reduce((acc, x) => acc + (+x).toString(16).padStart(2, '0'), '#'))
    v = { ...s, dark: false, gray: undefined,
      bg: hsl(hue, sat * 0.9, 94), card: '#ffffff', raised: '#ffffff', muted: hsl(hue, sat * 0.8, 90),
      border: hsl(hue, sat * 0.7, 78), input: hsl(hue, sat * 0.6, 62),
      primary: hsl(fh, Math.max(fs, 60), 36), primaryDark: hsl(fh, Math.max(fs, 60), 28) }
  }
  variantCache.set(key, v); return v
}

const FONTS = { sans: '"Manrope Variable", Inter, system-ui, sans-serif', display: '"Sora Variable", "Manrope Variable", sans-serif', mono: '"JetBrains Mono Variable", ui-monospace, Menlo, Consolas, monospace' }
const rgba = (t: string, a: number) => `rgba(${t},${a})`
function css(s: Skin, mode: 'dark' | 'light') {
  const v = [
    `--background:${s.bg}`, `--page-bg:${s.bg}`, `--card:${s.card}`, `--surface:${hexRgb(s.card)}`, `--surface-raised:${hexRgb(s.raised)}`, `--glass:${hexRgb(s.card)}`,
    `--muted:${s.muted}`, `--border:${s.border}`, `--input:${s.input}`,
    `--primary:${s.primary}`, `--primary-dark:${s.primaryDark}`, `--ring:${s.primary}`, `--fill-primary:${s.fill}`, `--primary-foreground:${s.dark ? '#0b0f14' : '#ffffff'}`,
    `--accent-from:${s.from}`, `--accent-to:${s.to}`,
    `--page-glow-1:${rgba(s.glow[0], s.dark ? 0.26 : 0.2)}`, `--page-glow-2:${rgba(s.glow[1], s.dark ? 0.16 : 0.14)}`, `--page-glow-3:${rgba(s.glow[2], s.dark ? 0.14 : 0.16)}`,
    `--dot:${rgba(s.glow[0], 0.14)}`,
    `--skin-radius:${s.radius}`, `--card-pad:${SKIN_UI[s.id]?.pad ?? '1.25rem'}`, `--skin-caps:${SKIN_UI[s.id]?.caps ? 'uppercase' : 'none'}`, `--skin-font:${FONTS[s.font]}`,
    ...(s.gray ? s.gray.map((g, i) => `--gray-${[50, 100, 200, 300, 400, 500, 600, 700, 800, 900][i]}:${g}`) : []),
  ]
  return `html[data-skin="${s.id}"][data-skin-mode="${mode}"]{${v.join(';')}}`
}
function hexRgb(h: string) { const n = parseInt(h.slice(1), 16); return `${(n >> 16) & 255} ${(n >> 8) & 255} ${n & 255}` }

export function installSkinStyles() {
  if (typeof document === 'undefined' || document.getElementById('skins-style')) return
  const el = document.createElement('style'); el.id = 'skins-style'; el.textContent = SKINS.flatMap((s) => [css(skinVariant(s, true), 'dark'), css(skinVariant(s, false), 'light')]).join('\n'); document.head.appendChild(el)
}
