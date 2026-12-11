// A compact client for the Guacamole protocol (the protocol guacd speaks), for Windows (RDP) and VNC desktops in the browser.
// The backend tunnels it over a WebSocket and sets every connection parameter; this side only draws and sends input.
// Drawing runs in order through one task queue (image decoding is asynchronous), and each `sync` is acknowledged once the
// frame is on screen, which is how guacd paces itself to the browser.

type Task = () => void | Promise<void>
type Mask = number

export function encode(...args: (string | number)[]): string {
  return args.map((a) => { const s = String(a); return `${[...s].length}.${s}` }).join(',') + ';'
}

/** Incremental parser: elements are LENGTH.VALUE where LENGTH counts Unicode code points. */
export class Parser {
  private buf = ''
  feed(text: string, on: (op: string, args: string[]) => void) {
    this.buf += text
    let start = 0
    for (;;) {
      const elems: string[] = []
      let pos = start, done = false
      for (;;) {
        const dot = this.buf.indexOf('.', pos)
        if (dot < 0) break
        const n = Number(this.buf.slice(pos, dot))
        if (!Number.isFinite(n)) throw new Error('bad instruction')
        // n counts code points: walk forward n code points
        let end = dot + 1, count = 0
        while (count < n && end < this.buf.length) { const c = this.buf.charCodeAt(end); end += c >= 0xd800 && c <= 0xdbff ? 2 : 1; count++ }
        if (count < n || end >= this.buf.length) break
        elems.push(this.buf.slice(dot + 1, end))
        const term = this.buf[end]
        pos = end + 1
        if (term === ';') { done = true; break }
        if (term !== ',') throw new Error('bad separator')
      }
      if (!done) break
      on(elems[0], elems.slice(1))
      start = pos
    }
    this.buf = this.buf.slice(start)
  }
}

const OPS: Record<number, GlobalCompositeOperation> = {
  0x2: 'destination-out', 0x6: 'source-atop', 0xA: 'xor', 0xB: 'destination-over', 0xE: 'source-over', 0xF: 'lighter',
  0x1: 'destination-in', 0x4: 'source-in', 0x8: 'source-out', 0x9: 'destination-atop', 0xC: 'source-over',
}

interface Layer { canvas: HTMLCanvasElement; ctx: CanvasRenderingContext2D; path: Path2D | null; x: number; y: number; z: number; parent: number; visible: boolean }

export interface GuacEvents {
  onSize?: (w: number, h: number) => void
  onError?: (message: string, code: number) => void
  onClipboard?: (text: string) => void
  onState?: (state: 'connecting' | 'connected' | 'closed') => void
  onName?: (name: string) => void
  onFrame?: () => void
}

