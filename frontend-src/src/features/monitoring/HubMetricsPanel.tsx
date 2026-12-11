import { useEffect, useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Gauge, RotateCcw } from 'lucide-react'
import { apiFetch } from '@/lib/api'
import { Card, CardContent, CardHeader, SectionPill } from '@/components/ui/card'
import { Hint } from '@/components/ui/hint'
import { chartInfo } from '@/lib/chartInfo'
import { Button } from '@/components/ui/button'
import { TimelineChart } from '@/features/scenarios/TimelineChart'
import { LatencyHistogram } from '@/features/hubmetrics/LatencyHistogram'
import type { LabMetrics } from '@/features/hubmetrics/types'

type Bucket = { t: number; sent: number; recv: number; p50: number | null; p99: number | null; max: number | null; g: number[] }
type Live = { enabled: boolean; hub: string | null; now: number; metrics: LabMetrics; series: Bucket[] }
const WINDOW = 300
const ms = (v?: number | null) => (v === null || v === undefined ? '—' : v >= 1000 ? `${(v / 1000).toFixed(2)} s` : `${v.toFixed(v < 10 ? 2 : 1)} ms`)

function Cap({ children, info }: { children: string; info: string }) {
  return <div className="mb-1 flex items-center justify-between text-[11px] font-bold uppercase text-gray-500"><span>{children}</span>{!info.startsWith('tl:') && <Hint>{chartInfo(info)}</Hint>}</div>
}

function Stat({ label, value, sub }: { label: string; value: string; sub?: string }) {
  return (
    <div className="rounded-xl border border-border bg-muted/40 px-4 py-3">
      <div className="text-xs font-medium text-gray-500">{label}</div>
      <div className="text-2xl font-bold tabular-nums text-gray-900">{value}</div>
      {sub && <div className="text-xs text-gray-500">{sub}</div>}
    </div>
  )
}

/** Live hub round-trip metrics of your own session: delay of the responses (wire write -> socket read, by kind) and
 *  throughput webapp <-> hub, per second for the last 5 minutes.  Also what Design Scenarios record. */
