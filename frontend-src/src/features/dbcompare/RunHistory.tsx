import { useEffect, useMemo, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { ArrowRight, BarChart3, CheckCircle2, GitCompareArrows, History, Minus, Plus, Repeat, ShieldAlert, Sparkles, TrendingDown, TrendingUp } from 'lucide-react'
import { cn } from '@/lib/utils'
import { get, TERMINAL, type Project } from './api'
import { RunPicker } from './ExecutionMonitor'
import { useDbc } from './state'
import { ClassChip, CLASS, Empty, ErrorBox, Kpi, Panel, Seg, Skeleton, StatusBadge, fmtDur, fmtInt, when } from './ui'

interface Trend { id: number; name: string; status: string; at: string; differences: number; modified: number; missing_in_source: number; missing_in_target: number; duration_s: number | null; throughput: number | null; rows: number; new?: number; resolved?: number; warnings: number; consistency_warnings: number }
interface Trends { runs: Trend[]; success_rate: number | null; by_dataset: { name: string; run_id: number; differences: number }[]; by_column: { run_id: number; column_id: string; n: number }[] }
interface Cmp {
  a: { id: number; name: string; status: string; created_at: string; summary: Record<string, number> }; b: Cmp['a']
  compatibility: { comparable: boolean; reasons: string[]; notes: string[]; common_datasets: string[] }
  counts?: { new: number; resolved: number; persistent: number; changed: number }
  samples?: Record<'new' | 'resolved' | 'changed' | 'persistent', { id: number; dataset_id: string; diff_type: string; key_text: string; columns: { id?: string; status?: string }[] }[]>
  datasets?: { dataset_id: string; name: string; a: number; b: number; delta: number }[]
}

export function RunHistory({ project }: { project: Project }) {
  const [view, setView] = useState<'trends' | 'compare'>('trends')
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2 rounded-2xl border border-border bg-surface px-3 py-2 shadow-sm">
        <History className="h-4 w-4 text-indigo-500" aria-hidden />
        <Seg label="History view" value={view} onChange={setView} options={[{ id: 'trends', label: 'Trends' }, { id: 'compare', label: 'Compare two runs' }]} />
      </div>
      {view === 'trends' ? <TrendsView project={project} onCompare={() => setView('compare')} /> : <CompareView project={project} />}
    </div>
  )
}