/** The remote screen: layer 0 is the visible canvas; positive layers are visible overlays; negative ones are off-screen buffers. */
export class Display {
  root: HTMLDivElement
  layers = new Map<number, Layer>()
  width = 0
  height = 0
  constructor(public onCursor: (css: string) => void) {
    this.root = document.createElement('div')
    this.root.style.position = 'relative'
    this.layer(0)
  }
  layer(id: number): Layer {
    let l = this.layers.get(id)
    if (l) return l
    const canvas = document.createElement('canvas')
    canvas.width = 0; canvas.height = 0
    const ctx = canvas.getContext('2d', { alpha: id !== 0 })!
    ctx.imageSmoothingEnabled = false
    l = { canvas, ctx, path: null, x: 0, y: 0, z: 0, parent: 0, visible: id >= 0 }
    if (id >= 0) {
      canvas.style.position = 'absolute'; canvas.style.left = '0'; canvas.style.top = '0'
      if (id > 0) canvas.style.pointerEvents = 'none'
      this.root.appendChild(canvas)
    }
    this.layers.set(id, l)
    return l
  }
  resize(id: number, w: number, h: number) {
    const l = this.layer(id)
    if (l.canvas.width === w && l.canvas.height === h) return
    let keep: HTMLCanvasElement | null = null
    if (l.canvas.width && l.canvas.height) { keep = document.createElement('canvas'); keep.width = l.canvas.width; keep.height = l.canvas.height; keep.getContext('2d')!.drawImage(l.canvas, 0, 0) }
    l.canvas.width = w; l.canvas.height = h
    l.ctx.imageSmoothingEnabled = false
    if (keep) l.ctx.drawImage(keep, 0, 0)
    if (id === 0) { this.width = w; this.height = h; this.root.style.width = `${w}px`; this.root.style.height = `${h}px` }
  }
  place(id: number) {
    const l = this.layer(id)
    let x = l.x, y = l.y, p = l.parent, guard = 0
    while (p > 0 && guard++ < 16) { const pl = this.layer(p); x += pl.x; y += pl.y; p = pl.parent }
    l.canvas.style.transform = `translate(${x}px, ${y}px)`
    l.canvas.style.zIndex = String(l.z)
  }
  draw(id: number, mask: Mask, x: number, y: number, src: CanvasImageSource, sx = 0, sy = 0, w?: number, h?: number) {
    const l = this.layer(id)
    const sw = w ?? (src as { width: number }).width, sh = h ?? (src as { height: number }).height
    if (mask === 0xC) l.ctx.clearRect(x, y, sw, sh)               // SRC: replace, including transparency
    l.ctx.globalCompositeOperation = OPS[mask] ?? 'source-over'
    l.ctx.drawImage(src, sx, sy, sw, sh, x, y, sw, sh)
    l.ctx.globalCompositeOperation = 'source-over'
  }
  path(id: number): Path2D { const l = this.layer(id); if (!l.path) l.path = new Path2D(); return l.path }
  fill(id: number, mask: Mask, r: number, g: number, b: number, a: number) {
    const l = this.layer(id)
    if (!l.path) return
    l.ctx.globalCompositeOperation = OPS[mask] ?? 'source-over'
    if (mask === 0xC) { l.ctx.save(); l.ctx.clip(l.path); l.ctx.clearRect(0, 0, l.canvas.width, l.canvas.height); l.ctx.restore() }
    l.ctx.fillStyle = `rgba(${r},${g},${b},${a / 255})`
    l.ctx.fill(l.path)
    l.ctx.globalCompositeOperation = 'source-over'
    l.path = null
  }
  cursor(hx: number, hy: number, src: number, sx: number, sy: number, w: number, h: number) {
    if (!w || !h) { this.onCursor('none'); return }
    const c = document.createElement('canvas'); c.width = w; c.height = h
    c.getContext('2d')!.drawImage(this.layer(src).canvas, sx, sy, w, h, 0, 0, w, h)
    this.onCursor(`url(${c.toDataURL()}) ${hx} ${hy}, auto`)
  }
  dispose(id: number) { const l = this.layers.get(id); if (l && id !== 0) { l.canvas.remove(); this.layers.delete(id) } }
}

function b64bytes(b64: string): Uint8Array {
  const bin = atob(b64)
  const out = new Uint8Array(bin.length)
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i)
  return out
}

export class GuacClient {
  display: Display
  private parser = new Parser()
  private queue: Task[] = []
  private running = false
  private streams = new Map<string, { parts: string[]; done: (data: Uint8Array) => void }>()
  private acks = new Map<string, (ok: boolean, msg: string) => void>()
  private nextStream = 1
  private alive = 0
  closed = false

  constructor(private ws: WebSocket, private ev: GuacEvents, onCursor: (css: string) => void) {
    this.display = new Display(onCursor)
    ws.onmessage = (m) => { if (typeof m.data === 'string') this.receive(m.data) }
    ws.onclose = () => { this.closed = true; window.clearInterval(this.alive); ev.onState?.('closed') }
    ws.onopen = () => ev.onState?.('connecting')
    this.alive = window.setInterval(() => this.send('nop'), 5000)    // keeps proxies from closing an idle session
  }

  send(...args: (string | number)[]) { if (this.ws.readyState === WebSocket.OPEN) this.ws.send(encode(...args)) }
  close() { this.send('disconnect'); window.clearInterval(this.alive); try { this.ws.close() } catch { /* already closed */ } }

  private enqueue(t: Task) { this.queue.push(t); if (!this.running) void this.run() }
  private async run() {
    this.running = true
    while (this.queue.length) {
      const t = this.queue.shift()!
      try { await t() } catch { /* a bad image must not stop the session */ }
    }
    this.running = false
  }

  private receive(text: string) {
    try { this.parser.feed(text, (op, a) => this.handle(op, a)) } catch (e) { this.ev.onError?.(`Protocol error: ${(e as Error).message}`, 0) }
  }

