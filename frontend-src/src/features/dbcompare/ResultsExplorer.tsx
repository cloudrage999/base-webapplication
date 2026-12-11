import { useEffect, useMemo, useState } from 'react'
import { useInfiniteQuery, useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowLeft, ArrowRight, CheckCircle2, ChevronRight, Columns3, Download, Filter, KeyRound, ListTree, MessageSquare, PieChart, Search, Sigma, X } from 'lucide-react'
import { toast } from 'sonner'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { cn } from '@/lib/utils'
import { download, get, send, TERMINAL, type Diff, type DsCol, type Project, type Run, type RunDataset } from './api'
import { RunPicker } from './ExecutionMonitor'
import { useDbc } from './state'
import { CLASS, CLASSES, ClassBar, ClassChip, CopyBtn, DIFF_TYPES, Empty, ErrorBox, Kpi, Panel, Seg, SideTag, Skeleton, StatusBadge, Val, fmtInt, pct, valText, when } from './ui'

const DISPOSITIONS: { id: string; label: string; color: string }[] = [
  { id: '', label: 'No disposition', color: '#94a3b8' }, { id: 'expected', label: 'Expected', color: '#16a34a' }, { id: 'data_fix_needed', label: 'Data fix needed', color: '#dc2626' },
  { id: 'mapping_issue', label: 'Mapping issue', color: '#8b5cf6' }, { id: 'false_positive', label: 'False positive', color: '#0ea5e9' }, { id: 'investigating', label: 'Investigating', color: '#f59e0b' },
  { id: 'accepted_risk', label: 'Accepted risk', color: '#64748b' },
]

export function ResultsExplorer({ project }: { project: Project }) {
  const { runId, go } = useDbc()
  const rq = useQuery({ queryKey: ['dbc', 'run', runId], enabled: !!runId, queryFn: () => get<Run>(`/runs/${runId}`), refetchInterval: (q) => (q.state.data && !TERMINAL.includes(q.state.data.status) ? 3000 : false) })
  const list = useQuery({ queryKey: ['dbc', 'runs', project.id], queryFn: () => get<{ runs: { id: number; status: string }[] }>(`/projects/${project.id}/runs?limit=100`) })
  useEffect(() => { if (!runId && list.data?.runs.length) { const f = list.data.runs.find((r) => ['completed', 'completed_with_warnings', 'partially_completed'].includes(r.status)) ?? list.data.runs.find((r) => TERMINAL.includes(r.status as any)) ?? list.data.runs[0]; go('results', { runId: f.id }) } }, [list.data]) // eslint-disable-line react-hooks/exhaustive-deps
  const [dsId, setDsId] = useState<string | null>(null)
  useEffect(() => setDsId(null), [runId])
  if (list.isLoading) return <Skeleton rows={4} />
  if (!list.data?.runs.length) return <div className="rounded-3xl border border-border bg-surface shadow-card"><Empty title="No results yet" action={<Button onClick={() => go('compare')}>Start a comparison</Button>}>Run a comparison to explore what differs, down to individual fields.</Empty></div>
  const r = rq.data
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2 rounded-2xl border border-border bg-surface px-3 py-2 shadow-sm">
        <ListTree className="h-4 w-4 text-indigo-500" aria-hidden />
        <RunPicker project={project} value={runId} onChange={(id) => go('results', { runId: id })} />
        {r && <StatusBadge status={r.status} />}
        {r && <span className="text-[11px] text-gray-500">{r.mapping?.name} v{r.mapping?.version} · {r.canon_version} · finished {when(r.finished_at)}</span>}
        {r && <span className="ms-auto flex gap-1.5">
          <Button size="sm" variant="outline" onClick={() => void download(`/runs/${r.id}/export?fmt=csv${dsId ? `&dataset_id=${dsId}` : ''}`, `run-${r.id}.csv`).catch((e) => toast.error(e.message))}><Download className="h-3.5 w-3.5" /> CSV</Button>
          <Button size="sm" variant="outline" onClick={() => go('reports', { runId: r.id })}>Report</Button>
        </span>}
      </div>
      {rq.isLoading ? <Skeleton rows={6} /> : rq.error ? <ErrorBox error={rq.error} /> : r && <>
        {!TERMINAL.includes(r.status) && <div className="rounded-2xl border border-indigo-300 bg-indigo-50 px-4 py-2 text-sm text-indigo-900">This run is still {r.status.replace(/_/g, ' ')}: results so far are shown and refresh on their own. <button type="button" className="font-bold underline" onClick={() => go('monitor', { runId: r.id })}>Watch it live</button></div>}
        <Summary r={r} dsId={dsId} setDsId={setDsId} />
        <Differences key={`${r.id}-${dsId}`} r={r} dsId={dsId} />
      </>}
    </div>
  )
}

