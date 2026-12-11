import { useMemo, useState } from 'react'
import { useTabPollFn } from '@/lib/tabActive'
import { useQueries, useQuery } from '@tanstack/react-query'
import { apiFetch } from '@/lib/api'
import { Card, CardContent, SectionPill } from '@/components/ui/card'
import { API, Any, Empty, SELECT, VerdictBadge, runName } from './shared'
import { TimelineChart, type ChartMarker } from './TimelineChart'
import { Hint } from '@/components/ui/hint'
import { toast } from 'sonner'
import { FileDown, FileText, Share2 } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { useReportViewer } from '@/components/team/ReportViewer'
import { authedBlob, shareToTeam } from '@/lib/teamShare'
import { downloadAuthed } from './shared'

// colour-blind friendly, distinguishable on light and dark
export const RUN_COLORS = ['#2563eb', '#f97316', '#16a34a', '#a855f7', '#e11d48', '#0891b2', '#ca8a04', '#64748b']
const num = (v?: number | null, d = 0) => (v === null || v === undefined ? '—' : v.toLocaleString(undefined, { maximumFractionDigits: d }))
const ms = (v?: number | null) => (v === null || v === undefined ? '—' : v >= 1000 ? `${(v / 1000).toFixed(2)} s` : `${v.toFixed(v < 10 ? 2 : 1)} ms`)

const METRICS: { key: string; label: string; unit: string; series: (s: Any) => (number | null)[] | undefined }[] = [
  { key: 'sent', label: 'Orders sent per second', unit: 'msg/s', series: (s) => s.sent },
  { key: 'recv', label: 'Responses received per second', unit: 'msg/s', series: (s) => s.recv },
  { key: 'p50', label: 'Response delay p50', unit: 'ms', series: (s) => s.p50 },
  { key: 'p99', label: 'Response delay p99', unit: 'ms', series: (s) => s.p99 },
  { key: 'max', label: 'Response delay max', unit: 'ms', series: (s) => s.max },
  { key: 'acc', label: 'Accepted per second', unit: 'msg/s', series: (s) => s.acc },
  { key: 'rej', label: 'Rejected per second', unit: 'msg/s', series: (s) => s.rej },
  { key: 'exe', label: 'Executed per second', unit: 'msg/s', series: (s) => s.exe },
  { key: 'cum_sent', label: 'Orders sent (running total)', unit: 'orders', series: (s) => cumul(s.sent) },
  { key: 'cum_recv', label: 'Responses (running total)', unit: 'responses', series: (s) => cumul(s.recv) },
  { key: 'lag', label: 'Server event-loop lag p99', unit: 'ms', series: (s) => s.lag_ms },
]
function cumul(a: (number | null)[] = []) { let t = 0; return a.map((v) => (t += v || 0)) }

/** Seconds of dead time before the first send: removed when runs are aligned "at the first send". */
function firstSend(tl: Any): number {
  const s = tl?.series?.sent ?? []
  const i = s.findIndex((v: number | null) => (v || 0) > 0)
  return i < 0 ? 0 : i
}

type RowDef = { label: string; get: (r: Any) => number | null | undefined; fmt: (v?: number | null) => string; lower: boolean }
const ROWS: RowDef[] = [
  { label: 'Orders sent', get: (r) => r.stats?.sent, fmt: (v) => num(v), lower: false },
  { label: 'Responses', get: (r) => r.stats?.received, fmt: (v) => num(v), lower: false },
  { label: 'Unanswered', get: (r) => r.stats?.unanswered, fmt: (v) => num(v), lower: true },
  { label: 'Rejected', get: (r) => r.stats?.groups?.rejected, fmt: (v) => num(v), lower: true },
  { label: 'Duration (active)', get: (r) => r.stats?.active_s, fmt: (v) => (v == null ? '—' : `${v} s`), lower: true },
  { label: 'Receive rate avg', get: (r) => r.stats?.recv_per_s_avg, fmt: (v) => `${num(v, 1)}/s`, lower: false },
  { label: 'Receive rate peak', get: (r) => r.stats?.recv_per_s_peak, fmt: (v) => `${num(v)}/s`, lower: false },
  { label: 'Latency p50', get: (r) => r.stats?.latency_ms?.p50, fmt: ms, lower: true },
  { label: 'Latency p99', get: (r) => r.stats?.latency_ms?.p99, fmt: ms, lower: true },
  { label: 'Latency max', get: (r) => r.stats?.latency_ms?.max, fmt: ms, lower: true },
]

const STATE_CLS: Record<string, string> = { pass: 'bg-green-100 text-green-800', fail: 'bg-red-100 text-red-800', none: 'bg-slate-100 text-slate-500', review: 'bg-amber-100 text-amber-800' }

