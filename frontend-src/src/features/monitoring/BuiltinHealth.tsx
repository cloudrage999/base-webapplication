import { useQuery } from '@tanstack/react-query'
import { HeartPulse } from 'lucide-react'
import { apiFetch } from '@/lib/api'
import { Card, CardContent, CardHeader, SectionPill } from '@/components/ui/card'

// What the backend itself checks, without Prometheus: the database, Redis, its own event loop and the browser push queue.
// Monitoring still answers "is the system healthy?" when the monitoring stack is the part that is down.

interface Health {
  status?: string; database?: string; database_latency_ms?: number | null; redis?: string; redis_latency_ms?: number | null
  websocket_connections?: number; loop_lag?: { p99_ms: number; max_ms: number }; instance?: string; uptime_s?: number; ws_send_queue?: number
}

interface AuditHealth { state: 'ok' | 'degraded' | 'failing'; spool_pending: number; db_writes: number; spooled: number; lost: number; last_error: string | null }

type Level = 'ok' | 'warn' | 'bad' | 'off'
const TONE: Record<Level, string> = {
  ok: 'border-emerald-300 bg-emerald-50 text-emerald-800 dark:bg-emerald-500/10 dark:text-emerald-300',
  warn: 'border-amber-300 bg-amber-50 text-amber-800 dark:bg-amber-500/10 dark:text-amber-300',
  bad: 'border-red-300 bg-red-50 text-red-800 dark:bg-red-500/10 dark:text-red-300',
  off: 'border-border bg-muted/50 text-gray-500',
}
const DOT: Record<Level, string> = { ok: 'bg-emerald-500', warn: 'bg-amber-500', bad: 'bg-red-500', off: 'bg-gray-400' }
const lvl = (s?: string): Level => (s === 'connected' ? 'ok' : s === 'connecting' || s === 'checking' ? 'warn' : !s ? 'off' : 'bad')
const ms = (v?: number | null) => (v == null ? '' : `${v < 10 ? v.toFixed(2) : v.toFixed(0)} ms`)
const upFor = (s?: number) => (s == null ? '' : s < 120 ? `${Math.round(s)} s` : s < 7200 ? `${Math.round(s / 60)} min` : s < 172800 ? `${(s / 3600).toFixed(1)} h` : `${(s / 86400).toFixed(1)} days`)

function Cell({ label, level, value, sub }: { label: string; level: Level; value: string; sub?: string }) {
  return (
    <div className={`rounded-xl border px-3 py-2 ${TONE[level]}`}>
      <div className="flex items-center gap-1.5 text-[11px] font-bold uppercase tracking-wide opacity-80"><span className={`h-2 w-2 rounded-full ${DOT[level]}`} aria-hidden />{label}</div>
      <div className="mt-0.5 text-sm font-extrabold tabular-nums">{value}</div>
      {sub && <div className="text-[11px] opacity-75">{sub}</div>}
    </div>
  )
}

export function BuiltinHealth({ active = true }: { active?: boolean }) {
  const q = useQuery({ queryKey: ['mon-builtin-health'], enabled: active, refetchInterval: 5000, queryFn: () => apiFetch<Health>('/api/admin/health') })
  const h = q.data
  const lag = h?.loop_lag?.p99_ms
  const push = h?.ws_send_queue ?? 0
  const aq = useQuery({ queryKey: ['mon-audit-health'], enabled: active, refetchInterval: 15000, queryFn: () => apiFetch<AuditHealth>('/api/admin/audit/health') })
  const a = aq.data
  return (
    <Card className="border-t-4 border-t-emerald-400">
      <CardHeader className="border-none pb-0">
        <SectionPill icon={HeartPulse} color="green" className="mb-0">Built-in health</SectionPill>
        <span className="ms-auto text-xs text-gray-400">from the backend's own checks · every 5 s</span>
      </CardHeader>
      <CardContent className="grid grid-cols-2 gap-2 sm:grid-cols-3 xl:grid-cols-6">
        {q.isError && <p className="col-span-full text-sm text-danger">The backend did not answer: {(q.error as Error).message}</p>}
        <Cell label="PostgreSQL" level={lvl(h?.database)} value={h?.database ?? '…'} sub={ms(h?.database_latency_ms)} />
        <Cell label="Redis" level={lvl(h?.redis)} value={h?.redis ?? '…'} sub={ms(h?.redis_latency_ms)} />
        <Cell label="Event loop" level={lag == null ? 'off' : lag > 250 ? 'bad' : lag > 50 ? 'warn' : 'ok'} value={lag == null ? '–' : `${lag.toFixed(0)} ms lag p99`} sub={h ? `up ${upFor(h.uptime_s)}` : undefined} />
        <Cell label="Live connections" level={h ? 'ok' : 'off'} value={h ? String(h.websocket_connections ?? 0) : '…'} sub={h?.instance ? `on ${h.instance}` : undefined} />
        <Cell label="Browser push queue" level={!h ? 'off' : push > 1000 ? 'warn' : 'ok'} value={h ? push.toLocaleString() : '…'} sub="messages not yet pushed" />
        <Cell label="Audit trail" level={!a ? 'off' : a.state === 'ok' ? 'ok' : a.state === 'degraded' ? 'warn' : 'bad'}
          value={!a ? '…' : a.state === 'ok' ? 'recording' : a.state === 'degraded' ? `${a.spool_pending} waiting` : a.lost ? `${a.lost} lost` : 'spool unreadable'}
          sub={!a ? undefined : a.state === 'ok' ? 'every event in the database' : a.last_error ? `database: ${a.last_error.slice(0, 60)}` : 'events kept on disk until the database answers'} />
      </CardContent>
    </Card>
  )
}
