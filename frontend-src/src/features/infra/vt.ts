// The terminal's screen model: a small VT100/xterm interpreter (cursor addressing, erase, scroll regions, insert/delete,
// 16/256/true colours, alternate screen, scrollback) and the key map. Pure: no DOM, tested by scripts/check-terminal.mjs.
export interface Cell { ch: string; fg: number; bg: number; at: number }   // fg/bg: -1 default, 0-255 palette, >=256 => 0xRRGGBB + 256
export const BOLD = 1, UNDER = 2, INV = 4
const blank = (bg = -1): Cell => ({ ch: ' ', fg: -1, bg, at: 0 })
const BASE16 = ['#1e1e1e', '#e5534b', '#57ab5a', '#c69026', '#539bf5', '#b083f0', '#39c5cf', '#d0d7de', '#636e7b', '#ff7b72', '#7ee787', '#f2cc60', '#79c0ff', '#d2a8ff', '#56d4dd', '#ffffff']
export function color(c: number, def: string): string {
  if (c < 0) return def
  if (c >= 256) return `#${(c - 256).toString(16).padStart(6, '0')}`
  if (c < 16) return BASE16[c]
  if (c < 232) { const n = c - 16, v = [0, 95, 135, 175, 215, 255]; return `rgb(${v[Math.floor(n / 36)]},${v[Math.floor(n / 6) % 6]},${v[n % 6]})` }
  const g = 8 + (c - 232) * 10
  return `rgb(${g},${g},${g})`
}

