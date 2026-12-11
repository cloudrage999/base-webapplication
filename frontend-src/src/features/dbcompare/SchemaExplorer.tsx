import { useEffect, useMemo, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { ChevronRight, Columns3, Eye, GitBranch, Hash, KeyRound, Layers, Link2, ScanSearch, Search, Table2 } from 'lucide-react'
import { Input } from '@/components/ui/input'
import { cn } from '@/lib/utils'
import { get, type Connection, type Project, type Snapshot, type Table } from './api'
import { Empty, EngineMark, EnvBadge, ErrorBox, Panel, Seg, SideTag, Skeleton, ago, fmtBytes, fmtInt } from './ui'

type Pick = { schema: string; table: string } | null
const norm = (s: string) => s.toLowerCase().replace(/[^a-z0-9]/g, '')

export function SchemaExplorer({ project }: { project: Project }) {
  const conns = useQuery({ queryKey: ['dbc', 'connections', project.id], queryFn: () => get<{ connections: Connection[] }>(`/projects/${project.id}/connections`) })
  const discovered = (conns.data?.connections ?? []).filter((c) => c.metadata_version)
  const [srcId, setSrcId] = useState<number | null>(project.default_source_id)
  const [tgtId, setTgtId] = useState<number | null>(project.default_target_id)
  useEffect(() => {
    if (!discovered.length) return
    if (!srcId || !discovered.some((c) => c.id === srcId)) setSrcId(discovered[0].id)
    if (!tgtId || !discovered.some((c) => c.id === tgtId)) setTgtId((discovered[1] ?? discovered[0]).id)
  }, [conns.data]) // eslint-disable-line react-hooks/exhaustive-deps
  const [view, setView] = useState<'compare' | 'drift'>('compare')
  const [sp, setSp] = useState<Pick>(null)
  const [tp, setTp] = useState<Pick>(null)
  const src = useSnap(srcId), tgt = useSnap(tgtId)
  // picking a source table proposes the target table with the same (normalized) name
  const pickSource = (p: Pick) => {
    setSp(p)
    if (p && tgt.data) {
      for (const s of tgt.data.meta.schemas) {
        const t = s.tables.find((x) => norm(x.name) === norm(p.table))
        if (t) { setTp({ schema: s.name, table: t.name }); return }
      }
    }
  }
  if (conns.isLoading) return <Skeleton rows={4} />
  if (conns.error) return <ErrorBox error={conns.error} />
  if (!discovered.length) return <div className="rounded-3xl border border-border bg-surface shadow-card"><Empty title="No schema discovered yet">Press Discover on each connection first.</Empty></div>
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2">
        <Seg label="Explorer view" value={view} onChange={setView} options={[{ id: 'compare', label: <span className="flex items-center gap-1"><Columns3 className="h-3.5 w-3.5" /> Source vs target</span> }, { id: 'drift', label: <span className="flex items-center gap-1"><GitBranch className="h-3.5 w-3.5" /> Schema drift</span> }]} />
      </div>
      {view === 'drift' ? <Drift conns={discovered} /> : (<>
        <div className="grid gap-4 lg:grid-cols-2">
          <TreePanel side="source" conns={discovered} connId={srcId} setConn={(id) => { setSrcId(id); setSp(null) }} snap={src} pick={sp} onPick={pickSource} />
          <TreePanel side="target" conns={discovered} connId={tgtId} setConn={(id) => { setTgtId(id); setTp(null) }} snap={tgt} pick={tp} onPick={setTp} />
        </div>
        {sp && tp && src.data && tgt.data ? <TableDiff s={src.data} t={tgt.data} sp={sp} tp={tp} /> :
          <Panel title="Table comparison" icon={Columns3}><Empty title="Pick a table on each side" art={false} /></Panel>}
      </>)}
    </div>
  )
}

