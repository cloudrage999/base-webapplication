// Shared visual vocabulary of the Database Compare: semantic colours per result class, environment and engine marks,
// status badges, panels, empty / error / loading states, and the value renderer that tells NULL, '' and masked values apart.
import { InfoTip } from '@/components/ui/hint'
import { useMutation, useQueryClient, type QueryKey } from '@tanstack/react-query'
import { useState, type ReactNode } from 'react'
import {
  AlertOctagon, AlertTriangle, Ban, CheckCircle2, CircleDashed, CircleSlash, Copy, Database, Equal, FileQuestion, GitCompareArrows, KeyRound,
  Loader2, Pause, ShieldAlert, Sparkles, XCircle, type LucideIcon,
} from 'lucide-react'
import { toast } from 'sonner'
import { cn } from '@/lib/utils'
import { Tooltip } from '@/components/ui/tooltip'
import { copyWithToast } from '@/lib/clipboard'
import type { Env, Engine, RunStatus } from './api'

// ---- result classes -------------------------------------------------------------------------------------------------------------
export const CLASSES: { id: string; label: string; short: string; color: string; icon: LucideIcon; tip: string; diff: boolean }[] = [
  { id: 'identical', label: 'Identical', short: 'Identical', color: '#16a34a', icon: CheckCircle2, tip: 'Same key, same values', diff: false },
  { id: 'identical_normalized', label: 'Identical after normalization', short: 'Normalized', color: '#4ade80', icon: Equal, tip: 'Equal once the normalization policy is applied (scale, precision, whitespace, case …)', diff: false },
  { id: 'modified', label: 'Modified', short: 'Modified', color: '#f59e0b', icon: GitCompareArrows, tip: 'The key matches; at least one compared column differs', diff: true },
  { id: 'missing_in_target', label: 'Missing in target', short: 'Missing in target', color: '#8b5cf6', icon: CircleSlash, tip: 'The key exists in the source only', diff: true },
  { id: 'missing_in_source', label: 'Missing in source', short: 'Missing in source', color: '#0ea5e9', icon: CircleDashed, tip: 'The key exists in the target only', diff: true },
  { id: 'duplicate_key', label: 'Duplicate key', short: 'Duplicate', color: '#ef4444', icon: KeyRound, tip: 'The key appears more than once on a side: never matched arbitrarily', diff: true },
  { id: 'null_key', label: 'Null key', short: 'Null key', color: '#f97316', icon: Ban, tip: 'A key column is NULL: the row cannot be matched', diff: true },
  { id: 'ambiguous', label: 'Ambiguous match', short: 'Ambiguous', color: '#ec4899', icon: FileQuestion, tip: 'Different raw keys that collide after normalization', diff: true },
  { id: 'read_failure', label: 'Read failure', short: 'Read failure', color: '#b91c1c', icon: AlertOctagon, tip: 'The dataset could not be read: never counted as missing', diff: true },
  { id: 'skipped', label: 'Skipped', short: 'Skipped', color: '#94a3b8', icon: Pause, tip: 'Not compared', diff: false },
]
export const CLASS = Object.fromEntries(CLASSES.map((c) => [c.id, c]))
export const DIFF_TYPES = CLASSES.filter((c) => c.diff).map((c) => c.id)

export function ClassChip({ id, n, className }: { id: string; n?: number; className?: string }) {
  const c = CLASS[id] ?? { label: id, color: '#64748b', icon: CircleDashed, tip: '' }
  const I = c.icon
  return (
    <Tooltip content={c.tip}>
      <span className={cn('inline-flex items-center gap-1 whitespace-nowrap rounded-full px-2 py-0.5 text-[11px] font-bold', className)}
        style={{ background: `${c.color}1f`, color: c.color, boxShadow: `inset 0 0 0 1px ${c.color}55` }}>
        <I className="h-3 w-3" aria-hidden />{c.short ?? c.label}{n !== undefined && <span className="num ms-0.5 tabular-nums">{fmtInt(n)}</span>}
      </span>
    </Tooltip>
  )
}