export class Screen {
  cols: number; rows: number
  main: Cell[][]; alt: Cell[][] | null = null
  scrollback: Cell[][] = []
  x = 0; y = 0; saved = { x: 0, y: 0 }
  top = 0; bottom: number
  fg = -1; bg = -1; at = 0
  cursor = true
  appKeys = false
  private st: 'n' | 'esc' | 'csi' | 'osc' | 'cs' = 'n'
  private buf = ''
  constructor(cols: number, rows: number) {
    this.cols = cols; this.rows = rows; this.bottom = rows - 1
    this.main = Array.from({ length: rows }, () => this.line())
  }
  get lines() { return this.alt ?? this.main }
  line(): Cell[] { return Array.from({ length: this.cols }, () => blank(this.bg)) }
  resize(cols: number, rows: number) {
    let shift = 0
    const fit = (scr: Cell[][], own: boolean) => {
      const out = scr.map((l) => (l.length >= cols ? l.slice(0, cols) : [...l, ...Array.from({ length: cols - l.length }, () => blank())]))
      while (out.length > rows) {
        // shrinking: drop empty lines below the cursor first, then move the top lines into the scrollback
        if (out.length - 1 > this.y && out[out.length - 1].every((c) => c.ch === ' ')) { out.pop(); continue }
        const l = out.shift()!
        if (own) { shift++; if (scr === this.main) this.scrollback.push(l) }
      }
      while (out.length < rows) out.push(Array.from({ length: cols }, () => blank()))
      return out
    }
    const active = this.alt ? 'alt' : 'main'
    this.main = fit(this.main, active === 'main')
    if (this.alt) this.alt = fit(this.alt, true)
    this.cols = cols; this.rows = rows
    this.y = Math.max(0, Math.min(rows - 1, this.y - shift)); this.x = Math.min(this.x, cols - 1)
    this.top = 0; this.bottom = rows - 1
  }
  private scrollUp(n = 1) {
    const L = this.lines
    for (let i = 0; i < n; i++) {
      const gone = L.splice(this.top, 1)[0]
      L.splice(this.bottom, 0, this.line())
      if (!this.alt && this.top === 0) { this.scrollback.push(gone); if (this.scrollback.length > 3000) this.scrollback.shift() }
    }
  }
  private scrollDown(n = 1) {
    const L = this.lines
    for (let i = 0; i < n; i++) { L.splice(this.bottom, 1); L.splice(this.top, 0, this.line()) }
  }
  private put(ch: string) {
    if (this.x >= this.cols) { this.x = 0; this.lf() }
    this.lines[this.y][this.x] = { ch, fg: this.fg, bg: this.bg, at: this.at }
    this.x++
  }
  private lf() { if (this.y === this.bottom) this.scrollUp(); else if (this.y < this.rows - 1) this.y++ }
  write(s: string) {
    for (const ch of s) {
      const c = ch.charCodeAt(0)
      if (this.st === 'n') {
        if (c === 27) { this.st = 'esc'; continue }
        if (c === 10 || c === 11 || c === 12) this.lf()
        else if (c === 13) this.x = 0
        else if (c === 8) this.x = Math.max(0, Math.min(this.x, this.cols - 1) - 1)
        else if (c === 9) this.x = Math.min(this.cols - 1, (Math.floor(this.x / 8) + 1) * 8)
        else if (c >= 32 && c !== 127) this.put(ch)
      } else if (this.st === 'esc') {
        this.st = 'n'
        if (ch === '[') { this.st = 'csi'; this.buf = '' }
        else if (ch === ']') { this.st = 'osc'; this.buf = '' }
        else if (ch === '(' || ch === ')') this.st = 'cs'
        else if (ch === '7') this.saved = { x: this.x, y: this.y }
        else if (ch === '8') { this.x = this.saved.x; this.y = this.saved.y }
        else if (ch === 'M') { if (this.y === this.top) this.scrollDown(); else this.y = Math.max(0, this.y - 1) }
        else if (ch === 'D') this.lf()
        else if (ch === 'E') { this.x = 0; this.lf() }
        else if (ch === 'c') { const n = new Screen(this.cols, this.rows); Object.assign(this, n) }
      } else if (this.st === 'cs') this.st = 'n'
      else if (this.st === 'osc') { if (c === 7 || (c === 92 && this.buf.endsWith('\x1b'))) this.st = 'n'; else this.buf += ch }
      else if (this.st === 'csi') {
        if (c >= 0x40 && c <= 0x7e) { this.st = 'n'; this.csi(this.buf, ch) } else this.buf += ch
      }
    }
  }
  private csi(raw: string, f: string) {
    const priv = raw.startsWith('?')
    const ps = (priv ? raw.slice(1) : raw).split(';').map((v) => (v === '' ? NaN : parseInt(v, 10)))
    const p = (i: number, d = 1) => (Number.isNaN(ps[i]) || ps[i] === undefined ? d : ps[i])
    const L = this.lines
    const clamp = () => { this.x = Math.max(0, Math.min(this.cols - 1, this.x)); this.y = Math.max(0, Math.min(this.rows - 1, this.y)) }
    switch (f) {
      case 'A': this.y = Math.max(this.top, this.y - p(0)); break
      case 'B': case 'e': this.y = Math.min(this.bottom, this.y + p(0)); break
      case 'C': case 'a': this.x = Math.min(this.cols - 1, this.x + p(0)); break
      case 'D': this.x = Math.max(0, Math.min(this.x, this.cols - 1) - p(0)); break
      case 'E': this.x = 0; this.y = Math.min(this.bottom, this.y + p(0)); break
      case 'F': this.x = 0; this.y = Math.max(this.top, this.y - p(0)); break
      case 'G': case '`': this.x = p(0) - 1; clamp(); break
      case 'd': this.y = p(0) - 1; clamp(); break
      case 'H': case 'f': this.y = p(0) - 1; this.x = p(1) - 1; clamp(); break
      case 'J': {
        const m = p(0, 0)
        const eraseRow = (r: number, a: number, b: number) => { for (let i = a; i < b; i++) L[r][i] = blank(this.bg) }
        if (m === 0) { eraseRow(this.y, Math.min(this.x, this.cols), this.cols); for (let r = this.y + 1; r < this.rows; r++) eraseRow(r, 0, this.cols) }
        else if (m === 1) { eraseRow(this.y, 0, Math.min(this.x + 1, this.cols)); for (let r = 0; r < this.y; r++) eraseRow(r, 0, this.cols) }
        else { for (let r = 0; r < this.rows; r++) eraseRow(r, 0, this.cols); if (m === 3) this.scrollback = [] }
        break
      }
      case 'K': {
        const m = p(0, 0)
        const [a, b] = m === 0 ? [Math.min(this.x, this.cols), this.cols] : m === 1 ? [0, Math.min(this.x + 1, this.cols)] : [0, this.cols]
        for (let i = a; i < b; i++) L[this.y][i] = blank(this.bg)
        break
      }
      case 'X': for (let i = 0; i < p(0) && this.x + i < this.cols; i++) L[this.y][this.x + i] = blank(this.bg); break
      case 'P': { const row = L[this.y]; row.splice(this.x, p(0)); while (row.length < this.cols) row.push(blank(this.bg)); break }
      case '@': { const row = L[this.y]; row.splice(this.x, 0, ...Array.from({ length: p(0) }, () => blank(this.bg))); row.length = this.cols; break }
      case 'L': if (this.y >= this.top && this.y <= this.bottom) for (let i = 0; i < p(0); i++) { L.splice(this.bottom, 1); L.splice(this.y, 0, this.line()) } break
      case 'M': if (this.y >= this.top && this.y <= this.bottom) for (let i = 0; i < p(0); i++) { L.splice(this.y, 1); L.splice(this.bottom, 0, this.line()) } break
      case 'S': this.scrollUp(p(0)); break
      case 'T': this.scrollDown(p(0)); break
      case 'r': this.top = Math.max(0, p(0) - 1); this.bottom = Math.min(this.rows - 1, p(1, this.rows) - 1); if (this.top >= this.bottom) { this.top = 0; this.bottom = this.rows - 1 } this.x = 0; this.y = 0; break
      case 's': this.saved = { x: this.x, y: this.y }; break
      case 'u': this.x = this.saved.x; this.y = this.saved.y; break
      case 'm': this.sgr(ps); break
      case 'h': case 'l': {
        const on = f === 'h'
        if (!priv) break
        for (const n of ps) {
          if (n === 25) this.cursor = on
          else if (n === 1) this.appKeys = on
          else if (n === 1049 || n === 47 || n === 1047) {
            if (on && !this.alt) { this.saved = { x: this.x, y: this.y }; this.alt = Array.from({ length: this.rows }, () => this.line()) }
            else if (!on && this.alt) { this.alt = null; this.x = this.saved.x; this.y = this.saved.y }
            this.top = 0; this.bottom = this.rows - 1
          }
        }
        break
      }
    }
  }
  private sgr(ps: number[]) {
    if (!ps.length || (ps.length === 1 && Number.isNaN(ps[0]))) ps = [0]
    for (let i = 0; i < ps.length; i++) {
      const n = Number.isNaN(ps[i]) ? 0 : ps[i]
      if (n === 0) { this.fg = -1; this.bg = -1; this.at = 0 }
      else if (n === 1) this.at |= BOLD
      else if (n === 4) this.at |= UNDER
      else if (n === 7) this.at |= INV
      else if (n === 22) this.at &= ~BOLD
      else if (n === 24) this.at &= ~UNDER
      else if (n === 27) this.at &= ~INV
      else if (n >= 30 && n <= 37) this.fg = n - 30
      else if (n === 39) this.fg = -1
      else if (n >= 40 && n <= 47) this.bg = n - 40
      else if (n === 49) this.bg = -1
      else if (n >= 90 && n <= 97) this.fg = n - 90 + 8
      else if (n >= 100 && n <= 107) this.bg = n - 100 + 8
      else if (n === 38 || n === 48) {
        let v = -1
        if (ps[i + 1] === 5) { v = ps[i + 2]; i += 2 }
        else if (ps[i + 1] === 2) { v = 256 + ((ps[i + 2] & 255) << 16) + ((ps[i + 3] & 255) << 8) + (ps[i + 4] & 255); i += 4 }
        if (n === 38) this.fg = v; else this.bg = v
      }
    }
  }
}

