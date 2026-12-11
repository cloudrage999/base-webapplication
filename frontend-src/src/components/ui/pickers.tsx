import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { createPortal } from 'react-dom'
import { m, AnimatePresence } from 'motion/react'
import { CalendarDays, Check, ChevronDown, ChevronLeft, ChevronRight, Clock, Search } from 'lucide-react'
import { cn } from '@/lib/utils'

/* ─────────────────────────────────────────────────────────────────────────
   Shared floating panel: portal + fixed positioning (never clipped by a
   card's overflow), flips above the trigger when there's no room below,
   closes on outside click / Escape, follows scroll + resize.
   ───────────────────────────────────────────────────────────────────────── */
function useFloating(open: boolean, onClose: () => void, panelHeight: number, panelWidth = 0) {
  const triggerRef = useRef<HTMLElement | null>(null)
  const panelRef = useRef<HTMLDivElement | null>(null)
  const [pos, setPos] = useState<{ top: number; left: number; width: number; above: boolean; maxH?: number }>({ top: 0, left: 0, width: 0, above: false })

  const place = useCallback(() => {
    const el = triggerRef.current
    if (!el) return
    const r = el.getBoundingClientRect()
    const room = window.innerHeight - r.bottom, roomUp = r.top
    // open where it fits; when it fits neither way, on the side with more room, never taller than that room
    const above = room < panelHeight + 12 && roomUp > room
    // Keep a wide panel (the side-by-side date + time popup) on screen even when its trigger sits near the right edge.
    const left = panelWidth > 0 ? Math.max(8, Math.min(r.left, window.innerWidth - panelWidth - 8)) : r.left
    const top = above ? r.top - 6 : r.bottom + 6
    const maxH = Math.max(140, (above ? roomUp : room) - 16)
    setPos((p) => (p.top === top && p.left === left && p.width === r.width && p.above === above && p.maxH === maxH ? p : { top, left, width: r.width, above, maxH }))
  }, [panelHeight, panelWidth])

  useLayoutEffect(() => {
    if (open) place()
  }, [open, place])

  useEffect(() => {
    if (!open) return
    const down = (e: MouseEvent) => {
      const t = e.target as Node
      if (panelRef.current?.contains(t) || triggerRef.current?.contains(t)) return
      onClose()
    }
    const key = (e: KeyboardEvent) => e.key === 'Escape' && onClose()
    window.addEventListener('mousedown', down)
    window.addEventListener('keydown', key)
    // Follow page/ancestor scrolling -- but NOT scrolling that happens inside the panel itself
    // (the year list, the time wheels). The capture-phase listener used to fire for those too,
    // re-rendering the picker on every scroll tick, which re-ran the "scroll the selected year
    // into view" effect and fought the user's own scrolling (the jagged year list).
    const onScroll = (e: Event) => {
      if (e.target instanceof Node && panelRef.current?.contains(e.target)) return
      place()
    }
    window.addEventListener('resize', place)
    window.addEventListener('scroll', onScroll, true)
    return () => {
      window.removeEventListener('mousedown', down)
      window.removeEventListener('keydown', key)
      window.removeEventListener('resize', place)
      window.removeEventListener('scroll', onScroll, true)
    }
  }, [open, onClose, place])

  return { triggerRef, panelRef, pos }
}