/** Stacked bar of the classifications of a run or dataset (proportional, with a legend on hover). */
export function ClassBar({ counts, height = 10, className }: { counts: Record<string, number>; height?: number; className?: string }) {
  const total = CLASSES.reduce((a, c) => a + (counts[c.id] || 0), 0)
  if (!total) return <div className={cn('rounded-full bg-muted', className)} style={{ height }} />
  return (
    <div className={cn('flex overflow-hidden rounded-full bg-muted', className)} style={{ height }} role="img"
      aria-label={CLASSES.filter((c) => counts[c.id]).map((c) => `${c.label} ${counts[c.id]}`).join(', ')}>
      {CLASSES.filter((c) => counts[c.id]).map((c) => (
        <Tooltip key={c.id} content={`${c.label}: ${fmtInt(counts[c.id])} (${pct(counts[c.id], total)})`}>
          <span style={{ flexGrow: counts[c.id], background: c.color, minWidth: 3 }} className="transition-[flex-grow] duration-500" />
        </Tooltip>
      ))}
    </div>
  )
}

// ---- environments, engines, statuses -------------------------------------------------------------------------------------------
const ENV: Record<Env, { label: string; cls: string }> = {
  production: { label: 'PRODUCTION', cls: 'bg-red-600 text-white ring-2 ring-red-300 dbc-prod' },
  staging: { label: 'STAGING', cls: 'bg-amber-400 text-amber-950' },
  test: { label: 'TEST', cls: 'bg-sky-500 text-white' },
  development: { label: 'DEV', cls: 'bg-slate-500 text-white' },
}
export function EnvBadge({ env, className }: { env: Env; className?: string }) {
  const e = ENV[env] ?? ENV.development
  return (
    <span className={cn('inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 text-[10px] font-black tracking-widest', e.cls, className)}>
      {env === 'production' && <ShieldAlert className="h-3 w-3" aria-hidden />}{e.label}
    </span>
  )
}

