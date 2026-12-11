import { useEffect, useRef } from 'react'
import { addAfterEffect, useThree } from '@react-three/fiber'
import { useThemeStore } from '@/store/theme'

// Cached picture of the scene: once a scene has really been drawn, one small JPEG of it is kept in the browser. On the next visit or refresh that picture is shown
// at once (the scene itself is then built behind it and cross-faded in), so the dashboard never starts from an empty backdrop.
const SNAP_VER = 'v46'   // v45: older pictures could be taken while the canvas was still portrait/tiny and then looked zoomed-in on the next visit
const snapKey = (look: string, light: boolean) => `ms.scenesnap.${SNAP_VER}.${look}.${light ? 'l' : 'd'}`
/** Pre-rendered pictures that ship with the app (public/worlds/poster-<look>-<d|l>.jpg): used until this browser has made its own, so even the very first visit shows the scene at once. */
export const shippedPoster = (look: string, light: boolean) => `${import.meta.env.BASE_URL}worlds/poster-${look}-${light ? 'l' : 'd'}.jpg`
export const readSnap = (look: string, light: boolean): string | null => { try { return localStorage.getItem(snapKey(look, light)) } catch { return null } }

/** Inside a Canvas: after the scene has been visible for a moment, stores a 720 px wide JPEG of it (only when there is none yet for this look and theme). */
export function SnapShooter({ look, light, ready }: { look: 'systems' | 'cosmos'; light: boolean; ready: boolean }) {
  const gl = useThree((s) => s.gl)
  const frames = useRef(0)
  useEffect(() => {
    if (!ready || readSnap(look, light)) return
    frames.current = 0
    const off = addAfterEffect(() => {
      if (++frames.current < 90) return
      off()
      try {
        const src = gl.domElement
        if (!src.width || !src.height) return
        const ar = src.width / src.height
        if (ar < 1.15 || ar > 2.8 || src.width < 500) return        // only a properly landscape, full-size frame is worth keeping
        const w = 720, h = Math.round((w * src.height) / src.width), c = document.createElement('canvas'); c.width = w; c.height = h
        c.getContext('2d')?.drawImage(src, 0, 0, w, h)
        const url = c.toDataURL('image/jpeg', 0.7)
        if (url.length > 1000 && url.length < 400_000) localStorage.setItem(snapKey(look, light), url)
      } catch { /* storage full or blocked: no cached picture, nothing else changes */ }
    })
    return off
  }, [gl, look, light, ready])
  return null
}

/** What is shown while a 3D look is being fetched and built: plain CSS shapes in the scene's own colours (soft sky, out-of-focus lights, the glossy desk), no text,
 *  no flat map. The same element is used for every loading stage and for the cross-fade, so nothing "changes picture" while the scene appears. */
export function ScenePoster({ look, height }: { look: 'systems' | 'cosmos'; height?: string }) {
  const light = !useThemeStore((s) => s.isDark)
  const snap = readSnap(look, light) ?? (look === 'systems' ? shippedPoster(look, light) : null)
  const sty = { height: height ?? '100%', width: '100%' }
  if (snap) return <div aria-hidden style={{ ...sty, background: `center / cover no-repeat url("${snap}")` }} />
  if (look === 'cosmos') return <div aria-hidden style={{ ...sty, background: light ? 'radial-gradient(ellipse at 50% 40%, #f4f7ff, #e6edfc 70%)' : 'radial-gradient(ellipse at 30% 30%, #1a1450 0%, #080a2e 45%, #04041a 100%)' }} />
  const sky = light ? 'linear-gradient(180deg,#8cbcf0 0%,#c5def5 55%,#f5e6d0 100%)' : 'linear-gradient(180deg,#04061a 0%,#0e1244 55%,#1a2a6e 100%)'
  return (
    <div aria-hidden className="relative overflow-hidden" style={{ ...sty, background: sky }}>
      {[['12%', '18%', '#ff9a5a'], ['30%', '10%', '#5a8aff'], ['58%', '16%', '#ff6aa0'], ['78%', '8%', '#7affd0'], ['90%', '24%', '#c07aff'], ['44%', '30%', '#ffc27a']].map(([l, t, c], i) => <div key={i} className="absolute rounded-full" style={{ left: l, top: t, width: 70, height: 70, background: c, opacity: light ? 0.2 : 0.28, filter: 'blur(14px)' }} />)}
      <div className="absolute inset-x-0 bottom-0" style={{ height: '36%', background: light ? 'linear-gradient(180deg,#c9d6e6,#9fb0c6)' : 'repeating-linear-gradient(90deg,#12447a55 0 2px,transparent 2px 60px),repeating-linear-gradient(0deg,#12447a55 0 2px,transparent 2px 40px),#050a1c', boxShadow: light ? '0 -2px 0 #7aa7d8' : '0 -2px 14px #38bdf8aa' }} />
    </div>
  )
}
