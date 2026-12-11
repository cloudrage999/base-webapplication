import { useEffect, useLayoutEffect, useRef, useState, type HTMLAttributes, type ReactNode } from 'react'
import { createPortal } from 'react-dom'
import { create } from 'zustand'

/** One right-click menu for the whole app (Telegram-style).  Any element gets one with
 *    <div {...ctxMenu(() => [{ label: 'Leave group', icon: LogOut, danger: true, onSelect: leave }])}>
 *  The menu is a single portal mounted once (ContextMenuHost in AppShell), opens at the pointer, stays inside the window, closes on
 *  Escape / outside click / scroll / resize, and works with the keyboard (Menu key or Shift+F10 open it, arrows move, Enter picks).
 *  A browser's own menu is left alone on inputs, links and when text is selected, so copy/paste keeps working. */
export interface CtxItem { label: string; icon?: (p: { className?: string }) => ReactNode; onSelect?: () => void; danger?: boolean; disabled?: boolean; hint?: string; separatorBefore?: boolean }
interface St { open: boolean; x: number; y: number; items: CtxItem[]; show: (x: number, y: number, items: CtxItem[]) => void; hide: () => void }
export const useCtx = create<St>((set) => ({ open: false, x: 0, y: 0, items: [], show: (x, y, items) => set({ open: true, x, y, items }), hide: () => set({ open: false }) }))

const nativeOk = (t: EventTarget | null) => {
  const el = t as HTMLElement | null
  if (!el?.closest) return false
  if (el.closest('input, textarea, select, [contenteditable="true"], a[href]')) return true
  const sel = window.getSelection?.()
  return !!sel && !sel.isCollapsed && String(sel).trim().length > 0
}

export function ctxMenu(items: () => (CtxItem | null | false | undefined)[]): Pick<HTMLAttributes<HTMLElement>, 'onContextMenu'> {
  return {
    onContextMenu: (e) => {
      if (nativeOk(e.target)) return
      const list = items().filter(Boolean) as CtxItem[]
      if (!list.length) return
      e.preventDefault(); e.stopPropagation()
      const r = (e.currentTarget as HTMLElement).getBoundingClientRect()
      const keyboard = e.clientX === 0 && e.clientY === 0                      // the Menu key reports 0,0
      useCtx.getState().show(keyboard ? r.left + 16 : e.clientX, keyboard ? r.top + 16 : e.clientY, list)
    },
  }
}

export function ContextMenuHost() {
  const { open, x, y, items, hide } = useCtx()
  const ref = useRef<HTMLDivElement>(null)
  const [pos, setPos] = useState({ x, y })
  const [idx, setIdx] = useState(-1)
  useLayoutEffect(() => {
    if (!open) return
    const el = ref.current
    const w = el?.offsetWidth ?? 200, h = el?.offsetHeight ?? 200
    setPos({ x: Math.max(4, Math.min(x, window.innerWidth - w - 4)), y: Math.max(4, Math.min(y, window.innerHeight - h - 4)) })
    setIdx(-1)
  }, [open, x, y, items])
  useEffect(() => {
    if (!open) return
    const off = () => hide()
    const key = (e: KeyboardEvent) => {
      const ok = items.map((i, n) => (i.disabled ? -1 : n)).filter((n) => n >= 0)
      if (e.key === 'Escape') { e.preventDefault(); hide() }
      else if (e.key === 'ArrowDown' || e.key === 'ArrowUp') { e.preventDefault(); const at = ok.indexOf(idx); const nx = e.key === 'ArrowDown' ? (at + 1) % ok.length : (at <= 0 ? ok.length - 1 : at - 1); setIdx(ok[nx]) }
      else if (e.key === 'Enter' && idx >= 0) { e.preventDefault(); const it = items[idx]; hide(); it.onSelect?.() }
    }
    const down = (e: MouseEvent) => { if (!ref.current?.contains(e.target as Node)) hide() }
    window.addEventListener('keydown', key); window.addEventListener('mousedown', down, true)
    window.addEventListener('scroll', off, true); window.addEventListener('resize', off); window.addEventListener('blur', off)
    return () => { window.removeEventListener('keydown', key); window.removeEventListener('mousedown', down, true); window.removeEventListener('scroll', off, true); window.removeEventListener('resize', off); window.removeEventListener('blur', off) }
  }, [open, items, idx, hide])
  if (!open) return null
  return createPortal(
    <div ref={ref} role="menu" aria-label="Actions" style={{ left: pos.x, top: pos.y }} onContextMenu={(e) => e.preventDefault()}
      className="fixed z-[400] min-w-[12rem] max-w-[18rem] animate-in fade-in zoom-in-95 rounded-xl border border-border bg-surface p-1 text-sm shadow-xl duration-100">
      {items.map((it, n) => (
        <div key={n}>
          {it.separatorBefore && n > 0 && <div className="my-1 h-px bg-border" role="separator" />}
          <button role="menuitem" disabled={it.disabled} onMouseEnter={() => setIdx(n)} onClick={() => { hide(); it.onSelect?.() }}
            className={`flex w-full items-center gap-2 rounded-lg px-2.5 py-1.5 text-start disabled:opacity-40 ${idx === n ? 'bg-muted' : ''} ${it.danger ? 'text-danger' : 'text-foreground'}`}>
            {it.icon ? <it.icon className="h-4 w-4 shrink-0" /> : <span className="w-4" />}
            <span className="min-w-0 flex-1 truncate">{it.label}</span>
            {it.hint && <span className="text-[11px] text-gray-500">{it.hint}</span>}
          </button>
        </div>
      ))}
    </div>, document.body)
}