export function ComparePane({ sid, ids, baseId }: { sid: number; ids: string[]; baseId?: string | null }) {
  const [metric, setMetric] = useState('recv')
  const [layout, setLayout] = useState<'overlay' | 'stacked'>('overlay')
  const [align, setAlign] = useState<'start' | 'send'>('send')
  const [pos, setPos] = useState<number | undefined>(undefined)
  const cmp = useQuery({ queryKey: ['scn-cmp', sid, ids.join(',')], enabled: ids.length > 0, queryFn: () => apiFetch<Any>(`${API}/${sid}/compare?runs=${ids.join(',')}`) })
  const tls = useQueries({ queries: ids.map((id) => ({ queryKey: ['scn-tl', id], queryFn: () => apiFetch<Any>(`${API}/runs/${id}/timeline`) })) })
  const runs: Any[] = cmp.data?.runs ?? []
  const colorOf = (id: string) => (id === baseId ? '#64748b' : RUN_COLORS[ids.indexOf(id) % RUN_COLORS.length])
  const M = METRICS.find((m) => m.key === metric) ?? METRICS[0]

  const prepared = useMemo(() => ids.map((id, k) => {
    const tl = tls[k]?.data?.timeline
    const off = align === 'send' && tl ? firstSend(tl) : 0
    const raw = tl ? M.series(tl.series) ?? [] : []
    const data = raw.slice(off)
    const marks: ChartMarker[] = (tl?.markers ?? []).filter((m: Any) => m.kind !== 'send_end').map((m: Any) => ({ t: m.t_ms / 1000 - off, label: m.label, kind: m.kind })).filter((m: ChartMarker) => m.t >= 0)
    return { id, tl, data, marks, label: (id === baseId ? 'base: ' : '') + (runs.find((r) => r.id === id)?.name || id.slice(0, 8)) }
  }), [ids.join(','), tls.map((t) => t.dataUpdatedAt).join(','), align, metric, runs.length]) // eslint-disable-line react-hooks/exhaustive-deps
  const total = Math.max(2, ...prepared.map((p) => p.data.length))

  return (
    <div className="space-y-4">
      {ids.length === 0 ? null : (
        <>
          <Card><CardContent className="space-y-3">
            <div className="flex flex-wrap items-center gap-2 text-xs">
              <label>Show <select className={SELECT} value={metric} onChange={(e) => setMetric(e.target.value)}>{METRICS.map((m) => <option key={m.key} value={m.key}>{m.label}</option>)}</select></label>
              <label>Layout <select className={SELECT} value={layout} onChange={(e) => setLayout(e.target.value as 'overlay' | 'stacked')}><option value="overlay">on top of each other</option><option value="stacked">one chart per run</option></select></label>
              <label>Line up runs <select className={SELECT} value={align} onChange={(e) => setAlign(e.target.value as 'start' | 'send')}><option value="send">at the first order sent</option><option value="start">at the start of the run</option></select></label>
              <div className="ms-auto flex flex-wrap gap-2">{ids.map((id) => <span key={id} className="flex items-center gap-1"><span className="h-2.5 w-2.5 rounded-sm" style={{ background: colorOf(id) }} />{prepared.find((p) => p.id === id)?.label}</span>)}</div>
            </div>
            {layout === 'overlay' ? (
              <TimelineChart id="cmp:overlay" total={total} cursor={pos} yTitle={M.unit} height={260} markers={prepared[0]?.marks}
                series={prepared.map((p) => ({ label: p.label, color: colorOf(p.id), data: p.data }))} />
            ) : (
              <div className="space-y-3">{prepared.map((p, pi) => (
                <div key={p.id}><div className="mb-1 text-[11px] font-bold" style={{ color: colorOf(p.id) }}>{p.label}</div>
                  <TimelineChart id={`cmp:run${pi}`} total={total} cursor={pos} yTitle={M.unit} height={150} markers={p.marks} series={[{ label: p.label, color: colorOf(p.id), data: p.data }]} /></div>
              ))}</div>
            )}
            <div className="flex items-center gap-2 text-xs text-gray-600">
              <span className="w-24">Compare moment</span>
              <input type="range" className="flex-1" min={0} max={total - 1} step={0.5} value={pos ?? 0} onChange={(e) => setPos(Number(e.target.value))} />
              <button className="rounded bg-muted px-2 py-0.5" onClick={() => setPos(undefined)}>hide</button>
            </div>
            {pos !== undefined && (
              <div className="flex flex-wrap gap-2 text-xs">
                {prepared.map((p) => <span key={p.id} className="rounded border px-2 py-0.5" style={{ borderColor: colorOf(p.id) }}>{p.label}: <b className="num">{num(p.data[Math.floor(pos)] as number | undefined, 1)}</b> {M.unit}</span>)}
              </div>
            )}
          </CardContent></Card>

          <Card><CardContent>
            <SectionPill color="teal">Results side by side</SectionPill>
            <div className="overflow-x-auto"><table className="w-full text-xs">
              <thead><tr className="text-start text-gray-500"><th className="py-1">&nbsp;</th>{runs.map((r) => <th key={r.id} className="px-2 text-end"><span className="inline-block h-2.5 w-2.5 rounded-sm align-middle" style={{ background: colorOf(r.id) }} /> {runName(r)}</th>)}</tr></thead>
              <tbody>
                <tr className="border-t border-border"><td className="py-1">Result</td>{runs.map((r) => <td key={r.id} className="px-2 text-end"><VerdictBadge state={r.effective?.state} />{r.effective?.source === 'manual' && <span className="ms-1 text-[10px] text-gray-500" title={r.effective.note}>by hand</span>}</td>)}</tr>
                <tr className="border-t border-border"><td className="py-1">Build / target</td>{runs.map((r) => <td key={r.id} className="px-2 text-end text-gray-600">{r.build_label || '—'} · {r.target}</td>)}</tr>
                {ROWS.map((row) => {
                  const vals = runs.map((r) => row.get(r))
                  const nums = vals.filter((v) => v !== null && v !== undefined) as number[]
                  const best = nums.length > 1 ? (row.lower ? Math.min(...nums) : Math.max(...nums)) : null
                  const worst = nums.length > 1 ? (row.lower ? Math.max(...nums) : Math.min(...nums)) : null
                  return (
                    <tr key={row.label} className="border-t border-border"><td className="py-1">{row.label}</td>
                      {vals.map((v, i) => <td key={i} className={`num px-2 text-end ${v !== null && v !== undefined && best !== worst ? (v === best ? 'font-semibold text-green-700' : v === worst ? 'text-red-600' : '') : ''}`}>{row.fmt(v)}</td>)}</tr>
                  )
                })}
              </tbody>
            </table></div>
          </CardContent></Card>

          <BurstCompare runs={runs} colorOf={colorOf} />
        </>
      )}
    </div>
  )
}