function Panel({
  open, pos, panelRef, minWidth, children,
}: {
  open: boolean
  pos: { top: number; left: number; width: number; above: boolean; maxH?: number }
  panelRef: React.MutableRefObject<HTMLDivElement | null>
  minWidth?: number
  children: ReactNode
}) {
  return createPortal(
    <AnimatePresence>
      {open && (
        <m.div
          ref={panelRef}
          initial={{ opacity: 0, y: pos.above ? 6 : -6, scale: 0.97 }}
          animate={{ opacity: 1, y: 0, scale: 1 }}
          exit={{ opacity: 0, y: pos.above ? 6 : -6, scale: 0.97 }}
          transition={{ duration: 0.16, ease: [0.22, 1, 0.36, 1] }}
          style={{
            position: 'fixed',
            left: pos.left,
            // above: anchored by its bottom edge (a CSS transform here would be overwritten by the open/close animation)
            ...(pos.above ? { bottom: window.innerHeight - pos.top } : { top: pos.top }),
            maxHeight: pos.maxH,
            overflowY: 'auto',
            minWidth: Math.max(pos.width, minWidth ?? 0),
            transformOrigin: pos.above ? 'bottom left' : 'top left',
            zIndex: 9999,
            pointerEvents: 'auto',   // a modal dialog sets pointer-events:none on <body>; this portal lives there
          }}
          data-picker-panel
          className="overflow-hidden rounded-2xl border border-violet-200/70 bg-surface/95 shadow-[0_18px_50px_-12px_rgba(76,29,149,.45)] backdrop-blur-xl"
        >
          {children}
        </m.div>
      )}
    </AnimatePresence>,
    document.body,
  )
}

const triggerCls =
  'group flex h-10 w-full items-center gap-2 rounded-lg border border-input bg-surface px-3 text-start text-sm shadow-sm transition-all ' +
  'hover:border-violet-300 hover:shadow-md focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:cursor-not-allowed disabled:opacity-50 disabled:hover:border-input disabled:hover:shadow-sm'

/* ─────────────────────────────────────────────────────────────────────────
   Date helpers (strings are always local 'YYYY-MM-DD', never via UTC)
   ───────────────────────────────────────────────────────────────────────── */
const pad = (n: number) => String(n).padStart(2, '0')
const toStr = (y: number, m: number, d: number) => `${y}-${pad(m + 1)}-${pad(d)}`
function parseDate(s: string): { y: number; m: number; d: number } | null {
  const mt = /^(\d{4})-(\d{2})-(\d{2})$/.exec(s || '')
  return mt ? { y: +mt[1], m: +mt[2] - 1, d: +mt[3] } : null
}
const MONTHS = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December']
const WEEKDAYS = ['Mo', 'Tu', 'We', 'Th', 'Fr', 'Sa', 'Su']

// Scrollable year list. The selected year is centred ONCE when the list opens (by setting the
// container's scrollTop directly -- scrollIntoView also scrolls every ancestor, including the
// page, which is what made the old version jump). After that nothing touches the scroll
// position, so the wheel/drag/scrollbar scroll natively and smoothly.
function YearGrid({ selected, centerYear, onPick }: { selected: number; centerYear: number; onPick: (y: number) => void }) {
  const boxRef = useRef<HTMLDivElement>(null)
  useLayoutEffect(() => {
    const box = boxRef.current
    const cur = box?.querySelector<HTMLElement>('[data-selected="true"]')
    if (box && cur) box.scrollTop = cur.offsetTop - box.clientHeight / 2 + cur.offsetHeight / 2
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])
  return (
    <div ref={boxRef} className="relative grid max-h-[230px] grid-cols-4 gap-1.5 overflow-y-auto overscroll-contain p-1 [scrollbar-width:thin]">
      {Array.from({ length: 41 }, (_, i) => centerYear - 20 + i).map((y) => (
        <button
          key={y}
          type="button"
          data-selected={y === selected}
          onClick={() => onPick(y)}
          className={cn('rounded-lg py-1.5 text-sm font-semibold transition-colors', y === selected ? 'bg-violet-600 text-white shadow' : 'text-slate-600 hover:bg-violet-100')}
        >
          {y}
        </button>
      ))}
    </div>
  )
}

