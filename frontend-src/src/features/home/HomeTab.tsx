// Home: the first screen after sign-in. A greeting, the product's own "start here" block (app/product.tsx), shortcuts to
// every section this person can open, and their recent account activity. Administrators also see the system at a glance:
// people, sign-ins, health, the newest backup and the latest problems from the audit log.
import { Suspense, useMemo } from 'react'
import { lazyLoad } from '@/lib/lazyLoad'
import { useQuery } from '@tanstack/react-query'
import {
  Activity, AlertTriangle, ArrowRight, CheckCircle2, Clock, DatabaseBackup, KeyRound, LogIn, LogOut, Palette, ShieldCheck,
  ShieldAlert, Sparkles, UserCheck, Users, Wifi, XCircle, type LucideIcon,
} from 'lucide-react'
import { apiFetch } from '@/lib/api'
import { cn } from '@/lib/utils'
import { Panel, Skeleton, ErrorBox, ago, when, fmtInt, fmtDur } from '@/components/ui/kit'
import { usePersonalize } from '@/store/personalize'
import { useTourStore } from '@/store/tour'
import { PRODUCT, PRODUCT_HOME } from '@/app/product'

type Event = { event: string; detail: string; severity: string; at: string | null; user?: string }
type Summary = {
  username: string
  role: string
  activity: Event[]
  admin?: {
    users: { total: number; active: number; admins: number; mfa: number }
    online_here: number
    last_24h: { sign_ins: number; failed_sign_ins: number }
    health: string | undefined
    backup_age_s: number | null
    problems: Event[]
  }
}

const ProductHome = PRODUCT_HOME ? lazyLoad(PRODUCT_HOME) : null
const go = (tab: string) => window.dispatchEvent(new CustomEvent('app:navigate', { detail: tab }))

const EVENT: Record<string, { label: string; icon: LucideIcon; tone: string }> = {
  login_success: { label: 'Signed in', icon: LogIn, tone: 'bg-emerald-500' },
  login_other_system: { label: 'Signed in from another device', icon: Wifi, tone: 'bg-sky-500' },
  logout: { label: 'Signed out', icon: LogOut, tone: 'bg-slate-400' },
  password_changed: { label: 'Password changed', icon: KeyRound, tone: 'bg-violet-500' },
  mfa_enabled: { label: 'Two-step sign-in turned on', icon: ShieldCheck, tone: 'bg-emerald-500' },
  mfa_disabled: { label: 'Two-step sign-in turned off', icon: ShieldAlert, tone: 'bg-amber-500' },
  mfa_recovery_regenerated: { label: 'New recovery codes made', icon: KeyRound, tone: 'bg-indigo-500' },
  login_failed: { label: 'Failed sign-in', icon: XCircle, tone: 'bg-rose-500' },
  login_locked_out: { label: 'Account locked after failed sign-ins', icon: ShieldAlert, tone: 'bg-rose-600' },
}
const eventInfo = (e: string) => EVENT[e] ?? { label: e.replace(/_/g, ' ').replace(/^./, (c) => c.toUpperCase()), icon: Activity, tone: 'bg-slate-400' }

function greeting(d = new Date()) {
  const h = d.getHours()
  return h < 5 ? 'Good night' : h < 12 ? 'Good morning' : h < 18 ? 'Good afternoon' : 'Good evening'
}

/** A soft, slowly drifting constellation behind the greeting. Pure SVG; it stands still when motion is reduced. */
function HeroArt() {
  const dots = useMemo(() => Array.from({ length: 22 }, (_, i) => {
    const a = (i * 137.5 * Math.PI) / 180
    const r = 18 + ((i * 53) % 70)
    return { x: 200 + Math.cos(a) * r * 1.9, y: 80 + Math.sin(a) * r * 0.75, s: 1.2 + ((i * 7) % 5) * 0.45 }
  }), [])
  return (
    <svg viewBox="0 0 400 160" className="home-hero-art pointer-events-none absolute -end-6 top-1/2 hidden h-[150%] -translate-y-1/2 opacity-70 md:block" aria-hidden>
      <defs>
        <radialGradient id="homeGlow"><stop offset="0" stopColor="var(--accent-to, #c026d3)" stopOpacity=".55" /><stop offset="1" stopColor="var(--accent-to, #c026d3)" stopOpacity="0" /></radialGradient>
        <linearGradient id="homeLine" x1="0" x2="1"><stop offset="0" stopColor="var(--accent-from, #6d28d9)" /><stop offset="1" stopColor="var(--accent-to, #c026d3)" /></linearGradient>
      </defs>
      <circle cx="200" cy="80" r="90" fill="url(#homeGlow)" />
      <g className="home-drift" stroke="url(#homeLine)" strokeWidth=".6" opacity=".55">
        {dots.slice(1).map((d, i) => <line key={i} x1={dots[i].x} y1={dots[i].y} x2={d.x} y2={d.y} />)}
      </g>
      <g className="home-drift">
        {dots.map((d, i) => <circle key={i} cx={d.x} cy={d.y} r={d.s} fill={i % 3 ? 'var(--accent-from, #6d28d9)' : 'var(--accent-to, #c026d3)'} />)}
      </g>
    </svg>
  )
}