function useSnap(connId: number | null) {
  const list = useQuery({ queryKey: ['dbc', 'snapshots', connId], enabled: !!connId, queryFn: () => get<{ snapshots: Snapshot[] }>(`/connections/${connId}/snapshots`) })
  const latest = list.data?.snapshots?.[0]?.id
  return useQuery({ queryKey: ['dbc', 'snapshot', latest], enabled: !!latest, staleTime: Infinity, queryFn: () => get<Snapshot>(`/snapshots/${latest}`) })
}

function TreePanel({ side, conns, connId, setConn, snap, pick, onPick }: {
  side: 'source' | 'target'; conns: Connection[]; connId: number | null; setConn: (id: number) => void; snap: ReturnType<typeof useSnap>; pick: Pick; onPick: (p: Pick) => void
}) {
  const [q, setQ] = useState('')
  const [open, setOpen] = useState<Record<string, boolean>>({})
  const [limit, setLimit] = useState(300)
  const c = conns.find((x) => x.id === connId)
  const schemas = snap.data?.meta.schemas ?? []
  const filtered = useMemo(() => {
    const n = q.trim().toLowerCase()
    return schemas.map((s) => ({ ...s, tables: n ? s.tables.filter((t) => t.name.toLowerCase().includes(n) || t.columns.some((col) => col.name.toLowerCase().includes(n))) : s.tables })).filter((s) => s.tables.length)
  }, [schemas, q])
  let shown = 0
  return (
    <section className={cn('flex min-w-0 flex-col overflow-hidden rounded-2xl border-2 bg-surface shadow-card', side === 'source' ? 'border-teal-300/70' : 'border-violet-300/70')}>
      <header className={cn('flex flex-wrap items-center gap-2 px-3 py-2', side === 'source' ? 'bg-gradient-to-r from-teal-500/10 to-sky-500/5' : 'bg-gradient-to-r from-violet-500/10 to-fuchsia-500/5')}>
        <SideTag side={side} />
        <select value={connId ?? ''} onChange={(e) => setConn(Number(e.target.value))} aria-label={`${side} connection`} className="min-w-0 flex-1 rounded-lg border border-border bg-surface px-2 py-1 text-sm font-bold">
          {conns.map((x) => <option key={x.id} value={x.id}>{x.name} ({x.environment})</option>)}
        </select>
        {c && <><EngineMark engine={c.engine} /><EnvBadge env={c.environment} /></>}
      </header>
      <div className="border-b border-border px-3 py-2">
        <div className="relative"><Search className="pointer-events-none absolute start-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-gray-400" />
          <Input type="search" value={q} onChange={(e) => setQ(e.target.value)} placeholder="Find a table or column" className="h-8 ps-8 text-sm" aria-label={`Search the ${side} schema`} /></div>
        {snap.data && <div className="mt-1 text-[10px] text-gray-500">snapshot v{snap.data.metadata_version} · {fmtInt(snap.data.table_count)} tables · {ago(snap.data.created_at)} · row counts and sizes are <b>estimates</b> from statistics</div>}
      </div>
      <div className="max-h-[420px] min-h-[200px] overflow-y-auto p-1.5" role="tree" aria-label={`${side} schema`}>
        {snap.isLoading ? <Skeleton rows={5} /> : snap.error ? <ErrorBox error={snap.error} /> : filtered.map((s) => {
          const isOpen = open[s.name] ?? (filtered.length === 1 || !!q)
          return (
            <div key={s.name} role="treeitem" aria-expanded={isOpen}>
              <button type="button" onClick={() => setOpen((o) => ({ ...o, [s.name]: !isOpen }))} className="flex w-full items-center gap-1.5 rounded-lg px-2 py-1 text-start text-xs font-black uppercase tracking-wider text-gray-600 hover:bg-muted">
                <ChevronRight className={cn('h-3.5 w-3.5 transition-transform', isOpen && 'rotate-90')} /><Layers className="h-3.5 w-3.5" />{s.name}<span className="ms-auto font-mono text-[10px] text-gray-400">{s.tables.length}</span>
              </button>
              {isOpen && <div role="group" className="ms-3 border-s border-border ps-1.5">
                {s.tables.map((t) => {
                  if (shown++ >= limit) return null
                  const active = pick?.schema === s.name && pick.table === t.name
                  return (
                    <button key={t.name} type="button" role="treeitem" aria-selected={active} onClick={() => onPick({ schema: s.name, table: t.name })}
                      className={cn('flex w-full items-center gap-1.5 rounded-lg px-2 py-1 text-start text-[13px] hover:bg-muted', active && (side === 'source' ? 'bg-teal-500/15 font-bold' : 'bg-violet-500/15 font-bold'))}>
                      {t.kind === 'view' || t.kind === 'materialized_view' ? <Eye className="h-3.5 w-3.5 shrink-0 text-sky-500" /> : <Table2 className="h-3.5 w-3.5 shrink-0 text-gray-400" />}
                      <span className="min-w-0 flex-1 truncate font-mono">{t.name}</span>
                      {t.pk.length > 0 && <span title={`primary key: ${t.pk.join(', ')}`}><KeyRound className="h-3 w-3 text-amber-500" /></span>}
                      {t.fks.length > 0 && <span title={`${t.fks.length} foreign key(s)`}><Link2 className="h-3 w-3 text-indigo-400" /></span>}
                      {t.partitioned && <span title="partitioned"><Layers className="h-3 w-3 text-fuchsia-500" /></span>}
                      <span className="num w-16 shrink-0 text-end text-[10px] text-gray-400" title="estimated rows">{t.est_rows != null ? `~${compact(t.est_rows)}` : ''}</span>
                    </button>
                  )
                })}
              </div>}
            </div>
          )
        })}
        {shown > limit && <button type="button" onClick={() => setLimit((l) => l + 500)} className="m-2 text-xs font-bold text-primary hover:underline">Show more ({fmtInt(shown - limit)} hidden)</button>}
        {snap.data && !filtered.length && <div className="p-4 text-center text-sm text-gray-500">Nothing matches “{q}”.</div>}
      </div>
    </section>
  )
}

