import { useEffect, useRef } from 'react'

/**
 * The sky behind the hub-link planets, drawn on a canvas (requestAnimationFrame) instead of SVG/SMIL
 * (SMIL animations added after page load are timed from the page start, so a late comet had "already finished").
 *
 * Everything lives in one shared 3D space and is projected with the same camera (screen = centre + world / z), so the
 * depth you see is consistent:
 *  - Stars fly slowly toward the viewer and back (smooth sine in z): nearer = bigger and brighter, farther = smaller and
 *    dimmer, plus a twinkle. A faint, dense Milky-Way band sits far away; large soft dust clouds drift at different speeds
 *    (parallax) between the layers.
 *  - Comets follow a curved random path THROUGH depth (they dive into the background and shrink, or come toward you and
 *    grow). The head and the tail change colour slowly from icy azure to golden/orange magma during the whole flight; the
 *    tail is the comet's own past trajectory, so it bends with the path and is thicker where the comet was closer.
 *    One comet every 12-28 s (first after 2-4 s), slow: 9-16 s per crossing.
 *  - reduce-motion: one still frame, no loop.
 */
const W = 760
const H = 350
const STAR_COLOURS = [
  { upto: 0.12, rgb: '155,194,255' }, { upto: 0.24, rgb: '207,227,255' }, { upto: 0.52, rgb: '255,255,255' },
  { upto: 0.70, rgb: '255,244,194' }, { upto: 0.86, rgb: '255,224,138' }, { upto: 0.95, rgb: '255,191,128' }, { upto: 1.01, rgb: '255,159,138' },
]
const rnd = (i: number) => { const x = Math.sin(i * 127.1 + 311.7) * 43758.5453; return x - Math.floor(x) }
const lerp = (a: number, b: number, t: number) => a + (b - a) * t
const mix = (a: number[], b: number[], t: number) => [lerp(a[0], b[0], t), lerp(a[1], b[1], t), lerp(a[2], b[2], t)]
const rgba = (c: number[], a: number) => `rgba(${c[0] | 0},${c[1] | 0},${c[2] | 0},${Math.max(0, Math.min(1, a))})`

// comet palette over its life (u = 0..1): icy azure -> pale gold -> orange -> deep magma red at the cool end of the tail
const BODY: number[][] = [[56, 189, 248], [120, 200, 240], [253, 214, 120], [251, 146, 60], [239, 68, 40]]
const CORE: number[][] = [[235, 250, 255], [255, 252, 235], [255, 236, 170], [255, 205, 120], [255, 160, 90]]
const ramp = (pal: number[][], u: number) => {
  const x = Math.max(0, Math.min(0.9999, u)) * (pal.length - 1), i = Math.floor(x)
  return mix(pal[i], pal[i + 1], x - i)
}

interface Star { x: number; y: number; zc: number; amp: number; w: number; ph: number; tw: number; tph: number; base: number; rgb: string; dim: number }
interface Vec { x: number; y: number; z: number }
interface Comet { p0: Vec; p1: Vec; p2: Vec; age: number; dur: number; w: number; tail: number }
interface Spark { x: number; y: number; vx: number; vy: number; life: number; max: number; col: number[]; r: number }
interface Dust { x: number; y: number; r: number; vx: number; a: number; rgb: string; z: number }

const project = (v: Vec) => ({ x: W / 2 + v.x / v.z, y: H / 2 + v.y / v.z, s: 1 / v.z })
const toWorld = (sx: number, sy: number, z: number): Vec => ({ x: (sx - W / 2) * z, y: (sy - H / 2) * z, z })
const bez = (a: Vec, b: Vec, c: Vec, t: number): Vec => {
  const u = 1 - t
  return { x: u * u * a.x + 2 * u * t * b.x + t * t * c.x, y: u * u * a.y + 2 * u * t * b.y + t * t * c.y, z: u * u * a.z + 2 * u * t * b.z + t * t * c.z }
}