function Tile({ icon: Icon, label, value, sub, tone, onClick }: { icon: LucideIcon; label: string; value: React.ReactNode; sub?: React.ReactNode; tone: string; onClick?: () => void }) {
  const body = (
    <>
      <span className={cn('flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-gradient-to-br text-white shadow-card', tone)}><Icon className="h-5 w-5" aria-hidden /></span>
      <span className="min-w-0">
        <span className="block text-[11px] font-bold uppercase tracking-wider text-gray-500">{label}</span>
        <span className="num block text-2xl font-extrabold leading-tight text-gray-900">{value}</span>
        {sub && <span className="block truncate text-xs text-gray-500">{sub}</span>}
      </span>
    </>
  )
  const cls = 'card-neo flex items-center gap-3 rounded-2xl border border-border bg-surface p-4 text-start shadow-card'
  return onClick ? <button type="button" onClick={onClick} className={cn(cls, 'hover-pop')}>{body}</button> : <div className={cls}>{body}</div>
}

function Timeline({ items, showUser }: { items: Event[]; showUser?: boolean }) {
  return (
    <ol className="relative space-y-3 ps-1">
      <span aria-hidden className="absolute bottom-2 start-[15px] top-2 w-px bg-border" />
      {items.map((e, i) => {
        const info = eventInfo(e.event)
        const I = info.icon
        return (
          <li key={i} className="relative flex items-start gap-3">
            <span className={cn('relative z-10 flex h-[30px] w-[30px] shrink-0 items-center justify-center rounded-full text-white ring-4 ring-surface', info.tone)}><I className="h-3.5 w-3.5" aria-hidden /></span>
            <div className="min-w-0 flex-1 pt-0.5">
              <div className="flex flex-wrap items-baseline gap-x-2">
                <span className="text-sm font-semibold text-gray-900">{info.label}</span>
                {showUser && e.user && <span className="text-xs font-semibold text-primary">{e.user}</span>}
                <time className="ms-auto text-xs text-gray-500" dateTime={e.at ?? undefined} title={when(e.at)}>{ago(e.at)}</time>
              </div>
              {e.detail && <p className="truncate text-xs text-gray-500" title={e.detail}>{e.detail}</p>}
            </div>
          </li>
        )
      })}
    </ol>
  )
}

