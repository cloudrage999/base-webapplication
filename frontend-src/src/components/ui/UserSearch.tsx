import { useEffect, useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Search } from 'lucide-react'
import { apiFetch } from '@/lib/api'
import { UserAvatar } from '@/components/team/UserAvatar'
import { cn } from '@/lib/utils'

interface Hit { user_id: number; username: string; member?: boolean }
const hue = (n: string) => { let h = 0; for (const ch of n) h = (h * 31 + ch.charCodeAt(0)) % 360; return h }

/** Type a few letters of a username, pick the person from the list.  Used wherever one user needs to find another
 *  (start a chat, add a group member, assign a task).  `groupId` greys out people who are already in that group. */
export function UserSearch({ onPick, placeholder = 'Search a username…', groupId, exclude = [], autoFocus, className, clearOnPick = true }: {
  onPick: (u: { user_id: number; username: string }) => void; placeholder?: string; groupId?: number | null; exclude?: string[]; autoFocus?: boolean; className?: string; clearOnPick?: boolean
}) {
  const [q, setQ] = useState('')
  const [dq, setDq] = useState('')
  const [open, setOpen] = useState(false)
  const [at, setAt] = useState(0)
  const box = useRef<HTMLDivElement>(null)
  useEffect(() => { const t = setTimeout(() => setDq(q.trim()), 180); return () => clearTimeout(t) }, [q])
  useEffect(() => { const f = (e: MouseEvent) => { if (!box.current?.contains(e.target as Node)) setOpen(false) }; document.addEventListener('mousedown', f); return () => document.removeEventListener('mousedown', f) }, [])
  const res = useQuery({
    queryKey: ['ws', 'usersearch', dq, groupId ?? null],
    queryFn: () => apiFetch<{ items: Hit[] }>(`/api/workspace/users?limit=8&q=${encodeURIComponent(dq)}${groupId ? `&group_id=${groupId}` : ''}`),
    enabled: open && dq.length > 0, staleTime: 15000,
  })
  const skip = new Set(exclude.map((x) => x.toLowerCase()))
  const items = (res.data?.items ?? []).filter((u) => !skip.has(u.username.toLowerCase()))
  useEffect(() => setAt(0), [dq])
  const pick = (u: Hit) => { if (u.member) return; onPick(u); setOpen(false); if (clearOnPick) setQ(''); else setQ(u.username) }
  return (
    <div ref={box} className={cn('relative', className)}>
      <Search className="pointer-events-none absolute start-2.5 top-1/2 h-4 w-4 -translate-y-1/2 text-gray-500" aria-hidden />
      <input autoFocus={autoFocus} value={q} maxLength={50} placeholder={placeholder} role="combobox" aria-expanded={open && dq.length > 0} aria-autocomplete="list" aria-label={placeholder}
        className="h-9 w-full rounded-md border border-input bg-surface ps-8 pe-2 text-sm"
        onChange={(e) => { setQ(e.target.value); setOpen(true) }} onFocus={() => setOpen(true)}
        onKeyDown={(e) => {
          if (e.key === 'ArrowDown') { e.preventDefault(); setAt((a) => Math.min(a + 1, items.length - 1)) }
          else if (e.key === 'ArrowUp') { e.preventDefault(); setAt((a) => Math.max(a - 1, 0)) }
          else if (e.key === 'Enter' && items[at]) { e.preventDefault(); pick(items[at]) }
          else if (e.key === 'Escape') setOpen(false)
        }} />
      {open && dq.length > 0 && (
        <ul role="listbox" className="absolute z-50 mt-1 max-h-60 w-full overflow-auto rounded-xl border border-border bg-surface p-1 shadow-xl">
          {res.isLoading && <li className="px-3 py-2 text-xs text-gray-500">Searching…</li>}
          {res.isError && <li className="px-3 py-2 text-xs text-danger">Search failed</li>}
          {!res.isLoading && !res.isError && items.length === 0 && <li className="px-3 py-2 text-xs text-gray-500">No user matches “{dq}”</li>}
          {items.map((u, n) => (
            <li key={u.user_id} role="option" aria-selected={n === at} aria-disabled={u.member}>
              <button type="button" disabled={u.member} onMouseEnter={() => setAt(n)} onClick={() => pick(u)}
                className={`flex w-full items-center gap-2 rounded-lg px-2 py-1.5 text-start text-sm disabled:opacity-50 ${n === at ? 'bg-muted' : ''}`}>
                <UserAvatar name={u.username} color={`hsl(${hue(u.username)} 65% 48%)`} size={26} />
                <span className="min-w-0 flex-1 truncate font-semibold">{u.username}</span>
                {u.member && <span className="text-[11px] text-gray-500">already in</span>}
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}
