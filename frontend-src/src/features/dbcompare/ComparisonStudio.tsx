import { InfoTip } from '@/components/ui/hint'
import { useEffect, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { AlertTriangle, Ban, Check, ChevronLeft, ChevronRight, ClipboardCheck, Database, Filter, GitCompareArrows, KeyRound, Play, Rocket, Settings2, ShieldAlert } from 'lucide-react'
import { toast } from 'sonner'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { cn } from '@/lib/utils'
import { get, send, type Dataset, type Mapping, type MappingRow, type Preflight, type Project, type RunConfig, type Snapshot } from './api'
import { emptyGroup, FilterBuilder, describe, type FCol } from './FilterBuilder'
import { PolicyEditor } from './MappingStudio'
import { useDbc } from './state'
import { Empty, EngineMark, EnvBadge, ErrorBox, Panel, Seg, SideTag, Skeleton, fmtBytes, fmtInt } from './ui'

const STEPS = [{ id: 0, label: 'Mapping version', icon: GitCompareArrows }, { id: 1, label: 'Scope', icon: Database }, { id: 2, label: 'Mode & filters', icon: Filter },
  { id: 3, label: 'Normalization', icon: Settings2 }, { id: 4, label: 'Preflight', icon: ClipboardCheck }]

export function ComparisonStudio({ project }: { project: Project }) {
  const { versionId, go } = useDbc()
  const maps = useQuery({ queryKey: ['dbc', 'mappings', project.id], queryFn: () => get<{ mappings: MappingRow[] }>(`/projects/${project.id}/mappings`) })
  const approved = (maps.data?.mappings ?? []).filter((m) => m.approved_version)
  const [mid, setMid] = useState<number | null>(null)
  const mq = useQuery({ queryKey: ['dbc', 'mapping', mid], enabled: !!mid, queryFn: () => get<Mapping>(`/mappings/${mid}`) })
  const versions = (mq.data?.versions ?? []).filter((v) => v.status === 'approved')
  const [vid, setVid] = useState<number | null>(versionId)
  const ver = versions.find((v) => v.id === vid)
  const sq = useQuery({ queryKey: ['dbc', 'snapshot', ver?.source_snapshot_id], enabled: !!ver, staleTime: Infinity, queryFn: () => get<Snapshot>(`/snapshots/${ver!.source_snapshot_id}`) })
  const [step, setStep] = useState(0)
  const [name, setName] = useState('')
  const [scope, setScope] = useState<string[] | null>(null)
  const [cfg, setCfg] = useState<RunConfig>({ mode: 'full', filters: {}, policy: {}, snapshot: 'consistent' })
  const [fds, setFds] = useState<string | null>(null)
  const [ack, setAck] = useState(false)
  // arriving from "Run" on a version: preselect its mapping
  useEffect(() => {
    if (!maps.data || mid) return
    if (versionId) void get<{ mapping_id: number }>(`/mapping-versions/${versionId}`).then((x) => { setMid(x.mapping_id); setVid(versionId) }).catch(() => approved[0] && setMid(approved[0].id))
    else if (approved[0]) setMid(approved[0].id)
  }, [maps.data]) // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { if (versions.length && !versions.some((v) => v.id === vid)) setVid(versions[0].id) }, [mq.data])
  useEffect(() => { setScope(null); setFds(null); setCfg((c) => ({ ...c, filters: {} })) }, [vid]) // eslint-disable-line react-hooks/exhaustive-deps
  // the version's frozen document: what the run compares (scope and filters are built against it, never against the draft)
  const verDoc = useQuery({ queryKey: ['dbc', 'version-doc', vid], enabled: !!vid, staleTime: Infinity, queryFn: () => get<{ doc: { datasets: Dataset[] } }>(`/mapping-versions/${vid}`) })
  const datasets = verDoc.data?.doc.datasets ?? []
  const inScope = scope ?? datasets.map((d) => d.id)
  const body = () => ({ mapping_version_id: vid, name, config: { ...cfg, datasets: scope, filters: cfg.mode === 'filtered' ? cfg.filters : {} }, ack_production: ack })
  const pf = useQuery({ queryKey: ['dbc', 'preflight', vid, JSON.stringify(body().config)], enabled: step === 4 && !!vid, retry: false, queryFn: () => send<Preflight>('POST', '/runs/preflight', body()) })
  const [starting, setStarting] = useState(false)
  const start = async () => {
    setStarting(true)
    try {
      const r = await send<{ id: number }>('POST', '/runs', { ...body(), idempotency_key: `${vid}-${Date.now()}-${Math.random().toString(36).slice(2, 8)}` })
      toast.success(`Run #${r.id} queued`)
      go('monitor', { runId: r.id })
    } catch (e) { toast.error((e as Error).message) } finally { setStarting(false) }
  }
  const cols = (dsId: string): FCol[] => {
    const d = datasets.find((x) => x.id === dsId)
    if (!d) return []
    return d.columns.filter((c) => c.status !== 'rejected').map((c) => {
      const t = d.source.tables.find((x) => x.alias === c.source.alias)
      const fam = sq.data?.meta.schemas.find((s) => s.name === t?.schema)?.tables.find((x) => x.name === t?.table)?.columns.find((x) => x.name === c.source.column)?.family ?? 'text'
      return { id: c.id, label: `${c.source.column} ↔ ${c.target.column}`, family: fam }
    })
  }
  const curF = fds ?? inScope[0] ?? null
  if (maps.isLoading) return <Skeleton rows={4} />
  if (maps.error) return <ErrorBox error={maps.error} />
  if (!approved.length) return <div className="rounded-3xl border border-border bg-surface shadow-card"><Empty title="No approved mapping yet"
    action={<Button onClick={() => go('mapping')}>Open the Mapping Studio</Button>} /></div>
  const ready = [!!vid, inScope.length > 0, cfg.mode === 'full' || inScope.some((d) => (cfg.filters[d] as any)?.children?.length), true, true]
  return (
    <div className="grid gap-4 xl:grid-cols-[220px_minmax(0,1fr)]">
      <nav aria-label="Comparison steps" className="rounded-2xl border border-border bg-surface p-2 shadow-card xl:self-start">
        <ol className="flex gap-1 overflow-x-auto xl:flex-col">
          {STEPS.map((s) => (
            <li key={s.id}><button type="button" onClick={() => setStep(s.id)} disabled={s.id > 0 && !ready.slice(0, s.id).every(Boolean)} aria-current={step === s.id ? 'step' : undefined}
              className={cn('flex w-full items-center gap-2 rounded-xl px-2.5 py-2 text-start text-sm font-bold disabled:opacity-40', step === s.id ? 'bg-primary/10 text-gray-900' : 'text-gray-600 hover:bg-muted')}>
              <span className={cn('flex h-7 w-7 shrink-0 items-center justify-center rounded-lg text-xs', step > s.id && ready[s.id] ? 'bg-emerald-500 text-white' : step === s.id ? 'bg-gradient-primary text-white' : 'bg-muted text-gray-500')}>
                {step > s.id && ready[s.id] ? <Check className="h-4 w-4" /> : <s.icon className="h-4 w-4" />}</span>
              <span className="whitespace-nowrap">{s.label}</span></button></li>
          ))}
        </ol>
      </nav>
      <div className="min-w-0 space-y-3">
        {step === 0 && (
          <Panel title="Which mapping version?" icon={GitCompareArrows} tone="from-amber-500 to-orange-500" info="Only approved mapping versions can run.">
            <div className="grid gap-3 md:grid-cols-2">
              <label className="text-xs font-bold text-gray-600">Mapping<select value={mid ?? ''} onChange={(e) => { setMid(Number(e.target.value)); setVid(null); setScope(null) }} className="mt-1 block w-full rounded-lg border border-border bg-surface px-2 py-1.5 text-sm">
                {approved.map((m) => <option key={m.id} value={m.id}>{m.name} — {m.source_name} → {m.target_name}</option>)}</select></label>
              <label className="text-xs font-bold text-gray-600">Approved version<select value={vid ?? ''} onChange={(e) => setVid(Number(e.target.value))} className="mt-1 block w-full rounded-lg border border-border bg-surface px-2 py-1.5 text-sm">
                {versions.map((v) => <option key={v.id} value={v.id}>v{v.version} · approved {v.approved_at ? new Date(v.approved_at).toLocaleDateString() : ''}{v.approved_by_name ? ` by ${v.approved_by_name}` : ''}</option>)}</select></label>
              <label className="text-xs font-bold text-gray-600 md:col-span-2">Run name <span className="font-normal text-gray-400">(optional)</span><Input value={name} onChange={(e) => setName(e.target.value)} maxLength={160} className="mt-1" placeholder="e.g. Month-end reconciliation — November" /></label>
            </div>
            {mq.data && (() => { const m = (maps.data?.mappings ?? []).find((x) => x.id === mid); return m && (
              <div className="mt-3 flex flex-wrap items-center gap-3 rounded-xl bg-muted/50 px-3 py-2 text-sm">
                <SideTag side="source" /><EngineMark engine={m.source_engine} /><b>{m.source_name}</b><EnvBadge env={m.source_env} />
                <ChevronRight className="h-4 w-4 text-gray-400" />
                <SideTag side="target" /><EngineMark engine={m.target_engine} /><b>{m.target_name}</b><EnvBadge env={m.target_env} />
              </div>) })()}
          </Panel>
        )}
        {step === 1 && (
          <Panel title="What to compare" icon={Database} tone="from-teal-500 to-sky-500">
            <div className="mb-2 flex flex-wrap gap-2">
              <Button size="sm" variant="outline" onClick={() => setScope(null)}>All {datasets.length}</Button>
              <Button size="sm" variant="ghost" onClick={() => setScope([])}>None</Button>
            </div>
            {verDoc.isLoading && <Skeleton rows={2} />}
            <ul className="grid gap-1.5 md:grid-cols-2">
              {datasets.map((d) => {
                const on = inScope.includes(d.id)
                return (
                  <li key={d.id}><label className={cn('flex items-center gap-2.5 rounded-xl border px-3 py-2 text-sm', on ? 'border-primary bg-primary/5' : 'border-border')}>
                    <input type="checkbox" checked={on} onChange={(e) => setScope(e.target.checked ? [...inScope, d.id] : inScope.filter((x) => x !== d.id))} />
                    <span className="min-w-0 flex-1"><span className="block truncate font-bold">{d.name}</span>
                      <span className="block truncate font-mono text-[11px] text-gray-500">{d.source.tables.map((t) => t.table).join(' ⋈ ')} → {d.target.tables.map((t) => t.table).join(' ⋈ ')}</span></span>
                    <span className="rounded bg-muted px-1.5 text-[10px] font-black">{d.relation}</span>
                    {d.key.length ? <KeyRound className="h-3.5 w-3.5 text-amber-500" aria-label="has a key" /> : <span className="text-[10px] font-bold text-red-500">fingerprint</span>}
                  </label></li>
                )
              })}
            </ul>
            <p className="mt-2 text-[11px] text-gray-500">These are the datasets frozen in v{ver?.version}: later edits to the draft do not change what this run compares.</p>
          </Panel>
        )}
        {step === 2 && (
          <Panel title="Comparison mode" icon={Filter} tone="from-fuchsia-500 to-purple-600">
            <div className="mb-4 grid gap-2 md:grid-cols-3">
              {([['full', 'Full comparison', 'Every row of every dataset in scope.'], ['filtered', 'Filtered comparison', 'Only rows matching a filter — applied to both sides, so excluded rows never count as missing.'],
                ['incremental', 'Incremental', 'Needs a validated watermark strategy; not available yet. Use a filter on the watermark column.']] as const).map(([id, label, help]) => (
                <button key={id} type="button" disabled={id === 'incremental'} onClick={() => setCfg((c) => ({ ...c, mode: id as any }))} aria-pressed={cfg.mode === id}
                  className={cn('rounded-2xl border-2 p-3 text-start disabled:cursor-not-allowed disabled:opacity-50', cfg.mode === id ? 'border-primary bg-primary/5' : 'border-border hover:bg-muted')}>
                  <div className="font-extrabold text-gray-900">{label}</div><div className="mt-0.5 text-xs text-gray-500">{help}</div></button>
              ))}
            </div>
            {cfg.mode === 'filtered' && curF && (
              <div className="space-y-2">
                <div className="flex flex-wrap items-center gap-2"><span className="text-xs font-bold text-gray-600">Filter for</span>
                  <Seg size="xs" label="Dataset" value={curF} onChange={setFds} options={inScope.map((d) => ({ id: d, label: <span className="flex items-center gap-1">{datasets.find((x) => x.id === d)?.name}{(cfg.filters[d] as any)?.children?.length ? <span className="h-1.5 w-1.5 rounded-full bg-primary" /> : null}</span> }))} /></div>
                <FilterBuilder value={cfg.filters[curF] ?? emptyGroup()} cols={cols(curF)} onChange={(v) => setCfg((c) => ({ ...c, filters: { ...c.filters, [curF]: v } }))} />
                <div className="rounded-xl bg-muted/60 px-3 py-2 font-mono text-[12px] text-gray-700">WHERE {describe(cfg.filters[curF] ?? emptyGroup(), cols(curF))}</div>
              </div>
            )}
          </Panel>
        )}
        {step === 3 && (
          <Panel title="Normalization policy" icon={Settings2} tone="from-emerald-500 to-teal-500" info="Dataset overrides in the mapping take precedence.">
            <PolicyEditor value={cfg.policy} canEdit onChange={(v) => setCfg((c) => ({ ...c, policy: v }))} base={{ null_equals_empty: false, trim: 'none', case_insensitive: false, unicode_nfc: true, float_digits: 12, timestamp_precision: 'us', verify_identical: false }} />
            <div className="mt-4 rounded-xl border border-border p-3">
              <div className="mb-1 flex items-center gap-1 text-sm font-bold">Snapshot consistency<InfoTip text="Each database is read in its own read-only snapshot, at nearly the same moment." /></div>
              <Seg label="Snapshot strategy" value={cfg.snapshot} onChange={(v) => setCfg((c) => ({ ...c, snapshot: v }))} options={[{ id: 'consistent', label: 'Consistent snapshot per side (recommended)' }, { id: 'none', label: 'No snapshot' }]} />
            </div>
          </Panel>
        )}
        {step === 4 && (pf.isLoading ? <Skeleton rows={5} /> : pf.error ? <ErrorBox error={pf.error} title="Preflight failed" retry={() => pf.refetch()} /> : pf.data && <PreflightView p={pf.data} ack={ack} setAck={setAck} onStart={start} starting={starting} onPolicy={(patch) => setCfg((c) => ({ ...c, policy: { ...c.policy, ...patch } }))} />)}
        <div className="flex justify-between">
          <Button variant="outline" disabled={step === 0} onClick={() => setStep((s) => s - 1)}><ChevronLeft className="h-4 w-4" /> Back</Button>
          {step < 4 && <Button disabled={!ready[step]} onClick={() => setStep((s) => s + 1)}>{step === 3 ? 'Run preflight' : 'Next'} <ChevronRight className="h-4 w-4" /></Button>}
        </div>
      </div>
    </div>
  )
}

function PreflightView({ p, ack, setAck, onStart, starting, onPolicy }: { p: Preflight; ack: boolean; setAck: (b: boolean) => void; onStart: () => void; starting: boolean; onPolicy: (patch: Record<string, any>) => void }) {
  const blocked = !p.can_run || (p.requires_ack && !ack)
  // the coarsest timestamp precision the warnings ask for, offered as one click (the preflight re-runs with it)
  const wants = p.warnings.map((w) => /timestamp precision to ‘(ms|s)’/.exec(w)?.[1]).filter(Boolean) as string[]
  const tsFix = wants.includes('s') ? 's' : wants.includes('ms') ? 'ms' : null
  return (
    <div className="space-y-3">
      <div className="grid gap-3 md:grid-cols-2">
        {(['source', 'target'] as const).map((side) => {
          const s = p[side]
          return (
            <div key={side} className={cn('rounded-2xl border-2 p-3', s.environment === 'production' ? 'border-red-400 bg-red-50/50' : side === 'source' ? 'border-teal-300/70' : 'border-violet-300/70')}>
              <div className="mb-1 flex items-center gap-2"><SideTag side={side} /><EngineMark engine={s.engine} /><b className="truncate">{s.name}</b><EnvBadge env={s.environment} /></div>
              <div className="text-xs text-gray-600">{s.identity ? `${s.identity.version} · ${s.identity.database} as ${s.identity.user}` : 'identity unknown — test the connection to record it'}</div>
              <div className="mt-1 text-[11px] text-gray-500">{p.snapshot[side]}</div>
            </div>
          )
        })}
      </div>
      <Panel title={`Preflight — mapping “${p.mapping.name}” v${p.mapping.version}`} icon={ClipboardCheck} tone="from-indigo-500 to-violet-500" bodyClass="p-0"
        sub={`${p.mode} comparison · ~${fmtInt(p.estimated_rows)} rows · ~${fmtBytes(p.estimated_bytes)} · schema snapshots v${p.mapping.source_snapshot}/v${p.mapping.target_snapshot}`}>
        <div className="overflow-x-auto">
          <table className="w-full min-w-[760px] text-sm">
            <thead className="bg-muted/50"><tr className="text-[11px] uppercase tracking-wider text-gray-500"><th className="p-2 text-start">Dataset</th><th className="p-2 text-start">Key</th><th className="p-2 text-start">Key indexed</th>
              <th className="p-2 text-end">Rows (est.)</th><th className="p-2 text-end">Size (est.)</th><th className="p-2 text-end">Partitions</th><th className="p-2 text-start">Filter</th></tr></thead>
            <tbody>{p.datasets.map((d) => (
              <tr key={d.id} className="border-t border-border">
                <td className="p-2"><b>{d.name}</b> <span className="rounded bg-muted px-1 text-[10px] font-black">{d.relation}</span>{d.notes?.map((n) => <div key={n} className="text-[11px] text-gray-500">{n}</div>)}</td>
                <td className="p-2 font-mono text-[11px]">{d.key.join(', ')}</td>
                <td className="p-2 text-[11px]">{(['source', 'target'] as const).map((s) => <span key={s} className={cn('me-1 rounded px-1 font-bold', d.key_indexed[s] ? 'bg-emerald-100 text-emerald-800' : 'bg-amber-100 text-amber-900')}>{s[0].toUpperCase()} {d.key_indexed[s] ? '✓' : '—'}</span>)}</td>
                <td className="num p-2 text-end">{fmtInt(d.estimated_rows)}</td><td className="num p-2 text-end">{fmtBytes(d.estimated_bytes)}</td><td className="num p-2 text-end">{d.partitions}</td>
                <td className="p-2 font-mono text-[11px] text-gray-600">{d.filter ?? '—'}</td>
              </tr>
            ))}</tbody>
          </table>
        </div>
        <div className="grid gap-3 border-t border-border p-4 md:grid-cols-2">
          <div className="text-xs"><div className="mb-1 font-black uppercase tracking-widest text-gray-500">Limits</div>
            <div className="grid grid-cols-2 gap-1">{Object.entries(p.limits).map(([k, v]) => <span key={k}><span className="text-gray-500">{k.replace(/_/g, ' ')}</span> <b className="num">{v ? fmtInt(v) : 'none'}</b></span>)}</div></div>
          <div className="text-xs"><div className="mb-1 font-black uppercase tracking-widest text-gray-500">Normalization</div>
            <div className="flex flex-wrap gap-1">{Object.entries(p.policy).map(([k, v]) => <span key={k} className="rounded bg-muted px-1.5 font-mono text-[10px]">{k}={String(v)}</span>)}</div></div>
        </div>
      </Panel>
      {p.warnings.length > 0 && <div className="rounded-2xl border border-amber-300 bg-amber-50 p-3 text-sm"><div className="mb-1 flex items-center gap-1.5 font-bold text-amber-900"><AlertTriangle className="h-4 w-4" /> Warnings</div>
        <ul className="list-inside list-disc space-y-0.5 text-amber-900">{p.warnings.map((w) => <li key={w}>{w}</li>)}</ul>
        {tsFix && <Button size="sm" variant="outline" className="mt-2" onClick={() => onPolicy({ timestamp_precision: tsFix })}>Compare timestamps to the {tsFix === 'ms' ? 'millisecond' : 'second'}</Button>}</div>}
      {p.blockers.length > 0 && <div className="rounded-2xl border border-red-300 bg-red-50 p-3 text-sm"><div className="mb-1 flex items-center gap-1.5 font-bold text-red-800"><Ban className="h-4 w-4" /> Cannot start</div>
        <ul className="list-inside list-disc space-y-0.5 text-red-800">{p.blockers.map((w) => <li key={w}>{w}</li>)}</ul></div>}
      <div className={cn('flex flex-wrap items-center gap-3 rounded-2xl border-2 p-4', p.production ? 'border-red-400 bg-red-50/60' : 'border-border bg-surface')}>
        {p.requires_ack && <label className="flex flex-1 items-start gap-2 text-sm font-semibold text-red-800"><input type="checkbox" checked={ack} onChange={(e) => setAck(e.target.checked)} className="mt-1" />
          <span><ShieldAlert className="me-1 inline h-4 w-4" />I understand this reads a <b>production</b> database. The comparison only reads, with bounded fetches, but it adds load.</span></label>}
        {!p.requires_ack && <span className="flex-1 text-sm text-gray-600">Ready: {p.datasets.length} dataset(s), about {fmtInt(p.estimated_rows)} rows. Starting queues the run; a worker process picks it up.</span>}
        <Button size="lg" disabled={blocked || starting} onClick={onStart} className="min-w-[200px]">{starting ? <Rocket className="h-4 w-4 animate-pulse" /> : <Play className="h-4 w-4" />} {starting ? 'Starting…' : 'Start comparison'}</Button>
      </div>
    </div>
  )
}

