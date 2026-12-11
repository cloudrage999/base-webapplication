// Fonts the user can pick in Personalise. All are bundled with the app (@fontsource-variable, served from our own origin), so they
// work offline and under the strict CSP. 'default' = whatever the app / theme ships with: no override is injected.
export interface FontChoice { id: string; label: string; stack: string; note: string; group?: string }

const SANS = 'system-ui, sans-serif'
export const UI_FONTS: FontChoice[] = [
  { id: 'default', label: 'Default', stack: '', note: 'The app\'s own typeface (Manrope) or the one the theme brings', group: 'Clean sans' },
  { id: 'inter', label: 'Inter', stack: `"Inter Variable", ${SANS}`, note: 'Neutral and very readable at small sizes', group: 'Clean sans' },
  { id: 'dm-sans', label: 'DM Sans', stack: `"DM Sans Variable", ${SANS}`, note: 'Geometric and friendly', group: 'Clean sans' },
  { id: 'source-sans', label: 'Source Sans', stack: `"Source Sans 3 Variable", ${SANS}`, note: 'Compact; fits more on screen', group: 'Clean sans' },
  { id: 'lexend', label: 'Lexend', stack: `"Lexend Variable", ${SANS}`, note: 'Designed for fast, easy reading', group: 'Clean sans' },
  { id: 'outfit', label: 'Outfit', stack: `"Outfit Variable", ${SANS}`, note: 'Round geometric shapes, crisp and modern', group: 'Clean sans' },
  { id: 'system', label: 'System font', stack: 'system-ui, -apple-system, "Segoe UI", Roboto, sans-serif', note: 'Your operating system\'s own font', group: 'Clean sans' },
  { id: 'nunito', label: 'Nunito', stack: `"Nunito Variable", ${SANS}`, note: 'Soft rounded ends: warm and calm', group: 'Soft & rounded' },
  { id: 'quicksand', label: 'Quicksand', stack: `"Quicksand Variable", ${SANS}`, note: 'Light, airy, rounded', group: 'Soft & rounded' },
  { id: 'righteous', label: 'Righteous', stack: `"Righteous", ${SANS}`, note: 'Chunky retro-futurist letters', group: 'Soft & rounded' },
  { id: 'space-grotesk', label: 'Space Grotesk', stack: `"Space Grotesk Variable", ${SANS}`, note: 'Technical with character', group: 'Bold & characterful' },
  { id: 'sora', label: 'Sora', stack: `"Sora Variable", ${SANS}`, note: 'Wide, modern display face', group: 'Bold & characterful' },
  { id: 'bricolage', label: 'Bricolage', stack: `"Bricolage Grotesque Variable", ${SANS}`, note: 'Quirky grotesque with ink-trap personality', group: 'Bold & characterful' },
  { id: 'syne', label: 'Syne', stack: `"Syne Variable", ${SANS}`, note: 'Art-gallery attitude: wide and heavy in bold', group: 'Bold & characterful' },
  { id: 'unbounded', label: 'Unbounded', stack: `"Unbounded Variable", ${SANS}`, note: 'Very wide, rounded, loud: best for headings', group: 'Bold & characterful' },
  { id: 'oswald', label: 'Oswald', stack: `"Oswald Variable", Impact, ${SANS}`, note: 'Tall and condensed: fits long labels', group: 'Bold & characterful' },
  { id: 'bebas', label: 'Bebas Neue', stack: `"Bebas Neue", Impact, ${SANS}`, note: 'Poster capitals. Headings only, it has no lower case', group: 'Bold & characterful' },
  { id: 'playfair', label: 'Playfair', stack: `"Playfair Display Variable", Georgia, serif`, note: 'High-contrast editorial serif', group: 'Serif' },
  { id: 'lora', label: 'Lora', stack: `"Lora Variable", Georgia, serif`, note: 'Warm book serif, easy to read', group: 'Serif' },
  { id: 'fraunces', label: 'Fraunces', stack: `"Fraunces Variable", Georgia, serif`, note: 'Soft, wonky old-style serif', group: 'Serif' },
  { id: 'special-elite', label: 'Typewriter', stack: `"Special Elite", "Courier New", monospace`, note: 'Worn typewriter keys', group: 'Serif' },
  { id: 'exo2', label: 'Exo 2', stack: `"Exo 2 Variable", ${SANS}`, note: 'Techy and sporty', group: 'Sci-fi & retro' },
  { id: 'orbitron', label: 'Orbitron', stack: `"Orbitron Variable", ${SANS}`, note: 'Space-age dashboard lettering', group: 'Sci-fi & retro' },
  { id: 'press-start', label: 'Pixel (8-bit)', stack: `"Press Start 2P", monospace`, note: 'Arcade pixels. Fun, and big: pair with a smaller text size', group: 'Sci-fi & retro' },
  { id: 'caveat', label: 'Handwriting', stack: `"Caveat Variable", cursive`, note: 'A quick pen note', group: 'Fun' },
  { id: 'pacifico', label: 'Pacifico', stack: `"Pacifico", cursive`, note: 'Surf-shop brush script', group: 'Fun' },
  { id: 'lobster', label: 'Lobster', stack: `"Lobster", cursive`, note: 'Bold retro script', group: 'Fun' },
]

