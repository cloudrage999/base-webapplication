import { useEffect, useMemo, useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Activity, Ban, CheckCircle2, Clock, Gauge, Grid3x3, Layers, ListTree, Pause, Play, Radio, ScrollText, ShieldCheck, Timer, Zap } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { cn } from '@/lib/utils'
import { get, isActive, send, TERMINAL, type Project, type Run } from './api'
import { useDbc } from './state'
import { ClassBar, ClassChip, CLASSES, Empty, EngineMark, EnvBadge, ErrorBox, Kpi, Panel, SideTag, Skeleton, StatusBadge, ago, fmtDur, fmtInt, useAct, when } from './ui'

type RunRow = Pick<Run, 'id' | 'name' | 'status' | 'phase' | 'progress' | 'summary' | 'created_at' | 'started_at' | 'finished_at' | 'mapping_name' | 'mapping_version' | 'created_by_name'> & { parts_total?: number; parts_done?: number }
interface Part { dataset_id: string; part_no: number; status: string; attempts: number; rows: number; worker: string; error: string; started_at: string | null; finished_at: string | null; counts: Record<string, number> | null }
interface Ev { id: number; ts: string; level: string; message: string }

const PHASES = [{ id: 'queued', label: 'Queued' }, { id: 'snapshot', label: 'Snapshots' }, { id: 'extracting', label: 'Extracting' }, { id: 'comparing', label: 'Comparing' }, { id: 'done', label: 'Finished' }]
const PART_CLR: Record<string, string> = { completed: '#16a34a', running: '#6366f1', pending: 'rgb(var(--border))', failed: '#dc2626', skipped: '#94a3b8' }

