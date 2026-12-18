import { useEffect } from 'react'
import { usePersonalize } from '@/store/personalize'
import { AMBIENT_FX, CURSOR_FX, type FxName } from '@/lib/cursorFx'
import { followFullscreen } from '@/lib/fullscreenHost'

// Little animations for the picture pointers: a wand throws sparkles, the rabbit smiles, the lighter makes a flame, the cigarette keeps smoking...
// One full-screen canvas (pointer-events: none) that exists only while the chosen pointer has an effect; the animation loop runs only while particles are alive.

type Kind = 'ring' | 'star' | 'heart' | 'dot' | 'smoke' | 'fire' | 'line' | 'text' | 'smiley' | 'paw' | 'drop' | 'flake' | 'bolt' | 'slash' | 'coin' | 'beam' | 'zig' | 'bubble'
interface Pt { k: Kind; x: number; y: number; vx: number; vy: number; g: number; t0: number; life: number; s: number; grow: number; rot: number; vr: number; col: string; txt?: string; r0?: number; seed: number }
const rnd = (a: number, b: number) => a + Math.random() * (b - a)
const pick = <T,>(a: T[]) => a[Math.floor(Math.random() * a.length)]

function star(ctx: CanvasRenderingContext2D, r: number) { ctx.beginPath(); ctx.moveTo(0, -r); ctx.quadraticCurveTo(r * .14, -r * .14, r, 0); ctx.quadraticCurveTo(r * .14, r * .14, 0, r); ctx.quadraticCurveTo(-r * .14, r * .14, -r, 0); ctx.quadraticCurveTo(-r * .14, -r * .14, 0, -r); ctx.fill() }
function heart(ctx: CanvasRenderingContext2D, r: number) { ctx.beginPath(); ctx.moveTo(0, r * .9); ctx.bezierCurveTo(-r * 1.6, -r * .1, -r * .7, -r * 1.2, 0, -r * .35); ctx.bezierCurveTo(r * .7, -r * 1.2, r * 1.6, -r * .1, 0, r * .9); ctx.fill() }
function fireCol(u: number) { const h = 52 - u * 46, l = 62 - u * 18; return `hsla(${h},100%,${l}%,${Math.max(0, 0.95 - u * 0.95)})` }
function rgba(hex: string, a: number) { const n = parseInt(hex.slice(1), 16); return `rgba(${n >> 16},${(n >> 8) & 255},${n & 255},${a})` }

