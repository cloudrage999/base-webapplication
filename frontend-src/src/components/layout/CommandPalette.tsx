import { useEffect, useMemo, useRef, useState } from 'react'
import * as DialogPrimitive from '@radix-ui/react-dialog'
import { Search, Keyboard, Compass } from 'lucide-react'
import { cn } from '@/lib/utils'
import { useTourStore } from '@/store/tour'
import { useCommandsStore, type Command } from '@/store/commands'
import { PRODUCT_TABS } from '@/app/product'

function score(c: Command, q: string): number {
  if (!q) return 1
  const hay = `${c.title} ${c.group} ${c.keywords ?? ''}`.toLowerCase()
  let i = 0
  let s = 0
  for (const ch of q.toLowerCase()) {
    const at = hay.indexOf(ch, i)
    if (at < 0) return 0
    s += at === i ? 3 : 1 // consecutive characters score higher
    i = at + 1
  }
  if (c.title.toLowerCase().startsWith(q.toLowerCase())) s += 10
  return s
}

export function CommandPalette() {
  const { open, setOpen, commands } = useCommandsStore()
  const [q, setQ] = useState('')
  const [idx, setIdx] = useState(0)
  const listRef = useRef<HTMLDivElement>(null)

  const all = useMemo(() => Object.values(commands).flat().filter((c) => !c.enabled || c.enabled()), [commands, open])
  const results = useMemo(
    () =>
      all
        .map((c) => ({ c, s: score(c, q) }))
        .filter((x) => x.s > 0)
        .sort((a, b) => b.s - a.s)
        .map((x) => x.c),
    [all, q],
  )

  useEffect(() => {
    if (open) {
      setQ('')
      setIdx(0)
    }
  }, [open])
  useEffect(() => setIdx(0), [q])
  // Esc must always close it, wherever focus is (a global key handler or a focused list item used to swallow it)
  useEffect(() => {
    if (!open) return
    const h = (e: KeyboardEvent) => { if (e.key === 'Escape') { e.stopPropagation(); setOpen(false) } }
    window.addEventListener('keydown', h, true)
    return () => window.removeEventListener('keydown', h, true)
  }, [open, setOpen])
  useEffect(() => {
    listRef.current?.querySelector('[data-active="true"]')?.scrollIntoView({ block: 'nearest' })
  }, [idx])

  const run = (c?: Command) => {
    if (!c) return
    setOpen(false)
    // let the dialog close (focus restore) before the command moves focus elsewhere
    setTimeout(c.run, 0)
  }

  let lastGroup = ''
  return (
    <DialogPrimitive.Root open={open} onOpenChange={setOpen}>
      <DialogPrimitive.Portal>
        <DialogPrimitive.Overlay className="fixed inset-0 z-[60] bg-slate-900/50 backdrop-blur-[2px] data-[state=open]:animate-in data-[state=open]:fade-in" />
        <DialogPrimitive.Content
          aria-describedby={undefined}
          className="fixed left-1/2 top-[14vh] z-[60] w-[min(640px,calc(100vw-24px))] -translate-x-1/2 overflow-hidden rounded-2xl border border-border bg-surface shadow-glow-lg data-[state=open]:animate-in data-[state=open]:fade-in data-[state=open]:zoom-in-95"
        >
          <DialogPrimitive.Title className="sr-only">Command palette</DialogPrimitive.Title>
          <div className="flex items-center gap-2 border-b border-border px-4">
            <Search className="h-4 w-4 text-gray-500" aria-hidden />
            <input
              autoFocus
              value={q}
              onChange={(e) => setQ(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'ArrowDown') { e.preventDefault(); setIdx((i) => Math.min(results.length - 1, i + 1)) }
                else if (e.key === 'ArrowUp') { e.preventDefault(); setIdx((i) => Math.max(0, i - 1)) }
                else if (e.key === 'Enter') { e.preventDefault(); run(results[idx]) }
                else if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); setOpen(false) }
              }}
              placeholder="Type a command or tab name…"
              role="combobox"
              aria-expanded="true"
              aria-controls="cmd-list"
              aria-activedescendant={results[idx] ? `cmd-${results[idx].id}` : undefined}
              className="h-12 flex-1 border-0 bg-transparent text-sm shadow-none outline-none focus:shadow-none focus:ring-0"
              style={{ boxShadow: 'none' }}
            />
            {/* a real button: clicking the Esc badge closes the palette, pressing the Esc key does too (see the capture listener above) */}
            <button type="button" onClick={() => setOpen(false)} aria-label="Close search" title="Close (Esc)" className="rounded border border-border px-1.5 py-0.5 text-[10px] text-gray-500 hover:bg-muted hover:text-gray-800">Esc</button>
          </div>
          <div id="cmd-list" ref={listRef} role="listbox" className="max-h-[55vh] overflow-y-auto p-1.5">
            {results.length === 0 && <p className="px-3 py-8 text-center text-sm text-gray-500">No matching command.</p>}
            {results.map((c, i) => {
              const header = c.group !== lastGroup ? c.group : null
              lastGroup = c.group
              const Icon = c.icon
              return (
                <div key={c.id}>
                  {header && !q && <div className="px-3 pb-1 pt-2 text-[10px] font-bold uppercase tracking-wider text-gray-500">{header}</div>}
                  <div
                    id={`cmd-${c.id}`}
                    role="option"
                    aria-selected={i === idx}
                    data-active={i === idx}
                    onMouseMove={() => setIdx(i)}
                    onClick={() => run(c)}
                    className={cn('flex cursor-pointer items-center gap-2.5 rounded-lg px-3 py-2 text-sm', i === idx ? 'bg-fill-primary/10 text-gray-900' : 'text-gray-700')}
                  >
                    {Icon && <Icon className="h-4 w-4 shrink-0 text-gray-500" />}
                    <span className="flex-1 truncate">{c.title}</span>
                    {q && <span className="text-[11px] text-gray-500">{c.group}</span>}
                    {c.hint && <kbd className="rounded border border-border px-1.5 py-0.5 text-[10px] text-gray-500">{c.hint}</kbd>}
                  </div>
                </div>
              )
            })}
          </div>
          <div className="flex items-center gap-3 border-t border-border px-4 py-2 text-[11px] text-gray-500">
            <span><kbd>↑↓</kbd> navigate</span>
            <span><kbd>↵</kbd> run</span>
            <button type="button" className="ms-auto flex items-center gap-1 font-semibold text-primary hover:text-gray-900" onClick={() => { setOpen(false); window.setTimeout(() => useTourStore.getState().start(), 150) }}>
              <Compass className="h-3 w-3" /> Quick tour
            </button>
            <button type="button" className="flex items-center gap-1 hover:text-gray-800" onClick={() => { setOpen(false); useCommandsStore.getState().setHelpOpen(true) }}>
              <Keyboard className="h-3 w-3" /> All shortcuts
            </button>
          </div>
        </DialogPrimitive.Content>
      </DialogPrimitive.Portal>
    </DialogPrimitive.Root>
  )
}

