import { useEffect, useRef, useState } from 'react'
import { usePersonalize, ACCENTS } from '@/store/personalize'
import { useThemeStore } from '@/store/theme'
import { cursorCss, imageCursor } from '@/lib/cursorArt'

// Custom pointers. Rules (from the design review): the system I-beam always returns over text fields; custom pointers are
// off on touch screens and in forced-colours mode; Alt makes lagging styles instant; only transform/size of ONE fixed
// element is touched, from one requestAnimationFrame loop; reduced motion makes every style follow exactly.
const CLICKABLE = 'a,button,[role=button],[role=tab],[role=option],select,summary,label[for],input[type=checkbox],input[type=radio],input[type=range],[data-clickable],tr[class*=cursor-pointer]'
const TEXTUAL = 'input:not([type=checkbox]):not([type=radio]):not([type=range]):not([type=button]):not([type=submit]),textarea,[contenteditable=true],[contenteditable=""]'

export function CursorLayer() {
  const cursor = usePersonalize((s) => s.cursor)
  const size = usePersonalize((s) => s.cursorSize)
  const accent = usePersonalize((s) => s.accent)
  const motion = usePersonalize((s) => s.motion)
  const isDark = useThemeStore((s) => s.isDark)
  const reduce = useThemeStore((s) => s.reduceMotion)
  const ring = useRef<HTMLDivElement>(null)
  const dot = useRef<HTMLDivElement>(null)
  const hx = useRef<HTMLDivElement>(null)
  const vx = useRef<HTMLDivElement>(null)
  const read = useRef<HTMLDivElement>(null)

  const color = isDark ? ACCENTS[accent].dark : ACCENTS[accent].light
  const [fs, setFs] = useState(() => typeof document !== 'undefined' && !!document.fullscreenElement)
  useEffect(() => { const f = () => setFs(!!document.fullscreenElement); document.addEventListener('fullscreenchange', f); return () => document.removeEventListener('fullscreenchange', f) }, [])
  const root = typeof document !== 'undefined' ? document.documentElement : null

  // "cute arrow" = a real CSS cursor image on <html>; every other style hides the native pointer only where needed.
  useEffect(() => {
    if (!root) return
    const coarse = window.matchMedia?.('(pointer: coarse)').matches
    const forced = window.matchMedia?.('(forced-colors: active)').matches
    // in full screen only the full-screen element is drawn: the custom cursor would vanish with the real one hidden, so the real one returns
    const off = coarse || forced || cursor === 'system' || fs
    root.classList.remove('cursor-hidden', 'cursor-cute')
    root.style.removeProperty('--cursor-cute')
    if (off) return
    const img = imageCursor(cursor)
    if (img) {
      root.style.setProperty('--cursor-cute', cursorCss(img, color, size))
      root.classList.add('cursor-cute')
    } else if (cursor !== 'halo' && cursor !== 'trail') {
      root.classList.add('cursor-hidden')
    }
    return () => { root.classList.remove('cursor-hidden', 'cursor-cute'); root.style.removeProperty('--cursor-cute') }
  }, [cursor, size, color, root, fs])

  useEffect(() => {
    const coarse = window.matchMedia?.('(pointer: coarse)').matches
    const forced = window.matchMedia?.('(forced-colors: active)').matches
    if (coarse || forced || fs || cursor === 'system' || imageCursor(cursor)) return
    const el = ring.current
    if (!el) return
    const instantAlways = reduce || motion === 'off'
    let tx = -200, ty = -200, x = tx, y = ty, alt = false, down = false, raf = 0, visible = false
    let target: Element | null = null, text = false
    let bw = size, bh = size, br = size / 2         // box the ring is morphing to
    const lag = cursor === 'trail' ? 0.16 : cursor === 'morph' ? 0.28 : 1

    const place = () => {
      raf = 0
      const k = instantAlways || alt ? 1 : lag
      x += (tx - x) * k; y += (ty - y) * k
      const morphed = cursor === 'morph' && target
      let w = size, h = size, r = size / 2, cx = x, cy = y
      if (morphed && target) {
        const b = target.getBoundingClientRect()
        w = b.width + 8; h = b.height + 8
        r = parseFloat(getComputedStyle(target).borderTopLeftRadius) + 4 || 10
        cx = b.left + b.width / 2; cy = b.top + b.height / 2
        if (!instantAlways) { bw += (w - bw) * 0.35; bh += (h - bh) * 0.35; br += (r - br) * 0.35; w = bw; h = bh; r = br }
      } else if (cursor === 'morph') {
        bw += (size - bw) * 0.35; bh += (size - bh) * 0.35; br += (size / 2 - br) * 0.35; w = bw; h = bh; r = br
      }
      const scale = down ? 0.82 : 1
      el.style.width = `${w}px`; el.style.height = `${h}px`; el.style.borderRadius = `${r}px`
      el.style.transform = `translate3d(${cx - w / 2}px, ${cy - h / 2}px, 0) scale(${scale})`
      el.style.opacity = visible && !text ? '1' : '0'
      if (dot.current) { dot.current.style.transform = `translate3d(${tx - 2}px, ${ty - 2}px, 0)`; dot.current.style.opacity = visible && !text ? '1' : '0' }
      if (cursor === 'precision' && hx.current && vx.current && read.current) {
        hx.current.style.transform = `translate3d(0, ${ty}px, 0)`; vx.current.style.transform = `translate3d(${tx}px, 0, 0)`
        read.current.style.transform = `translate3d(${tx + 14}px, ${ty + 14}px, 0)`
        read.current.textContent = `${Math.round(tx)}, ${Math.round(ty)}`
        for (const n of [hx.current, vx.current, read.current]) n.style.opacity = visible && !text ? '1' : '0'
      }
      if (Math.abs(tx - x) > 0.3 || Math.abs(ty - y) > 0.3 || (cursor === 'morph' && (Math.abs(bw - w) > 0.5))) raf = requestAnimationFrame(place)
    }
    const kick = () => { if (!raf) raf = requestAnimationFrame(place) }
    const onMove = (e: PointerEvent) => {
      if (e.pointerType === 'touch') return
      tx = e.clientX; ty = e.clientY; visible = true; alt = e.altKey
      const t = e.target as Element | null
      text = !!t?.closest?.(TEXTUAL)
      target = t?.closest?.(CLICKABLE) ?? null
      if (cursor === 'halo' || cursor === 'brush' || cursor === 'trail') el.dataset.over = target ? '1' : '0'
      if (x < -100) { x = tx; y = ty }
      kick()
    }
    const onDown = () => { down = true; kick() }
    const onUp = () => { down = false; kick() }
    const onLeave = () => { visible = false; kick() }
    const onKey = (e: KeyboardEvent) => { alt = e.altKey }
    // capture phase: areas that stop pointer events for themselves still move the cursor
    window.addEventListener('pointermove', onMove, { passive: true, capture: true })
    window.addEventListener('pointerdown', onDown, { passive: true, capture: true })
    window.addEventListener('pointerup', onUp, { passive: true, capture: true })
    document.documentElement.addEventListener('pointerleave', onLeave)
    window.addEventListener('keydown', onKey); window.addEventListener('keyup', onKey)
    return () => {
      cancelAnimationFrame(raf)
      window.removeEventListener('pointermove', onMove, { capture: true }); window.removeEventListener('pointerdown', onDown, { capture: true }); window.removeEventListener('pointerup', onUp, { capture: true })
      document.documentElement.removeEventListener('pointerleave', onLeave)
      window.removeEventListener('keydown', onKey); window.removeEventListener('keyup', onKey)
    }
  }, [cursor, size, reduce, motion, fs])

  if (cursor === 'system' || imageCursor(cursor)) return null
  const edge = isDark ? '#0d1620' : '#ffffff'
  const base: React.CSSProperties = { position: 'fixed', left: 0, top: 0, pointerEvents: 'none', zIndex: 2147483000, opacity: 0, willChange: 'transform' }
  return (
    <div aria-hidden className="cursor-layer">
      {cursor !== 'precision' && (
        <div ref={ring} data-over="0" className="cursor-ring" data-style={cursor} style={{
          ...base, width: size, height: size, borderRadius: size / 2,
          // two-tone edge (accent + background outline) so it is visible on both themes
          border: `${cursor === 'brush' ? '1.5px dashed' : '2px solid'} ${color}`,
          boxShadow: cursor === 'brush' ? `0 0 0 1px ${edge}, inset 0 0 0 1px ${edge}` : `0 0 0 1px ${edge}, 0 0 ${size / 2}px ${color}66`,
          transition: 'opacity .15s, background-color .15s',
        }} />
      )}
      {(cursor === 'brush' || cursor === 'morph') && <div ref={dot} style={{ ...base, width: 4, height: 4, borderRadius: 2, background: color, boxShadow: `0 0 0 1px ${edge}` }} />}
      {cursor === 'precision' && (
        <>
          <div ref={hx} style={{ ...base, width: '100vw', height: 1, background: color, boxShadow: `0 0 0 .5px ${edge}`, transition: 'opacity .15s' }} />
          <div ref={vx} style={{ ...base, width: 1, height: '100vh', background: color, boxShadow: `0 0 0 .5px ${edge}`, transition: 'opacity .15s' }} />
          <div ref={read} className="num" style={{ ...base, fontSize: 11, fontWeight: 700, padding: '1px 5px', borderRadius: 4, color, background: edge, border: `1px solid ${color}`, transition: 'opacity .15s' }} />
        </>
      )}
    </div>
  )
}