function Calendar({ value, onPick }: { value: string; onPick: (s: string) => void }) {
  const sel = parseDate(value)
  const today = new Date()
  const [view, setView] = useState(() => ({ y: sel?.y ?? today.getFullYear(), m: sel?.m ?? today.getMonth() }))
  const [yearMode, setYearMode] = useState(false)

  const cells = useMemo(() => {
    const first = new Date(view.y, view.m, 1)
    const lead = (first.getDay() + 6) % 7 // Monday-first
    const days = new Date(view.y, view.m + 1, 0).getDate()
    const out: (number | null)[] = Array(lead).fill(null)
    for (let d = 1; d <= days; d++) out.push(d)
    while (out.length % 7) out.push(null)
    return out
  }, [view])

  const shift = (delta: number) =>
    setView((v) => {
      const d = new Date(v.y, v.m + delta, 1)
      return { y: d.getFullYear(), m: d.getMonth() }
    })

  const isToday = (d: number) => view.y === today.getFullYear() && view.m === today.getMonth() && d === today.getDate()
  const isSel = (d: number) => sel && sel.y === view.y && sel.m === view.m && sel.d === d

  return (
    <div className="w-[292px] p-3">
      <div className="mb-2 flex items-center justify-between rounded-xl bg-fill-primary px-2 py-1.5 text-white shadow-md">
        <button type="button" onClick={() => shift(-1)} className="rounded-lg p-1.5 transition hover:bg-white/20" aria-label="Previous month">
          <ChevronLeft className="h-4 w-4" />
        </button>
        <button type="button" onClick={() => setYearMode((v) => !v)} className="rounded-lg px-3 py-1 text-sm font-bold tracking-wide transition hover:bg-white/20">
          {MONTHS[view.m]} {view.y}
        </button>
        <button type="button" onClick={() => shift(1)} className="rounded-lg p-1.5 transition hover:bg-white/20" aria-label="Next month">
          <ChevronRight className="h-4 w-4" />
        </button>
      </div>

      {yearMode ? (
        <YearGrid
          selected={view.y}
          centerYear={today.getFullYear()}
          onPick={(y) => {
            setView((v) => ({ ...v, y }))
            setYearMode(false)
          }}
        />
      ) : (
        <>
          <div className="mb-1 grid grid-cols-7 text-center text-[11px] font-bold uppercase text-violet-400">
            {WEEKDAYS.map((w) => (
              <span key={w} className="py-1">{w}</span>
            ))}
          </div>
          <div className="grid grid-cols-7 gap-y-0.5">
            {cells.map((d, i) =>
              d === null ? (
                <span key={i} />
              ) : (
                <button
                  key={i}
                  type="button"
                  onClick={() => onPick(toStr(view.y, view.m, d))}
                  className={cn(
                    'mx-auto flex h-9 w-9 items-center justify-center rounded-full text-sm font-semibold transition-all',
                    isSel(d)
                      ? 'bg-fill-primary text-white shadow-lg shadow-violet-400/50'
                      : isToday(d)
                        ? 'bg-violet-100 text-violet-700 ring-1 ring-violet-300 hover:bg-violet-200'
                        : 'text-slate-700 hover:bg-violet-100 hover:text-violet-700',
                  )}
                >
                  {d}
                </button>
              ),
            )}
          </div>
        </>
      )}

      <div className="mt-2 flex items-center justify-between border-t border-violet-100 pt-2 text-xs font-semibold">
        <button type="button" onClick={() => onPick(toStr(today.getFullYear(), today.getMonth(), today.getDate()))} className="rounded-lg px-2.5 py-1 text-violet-600 transition hover:bg-violet-100">
          Today
        </button>
        <button type="button" onClick={() => onPick('')} className="rounded-lg px-2.5 py-1 text-slate-400 transition hover:bg-slate-100 hover:text-slate-600">
          Clear
        </button>
      </div>
    </div>
  )
}

