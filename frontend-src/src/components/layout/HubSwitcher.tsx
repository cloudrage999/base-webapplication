import { useEffect, useRef, useState } from 'react'
import { ChevronDown, Plug, Plus } from 'lucide-react'
import { useSessionStore } from '@/store/session'
import { refreshLiveHubs } from '@/lib/session-sync'
import { cn } from '@/lib/utils'

/** Hub chip + dropdown of every session I have running. Pick one to make all tabs look at it; the others keep running
 *  (sends, bulk jobs, responses) on the server and are restored when I switch back. */
export function HubSwitcher({ onManage }: { onManage: () => void }) {
  const currentHubName = useSessionStore((s) => s.currentHubName)
  const hubConnected = useSessionStore((s) => s.hubConnected)
  const liveHubs = useSessionStore((s) => s.liveHubs)
  const switchHub = useSessionStore((s) => s.switchHub)
  const [open, setOpen] = useState(false)
  const box = useRef<HTMLDivElement>(null)
  const names = Object.keys(liveHubs).sort()

  useEffect(() => {
    const t = setInterval(() => { if (!document.hidden) void refreshLiveHubs() }, 30000)
    void refreshLiveHubs()
    return () => clearInterval(t)
  }, [])
  useEffect(() => {
    if (!open) return
    const h = (e: MouseEvent) => { if (!box.current?.contains(e.target as Node)) setOpen(false) }
    const k = (e: KeyboardEvent) => { if (e.key === 'Escape') setOpen(false) }
    document.addEventListener('mousedown', h); document.addEventListener('keydown', k)
    return () => { document.removeEventListener('mousedown', h); document.removeEventListener('keydown', k) }
  }, [open])

  const dot = (st: string) => (st === 'active' ? 'bg-st-accepted' : st === 'connecting' || st === 'clearing_backlog' ? 'bg-amber-500' : 'bg-gray-400')
  return (
    <div ref={box} className="relative">
      <button type="button" onClick={() => setOpen((o) => !o)} aria-haspopup="listbox" aria-expanded={open}
        title={names.length > 1 ? `${names.length} sessions running — switch` : undefined}
        className={cn('flex items-center gap-1.5 rounded-lg px-2 py-1 text-xs font-semibold hover:bg-muted', hubConnected ? 'text-st-accepted' : 'text-amber-700')}>
        <span className={cn('h-2 w-2 shrink-0 rounded-full', hubConnected ? 'bg-st-accepted' : 'bg-amber-600')} aria-hidden />
        <Plug className="h-3.5 w-3.5" aria-hidden />
        <span className="max-w-[160px] truncate">{currentHubName || 'No hub'}</span>
        {names.length > 1 && <span className="rounded-full bg-muted px-1.5 text-[10px] text-gray-600">{names.length}</span>}
        <ChevronDown className="h-3 w-3 opacity-60" aria-hidden />
      </button>
      {open && (
        <div role="listbox" className="absolute start-0 top-full z-50 mt-1 w-64 rounded-xl border border-border bg-surface p-1 shadow-card">
          <div className="px-2 py-1 text-[10px] font-bold uppercase tracking-wide text-gray-500">My running sessions</div>
          {names.length === 0 && <div className="px-2 py-2 text-xs text-gray-500">No session running.</div>}
          {names.map((h) => (
            <button key={h} type="button" role="option" aria-selected={h === currentHubName}
              onClick={() => { switchHub(h); setOpen(false) }}
              className={cn('flex w-full items-center gap-2 rounded-lg px-2 py-1.5 text-start text-xs hover:bg-muted', h === currentHubName && 'bg-muted font-bold')}>
              <span className={cn('h-2 w-2 rounded-full', dot(liveHubs[h]))} aria-hidden />
              <span className="min-w-0 flex-1 truncate">{h}</span>
              <span className="text-[10px] text-gray-500">{h === currentHubName ? 'viewing' : liveHubs[h]}</span>
            </button>
          ))}
          <button type="button" onClick={() => { setOpen(false); onManage() }} className="mt-1 flex w-full items-center gap-2 rounded-lg border-t border-border px-2 py-1.5 text-xs font-semibold text-indigo-600 hover:bg-muted">
            <Plus className="h-3.5 w-3.5" /> Connect another hub…
          </button>
        </div>
      )}
    </div>
  )
}
