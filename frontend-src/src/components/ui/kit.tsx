// The shared visual vocabulary: status badges, panels in the house style, KPI tiles, empty / error / loading states, segmented
// buttons, number and time formatting, and a mutation hook with toasts and cache invalidation.
import { useMutation, useQueryClient, type QueryKey } from '@tanstack/react-query'
import { type ReactNode } from 'react'
import { AlertOctagon, AlertTriangle, Ban, CheckCircle2, CircleDashed, Copy, Loader2, Pause, ShieldAlert, XCircle, type LucideIcon } from 'lucide-react'
import { toast } from 'sonner'
import { cn } from '@/lib/utils'
import { InfoTip } from '@/components/ui/hint'
import { Tooltip } from '@/components/ui/tooltip'
import { copyWithToast } from '@/lib/clipboard'

/** A calm illustration for empty states: stacked cards with a spark. */
export function EmptyArt({ className }: { className?: string }) {
  return (
    <svg viewBox="0 0 220 110" className={cn('h-24 w-auto', className)} aria-hidden>
      <defs>
        <linearGradient id="kitA" x1="0" x2="1"><stop offset="0" stopColor="#6366f1" /><stop offset="1" stopColor="#a855f7" /></linearGradient>
        <linearGradient id="kitB" x1="0" x2="1"><stop offset="0" stopColor="#14b8a6" /><stop offset="1" stopColor="#0ea5e9" /></linearGradient>
      </defs>
      <rect x="58" y="30" width="104" height="66" rx="12" fill="url(#kitB)" opacity=".35" transform="rotate(-6 110 63)" />
      <rect x="58" y="24" width="104" height="66" rx="12" fill="url(#kitA)" opacity=".9" />
      <rect x="72" y="40" width="58" height="7" rx="3.5" fill="#fff" opacity=".85" /><rect x="72" y="54" width="76" height="6" rx="3" fill="#fff" opacity=".5" />
      <rect x="72" y="66" width="44" height="6" rx="3" fill="#fff" opacity=".5" />
      <path d="M170 18 l4 9 9 4 -9 4 -4 9 -4 -9 -9 -4 9 -4z" fill="#f59e0b" /><circle cx="44" cy="28" r="4" fill="#ec4899" opacity=".7" />
    </svg>
  )
}

const RUN: Record<string, { label: string; cls: string; icon: LucideIcon; spin?: boolean }> = {
  queued: { label: 'Queued', cls: 'bg-slate-100 text-slate-700', icon: CircleDashed },
  running: { label: 'Running', cls: 'bg-blue-100 text-blue-800', icon: Loader2, spin: true },
  pause_requested: { label: 'Pausing…', cls: 'bg-amber-100 text-amber-800', icon: Loader2, spin: true },
  paused: { label: 'Paused', cls: 'bg-amber-100 text-amber-800', icon: Pause },
  resume_requested: { label: 'Resuming…', cls: 'bg-blue-100 text-blue-800', icon: Loader2, spin: true },
  cancel_requested: { label: 'Cancelling…', cls: 'bg-red-100 text-red-800', icon: Loader2, spin: true },
  cancelled: { label: 'Cancelled', cls: 'bg-slate-100 text-slate-600', icon: XCircle },
  completed: { label: 'Completed', cls: 'bg-emerald-100 text-emerald-800', icon: CheckCircle2 },
  completed_with_warnings: { label: 'Completed · warnings', cls: 'bg-green-100 text-green-900', icon: AlertTriangle },
  partially_completed: { label: 'Partially completed', cls: 'bg-orange-100 text-orange-900', icon: AlertTriangle },
  failed: { label: 'Failed', cls: 'bg-red-100 text-red-800', icon: AlertOctagon },
  invalidated: { label: 'Invalidated', cls: 'bg-red-100 text-red-800', icon: Ban },
  // dataset and partition statuses
  pending: { label: 'Pending', cls: 'bg-slate-100 text-slate-600', icon: CircleDashed },
  skipped: { label: 'Skipped', cls: 'bg-slate-100 text-slate-600', icon: Pause },
}

export function StatusBadge({ status, className }: { status: string; className?: string }) {
  const s = RUN[status] ?? { label: status, cls: 'bg-muted text-gray-700', icon: CircleDashed }
  const I = s.icon
  return (
    <span className={cn('inline-flex items-center gap-1 whitespace-nowrap rounded-full px-2 py-0.5 text-[11px] font-bold', s.cls, className)}>
      <I className={cn('h-3 w-3', s.spin && 'animate-spin motion-reduce:animate-none')} aria-hidden />{s.label}
    </span>
  )
}