/** OK / Cancel row shared by every date / time picker: nothing is applied until OK is pressed; Cancel, Esc or a click outside discards. */
function PickerFooter({ onOk, onCancel, okDisabled }: { onOk: () => void; onCancel: () => void; okDisabled?: boolean }) {
  return (
    <div className="flex items-center justify-end gap-2 border-t border-violet-100 bg-violet-50/40 px-3 py-2 dark:bg-white/5">
      <button type="button" onClick={onCancel} className="rounded-lg border-2 border-gray-300 px-3.5 py-1.5 text-xs font-bold text-gray-700 transition hover:border-gray-400 hover:bg-muted">Cancel</button>
      <button type="button" disabled={okDisabled} onClick={onOk} className="inline-flex items-center gap-1 rounded-lg bg-gradient-to-r from-indigo-500 to-fuchsia-500 px-4 py-1.5 text-xs font-bold text-white shadow-md transition hover:brightness-110 disabled:opacity-40"><Check className="h-3.5 w-3.5" aria-hidden />OK</button>
    </div>
  )
}

/* ───────────── DatePicker ───────────── */
export function DatePicker({
  value, onChange, disabled, placeholder = 'Pick a date', className,
}: {
  value: string
  onChange: (v: string) => void
  disabled?: boolean
  placeholder?: string
  className?: string
}) {
  const [open, setOpen] = useState(false)
  const close = useCallback(() => setOpen(false), [])
  const { triggerRef, panelRef, pos } = useFloating(open, close, 420)
  const [draft, setDraft] = useState(value)
  const p = parseDate(value)
  return (
    <>
      <button
        type="button"
        disabled={disabled}
        ref={(el) => { triggerRef.current = el }}
        onClick={() => { if (!open) setDraft(value); setOpen((o) => !o) }}
        className={cn(triggerCls, className)}
      >
        <CalendarDays className="h-4 w-4 shrink-0 text-violet-500" />
        <span className={cn('flex-1 truncate', !p && 'text-gray-400')}>{p ? `${pad(p.d)} ${MONTHS[p.m].slice(0, 3)} ${p.y}` : placeholder}</span>
        <ChevronDown className={cn('h-4 w-4 text-gray-400 transition-transform', open && 'rotate-180')} />
      </button>
      <Panel open={open} pos={pos} panelRef={panelRef}>
        <Calendar value={draft} onPick={setDraft} />
        <PickerFooter onCancel={close} okDisabled={!parseDate(draft)} onOk={() => { onChange(draft); setOpen(false) }} />
      </Panel>
    </>
  )
}

/* ───────────── Time wheel ───────────── */
const ITEM_H = 34
function Wheel({ count, value, onChange, label }: { count: number; value: number; onChange: (n: number) => void; label: string }) {
  const ref = useRef<HTMLDivElement>(null)
  const settle = useRef<ReturnType<typeof setTimeout> | null>(null)
  const programmatic = useRef(false)

  useLayoutEffect(() => {
    const el = ref.current
    if (!el) return
    programmatic.current = true
    el.scrollTop = value * ITEM_H
    const t = setTimeout(() => (programmatic.current = false), 60)
    return () => clearTimeout(t)
  }, [value])

  const onScroll = () => {
    if (programmatic.current) return
    if (settle.current) clearTimeout(settle.current)
    settle.current = setTimeout(() => {
      const el = ref.current
      if (!el) return
      const n = Math.max(0, Math.min(count - 1, Math.round(el.scrollTop / ITEM_H)))
      if (n !== value) onChange(n)
    }, 90)
  }

  return (
    <div className="flex flex-col items-center">
      <span className="mb-1 text-[10px] font-bold uppercase tracking-wider text-violet-400">{label}</span>
      <div className="relative">
        <div className="pointer-events-none absolute inset-x-0 top-[68px] z-0 h-[34px] rounded-xl bg-gradient-to-r from-indigo-500/15 to-fuchsia-500/15 ring-1 ring-violet-300/60" />
        <div
          ref={ref}
          onScroll={onScroll}
          className="relative z-10 h-[170px] w-16 snap-y snap-mandatory overflow-y-scroll scroll-smooth py-[68px] [scrollbar-width:none] [&::-webkit-scrollbar]:hidden"
        >
          {Array.from({ length: count }, (_, i) => (
            <button
              key={i}
              type="button"
              onClick={() => onChange(i)}
              style={{ height: ITEM_H }}
              className={cn(
                'flex w-full snap-center items-center justify-center text-lg tabular-nums transition-all',
                i === value ? 'scale-110 font-extrabold text-violet-700' : 'font-medium text-slate-400 hover:text-slate-600',
              )}
            >
              {pad(i)}
            </button>
          ))}
        </div>
        <div className="pointer-events-none absolute inset-x-0 top-0 z-20 h-12 bg-gradient-to-b from-surface to-transparent" />
        <div className="pointer-events-none absolute inset-x-0 bottom-0 z-20 h-12 bg-gradient-to-t from-surface to-transparent" />
      </div>
    </div>
  )
}