export const NUM_FONTS: FontChoice[] = [
  { id: 'default', label: 'Default', stack: '', note: 'JetBrains Mono, tabular digits', group: 'Standard' },
  { id: 'jetbrains', label: 'JetBrains Mono', stack: '"JetBrains Mono Variable", ui-monospace, monospace', note: 'Clear 0/O and 1/l, tabular', group: 'Standard' },
  { id: 'fira', label: 'Fira Code', stack: '"Fira Code Variable", ui-monospace, monospace', note: 'Slightly rounder digits', group: 'Standard' },
  { id: 'roboto-mono', label: 'Roboto Mono', stack: '"Roboto Mono Variable", ui-monospace, monospace', note: 'Light and even', group: 'Standard' },
  { id: 'inter-tab', label: 'Inter (tabular)', stack: '"Inter Variable", system-ui, sans-serif', note: 'Proportional-looking but column-aligned digits', group: 'Standard' },
  { id: 'system-mono', label: 'System mono', stack: 'ui-monospace, SFMono-Regular, Menlo, Consolas, monospace', note: 'Your operating system\'s monospaced font', group: 'Standard' },
  { id: 'red-hat-mono', label: 'Red Hat Mono', stack: '"Red Hat Mono Variable", ui-monospace, monospace', note: 'Friendly, slightly humanist digits', group: 'Distinct' },
  { id: 'martian', label: 'Martian Mono', stack: '"Martian Mono Variable", ui-monospace, monospace', note: 'Wide and technical: every digit gets room', group: 'Distinct' },
  { id: 'azeret', label: 'Azeret Mono', stack: '"Azeret Mono Variable", ui-monospace, monospace', note: 'Geometric with a squared stance', group: 'Distinct' },
  { id: 'spline-mono', label: 'Spline Sans Mono', stack: '"Spline Sans Mono Variable", ui-monospace, monospace', note: 'Soft corners, easy on long tables', group: 'Distinct' },
  { id: 'victor', label: 'Victor Mono', stack: '"Victor Mono Variable", ui-monospace, monospace', note: 'Narrow and elegant', group: 'Distinct' },
  { id: 'space-mono', label: 'Space Mono', stack: '"Space Mono", ui-monospace, monospace', note: 'Retro-geometric, with character', group: 'Fun & retro' },
  { id: 'courier-prime', label: 'Courier Prime', stack: '"Courier Prime", "Courier New", monospace', note: 'A typewriter ledger', group: 'Fun & retro' },
  { id: 'share-tech', label: 'Share Tech Mono', stack: '"Share Tech Mono", ui-monospace, monospace', note: 'Cockpit readout', group: 'Fun & retro' },
  { id: 'vt323', label: 'Terminal (VT323)', stack: '"VT323", ui-monospace, monospace', note: 'Green-screen terminal. Small glyphs: pair with 110-120% text size', group: 'Fun & retro' },
]

/** Personalise fonts other than the default look: their CSS (@font-face rules) is fetched only when a font is chosen or previewed.
 *  Vite turns each dynamic import into its own small CSS chunk; the font files themselves still come from our own origin. */