export function HomeTab() {
  const q = useQuery({ queryKey: ['home'], queryFn: () => apiFetch<Summary>('/api/home/summary'), refetchInterval: 30_000 })
  const d = q.data
  const a = d?.admin
  const healthy = a?.health === 'healthy'
  const backupOld = a?.backup_age_s != null && a.backup_age_s > 36 * 3600

  return (
    <div className="space-y-4">
      <section className="hero-card relative overflow-hidden rounded-3xl border border-border bg-surface p-6 shadow-sm">
        <div aria-hidden className="pointer-events-none absolute inset-0 opacity-[0.18]"
          style={{ background: 'radial-gradient(60% 140% at 0% 0%, var(--accent-from, #6d28d9), transparent 60%), radial-gradient(40% 120% at 100% 100%, var(--accent-to, #c026d3), transparent 65%)' }} />
        <HeroArt />
        <div className="relative flex flex-wrap items-center gap-4">
          <span className="flex h-14 w-14 shrink-0 items-center justify-center rounded-2xl bg-gradient-primary text-white shadow-glow"><PRODUCT.icon className="h-7 w-7" aria-hidden /></span>
          <div className="min-w-0">
            <p className="text-sm font-semibold text-gray-500">{greeting()}{d ? ',' : ''}</p>
            <h2 className="text-2xl font-extrabold tracking-tight text-gray-900 md:text-3xl">{d ? d.username : <span className="inline-block h-8 w-40 animate-pulse rounded-lg bg-muted align-middle" />}</h2>
            <p className="mt-0.5 text-sm text-gray-600">{PRODUCT.tagline}</p>
          </div>
        </div>
        <div className="relative mt-5 flex flex-wrap gap-2">
          <button type="button" onClick={() => useTourStore.getState().start()} className="inline-flex items-center gap-1.5 rounded-full border border-border bg-surface/80 px-3.5 py-1.5 text-xs font-semibold text-gray-700 backdrop-blur-sm hover:border-primary hover:text-primary">
            <Sparkles className="h-3.5 w-3.5" aria-hidden /> Quick tour
          </button>
          <button type="button" onClick={() => usePersonalize.getState().setPanelOpen(true)} className="inline-flex items-center gap-1.5 rounded-full border border-border bg-surface/80 px-3.5 py-1.5 text-xs font-semibold text-gray-700 backdrop-blur-sm hover:border-primary hover:text-primary">
            <Palette className="h-3.5 w-3.5" aria-hidden /> Personalise
          </button>
          <button type="button" onClick={() => go('team')} className="inline-flex items-center gap-1.5 rounded-full border border-border bg-surface/80 px-3.5 py-1.5 text-xs font-semibold text-gray-700 backdrop-blur-sm hover:border-primary hover:text-primary">
            <Users className="h-3.5 w-3.5" aria-hidden /> Team Workspace <ArrowRight className="h-3 w-3" aria-hidden />
          </button>
        </div>
      </section>

      {ProductHome && <Suspense fallback={<Skeleton rows={2} />}><ProductHome /></Suspense>}

      {q.error ? <ErrorBox error={q.error} title="Home could not load" retry={() => void q.refetch()} /> : null}

      {a && (
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-4">
          <Tile icon={Users} label="People" value={fmtInt(a.users.active)} sub={`${fmtInt(a.users.total)} accounts · ${fmtInt(a.users.admins)} admins`} tone="from-violet-500 to-fuchsia-500" onClick={() => go('admin')} />
          <Tile icon={Wifi} label="Online now" value={fmtInt(a.online_here)} sub="open browser sessions on this server" tone="from-sky-500 to-cyan-500" />
          <Tile icon={UserCheck} label="Sign-ins · 24 h" value={fmtInt(a.last_24h.sign_ins)} sub={a.last_24h.failed_sign_ins ? <span className="text-danger">{fmtInt(a.last_24h.failed_sign_ins)} failed</span> : 'no failed attempts'} tone="from-emerald-500 to-teal-500" onClick={() => go('logs')} />
          <Tile icon={ShieldCheck} label="Two-step sign-in" value={a.users.total ? `${Math.round((100 * a.users.mfa) / a.users.total)}%` : '–'} sub={`${fmtInt(a.users.mfa)} of ${fmtInt(a.users.total)} accounts`} tone="from-amber-500 to-orange-500" onClick={() => go('admin')} />
        </div>
      )}

      <div className={cn('grid gap-4', a ? 'xl:grid-cols-3' : 'lg:grid-cols-2')}>
        {a && (
          <Panel title="System" icon={Activity} tone="from-teal-500 to-sky-500" info="Live state of this installation. Details are in Monitoring.">
            <ul className="space-y-2.5 text-sm">
              <li className="flex items-center gap-3 rounded-xl bg-muted/50 px-3 py-2.5">
                {healthy ? <CheckCircle2 className="h-5 w-5 text-success" aria-hidden /> : <AlertTriangle className="h-5 w-5 text-warning" aria-hidden />}
                <span className="font-semibold">Database and cache</span>
                <span className={cn('ms-auto rounded-full px-2 py-0.5 text-[11px] font-bold', healthy ? 'bg-emerald-100 text-emerald-800' : 'bg-amber-100 text-amber-900')}>{a.health ?? 'unknown'}</span>
              </li>
              <li className="flex items-center gap-3 rounded-xl bg-muted/50 px-3 py-2.5">
                <DatabaseBackup className={cn('h-5 w-5', a.backup_age_s == null || backupOld ? 'text-warning' : 'text-success')} aria-hidden />
                <span className="font-semibold">Newest backup</span>
                <span className="ms-auto text-xs text-gray-600">{a.backup_age_s == null ? 'none yet' : `${fmtDur(a.backup_age_s)} ago`}</span>
              </li>
            </ul>
            <button type="button" onClick={() => go('monitoring')} className="mt-3 inline-flex items-center gap-1 text-xs font-semibold text-primary hover:underline">Open Monitoring <ArrowRight className="h-3 w-3" aria-hidden /></button>
          </Panel>
        )}
        {a && (
          <Panel title="Needs attention" icon={AlertTriangle} tone="from-rose-500 to-orange-500" info="The newest warnings and critical events in the audit log.">
            {a.problems.length ? <Timeline items={a.problems} showUser /> : (
              <div className="flex flex-col items-center gap-2 py-6 text-center">
                <CheckCircle2 className="h-9 w-9 text-success" aria-hidden />
                <p className="text-sm font-semibold text-gray-900">All quiet</p>
                <p className="text-xs text-gray-500">No warnings in the audit log.</p>
              </div>
            )}
          </Panel>
        )}
        <Panel title="Your recent activity" icon={Clock} tone="from-indigo-500 to-violet-500" info="Sign-ins and changes to your own account. If something here was not you, change your password.">
          {!d ? <Skeleton rows={4} /> : d.activity.length ? <Timeline items={d.activity} /> : <p className="py-6 text-center text-sm text-gray-500">Nothing yet.</p>}
        </Panel>
      </div>
    </div>
  )
}