// the stripe on top of a panel, from the first colour of its gradient (the app's sections all wear one)
const STRIPE: Record<string, string> = { indigo: '#818cf8', violet: '#a78bfa', fuchsia: '#e879f9', purple: '#c084fc', teal: '#2dd4bf', sky: '#38bdf8', cyan: '#22d3ee',
  blue: '#60a5fa', emerald: '#34d399', green: '#4ade80', amber: '#fbbf24', orange: '#fb923c', red: '#f87171', rose: '#fb7185', pink: '#f472b6', slate: '#94a3b8' }

/** A section in the app's house style: a coloured stripe on top and a gradient title pill, like every other tab's sections. */
export function Panel({ title, icon: Icon, actions, children, className, bodyClass, tone = 'from-indigo-500 to-violet-500', sub, info }: {
  title: ReactNode; icon?: LucideIcon; actions?: ReactNode; children: ReactNode; className?: string; bodyClass?: string; tone?: string; sub?: ReactNode; info?: string
}) {
  const stripe = STRIPE[/from-(\w+)-/.exec(tone)?.[1] ?? 'indigo'] ?? STRIPE.indigo
  return (
    <section className={cn('card-neo min-w-0 overflow-hidden rounded-2xl border border-border border-t-4 bg-surface shadow-card', className)} style={{ borderTopColor: stripe }}>
      <header className="flex flex-wrap items-center gap-x-3 gap-y-1.5 px-4 pb-2.5 pt-3.5">
        <h3 className={cn('ui-title pill-sec inline-flex min-w-0 max-w-full items-center gap-2 rounded-lg bg-gradient-to-r px-3.5 py-2 text-[13px] font-bold text-white shadow-card', tone)}>
          {Icon && <Icon className="h-3.5 w-3.5 shrink-0" aria-hidden />}<span className="truncate">{title}</span>
        </h3>
        {info && <InfoTip text={info} />}
        {sub && <div className="min-w-0 flex-1 basis-60 text-[11px] leading-snug text-gray-500">{sub}</div>}
        {actions && <div className="ms-auto flex flex-wrap items-center gap-1.5">{actions}</div>}
      </header>
      <div className={cn('p-4 pt-1.5', bodyClass)}>{children}</div>
    </section>
  )
}

export function Kpi({ label, value, sub, tone = 'text-gray-900', icon: Icon, accent }: { label: string; value: ReactNode; sub?: ReactNode; tone?: string; icon?: LucideIcon; accent?: string }) {
  return (
    <div className="relative min-w-0 overflow-hidden rounded-2xl border border-border bg-surface px-3.5 py-2.5 shadow-sm">
      {accent && <span aria-hidden className="absolute inset-y-0 start-0 w-1" style={{ background: accent }} />}
      <div className="flex items-center gap-1.5 text-[10px] font-bold uppercase tracking-wider text-gray-500">{Icon && <Icon className="h-3 w-3" aria-hidden />}{label}</div>
      <div className={cn('num truncate text-xl font-extrabold leading-tight tabular-nums', tone)}>{value}</div>
      {sub && <div className="truncate text-[11px] text-gray-500">{sub}</div>}
    </div>
  )
}

export function Empty({ title, children, action, art = true }: { title: string; children?: ReactNode; action?: ReactNode; art?: boolean }) {
  return (
    <div className="flex flex-col items-center gap-2 px-4 py-10 text-center">
      {art && <EmptyArt />}
      <div className="text-base font-extrabold text-gray-900">{title}</div>
      {children && <div className="max-w-md text-sm text-gray-500">{children}</div>}
      {action && <div className="mt-2">{action}</div>}
    </div>
  )
}

export function ErrorBox({ error, title = 'Something went wrong', retry }: { error: unknown; title?: string; retry?: () => void }) {
  const msg = error instanceof Error ? error.message : String(error ?? '')
  const forbidden = /403|forbidden|needs the|administrators only/i.test(msg)
  return (
    <div role="alert" className={cn('flex items-start gap-3 rounded-2xl border p-4', forbidden ? 'border-amber-300 bg-amber-50' : 'border-red-300 bg-red-50')}>
      {forbidden ? <ShieldAlert className="mt-0.5 h-5 w-5 shrink-0 text-amber-600" aria-hidden /> : <AlertOctagon className="mt-0.5 h-5 w-5 shrink-0 text-red-600" aria-hidden />}
      <div className="min-w-0 flex-1"><div className="font-bold text-gray-900">{forbidden ? 'You do not have permission for this' : title}</div><div className="mt-0.5 break-words text-sm text-gray-700">{msg}</div></div>
      {retry && <button type="button" onClick={retry} className="shrink-0 rounded-lg border border-border bg-surface px-2.5 py-1 text-xs font-bold hover:bg-muted">Retry</button>}
    </div>
  )
}