function parseTime(s: string): [number, number, number] {
  const [h = '0', m = '0', sec = '0'] = (s || '').split(':')
  const c = (v: string, max: number) => Math.max(0, Math.min(max, parseInt(v, 10) || 0))
  return [c(h, 23), c(m, 59), c(sec, 59)]
}

function TimeWheels({ value, onChange }: { value: string; onChange: (v: string) => void }) {
  const [h, m, s] = parseTime(value)
  const emit = (hh: number, mm: number, ss: number) => onChange(`${pad(hh)}:${pad(mm)}:${pad(ss)}`)
  const setNow = () => {
    const n = new Date()
    emit(n.getHours(), n.getMinutes(), n.getSeconds())
  }
  return (
    <div className="p-3">
      <div className="flex items-start justify-center gap-1">
        <Wheel label="Hour" count={24} value={h} onChange={(n) => emit(n, m, s)} />
        <span className="mt-[84px] text-xl font-bold text-violet-300">:</span>
        <Wheel label="Min" count={60} value={m} onChange={(n) => emit(h, n, s)} />
        <span className="mt-[84px] text-xl font-bold text-violet-300">:</span>
        <Wheel label="Sec" count={60} value={s} onChange={(n) => emit(h, m, n)} />
      </div>
      <div className="mt-2 flex items-center justify-between border-t border-violet-100 pt-2 text-xs font-semibold">
        <button type="button" onClick={setNow} className="rounded-lg px-2.5 py-1 text-violet-600 transition hover:bg-violet-100">Now</button>
        <button type="button" onClick={() => emit(0, 0, 0)} className="rounded-lg px-2.5 py-1 text-slate-400 transition hover:bg-slate-100 hover:text-slate-600">00:00:00</button>
      </div>
    </div>
  )
}

/* ───────────── TimePicker ───────────── */
export function TimePicker({
  value, onChange, disabled, className,
}: {
  value: string
  onChange: (v: string) => void
  disabled?: boolean
  className?: string
}) {
  const [open, setOpen] = useState(false)
  const close = useCallback(() => setOpen(false), [])
  const { triggerRef, panelRef, pos } = useFloating(open, close, 350)
  const [draft, setDraft] = useState(value)
  const [h, m, s] = parseTime(value)
  return (
    <>
      <button type="button" disabled={disabled} ref={(el) => { triggerRef.current = el }} onClick={() => { if (!open) setDraft(value); setOpen((o) => !o) }} className={cn(triggerCls, className)}>
        <Clock className="h-4 w-4 shrink-0 text-fuchsia-500" />
        <span className="flex-1 font-mono tabular-nums">{pad(h)}:{pad(m)}:{pad(s)}</span>
        <ChevronDown className={cn('h-4 w-4 text-gray-400 transition-transform', open && 'rotate-180')} />
      </button>
      <Panel open={open} pos={pos} panelRef={panelRef} minWidth={230}>
        <TimeWheels value={draft} onChange={setDraft} />
        <PickerFooter onCancel={close} onOk={() => { onChange(draft); setOpen(false) }} />
      </Panel>
    </>
  )
}