export function RunPicker({ project, value, onChange, filter, label = 'Run' }: { project: Project; value: number | null; onChange: (id: number) => void; filter?: (r: RunRow) => boolean; label?: string }) {
  const q = useQuery({ queryKey: ['dbc', 'runs', project.id], refetchInterval: 5000, queryFn: () => get<{ runs: RunRow[] }>(`/projects/${project.id}/runs?limit=100`) })
  const runs = (q.data?.runs ?? []).filter(filter ?? (() => true))
  return (
    <select value={value ?? ''} onChange={(e) => onChange(Number(e.target.value))} aria-label={label} className="min-w-[260px] max-w-full rounded-lg border border-border bg-surface px-2 py-1 text-sm font-bold">
      {!runs.length && <option value="">No run yet</option>}
      {value && !runs.some((r) => r.id === value) && <option value={value}>Run #{value}</option>}
      {runs.map((r) => <option key={r.id} value={r.id}>#{r.id} · {r.name || r.mapping_name} · {r.status.replace(/_/g, ' ')} · {new Date(r.created_at).toLocaleString()}</option>)}
    </select>
  )
}

export function ExecutionMonitor({ project, active }: { project: Project; active: boolean }) {
  const { runId, go } = useDbc()
  const list = useQuery({ queryKey: ['dbc', 'runs', project.id], refetchInterval: active ? 4000 : false, queryFn: () => get<{ runs: RunRow[] }>(`/projects/${project.id}/runs?limit=100`) })
  useEffect(() => { if (!runId && list.data?.runs[0]) go('monitor', { runId: list.data.runs[0].id }) }, [list.data]) // eslint-disable-line react-hooks/exhaustive-deps
  const live = (list.data?.runs ?? []).filter((r) => isActive(r.status) || r.status === 'paused')
  if (list.isLoading) return <Skeleton rows={4} />
  if (list.error) return <ErrorBox error={list.error} />
  if (!list.data?.runs.length) return <div className="rounded-3xl border border-border bg-surface shadow-card"><Empty title="No run yet" action={<Button onClick={() => go('compare')}><Play className="h-4 w-4" /> Start a comparison</Button>}>Runs appear here live: phases, partitions, throughput and events.</Empty></div>
  return (
    <div className="space-y-3">
      <div className="space-y-2 rounded-2xl border border-border bg-surface p-3 shadow-sm">
        <div className="flex flex-wrap items-center gap-2">
          <Radio className={cn('h-4 w-4', live.length ? 'animate-pulse text-emerald-500 motion-reduce:animate-none' : 'text-gray-400')} aria-hidden />
          <b className="text-sm text-gray-900">{live.length ? `${live.length} in progress` : 'Nothing in progress'}</b>
          <span className="ms-auto"><RunPicker project={project} value={runId} onChange={(id) => go('monitor', { runId: id })} /></span>
        </div>
        {live.length > 0 && <ul className="space-y-1.5" aria-label="Running comparisons">{live.map((r) => <TaskRow key={r.id} r={r} on={r.id === runId} onOpen={() => go('monitor', { runId: r.id })} />)}</ul>}
      </div>
      {runId && <RunLive key={runId} rid={runId} active={active} />}
    </div>
  )
}

/** How far a run is, 0..1, from what the run list carries; null while it cannot be told yet (queued, reading the snapshots). */
function runPct(r: RunRow): number | null {
  if (r.status.startsWith('completed') || r.status === 'partially_completed') return 1
  const t = r.parts_total ?? 0
  if (t > 0) return 0.5 + 0.5 * ((r.parts_done ?? 0) / t)
  return r.phase === 'extracting' ? 0.25 : null
}

/** One comparison task: its own progress bar, open it, cancel it with one click (finished partitions are kept). */
function TaskRow({ r, on, onOpen }: { r: RunRow; on: boolean; onOpen: () => void }) {
  const pct = runPct(r)
  const cancel = useAct(() => send<{ status: string }>('POST', `/runs/${r.id}/cancel`), { ok: `Run #${r.id} cancelled`, invalidate: [['dbc', 'runs'], ['dbc', 'run', r.id], ['dbc', 'overview']] })
  const stopping = r.status === 'cancel_requested' || cancel.isPending
  return (
    <li className={cn('flex items-center gap-3 rounded-xl border px-3 py-2', on ? 'border-primary/50 bg-primary/5' : 'border-border')}>
      <button type="button" onClick={onOpen} className="flex min-w-0 flex-1 flex-col gap-1 text-start">
        <span className="flex items-center gap-2 text-xs"><b className="truncate text-gray-900">#{r.id} · {r.name || r.mapping_name}</b><StatusBadge status={r.status} />
          <span className="num ms-auto shrink-0 text-gray-500">{pct == null ? (r.phase || r.status).replace(/_/g, ' ') : `${Math.round(pct * 100)}%`}</span></span>
        <span className="relative block h-2 overflow-hidden rounded-full bg-muted" role="progressbar" aria-label={`Run ${r.id} progress`} aria-valuemin={0} aria-valuemax={100} aria-valuenow={pct == null ? undefined : Math.round(pct * 100)}>
          {pct == null ? <span className="dbc-indet absolute inset-y-0 w-1/3 rounded-full bg-primary/60" />
            : <span className={cn('absolute inset-y-0 start-0 rounded-full transition-[width] duration-700', r.status === 'paused' ? 'bg-amber-500' : 'bg-primary')} style={{ width: `${Math.max(2, pct * 100)}%` }} />}
        </span>
      </button>
      <Button size="sm" variant="ghost" aria-label={`Cancel run ${r.id}`} disabled={stopping} onClick={() => cancel.mutate(undefined)} className="shrink-0 text-red-600 hover:bg-red-50"><Ban className="h-4 w-4" /> {stopping ? 'Stopping…' : 'Cancel'}</Button>
    </li>
  )
}

function RunLive({ rid, active }: { rid: number; active: boolean }) {
  const { go } = useDbc()
  const rq = useQuery({ queryKey: ['dbc', 'run', rid], refetchInterval: (q) => (!active ? false : q.state.data && TERMINAL.includes(q.state.data.status) ? false : 1500), queryFn: () => get<Run>(`/runs/${rid}`) })
  const r = rq.data
  const running = !!r && !TERMINAL.includes(r.status)
  const pq = useQuery({ queryKey: ['dbc', 'parts', rid], enabled: !!r, refetchInterval: active && running ? 2500 : false, queryFn: () => get<{ partitions: Part[] }>(`/runs/${rid}/partitions`) })
  // the final state of the partitions once the run ends (polling stops then)
  useEffect(() => { if (!running && r) void pq.refetch() }, [running]) // eslint-disable-line react-hooks/exhaustive-deps
  // events stream: fetch only what is new since the last id seen
  const [events, setEvents] = useState<Ev[]>([])
  const lastId = useRef(0)
  useEffect(() => {
    let stop = false
    const pull = async () => {
      try { const e = await get<{ events: Ev[] }>(`/runs/${rid}/events?after=${lastId.current}`); if (!stop && e.events.length) { lastId.current = e.events[e.events.length - 1].id; setEvents((x) => [...x, ...e.events].slice(-1000)) } } catch { /* next tick */ }
    }
    void pull()
    if (!active || !running) return () => { stop = true }
    const t = window.setInterval(() => void pull(), 2000)
    return () => { stop = true; window.clearInterval(t) }
  }, [rid, active, running])
  const act = useAct((a: 'pause' | 'resume' | 'cancel') => send<{ status: string }>('POST', `/runs/${rid}/${a}`), { ok: (x) => `Run is now ${x.status.replace(/_/g, ' ')}`, invalidate: [['dbc', 'run', rid], ['dbc', 'runs']] })
  // throughput history for the sparkline (client side, while watching)
  const [hist, setHist] = useState<number[]>([])
  useEffect(() => { if (r?.progress?.throughput != null && running) setHist((h) => [...h, r.progress.throughput!].slice(-90)) }, [r?.progress?.throughput, r?.heartbeat_at]) // eslint-disable-line react-hooks/exhaustive-deps
  if (rq.isLoading) return <Skeleton rows={6} />
  if (rq.error) return <ErrorBox error={rq.error} retry={() => rq.refetch()} />
  if (!r) return null
  const p = r.progress ?? {}, pt = r.partitions
  const elapsed = r.started_at ? ((r.finished_at ? new Date(r.finished_at).getTime() : Date.now()) - new Date(r.started_at).getTime()) / 1000 : 0
  const done = r.status.startsWith('completed') || r.status === 'partially_completed'
  const seen = p.phase ? Math.max(0, PHASES.findIndex((x) => x.id === p.phase)) : r.started_at ? 1 : 0     // the furthest phase the worker reported
  const phaseIdx = done ? 4 : TERMINAL.includes(r.status) ? 4 : r.status === 'queued' ? 0 : seen
  const reached = (i: number) => i === 0 || done || i < phaseIdx && (!TERMINAL.includes(r.status) || i <= seen && !!r.started_at)
  const partPct = pt && pt.total ? pt.completed / pt.total : 0
  const est = r.datasets?.reduce((a, d) => a + (d.meta?.estimated_rows ?? 0), 0) ?? 0
  const extractPct = est ? Math.min(1, ((p.rows_source ?? 0) + (p.rows_target ?? 0)) / (2 * est)) : 0
  const pctAll = done ? 1 : !r.started_at ? 0 : seen < 2 ? 0.02 : seen === 2 ? 0.05 + extractPct * 0.45 : 0.5 + partPct * 0.5
  const eta = running && pctAll > 0.06 && elapsed > 5 ? (elapsed / pctAll) * (1 - pctAll) : null
  const canEdit = r.my_role !== 'viewer'
  const sum = r.summary ?? {}
  return (
    <div className="space-y-3">
      <section className="relative overflow-hidden rounded-3xl border border-border bg-surface p-5 shadow-card">
        <div aria-hidden className={cn('pointer-events-none absolute -end-24 -top-24 h-64 w-64 rounded-full blur-3xl', running ? 'bg-indigo-400/25' : r.status.startsWith('completed') ? 'bg-emerald-400/25' : r.status === 'failed' ? 'bg-red-400/25' : 'bg-slate-400/20')} />
        <div className="relative flex flex-wrap items-start gap-4">
          <ProgressRing pct={pctAll} running={running && r.status !== 'paused'} status={r.status} />
          <div className="min-w-0 flex-1">
            <div className="flex flex-wrap items-center gap-2"><h2 className="truncate text-xl font-black tracking-tight text-gray-900">Run #{r.id}{r.name ? ` · ${r.name}` : ''}</h2><StatusBadge status={r.status} /></div>
            {r.mapping && <div className="mt-1 flex flex-wrap items-center gap-1.5 text-xs text-gray-600"><span className="font-bold">{r.mapping.name} v{r.mapping.version}</span><span className="text-gray-300">|</span>
              <SideTag side="source" /><EngineMark engine={r.mapping.source_engine} />{r.mapping.source_name}<EnvBadge env={r.mapping.source_env} /><span className="text-gray-400">→</span>
              <SideTag side="target" /><EngineMark engine={r.mapping.target_engine} />{r.mapping.target_name}<EnvBadge env={r.mapping.target_env} /></div>}
            <div className="mt-1 text-[11px] text-gray-500">by {r.created_by_name ?? '—'} · queued {when(r.created_at)}{r.started_at && ` · started ${ago(r.started_at)}`}{r.owner && running && ` · worker ${r.owner}`}{r.heartbeat_at && running && ` · heartbeat ${ago(r.heartbeat_at)}`}</div>
            <ol className="mt-4 flex items-center" aria-label="Phases">
              {PHASES.map((ph, i) => (
                <li key={ph.id} className="flex flex-1 items-center last:flex-none">
                  <span className={cn('flex items-center gap-1.5 whitespace-nowrap rounded-full px-2.5 py-1 text-[11px] font-bold transition-colors', i < phaseIdx ? (reached(i) ? 'bg-emerald-100 text-emerald-800' : 'bg-muted text-gray-400 line-through decoration-1') : i === phaseIdx ? (running ? 'bg-indigo-600 text-white shadow-md shadow-indigo-500/30' : r.status === 'failed' ? 'bg-red-600 text-white' : done ? 'bg-emerald-600 text-white' : r.status === 'paused' ? 'bg-amber-500 text-white' : 'bg-slate-500 text-white') : 'bg-muted text-gray-500')}>
                    {i < phaseIdx && reached(i) ? <CheckCircle2 className="h-3 w-3" /> : i === phaseIdx && running ? <span className="h-2 w-2 animate-ping rounded-full bg-white motion-reduce:animate-none" /> : null}{i === 4 && TERMINAL.includes(r.status) ? r.status.replace(/_/g, ' ') : ph.label}</span>
                  {i < PHASES.length - 1 && <span className={cn('mx-1 h-0.5 flex-1 rounded', i < phaseIdx && reached(i + 1 < 4 ? i + 1 : i) ? 'bg-emerald-400' : 'bg-border')} />}
                </li>
              ))}
            </ol>
          </div>
          {canEdit && <div className="flex flex-wrap gap-1.5">
            {['running', 'queued', 'resume_requested'].includes(r.status) && <Button variant="outline" onClick={() => act.mutate('pause')} disabled={act.isPending}><Pause className="h-4 w-4" /> Pause</Button>}
            {['paused', 'pause_requested'].includes(r.status) && <Button onClick={() => act.mutate('resume')} disabled={act.isPending}><Play className="h-4 w-4" /> Resume</Button>}
            {running && r.status !== 'cancel_requested' && <Button variant="danger" onClick={() => act.mutate('cancel')} disabled={act.isPending}><Ban className="h-4 w-4" /> Cancel</Button>}
            {TERMINAL.includes(r.status) && <Button onClick={() => go('results', { runId: r.id })}><ListTree className="h-4 w-4" /> Open results</Button>}
          </div>}
        </div>
        {r.error && <div className="relative mt-3 rounded-xl border border-red-300 bg-red-50 px-3 py-2 text-sm text-red-800"><b>{r.error_code || 'error'}:</b> {r.error}</div>}
      </section>

      <div className="grid grid-cols-2 gap-2 md:grid-cols-3 xl:grid-cols-6">
        <Kpi icon={Timer} label="Elapsed" value={r.started_at ? fmtDur(elapsed) : '–'} sub={eta ? `≈ ${fmtDur(eta)} left` : running ? 'estimating…' : r.finished_at ? `ended ${ago(r.finished_at)}` : ''} accent="#6366f1" />
        <Kpi icon={Zap} label="Throughput" value={p.throughput ? `${fmtInt(p.throughput)}/s` : '–'} sub={<Sparkline data={hist} />} accent="#f59e0b" />
        <Kpi icon={Layers} label="Rows read" value={fmtInt((p.rows_source ?? sum.rows_source ?? 0) + (p.rows_target ?? sum.rows_target ?? 0))} sub={`S ${fmtInt(p.rows_source ?? sum.rows_source)} · T ${fmtInt(p.rows_target ?? sum.rows_target)}`} accent="#14b8a6" />
        <Kpi icon={Grid3x3} label="Partitions" value={pt ? `${fmtInt(pt.completed)}/${fmtInt(pt.total)}` : '–'} sub={pt ? `${pt.running} running · ${pt.failed} failed · ${pt.retries} retries` : ''} accent="#8b5cf6" />
        <Kpi icon={Activity} label="Differences" value={fmtInt(sum.differences ?? 0)} tone={(sum.differences ?? 0) ? 'text-amber-600' : 'text-emerald-600'} sub={`${fmtInt(sum.datasets ?? r.datasets?.length ?? 0)} dataset(s)`} accent="#ef4444" />
        <Kpi icon={ShieldCheck} label="Consistency" value={r.consistency?.status ?? (r.config?.snapshot === 'none' ? 'none' : '—')} sub={r.consistency?.epochs?.[0]?.skew_seconds != null ? `skew ${r.consistency.epochs[0].skew_seconds.toFixed(2)} s` : r.consistency?.strategy ?? ''} accent="#10b981" />
      </div>

      <div className="grid gap-3 xl:grid-cols-[minmax(0,1.4fr)_minmax(0,1fr)]">
        <Panel title="Datasets" icon={Layers} tone="from-teal-500 to-sky-500" bodyClass="p-0" sub={p.dataset && running ? `now: ${p.dataset} (${p.phase})` : undefined}>
          {!r.datasets?.length ? <div className="p-6 text-center text-sm text-gray-500">{running ? 'Waiting for the first dataset to start…' : 'No dataset ran.'}</div> : (
            <ul className="divide-y divide-border">
              {r.datasets.map((d) => (
                <li key={d.dataset_id} className={cn('px-4 py-2.5', p.dataset === d.name && running && 'bg-indigo-500/5')}>
                  <div className="flex flex-wrap items-center gap-2"><b className="min-w-0 truncate text-sm">{d.name}</b><StatusBadge status={d.status} />{d.truncated && <span className="rounded bg-amber-100 px-1.5 text-[10px] font-bold text-amber-900">stored differences capped</span>}
                    <span className="ms-auto text-[11px] text-gray-500">{d.duration_ms ? fmtDur(d.duration_ms / 1000) : ''} · {fmtInt(d.counts?.rows_source)} / {fmtInt(d.counts?.rows_target)} rows</span></div>
                  <ClassBar counts={d.counts ?? {}} className="mt-1.5" height={8} />
                  <div className="mt-1.5 flex flex-wrap gap-1">{CLASSES.filter((c) => d.counts?.[c.id]).map((c) => <ClassChip key={c.id} id={c.id} n={d.counts[c.id]} />)}</div>
                  {d.error && <div className="mt-1 text-[12px] text-red-700"><b>{d.error_code}</b> {d.error}</div>}
                </li>
              ))}
            </ul>
          )}
        </Panel>
        <PartitionGrid parts={pq.data?.partitions ?? []} />
      </div>

      <div className="grid gap-3 xl:grid-cols-[minmax(0,1.4fr)_minmax(0,1fr)]">
        <EventLog events={events} live={running && active} />
        <Panel title="Consistency & reproducibility" icon={ShieldCheck} tone="from-emerald-500 to-teal-500">
          <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-[12px]">
            <dt className="text-gray-500">Strategy</dt><dd className="font-bold">{r.consistency?.strategy ?? r.config?.snapshot}</dd>
            <dt className="text-gray-500">Normalization</dt><dd className="font-mono">{r.canon_version} · {r.hash_alg}</dd>
            <dt className="text-gray-500">Mode</dt><dd>{r.config?.mode}{r.config?.mode === 'filtered' ? ` (${Object.keys(r.config.filters ?? {}).length} filter(s))` : ''}</dd>
            <dt className="text-gray-500">Attempts</dt><dd>{r.attempts}</dd>
          </dl>
          {r.consistency?.epochs?.map((e, i) => (
            <div key={i} className="mt-2 rounded-xl border border-border p-2 text-[11px]">
              <div className="mb-1 font-bold text-gray-700">Snapshot epoch {i + 1} · opened {when(e.opened_at)}</div>
              {(['source', 'target'] as const).map((s) => <div key={s} className="flex items-start gap-1.5"><SideTag side={s}>{s[0].toUpperCase()}</SideTag><span className="font-mono text-gray-600">{Object.entries(e[s] ?? {}).map(([k, v]) => `${k}=${String(v)}`).join(' · ')}</span></div>)}
              {e.skew_seconds != null && <div className="mt-1 text-gray-500">Read-start skew between the two sides: <b>{e.skew_seconds.toFixed(3)} s</b></div>}
            </div>
          ))}
          {!!r.consistency?.warnings?.length && <ul className="mt-2 list-inside list-disc text-[12px] text-amber-800">{r.consistency.warnings.map((w) => <li key={w}>{w}</li>)}</ul>}
          {!!r.warnings?.length && <ul className="mt-2 list-inside list-disc text-[12px] text-amber-800">{r.warnings.map((w) => <li key={w}>{w}</li>)}</ul>}
        </Panel>
      </div>
    </div>
  )
}

function ProgressRing({ pct, running, status }: { pct: number; running: boolean; status: string }) {
  const R = 40, C = 2 * Math.PI * R
  const color = status === 'failed' ? '#dc2626' : status.startsWith('completed') ? '#16a34a' : status === 'cancelled' ? '#94a3b8' : status === 'paused' ? '#f59e0b' : 'url(#dbc-ring)'
  return (
    <div className="relative h-24 w-24 shrink-0" role="progressbar" aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(pct * 100)} aria-label="Run progress">
      <svg viewBox="0 0 100 100" className={cn('h-full w-full -rotate-90', running && 'drop-shadow-[0_0_8px_rgba(99,102,241,.45)]')}>
        <defs><linearGradient id="dbc-ring" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stopColor="#6366f1" /><stop offset="1" stopColor="#d946ef" /></linearGradient></defs>
        <circle cx="50" cy="50" r={R} fill="none" stroke="rgb(var(--border))" strokeWidth="9" />
        <circle cx="50" cy="50" r={R} fill="none" stroke={color} strokeWidth="9" strokeLinecap="round" strokeDasharray={C} strokeDashoffset={C * (1 - pct)} className="transition-[stroke-dashoffset] duration-700 ease-out" />
      </svg>
      <div className="absolute inset-0 flex flex-col items-center justify-center"><span className="num text-xl font-black text-gray-900">{Math.round(pct * 100)}%</span>{running && <Gauge className="h-3.5 w-3.5 animate-pulse text-indigo-500 motion-reduce:animate-none" />}</div>
    </div>
  )
}

function Sparkline({ data }: { data: number[] }) {
  if (data.length < 2) return <span className="text-gray-400">—</span>
  const max = Math.max(...data, 1), w = 90, h = 18
  const pts = data.map((v, i) => `${(i / (data.length - 1)) * w},${h - (v / max) * h}`).join(' ')
  return <svg width={w} height={h} className="inline-block align-middle" aria-hidden><polyline points={pts} fill="none" stroke="#f59e0b" strokeWidth="1.5" /></svg>
}

function PartitionGrid({ parts }: { parts: Part[] }) {
  const [hover, setHover] = useState<Part | null>(null)
  const byDs = useMemo(() => {
    const m = new Map<string, Part[]>()
    for (const p of parts) { if (p.part_no < 0) continue; const a = m.get(p.dataset_id) ?? []; a.push(p); m.set(p.dataset_id, a) }
    return [...m.entries()]
  }, [parts])
  const extract = parts.filter((p) => p.part_no < 0)
  return (
    <Panel title="Partitions" icon={Grid3x3} tone="from-violet-500 to-fuchsia-500">
      {!parts.length ? <div className="py-6 text-center text-sm text-gray-500">No partition yet.</div> : (
        <div className="space-y-3">
          {extract.length > 0 && <div className="flex flex-wrap gap-1.5">{extract.map((p) => <span key={`${p.dataset_id}${p.part_no}`} className="flex items-center gap-1 rounded-lg border border-border px-1.5 py-0.5 text-[10px]">
            <span className="h-2 w-2 rounded-full" style={{ background: PART_CLR[p.status] ?? '#94a3b8' }} />{p.dataset_id} · {p.part_no === -2 ? 'source extract' : 'target extract'} · {fmtInt(p.rows)}</span>)}</div>}
          {byDs.map(([ds, ps]) => (
            <div key={ds}>
              <div className="mb-1 flex items-center gap-2 text-[11px] font-bold text-gray-600">{ds}<span className="font-normal text-gray-400">{ps.filter((p) => p.status === 'completed').length}/{ps.length}</span></div>
              <div className="flex flex-wrap gap-[3px]" onMouseLeave={() => setHover(null)}>
                {ps.map((p) => <span key={p.part_no} onMouseEnter={() => setHover(p)} aria-label={`partition ${p.part_no} ${p.status}`}
                  className={cn('h-3.5 w-3.5 rounded-[3px] transition-transform hover:scale-150', p.status === 'running' && 'animate-pulse motion-reduce:animate-none', p.attempts > 1 && 'ring-1 ring-amber-500')}
                  style={{ background: p.status === 'completed' && p.counts && Object.entries(p.counts).some(([k, v]) => v && !['identical', 'identical_normalized'].includes(k)) ? '#f59e0b' : PART_CLR[p.status] ?? '#94a3b8' }} />)}
              </div>
            </div>
          ))}
          <div className="min-h-[38px] rounded-lg bg-muted/50 px-2 py-1 text-[11px] text-gray-600">{hover ? <>Partition <b>{hover.part_no}</b> of {hover.dataset_id} · {hover.status} · {fmtInt(hover.rows)} rows · attempt {hover.attempts}{hover.worker ? ` · ${hover.worker}` : ''}{hover.error ? <span className="text-red-600"> · {hover.error}</span> : ''}</>
            : <span className="flex flex-wrap gap-3">{[['completed', 'clean'], ['#f59e0b', 'has differences'], ['running', 'running'], ['pending', 'pending'], ['failed', 'failed']].map(([k, l]) => <span key={l} className="flex items-center gap-1"><span className="h-2.5 w-2.5 rounded-sm" style={{ background: PART_CLR[k] ?? k }} />{l}</span>)}</span>}</div>
        </div>
      )}
    </Panel>
  )
}

function EventLog({ events, live }: { events: Ev[]; live: boolean }) {
  const box = useRef<HTMLDivElement>(null)
  const [stick, setStick] = useState(true)
  useEffect(() => { if (stick && box.current) box.current.scrollTop = box.current.scrollHeight }, [events, stick])
  return (
    <Panel title="Events" icon={ScrollText} tone="from-slate-600 to-slate-800" bodyClass="p-0" actions={live && <span className="flex items-center gap-1 text-[11px] font-bold text-emerald-600"><span className="h-2 w-2 animate-pulse rounded-full bg-emerald-500" /> live</span>}>
      <div ref={box} onScroll={(e) => { const t = e.currentTarget; setStick(t.scrollHeight - t.scrollTop - t.clientHeight < 30) }} className="scheme-light h-72 overflow-y-auto bg-slate-950 p-3 font-mono text-[12px] leading-relaxed text-slate-200" role="log" aria-live="polite">
        {!events.length && <div className="text-slate-500">No event yet.</div>}
        {events.map((e) => (
          <div key={e.id} className="flex gap-2">
            <span className="shrink-0 text-slate-500"><Clock className="me-1 inline h-3 w-3" />{new Date(e.ts).toLocaleTimeString()}</span>
            <span className={cn('shrink-0 font-bold uppercase', e.level === 'error' ? 'text-red-400' : e.level === 'warning' ? 'text-amber-300' : 'text-sky-300')}>{e.level.slice(0, 4)}</span>
            <span className="min-w-0 break-words">{e.message}</span>
          </div>
        ))}
      </div>
    </Panel>
  )
}