export function EngineMark({ engine, size = 'sm' }: { engine: Engine; size?: 'sm' | 'lg' }) {
  const pg = engine === 'postgres'
  return (
    <span className={cn('inline-flex shrink-0 items-center justify-center rounded-lg font-black text-white shadow-sm', size === 'lg' ? 'h-10 w-10 text-xs' : 'h-6 w-6 text-[9px]')}
      style={{ background: pg ? 'linear-gradient(135deg,#336791,#5a8dc0)' : 'linear-gradient(135deg,#c74634,#e0745f)' }} title={pg ? 'PostgreSQL' : 'Oracle'}>
      {pg ? 'PG' : 'ORA'}
    </span>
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
export function StatusBadge({ status, className }: { status: RunStatus | string; className?: string }) {
  const s = RUN[status] ?? { label: status, cls: 'bg-muted text-gray-700', icon: CircleDashed }
  const I = s.icon
  return (
    <span className={cn('inline-flex items-center gap-1 whitespace-nowrap rounded-full px-2 py-0.5 text-[11px] font-bold', s.cls, className)}>
      <I className={cn('h-3 w-3', s.spin && 'animate-spin motion-reduce:animate-none')} aria-hidden />{s.label}
    </span>
  )
}

// ---- layout pieces --------------------------------------------------------------------------------------------------------------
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

/** Two databases facing each other: the studio's empty-state art. */
export function DbArt({ className }: { className?: string }) {
  return (
    <svg viewBox="0 0 220 110" className={cn('h-24 w-auto', className)} aria-hidden>
      <defs>
        <linearGradient id="dbcS" x1="0" x2="1"><stop offset="0" stopColor="#14b8a6" /><stop offset="1" stopColor="#0ea5e9" /></linearGradient>
        <linearGradient id="dbcT" x1="0" x2="1"><stop offset="0" stopColor="#8b5cf6" /><stop offset="1" stopColor="#d946ef" /></linearGradient>
      </defs>
      {[[30, 'url(#dbcS)'], [150, 'url(#dbcT)']].map(([x, f]) => (
        <g key={String(x)} transform={`translate(${x},18)`}>
          <path d="M0 10 v52 a20 8 0 0 0 40 0 v-52" fill={String(f)} opacity=".9" />
          <ellipse cx="20" cy="10" rx="20" ry="8" fill={String(f)} /><ellipse cx="20" cy="10" rx="20" ry="8" fill="#fff" opacity=".25" />
          <path d="M0 28 a20 8 0 0 0 40 0 M0 46 a20 8 0 0 0 40 0" stroke="#fff" strokeOpacity=".45" fill="none" />
        </g>
      ))}
      <g stroke="currentColor" className="text-gray-300" strokeWidth="2" strokeDasharray="4 5" fill="none"><path d="M76 40 C 100 20, 120 20, 146 40" /><path d="M76 66 C 100 86, 120 86, 146 66" /></g>
      <circle cx="110" cy="53" r="13" className="fill-surface" stroke="currentColor" strokeWidth="2" /><path d="M104 53 h12 M110 47 v12" className="text-primary" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" />
    </svg>
  )
}

export function Empty({ title, children, action, art = true }: { title: string; children?: ReactNode; action?: ReactNode; art?: boolean }) {
  return (
    <div className="flex flex-col items-center gap-2 px-4 py-10 text-center">
      {art && <DbArt />}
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

export function SideTag({ side, children }: { side: 'source' | 'target'; children?: ReactNode }) {
  return (
    <span className={cn('inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 text-[10px] font-black uppercase tracking-widest text-white',
      side === 'source' ? 'bg-gradient-to-r from-teal-500 to-sky-500' : 'bg-gradient-to-r from-violet-500 to-fuchsia-500')}>
      <Database className="h-3 w-3" aria-hidden />{children ?? side}
    </span>
  )
}

// ---- values ---------------------------------------------------------------------------------------------------------------------
/** A stored display value: NULL, '' and masked values are shown as such; numbers stay exact text; long values expand on demand. */
export function Val({ v, className, compact }: { v: any; className?: string; compact?: boolean }) {
  const [open, setOpen] = useState(false)
  if (v === undefined) return <span className={cn('italic text-gray-400', className)}>— missing —</span>
  if (v === null) return <span className={cn('rounded bg-slate-200 px-1 font-mono text-[10px] font-bold text-slate-600', className)}>NULL</span>
  if (v === '') return <span className={cn('rounded bg-amber-100 px-1 font-mono text-[10px] font-bold text-amber-800', className)}>'' empty</span>
  if (typeof v === 'object') {
    if (v.$masked) return <span className={cn('rounded bg-gray-800 px-1.5 font-mono text-[10px] font-bold tracking-widest text-gray-100', className)}>•••• masked</span>
    const text = v.$n ?? v.$t ?? v.$s ?? v.$j ?? (v.$x !== undefined ? `0x${v.$x}` : JSON.stringify(v))
    const full = String(text)
    const long = v.$len && v.$len > full.length
    return <span className={cn('font-mono text-[12px]', v.$n !== undefined && 'tabular-nums', className)}>{compact && full.length > 60 && !open ? full.slice(0, 60) + '…' : full}
      {(long || (compact && full.length > 60)) && <button type="button" className="ms-1 text-[10px] font-bold text-primary underline" onClick={() => setOpen((o) => !o)}>{open ? 'less' : long ? `+${fmtInt(v.$len - full.length)} more` : 'more'}</button>}</span>
  }
  const s = String(v)
  const ws = s !== s.trim()
  return <span className={cn('font-mono text-[12px]', className)} title={ws ? 'leading or trailing whitespace' : undefined}>{compact && s.length > 60 && !open ? s.slice(0, 60) + '…' : ws ? s.replace(/^\s+|\s+$/g, (m) => '␣'.repeat(m.length)) : s}
    {compact && s.length > 60 && <button type="button" className="ms-1 text-[10px] font-bold text-primary underline" onClick={() => setOpen((o) => !o)}>{open ? 'less' : 'more'}</button>}</span>
}

export const valText = (v: any): string => (v === null || v === undefined ? '' : typeof v === 'object' ? String(v.$n ?? v.$t ?? v.$s ?? v.$j ?? v.$x ?? '') : String(v))
export function CopyBtn({ text, label = 'Copy' }: { text: string; label?: string }) {
  return <button type="button" aria-label={label} title={label} onClick={() => copyWithToast(text, 'Copied')} className="rounded p-0.5 text-gray-400 hover:bg-muted hover:text-gray-700"><Copy className="h-3 w-3" /></button>
}

// ---- formatting -----------------------------------------------------------------------------------------------------------------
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

export const Spark = Sparkles
