import { lazy, Suspense, useEffect, useRef, useState, type ReactNode } from 'react'
import { createPortal } from 'react-dom'
import { create } from 'zustand'
import type { ComponentProps } from 'react'
import type { HubLinkVisual as HubLinkVisualT } from './HubLinkVisual'

// Keep-alive for the dashboard hub-link scene. The 3D scene (its WebGL context, compiled shaders, textures, geometry) is expensive to build, so it is built
// ONCE per login and then simply moved: while the Dashboard is open the scene's container sits inside the Dashboard card; when you go to another tab the
// container is parked off-screen (the render loop pauses by itself, nothing is drawn), and coming back puts the same live scene back: no rebuild.
// The scene is not built at all until the Dashboard has shown it once.

type HubProps = ComponentProps<typeof HubLinkVisualT>
interface KeepState { props: HubProps | null; active: boolean; set: (p: HubProps) => void; activate: () => void }
const useKeep = create<KeepState>((set) => ({ props: null, active: false, set: (props) => set({ props }), activate: () => set({ active: true }) }))

let host: HTMLDivElement | null = null
// Parked host: attached to <body> far off-screen at a real size, so the WebGL scene can be built (shaders compiled, textures and geometry
// uploaded) while the person is still on the login page. Once the Dashboard takes it, it is laid out normally inside the card.
const PARKED: Partial<CSSStyleDeclaration> = { position: 'fixed', left: '-12000px', top: '0px', width: '1100px', height: '640px', pointerEvents: 'none' }
const DOCKED: Partial<CSSStyleDeclaration> = { position: 'static', left: '', top: '', width: '100%', height: '', pointerEvents: '' }
const getHost = () => { if (!host) { host = document.createElement('div'); host.dataset.hubHost = '1'; Object.assign(host.style, PARKED) } return host }

/** Called by the login page: builds the dashboard scene now (idle ratings, no hub), so it is ready the moment the Dashboard opens. */
export function warmHub(): void {
  const st = useKeep.getState()
  if (st.active) return
  st.set({ hub: 'idle', sender: 'idle', receiver: 'idle', hubName: null, sendRate: 0, recvRate: 0 } as HubProps)
  const h = getHost()
  if (!h.parentNode) document.body.appendChild(h)
  st.activate()
}

const Visual = lazy(() => import('./HubLinkVisual').then((m) => ({ default: m.HubLinkVisual })))

/** Mounted once in the app shell: renders the scene into the parked container. */
export function HubKeepAlive(): ReactNode {
  const active = useKeep((s) => s.active), props = useKeep((s) => s.props)
  if (!active || !props) return null
  return createPortal(<Suspense fallback={null}><Visual {...props} /></Suspense>, getHost())
}

/** Used by the Dashboard: a placeholder of the right height that the live scene is moved into (when it is near the screen). */
export function HubSlot({ height, ...props }: HubProps & { height: string }): ReactNode {
  const slot = useRef<HTMLDivElement>(null)
  const [near, setNear] = useState(true)   // the scene sits at the top of the Dashboard: start building it at once, not after an observer round-trip
  const setProps = useKeep((s) => s.set), activate = useKeep((s) => s.activate)
  useEffect(() => { setProps(props as HubProps) })                // the newest statuses and rates, every render
  useEffect(() => {
    const el = slot.current
    if (near || !el) return
    const io = new IntersectionObserver((e) => { if (e.some((x) => x.isIntersecting)) { setNear(true); io.disconnect() } }, { rootMargin: '600px 0px' })
    io.observe(el)
    return () => io.disconnect()
  }, [near])
  useEffect(() => {
    const el = slot.current
    if (!near || !el) return
    activate()
    const h = getHost()
    Object.assign(h.style, DOCKED)
    el.appendChild(h)
    return () => { if (h.parentNode === el) el.removeChild(h) }   // parked: detached, but still alive in memory
  }, [near, activate])
  return <div ref={slot} className="grid place-items-center rounded-xl bg-[#04041a] text-xs text-slate-400" style={{ minHeight: height }}>{near ? null : '3D space'}</div>
}