function Summary({ r, dsId, setDsId }: { r: Run; dsId: string | null; setDsId: (d: string | null) => void }) {
  const ds = r.datasets ?? []
  const counts = dsId ? ds.find((d) => d.dataset_id === dsId)?.counts ?? {} : r.summary ?? {}
  const compared = CLASSES.filter((c) => c.id !== 'skipped').reduce((a, c) => a + (counts[c.id] || 0), 0)
  const same = (counts.identical || 0) + (counts.identical_normalized || 0)
  const diffs = DIFF_TYPES.reduce((a, k) => a + (counts[k] || 0), 0)
  return (
    <div className="grid gap-3 xl:grid-cols-[minmax(0,1fr)_minmax(0,1.5fr)]">
      <Panel title={dsId ? `Summary — ${ds.find((d) => d.dataset_id === dsId)?.name}` : 'Run summary'} icon={PieChart} tone="from-indigo-500 to-violet-500"
        actions={dsId && <Button size="sm" variant="ghost" onClick={() => setDsId(null)}><X className="h-3.5 w-3.5" /> All datasets</Button>}>
        <div className="flex flex-wrap items-center gap-5">
          <Donut counts={counts} />
          <div className="min-w-[180px] flex-1 space-y-1">
            {CLASSES.filter((c) => counts[c.id]).map((c) => (
              <div key={c.id} className="flex items-center gap-2 text-[13px]"><span className="h-2.5 w-2.5 rounded-sm" style={{ background: c.color }} /><span className="min-w-0 flex-1 truncate text-gray-700">{c.label}</span>
                <b className="num">{fmtInt(counts[c.id])}</b><span className="num w-14 text-end text-[11px] text-gray-400">{pct(counts[c.id], compared)}</span></div>
            ))}
            {!compared && <div className="text-sm text-gray-500">Nothing classified yet.</div>}
          </div>
        </div>
        <div className="mt-4 grid grid-cols-2 gap-2 sm:grid-cols-4">
          <Kpi label="Source rows" value={fmtInt(counts.rows_source)} accent="#14b8a6" />
          <Kpi label="Target rows" value={fmtInt(counts.rows_target)} accent="#8b5cf6" />
          <Kpi label="Match rate" value={compared ? pct(same, compared) : '–'} tone={diffs ? 'text-amber-600' : 'text-emerald-600'} accent="#16a34a" />
          <Kpi label="Differences" value={fmtInt(diffs)} tone={diffs ? 'text-red-600' : 'text-emerald-600'} accent="#ef4444" />
        </div>
      </Panel>
      <Panel title="Datasets" icon={Sigma} tone="from-teal-500 to-sky-500" bodyClass="p-0">
        <div className="max-h-[360px] overflow-auto">
          <table className="w-full min-w-[640px] text-sm">
            <thead className="sticky top-0 z-10 bg-surface"><tr className="border-b border-border text-[11px] uppercase tracking-wider text-gray-500"><th className="p-2 text-start">Dataset</th><th className="p-2 text-start">Status</th>
              <th className="p-2 text-end">Rows S / T</th><th className="w-[34%] p-2 text-start">Classification</th><th className="p-2 text-end">Differences</th></tr></thead>
            <tbody>{ds.map((d) => {
              const n = DIFF_TYPES.reduce((a, k) => a + (d.counts?.[k] || 0), 0)
              return (
                <tr key={d.dataset_id} onClick={() => setDsId(dsId === d.dataset_id ? null : d.dataset_id)} className={cn('cursor-pointer border-b border-border/60 hover:bg-muted/60', dsId === d.dataset_id && 'bg-primary/10')}>
                  <td className="p-2"><b>{d.name}</b>{d.meta?.filter && !d.meta.filter.startsWith('(no filter') && <div className="truncate font-mono text-[10px] text-gray-500" title={d.meta.filter}><Filter className="me-0.5 inline h-2.5 w-2.5" />{d.meta.filter}</div>}</td>
                  <td className="p-2"><StatusBadge status={d.status} />{d.truncated && <div className="text-[10px] font-bold text-amber-700">capped</div>}</td>
                  <td className="num p-2 text-end text-[12px]">{fmtInt(d.counts?.rows_source)} / {fmtInt(d.counts?.rows_target)}</td>
                  <td className="p-2"><ClassBar counts={d.counts ?? {}} height={9} /></td>
                  <td className={cn('num p-2 text-end font-bold', n ? 'text-red-600' : 'text-emerald-600')}>{n ? fmtInt(n) : '✓ 0'}</td>
                </tr>
              )
            })}</tbody>
          </table>
        </div>
      </Panel>
    </div>
  )
}