const KEYS: Record<string, string> = {
  Enter: '\r', Backspace: '\x7f', Tab: '\t', Escape: '\x1b', Home: '\x1b[H', End: '\x1b[F', Insert: '\x1b[2~', Delete: '\x1b[3~',
  PageUp: '\x1b[5~', PageDown: '\x1b[6~', F1: '\x1bOP', F2: '\x1bOQ', F3: '\x1bOR', F4: '\x1bOS', F5: '\x1b[15~', F6: '\x1b[17~',
  F7: '\x1b[18~', F8: '\x1b[19~', F9: '\x1b[20~', F10: '\x1b[21~', F11: '\x1b[23~', F12: '\x1b[24~',
}
export function keyToSeq(e: { key: string; ctrlKey: boolean; altKey: boolean; metaKey: boolean; shiftKey: boolean }, appKeys: boolean): string | null {
  const arrows: Record<string, string> = { ArrowUp: 'A', ArrowDown: 'B', ArrowRight: 'C', ArrowLeft: 'D' }
  if (arrows[e.key]) return (appKeys ? '\x1bO' : '\x1b[') + arrows[e.key]
  if (e.key === 'Tab' && e.shiftKey) return '\x1b[Z'
  if (KEYS[e.key]) return KEYS[e.key]
  if (e.ctrlKey && !e.altKey && e.key.length === 1) {
    const k = e.key.toLowerCase()
    if (k >= 'a' && k <= 'z') return String.fromCharCode(k.charCodeAt(0) - 96)
    if (k === '[') return '\x1b'
    if (k === '\\') return '\x1c'
    if (k === ']') return '\x1d'
    if (k === ' ' || k === '@') return '\x00'
    return null
  }
  if (e.metaKey) return null
  if (e.key.length === 1) return (e.altKey ? '\x1b' : '') + e.key
  return null
}