const FONT_LOADERS: Record<string, () => Promise<unknown>> = {
  'inter': () => import('@fontsource-variable/inter'),
  'inter-tab': () => import('@fontsource-variable/inter'),
  'dm-sans': () => import('@fontsource-variable/dm-sans'),
  'source-sans': () => import('@fontsource-variable/source-sans-3'),
  'lexend': () => import('@fontsource-variable/lexend'),
  'outfit': () => import('@fontsource-variable/outfit'),
  'nunito': () => import('@fontsource-variable/nunito'),
  'quicksand': () => import('@fontsource-variable/quicksand'),
  'righteous': () => import('@fontsource/righteous'),
  'space-grotesk': () => import('@fontsource-variable/space-grotesk'),
  'bricolage': () => import('@fontsource-variable/bricolage-grotesque'),
  'syne': () => import('@fontsource-variable/syne'),
  'unbounded': () => import('@fontsource-variable/unbounded'),
  'oswald': () => import('@fontsource-variable/oswald'),
  'bebas': () => import('@fontsource/bebas-neue'),
  'playfair': () => import('@fontsource-variable/playfair-display'),
  'lora': () => import('@fontsource-variable/lora'),
  'fraunces': () => import('@fontsource-variable/fraunces'),
  'special-elite': () => import('@fontsource/special-elite'),
  'exo2': () => import('@fontsource-variable/exo-2'),
  'orbitron': () => import('@fontsource-variable/orbitron'),
  'press-start': () => import('@fontsource/press-start-2p'),
  'caveat': () => import('@fontsource-variable/caveat'),
  'pacifico': () => import('@fontsource/pacifico'),
  'lobster': () => import('@fontsource/lobster'),
  'fira': () => import('@fontsource-variable/fira-code'),
  'roboto-mono': () => import('@fontsource-variable/roboto-mono'),
  'red-hat-mono': () => import('@fontsource-variable/red-hat-mono'),
  'martian': () => import('@fontsource-variable/martian-mono'),
  'azeret': () => import('@fontsource-variable/azeret-mono'),
  'spline-mono': () => import('@fontsource-variable/spline-sans-mono'),
  'victor': () => import('@fontsource-variable/victor-mono'),
  'space-mono': () => import('@fontsource/space-mono'),
  'courier-prime': () => import('@fontsource/courier-prime'),
  'share-tech': () => import('@fontsource/share-tech-mono'),
  'vt323': () => import('@fontsource/vt323'),
}
const loaded = new Map<string, Promise<unknown>>()
/** Loads the @font-face rules of one Personalise font (no-op for the built-in ones). Never throws. */
export function ensureFont(id: string | undefined): Promise<unknown> {
  const load = id ? FONT_LOADERS[id] : undefined
  if (!load) return Promise.resolve()
  let p = loaded.get(id!)
  if (!p) { p = load().catch(() => { loaded.delete(id!) }); loaded.set(id!, p) }
  return p
}
/** Every Personalise font, for the preview buttons of the panel (called when the panel opens). */
export const loadAllFonts = () => Promise.all(Object.keys(FONT_LOADERS).map(ensureFont))

export const TEXT_SIZES = [90, 100, 110, 120] as const

/** Writes (or clears) one <style> with the user's choices. Specificity + !important beat the theme fonts on purpose. */
export function applyFonts(ui: string, head: string, num: string, size: number) {
  void ensureFont(ui); void ensureFont(head); void ensureFont(num)
  let el = document.getElementById('user-fonts') as HTMLStyleElement | null
  if (!el) { el = document.createElement('style'); el.id = 'user-fonts'; document.head.appendChild(el) }
  const u = UI_FONTS.find((f) => f.id === ui)?.stack
  const h = UI_FONTS.find((f) => f.id === head)?.stack
  const n = NUM_FONTS.find((f) => f.id === num)
  const css: string[] = []
  if (u) css.push(`html body, html button, html input, html select, html textarea, html .font-sans{font-family:${u} !important}`)
  if (h) css.push(`html h1, html h2, html h3, html h4, html .font-display, html .kpi-glow, html .text-3xl, html .text-4xl{font-family:${h} !important}`)
  if (n?.stack) css.push(`html .num, html .mono-num, html .font-mono-nums, html [class*="tabular"]{font-family:${n.stack} !important;font-variant-numeric:tabular-nums}`)
  if (size && size !== 100) css.push(`html{font-size:${size}%}`)
  el.textContent = css.join('\n')
}
