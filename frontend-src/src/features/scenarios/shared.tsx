import { Camera, FilmStrip, Reel } from './studio'
import { type ReactNode } from 'react'
import { BASE_URL } from '@/lib/config'
import { useAuthStore } from '@/store/auth'
import { cn } from '@/lib/utils'
import { Badge } from '@/components/ui/badge'

// eslint-disable-next-line @typescript-eslint/no-explicit-any
export type Any = any

export const SELECT = 'h-9 rounded-md border border-input bg-surface px-2 text-sm'
export const n0 = (v: number | null | undefined) => (v === null || v === undefined ? '—' : Math.round(v).toLocaleString())
export const API = '/api/scenarios'

export const VERDICT: Record<string, { label: string; variant: 'success' | 'warning' | 'danger' | 'info' | 'neutral' }> = {
  pass: { label: 'Pass', variant: 'success' },
  review: { label: 'Review', variant: 'warning' },
  fail: { label: 'Fail', variant: 'danger' },
  no_baseline: { label: 'No baseline', variant: 'info' },
  stale_baseline: { label: 'Stale baseline', variant: 'warning' },
  env_not_clean: { label: 'Hub not clean', variant: 'warning' },
  incomplete: { label: 'Incomplete', variant: 'danger' },
}

export function VerdictBadge({ state }: { state?: string | null }) {
  if (!state) return <Badge variant="neutral">—</Badge>
  const v = VERDICT[state] ?? { label: state, variant: 'neutral' as const }
  return <Badge variant={v.variant}>{v.label}</Badge>
}

export function StatusBadge({ status }: { status: string }) {
  const variant = status === 'done' ? 'success' : status === 'error' ? 'danger' : status === 'cancelled' ? 'neutral' : 'info'
  return <Badge variant={variant}>{status.replace('_', ' ')}</Badge>
}

export function Kpi({ label, value, sub, tone }: { label: string; value: ReactNode; sub?: string; tone?: string }) {
  return (
    <div className="rounded-xl border border-border bg-surface px-3 py-2">
      <div className="text-[11px] font-bold uppercase tracking-wide text-gray-500">{label}</div>
      <div className={cn('num text-lg font-extrabold', tone ?? 'text-gray-900')}>{value}</div>
      {sub && <div className="text-[11px] text-gray-500">{sub}</div>}
    </div>
  )
}

export async function downloadAuthed(path: string, filename: string) {
  const token = useAuthStore.getState().authToken
  const res = await fetch(`${BASE_URL}${path}`, { headers: token ? { Authorization: `Bearer ${token}` } : {} })
  if (!res.ok) throw new Error(`HTTP ${res.status}`)
  const url = URL.createObjectURL(await res.blob())
  const a = document.createElement('a')
  a.href = url
  a.download = filename
  a.click()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}

/** Order files carry a 362-char envelope; the order itself starts after it. */
export function linesToOrders(text: string): string[] {
  return text.split(/\r?\n/).filter((l) => l.length > 362 + 20).map((l) => l.slice(362))
}

export function Empty({ children, big, art = 'strip' }: { children: ReactNode; big?: boolean; art?: 'reel' | 'camera' | 'strip' }) {
  if (!big) return <p className="py-6 text-center text-sm text-gray-500">{children}</p>
  return (
    <div className="relative flex flex-col items-center gap-3 py-8 text-center">
      {art === 'reel' ? <Reel className="h-24 w-24 text-violet-500 drop-shadow-[0_12px_22px_rgba(124,58,237,.35)]" />
        : art === 'camera' ? <Camera className="h-24 w-28 drop-shadow-[0_12px_22px_rgba(14,165,233,.4)]" />
        : <FilmStrip className="h-24 w-28 drop-shadow-[0_12px_22px_rgba(16,185,129,.4)]" />}
      <p className="scn-title max-w-sm text-base font-medium text-gray-600">{children}</p>
    </div>
  )
}

/** A run's name for display. Older runs had the server's clock time written into the name ("… v3 2026-11-22 08:15"), which disagreed with the
 *  Started column (shown in the viewer's own time); that tail is hidden so the only time on screen is the one formatted by `fmtDateTime`. */
export const runName = (r: { name?: string | null; id: string } | null | undefined): string => {
  if (!r) return '—'
  return ((r.name || '').replace(/\s+\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}(:\d{2})?$/, '').trim()) || r.id.slice(0, 8)
}
