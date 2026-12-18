import { useEffect } from 'react'
import { usePersonalize } from '@/store/personalize'
import { useThemeStore } from '@/store/theme'
import { followFullscreen } from '@/lib/fullscreenHost'

interface Pt { x: number; y: number; t: number; vx?: number; vy?: number; r?: number; rot?: number; vr?: number; hue?: number; ch?: string }

const GLYPHS = 'ｱｲｳｴｵｶｷｸｹｺｻｼｽｾｿ0123456789'
const rnd = (a: number, b: number) => a + Math.random() * (b - a)
/** one four-point star centred on 0,0 (used by the stars effect) */
function starPath(ctx: CanvasRenderingContext2D, r: number) { ctx.beginPath(); ctx.moveTo(0, -r); ctx.quadraticCurveTo(r * .12, -r * .12, r, 0); ctx.quadraticCurveTo(r * .12, r * .12, 0, r); ctx.quadraticCurveTo(-r * .12, r * .12, -r, 0); ctx.quadraticCurveTo(-r * .12, -r * .12, 0, -r); ctx.closePath() }
function heartPath(ctx: CanvasRenderingContext2D, r: number) { ctx.beginPath(); ctx.moveTo(0, r * .9); ctx.bezierCurveTo(-r * 1.6, -r * .1, -r * .7, -r * 1.2, 0, -r * .35); ctx.bezierCurveTo(r * .7, -r * 1.2, r * 1.6, -r * .1, 0, r * .9); ctx.closePath() }

function cssColor(name: string, fallback: string) {
  const v = getComputedStyle(document.documentElement).getPropertyValue(name).trim()
  return v || fallback
}