export function SkyCanvas({ reduce }: { reduce: boolean }) {
  const ref = useRef<HTMLCanvasElement>(null)
  useEffect(() => {
    const cv = ref.current
    const ctx = cv?.getContext('2d')
    if (!cv || !ctx) return
    const stars: Star[] = Array.from({ length: 150 }, (_, i) => {
      const u = rnd(i + 500)
      return {
        x: (rnd(i) - 0.5) * 2, y: (rnd(i + 100) - 0.5) * 2,
        zc: 0.95 + rnd(i + 150) * 0.15, amp: 0.3 + rnd(i + 200) * 0.32,
        w: (Math.PI * 2) / (16 + rnd(i + 300) * 34), ph: rnd(i + 350) * 6.283,
        tw: 0.6 + rnd(i + 400) * 2.2, tph: rnd(i + 450) * 6.283, base: 0.45 + rnd(i + 600) * 0.75,
        rgb: STAR_COLOURS.find((c) => u < c.upto)!.rgb, dim: 1,
      }
    })
    // far-away Milky-Way band: a tilted, dense, very faint drift of tiny stars at great depth
    const band: Star[] = Array.from({ length: 320 }, (_, i) => {
      const sx = rnd(i + 900) * (W + 80) - 40
      const centre = H * 0.62 - (sx / W) * H * 0.42                     // the band rises toward the right
      const sy = centre + (rnd(i + 1200) + rnd(i + 1500) + rnd(i + 1800) - 1.5) * 70
      const z = 2.1 + rnd(i + 2100) * 0.4
      return {
        x: ((sx - W / 2) / (W / 2)) * z, y: ((sy - H / 2) / (H / 2)) * z, zc: z, amp: 0.1 + rnd(i + 2400) * 0.1,
        w: (Math.PI * 2) / (60 + rnd(i + 2700) * 60), ph: rnd(i + 3000) * 6.283, tw: 0.4 + rnd(i + 3300) * 1.2, tph: rnd(i + 3600) * 6.283,
        base: 0.35 + rnd(i + 3900) * 0.35, rgb: rnd(i + 4200) < 0.5 ? '190,205,255' : '255,235,215', dim: 0.5,
      }
    })
    const dust: Dust[] = Array.from({ length: 22 }, (_, i) => {
      const z = 0.6 + rnd(i + 5000) * 1.6                                  // 0.6 near ... 2.2 far
      return { x: rnd(i + 5100) * W, y: rnd(i + 5200) * H, r: (26 + rnd(i + 5300) * 50) / z, vx: (3 + rnd(i + 5400) * 5) / z * (rnd(i + 5500) < 0.5 ? -1 : 1),
        a: 0.03 + rnd(i + 5600) * 0.035, rgb: ['124,58,237', '56,189,248', '236,72,153', '99,102,241'][i % 4], z }
    })
    let comets: Comet[] = []
    let sparks: Spark[] = []
    let raf = 0
    let nextComet = 2 + Math.random() * 2
    const t0 = performance.now()
    let last = t0

    const fit = () => {
      const r = cv.getBoundingClientRect()
      const dpr = Math.min(window.devicePixelRatio || 1, 2)
      cv.width = Math.max(1, Math.round(r.width * dpr))
      cv.height = Math.max(1, Math.round(r.height * dpr))
    }
    fit()
    const ro = new ResizeObserver(() => { fit(); if (reduce) frame(0, 0) })
    ro.observe(cv)

    const spawnComet = () => {
      const pick = (a: number, b: number) => a + Math.random() * (b - a)
      const side = Math.floor(Math.random() * 4)
      let sx: number, sy: number, ex: number, ey: number
      if (side === 0) { sx = pick(0, W); sy = -50; ex = pick(0, W); ey = H + 50 }
      else if (side === 1) { sx = W + 50; sy = pick(0, H); ex = -50; ey = pick(0, H) }
      else if (side === 2) { sx = pick(0, W); sy = H + 50; ex = pick(0, W); ey = -50 }
      else { sx = -50; sy = pick(0, H); ex = W + 50; ey = pick(0, H) }
      const diving = Math.random() < 0.65                                   // into the background (shrinks) or toward you (grows)
      const zs = diving ? pick(0.55, 0.9) : pick(1.7, 2.6), ze = diving ? pick(2.0, 3.2) : pick(0.5, 0.8)
      const p0 = toWorld(sx, sy, zs), p2 = toWorld(ex, ey, ze)
      const mid = bez(p0, p0, p2, 0.5)                                      // a random sideways bulge makes the path an arc, never a straight line
      const dx = p2.x - p0.x, dy = p2.y - p0.y, d = Math.hypot(dx, dy) || 1
      const bulge = pick(-0.45, 0.45) * d
      const p1: Vec = { x: mid.x * 2 - (p0.x + p2.x) / 2 + (-dy / d) * bulge, y: mid.y * 2 - (p0.y + p2.y) / 2 + (dx / d) * bulge, z: (zs + ze) / 2 + pick(-0.3, 0.3) }
      comets.push({ p0, p1, p2, age: 0, dur: pick(9, 16), w: pick(2.6, 4), tail: pick(0.15, 0.24) })
    }

    const frame = (t: number, dt: number) => {
      ctx.setTransform(cv.width / W, 0, 0, cv.height / H, 0, 0)
      ctx.clearRect(0, 0, W, H)
      // ---- dust clouds (parallax: near ones drift faster)
      for (const d of dust) {
        d.x += d.vx * dt
        if (d.x > W + d.r) d.x = -d.r
        else if (d.x < -d.r) d.x = W + d.r
        const g = ctx.createRadialGradient(d.x, d.y, 0, d.x, d.y, d.r)
        g.addColorStop(0, `rgba(${d.rgb},${d.a})`)
        g.addColorStop(1, `rgba(${d.rgb},0)`)
        ctx.fillStyle = g
        ctx.fillRect(d.x - d.r, d.y - d.r, d.r * 2, d.r * 2)
      }
      // ---- stars (the Milky-Way band first: it is the farthest layer)
      for (const s of band.concat(stars)) {
        const z = Math.max(0.4, s.zc + s.amp * Math.sin(s.w * t + s.ph))   // ~0.4 .. 1.7 for the near field: flying in and out
        const near = 1 / z
        const px = W / 2 + (s.x * W * 0.5) / z, py = H / 2 + (s.y * H * 0.5) / z
        if (px < -4 || px > W + 4 || py < -4 || py > H + 4) continue
        const r = s.base * Math.pow(near, 0.95)
        const twinkle = 0.72 + 0.28 * Math.sin(s.tw * t + s.tph)
        const a = Math.min(1, (0.18 + 0.62 * near / 1.6) * twinkle * (0.7 + s.base * 0.4)) * s.dim
        if (r > 1.25) {                                                      // soft halo on the close, bright ones
          const g = ctx.createRadialGradient(px, py, 0, px, py, r * 4)
          g.addColorStop(0, `rgba(${s.rgb},${a * 0.45})`)
          g.addColorStop(1, `rgba(${s.rgb},0)`)
          ctx.fillStyle = g
          ctx.fillRect(px - r * 4, py - r * 4, r * 8, r * 8)
        }
        ctx.fillStyle = `rgba(${s.rgb},${a})`
        ctx.beginPath(); ctx.arc(px, py, Math.max(0.3, r), 0, 6.2832); ctx.fill()
      }
      if (reduce) return
      // ---- comets
      ctx.globalCompositeOperation = 'lighter'
      for (const c of comets) {
        c.age += dt
        const s = Math.min(1, c.age / c.dur)
        const fade = Math.min(1, s / 0.08) * Math.min(1, (1 - s) / 0.14)
        const head = project(bez(c.p0, c.p1, c.p2, s))
        const hw = c.w * head.s * 1.25                                         // apparent size follows depth
        // the tail is the path it has already flown: sample the curve backwards, colour = the colour it had THEN
        const puffs = 70
        for (let k = puffs - 1; k >= 0; k--) {
          const f = k / puffs
          const ts = Math.max(0, s - f * c.tail)
          if (ts <= 0 && f > s / c.tail) continue
          const w = bez(c.p0, c.p1, c.p2, ts), pp = project(w)
          const q = 1 - f
          const col = ramp(BODY, Math.min(1, ts + f * 0.18))                  // older puffs are a little further along the fire ramp
          ctx.fillStyle = rgba(col, 0.17 * Math.pow(q, 1.3) * fade)
          ctx.beginPath(); ctx.arc(pp.x, pp.y, c.w * pp.s * 1.25 * (0.5 + 2.9 * Math.pow(q, 0.85)), 0, 6.2832); ctx.fill()
        }
        const core = ramp(CORE, s), body = ramp(BODY, s)
        const g = ctx.createRadialGradient(head.x, head.y, 0, head.x, head.y, hw * 4.2)
        g.addColorStop(0, rgba([255, 255, 255], fade))
        g.addColorStop(0.3, rgba(core, 0.9 * fade))
        g.addColorStop(0.65, rgba(body, 0.5 * fade))
        g.addColorStop(1, rgba(BODY[3], 0))
        ctx.fillStyle = g
        ctx.beginPath(); ctx.arc(head.x, head.y, hw * 4.2, 0, 6.2832); ctx.fill()
        if (Math.random() < 0.55 + head.s * 0.3) {                             // sparkles shed from the head
          sparks.push({ x: head.x + (Math.random() - 0.5) * hw * 2, y: head.y + (Math.random() - 0.5) * hw * 2, vx: (Math.random() - 0.5) * 18, vy: (Math.random() - 0.5) * 18,
            life: 0, max: 0.8 + Math.random() * 1.1, col: Math.random() < 0.5 ? ramp(CORE, Math.min(1, s + 0.15)) : body, r: (0.6 + Math.random() * 1.0) * Math.min(1.6, head.s + 0.3) })
        }
      }
      for (const p of sparks) {
        p.life += dt; p.x += p.vx * dt; p.y += p.vy * dt
        const a = Math.max(0, 1 - p.life / p.max)
        ctx.fillStyle = rgba(p.col, a * 0.85)
        ctx.beginPath(); ctx.arc(p.x, p.y, p.r * (0.5 + a * 0.5), 0, 6.2832); ctx.fill()
      }
      ctx.globalCompositeOperation = 'source-over'
      comets = comets.filter((c) => c.age < c.dur)
      sparks = sparks.filter((p) => p.life < p.max)
    }

    if (reduce) {
      frame(0, 0)
    } else {
      const loop = (now: number) => {
        const dt = Math.min(0.1, (now - last) / 1000)                          // a throttled/background tab must not teleport things
        last = now
        const t = (now - t0) / 1000
        nextComet -= dt
        if (nextComet <= 0) {
          spawnComet()
          nextComet = 12 + Math.random() * 16
        }
        frame(t, dt)
        raf = requestAnimationFrame(loop)
      }
      raf = requestAnimationFrame(loop)
    }
    return () => { cancelAnimationFrame(raf); ro.disconnect() }
  }, [reduce])
  return <canvas ref={ref} className="pointer-events-none absolute inset-0 h-full w-full" aria-hidden="true" />
}