  private stream(id: string): Promise<Uint8Array> {
    return new Promise((resolve) => this.streams.set(id, { parts: [], done: resolve }))
  }

  private handle(op: string, a: string[]) {
    const d = this.display
    const n = (i: number) => Number(a[i])
    switch (op) {
      case 'ready': this.ev.onState?.('connected'); break
      case 'size': { const id = n(0), w = n(1), h = n(2); this.enqueue(() => { d.resize(id, w, h); if (id === 0) this.ev.onSize?.(w, h) }); break }
      case 'img': {
        const sid = a[0], mask = n(1), layer = n(2), mime = a[3], x = n(4), y = n(5)
        const data = this.stream(sid)
        this.enqueue(async () => {
          const bytes = await data
          const bmp = await createImageBitmap(new Blob([bytes as BlobPart], { type: mime }))
          d.draw(layer, mask, x, y, bmp)
          bmp.close()
        })
        break
      }
      case 'blob': { const s = this.streams.get(a[0]); if (s) s.parts.push(a[1]); break }
      case 'end': {
        const s = this.streams.get(a[0])
        if (s) { this.streams.delete(a[0]); s.done(b64bytes(s.parts.join(''))) }
        break
      }
      case 'clipboard': {
        const data = this.stream(a[0]), mime = a[1]
        void data.then((b) => { if (mime.startsWith('text/')) this.ev.onClipboard?.(new TextDecoder().decode(b)) })
        break
      }
      case 'copy': {
        const [src, sx, sy, w, h, mask, dst, dx, dy] = a.map(Number)
        this.enqueue(() => d.draw(dst, mask, dx, dy, d.layer(src).canvas, sx, sy, w, h))
        break
      }
      case 'transfer': {
        const [src, sx, sy, w, h, fn, dst, dx, dy] = a.map(Number)
        if (fn === 3 || fn === 12) this.enqueue(() => d.draw(dst, 0xC, dx, dy, d.layer(src).canvas, sx, sy, w, h))
        break
      }
      case 'rect': { const [l, x, y, w, h] = a.map(Number); this.enqueue(() => d.path(l).rect(x, y, w, h)); break }
      case 'start': { const [l, x, y] = a.map(Number); this.enqueue(() => d.path(l).moveTo(x, y)); break }
      case 'line': { const [l, x, y] = a.map(Number); this.enqueue(() => d.path(l).lineTo(x, y)); break }
      case 'close': { const l = n(0); this.enqueue(() => d.path(l).closePath()); break }
      case 'arc': { const [l, x, y, r, s, e, neg] = a.map(Number); this.enqueue(() => d.path(l).arc(x, y, r, s, e, !!neg)); break }
      case 'curve': { const [l, c1x, c1y, c2x, c2y, x, y] = a.map(Number); this.enqueue(() => d.path(l).bezierCurveTo(c1x, c1y, c2x, c2y, x, y)); break }
      case 'cfill': { const [mask, l, r, g, b, al] = a.map(Number); this.enqueue(() => d.fill(l, mask, r, g, b, al)); break }
      case 'cursor': { const [hx, hy, src, sx, sy, w, h] = a.map(Number); this.enqueue(() => d.cursor(hx, hy, src, sx, sy, w, h)); break }
      case 'move': {
        const [l, p, x, y, z] = a.map(Number)
        this.enqueue(() => { const L = d.layer(l); L.parent = p; L.x = x; L.y = y; L.z = z; d.place(l) })
        break
      }
      case 'shade': { const [l, al] = a.map(Number); this.enqueue(() => { d.layer(l).canvas.style.opacity = String(al / 255) }); break }
      case 'dispose': { const l = n(0); this.enqueue(() => d.dispose(l)); break }
      case 'sync': {
        const ts = a[0]
        this.enqueue(() => { this.send('sync', ts); this.ev.onFrame?.() })
        break
      }
      case 'ack': { const cb = this.acks.get(a[0]); if (cb) { this.acks.delete(a[0]); cb(a[2] === '0', a[1]) } break }
      case 'name': this.ev.onName?.(a[0]); break
      case 'error': this.ev.onError?.(a[0], n(1)); break
      case 'required': this.ev.onError?.(`The server asks for ${a.join(', ')}, which is not stored for it. An administrator must add it to the server.`, 0); break
      case 'disconnect': this.ev.onState?.('closed'); break
      case 'audio': case 'video': this.send('ack', a[0], 'Not supported', 0x0100); break
      default: break   // nop, mouse (remote pointer), filesystem, body, push/pop/clip/identity/transform: not needed for RDP / VNC desktops
    }
  }

