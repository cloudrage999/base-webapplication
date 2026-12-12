import { Orbit } from 'lucide-react'
import { Card, CardContent, CardHeader, SectionPill } from '@/components/ui/card'
import { InfoTip } from '@/components/ui/hint'
import { chartInfo } from '@/lib/chartInfo'
import { Hint } from '@/components/ui/hint'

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
export interface GlanceNumbers { up: number; total: number; unhealthy: number; alerts: number; lagMs?: number; online?: number }

/** At a glance: the few numbers that say whether the system is healthy right now, and the host as ring gauges. Red or amber
 *  means look here first; everything below is detail. */
export function TelemetrySection({ glance, host }: { glance: GlanceNumbers; host?: HostNumbers }) {
  const bad = glance.total - glance.up + glance.unhealthy
  return (
    <Card className="border-t-4 border-t-violet-400">
      <CardHeader className="border-none pb-0">
        <SectionPill icon={Orbit} color="indigo" className="mb-0">At a glance</SectionPill>
        <InfoTip text="Updates every 5 seconds. History lives in Grafana." />
      </CardHeader>
      <CardContent className="space-y-4">
        <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
          <Kpi label="Containers up" value={`${glance.up} / ${glance.total}`} tone={bad ? 'text-st-rejected' : 'text-st-accepted'} />
          <Kpi label="Firing alerts" value={String(glance.alerts)} tone={glance.alerts ? 'text-st-rejected' : 'text-gray-900'} />
          <Kpi label="Event-loop lag p99" value={glance.lagMs === undefined ? '–' : `${glance.lagMs.toFixed(1)} ms`} tone={(glance.lagMs ?? 0) > 100 ? 'text-amber-700' : 'text-primary'} />
          <Kpi label="People online" value={glance.online === undefined ? '–' : String(glance.online)} tone="text-st-executed" />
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