function TrendsView({ project, onCompare }: { project: Project; onCompare: () => void }) {
  const { go } = useDbc()
  const q = useQuery({ queryKey: ['dbc', 'trends', project.id], queryFn: () => get<Trends>(`/projects/${project.id}/trends`) })
  const [metric, setMetric] = useState<'differences' | 'duration' | 'throughput'>('differences')
  const [log, setLog] = useState(false)
  if (q.isLoading) return <Skeleton rows={6} />
  if (q.error) return <ErrorBox error={q.error} />
  const t0 = q.data!
  const t = { ...t0, runs: t0.runs.filter((r) => r.status !== 'cancelled') }     // a cancelled run compared nothing: it is not a data point
  if (!t.runs.length) return <div className="rounded-3xl border border-border bg-surface shadow-card"><Empty title="No finished run yet" /></div>
  const last = t.runs[t.runs.length - 1], prev = t.runs[t.runs.length - 2]
  const delta = prev ? last.differences - prev.differences : 0
  const durs = t.runs.map((r) => r.duration_s).filter((x): x is number => x != null)
  const topCols = Object.entries(t.by_column.reduce<Record<string, number>>((a, c) => ({ ...a, [c.column_id]: (a[c.column_id] ?? 0) + c.n }), {})).sort((a, b) => b[1] - a[1]).slice(0, 10)
  const dsLatest = new Map<string, { last: number; first: number; n: number }>()
  for (const d of [...t.by_dataset].reverse()) { const x = dsLatest.get(d.name); dsLatest.set(d.name, x ? { ...x, last: d.differences ?? 0, n: x.n + 1 } : { first: d.differences ?? 0, last: d.differences ?? 0, n: 1 }) }
  return (
    <div className="space-y-3">
      <div className="grid grid-cols-2 gap-2 md:grid-cols-3 xl:grid-cols-6">
        <Kpi label="Runs" value={fmtInt(t.runs.length)} sub={`finished, last 60${t0.runs.length > t.runs.length ? ` · ${t0.runs.length - t.runs.length} cancelled not shown` : ''}`} accent="#6366f1" />
        <Kpi label="Success rate" value={t.success_rate != null ? `${Math.round(t.success_rate * 100)}%` : '–'} tone={t.success_rate != null && t.success_rate < 0.9 ? 'text-amber-600' : 'text-emerald-600'} sub="completed vs failed / partial" accent="#16a34a" />
        <Kpi label="Latest differences" value={fmtInt(last.differences)} tone={last.differences ? 'text-red-600' : 'text-emerald-600'} sub={prev ? <span className={cn('inline-flex items-center gap-0.5 font-bold', delta > 0 ? 'text-red-600' : delta < 0 ? 'text-emerald-600' : 'text-gray-500')}>{delta > 0 ? <TrendingUp className="h-3 w-3" /> : delta < 0 ? <TrendingDown className="h-3 w-3" /> : <Minus className="h-3 w-3" />}{delta > 0 ? '+' : ''}{fmtInt(delta)} vs previous</span> : 'first run'} accent="#ef4444" />
        <Kpi label="New / resolved" value={last.new != null ? <span><span className="text-red-600">+{fmtInt(last.new)}</span> <span className="text-gray-300">/</span> <span className="text-emerald-600">−{fmtInt(last.resolved)}</span></span> : '–'} sub="latest vs previous comparable" accent="#f59e0b" />
        <Kpi label="Median duration" value={durs.length ? fmtDur(durs.sort((a, b) => a - b)[Math.floor(durs.length / 2)]) : '–'} accent="#0ea5e9" />
        <Kpi label="Latest throughput" value={last.throughput ? `${fmtInt(last.throughput)}/s` : '–'} accent="#14b8a6" />
      </div>
      <Panel title="Over time" icon={BarChart3} tone="from-indigo-500 to-violet-500"
        actions={<><Seg size="xs" label="Metric" value={metric} onChange={setMetric} options={[{ id: 'differences', label: 'Differences' }, { id: 'duration', label: 'Duration' }, { id: 'throughput', label: 'Throughput' }]} />
          <label className="flex items-center gap-1 text-[11px] font-bold text-gray-600"><input type="checkbox" checked={log} onChange={(e) => setLog(e.target.checked)} /> Log scale</label>
          <button type="button" onClick={onCompare} className="text-xs font-bold text-primary hover:underline">Compare two runs →</button></>}>
        <TrendChart runs={t.runs} metric={metric} log={log} onPick={(id) => go('results', { runId: id })} />
      </Panel>
      <div className="grid gap-3 lg:grid-cols-2">
        <Panel title="Datasets: first vs latest" icon={TrendingDown} tone="from-teal-500 to-sky-500" bodyClass="p-0">
          <ul className="divide-y divide-border">{[...dsLatest.entries()].slice(0, 12).map(([name, v]) => {
            const d = v.last - v.first
            return <li key={name} className="flex items-center gap-3 px-4 py-2 text-sm"><b className="min-w-0 flex-1 truncate">{name}</b><span className="num text-gray-500">{fmtInt(v.first)}</span><ArrowRight className="h-3 w-3 text-gray-300" /><span className="num font-bold">{fmtInt(v.last)}</span>
              <span className={cn('num w-20 text-end text-xs font-bold', d > 0 ? 'text-red-600' : d < 0 ? 'text-emerald-600' : 'text-gray-400')}>{d > 0 ? '+' : ''}{fmtInt(d)}</span></li>
          })}</ul>
        </Panel>
        <Panel title="Columns that differ most (last 10 runs)" icon={Sparkles} tone="from-fuchsia-500 to-purple-600">
          {!topCols.length ? <div className="text-center text-sm text-gray-500">No modified rows recently.</div> : (
            <ul className="space-y-1">{topCols.map(([c, n]) => <li key={c} className="relative overflow-hidden rounded-lg px-2 py-1 text-[12px]">
              <span aria-hidden className="absolute inset-y-0 start-0 rounded-lg bg-gradient-to-r from-fuchsia-500/25 to-purple-500/10" style={{ width: `${(n / topCols[0][1]) * 100}%` }} />
              <span className="relative flex items-center justify-between font-mono font-bold"><span>{c}</span><span className="num">{fmtInt(n)}</span></span></li>)}</ul>
          )}
        </Panel>
      </div>
    </div>
  )
}