export function Skeleton({ rows = 3, className }: { rows?: number; className?: string }) {
  return (
    <div className={cn('space-y-2', className)} aria-busy="true" aria-label="Loading">
      {Array.from({ length: rows }, (_, i) => <div key={i} className="h-12 animate-pulse rounded-xl bg-muted motion-reduce:animate-none" style={{ opacity: 1 - i * 0.18 }} />)}
    </div>
  )
}

export function Seg<T extends string>({ value, onChange, options, label, size = 'sm' }: { value: T; onChange: (v: T) => void; options: { id: T; label: ReactNode; tip?: string }[]; label: string; size?: 'sm' | 'xs' }) {
  return (
    <div role="radiogroup" aria-label={label} className="inline-flex rounded-xl border border-border bg-muted/60 p-0.5">
      {options.map((o) => (
        <Tooltip key={o.id} content={o.tip}>
          <button type="button" role="radio" aria-checked={value === o.id} onClick={() => onChange(o.id)}
            className={cn('rounded-lg font-bold transition-colors', size === 'xs' ? 'px-2 py-0.5 text-[11px]' : 'px-2.5 py-1 text-xs', value === o.id ? 'bg-surface text-gray-900 shadow-sm' : 'text-gray-500 hover:text-gray-800')}>
            {o.label}
          </button>
        </Tooltip>
      ))}
    </div>
  )
}

export function CopyBtn({ text, label = 'Copy' }: { text: string; label?: string }) {
  return <button type="button" aria-label={label} title={label} onClick={() => copyWithToast(text, 'Copied')} className="rounded p-0.5 text-gray-400 hover:bg-muted hover:text-gray-700"><Copy className="h-3 w-3" /></button>
}

export const fmtInt = (n: number | null | undefined) => (n == null || Number.isNaN(n) ? '–' : Math.round(n).toLocaleString())
export const pct = (a: number, b: number) => (b ? `${((a / b) * 100).toFixed(a / b < 0.001 && a ? 3 : 1)}%` : '–')
export function fmtBytes(n: number | null | undefined) {
  if (n == null) return '–'
  const u = ['B', 'KB', 'MB', 'GB', 'TB']
  let i = 0, v = n
  while (v >= 1024 && i < u.length - 1) { v /= 1024; i++ }
  return `${v < 10 && i ? v.toFixed(1) : Math.round(v)} ${u[i]}`
}
export function fmtDur(s: number | null | undefined) {
  if (s == null || !Number.isFinite(s)) return '–'
  if (s < 1) return `${Math.round(s * 1000)} ms`
  if (s < 90) return `${s.toFixed(s < 10 ? 1 : 0)} s`
  if (s < 5400) return `${Math.floor(s / 60)} min ${Math.round(s % 60)} s`
  return `${Math.floor(s / 3600)} h ${Math.round((s % 3600) / 60)} min`
}
export function ago(iso: string | null | undefined) {
  if (!iso) return '–'
  const s = (Date.now() - new Date(iso).getTime()) / 1000
  if (s < 60) return 'just now'
  if (s < 3600) return `${Math.floor(s / 60)} min ago`
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`
  return new Date(iso).toLocaleDateString()
}
export const when = (iso: string | null | undefined) => (iso ? new Date(iso).toLocaleString() : '–')

/** A mutation with the studio's toasts and cache invalidation. */
export function useAct<A, R>(fn: (a: A) => Promise<R>, opts: { ok?: string | ((r: R) => string); invalidate?: QueryKey[]; onDone?: (r: R) => void } = {}) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: fn,
    onSuccess: (r) => {
      if (opts.ok) toast.success(typeof opts.ok === 'function' ? opts.ok(r) : opts.ok)
      for (const k of opts.invalidate ?? []) void qc.invalidateQueries({ queryKey: k })
      opts.onDone?.(r)
    },
    onError: (e) => toast.error((e as Error).message || 'Failed'),
  })
}