/** Pointer effects drawn on one full-screen canvas (pointer-events: none). Runs only while there is something to draw, so an idle page costs nothing. */
export function TrailLayer() {
  const trail = usePersonalize((s) => s.trail)
  const motion = usePersonalize((s) => s.motion)
  const dark = useThemeStore((s) => s.isDark)
  useEffect(() => {
    if (trail === 'off' || motion === 'off' || window.matchMedia?.('(pointer: coarse)').matches || window.matchMedia?.('(prefers-reduced-motion: reduce)').matches) return
    const cv = document.createElement('canvas')
    cv.setAttribute('aria-hidden', 'true')
    cv.style.cssText = 'position:fixed;inset:0;width:100%;height:100%;pointer-events:none;z-index:2147483000'
    const unfollow = followFullscreen(cv)                 // stays visible over a full-screen terminal, desktop or chart
    const ctx = cv.getContext('2d')!
    let w = 0, h = 0, dpr = 1
    const size = () => { dpr = Math.min(2, window.devicePixelRatio || 1); w = window.innerWidth; h = window.innerHeight; cv.width = w * dpr; cv.height = h * dpr; ctx.setTransform(dpr, 0, 0, dpr, 0, 0) }
    size(); window.addEventListener('resize', size)
    const pts: Pt[] = []
    let raf = 0, last = { x: -1, y: -1 }
    const from = cssColor('--accent-from', '#7c3aed'), to = cssColor('--accent-to', '#db2777'), prim = cssColor('--primary', '#7c3aed')
    const LIFE: Record<string, number> = { smoke: 1500, sparks: 700, ribbon: 900, glow: 1000, line: 650, rainbow: 1000, comet: 750, confetti: 1700, bubbles: 1500, stars: 950, hearts: 1500, snow: 1900, fire: 850, lightning: 280, matrix: 1500, ripples: 950, pixels: 850, neon: 800 }
    const life = LIFE[trail] ?? 650
    const STEP: Record<string, number> = { ripples: 26, matrix: 11, hearts: 14, bubbles: 9, snow: 8 }
    const minStep = STEP[trail] ?? 3
    ctx.globalCompositeOperation = 'source-over'
    const add = (x: number, y: number) => {
      const now = performance.now()
      if (trail === 'smoke') { for (let i = 0; i < 2; i++) pts.push({ x: x + (Math.random() - .5) * 8, y: y + (Math.random() - .5) * 8, t: now, vx: (Math.random() - .5) * .25, vy: -0.25 - Math.random() * .3, r: 10 + Math.random() * 10 }) }
      else if (trail === 'sparks') { for (let i = 0; i < 3; i++) pts.push({ x, y, t: now, vx: (Math.random() - .5) * 2.4, vy: -Math.random() * 1.6, r: 1 + Math.random() * 1.8 }) }
      else if (trail === 'confetti') { for (let i = 0; i < 2; i++) pts.push({ x, y, t: now, vx: rnd(-1.6, 1.6), vy: rnd(-1.8, .4), r: rnd(3, 6), rot: rnd(0, 6.3), vr: rnd(-.25, .25), hue: Math.floor(rnd(0, 360)) }) }
      else if (trail === 'bubbles') pts.push({ x: x + rnd(-6, 6), y, t: now, vx: rnd(-.3, .3), vy: rnd(-1.3, -.5), r: rnd(3, 9) })
      else if (trail === 'stars') { for (let i = 0; i < 2; i++) pts.push({ x, y, t: now, vx: rnd(-.7, .7), vy: rnd(-.7, .7), r: rnd(4, 9), rot: rnd(0, 3), vr: rnd(-.08, .08), hue: Math.random() > .5 ? 48 : 190 }) }
      else if (trail === 'hearts') pts.push({ x, y, t: now, vx: rnd(-.3, .3), vy: rnd(-1.1, -.5), r: rnd(5, 9), rot: rnd(0, 6.3), hue: Math.floor(rnd(330, 360)) })
      else if (trail === 'snow') { for (let i = 0; i < 2; i++) pts.push({ x: x + rnd(-8, 8), y, t: now, vx: rnd(-.4, .4), vy: rnd(.4, 1.2), r: rnd(1.4, 3.6) }) }
      else if (trail === 'fire') { for (let i = 0; i < 3; i++) pts.push({ x: x + rnd(-4, 4), y, t: now, vx: rnd(-.5, .5), vy: rnd(-2.3, -.9), r: rnd(4, 9) }) }
      else if (trail === 'matrix') pts.push({ x, y, t: now, vy: rnd(.9, 2), r: Math.floor(rnd(12, 17)), ch: GLYPHS[Math.floor(Math.random() * GLYPHS.length)] })
      else if (trail === 'ripples') pts.push({ x, y, t: now })
      else if (trail === 'pixels') { for (let i = 0; i < 2; i++) pts.push({ x: Math.round((x + rnd(-10, 10)) / 4) * 4, y: Math.round((y + rnd(-10, 10)) / 4) * 4, t: now, vy: rnd(.1, .6), r: Math.random() > .6 ? 6 : 4, hue: Math.floor(rnd(0, 3)) }) }
      else pts.push({ x, y, t: now })
      if (pts.length > 600) pts.splice(0, pts.length - 600)
    }
    const move = (e: PointerEvent) => {
      const dx = e.clientX - last.x, dy = e.clientY - last.y
      if (last.x >= 0 && dx * dx + dy * dy < minStep * minStep && trail !== 'smoke') return
      last = { x: e.clientX, y: e.clientY }; add(e.clientX, e.clientY)
      if (!raf) raf = requestAnimationFrame(draw)
    }
    function draw() {
      raf = 0
      const now = performance.now()
      while (pts.length && now - pts[0].t > life) pts.shift()
      ctx.clearRect(0, 0, w, h)
      ctx.globalCompositeOperation = dark || trail === 'fire' ? 'lighter' : 'source-over'
      if (trail === 'line' || trail === 'ribbon') {
        ctx.lineCap = 'round'; ctx.lineJoin = 'round'
        for (let i = 1; i < pts.length; i++) {
          const a = pts[i - 1], b = pts[i]
          if (Math.hypot(b.x - a.x, b.y - a.y) > 160) continue    // a jump (pointer left and came back), not a stroke
          const age = 1 - (now - b.t) / life, k = Math.max(0, age)
          ctx.globalAlpha = k * (trail === 'line' ? .85 : .7)
          ctx.lineWidth = trail === 'line' ? 1 + 2 * k : 2 + 12 * k * k
          ctx.strokeStyle = trail === 'line' ? prim : (i % 2 ? from : to)
          if (trail === 'ribbon') { const g = ctx.createLinearGradient(a.x, a.y, b.x, b.y); g.addColorStop(0, from); g.addColorStop(1, to); ctx.strokeStyle = g }
          ctx.beginPath(); ctx.moveTo(a.x, a.y); ctx.lineTo(b.x, b.y); ctx.stroke()
        }
      } else if (trail === 'smoke') {
        for (const p of pts) {
          const age = (now - p.t) / life; p.x += p.vx!; p.y += p.vy!
          const r = p.r! * (1 + age * 2.2), g = ctx.createRadialGradient(p.x, p.y, 0, p.x, p.y, r)
          const c = dark ? '190,200,255' : '90,100,150'
          g.addColorStop(0, `rgba(${c},${.16 * (1 - age)})`); g.addColorStop(1, `rgba(${c},0)`)
          ctx.globalAlpha = 1; ctx.fillStyle = g; ctx.beginPath(); ctx.arc(p.x, p.y, r, 0, 6.3); ctx.fill()
        }
      } else if (trail === 'sparks') {
        for (const p of pts) {
          const age = (now - p.t) / life; p.x += p.vx!; p.y += p.vy!; p.vy! += .06
          ctx.globalAlpha = 1 - age; ctx.fillStyle = Math.random() > .5 ? from : to
          ctx.beginPath(); ctx.arc(p.x, p.y, p.r! * (1 - age * .5), 0, 6.3); ctx.fill()
        }
      } else if (trail === 'rainbow' || trail === 'neon' || trail === 'comet') {
        ctx.lineCap = 'round'; ctx.lineJoin = 'round'
        for (let i = 1; i < pts.length; i++) {
          const a = pts[i - 1], b = pts[i]
          if (Math.hypot(b.x - a.x, b.y - a.y) > 160) continue
          const k = Math.max(0, 1 - (now - b.t) / life)
          if (trail === 'rainbow') { ctx.globalAlpha = k * .9; ctx.lineWidth = 3 + 9 * k; ctx.strokeStyle = `hsl(${(i * 9 + now / 5) % 360} 95% 58%)` }
          else if (trail === 'neon') { ctx.globalAlpha = k; ctx.lineWidth = 2 + 2 * k; ctx.strokeStyle = from; ctx.shadowColor = from; ctx.shadowBlur = 14 }
          else { ctx.globalAlpha = k * .85; ctx.lineWidth = 1 + 7 * k * k; ctx.strokeStyle = prim }
          ctx.beginPath(); ctx.moveTo(a.x, a.y); ctx.lineTo(b.x, b.y); ctx.stroke()
          if (trail === 'neon') { ctx.shadowBlur = 0; ctx.globalAlpha = k * .9; ctx.lineWidth = 1; ctx.strokeStyle = '#fff'; ctx.beginPath(); ctx.moveTo(a.x, a.y); ctx.lineTo(b.x, b.y); ctx.stroke() }
        }
        ctx.shadowBlur = 0
        if (trail === 'comet' && pts.length) {
          const h = pts[pts.length - 1], g = ctx.createRadialGradient(h.x, h.y, 0, h.x, h.y, 16)
          g.addColorStop(0, '#fff'); g.addColorStop(.35, prim); g.addColorStop(1, 'rgba(0,0,0,0)')
          ctx.globalAlpha = .95; ctx.fillStyle = g; ctx.beginPath(); ctx.arc(h.x, h.y, 16, 0, 6.3); ctx.fill()
        }
      } else if (trail === 'confetti') {
        for (const p of pts) {
          const age = (now - p.t) / life; p.x += p.vx!; p.y += p.vy!; p.vy! += .07; p.rot! += p.vr!
          ctx.save(); ctx.translate(p.x, p.y); ctx.rotate(p.rot!); ctx.globalAlpha = 1 - age * age
          ctx.fillStyle = `hsl(${p.hue} 90% 58%)`; ctx.fillRect(-p.r!, -p.r! / 2, p.r! * 2, p.r!); ctx.restore()
        }
      } else if (trail === 'bubbles') {
        for (const p of pts) {
          const age = (now - p.t) / life; p.x += p.vx! + Math.sin((now + p.y * 20) / 260) * .25; p.y += p.vy!
          ctx.globalAlpha = (1 - age) * .9; ctx.lineWidth = 1.4; ctx.strokeStyle = from
          ctx.beginPath(); ctx.arc(p.x, p.y, p.r! * (1 + age * .4), 0, 6.3); ctx.stroke()
          ctx.globalAlpha = (1 - age) * .5; ctx.fillStyle = '#fff'; ctx.beginPath(); ctx.arc(p.x - p.r! * .35, p.y - p.r! * .35, p.r! * .22, 0, 6.3); ctx.fill()
        }
      } else if (trail === 'stars') {
        for (const p of pts) {
          const age = (now - p.t) / life; p.x += p.vx!; p.y += p.vy!; p.rot! += p.vr!
          ctx.save(); ctx.translate(p.x, p.y); ctx.rotate(p.rot!)
          const tw = .6 + .4 * Math.sin(now / 70 + p.x); ctx.globalAlpha = (1 - age) * tw
          ctx.fillStyle = `hsl(${p.hue} 100% ${dark ? 75 : 55}%)`; starPath(ctx, p.r! * (1 - age * .4)); ctx.fill(); ctx.restore()
        }
      } else if (trail === 'hearts') {
        for (const p of pts) {
          const age = (now - p.t) / life; p.x += p.vx! + Math.sin((now + p.rot! * 200) / 300) * .3; p.y += p.vy!
          ctx.save(); ctx.translate(p.x, p.y); ctx.globalAlpha = 1 - age * age
          ctx.fillStyle = `hsl(${p.hue} 90% 60%)`; heartPath(ctx, p.r! * (1 + age * .3)); ctx.fill(); ctx.restore()
        }
      } else if (trail === 'snow') {
        for (const p of pts) {
          const age = (now - p.t) / life; p.x += p.vx! + Math.sin((now + p.y * 8) / 400) * .3; p.y += p.vy!
          ctx.globalAlpha = (1 - age) * .95; ctx.fillStyle = dark ? '#e8f1ff' : '#7aa7d9'
          ctx.beginPath(); ctx.arc(p.x, p.y, p.r!, 0, 6.3); ctx.fill()
        }
      } else if (trail === 'fire') {
        for (const p of pts) {
          const age = (now - p.t) / life; p.x += p.vx! + Math.sin(now / 90 + p.y) * .2; p.y += p.vy!
          const r = p.r! * (1 - age * .8), g = ctx.createRadialGradient(p.x, p.y, 0, p.x, p.y, r)
          g.addColorStop(0, `rgba(255,${Math.round(230 - age * 140)},60,${.9 * (1 - age)})`); g.addColorStop(.5, `rgba(255,${Math.round(120 - age * 80)},0,${.55 * (1 - age)})`); g.addColorStop(1, 'rgba(255,40,0,0)')
          ctx.globalAlpha = 1; ctx.fillStyle = g; ctx.beginPath(); ctx.arc(p.x, p.y, r, 0, 6.3); ctx.fill()
        }
      } else if (trail === 'lightning') {
        const seg = pts.slice(-9)
        if (seg.length > 1) {
          ctx.lineJoin = 'round'; ctx.lineCap = 'round'
          for (let pass = 0; pass < 2; pass++) {
            ctx.beginPath(); ctx.moveTo(seg[0].x, seg[0].y)
            for (let i = 1; i < seg.length; i++) {
              const a = seg[i - 1], b = seg[i], n = 3
              for (let k = 1; k <= n; k++) { const f = k / n; ctx.lineTo(a.x + (b.x - a.x) * f + (k < n ? rnd(-7, 7) : 0), a.y + (b.y - a.y) * f + (k < n ? rnd(-7, 7) : 0)) }
            }
            const fresh = 1 - (now - seg[seg.length - 1].t) / life
            ctx.globalAlpha = Math.max(0, fresh) * (pass ? 1 : .7); ctx.lineWidth = pass ? 1.2 : 3.4
            ctx.strokeStyle = pass ? '#ffffff' : dark ? '#8ab4ff' : '#3b6fe0'; ctx.shadowColor = '#7aa8ff'; ctx.shadowBlur = pass ? 0 : 12
            ctx.stroke()
          }
          ctx.shadowBlur = 0
        }
      } else if (trail === 'matrix') {
        for (const p of pts) {
          const age = (now - p.t) / life; p.y += p.vy!
          ctx.globalAlpha = (1 - age) * .95; ctx.font = `${p.r}px monospace`; ctx.fillStyle = dark ? '#4dff88' : '#0a8f3c'
          ctx.fillText(p.ch!, p.x, p.y)
          if (Math.random() < .08) p.ch = GLYPHS[Math.floor(Math.random() * GLYPHS.length)]
        }
      } else if (trail === 'ripples') {
        for (const p of pts) {
          const age = (now - p.t) / life
          ctx.globalAlpha = (1 - age) * .8; ctx.lineWidth = 2 - age; ctx.strokeStyle = age < .5 ? from : to
          ctx.beginPath(); ctx.arc(p.x, p.y, 4 + age * 34, 0, 6.3); ctx.stroke()
        }
      } else if (trail === 'pixels') {
        const cols = [from, to, prim]
        for (const p of pts) {
          const age = (now - p.t) / life; p.y += p.vy!
          ctx.globalAlpha = 1 - age; ctx.fillStyle = cols[p.hue ?? 0]
          ctx.fillRect(Math.round(p.x / 4) * 4, Math.round(p.y / 4) * 4, p.r!, p.r!)
        }
      } else {  // glow
        for (const p of pts) {
          const age = (now - p.t) / life, r = 6 + 16 * (1 - age)
          const g = ctx.createRadialGradient(p.x, p.y, 0, p.x, p.y, r)
          g.addColorStop(0, from); g.addColorStop(1, 'rgba(0,0,0,0)')
          ctx.globalAlpha = .22 * (1 - age); ctx.fillStyle = g; ctx.beginPath(); ctx.arc(p.x, p.y, r, 0, 6.3); ctx.fill()
        }
      }
      ctx.globalAlpha = 1
      if (pts.length) raf = requestAnimationFrame(draw)
    }
    // capture phase: an area that stops pointer events for itself (charts, drag areas, the remote desktop) cannot hide the trail
    window.addEventListener('pointermove', move, { passive: true, capture: true })
    return () => { window.removeEventListener('pointermove', move, { capture: true }); window.removeEventListener('resize', size); cancelAnimationFrame(raf); unfollow(); cv.remove() }
  }, [trail, motion, dark])
  return null
}