function Donut({ counts }: { counts: Record<string, number> }) {
  const parts = CLASSES.filter((c) => counts[c.id] > 0)
  const total = parts.reduce((a, c) => a + counts[c.id], 0)
  const R = 54, W = 18, C = 2 * Math.PI * R
  const same = (counts.identical || 0) + (counts.identical_normalized || 0)
  let off = 0
  return (
    <svg viewBox="0 0 140 140" className="h-36 w-36 shrink-0" role="img" aria-label={`Match rate ${pct(same, total)}`}>
      <circle cx="70" cy="70" r={R} fill="none" stroke="rgb(var(--border))" strokeWidth={W} />
      {parts.map((c) => {
        const len = (counts[c.id] / total) * C
        const el = <circle key={c.id} cx="70" cy="70" r={R} fill="none" stroke={c.color} strokeWidth={W} strokeDasharray={`${Math.max(len - (parts.length > 1 ? 1.5 : 0), 1)} ${C}`} strokeDashoffset={-off} transform="rotate(-90 70 70)" className="transition-all duration-700"><title>{c.label}: {fmtInt(counts[c.id])}</title></circle>
        off += len
        return el
      })}
      <text x="70" y="66" textAnchor="middle" className="fill-gray-900 text-[20px] font-black">{total ? pct(same, total) : '–'}</text>
      <text x="70" y="84" textAnchor="middle" className="fill-gray-500 text-[9px] font-bold uppercase tracking-wider">match rate</text>
    </svg>
  )
}

type Page = { differences: Diff[]; next: number | null; total: number; total_capped: boolean }

