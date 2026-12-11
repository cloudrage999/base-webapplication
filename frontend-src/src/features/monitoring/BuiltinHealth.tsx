import { useQuery } from '@tanstack/react-query'
import { HeartPulse } from 'lucide-react'
import { apiFetch } from '@/lib/api'
import { Card, CardContent, CardHeader, SectionPill } from '@/components/ui/card'

// What the backend itself checks, without Prometheus: the databases, Redis, Kafka, the hub link and the pipeline behind it.
// Shown when Prometheus is unreachable, so Monitoring still answers "is the system healthy?" when the monitoring stack is the part that is down.

interface Status {
  active_hub_name?: string | null; has_active_session?: boolean; sender?: string; receiver?: string
  database?: string; database_latency_ms?: number | null; redis?: string; redis_latency_ms?: number | null
  kafka?: string; oracle_refdata?: string; oracle_latency_ms?: number | null
}
interface Pipeline {
  status?: string; hub_connected?: boolean; response_queue_depth?: number; ws_send_queue?: number; redis_ms?: number | null
  loop_lag_ms?: number; uptime_s?: number; mmtp?: { window_room?: number; window_size?: number; sync_rtt_ms?: number } | null
}

type Level = 'ok' | 'warn' | 'bad' | 'off'
const TONE: Record<Level, string> = {
  ok: 'border-emerald-300 bg-emerald-50 text-emerald-800 dark:bg-emerald-500/10 dark:text-emerald-300',
  warn: 'border-amber-300 bg-amber-50 text-amber-800 dark:bg-amber-500/10 dark:text-amber-300',
  bad: 'border-red-300 bg-red-50 text-red-800 dark:bg-red-500/10 dark:text-red-300',
  off: 'border-border bg-muted/50 text-gray-500',
}
const DOT: Record<Level, string> = { ok: 'bg-emerald-500', warn: 'bg-amber-500', bad: 'bg-red-500', off: 'bg-gray-400' }
const lvl = (s?: string): Level => (s === 'connected' ? 'ok' : s === 'connecting' || s === 'checking' ? 'warn' : !s || s === 'not_connected' || s === 'not_configured' ? 'off' : 'bad')
const ms = (v?: number | null) => (v == null ? '' : `${v < 10 ? v.toFixed(2) : v.toFixed(0)} ms`)
const upFor = (s?: number) => (s == null ? '' : s < 120 ? `${Math.round(s)} s` : s < 7200 ? `${Math.round(s / 60)} min` : `${(s / 3600).toFixed(1)} h`)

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
  const st = useQuery({ queryKey: ['mon-builtin-status'], enabled: active, refetchInterval: 5000, queryFn: () => apiFetch<Status>('/api/dashboard/status') })
  const hub = st.data?.active_hub_name
  const pl = useQuery({
    queryKey: ['mon-builtin-pipeline', hub], enabled: active && !!hub, refetchInterval: 3000,
    queryFn: () => apiFetch<Pipeline>(`/api/health/pipeline?hub_name=${encodeURIComponent(hub as string)}`),
  })
  const s = st.data, p = pl.data
  const lag = p?.loop_lag_ms
  const q = p?.response_queue_depth ?? 0
  return (
    <Card className="border-t-4 border-t-emerald-400">
      <CardHeader className="border-none pb-0">
        <SectionPill icon={HeartPulse} color="green" className="mb-0">Built-in health</SectionPill>
        <span className="ms-auto text-xs text-gray-400">from the backend's own checks · every 5 s</span>
      </CardHeader>
      <CardContent className="grid grid-cols-2 gap-2 sm:grid-cols-3 xl:grid-cols-6">
        {st.isError && <p className="col-span-full text-sm text-danger">The backend did not answer: {(st.error as Error).message}</p>}
        <Cell label="PostgreSQL" level={lvl(s?.database)} value={s?.database ?? '…'} sub={ms(s?.database_latency_ms)} />
        <Cell label="Redis" level={lvl(s?.redis)} value={s?.redis ?? '…'} sub={ms(s?.redis_latency_ms)} />
        <Cell label="Kafka" level={s?.kafka === 'connected' ? 'ok' : s ? 'bad' : 'off'} value={s?.kafka === 'connected' ? 'connected' : s ? 'down' : '…'} sub="order & response archive" />
        <Cell label="Oracle" level={lvl(s?.oracle_refdata)} value={s?.oracle_refdata ?? '…'} sub={ms(s?.oracle_latency_ms)} />
        <Cell label="Hub link" level={!s ? 'off' : !s.has_active_session ? 'off' : s.sender === 'connected' && s.receiver === 'connected' ? 'ok' : 'warn'}
          value={!s ? '…' : s.has_active_session ? `${hub}` : 'no session'} sub={s?.has_active_session ? `sender ${s.sender} · receiver ${s.receiver}` : undefined} />
        <Cell label="Event loop" level={lag == null ? 'off' : lag > 250 ? 'bad' : lag > 50 ? 'warn' : 'ok'} value={lag == null ? '–' : `${lag.toFixed(0)} ms lag`} sub={p ? `up ${upFor(p.uptime_s)}` : 'needs a hub session'} />
        {p && <Cell label="Response queue" level={q > 5000 ? 'bad' : q > 500 ? 'warn' : 'ok'} value={q.toLocaleString()} sub="waiting to be processed" />}
        {p?.mmtp && <Cell label="Hub window" level={(p.mmtp.window_room ?? 0) === 0 ? 'warn' : 'ok'} value={`${(p.mmtp.window_room ?? 0).toLocaleString()} / ${(p.mmtp.window_size ?? 0).toLocaleString()}`} sub={`sync round trip ${ms(p.mmtp.sync_rtt_ms) || '–'}`} />}
        {p && <Cell label="Browser push queue" level={(p.ws_send_queue ?? 0) > 1000 ? 'warn' : 'ok'} value={(p.ws_send_queue ?? 0).toLocaleString()} sub="messages not yet pushed" />}
      </CardContent>
    </Card>
  )
}