export function HubMetricsPanel({ active }: { active: boolean }) {
  const [rows, setRows] = useState<Bucket[]>([])
  const last = useRef(0)
  const q = useQuery({
    queryKey: ['hubmetrics'], enabled: active, refetchInterval: 1000,
    queryFn: async () => {
      const r = await apiFetch<Live>(`/api/hubmetrics/live?since=${last.current}`)
      return r
    },
  })
  useEffect(() => {
    const d = q.data
    if (!d?.series) return
    if (d.series.length) {
      setRows((cur) => {
        const m = new Map(cur.map((b) => [b.t, b]))
        d.series.forEach((b) => m.set(b.t, b))
        return [...m.values()].sort((a, b) => a.t - b.t).slice(-WINDOW)
      })
      last.current = Math.max(0, d.series[d.series.length - 1].t - 1)       // re-fetch the open second
    }
  }, [q.data])
  const d = q.data
  const m = d?.metrics
  const reset = async () => { await apiFetch('/api/hubmetrics/reset', { method: 'POST' }); setRows([]); last.current = 0 }
  const cur = rows.length ? rows[rows.length - 1] : undefined
  const lat = m?.latency_ms
  // fill empty seconds so the x axis is real time
  const t0 = rows.length ? rows[0].t : 0
  const n = rows.length ? rows[rows.length - 1].t - t0 + 1 : 0
  const at = (key: keyof Bucket) => Array.from({ length: n }, (_, i) => (rows.find((r) => r.t === t0 + i)?.[key] as number | null) ?? null)
  const labels = Array.from({ length: n }, (_, i) => { const dt = new Date((t0 + i) * 1000); return dt.toTimeString().slice(0, 8) })
  return (
    <Card className="border-t-4 border-t-sky-400">
      <CardHeader className="border-none pb-0">
        <div className="flex items-center gap-2">
          <SectionPill icon={Gauge} color="teal" className="mb-0">Your hub session · time series{d?.hub ? ` · ${d.hub}` : ''}</SectionPill>
          <Hint>{chartInfo('sec:Your hub session')}</Hint>
          <Button size="sm" variant="ghost" className="ms-auto" onClick={() => void reset()} title="Reset counters and the chart window"><RotateCcw className="h-3.5 w-3.5" /> Reset</Button>
        </div>
      </CardHeader>
      <CardContent className="space-y-4">
        {d && !d.enabled && <p className="text-sm text-amber-700">Hub round-trip measurement is switched off (LAB_STAMPS=0 on the backend).</p>}
        <div className="grid grid-cols-2 gap-3 lg:grid-cols-2">
          <Stat label="Your throughput now" value={`↑ ${cur?.sent ?? 0} · ↓ ${cur?.recv ?? 0}`} sub={`msg/s · average ↑ ${m?.throughput.sent_per_s ?? 0} ↓ ${m?.throughput.recv_per_s ?? 0}`} />
          <Stat label="Slowest response" value={ms(lat?.all?.count ? lat.all.max : null)} sub={`pending peak ${(m?.pending_max ?? 0).toLocaleString()}${m && m.received ? ` · ${((m.rejects.total / m.received) * 100).toFixed(1)}% rejected` : ''}`} />
        </div>
        {rows.length < 2 ? <p className="py-6 text-center text-sm text-gray-500">Waiting for traffic — send orders from the Orders tab and the charts fill in.</p> : (
          <div className="grid gap-4 lg:grid-cols-2">
            <div><Cap info="tl:mon:latency">Response delay (ms), per second</Cap>
              <TimelineChart id="mon:latency" dots={false} height={200} labels={labels} total={n} series={[{ label: 'p50', color: '#16a34a', data: at('p50') }, { label: 'p99', color: '#dc2626', data: at('p99') }, { label: 'max', color: '#a855f7', data: at('max'), dash: true }]} yTitle="ms" /></div>
            <div><Cap info="tl:mon:throughput">Throughput webapp ⇄ hub (msg/s)</Cap>
              <TimelineChart id="mon:throughput" dots={false} height={200} labels={labels} total={n} series={[{ label: 'sent', color: '#0ea5e9', data: at('sent') }, { label: 'received', color: '#16a34a', data: at('recv') }]} yTitle="msg/s" /></div>
          </div>
        )}
        {m && m.latency_ms.all.count > 0 && (
          <details className="rounded-lg border border-border p-3"><summary className="cursor-pointer text-xs font-bold uppercase text-gray-500">Delay distribution &amp; message kinds</summary>
          <div className="mt-3 grid gap-4 lg:grid-cols-[2fr_1fr]">
            <div><Cap info="sec:Delay distribution">Delay distribution since reset</Cap><LatencyHistogram h={m.histogram} p50={m.latency_ms.all.p50} p99={m.latency_ms.all.p99} /></div>
            <div><Cap info="sec:By message kind">By message kind</Cap>
              <table className="w-full text-xs"><thead><tr className="text-start text-gray-500"><th>Kind</th><th className="text-end">Count</th><th className="text-end">p50</th><th className="text-end">p99</th></tr></thead>
                <tbody>{Object.entries(m.by_type).map(([t, v]) => <tr key={t} className="border-t border-border"><td className="py-0.5 font-mono">{t}</td><td className="num text-end">{v.count.toLocaleString()}</td><td className="num text-end">{ms(v.p50)}</td><td className="num text-end">{ms(v.p99)}</td></tr>)}</tbody></table>
              {m.sync_rtt_ms && <p className="mt-2 text-[11px] text-gray-500">Sync round trip p50 {ms(m.sync_rtt_ms.p50)} · p99 {ms(m.sync_rtt_ms.p99)}</p>}
            </div>
          </div></details>
        )}
      </CardContent>
    </Card>
  )
}