function Differences({ r, dsId }: { r: Run; dsId: string | null }) {
  const [types, setTypes] = useState<string[]>([])
  const [column, setColumn] = useState<string | null>(null)
  const [reviewed, setReviewed] = useState<'all' | 'open' | 'done'>('all')
  const [q, setQ] = useState(''), [qd, setQd] = useState('')
  useEffect(() => { const t = window.setTimeout(() => setQd(q.trim()), 300); return () => window.clearTimeout(t) }, [q])
  const [open, setOpen] = useState<number | null>(null)
  const facets = useQuery({ queryKey: ['dbc', 'facets', r.id, dsId], queryFn: () => get<{ by_type: { diff_type: string; n: number; reviewed: number }[]; by_column: { column_id: string; n: number }[] }>(`/runs/${r.id}/differences/facets${dsId ? `?dataset_id=${dsId}` : ''}`) })
  const qs = new URLSearchParams()
  if (dsId) qs.set('dataset_id', dsId)
  if (types.length) qs.set('diff_type', types.join(','))
  if (column) qs.set('column', column)
  if (reviewed !== 'all') qs.set('reviewed', String(reviewed === 'done'))
  if (qd) qs.set('q', qd)
  const pages = useInfiniteQuery({
    queryKey: ['dbc', 'diffs', r.id, qs.toString()], initialPageParam: 0,
    queryFn: ({ pageParam }) => get<Page>(`/runs/${r.id}/differences?${qs.toString()}&limit=100&after=${pageParam}`),
    getNextPageParam: (p) => p.next ?? undefined,
  })
  const rows = useMemo(() => pages.data?.pages.flatMap((p) => p.differences) ?? [], [pages.data])
  const total = pages.data?.pages[0]?.total ?? 0
  const colMeta = useMemo(() => { const m = new Map<string, DsCol & { ds: string }>(); for (const d of r.datasets ?? []) for (const c of d.meta?.columns ?? []) m.set(`${d.dataset_id}/${c.id}`, { ...c, ds: d.name }); return m }, [r.datasets])
  const colName = (ds: string, id: string) => colMeta.get(`${ds}/${id}`)?.source ?? id
  const dsName = (id: string) => r.datasets?.find((d) => d.dataset_id === id)?.name ?? id
  const maxCol = Math.max(1, ...(facets.data?.by_column ?? []).map((c) => c.n))
  const idx = rows.findIndex((x) => x.id === open)
  return (
    <div className="grid gap-3 xl:grid-cols-[280px_minmax(0,1fr)]">
      <aside className="space-y-3">
        <Panel title="Difference types" icon={Filter} tone="from-amber-500 to-orange-500" bodyClass="p-2">
          {facets.isLoading ? <Skeleton rows={3} /> : !facets.data?.by_type.length ? <div className="p-3 text-center text-sm text-emerald-700"><CheckCircle2 className="mx-auto mb-1 h-6 w-6" />No stored difference.</div> : (
            <ul className="space-y-1">{facets.data.by_type.map((t) => {
              const on = types.includes(t.diff_type), c = CLASS[t.diff_type]
              return (
                <li key={t.diff_type}><button type="button" aria-pressed={on} onClick={() => setTypes((x) => (on ? x.filter((y) => y !== t.diff_type) : [...x, t.diff_type]))}
                  className={cn('flex w-full items-center gap-2 rounded-xl border px-2 py-1.5 text-start text-[13px] transition-colors', on ? 'border-2' : 'border-transparent hover:bg-muted')} style={on ? { borderColor: c?.color, background: `${c?.color}14` } : undefined}>
                  <ClassChip id={t.diff_type} /><span className="ms-auto num font-bold">{fmtInt(t.n)}</span>
                  <span className="w-9 text-end text-[10px] text-gray-400" title="reviewed">{t.reviewed ? `${Math.round((t.reviewed / t.n) * 100)}%✓` : ''}</span></button></li>
              )
            })}</ul>
          )}
        </Panel>
        {!!facets.data?.by_column.length && <Panel title="Most different columns" icon={Columns3} tone="from-fuchsia-500 to-purple-600" bodyClass="p-2">
          <ul className="space-y-0.5">{facets.data.by_column.slice(0, 15).map((c) => {
            const on = column === c.column_id
            const dsGuess = dsId ?? (r.datasets ?? []).find((d) => d.meta?.columns?.some((x) => x.id === c.column_id))?.dataset_id ?? ''
            return (
              <li key={c.column_id}><button type="button" aria-pressed={on} onClick={() => setColumn(on ? null : c.column_id)} className={cn('relative w-full overflow-hidden rounded-lg px-2 py-1 text-start text-[12px]', on ? 'ring-2 ring-fuchsia-500' : 'hover:bg-muted')}>
                <span aria-hidden className="absolute inset-y-0 start-0 bg-fuchsia-500/15" style={{ width: `${(c.n / maxCol) * 100}%` }} />
                <span className="relative flex items-center gap-2"><span className="min-w-0 flex-1 truncate font-mono font-bold">{colName(dsGuess, c.column_id)}</span><span className="num font-bold text-fuchsia-700">{fmtInt(c.n)}</span></span>
              </button></li>
            )
          })}</ul>
        </Panel>}
      </aside>
      <Panel title="Differences" icon={ListTree} tone="from-red-500 to-rose-600" bodyClass="p-0"
        sub={pages.isLoading ? 'loading…' : `${fmtInt(total)}${pages.data?.pages[0]?.total_capped ? '+' : ''} matching · showing ${fmtInt(rows.length)}`}
        actions={<>
          <div className="relative"><Search className="pointer-events-none absolute start-2 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-gray-400" /><Input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search keys…" aria-label="Search keys" className="h-8 w-48 ps-7 text-sm" /></div>
          <Seg size="xs" label="Review state" value={reviewed} onChange={setReviewed} options={[{ id: 'all', label: 'All' }, { id: 'open', label: 'Open' }, { id: 'done', label: 'Reviewed' }]} />
          {(types.length > 0 || column || qd || reviewed !== 'all') && <Button size="sm" variant="ghost" onClick={() => { setTypes([]); setColumn(null); setQ(''); setReviewed('all') }}><X className="h-3.5 w-3.5" /> Clear</Button>}
        </>}>
        {pages.error ? <div className="p-3"><ErrorBox error={pages.error} /></div> : pages.isLoading ? <div className="p-3"><Skeleton rows={6} /></div> : !rows.length ? (
          <div className="p-10 text-center text-sm text-gray-500"><CheckCircle2 className="mx-auto mb-2 h-10 w-10 text-emerald-400" />No difference matches these filters.</div>) : (
          <div className="max-h-[620px] overflow-auto">
            <table className="w-full min-w-[760px] text-sm">
              <thead className="sticky top-0 z-10 bg-surface shadow-[0_1px_0_rgb(var(--border))]"><tr className="text-[11px] uppercase tracking-wider text-gray-500">
                <th className="p-2 text-start">Type</th>{!dsId && <th className="p-2 text-start">Dataset</th>}<th className="p-2 text-start">Key</th><th className="p-2 text-start">What differs</th><th className="p-2 text-start">Review</th><th className="w-6" /></tr></thead>
              <tbody>{rows.map((d) => {
                const changed = d.columns.filter((c) => c.status === 'different')
                const extra = d.columns.find((c) => c.extra)?.extra
                return (
                  <tr key={d.id} onClick={() => setOpen(d.id)} className={cn('cursor-pointer border-b border-border/60 hover:bg-muted/60', open === d.id && 'bg-primary/10')}>
                    <td className="p-2"><ClassChip id={d.diff_type} /></td>
                    {!dsId && <td className="p-2 text-[12px] font-bold text-gray-700">{dsName(d.dataset_id)}</td>}
                    <td className="max-w-[260px] truncate p-2 font-mono text-[12px] font-bold" title={d.key_text}><KeyRound className="me-1 inline h-3 w-3 text-amber-500" />{d.key_text || '∅'}</td>
                    <td className="p-2 text-[12px]">
                      {d.diff_type === 'modified' ? <span className="flex flex-wrap gap-1">{changed.slice(0, 4).map((c) => <span key={c.id} className="rounded bg-amber-100 px-1.5 font-mono text-[11px] font-bold text-amber-900">{colName(d.dataset_id, c.id!)}</span>)}{changed.length > 4 && <span className="text-gray-400">+{changed.length - 4}</span>}</span>
                        : extra ? <span className="text-gray-600">{extra.source_count} in source · {extra.target_count} in target</span>
                          : d.diff_type === 'missing_in_target' ? <span className="text-violet-700">row only in source</span> : d.diff_type === 'missing_in_source' ? <span className="text-sky-700">row only in target</span> : null}
                    </td>
                    <td className="p-2">{d.reviewed ? <Dispo id={d.disposition} /> : <span className="text-[11px] text-gray-400">open</span>}</td>
                    <td className="p-2"><ChevronRight className="h-4 w-4 text-gray-300" /></td>
                  </tr>
                )
              })}</tbody>
            </table>
            {pages.hasNextPage && <div className="p-3 text-center"><Button variant="outline" onClick={() => void pages.fetchNextPage()} disabled={pages.isFetchingNextPage}>{pages.isFetchingNextPage ? 'Loading…' : 'Load 100 more'}</Button></div>}
          </div>
        )}
      </Panel>
      {open && <RowDiff id={open} r={r} canEdit={r.my_role !== 'viewer'} onClose={() => setOpen(null)}
        onPrev={idx > 0 ? () => setOpen(rows[idx - 1].id) : undefined} onNext={idx >= 0 && idx < rows.length - 1 ? () => setOpen(rows[idx + 1].id) : undefined} />}
    </div>
  )
}