/* ───────────── DateTimePicker ('YYYY-MM-DDTHH:MM:SS') ───────────── */
export function DateTimePicker({
  value, onChange, disabled, className,
}: {
  value: string
  onChange: (v: string) => void
  disabled?: boolean
  className?: string
}) {
  const [open, setOpen] = useState(false)
  const close = useCallback(() => setOpen(false), [])
  const { triggerRef, panelRef, pos } = useFloating(open, close, 450, 560)
  const [draft, setDraft] = useState(value)
  const [datePart = '', timePart = '00:00:00'] = (draft || '').split('T')
  const [vDate = '', vTime = '00:00:00'] = (value || '').split('T')
  const p = parseDate(vDate)
  const [h, m, s] = parseTime(vTime)
  const emit = (d: string, t: string) => setDraft(d ? `${d}T${t}` : '')
  return (
    <>
      <button type="button" disabled={disabled} ref={(el) => { triggerRef.current = el }} onClick={() => { if (!open) setDraft(value); setOpen((o) => !o) }} className={cn(triggerCls, className)}>
        <CalendarDays className="h-4 w-4 shrink-0 text-violet-500" />
        <span className={cn('flex-1 truncate', !p && 'text-gray-400')}>
          {p ? `${pad(p.d)} ${MONTHS[p.m].slice(0, 3)} ${p.y} · ${pad(h)}:${pad(m)}:${pad(s)}` : 'Pick date & time'}
        </span>
        <ChevronDown className={cn('h-4 w-4 text-gray-400 transition-transform', open && 'rotate-180')} />
      </button>
      <Panel open={open} pos={pos} panelRef={panelRef} minWidth={540}>
        {/* Date on the left, time wheels to its RIGHT (they used to be stacked underneath, which made the popup tall and awkward). */}
        <div className="flex items-stretch">
          <div className="min-w-0 flex-1">
            <Calendar value={datePart} onPick={(d) => emit(d, timePart)} />
          </div>
          <div className="flex shrink-0 flex-col justify-center border-s border-violet-100">
            <TimeWheels value={timePart} onChange={(t) => emit(datePart || toStr(new Date().getFullYear(), new Date().getMonth(), new Date().getDate()), t)} />
          </div>
        </div>
        <PickerFooter onCancel={close} okDisabled={!parseDate(datePart)} onOk={() => { onChange(draft); setOpen(false) }} />
      </Panel>
    </>
  )
}

/* ─────────────────────────────────────────────────────────────────────────
   Combobox: searchable, keyboard-navigable select with a styled popup.
   `allowCustom` lets the user keep a typed value that isn't in the list.
   ───────────────────────────────────────────────────────────────────────── */
export interface ComboOption {
  value: string
  label: string
  hint?: string
}

