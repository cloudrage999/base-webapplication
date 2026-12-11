import { useCallback, useLayoutEffect, useRef, useState, type KeyboardEvent, type ReactNode } from 'react'
import type { LucideIcon } from 'lucide-react'
import { useHoverSwitch } from '@/lib/hoverSwitch'
import { usePersonalize } from '@/store/personalize'
import { cn } from '@/lib/utils'

export interface SlidingTab<T extends string> { id: T; label: ReactNode; icon?: LucideIcon; badge?: ReactNode; tip?: string; disabled?: boolean }

/** The tab strip of the whole application: ONE row, ONE highlight that glides from tab to tab. Hovering a tab moves the highlight
 *  to it and opens it after a short rest (no click needed); clicking and the arrow keys work too. The highlight is measured from
 *  the real buttons, so it follows resizes and font loads; a strip wider than its space scrolls sideways instead of wrapping. */
export function SlidingTabs<T extends string>({ tabs, value, onChange, ariaLabel, idPrefix, className, tabClassName, vertical = false }: {
  tabs: SlidingTab<T>[]; value: T; onChange: (id: T) => void; ariaLabel: string; idPrefix: string; className?: string; tabClassName?: string
  /** one column (a rail beside the content) instead of one row; same highlight, hover-to-open and keys */
  vertical?: boolean
}) {
  const bar = useRef<HTMLDivElement>(null)
  const refs = useRef<Record<string, HTMLButtonElement | null>>({})
  const subDelay = usePersonalize((p) => p.subTabDelay)
  const hs = useHoverSwitch<T>((id) => { if (id !== value) onChange(id) }, subDelay)
  const target = hs.hover && tabs.some((t) => t.id === hs.hover && !t.disabled) ? hs.hover : value
  const [box, setBox] = useState({ x: 0, y: 0, w: 0, h: 0, ready: false })
  // armed = the highlight glides; off for its first placement and whenever the strip comes back from a hidden tab, so it is
  // put straight on the selected tab instead of sliding in from the first one (hidden strips measure 0 x 0)
  const [armed, setArmed] = useState(false)
  const hiddenSeen = useRef(true)
  const measure = useCallback(() => {
    const el = refs.current[target]
    if (!el) return
    if (!el.offsetWidth) { hiddenSeen.current = true; return }               // inside a hidden tab: keep the last place
    if (hiddenSeen.current) { hiddenSeen.current = false; setArmed(false) }
    setBox((b) => (b.x === el.offsetLeft && b.y === el.offsetTop && b.w === el.offsetWidth && b.h === el.offsetHeight && b.ready ? b : { x: el.offsetLeft, y: el.offsetTop, w: el.offsetWidth, h: el.offsetHeight, ready: true }))
  }, [target])
  useLayoutEffect(() => {
    measure()
    const ro = typeof ResizeObserver !== 'undefined' ? new ResizeObserver(measure) : null
    if (bar.current) ro?.observe(bar.current)
    Object.values(refs.current).forEach((b) => b && ro?.observe(b))
    window.addEventListener('resize', measure)
    void document.fonts?.ready.then(measure)
    return () => { ro?.disconnect(); window.removeEventListener('resize', measure) }
  }, [measure, tabs.length])
  // keep the selected tab visible when the strip scrolls sideways
  useLayoutEffect(() => { const el = refs.current[value]; const b = bar.current; if (el && b && (b.scrollWidth > b.clientWidth || b.scrollHeight > b.clientHeight)) el.scrollIntoView({ block: 'nearest', inline: 'nearest' }) }, [value])
  // after a placement without glide is painted, turn the glide back on
  useLayoutEffect(() => { if (box.ready && !armed) { const r = requestAnimationFrame(() => requestAnimationFrame(() => setArmed(true))); return () => cancelAnimationFrame(r) } }, [box.ready, armed, box.x, box.w])

  const onKey = (e: KeyboardEvent) => {
    const live = tabs.filter((t) => !t.disabled)
    const i = live.findIndex((t) => t.id === value)
    const n = e.key === 'ArrowRight' || e.key === 'ArrowDown' ? (i + 1) % live.length : e.key === 'ArrowLeft' || e.key === 'ArrowUp' ? (i - 1 + live.length) % live.length : e.key === 'Home' ? 0 : e.key === 'End' ? live.length - 1 : -1
    if (n < 0) return
    e.preventDefault()
    onChange(live[n].id); refs.current[live[n].id]?.focus()
  }
  return (
    <div ref={bar} role="tablist" aria-label={ariaLabel} aria-orientation={vertical ? 'vertical' : 'horizontal'} onKeyDown={onKey} onPointerLeave={hs.leaveBar}
      className={cn('scrollbar-thin relative flex flex-nowrap gap-1.5 rounded-2xl border border-border bg-muted/40 p-1.5', vertical ? 'flex-col overflow-y-auto overflow-x-hidden' : 'overflow-x-auto', className)}>
      <span aria-hidden className={cn('pointer-events-none absolute left-0 top-0 z-0 rounded-xl bg-fill-primary shadow-glow', armed && 'transition-[transform,width,height] [transition-duration:240ms] [transition-timing-function:cubic-bezier(.22,1,.36,1)] motion-reduce:transition-none')}
        style={{ width: box.w, height: box.h, transform: `translate(${box.x}px, ${box.y}px)`, opacity: box.ready ? 1 : 0 }} />
      {tabs.map((t) => {
        const on = t.id === target; const Icon = t.icon
        return (
          <button key={t.id} ref={(el) => { refs.current[t.id] = el }} type="button" role="tab" id={`${idPrefix}-tab-${t.id}`} aria-selected={t.id === value} tabIndex={t.id === value ? 0 : -1}
            disabled={t.disabled} title={t.disabled ? t.tip : undefined} onClick={() => onChange(t.id)}
            onPointerEnter={(e) => { if (!t.disabled) hs.enter(t.id, e) }} onPointerLeave={hs.leaveTab}
            className={cn('relative z-10 flex shrink-0 items-center gap-2 whitespace-nowrap rounded-xl px-4 py-2.5 text-sm font-bold transition-colors duration-200 disabled:cursor-not-allowed disabled:opacity-40', vertical ? 'w-full justify-start' : 'flex-1 justify-center', on ? 'text-white' : 'text-gray-600 hover:text-gray-900', tabClassName)}>
            {Icon && <Icon className="h-4 w-4" aria-hidden />}{t.label}{t.badge}
          </button>
        )
      })}
    </div>
  )
}
