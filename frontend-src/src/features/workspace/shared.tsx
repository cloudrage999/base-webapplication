import { useEffect, useRef, useState, type ReactNode } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { Badge } from '@/components/ui/badge'
import { cn } from '@/lib/utils'
import { ExternalLink } from 'lucide-react'
import { canOpen, openTarget } from '@/lib/openTarget'
import { libraryKind, threadTarget } from '@/app/registry'
import type { Member, Thread } from './api'

export function Empty({ children }: { children: ReactNode }) {
  return <p className="py-6 text-center text-sm text-gray-500">{children}</p>
}

export function useInvalidateWs() {
  const qc = useQueryClient()
  return () => void qc.invalidateQueries({ queryKey: ['ws'] })
}

export function Kpi({ label, value, tone, onClick }: { label: string; value: ReactNode; tone?: string; onClick?: () => void }) {
  const body = (<>
    <div className="text-[11px] font-bold uppercase tracking-wide text-gray-500">{label}</div>
    <div className={cn('num text-xl font-extrabold', tone ?? 'text-gray-900')}>{value}</div>
  </>)
  return onClick
    ? <button type="button" onClick={onClick} className="rounded-xl border border-border bg-surface px-3 py-2 text-start transition hover:border-primary hover:shadow-md focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary">{body}</button>
    : <div className="rounded-xl border border-border bg-surface px-3 py-2">{body}</div>
}

export function RoleBadge({ role }: { role: string }) {
  const v = role === 'Admin' ? 'danger' : role === 'Maintainer' ? 'warning' : role === 'Tester' ? 'info' : role === 'Analyst' ? 'success' : 'neutral'
  return <Badge variant={v}>{role}</Badge>
}

export const fmtT = (s: number | null | undefined) => (s === null || s === undefined ? '' : `${Number(s.toFixed(2))}s`)

/** What a discussion points at; a click opens it (an asset downloads; a product item opens where its type says). */
export function TargetChip({ t, label }: { t: Pick<Thread, 'target_type' | 'target_ref' | 't_from_s' | 't_to_s'>; label?: string }) {
  const range = t.target_type === 'time_range' ? ` ${fmtT(t.t_from_s)}–${fmtT(t.t_to_s)}` : ''
  const target = { type: t.target_type, ref: t.target_ref, label }
  const text = <>{t.target_type === 'asset' ? 'Asset' : threadTarget(t.target_type).label}{label ? `: ${label}` : t.target_ref ? ` ${t.target_ref}` : ''}{range}</>
  const cls = 'inline-flex max-w-full items-center gap-1 truncate rounded-full border border-border bg-muted px-2 py-0.5 text-[11px] font-semibold text-gray-700'
  if (canOpen(target)) return (
    <button type="button" onClick={() => void openTarget(target)} title={t.target_type === 'asset' ? 'Download this asset' : 'Open it'}
      className={cn(cls, 'transition hover:border-primary/50 hover:bg-primary/10 hover:text-primary')}>{text}<ExternalLink className="h-3 w-3 shrink-0 opacity-60" /></button>
  )
  return <span className={cls} title={`${t.target_type} ${t.target_ref ?? ''}`}>{text}</span>
}

/** Comment text with @mentions of real members highlighted. */
export function Body({ text, members }: { text: string; members: string[] }) {
  const set = new Set(members.map((m) => m.toLowerCase()))
  return (
    <p className="whitespace-pre-wrap break-words text-sm text-gray-800">
      {text.split(/(@[A-Za-z0-9_.-]{1,50})/g).map((part, i) =>
        part.startsWith('@') && set.has(part.slice(1).toLowerCase()) ? <span key={i} className="rounded bg-muted px-0.5 font-semibold text-primary">{part}</span> : <span key={i}>{part}</span>,
      )}
    </p>
  )
}

/** Textarea with @mention autocomplete from the group's members. */
export function MentionBox({ value, onChange, members, placeholder, max = 4000, onSubmit, rows = 3 }: {
  value: string; onChange: (v: string) => void; members: Member[]; placeholder?: string; max?: number; onSubmit?: () => void; rows?: number
}) {
  const ref = useRef<HTMLTextAreaElement>(null)
  const [q, setQ] = useState<string | null>(null)
  const [idx, setIdx] = useState(0)
  const matches = q === null ? [] : members.filter((m) => m.username.toLowerCase().startsWith(q.toLowerCase())).slice(0, 6)
  useEffect(() => setIdx(0), [q])

  const detect = (v: string, caret: number) => {
    const m = /(?:^|[^\w@])@([A-Za-z0-9_.-]{0,50})$/.exec(v.slice(0, caret))
    setQ(m ? m[1] : null)
  }
  const pick = (name: string) => {
    const el = ref.current
    const caret = el?.selectionStart ?? value.length
    const before = value.slice(0, caret).replace(/@([A-Za-z0-9_.-]{0,50})$/, `@${name} `)
    const next = before + value.slice(caret)
    onChange(next)
    setQ(null)
    requestAnimationFrame(() => { el?.focus(); el?.setSelectionRange(before.length, before.length) })
  }
  return (
    <div className="relative">
      <textarea
        ref={ref}
        rows={rows}
        maxLength={max}
        value={value}
        placeholder={placeholder}
        onChange={(e) => { onChange(e.target.value); detect(e.target.value, e.target.selectionStart) }}
        onKeyDown={(e) => {
          if (matches.length) {
            if (e.key === 'ArrowDown') { e.preventDefault(); setIdx((i) => (i + 1) % matches.length); return }
            if (e.key === 'ArrowUp') { e.preventDefault(); setIdx((i) => (i - 1 + matches.length) % matches.length); return }
            if (e.key === 'Enter' || e.key === 'Tab') { e.preventDefault(); pick(matches[idx].username); return }
            if (e.key === 'Escape') { setQ(null); return }
          }
          if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) onSubmit?.()
        }}
        className="w-full resize-y rounded-md border border-input bg-surface px-3 py-2 text-sm shadow-sm placeholder:text-gray-400 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
      />
      {matches.length > 0 && (
        <ul role="listbox" className="absolute bottom-full start-0 z-20 mb-1 w-56 overflow-hidden rounded-lg border border-border bg-surface shadow-card-hover">
          {matches.map((m, i) => (
            <li key={m.user_id} role="option" aria-selected={i === idx}>
              <button type="button" onMouseDown={(e) => { e.preventDefault(); pick(m.username) }} className={cn('flex w-full items-center justify-between px-3 py-1.5 text-start text-sm', i === idx ? 'bg-muted' : 'hover:bg-muted')}>
                <span className="font-semibold">@{m.username}</span><span className="text-[11px] text-gray-500">{m.role}</span>
              </button>
            </li>
          ))}
        </ul>
      )}
      <div className="mt-0.5 text-end text-[10px] text-gray-400">{value.length}/{max} · Ctrl+Enter to send · @ to mention</div>
    </div>
  )
}

/** The coloured tile of a library kind (its icon and gradient come from the registry). */
export function KindIcon({ kind, size = 'md' }: { kind: string; size?: 'sm' | 'md' }) {
  const k = libraryKind(kind)
  const I = k.icon
  return (
    <span className={cn('grid shrink-0 place-items-center bg-gradient-to-br text-white shadow-sm', k.tone, size === 'sm' ? 'h-6 w-6 rounded-md' : 'h-9 w-9 rounded-xl')} title={k.label}>
      <I className={size === 'sm' ? 'h-3.5 w-3.5' : 'h-4.5 w-4.5'} aria-hidden />
    </span>
  )
}