export function Combobox({
  value, onChange, options, disabled, className, placeholder = 'Select…', searchable, accent = 'violet', size = 'md',
}: {
  value: string
  onChange: (v: string) => void
  options: ComboOption[]
  disabled?: boolean
  className?: string
  placeholder?: string
  searchable?: boolean
  accent?: 'violet' | 'amber' | 'sky' | 'emerald'
  size?: 'sm' | 'md'
}) {
  const [open, setOpen] = useState(false)
  const [query, setQuery] = useState('')
  const [active, setActive] = useState(0)
  const close = useCallback(() => { setOpen(false); setQuery('') }, [])
  const { triggerRef, panelRef, pos } = useFloating(open, close, 300)
  const listRef = useRef<HTMLDivElement>(null)
  const inputRef = useRef<HTMLInputElement>(null)
  const showSearch = searchable ?? options.length > 8

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase()
    return q ? options.filter((o) => o.label.toLowerCase().includes(q) || o.value.toLowerCase().includes(q) || o.hint?.toLowerCase().includes(q)) : options
  }, [options, query])

  const current = options.find((o) => o.value === value)

  useEffect(() => {
    if (!open) return
    setActive(Math.max(0, filtered.findIndex((o) => o.value === value)))
    if (showSearch) setTimeout(() => inputRef.current?.focus(), 20)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open])

  useEffect(() => {
    listRef.current?.querySelector<HTMLElement>(`[data-i="${active}"]`)?.scrollIntoView({ block: 'nearest' })
  }, [active])

  const pick = (o: ComboOption) => {
    onChange(o.value)
    close()
  }

  const onKey = (e: React.KeyboardEvent) => {
    if (e.key === 'ArrowDown') { e.preventDefault(); setActive((a) => Math.min(filtered.length - 1, a + 1)) }
    else if (e.key === 'ArrowUp') { e.preventDefault(); setActive((a) => Math.max(0, a - 1)) }
    else if (e.key === 'Enter') { e.preventDefault(); if (filtered[active]) pick(filtered[active]) }
    else if (e.key === 'Escape') close()
  }

  const ring = { violet: 'hover:border-violet-300', amber: 'border-amber-200 hover:border-amber-400', sky: 'border-sky-200 hover:border-sky-400', emerald: 'border-emerald-200 hover:border-emerald-400' }[accent]
  const activeBg = { violet: 'bg-violet-100 text-violet-800', amber: 'bg-amber-100 text-amber-800', sky: 'bg-sky-100 text-sky-800', emerald: 'bg-emerald-100 text-emerald-800' }[accent]
  const checkCol = { violet: 'text-violet-600', amber: 'text-amber-600', sky: 'text-sky-600', emerald: 'text-emerald-600' }[accent]

  return (
    <>
      <button
        type="button"
        disabled={disabled}
        ref={(el) => { triggerRef.current = el }}
        onClick={() => setOpen((o) => !o)}
        onKeyDown={(e) => { if (!open && (e.key === 'ArrowDown' || e.key === 'Enter')) { e.preventDefault(); setOpen(true) } }}
        aria-haspopup="listbox" aria-expanded={open}
        className={cn(triggerCls, ring, size === 'sm' && 'h-9 px-2 text-xs', className)}
      >
        <span className={cn('flex-1 truncate', !current && 'text-gray-400')}>{current ? current.label : value || placeholder}</span>
        <ChevronDown className={cn('h-4 w-4 shrink-0 text-gray-400 transition-transform', open && 'rotate-180')} />
      </button>
      <Panel open={open} pos={pos} panelRef={panelRef} minWidth={180}>
        <div onKeyDown={onKey} className="w-full">
          {showSearch && (
            <div className="flex items-center gap-2 border-b border-violet-100 px-3 py-2">
              <Search className="h-4 w-4 text-violet-400" />
              <input
                ref={inputRef}
                value={query}
                onChange={(e) => { setQuery(e.target.value); setActive(0) }}
                placeholder="Search…"
                className="w-full bg-transparent text-sm outline-none !shadow-none !ring-0 placeholder:text-gray-400"
              />
            </div>
          )}
          <div ref={listRef} role="listbox" className="max-h-64 overflow-y-auto p-1.5">
            {filtered.length === 0 && <div className="px-3 py-4 text-center text-sm text-gray-400">No matches</div>}
            {filtered.map((o, i) => (
              <button
                key={`${o.value}-${i}`}
                type="button"
                role="option"
                aria-selected={o.value === value}
                data-i={i}
                onMouseEnter={() => setActive(i)}
                onClick={() => pick(o)}
                className={cn(
                  'flex w-full items-center gap-2 rounded-lg px-3 py-2 text-start text-sm transition-colors',
                  i === active ? activeBg : 'text-slate-700',
                  o.value === value && 'font-bold',
                )}
              >
                <span className="flex-1 truncate">{o.label}</span>
                {o.hint && <span className="shrink-0 text-[11px] text-gray-400">{o.hint}</span>}
                {o.value === value && <Check className={cn('h-4 w-4 shrink-0', checkCol)} />}
              </button>
            ))}
          </div>
        </div>
      </Panel>
    </>
  )
}
