import { useQuery } from '@tanstack/react-query'
import { Orbit } from 'lucide-react'
import { apiFetch } from '@/lib/api'
import { Card, CardContent, CardHeader, SectionPill } from '@/components/ui/card'
import { Hint } from '@/components/ui/hint'
import { chartInfo } from '@/lib/chartInfo'
import type { LabMetrics } from '@/features/hubmetrics/types'

type Live = { enabled: boolean; hub: string | null; now: number; metrics: LabMetrics }

const ms = (v?: number | null) => (v === null || v === undefined ? '—' : v >= 1000 ? `${(v / 1000).toFixed(2)} s` : `${v.toFixed(v < 10 ? 2 : 1)} ms`)

function Ring({ label, pct, sub, warnAt = 85 }: { label: string; pct: number | undefined; sub?: string; warnAt?: number }) {
  const v = pct === undefined || Number.isNaN(pct) ? 0 : Math.max(0, Math.min(100, pct))
  const hot = v >= warnAt
  const mid = v >= warnAt - 20
  const color = hot ? 'rgb(var(--st-rejected))' : mid ? '#f59e0b' : 'rgb(var(--st-accepted))'
  const C = 2 * Math.PI * 46
  return (
    <div className="relative flex flex-col items-center rounded-2xl border border-border bg-muted/40 p-3 text-center" role="img" aria-label={`${label}: ${pct === undefined ? 'no data' : `${v.toFixed(0)} percent`}${hot ? ', over the warning level' : ''}`}>
      {chartInfo(`ring:${label}`) && <span className="absolute end-2 top-2"><Hint>{chartInfo(`ring:${label}`)}</Hint></span>}
      <svg viewBox="0 0 120 120" width="108" height="108" aria-hidden>
        <circle cx="60" cy="60" r="46" fill="none" strokeWidth="11" style={{ stroke: 'var(--chart-grid)' }} />
        <circle cx="60" cy="60" r="46" fill="none" strokeWidth="11" strokeLinecap="round" transform="rotate(-90 60 60)"
          strokeDasharray={`${(v / 100) * C} ${C}`} style={{ stroke: color, filter: `drop-shadow(0 0 6px ${color})`, transition: 'stroke-dasharray .6s cubic-bezier(.22,1,.36,1)' }} />
        <text x="60" y="68" textAnchor="middle" fontSize="24" fontWeight="800" className="fill-current text-gray-900">{pct === undefined ? '–' : `${v.toFixed(0)}%`}</text>
      </svg>
      <div className="text-[11px] font-bold uppercase tracking-wider text-gray-500">{label}{hot ? ' ⚠' : ''}</div>
      {sub && <div className="text-[11px] text-gray-500">{sub}</div>}
    </div>
  )
}

function Kpi({ label, value, tone }: { label: string; value: string; tone: string }) {
  return (
    <div className="relative rounded-2xl border border-border bg-surface p-4 shadow-card">
      {chartInfo(`kpi:${label}`) && <span className="absolute end-2 top-2"><Hint>{chartInfo(`kpi:${label}`)}</Hint></span>}
      <div className="pe-5 text-[11px] font-bold uppercase tracking-wider text-gray-500">{label}</div>
      <div className={`mt-1 text-3xl font-extrabold tabular-nums ${tone}`}>{value}</div>
    </div>
  )
}

export interface HostNumbers { cpu?: number; mem?: number; disk?: number; redis?: number; cores?: number }

/** At a glance: the headline health numbers (response delay, ack latency, unanswered, rejects) and the host as ring gauges.
 *  These are the ONLY places those numbers appear; the cards below show time series and detail, not the same figures again. */
export function TelemetrySection({ active, ackP99, host }: { active: boolean; ackP99?: number; host?: HostNumbers }) {
  const q = useQuery({
    queryKey: ['telemetry-delay'], enabled: active, refetchInterval: 2000,
    queryFn: () => apiFetch<Live>(`/api/hubmetrics/live?since=${Math.floor(Date.now() / 1000) - 120}`),
  })
  const m = q.data?.metrics
  const lat = m?.latency_ms?.all
  const has = !!lat?.count
  return (
    <Card className="border-t-4 border-t-violet-400">
      <CardHeader className="border-none pb-0">
        <SectionPill icon={Orbit} color="indigo" className="mb-0">At a glance{q.data?.hub ? ` · ${q.data.hub}` : ''}</SectionPill>
        <Hint>The few numbers that say whether the system is healthy right now. Red or amber means look here first; everything below is detail.</Hint>
      </CardHeader>
      <CardContent className="space-y-4">
        <div className="grid grid-cols-2 gap-3 lg:grid-cols-5">
          <Kpi label="Response delay p50" value={ms(has ? lat!.p50 : null)} tone="text-st-executed" />
          <Kpi label="Response delay p99" value={ms(has ? lat!.p99 : null)} tone="text-amber-700" />
          <Kpi label="Unanswered" value={(m?.unanswered ?? 0).toLocaleString()} tone="text-st-accepted" />
          <Kpi label="Rejects" value={(m?.rejects.total ?? 0).toLocaleString()} tone="text-st-rejected" />
          <Kpi label="Hub ack p99 (send path)" value={ackP99 === undefined ? '–' : `${ackP99.toFixed(0)} ms`} tone="text-primary" />
        </div>
        {host && (
          <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
            <Ring label="Host CPU" pct={host.cpu} sub={host.cores ? `${host.cores} cores` : undefined} />
            <Ring label="Host RAM" pct={host.mem} />
            <Ring label="Disk /" pct={host.disk} warnAt={85} />
            <Ring label="Redis memory" pct={host.redis} warnAt={90} />
          </div>
        )}
      </CardContent>
    </Card>
  )
}
