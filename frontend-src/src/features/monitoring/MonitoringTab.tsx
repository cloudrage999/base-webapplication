import { lazy, Suspense, useEffect, useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Activity, ExternalLink, Server, Boxes, BellRing } from 'lucide-react'
import { alertDialog } from '@/store/confirm'
import { apiFetch } from '@/lib/api'
import { Card, CardContent, CardHeader, SectionPill } from '@/components/ui/card'
import { Button } from '@/components/ui/button'
import { Hint } from '@/components/ui/hint'
import { chartInfo } from '@/lib/chartInfo'
import { useAuthStore } from '@/store/auth'
import { TelemetrySection } from './TelemetrySection'
import { BuiltinHealth } from './BuiltinHealth'
import { SubTabs, TabBadge, useSub } from '@/components/ui/SubTabs'
import { Layers, ServerCog } from 'lucide-react'

// the Infrastructure Center is its own chunk: it loads when its sub-tab is first opened
const InfraCenter = lazy(() => import('@/features/infra/InfraCenter').then((m) => ({ default: m.InfraCenter })))

type Sample = { labels: Record<string, string>; value: number }
type Snapshot = {
  ts: number
  available: boolean
  scope: 'admin' | 'user'
  grafana?: string
  data: Record<string, Sample[] | null>
}

const one = (s?: Sample[] | null) => (s && s.length ? s[0].value : undefined)
const fmtBytes = (v?: number) => {
  if (v === undefined) return '–'
  const u = ['B', 'KB', 'MB', 'GB', 'TB']
  let i = 0
  while (v >= 1024 && i < u.length - 1) {
    v /= 1024
    i++
  }
  return `${v.toFixed(i > 1 ? 1 : 0)} ${u[i]}`
}
const fmtUp = (s?: number) => (s === undefined ? '–' : s > 86400 ? `${(s / 86400).toFixed(1)}d` : s > 3600 ? `${(s / 3600).toFixed(1)}h` : `${Math.round(s / 60)}m`)
const byName = (s?: Sample[] | null, key = 'name') => Object.fromEntries((s ?? []).map((x) => [x.labels[key] ?? x.labels.container ?? '', x.value]))

function Spark({ points, color = '#2563eb' }: { points: number[]; color?: string }) {
  if (points.length < 2) return <svg width="96" height="26" aria-hidden />
  const max = Math.max(...points, 1)
  const d = points.map((p, i) => `${(i / (points.length - 1)) * 96},${24 - (p / max) * 22}`).join(' ')
  return (
    <svg width="96" height="26" aria-hidden>
      <polyline points={d} fill="none" stroke={color} strokeWidth="1.6" />
    </svg>
  )
}

function Tile({ label, value, sub, spark, warn }: { label: string; value: string; sub?: string; spark?: number[]; warn?: boolean }) {
  return (
    <div className={`rounded-xl border px-4 py-3 ${warn ? 'border-rose-300 bg-rose-50' : 'border-border bg-muted/40'}`}>
      <div className="text-xs font-medium text-gray-500">{label}</div>
      <div className="flex items-end justify-between gap-2">
        <div className="text-2xl font-bold tabular-nums text-gray-900">{value}</div>
        {spark && <Spark points={spark} color={warn ? '#e11d48' : '#2563eb'} />}
      </div>
      {sub && <div className="text-xs text-gray-500">{sub}</div>}
    </div>
  )
}

function Bar({ pct, warn }: { pct: number; warn?: boolean }) {
  return (
    <div className="h-2 w-24 overflow-hidden rounded bg-muted" role="img" aria-label={`${pct.toFixed(0)} percent`}>
      <div className={`h-full ${warn || pct > 85 ? 'bg-rose-500' : pct > 65 ? 'bg-amber-500' : 'bg-emerald-500'}`} style={{ width: `${Math.min(100, pct)}%` }} />
    </div>
  )
}

type MonSub = 'live' | 'deep' | 'infra'