function Dispo({ id }: { id: string }) {
  const d = DISPOSITIONS.find((x) => x.id === id) ?? DISPOSITIONS[0]
  return <span className="inline-flex items-center gap-1 whitespace-nowrap rounded-full px-2 py-0.5 text-[10px] font-bold" style={{ background: `${d.color}1f`, color: d.color }}><CheckCircle2 className="h-3 w-3" />{id ? d.label : 'Reviewed'}</span>
}

/** Highlights the part of two strings that differs (common prefix and suffix stay plain). */
function Mark({ a, b, side }: { a: string; b: string; side: 'a' | 'b' }) {
  let p = 0
  while (p < a.length && p < b.length && a[p] === b[p]) p++
  let s = 0
  while (s < a.length - p && s < b.length - p && a[a.length - 1 - s] === b[b.length - 1 - s]) s++
  const t = side === 'a' ? a : b
  const mid = t.slice(p, t.length - s)
  return <span className="font-mono text-[12px]">{t.slice(0, p)}<mark className={cn('rounded-sm px-px', side === 'a' ? 'bg-teal-200 text-teal-950 dark:text-white' : 'bg-violet-200 text-violet-950 dark:text-white')}>{mid || '​'}</mark>{t.slice(t.length - s)}</span>
}

function RowDiff({ id, r, canEdit, onClose, onPrev, onNext }: { id: number; r: Run; canEdit: boolean; onClose: () => void; onPrev?: () => void; onNext?: () => void }) {
  const qc = useQueryClient()
  const dq = useQuery({ queryKey: ['dbc', 'diff', id], queryFn: () => get<Diff>(`/differences/${id}`) })
  const [only, setOnly] = useState(false)
  const [dispo, setDispo] = useState(''), [comment, setComment] = useState('')
  useEffect(() => { if (dq.data) { setDispo(dq.data.disposition); setComment(dq.data.review_comment) } }, [dq.data])
  useEffect(() => {
    const h = (e: KeyboardEvent) => { if ((e.target as HTMLElement)?.closest('textarea,input,select')) return; if (e.key === 'ArrowLeft' && onPrev) onPrev(); if (e.key === 'ArrowRight' && onNext) onNext() }
    window.addEventListener('keydown', h); return () => window.removeEventListener('keydown', h)
  }, [onPrev, onNext])
  const save = async (reviewed: boolean) => {
    try {
      const d = await send<Diff>('POST', `/differences/${id}/review`, { reviewed, disposition: reviewed ? dispo : '', comment })
      qc.setQueryData(['dbc', 'diff', id], d)
      void qc.invalidateQueries({ queryKey: ['dbc', 'diffs', r.id] }); void qc.invalidateQueries({ queryKey: ['dbc', 'facets', r.id] })
      toast.success(reviewed ? 'Marked reviewed' : 'Reopened')
      if (reviewed && onNext) onNext()
    } catch (e) { toast.error((e as Error).message) }
  }
  const d = dq.data
  const cols: (DsCol | { id: string; source: string; target: string; source_type: string; target_type: string; fam: string; mask: boolean; key: boolean })[] = d?.dataset?.meta?.columns ?? []
  const status = new Map((d?.columns ?? []).filter((c) => c.id).map((c) => [c.id!, c]))
  const dup = d && (d.diff_type === 'duplicate_key' || d.diff_type === 'ambiguous')
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="max-h-[92vh] max-w-5xl overflow-y-auto">
        <DialogHeader className="flex-col items-start gap-1">
          <DialogTitle className="flex flex-wrap items-center gap-2">{d && <ClassChip id={d.diff_type} />}<span className="font-mono text-base">{d ? d.key_text || '(no key: NULL)' : '…'}</span>{d?.key_text && <CopyBtn text={d.key_text} label="Copy key" />}</DialogTitle>
          <DialogDescription className="block text-xs font-normal leading-snug text-gray-600">{d?.dataset?.name}{d && d.part_no >= 0 ? ` · partition ${d.part_no}` : ' · found while reading'} · difference #{id}. Values are shown as read, before transformations; NULL, empty strings and masked values are marked.</DialogDescription>
        </DialogHeader>
        {dq.isLoading ? <Skeleton rows={6} /> : dq.error ? <ErrorBox error={dq.error} /> : d && (<>
          <div className="flex flex-wrap items-center gap-2">
            <Button size="sm" variant="outline" disabled={!onPrev} onClick={onPrev} aria-label="Previous difference"><ArrowLeft className="h-3.5 w-3.5" /></Button>
            <Button size="sm" variant="outline" disabled={!onNext} onClick={onNext} aria-label="Next difference"><ArrowRight className="h-3.5 w-3.5" /></Button>
            <span className="text-[11px] text-gray-400">← → to move</span>
            {d.diff_type === 'modified' && <label className="ms-auto flex items-center gap-1.5 text-xs font-bold"><input type="checkbox" checked={only} onChange={(e) => setOnly(e.target.checked)} /> Only differing columns</label>}
          </div>
          {dup ? (
            <div className="grid gap-3 md:grid-cols-2">
              {(['source', 'target'] as const).map((s) => { const side = (s === 'source' ? d.src : d.tgt) as { rows: Record<string, any>[]; count: number } | null
                return (
                  <div key={s} className="rounded-2xl border border-border p-3">
                    <div className="mb-2 flex items-center gap-2"><SideTag side={s} /><b>{fmtInt(side?.count ?? 0)} row(s) with this key</b></div>
                    {(side?.rows ?? []).map((row, i) => <div key={i} className="mb-2 rounded-lg bg-muted/50 p-2 text-[12px]">{cols.map((c) => <div key={c.id} className="flex gap-2"><span className="w-32 shrink-0 truncate font-mono text-gray-500">{c.source}</span><Val v={row[c.id]} compact /></div>)}</div>)}
                  </div>
                ) })}
            </div>
          ) : (
            <div className="overflow-x-auto rounded-2xl border border-border">
              <table className="w-full min-w-[640px] text-sm">
                <thead className="bg-muted/50"><tr className="text-[11px] uppercase tracking-wider text-gray-500"><th className="p-2 text-start">Column</th><th className="p-2 text-start"><SideTag side="source">Source value</SideTag></th><th className="p-2 text-start"><SideTag side="target">Target value</SideTag></th><th className="p-2 text-start">Result</th></tr></thead>
                <tbody>{cols.filter((c) => !only || status.get(c.id)?.status === 'different').map((c) => {
                  const st = status.get(c.id), a = d.src?.[c.id], b = d.tgt?.[c.id]
                  const differ = st?.status === 'different'
                  const textual = differ && a != null && b != null && typeof valText(a) === 'string' && !a?.$masked
                  return (
                    <tr key={c.id} className={cn('border-t border-border align-top', differ && 'bg-amber-50/70')}>
                      <td className="p-2"><div className="flex items-center gap-1 font-mono text-[12px] font-bold">{c.key && <KeyRound className="h-3 w-3 text-amber-500" />}{c.source}{c.target !== c.source && <span className="font-normal text-gray-400">↔ {c.target}</span>}</div>
                        <div className="font-mono text-[10px] text-gray-400">{c.source_type}{c.target_type !== c.source_type && ` / ${c.target_type}`}</div></td>
                      <td className="p-2">{d.src == null ? <span className="italic text-gray-400">no row</span> : textual ? <Mark a={valText(a)} b={valText(b)} side="a" /> : <Val v={a} compact />}</td>
                      <td className="p-2">{d.tgt == null ? <span className="italic text-gray-400">no row</span> : textual ? <Mark a={valText(a)} b={valText(b)} side="b" /> : <Val v={b} compact />}</td>
                      <td className="p-2 text-[11px]">{differ ? <span className="font-bold text-amber-700">differs{st?.kind && st.kind !== 'value' ? ` · ${st.kind.replace(/_/g, ' ')}` : ''}</span> : st?.status === 'normalized' ? <span className="font-bold text-emerald-600">equal after normalization</span> : d.src && d.tgt ? <span className="text-gray-400">equal</span> : ''}</td>
                    </tr>
                  )
                })}</tbody>
              </table>
            </div>
          )}
          <div className="rounded-2xl border border-border p-3">
            <div className="mb-2 flex items-center gap-2 text-sm font-bold"><MessageSquare className="h-4 w-4 text-indigo-500" /> Review{d.reviewed && <><Dispo id={d.disposition} /><span className="text-[11px] font-normal text-gray-500">by {d.reviewed_by_name ?? '—'} · {when(d.reviewed_at)}</span></>}</div>
            <div className="flex flex-wrap gap-1.5">{DISPOSITIONS.slice(1).map((x) => <button key={x.id} type="button" disabled={!canEdit} onClick={() => setDispo(x.id)} aria-pressed={dispo === x.id}
              className={cn('rounded-full border-2 px-2.5 py-0.5 text-xs font-bold disabled:opacity-60', dispo === x.id ? 'text-white' : 'border-border text-gray-700 hover:bg-muted')} style={dispo === x.id ? { background: x.color, borderColor: x.color } : undefined}>{x.label}</button>)}</div>
            <textarea value={comment} disabled={!canEdit} onChange={(e) => setComment(e.target.value)} maxLength={4000} rows={2} placeholder="Comment (optional)" aria-label="Review comment" className="mt-2 w-full rounded-xl border border-border bg-surface p-2 text-sm" />
            {canEdit && <div className="mt-2 flex justify-end gap-2">{d.reviewed && <Button variant="outline" size="sm" onClick={() => void save(false)}>Reopen</Button>}<Button size="sm" onClick={() => void save(true)}><CheckCircle2 className="h-3.5 w-3.5" /> {d.reviewed ? 'Update review' : 'Mark reviewed'}{onNext ? ' & next' : ''}</Button></div>}
          </div>
        </>)}
      </DialogContent>
    </Dialog>
  )
}

export type { RunDataset }