function BurstCompare({ runs, colorOf }: { runs: Any[]; colorOf: (id: string) => string }) {
  const n = Math.max(0, ...runs.map((r) => (r.bursts ?? []).length))
  if (n === 0) return null
  const cell = (r: Any, i: number) => {
    const b = (r.bursts ?? [])[i]
    const st = (r.cohorts ?? [])[i]
    const man = r.manual?.[String(i)]
    const state = man?.state ?? st?.state
    return b ? (
      <td key={r.id} className="px-2 py-1 align-top text-end">
        <div className="mb-0.5 flex justify-end gap-1">{state && state !== 'none' && <span className={`rounded px-1 text-[10px] font-bold ${STATE_CLS[state] ?? ''}`}>{state}{man ? ' (by hand)' : ''}</span>}</div>
        <div className="num">{num(b.received)}/{num(b.sent)}</div>
        <div className="num text-gray-500">p99 {ms(b.p99_ms)}</div>
        <div className="num text-gray-500">{num(b.recv_per_s_avg, 0)}/s · {b.duration_s}s</div>
      </td>
    ) : <td key={r.id} className="px-2 text-end text-gray-300">—</td>
  }
  const first = runs.find((r) => (r.bursts ?? []).length)
  return (
    <Card><CardContent>
      <SectionPill color="pink">Bursts (each file / send) per run</SectionPill>
      <div className="overflow-x-auto"><table className="w-full text-xs">
        <thead><tr className="text-start text-gray-500"><th className="py-1">Burst</th>{runs.map((r) => <th key={r.id} className="px-2 text-end"><span className="inline-block h-2.5 w-2.5 rounded-sm align-middle" style={{ background: colorOf(r.id) }} /> {runName(r)}</th>)}</tr></thead>
        <tbody>{Array.from({ length: n }, (_, i) => (
          <tr key={i} className="border-t border-border"><td className="py-1 align-top font-semibold">{first?.bursts?.[i]?.name ?? `burst ${i + 1}`}<div className="text-[10px] font-normal text-gray-500">{num(first?.bursts?.[i]?.orders)} orders</div></td>{runs.map((r) => cell(r, i))}</tr>
        ))}</tbody>
      </table></div>
      <Hint className="mt-1">received / sent responses within the burst window, worst-second p99, average receive rate while active, active seconds.</Hint>
    </CardContent></Card>
  )
}