export function ClickFxLayer() {
  const cursor = usePersonalize((s) => s.cursor), on = usePersonalize((s) => s.clickFx), motion = usePersonalize((s) => s.motion)
  useEffect(() => {
    const fx = CURSOR_FX[cursor]
    if (!fx || on === 'off' || motion === 'off' || window.matchMedia?.('(pointer: coarse)').matches || window.matchMedia?.('(prefers-reduced-motion: reduce)').matches) return
    const cv = document.createElement('canvas'); cv.setAttribute('aria-hidden', 'true')
    cv.style.cssText = 'position:fixed;inset:0;width:100%;height:100%;pointer-events:none;z-index:2147483001'
    const unfollow = followFullscreen(cv)
    const ctx = cv.getContext('2d')!; let w = 0, h = 0, raf = 0, ambient = 0
    const size = () => { const d = Math.min(2, window.devicePixelRatio || 1); w = window.innerWidth; h = window.innerHeight; cv.width = w * d; cv.height = h * d; ctx.setTransform(d, 0, 0, d, 0, 0) }
    size(); window.addEventListener('resize', size)
    const prim = getComputedStyle(document.documentElement).getPropertyValue('--primary').trim() || '#7c3aed'
    const pts: Pt[] = []
    const add = (k: Kind, x: number, y: number, o: Partial<Pt> = {}, delay = 0) => { pts.push({ k, x, y, vx: 0, vy: 0, g: 0, t0: performance.now() + delay, life: 800, s: 8, grow: 0, rot: 0, vr: 0, col: '#fff', seed: Math.random() * 1000, ...o }); if (pts.length > 520) pts.splice(0, pts.length - 520) }
    const burst = (n: number, f: (i: number) => void) => { for (let i = 0; i < n; i++) f(i) }
    const COL = ['#fde047', '#f9a8d4', '#a5f3fc', '#ffffff', '#c4b5fd']
    const CONF = ['#ef4444', '#f59e0b', '#22c55e', '#38bdf8', '#a855f7', '#ec4899']
    const out = (a: number, v: number) => ({ vx: Math.cos(a) * v, vy: Math.sin(a) * v })
    const EMIT: Record<FxName, (x: number, y: number) => void> = {
      ring: (x, y) => add('ring', x, y, { s: 34, life: 520, col: prim }),
      ping: (x, y) => { add('ring', x, y, { s: 46, life: 700, col: prim }); add('ring', x, y, { s: 26, life: 600, col: '#ffffff' }, 90) },
      glints: (x, y) => burst(7, () => add('star', x + rnd(-24, 24), y + rnd(-24, 24), { s: rnd(4, 9), life: rnd(380, 720), col: pick(['#ffffff', '#a5f3fc', '#fef08a']), vr: rnd(-.1, .1) }, rnd(0, 220))),
      sparkle: (x, y) => burst(16, () => { const a = rnd(0, 6.28), v = rnd(.7, 2.8); add('star', x, y, { ...out(a, v), g: .03, s: rnd(4, 10), life: rnd(600, 1000), col: pick(COL), rot: rnd(0, 3), vr: rnd(-.12, .12) }) }),
      hearts: (x, y) => burst(8, () => add('heart', x + rnd(-10, 10), y, { vx: rnd(-.8, .8), vy: rnd(-1.8, -.7), s: rnd(5, 10), life: rnd(900, 1300), col: pick(['#ef4444', '#f472b6', '#fb7185']), rot: rnd(-.3, .3) }, rnd(0, 200))),
      smile: (x, y) => { add('smiley', x, y - 8, { vy: -.9, s: 15, life: 1000, grow: .5 }); burst(4, () => add('star', x + rnd(-20, 20), y + rnd(-18, 4), { s: rnd(3, 6), life: 700, col: '#fde047', vy: -.5 }, rnd(0, 250))) },
      paws: (x, y) => [[0, -16], [11, -38], [-2, -60]].forEach(([dx, dy], i) => add('paw', x + dx, y + dy, { s: 9, life: 1000, col: '#f472b6', rot: i % 2 ? .35 : -.35 }, i * 140)),
      confetti: (x, y) => burst(22, () => { const a = rnd(-3.6, -0.6), v = rnd(1.5, 4); add('dot', x, y, { ...out(a, v), g: .09, s: rnd(2, 4), life: rnd(800, 1200), col: pick(CONF) }) }),
      rain: (x, y) => burst(16, () => add('drop', x + rnd(-30, 30), y - rnd(10, 40), { vy: rnd(3, 5), s: rnd(6, 10), life: rnd(500, 800), col: '#60a5fa' }, rnd(0, 260))),
      needles: (x, y) => burst(12, (i) => add('line', x, y, { rot: (i / 12) * 6.28, r0: 6, s: 18, life: 460, col: '#16a34a' })),
      bolt: (x, y) => { add('bolt', x, y, { s: 90, life: 460, col: '#fde047' }); add('ring', x, y, { s: 26, life: 360, col: '#fef08a' }) },
      boom: (x, y) => { burst(18, () => add('fire', x, y, { ...out(rnd(0, 6.28), rnd(1, 3.4)), s: rnd(8, 14), life: rnd(380, 640) })); burst(6, () => add('smoke', x, y, { vx: rnd(-.6, .6), vy: rnd(-1.2, -.3), s: 12, grow: 1.6, life: 1000, col: '#475569' })); add('ring', x, y, { s: 56, life: 420, col: '#fb923c' }) },
      bubbles: (x, y) => burst(9, () => add('bubble', x + rnd(-12, 12), y, { vx: rnd(-.3, .3), vy: rnd(-1.4, -.6), s: rnd(3, 9), life: rnd(900, 1400), col: '#bae6fd' }, rnd(0, 260))),
      snow: (x, y) => burst(16, () => add('flake', x + rnd(-14, 14), y + rnd(-10, 6), { vx: rnd(-.8, .8), vy: rnd(-.3, 1), g: .01, s: rnd(2, 5), life: rnd(1000, 1500), col: '#e0f2fe', rot: rnd(0, 3), vr: rnd(-.05, .05) })),
      fire: (x, y) => burst(20, () => add('fire', x + rnd(-6, 6), y, { vx: rnd(-.7, .7), vy: rnd(-2.6, -1), s: rnd(6, 12), life: rnd(500, 850) }, rnd(0, 120))),
      puff: (x, y) => burst(7, () => add('smoke', x + rnd(-6, 6), y, { vx: rnd(-.5, .5), vy: rnd(-1.1, -.4), s: rnd(7, 12), grow: 2.2, life: rnd(1200, 1900), col: '#cbd5e1' }, rnd(0, 160))),
      splat: (x, y) => { burst(12, () => add('dot', x, y, { ...out(rnd(0, 6.28), rnd(1, 3.6)), g: .05, s: rnd(2, 6), life: rnd(700, 1100), col: pick(CONF) })); add('dot', x, y, { s: 11, life: 1000, col: pick(CONF) }) },
      slash: (x, y) => { add('slash', x, y, { s: 34, life: 460, col: '#ffffff' }); burst(5, () => add('star', x + rnd(-14, 14), y + rnd(-14, 14), { s: rnd(3, 6), life: 420, col: '#e2e8f0' })) },
      rays: (x, y) => { burst(12, (i) => add('line', x, y, { rot: (i / 12) * 6.28, r0: 10, s: 26, life: 520, col: '#facc15' })); add('dot', x, y, { s: 12, life: 380, col: '#fde68a' }) },
      stars: (x, y) => burst(9, () => add('star', x + rnd(-22, 22), y + rnd(-10, 10), { vx: rnd(-.3, .3), vy: rnd(-.9, -.3), s: rnd(4, 8), life: rnd(900, 1300), col: pick(['#ffffff', '#bfdbfe', '#fde047']), vr: rnd(-.08, .08) }, rnd(0, 260))),
      coins: (x, y) => burst(9, () => add('coin', x, y, { vx: rnd(-1.6, 1.6), vy: rnd(-4, -2), g: .12, s: rnd(4, 6), life: 1000, vr: rnd(.1, .3) })),
      ghost: (x, y) => { add('text', x, y - 10, { txt: 'boo!', s: 17, vy: -.7, life: 1000, col: '#e2e8f0' }); burst(4, () => add('smoke', x + rnd(-10, 10), y, { vy: -.5, s: 9, grow: 1.4, life: 900, col: '#e2e8f0' })) },
      quack: (x, y) => add('text', x, y - 8, { txt: 'quack!', s: 17, vy: -.7, life: 1000, col: '#f59e0b' }),
      meow: (x, y) => { add('text', x, y - 8, { txt: 'meow!', s: 17, vy: -.7, life: 1000, col: '#fb923c' }); add('paw', x + 14, y - 30, { s: 7, life: 800, col: '#f472b6', rot: .3 }, 200) },
      beep: (x, y) => { add('text', x, y - 8, { txt: 'beep boop', s: 15, vy: -.6, life: 1000, col: '#22d3ee' }); add('ring', x, y, { s: 22, life: 420, col: '#22d3ee' }) },
      woof: (x, y) => { add('text', x, y - 8, { txt: 'woof!', s: 17, vy: -.7, life: 1000, col: '#fbbf24' }); EMIT.stars(x, y) },
      beam: (x, y) => { add('beam', x, y, { s: 90, life: 760, col: '#bef264' }); EMIT.stars(x, y) },
      scribble: (x, y) => { add('zig', x, y, { s: 34, life: 700, col: prim }); burst(5, () => add('dot', x + rnd(-16, 16), y + rnd(-6, 8), { s: 1.6, life: 600, col: '#64748b', vy: .4 })) },
      flare: (x, y) => { burst(26, () => add('fire', x + rnd(-5, 5), y, { vx: rnd(-.9, .9), vy: rnd(-3.2, -1.2), s: rnd(7, 15), life: rnd(600, 1000) }, rnd(0, 140))); add('dot', x, y, { s: 26, life: 500, col: '#fde68a' }) },
      crumbs: (x, y) => burst(12, () => add('dot', x, y, { ...out(rnd(-3.4, -0.2), rnd(1, 3)), g: .1, s: rnd(2, 4), life: rnd(600, 900), col: pick(['#dc2626', '#facc15', '#b45309', '#16a34a']) })),
      blink: (x, y) => { add('ring', x, y, { s: 34, life: 420, col: '#a78bfa' }); add('ring', x, y, { s: 18, life: 360, col: '#ffffff' }, 80) },
    }
    let last = performance.now()
    const frame = (now: number) => {
      const dt = Math.min(48, now - last) / 16.67; last = now
      ctx.clearRect(0, 0, w, h)
      for (let i = pts.length - 1; i >= 0; i--) {
        const p = pts[i], age = now - p.t0
        if (age < 0) continue
        if (age > p.life) { pts.splice(i, 1); continue }
        const u = age / p.life
        p.x += p.vx * dt; p.y += p.vy * dt; p.vy += p.g * dt; p.rot += p.vr * dt
        const fade = u < .15 ? u / .15 : 1 - (u - .15) / .85
        ctx.save(); ctx.translate(p.x, p.y); ctx.globalAlpha = Math.max(0, fade)
        switch (p.k) {
          case 'ring': ctx.strokeStyle = p.col; ctx.lineWidth = 3 * (1 - u) + .6; ctx.beginPath(); ctx.arc(0, 0, p.s * (.25 + u * .85), 0, 6.283); ctx.stroke(); break
          case 'star': ctx.rotate(p.rot); ctx.fillStyle = p.col; ctx.shadowColor = p.col; ctx.shadowBlur = 8; star(ctx, p.s * (1 - u * .4) * (.75 + .25 * Math.sin(age / 60))); break
          case 'heart': ctx.rotate(p.rot); ctx.fillStyle = p.col; heart(ctx, p.s); break
          case 'dot': ctx.fillStyle = p.col; ctx.beginPath(); ctx.arc(0, 0, p.s * (1 - u * .3), 0, 6.283); ctx.fill(); break
          case 'smoke': { const r = p.s * (1 + u * p.grow), g = ctx.createRadialGradient(0, 0, 0, 0, 0, r); g.addColorStop(0, rgba(p.col.length === 7 ? p.col : '#cbd5e1', .5)); g.addColorStop(1, rgba(p.col.length === 7 ? p.col : '#cbd5e1', 0)); ctx.globalAlpha *= .7; ctx.fillStyle = g; ctx.beginPath(); ctx.arc(0, 0, r, 0, 6.283); ctx.fill(); break }
          case 'fire': { ctx.globalCompositeOperation = 'lighter'; ctx.globalAlpha = 1; const r = p.s * (1 - u * .72); const g = ctx.createRadialGradient(0, 0, 0, 0, 0, r); g.addColorStop(0, fireCol(u)); g.addColorStop(1, 'rgba(255,60,0,0)'); ctx.fillStyle = g; ctx.beginPath(); ctx.arc(0, 0, r, 0, 6.283); ctx.fill(); break }
          case 'line': { ctx.strokeStyle = p.col; ctx.lineWidth = 2.2; ctx.lineCap = 'round'; const a = p.r0! + u * p.s, b = a + p.s * .45 * (1 - u); ctx.beginPath(); ctx.moveTo(Math.cos(p.rot) * a, Math.sin(p.rot) * a); ctx.lineTo(Math.cos(p.rot) * (a + b * .6), Math.sin(p.rot) * (a + b * .6)); ctx.stroke(); break }
          case 'text': ctx.font = `800 ${p.s}px system-ui, sans-serif`; ctx.textAlign = 'center'; ctx.lineWidth = 4; ctx.strokeStyle = 'rgba(15,23,42,.85)'; ctx.strokeText(p.txt!, 0, 0); ctx.fillStyle = p.col; ctx.fillText(p.txt!, 0, 0); break
          case 'smiley': { const r = p.s * (u < .2 ? .5 + u * 2.5 : 1 + (u - .2) * .3); ctx.fillStyle = '#fde047'; ctx.strokeStyle = '#a16207'; ctx.lineWidth = 1.6; ctx.beginPath(); ctx.arc(0, 0, r, 0, 6.283); ctx.fill(); ctx.stroke(); ctx.fillStyle = '#1f2937'; ctx.beginPath(); ctx.arc(-r * .35, -r * .2, r * .11, 0, 6.283); ctx.arc(r * .35, -r * .2, r * .11, 0, 6.283); ctx.fill(); ctx.strokeStyle = '#1f2937'; ctx.lineWidth = 1.7; ctx.beginPath(); ctx.arc(0, r * .05, r * .52, .25, 2.89); ctx.stroke(); ctx.fillStyle = 'rgba(244,114,182,.55)'; ctx.beginPath(); ctx.arc(-r * .62, r * .2, r * .17, 0, 6.283); ctx.arc(r * .62, r * .2, r * .17, 0, 6.283); ctx.fill(); break }
          case 'paw': ctx.rotate(p.rot); ctx.fillStyle = p.col; ctx.beginPath(); ctx.ellipse(0, 3, p.s * .62, p.s * .5, 0, 0, 6.283); ctx.fill(); for (const [dx, dy] of [[-1, -.35], [-.38, -.95], [.38, -.95], [1, -.35]]) { ctx.beginPath(); ctx.arc(dx * p.s * .68, dy * p.s * .62, p.s * .26, 0, 6.283); ctx.fill() } break
          case 'drop': ctx.strokeStyle = p.col; ctx.lineWidth = 2; ctx.lineCap = 'round'; ctx.beginPath(); ctx.moveTo(0, 0); ctx.lineTo(-1, p.s); ctx.stroke(); break
          case 'flake': ctx.rotate(p.rot); ctx.strokeStyle = p.col; ctx.lineWidth = 1.2; ctx.beginPath(); for (let a = 0; a < 3; a++) { ctx.moveTo(Math.cos(a * 1.047) * p.s, Math.sin(a * 1.047) * p.s); ctx.lineTo(-Math.cos(a * 1.047) * p.s, -Math.sin(a * 1.047) * p.s) } ctx.stroke(); break
          case 'bolt': { ctx.strokeStyle = '#ffffff'; ctx.shadowColor = p.col; ctx.shadowBlur = 14; ctx.lineWidth = 3; ctx.lineJoin = 'round'; let sx = 0, sy = -p.s, sd = p.seed; ctx.beginPath(); ctx.moveTo(sx, sy); for (let i = 1; i <= 7; i++) { sd = (sd * 9301 + 49297) % 233280; sx += (sd / 233280 - .5) * 26; sy = -p.s + (p.s * i) / 7; ctx.lineTo(i === 7 ? 0 : sx, sy) } ctx.stroke(); break }
          case 'slash': { ctx.strokeStyle = p.col; ctx.lineCap = 'round'; ctx.shadowColor = '#bae6fd'; ctx.shadowBlur = 10; ctx.lineWidth = 4 * (1 - u) + 1; const L = p.s * Math.min(1, u * 3.2); ctx.beginPath(); ctx.moveTo(-p.s, -p.s); ctx.lineTo(-p.s + L * 2, -p.s + L * 2); ctx.stroke(); break }
          case 'coin': { const sq = Math.abs(Math.cos(p.rot)); ctx.fillStyle = '#fbbf24'; ctx.strokeStyle = '#92400e'; ctx.lineWidth = 1; ctx.beginPath(); ctx.ellipse(0, 0, p.s * Math.max(.18, sq), p.s, 0, 0, 6.283); ctx.fill(); ctx.stroke(); break }
          case 'beam': { const g = ctx.createLinearGradient(0, -p.s, 0, 10); g.addColorStop(0, rgba('#bef264', 0)); g.addColorStop(1, rgba('#bef264', .55)); ctx.globalAlpha = Math.max(0, fade) * .9; ctx.fillStyle = g; ctx.beginPath(); ctx.moveTo(-3, -p.s); ctx.lineTo(3, -p.s); ctx.lineTo(24 * Math.min(1, u * 4 + .3), 10); ctx.lineTo(-24 * Math.min(1, u * 4 + .3), 10); ctx.closePath(); ctx.fill(); break }
          case 'zig': { ctx.strokeStyle = p.col; ctx.lineWidth = 2.2; ctx.lineCap = 'round'; ctx.lineJoin = 'round'; const n = Math.floor(1 + u * 9); ctx.beginPath(); ctx.moveTo(-p.s / 2, 0); for (let i = 1; i <= n; i++) ctx.lineTo(-p.s / 2 + (i * p.s) / 9, (i % 2 ? -7 : 7) * (1 - u * .3)); ctx.stroke(); break }
          case 'bubble': ctx.strokeStyle = p.col; ctx.lineWidth = 1.4; ctx.beginPath(); ctx.arc(Math.sin(age / 180 + p.seed) * 3, 0, p.s, 0, 6.283); ctx.stroke(); ctx.fillStyle = 'rgba(255,255,255,.35)'; ctx.beginPath(); ctx.arc(-p.s * .3, -p.s * .3, p.s * .22, 0, 6.283); ctx.fill(); break
        }
        ctx.restore()
      }
      raf = pts.length ? requestAnimationFrame(frame) : 0
      if (!pts.length) ctx.clearRect(0, 0, w, h)
    }
    const kick = () => { if (!raf) { last = performance.now(); raf = requestAnimationFrame(frame) } }
    const down = (e: PointerEvent) => { if (e.button !== 0 || e.pointerType === 'touch') return; EMIT[fx](e.clientX, e.clientY); kick() }
    let mx = -1, my = -1, mt = 0
    const move = (e: PointerEvent) => { mx = e.clientX; my = e.clientY; mt = performance.now() }
    window.addEventListener('pointerdown', down, true)
    const amb = AMBIENT_FX[cursor]
    if (amb) {                                           // the cigarette keeps smoking while you use the mouse (and a moment after)
      window.addEventListener('pointermove', move, { passive: true, capture: true })
      ambient = window.setInterval(() => { if (document.hidden || mx < 0 || performance.now() - mt > 2500) return; add('smoke', mx + rnd(-1.5, 1.5), my - 2, { vx: rnd(-.18, .18), vy: rnd(-.7, -.35), s: rnd(3.5, 5.5), grow: 3.2, life: rnd(1500, 2300), col: '#cbd5e1' }); kick() }, 130)
    }
    return () => { cancelAnimationFrame(raf); window.clearInterval(ambient); window.removeEventListener('pointerdown', down, true); window.removeEventListener('pointermove', move, { capture: true }); window.removeEventListener('resize', size); unfollow(); cv.remove() }
  }, [cursor, on, motion])
  return null
}