const SHORTCUTS: [string, string][] = [
  ['Ctrl + K', 'Command palette: go to a tab, switch light/dark, personalise, start the tour'],
  ['?', 'This help'],
  [['h', ...PRODUCT_TABS.map((t) => t.letter), 't', 'm', 'c', 'a', 'l'].join('  '), ['Home', ...PRODUCT_TABS.map((t) => t.label), 'Team Workspace', 'Monitoring', 'Configuration', 'Admin Panel', 'Logs'].join(' · ')],
  ['Alt + 1 … 9', 'Go to tab by position'],
  ['Esc', 'Close dialogs and menus'],
  ['← → Home End', 'Move between tabs when the tab bar has focus'],
]

export function ShortcutsHelp() {
  const { helpOpen, setHelpOpen } = useCommandsStore()
  return (
    <DialogPrimitive.Root open={helpOpen} onOpenChange={setHelpOpen}>
      <DialogPrimitive.Portal>
        <DialogPrimitive.Overlay className="fixed inset-0 z-[60] bg-slate-900/50 backdrop-blur-[2px]" />
        <DialogPrimitive.Content aria-describedby={undefined} className="fixed left-1/2 top-[16vh] z-[60] w-[min(560px,calc(100vw-24px))] -translate-x-1/2 rounded-2xl border border-border bg-surface p-5 shadow-glow-lg">
          <DialogPrimitive.Title className="mb-3 flex items-center gap-2 text-base font-bold"><Keyboard className="h-4 w-4" /> Keyboard shortcuts</DialogPrimitive.Title>
          <dl className="space-y-2 text-sm">
            {SHORTCUTS.map(([k, d]) => (
              <div key={k} className="flex items-start gap-3">
                <dt><kbd className="rounded border border-border bg-muted px-1.5 py-0.5 text-xs">{k}</kbd></dt>
                <dd className="text-gray-600">{d}</dd>
              </div>
            ))}
          </dl>
        </DialogPrimitive.Content>
      </DialogPrimitive.Portal>
    </DialogPrimitive.Root>
  )
}