function TrendChart({ runs, metric, onPick, log = false }: { runs: Trend[]; metric: 'differences' | 'duration' | 'throughput'; onPick: (id: number) => void; log?: boolean }) {
  const [hover, setHover] = useState<number | null>(null)
  const W = 900, H = 240, PL = 52, PB = 28, PT = 10
  const n = runs.length, bw = Math.max(4, Math.min(34, ((W - PL - 10) / n) * 0.7)), step = (W - PL - 10) / n
  const stacks = ['modified', 'missing_in_target', 'missing_in_source'] as const
  const val = (r: Trend) => (metric === 'differences' ? r.differences : metric === 'duration' ? r.duration_s ?? 0 : r.throughput ?? 0)
  const max = Math.max(1, ...runs.map(val)) * 1.08
  const f = (v: number) => (log ? Math.log10(1 + Math.max(0, v)) : v)              // a log scale keeps one huge run from flattening the rest
  const y = (v: number) => PT + (H - PT - PB) * (1 - f(v) / f(max))
  const ticks = log ? [0, ...[1, 10, 100, 1e3, 1e4, 1e5, 1e6, 1e7, 1e8].filter((t) => t <= max)] : [0, 0.25, 0.5, 0.75, 1].map((k) => k * max)
  const fmtT = (v: number) => (metric === 'duration' ? fmtDur(v) : v >= 1e6 ? `${(v / 1e6).toFixed(1)}M` : v >= 1e3 ? `${(v / 1e3).toFixed(1)}k` : fmtInt(v))
  const h = hover != null ? runs[hover] : null
  return (
    <div className="relative">
      <svg viewBox={`0 0 ${W} ${H}`} className="h-[260px] w-full" role="img" aria-label={`${metric} per run`} onMouseLeave={() => setHover(null)}>
        <defs><linearGradient id="dbc-area" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stopColor="#6366f1" stopOpacity=".35" /><stop offset="1" stopColor="#6366f1" stopOpacity="0" /></linearGradient></defs>
        {ticks.map((t, i) => <g key={i}><line x1={PL} x2={W - 6} y1={y(t)} y2={y(t)} stroke="rgb(var(--border))" strokeDasharray={i ? '3 4' : undefined} /><text x={PL - 6} y={y(t) + 3} textAnchor="end" className="fill-gray-400 text-[10px]">{fmtT(t)}</text></g>)}
        {metric === 'differences' ? runs.map((r, i) => {
          const x = PL + i * step + (step - bw) / 2
          let acc = 0
          const other = Math.max(0, r.differences - stacks.reduce((a, k) => a + (r[k] || 0), 0))
          return (
            <g key={r.id} onMouseEnter={() => setHover(i)} onClick={() => onPick(r.id)} className="cursor-pointer">
              <rect x={PL + i * step} y={PT} width={step} height={H - PT - PB} fill={hover === i ? 'rgb(var(--muted))' : 'transparent'} />
              {[...stacks.map((k) => [k, r[k] || 0] as const), ['duplicate_key', other] as const].map(([k, v]) => { const y0 = y(acc + v), hh = y(acc) - y0; acc += v
                return v ? <rect key={k} x={x} y={y0} width={bw} height={Math.max(hh, 1)} rx={2} fill={CLASS[k]?.color ?? '#94a3b8'} /> : null })}
              {!r.differences && <circle cx={x + bw / 2} cy={y(0) - 5} r={3.5} fill="#16a34a" />}
              {r.status !== 'completed' && r.status !== 'completed_with_warnings' && <text x={x + bw / 2} y={PT + 10} textAnchor="middle" className="fill-red-500 text-[11px] font-black">!</text>}
            </g>
          )
        }) : (() => {
          const pts = runs.map((r, i) => [PL + i * step + step / 2, y(val(r))] as const)
          const line = pts.map((p, i) => `${i ? 'L' : 'M'}${p[0]},${p[1]}`).join(' ')
          return <g>
            <path d={`${line} L${pts[pts.length - 1][0]},${y(0)} L${pts[0][0]},${y(0)} Z`} fill="url(#dbc-area)" />
            <path d={line} fill="none" stroke="#6366f1" strokeWidth={2.5} strokeLinejoin="round" />
            {pts.map((p, i) => <g key={i} onMouseEnter={() => setHover(i)} onClick={() => onPick(runs[i].id)} className="cursor-pointer"><rect x={p[0] - step / 2} y={PT} width={step} height={H - PT - PB} fill="transparent" /><circle cx={p[0]} cy={p[1]} r={hover === i ? 5 : 3} fill="#fff" stroke="#6366f1" strokeWidth={2} /></g>)}
          </g>
        })()}
        {runs.map((r, i) => (n <= 16 || i % Math.ceil(n / 12) === 0) && <text key={r.id} x={PL + i * step + step / 2} y={H - 10} textAnchor="middle" className="fill-gray-400 text-[10px]">#{r.id}</text>)}
      </svg>
      {h && <div className="pointer-events-none absolute end-2 top-2 min-w-[200px] rounded-xl border border-border bg-surface/95 p-2.5 text-[12px] shadow-lg backdrop-blur">
        <div className="mb-1 flex items-center gap-2"><b>Run #{h.id}</b><StatusBadge status={h.status} /></div>
        <div className="text-gray-500">{when(h.at)}{h.name ? ` · ${h.name}` : ''}</div>
        <div className="mt-1 grid grid-cols-2 gap-x-3"><span>Differences</span><b className="num text-end">{fmtInt(h.differences)}</b><span>Modified</span><b className="num text-end">{fmtInt(h.modified)}</b>
          <span>Missing in T</span><b className="num text-end">{fmtInt(h.missing_in_target)}</b><span>Missing in S</span><b className="num text-end">{fmtInt(h.missing_in_source)}</b>
          {h.new != null && <><span>New / resolved</span><b className="num text-end">+{fmtInt(h.new)} / −{fmtInt(h.resolved)}</b></>}<span>Duration</span><b className="num text-end">{fmtDur(h.duration_s)}</b></div>
        <div className="mt-1 text-[10px] text-gray-400">click to open its results</div>
      </div>}
      {metric === 'differences' && <div className="mt-1 flex flex-wrap gap-3 text-[11px] text-gray-500">{(['modified', 'missing_in_target', 'missing_in_source', 'duplicate_key'] as const).map((k) => <span key={k} className="flex items-center gap-1"><span className="h-2.5 w-2.5 rounded-sm" style={{ background: CLASS[k].color }} />{k === 'duplicate_key' ? 'keys & other' : CLASS[k].label}</span>)}<span className="flex items-center gap-1"><span className="h-2.5 w-2.5 rounded-full bg-emerald-600" />clean run</span></div>}
    </div>
  )
}

function CompareView({ project }: { project: Project }) {
  const list = useQuery({ queryKey: ['dbc', 'runs', project.id], queryFn: () => get<{ runs: { id: number; status: string; mapping_id: number }[] }>(`/projects/${project.id}/runs?limit=100`) })
  const done = (list.data?.runs ?? []).filter((r) => TERMINAL.includes(r.status as any) && r.status !== 'cancelled' && r.status !== 'failed')
  const [a, setA] = useState<number | null>(null), [b, setB] = useState<number | null>(null)
  useEffect(() => { if (done.length >= 2 && !a && !b) { setB(done[0].id); setA(done.find((r) => r.mapping_id === done[0].mapping_id && r.id !== done[0].id)?.id ?? done[1].id) } }, [list.data]) // eslint-disable-line react-hooks/exhaustive-deps
  const q = useQuery({ queryKey: ['dbc', 'run-compare', a, b], enabled: !!a && !!b && a !== b, queryFn: () => get<Cmp>(`/run-compare?a=${a}&b=${b}`) })
  const [tab, setTab] = useState<'new' | 'resolved' | 'changed' | 'persistent'>('new')
  const fin = useMemo(() => (r: { status: string }) => TERMINAL.includes(r.status as any) && r.status !== 'cancelled', [])
  if (list.isLoading) return <Skeleton rows={4} />
  if (done.length < 2) return <div className="rounded-3xl border border-border bg-surface shadow-card"><Empty title="Two finished runs needed" /></div>
  const c = q.data
  const KIND = { new: { label: 'New', icon: Plus, color: '#dc2626', help: 'in the later run only' }, resolved: { label: 'Resolved', icon: CheckCircle2, color: '#16a34a', help: 'gone in the later run' },
    changed: { label: 'Changed', icon: GitCompareArrows, color: '#f59e0b', help: 'same key, different difference' }, persistent: { label: 'Persistent', icon: Repeat, color: '#6366f1', help: 'present in both runs' } } as const
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-3 rounded-2xl border border-border bg-surface p-3 shadow-card">
        <span className="text-xs font-black uppercase tracking-widest text-gray-500">Baseline</span><RunPicker project={project} value={a} onChange={setA} filter={fin} label="Baseline run" />
        <ArrowRight className="h-5 w-5 text-indigo-400" />
        <span className="text-xs font-black uppercase tracking-widest text-gray-500">Later</span><RunPicker project={project} value={b} onChange={setB} filter={fin} label="Later run" />
      </div>
      {a === b ? <div className="rounded-2xl border border-amber-300 bg-amber-50 p-3 text-sm">Pick two different runs.</div>
        : q.isLoading ? <Skeleton rows={5} /> : q.error ? <ErrorBox error={q.error} /> : c && (!c.compatibility.comparable ? (
          <div className="rounded-2xl border-2 border-amber-400 bg-amber-50 p-4">
            <div className="mb-2 flex items-center gap-2 font-extrabold text-amber-900"><ShieldAlert className="h-5 w-5" /> These runs cannot be compared directly</div>
            <ul className="list-inside list-disc space-y-1 text-sm text-amber-900">{c.compatibility.reasons.map((r) => <li key={r}>{r}</li>)}</ul>
            <p className="mt-2 text-xs text-amber-800">Comparing them would report differences that come from the configuration, not the data.</p>
          </div>
        ) : (<>
          {!!c.compatibility.notes.length && <div className="rounded-xl bg-muted/60 px-3 py-2 text-xs text-gray-600">{c.compatibility.notes.join(' ')}</div>}
          <div className="grid grid-cols-2 gap-2 lg:grid-cols-4">
            {(Object.keys(KIND) as (keyof typeof KIND)[]).map((k) => { const K = KIND[k]
              return <button key={k} type="button" onClick={() => setTab(k)} aria-pressed={tab === k} className={cn('relative overflow-hidden rounded-2xl border-2 bg-surface p-3 text-start shadow-sm transition-all', tab === k ? 'scale-[1.02] shadow-md' : 'border-border hover:bg-muted')} style={tab === k ? { borderColor: K.color } : undefined}>
                <span aria-hidden className="absolute -end-4 -top-4 h-16 w-16 rounded-full opacity-15" style={{ background: K.color }} />
                <div className="flex items-center gap-1.5 text-[11px] font-black uppercase tracking-wider" style={{ color: K.color }}><K.icon className="h-3.5 w-3.5" />{K.label}</div>
                <div className="num text-3xl font-black text-gray-900">{fmtInt(c.counts?.[k] ?? 0)}</div><div className="text-[11px] text-gray-500">{K.help}</div></button> })}
          </div>
          <div className="grid gap-3 lg:grid-cols-[minmax(0,1.4fr)_minmax(0,1fr)]">
            <Panel title={`${KIND[tab].label} differences`} icon={KIND[tab].icon} tone="from-slate-600 to-slate-800" bodyClass="p-0" sub="first 50">
              {!c.samples?.[tab].length ? <div className="p-6 text-center text-sm text-gray-500">None.</div> : (
                <ul className="max-h-[420px] divide-y divide-border overflow-auto">{c.samples[tab].map((d) => (
                  <li key={d.id} className="flex items-center gap-2 px-4 py-1.5 text-[12px]"><ClassChip id={d.diff_type} /><span className="text-gray-500">{d.dataset_id}</span><span className="min-w-0 flex-1 truncate font-mono font-bold">{d.key_text}</span>
                    <span className="truncate font-mono text-[10px] text-amber-700">{d.columns.filter((x) => x.status === 'different').map((x) => x.id).join(', ')}</span></li>))}</ul>
              )}
            </Panel>
            <Panel title="Per dataset" icon={BarChart3} tone="from-teal-500 to-sky-500">
              <ul className="space-y-2">{(c.datasets ?? []).map((d) => { const mx = Math.max(d.a, d.b, 1)
                return <li key={d.dataset_id} className="text-[12px]"><div className="mb-0.5 flex items-center justify-between"><b>{d.name}</b><span className={cn('num font-bold', d.delta > 0 ? 'text-red-600' : d.delta < 0 ? 'text-emerald-600' : 'text-gray-400')}>{d.delta > 0 ? '+' : ''}{fmtInt(d.delta)}</span></div>
                  <div className="space-y-0.5"><div className="flex items-center gap-2"><span className="w-10 text-[10px] text-gray-400">#{c.a.id}</span><span className="h-2 rounded-full bg-slate-400" style={{ width: `${(d.a / mx) * 100}%`, minWidth: 2 }} /><span className="num text-[10px]">{fmtInt(d.a)}</span></div>
                    <div className="flex items-center gap-2"><span className="w-10 text-[10px] text-gray-400">#{c.b.id}</span><span className="h-2 rounded-full bg-indigo-500" style={{ width: `${(d.b / mx) * 100}%`, minWidth: 2 }} /><span className="num text-[10px]">{fmtInt(d.b)}</span></div></div></li> })}</ul>
            </Panel>
          </div>
        </>))}
    </div>
  )
}