/** Monitoring: Live and Deep dive, plus Infrastructure (servers, remote access, alerts...). Infrastructure stays mounted once
 *  opened, so open remote terminals and desktops survive a look at another view. */
export function MonitoringTab({ active = true }: { active?: boolean }) {
  const role = useAuthStore((s) => s.role)
  const [sub, setSub] = useSub<MonSub>('monitoring', ['live', 'deep', 'infra'], 'live')
  const [infraSeen, setInfraSeen] = useState(sub === 'infra')
  useEffect(() => { if (sub === 'infra') setInfraSeen(true) }, [sub])
  return (
    <>
      <MonitoringViews active={active} sub={sub} setSub={setSub} />
      {role === 'admin' && infraSeen && (
        <div hidden={sub !== 'infra'} className="mt-4">
          <Suspense fallback={<div className="py-8 text-center text-sm text-gray-400">Loading…</div>}><InfraCenter active={active && sub === 'infra'} /></Suspense>
        </div>
      )}
    </>
  )
}

function MonitoringViews({ active, sub, setSub }: { active: boolean; sub: MonSub; setSub: (v: MonSub) => void }) {
  const role = useAuthStore((s) => s.role)
  // Grafana trusts nginx, nginx trusts a short-lived admin-only cookie: mint it, then open.
  const openGrafana = async () => {
    try {
      await apiFetch('/api/monitoring/grafana-session', { method: 'POST' })
      window.open('/grafana/d/appbase-overview', '_blank')
    } catch {
      void alertDialog({ type: 'error', title: 'Grafana did not open', message: 'Could not open Grafana (admin only, or the Grafana container is not running).' })
    }
  }
  const { data, error } = useQuery({
    queryKey: ['monitoring'],
    queryFn: () => apiFetch<Snapshot>('/api/monitoring/snapshot'),
    refetchInterval: sub === 'infra' ? false : 5000,
  })
  // rolling history for the sparklines (kept client side: Prometheus has the long history in Grafana)
  const hist = useRef<Record<string, number[]>>({})
  const [, force] = useState(0)
  useEffect(() => {
    if (!data) return
    const push = (k: string, v: number) => {
      const a = (hist.current[k] ??= [])
      a.push(v)
      if (a.length > 60) a.shift()
    }
    push('cpu', one(data.data.host_cpu) ?? 0)
    push('ws', one(data.data.ws_connections) ?? 0)
    force((n) => n + 1)
  }, [data])

  const subTabs = (n: number) => (
    <SubTabs id="mon" label="Monitoring views" value={sub} onChange={setSub}
      tabs={[{ id: 'live', label: 'Live', icon: Activity, badge: <TabBadge n={n} /> }, { id: 'deep', label: 'Deep dive', icon: Layers }, { id: 'infra', label: 'Infrastructure', icon: ServerCog }]} />
  )
  const heading = (n: number, right?: React.ReactNode) => (
    <div className="flex flex-wrap items-center gap-x-5 gap-y-2">
      {/* no title: like every tab, Monitoring starts with its bar (bars line up, nothing jumps when switching tabs) */}
      {subTabs(n)}
      {right && <div className="ms-auto flex flex-wrap items-center gap-2">{right}</div>}
    </div>
  )
  if (sub === 'infra' && role === 'admin') return heading(data?.data?.alerts?.length ?? 0)       // the view itself: MonitoringTab
  if (error) return <p className="py-8 text-center text-danger">Monitoring unavailable: {(error as Error).message}</p>
  if (!data) return <div className="py-8 text-center text-sm text-gray-400">Loading…</div>
  if (!data.available)
    return (   // the history and alerting live in Prometheus; what the backend can tell by itself is still shown
      <div className="space-y-4">
        {role === 'admin' && heading(0)}
        <div role="status" className="rounded-xl border border-amber-300 bg-amber-50 px-4 py-3 text-sm text-amber-900 dark:bg-amber-500/10 dark:text-amber-200">
          <b>Prometheus is not reachable</b>, so history, per-container figures and alerts are not available. Start the monitoring services
          (<code>./manage.sh up</code>). The application itself is unaffected; below is what the backend checks by itself.
        </div>
        <BuiltinHealth active={active} />
      </div>
    )

  const d = data.data
  if (data.scope !== 'admin' || role !== 'admin') return <p className="py-8 text-center text-sm text-gray-500">Monitoring is for administrators.</p>

  const up = byName(d.containers_up, 'container')
  const health = byName(d.containers_health, 'container')
  const restarts = byName(d.containers_restarts, 'container')
  const completed = byName(d.containers_completed, 'container')
  const uptime = byName(d.containers_uptime, 'container')
  const cpu = byName(d.container_cpu)
  const mem = byName(d.container_mem)
  const lim = byName(d.container_mem_limit)
  const thr = byName(d.container_throttle)
  const cpuLim = byName(d.container_cpu_limit)
  const names = Object.keys(up).sort()
  const down = names.filter((n) => up[n] === 0).length
  const sick = names.filter((n) => health[n] === 0).length
  const alerts = d.alerts ?? []
  const lag = (d.loop_lag ?? []).filter((x) => x.labels.stat === 'p99').map((x) => x.value)
  const glance = { up: names.length - down, total: names.length, unhealthy: sick, alerts: alerts.length,
    lagMs: lag.length ? Math.max(...lag) : undefined, online: one(d.ws_users) }

  return (
    <div className="space-y-4">
      {heading(alerts.length, sub === 'deep' && data.grafana && (
        <Button variant="info" size="sm" className="ms-auto" onClick={openGrafana} title="Long-term history and alert rules. Everything you need day to day is on this page.">
          <ExternalLink className="h-3.5 w-3.5" /> Open Grafana
        </Button>
      ))}

      {alerts.length > 0 && (
        <Card className="border-rose-300">
          <CardHeader className="border-none pb-0">
            <SectionPill icon={BellRing} color="pink" className="mb-0">
              Firing alerts ({alerts.length})
            </SectionPill>
          </CardHeader>
          <CardContent className="space-y-1 text-sm">
            {alerts.map((a, i) => (
              <div key={i} className="flex gap-2">
                <span className="font-semibold text-danger">{a.labels.alertname}</span>
                <span className="text-gray-500">{a.labels.container || a.labels.slot || a.labels.user || ''}</span>
              </div>
            ))}
          </CardContent>
        </Card>
      )}

      {sub === 'live' && (
        <div className="space-y-4">
      <TelemetrySection glance={glance} host={{ cpu: one(d.host_cpu), mem: one(d.host_mem), disk: one(d.host_disk), cores: one(d.host_cores), redis: (one(d.redis_mem) !== undefined && (one(d.redis_mem_max) ?? 0) > 0 ? (100 * (one(d.redis_mem) ?? 0)) / (one(d.redis_mem_max) as number) : undefined) }} />

      <Card className="border-t-4 border-t-teal-400">
        <CardHeader className="border-none pb-0">
          <SectionPill icon={Server} color="teal" className="mb-0">
            Data stores &amp; queues
          </SectionPill>
          <Hint>{chartInfo('sec:Data stores & queues')}</Hint>
        </CardHeader>
        <CardContent className="grid grid-cols-2 gap-3 lg:grid-cols-4">
          <Tile label="Host load (1 min)" value={(one(d.host_load1) ?? 0).toFixed(1)} sub={`${one(d.host_cores) ?? '?'} cores · RAM ${fmtBytes(one(d.host_mem_total))}`} spark={hist.current.cpu} warn={(one(d.host_load1) ?? 0) > (one(d.host_cores) ?? 99)} />
          <Tile label="Redis memory" value={fmtBytes(one(d.redis_mem))} sub={`of ${fmtBytes(one(d.redis_mem_max))} · ${(one(d.redis_ops) ?? 0).toFixed(0)} ops/s · hit ${((one(d.redis_hit_ratio) ?? 0) * 100).toFixed(0)}%`} warn={!!one(d.redis_mem_max) && (one(d.redis_mem) ?? 0) / (one(d.redis_mem_max) ?? 1) > 0.85} />
          <Tile label="Postgres" value={`${(one(d.pg_connections) ?? 0).toFixed(0)} conn`} sub={`${(one(d.pg_tps) ?? 0).toFixed(1)} tx/s`} />
          <Tile label="WebSockets" value={`${(one(d.ws_connections) ?? 0).toFixed(0)}`} sub={`dropped ${(one(d.ws_dropped_rate) ?? 0).toFixed(1)}/s`} spark={hist.current.ws} warn={(one(d.ws_dropped_rate) ?? 0) > 0} />
        </CardContent>
      </Card>

        </div>
      )}
      {sub === 'deep' && (
        <div className="space-y-4">
      <Card defaultFolded className="border-t-4 border-t-indigo-400">
        <CardHeader className="border-none pb-0">
          <SectionPill icon={Boxes} color="indigo" className="mb-0">
            Containers — {names.length - down} up{down ? `, ${down} DOWN` : ''}
            {sick ? `, ${sick} unhealthy` : ''}
          </SectionPill>
          <Hint>{chartInfo('sec:Containers')}</Hint>
        </CardHeader>
        <CardContent className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead>
              <tr className="border-b border-border text-start text-gray-500">
                <th className="py-2 font-medium">Container</th>
                <th className="font-medium">State</th>
                <th className="font-medium">CPU</th>
                <th className="font-medium">Memory</th>
                <th className="font-medium">Throttle</th>
                <th className="font-medium">Restarts</th>
                <th className="font-medium">Uptime</th>
              </tr>
            </thead>
            <tbody>
              {names.map((n) => {
                const cn = n
                const pct = lim[cn] && lim[cn] < 1e15 ? (100 * (mem[cn] ?? 0)) / lim[cn] : undefined
                const stateTxt = completed[n] === 1 ? 'completed ✓ (one-shot)' : up[n] === 0 ? 'DOWN' : health[n] === 0 ? 'unhealthy' : health[n] === 1 ? 'starting' : health[n] === 2 ? 'healthy' : 'running'
                const bad = up[n] === 0 || health[n] === 0
                return (
                  <tr key={n} className="border-b border-border last:border-0">
                    <td className="py-2 font-mono text-xs">{n.replace(/^appbase-/, '')}</td>
                    <td className={bad ? 'font-bold text-danger' : health[n] === 2 || completed[n] === 1 ? 'text-success' : ''} title={completed[n] === 1 ? 'A one-shot setup container that ran once and finished successfully. It is not supposed to keep running.' : undefined}>{stateTxt}</td>
                    <td className="tabular-nums">{cpu[cn] === undefined ? '–' : `${cpu[cn].toFixed(0)}%`}{cpuLim[cn] > 0 && cpuLim[cn] < 1000 ? <span className="text-xs text-gray-400"> of {(cpuLim[cn] * 100).toFixed(0)}%</span> : null}</td>
                    <td>
                      <div className="flex items-center gap-2">
                        {pct !== undefined && <Bar pct={pct} />}
                        <span className="text-xs tabular-nums text-gray-500">{fmtBytes(mem[cn])}</span>
                      </div>
                    </td>
                    <td className={`tabular-nums ${(thr[cn] ?? 0) > 1 ? 'font-semibold text-danger' : ''}`}>{thr[cn] === undefined ? '–' : thr[cn].toFixed(1)}</td>
                    <td className={`tabular-nums ${(restarts[n] ?? 0) > 0 ? 'text-amber-600' : ''}`}>{restarts[n] ?? 0}</td>
                    <td className="tabular-nums">{fmtUp(uptime[n])}</td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </CardContent>
      </Card>

        </div>
      )}
    </div>
  )
}