const compact = (n: number) => (n >= 1e9 ? `${(n / 1e9).toFixed(1)}B` : n >= 1e6 ? `${(n / 1e6).toFixed(1)}M` : n >= 1e3 ? `${(n / 1e3).toFixed(1)}K` : String(n))

const STATUS: Record<string, { label: string; cls: string }> = {
  identical: { label: 'Identical', cls: 'bg-emerald-100 text-emerald-800' },
  different: { label: 'Different', cls: 'bg-amber-100 text-amber-900' },
  renamed: { label: 'Renamed?', cls: 'bg-sky-100 text-sky-900' },
  missing: { label: 'Missing in target', cls: 'bg-violet-100 text-violet-900' },
  additional: { label: 'Only in target', cls: 'bg-fuchsia-100 text-fuchsia-900' },
}
const ISSUE: Record<string, string> = { type_mismatch: 'incompatible types', type_differs: 'type differs', precision_scale: 'precision / scale', length: 'length', nullable: 'nullability',
  key: 'key membership', suspected_rename: 'suspected rename', missing_in_target: 'missing in target', missing_in_source: 'missing in source' }

function TableDiff({ s, t, sp, tp }: { s: Snapshot; t: Snapshot; sp: NonNullable<Pick>; tp: NonNullable<Pick> }) {
  const q = useQuery({ queryKey: ['dbc', 'schema-diff', s.id, sp, t.id, tp],
    queryFn: () => get<any>(`/schema-diff?source_snapshot=${s.id}&source_schema=${encodeURIComponent(sp.schema)}&source_table=${encodeURIComponent(sp.table)}&target_snapshot=${t.id}&target_schema=${encodeURIComponent(tp.schema)}&target_table=${encodeURIComponent(tp.table)}`) })
  const [only, setOnly] = useState(false)
  if (q.isLoading) return <Skeleton rows={4} />
  if (q.error) return <ErrorBox error={q.error} />
  const d = q.data
  const rows = (d.rows as any[]).filter((r) => !only || r.status !== 'identical')
  return (
    <Panel title={<span className="flex flex-wrap items-center gap-2"><span className="font-mono">{sp.schema}.{sp.table}</span><span className="text-gray-400">vs</span><span className="font-mono">{tp.schema}.{tp.table}</span></span>}
      icon={ScanSearch} tone="from-cyan-500 to-blue-500" bodyClass="p-0"
      actions={<label className="flex items-center gap-1.5 text-xs font-bold text-gray-600"><input type="checkbox" checked={only} onChange={(e) => setOnly(e.target.checked)} /> Differences only</label>}>
      <div className="grid gap-3 border-b border-border p-4 md:grid-cols-2">
        {(['source', 'target'] as const).map((side) => {
          const x = d[side] as Table
          return (
            <div key={side} className={cn('rounded-xl border p-3 text-xs', side === 'source' ? 'border-teal-300/70 bg-teal-500/5' : 'border-violet-300/70 bg-violet-500/5')}>
              <div className="mb-1.5 flex items-center gap-2"><SideTag side={side} /><span className="font-bold capitalize text-gray-700">{x.kind.replace('_', ' ')}</span>{x.partitioned && <span className="rounded bg-fuchsia-100 px-1.5 text-[10px] font-bold text-fuchsia-800">partitioned</span>}</div>
              <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-0.5">
                <dt className="text-gray-500">Rows (estimate)</dt><dd className="num font-bold">{fmtInt(x.est_rows)}</dd>
                <dt className="text-gray-500">Size (estimate)</dt><dd className="num">{fmtBytes(x.est_bytes)}</dd>
                <dt className="text-gray-500">Primary key</dt><dd className="font-mono">{x.pk.join(', ') || <span className="text-amber-600">none</span>}</dd>
                <dt className="text-gray-500">Unique keys</dt><dd className="font-mono">{x.uniques.map((u) => u.join('+')).join(' · ') || '–'}</dd>
                <dt className="text-gray-500">Indexes</dt><dd className="font-mono">{x.indexes.length ? x.indexes.map((i) => `${i.unique ? 'U ' : ''}${i.columns.join('+')}`).join(' · ') : '–'}</dd>
                {x.comment && <><dt className="text-gray-500">Comment</dt><dd>{x.comment}</dd></>}
              </dl>
            </div>
          )
        })}
      </div>
      <div className="flex flex-wrap gap-1.5 px-4 pt-3">{Object.entries(d.counts as Record<string, number>).map(([k, n]) => <span key={k} className={cn('rounded-full px-2 py-0.5 text-[11px] font-bold', STATUS[k]?.cls)}>{STATUS[k]?.label ?? k} {n}</span>)}
        {!d.keys.same && <span className="rounded-full bg-red-100 px-2 py-0.5 text-[11px] font-bold text-red-800"><KeyRound className="me-1 inline h-3 w-3" />Keys differ: {d.keys.source_pk.join(', ') || 'none'} vs {d.keys.target_pk.join(', ') || 'none'}</span>}</div>
      <div className="overflow-x-auto p-4">
        <table className="w-full min-w-[760px] text-sm">
          <thead><tr className="border-b border-border text-start text-[11px] uppercase tracking-wider text-gray-500">
            <th className="py-1.5 text-start">Status</th><th className="text-start"><SideTag side="source">Source column</SideTag></th><th className="text-start">Type</th>
            <th className="text-start"><SideTag side="target">Target column</SideTag></th><th className="text-start">Type</th><th className="text-start">Differences</th></tr></thead>
          <tbody>
            {rows.map((r, i) => (
              <tr key={i} className="border-b border-border/60 last:border-0 hover:bg-muted/40">
                <td className="py-1.5 pe-2"><span className={cn('rounded-full px-2 py-0.5 text-[11px] font-bold', STATUS[r.status]?.cls)}>{STATUS[r.status]?.label}{r.confidence ? ` ${Math.round(r.confidence * 100)}%` : ''}</span></td>
                <td className="font-mono text-[12px]">{r.source ? <>{r.source.name}{!r.source.nullable && <span className="ms-1 text-[9px] font-black text-gray-400">NOT NULL</span>}</> : <span className="text-gray-300">—</span>}</td>
                <td className="font-mono text-[11px] text-gray-500">{r.source?.type}</td>
                <td className="font-mono text-[12px]">{r.target ? <>{r.target.name}{!r.target.nullable && <span className="ms-1 text-[9px] font-black text-gray-400">NOT NULL</span>}</> : <span className="text-gray-300">—</span>}</td>
                <td className="font-mono text-[11px] text-gray-500">{r.target?.type}</td>
                <td className="text-[11px] text-gray-600">{r.issues.map((x: string) => ISSUE[x] ?? x).join(', ')}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Panel>
  )
}

function Drift({ conns }: { conns: Connection[] }) {
  const [cid, setCid] = useState(conns[0].id)
  const list = useQuery({ queryKey: ['dbc', 'snapshots', cid], queryFn: () => get<{ snapshots: Snapshot[] }>(`/connections/${cid}/snapshots`) })
  const snaps = list.data?.snapshots ?? []
  const [a, setA] = useState<number | null>(null)
  const [b, setB] = useState<number | null>(null)
  const from = a ?? snaps[1]?.id, to = b ?? snaps[0]?.id
  const d = useQuery({ queryKey: ['dbc', 'drift', from, to], enabled: !!from && !!to && from !== to, queryFn: () => get<any>(`/snapshots/${to}/drift/${from}`) })
  return (
    <Panel title="Schema drift between snapshots" icon={GitBranch} tone="from-amber-500 to-orange-500">
      <div className="mb-3 flex flex-wrap items-end gap-2 text-xs font-bold text-gray-600">
        <label>Connection<select value={cid} onChange={(e) => { setCid(Number(e.target.value)); setA(null); setB(null) }} className="mt-1 block rounded-lg border border-border bg-surface px-2 py-1 text-sm">{conns.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</select></label>
        <label>From<select value={from ?? ''} onChange={(e) => setA(Number(e.target.value))} className="mt-1 block rounded-lg border border-border bg-surface px-2 py-1 text-sm">{snaps.map((s) => <option key={s.id} value={s.id}>v{s.metadata_version} · {ago(s.created_at)}</option>)}</select></label>
        <label>To<select value={to ?? ''} onChange={(e) => setB(Number(e.target.value))} className="mt-1 block rounded-lg border border-border bg-surface px-2 py-1 text-sm">{snaps.map((s) => <option key={s.id} value={s.id}>v{s.metadata_version} · {ago(s.created_at)}</option>)}</select></label>
      </div>
      {snaps.length < 2 ? <Empty title="Only one snapshot" art={false} />
        : d.isLoading ? <Skeleton rows={2} /> : d.error ? <ErrorBox error={d.error} /> : d.data && (
          <div className="grid gap-3 md:grid-cols-3">
            {([['added', 'Tables added', 'text-emerald-700'], ['removed', 'Tables removed', 'text-red-700'], ['changed', 'Tables changed', 'text-amber-700']] as const).map(([k, label, tone]) => (
              <div key={k} className="rounded-xl border border-border p-3">
                <div className={cn('mb-1 text-sm font-extrabold', tone)}>{label} <span className="num">{d.data[k].length}</span></div>
                <ul className="max-h-60 space-y-0.5 overflow-y-auto font-mono text-[12px]">{d.data[k].map((x: any) => <li key={`${x.schema}.${x.table}`} className="flex gap-2"><Hash className="mt-0.5 h-3 w-3 shrink-0 text-gray-400" />{x.schema}.{x.table}
                  {x.counts && <span className="text-gray-500">({Object.entries(x.counts).filter(([s]) => s !== 'identical').map(([s, n]) => `${n} ${s}`).join(', ')})</span>}</li>)}
                  {!d.data[k].length && <li className="text-gray-400">none</li>}</ul>
              </div>
            ))}
          </div>
        )}
    </Panel>
  )
}