  // ---- input -----------------------------------------------------------------------------------------------------------------
  key(keysym: number, pressed: boolean) { this.send('key', keysym, pressed ? 1 : 0) }
  mouse(x: number, y: number, mask: number) { this.send('mouse', Math.round(x), Math.round(y), mask) }
  size(w: number, h: number, dpi = 96) { this.send('size', Math.round(w), Math.round(h), dpi) }

  clipboard(text: string) {
    const id = String(this.nextStream++)
    this.send('clipboard', id, 'text/plain')
    const bytes = new TextEncoder().encode(text)
    for (let i = 0; i < bytes.length; i += 4500) this.send('blob', id, btoa(String.fromCharCode(...bytes.subarray(i, i + 4500))))
    this.send('end', id)
  }

  private waitAck(id: string): Promise<void> {
    return new Promise((resolve, reject) => {
      const t = window.setTimeout(() => { this.acks.delete(id); reject(new Error('no answer from the desktop')) }, 30000)
      this.acks.set(id, (ok, msg) => { window.clearTimeout(t); if (ok) resolve(); else reject(new Error(msg || 'refused')) })
    })
  }

  /** Upload a file to the session's transfer drive ("Market Simulator" drive inside Windows). */
  async upload(file: File, progress: (sent: number) => void) {
    const id = String(this.nextStream++)
    this.send('file', id, file.type || 'application/octet-stream', file.name)
    await this.waitAck(id)
    const CHUNK = 6048                                            // keeps each blob under guacd's instruction limit
    let sent = 0
    while (sent < file.size) {
      const buf = new Uint8Array(await file.slice(sent, sent + CHUNK).arrayBuffer())
      let s = ''
      for (let i = 0; i < buf.length; i++) s += String.fromCharCode(buf[i])
      this.send('blob', id, btoa(s))
      await this.waitAck(id)
      sent += buf.length
      progress(sent)
      if (this.closed) throw new Error('the session closed')
    }
    this.send('end', id)
  }
}

// ---- keyboard: KeyboardEvent -> X11 keysym ------------------------------------------------------------------------------------
const SPECIAL: Record<string, number> = {
  Backspace: 0xff08, Tab: 0xff09, Enter: 0xff0d, Escape: 0xff1b, Delete: 0xffff, Home: 0xff50, ArrowLeft: 0xff51, ArrowUp: 0xff52,
  ArrowRight: 0xff53, ArrowDown: 0xff54, PageUp: 0xff55, PageDown: 0xff56, End: 0xff57, Insert: 0xff63, Pause: 0xff13, ScrollLock: 0xff14,
  PrintScreen: 0xff61, ContextMenu: 0xff67, NumLock: 0xff7f, CapsLock: 0xffe5, F1: 0xffbe, F2: 0xffbf, F3: 0xffc0, F4: 0xffc1, F5: 0xffc2,
  F6: 0xffc3, F7: 0xffc4, F8: 0xffc5, F9: 0xffc6, F10: 0xffc7, F11: 0xffc8, F12: 0xffc9,
}
const BY_CODE: Record<string, number> = {
  ShiftLeft: 0xffe1, ShiftRight: 0xffe2, ControlLeft: 0xffe3, ControlRight: 0xffe4, AltLeft: 0xffe9, AltRight: 0xffea,
  MetaLeft: 0xffeb, MetaRight: 0xffec, OSLeft: 0xffeb, OSRight: 0xffec,
}
export function keysym(e: KeyboardEvent): number | null {
  if (BY_CODE[e.code]) return BY_CODE[e.code]
  if (SPECIAL[e.key]) return SPECIAL[e.key]
  if (e.key === 'AltGraph') return 0xfe03
  if ([...e.key].length === 1) {
    const cp = e.key.codePointAt(0)!
    return cp < 0x100 ? cp : 0x01000000 | cp
  }
  return null
}
export const KEY = { ctrl: 0xffe3, alt: 0xffe9, del: 0xffff, win: 0xffeb, tab: 0xff09, esc: 0xff1b }
