import { InfoTip } from '@/components/ui/hint'
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import {
  ArrowDown, ArrowUp, BadgeCheck, Check, CheckCheck, CircleAlert, EyeOff, GitMerge, KeyRound, Layers, ListChecks, Plus, Save, ShieldCheck, Sparkles, Trash2, Wand2,
  Workflow, X,
} from 'lucide-react'
import { toast } from 'sonner'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { cn } from '@/lib/utils'
import { confirmDialog } from '@/store/confirm'
import {
  get, newId, send, type ColMap, type Connection, type Dataset, type MapStatus, type Mapping, type MappingRow, type Project, type SideRef, type Snapshot, type Table, type Transform, type Validation,
} from './api'
import { useDbc } from './state'
import { Empty, EngineMark, EnvBadge, ErrorBox, Panel, Seg, SideTag, Skeleton, ago, fmtInt, useAct } from './ui'

const ST: Record<MapStatus, { label: string; color: string; dash?: string }> = {
  accepted: { label: 'Accepted', color: '#16a34a' },
  manual: { label: 'Manual', color: '#2563eb' },
  suggested: { label: 'Suggested', color: '#f59e0b', dash: '6 5' },
  needs_review: { label: 'Needs review', color: '#f97316', dash: '2 4' },
  rejected: { label: 'Rejected', color: '#94a3b8', dash: '1 6' },
}
const FAM_DOT: Record<string, string> = { integer: '#3b82f6', decimal: '#6366f1', float: '#8b5cf6', text: '#10b981', timestamp: '#f59e0b', timestamptz: '#f97316', date: '#eab308',
  boolean: '#ec4899', json: '#14b8a6', binary: '#64748b', uuid: '#0ea5e9', other: '#94a3b8', time: '#a3a3a3', interval: '#a3a3a3' }
const TRANSFORMS: { op: string; label: string; args: ('int' | 'text' | 'unit')[] }[] = [
  { op: 'trim', label: 'trim', args: [] }, { op: 'rtrim', label: 'right trim', args: [] }, { op: 'ltrim', label: 'left trim', args: [] }, { op: 'upper', label: 'UPPER', args: [] },
  { op: 'lower', label: 'lower', args: [] }, { op: 'to_text', label: 'to text', args: [] }, { op: 'to_number', label: 'to number', args: [] }, { op: 'round', label: 'round(n)', args: ['int'] },
  { op: 'truncate_time', label: 'truncate time', args: ['unit'] }, { op: 'substr', label: 'substring', args: ['int', 'int'] }, { op: 'replace', label: 'replace', args: ['text', 'text'] },
  { op: 'strip_chars', label: 'strip chars', args: ['text'] }, { op: 'default', label: 'NULL → value', args: ['text'] },
]

export function MappingStudio({ project }: { project: Project }) {
  const { mappingId, go } = useDbc()
  const list = useQuery({ queryKey: ['dbc', 'mappings', project.id], queryFn: () => get<{ mappings: MappingRow[] }>(`/projects/${project.id}/mappings`) })
  const [creating, setCreating] = useState(false)
  const maps = list.data?.mappings ?? []
  const cur = maps.find((m) => m.id === mappingId)
  useEffect(() => { if (list.data && !cur && maps.length) go('mapping', { mappingId: maps[0].id }) }, [list.data]) // eslint-disable-line react-hooks/exhaustive-deps
  const canEdit = project.my_role !== 'viewer'
  if (list.isLoading) return <Skeleton rows={4} />
  if (list.error) return <ErrorBox error={list.error} />
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2 rounded-2xl border border-border bg-surface px-3 py-2 shadow-sm">
        <Workflow className="h-4 w-4 text-violet-500" aria-hidden />
        <select value={mappingId ?? ''} onChange={(e) => go('mapping', { mappingId: Number(e.target.value) })} aria-label="Mapping" className="min-w-[220px] rounded-lg border border-border bg-surface px-2 py-1 text-sm font-bold">
          {!maps.length && <option value="">No mapping yet</option>}
          {maps.map((m) => <option key={m.id} value={m.id}>{m.name} · {m.source_name} → {m.target_name}</option>)}
        </select>
        {cur && <span className="flex items-center gap-1.5 text-xs"><EngineMark engine={cur.source_engine} /><EnvBadge env={cur.source_env} /><span className="text-gray-400">→</span><EngineMark engine={cur.target_engine} /><EnvBadge env={cur.target_env} />
          <span className="ms-2 text-gray-500">{cur.datasets} dataset(s) · {cur.approved_version ? <b className="text-emerald-700">v{cur.approved_version} approved</b> : 'no approved version'}</span></span>}
        {canEdit && <Button size="sm" variant="outline" className="ms-auto" onClick={() => setCreating(true)}><Plus className="h-3.5 w-3.5" /> New mapping</Button>}
      </div>
      {!cur ? <div className="rounded-3xl border border-border bg-surface shadow-card"><Empty title="No mapping yet" action={canEdit && <Button onClick={() => setCreating(true)}><Plus className="h-4 w-4" /> New mapping</Button>}>
        A mapping says which source data corresponds to which target data: tables or joined datasets, columns, the matching key and transformations. It is versioned; runs use an approved version.</Empty></div>
        : <Editor key={cur.id} id={cur.id} project={project} canEdit={canEdit} />}
      {creating && <NewMapping project={project} onClose={() => setCreating(false)} />}
    </div>
  )
}

function NewMapping({ project, onClose }: { project: Project; onClose: () => void }) {
  const { go } = useDbc()
  const conns = useQuery({ queryKey: ['dbc', 'connections', project.id], queryFn: () => get<{ connections: Connection[] }>(`/projects/${project.id}/connections`) })
  const cs = conns.data?.connections ?? []
  const [name, setName] = useState('')
  const [s, setS] = useState<number | ''>(project.default_source_id ?? '')
  const [t, setT] = useState<number | ''>(project.default_target_id ?? '')
  const [step, setStep] = useState('')
  // a connection whose schema was never read can still be picked: its schema is read first, then the mapping is made
  const create = useAct(async () => {
    try {
      for (const id of [...new Set([s, t])]) {
        const c = cs.find((x) => x.id === id)
        if (c && !c.metadata_version) { setStep(`Reading the schema of ${c.name}…`); await send('POST', `/connections/${c.id}/discover`, {}) }
      }
    } finally { setStep('') }
    return send<Mapping>('POST', `/projects/${project.id}/mappings`, { name, source_connection_id: s, target_connection_id: t })
  }, { ok: 'Mapping created', invalidate: [['dbc', 'mappings', project.id], ['dbc', 'connections', project.id]], onDone: (m) => { go('mapping', { mappingId: m.id }); onClose() } })
  const sel = 'mt-1 block w-full rounded-lg border border-border bg-surface px-2 py-1.5 text-sm'
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="max-w-lg">
        <DialogHeader className="flex-col items-start gap-1"><DialogTitle>New mapping</DialogTitle><DialogDescription className="sr-only">Source and target connections</DialogDescription></DialogHeader>
        <form id="dbc-nm" className="space-y-3" onSubmit={(e) => { e.preventDefault(); create.mutate(undefined) }}>
          <label className="block text-xs font-bold text-gray-600">Name<Input required autoFocus value={name} onChange={(e) => setName(e.target.value)} className="mt-1" placeholder="Orders: production vs DR" /></label>
          <label className="block text-xs font-bold text-gray-600"><SideTag side="source" /><select required value={s} onChange={(e) => setS(Number(e.target.value))} className={sel}><option value="">Choose…</option>{cs.map((c) => <option key={c.id} value={c.id} disabled={c.enabled === false}>{c.name} ({c.environment}){c.enabled === false ? ' — disabled' : ''}</option>)}</select></label>
          <label className="block text-xs font-bold text-gray-600"><SideTag side="target" /><select required value={t} onChange={(e) => setT(Number(e.target.value))} className={sel}><option value="">Choose…</option>{cs.map((c) => <option key={c.id} value={c.id} disabled={c.enabled === false}>{c.name} ({c.environment}){c.enabled === false ? ' — disabled' : ''}</option>)}</select></label>
        </form>
        {(step || (create.isError && !create.isPending)) && <p className={cn('text-xs font-semibold', step ? 'text-primary' : 'text-red-700')} role="status">{step || (create.error as Error).message}</p>}
        <DialogFooter><Button variant="outline" onClick={onClose}>Cancel</Button><Button type="submit" form="dbc-nm" disabled={!name.trim() || !s || !t || create.isPending}>{create.isPending ? 'Creating…' : 'Create'}</Button></DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

type Tab = 'canvas' | 'columns' | 'key' | 'joins' | 'policy'

function Editor({ id, project, canEdit }: { id: number; project: Project; canEdit: boolean }) {
  const qc = useQueryClient()
  const mq = useQuery({ queryKey: ['dbc', 'mapping', id], queryFn: () => get<Mapping>(`/mappings/${id}`) })
  const sq = useQuery({ queryKey: ['dbc', 'snapshot', mq.data?.source_snapshot_id], enabled: !!mq.data?.source_snapshot_id, staleTime: Infinity, queryFn: () => get<Snapshot>(`/snapshots/${mq.data!.source_snapshot_id}`) })
  const tq = useQuery({ queryKey: ['dbc', 'snapshot', mq.data?.target_snapshot_id], enabled: !!mq.data?.target_snapshot_id, staleTime: Infinity, queryFn: () => get<Snapshot>(`/snapshots/${mq.data!.target_snapshot_id}`) })
  const [doc, setDoc] = useState<{ datasets: Dataset[] } | null>(null)
  const [ver, setVer] = useState(0)
  const [dirty, setDirty] = useState(false)
  const [dsId, setDsId] = useState<string | null>(null)
  const [tab, setTab] = useState<Tab>('canvas')
  const [val, setVal] = useState<Validation | null>(null)
  const [addOpen, setAddOpen] = useState(false)
  const [sel, setSel] = useState<string | null>(null)
  useEffect(() => { if (mq.data && (!doc || !dirty)) { setDoc(mq.data.draft); setVer(mq.data.draft_version); setDsId((d) => d ?? mq.data.draft.datasets[0]?.id ?? null) } }, [mq.data]) // eslint-disable-line react-hooks/exhaustive-deps
  const update = useCallback((fn: (d: { datasets: Dataset[] }) => { datasets: Dataset[] }) => { setDoc((d) => (d ? fn(structuredClone(d)) : d)); setDirty(true); setVal(null) }, [])
  const ds = doc?.datasets.find((d) => d.id === dsId) ?? null
  const setDs = (fn: (d: Dataset) => void) => update((d) => { const x = d.datasets.find((y) => y.id === dsId); if (x) fn(x); return d })

  const save = useAct(() => send<{ draft_version: number }>('PUT', `/mappings/${id}/draft`, { draft: doc, draft_version: ver }), {
    onDone: (r) => { setVer(r.draft_version); setDirty(false); void qc.invalidateQueries({ queryKey: ['dbc', 'mappings', project.id] }); toast.success('Draft saved') } })
  const validate = useAct(async () => { if (dirty) { const r = await send<{ draft_version: number }>('PUT', `/mappings/${id}/draft`, { draft: doc, draft_version: ver }); setVer(r.draft_version); setDirty(false) } return send<Validation>('POST', `/mappings/${id}/validate`) },
    { onDone: (v) => { setVal(v); v.ok ? toast.success(v.warnings.length ? `Valid, with ${v.warnings.length} warning(s)` : 'The mapping is valid') : toast.error(`${v.errors.length} problem(s) to fix`) } })
  const version = useAct(async (approve: boolean) => {
    if (dirty) { const r = await send<{ draft_version: number }>('PUT', `/mappings/${id}/draft`, { draft: doc, draft_version: ver }); setVer(r.draft_version); setDirty(false) }
    return send<any>('POST', `/mappings/${id}/versions`, { note: '', approve })
  }, { ok: (r) => `Version ${r.version} ${r.status === 'approved' ? 'created and approved' : 'created'}`, invalidate: [['dbc', 'mapping', id], ['dbc', 'mappings', project.id]] })
  const approve = useAct((vid: number) => send('POST', `/mapping-versions/${vid}/approve`), { ok: 'Version approved', invalidate: [['dbc', 'mapping', id], ['dbc', 'mappings', project.id]] })
  // Ctrl+S saves the draft
  useEffect(() => {
    const h = (e: KeyboardEvent) => { if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 's' && dirty && canEdit) { e.preventDefault(); save.mutate(undefined) } }
    window.addEventListener('keydown', h); return () => window.removeEventListener('keydown', h)
  }, [dirty, canEdit, save])

  if (mq.isLoading || !doc) return <Skeleton rows={5} />
  if (mq.error) return <ErrorBox error={mq.error} />
  const m = mq.data!
  const sMeta = sq.data?.meta, tMeta = tq.data?.meta
  return (
    <div className="grid gap-3 xl:grid-cols-[280px_minmax(0,1fr)]">
      <aside className="space-y-3">
        <Panel title="Datasets" icon={Layers} tone="from-violet-500 to-fuchsia-500" bodyClass="p-2"
          actions={canEdit && <Button size="sm" variant="outline" onClick={() => setAddOpen(true)} disabled={!sMeta || !tMeta}><Plus className="h-3.5 w-3.5" /> Add</Button>}>
          {!doc.datasets.length ? <div className="p-3 text-center text-xs text-gray-500">No dataset yet. <b>Add</b> suggests the table pairs of both schemas.</div> : (
            <ul className="space-y-1">
              {doc.datasets.map((d) => {
                const active = d.columns.filter((c) => c.status !== 'rejected')
                const pending = active.filter((c) => c.status === 'suggested' || c.status === 'needs_review').length
                const v = val?.datasets[d.id]
                return (
                  <li key={d.id}>
                    <button type="button" onClick={() => { setDsId(d.id); setSel(null) }} className={cn('w-full rounded-xl border px-2.5 py-2 text-start transition-colors', d.id === dsId ? 'border-primary bg-primary/10' : 'border-transparent hover:bg-muted')}>
                      <div className="flex items-center gap-1.5"><span className="min-w-0 flex-1 truncate text-sm font-bold text-gray-900">{d.name}</span>
                        {v && (v.errors.length ? <CircleAlert className="h-3.5 w-3.5 text-red-500" aria-label="has errors" /> : <BadgeCheck className="h-3.5 w-3.5 text-emerald-500" aria-label="valid" />)}</div>
                      <div className="flex flex-wrap items-center gap-1 text-[10px] text-gray-500"><span className="rounded bg-muted px-1 font-bold">{d.relation}</span>{fmtInt(active.length)} cols
                        {d.key.length ? <span className="flex items-center gap-0.5"><KeyRound className="h-2.5 w-2.5 text-amber-500" />{d.key.length}</span> : <span className="font-bold text-red-500">no key</span>}
                        {pending > 0 && <span className="rounded bg-amber-100 px-1 font-bold text-amber-800">{pending} to review</span>}</div>
                    </button>
                  </li>
                )
              })}
            </ul>
          )}
        </Panel>
        <Versions m={m} canEdit={canEdit} onApprove={(vid) => approve.mutate(vid)} />
      </aside>
      <div className="min-w-0 space-y-3">
        <div className="flex flex-wrap items-center gap-2 rounded-2xl border border-border bg-surface px-3 py-2 shadow-sm">
          <Seg label="Mapping editor view" value={tab} onChange={setTab} options={[
            { id: 'canvas', label: 'Canvas' }, { id: 'columns', label: 'Columns' }, { id: 'key', label: 'Matching key' }, { id: 'joins', label: 'Logical dataset' }, { id: 'policy', label: 'Normalization' }]} />
          <span className={cn('text-xs font-bold', dirty ? 'text-amber-600' : 'text-gray-400')}>{dirty ? '● unsaved changes' : `saved · v${ver} · ${ago(m.updated_at)}`}</span>
          {canEdit && <span className="ms-auto flex flex-wrap gap-1.5">
            <Button size="sm" variant="outline" onClick={() => save.mutate(undefined)} disabled={!dirty || save.isPending} title="Ctrl+S"><Save className="h-3.5 w-3.5" /> Save</Button>
            <Button size="sm" variant="outline" onClick={() => validate.mutate(undefined)} disabled={validate.isPending}><ListChecks className="h-3.5 w-3.5" /> Validate</Button>
            <Button size="sm" variant="outline" onClick={() => version.mutate(false)} disabled={version.isPending}><GitMerge className="h-3.5 w-3.5" /> New version</Button>
            <Button size="sm" onClick={() => version.mutate(true)} disabled={version.isPending} title="Every column mapping must be accepted or manual"><ShieldCheck className="h-3.5 w-3.5" /> Version & approve</Button>
          </span>}
        </div>
        {val && (val.errors.length > 0 || val.warnings.length > 0) && (
          <div className={cn('rounded-2xl border p-3 text-sm', val.errors.length ? 'border-red-300 bg-red-50' : 'border-amber-300 bg-amber-50')}>
            <div className="mb-1 font-bold">{val.errors.length ? `${val.errors.length} problem(s) block versioning` : 'Valid, with warnings'}</div>
            <ul className="list-inside list-disc space-y-0.5 text-[13px]">{val.errors.slice(0, 12).map((e) => <li key={e} className="text-red-800">{e}</li>)}{val.warnings.slice(0, 8).map((w) => <li key={w} className="text-amber-800">{w}</li>)}</ul>
          </div>
        )}
        {!ds ? <div className="rounded-2xl border border-border bg-surface shadow-card"><Empty title="Add a dataset" action={canEdit && sMeta && tMeta && <Button onClick={() => setAddOpen(true)}><Wand2 className="h-4 w-4" /> Suggest table pairs</Button>}>
          A dataset is one thing to compare: a table, or tables joined into one logical dataset, on each side.</Empty></div>
          : !sMeta || !tMeta ? <Skeleton rows={4} />
          : tab === 'canvas' ? <Canvas ds={ds} sMeta={sMeta} tMeta={tMeta} canEdit={canEdit} setDs={setDs} sel={sel} setSel={setSel} mappingId={id} projectId={project.id} />
          : tab === 'columns' ? <ColumnGrid ds={ds} sMeta={sMeta} tMeta={tMeta} canEdit={canEdit} setDs={setDs} mappingId={id} />
          : tab === 'key' ? <KeyPanel ds={ds} sMeta={sMeta} tMeta={tMeta} canEdit={canEdit} setDs={setDs} mappingId={id} dirty={dirty} />
          : tab === 'joins' ? <JoinBuilder ds={ds} sMeta={sMeta} tMeta={tMeta} canEdit={canEdit} setDs={setDs} />
          : <PolicyPanel ds={ds} canEdit={canEdit} setDs={setDs} />}
        {ds && canEdit && <div className="flex justify-end"><button type="button" onClick={() => void (async () => { if (await confirmDialog({ title: 'Remove this dataset?', message: `“${ds.name}” is removed from the draft (versions already created keep it).`, confirmLabel: 'Remove', destructive: true })) { update((d) => ({ datasets: d.datasets.filter((x) => x.id !== ds.id) })); setDsId(null) } })()}
          className="flex items-center gap-1 text-xs font-bold text-red-600 hover:underline"><Trash2 className="h-3 w-3" /> Remove this dataset</button></div>}
      </div>
      {addOpen && sMeta && tMeta && <AddDatasets mappingId={id} sMeta={sMeta} tMeta={tMeta} existing={doc.datasets} onClose={() => setAddOpen(false)}
        onAdd={(list) => { update((d) => ({ datasets: [...d.datasets, ...list] })); setDsId(list[0]?.id ?? dsId); setAddOpen(false) }} />}
    </div>
  )
}

function Versions({ m, canEdit, onApprove }: { m: Mapping; canEdit: boolean; onApprove: (vid: number) => void }) {
  const { go } = useDbc()
  return (
    <Panel title="Versions" icon={GitMerge} tone="from-slate-500 to-slate-700" bodyClass="p-2">
      {!m.versions.length ? <div className="p-3 text-center text-xs text-gray-500">No version yet. A version freezes the draft; runs use approved versions.</div> : (
        <ul className="space-y-1">
          {m.versions.map((v) => (
            <li key={v.id} className="rounded-xl border border-border px-2.5 py-1.5 text-xs">
              <div className="flex items-center gap-1.5"><b className="text-gray-900">v{v.version}</b>
                <span className={cn('rounded-full px-1.5 text-[10px] font-black uppercase', v.status === 'approved' ? 'bg-emerald-100 text-emerald-800' : v.status === 'draft' ? 'bg-slate-100 text-slate-700' : 'bg-gray-100 text-gray-500')}>{v.status}</span>
                <span className="ms-auto text-gray-400">{ago(v.created_at)}</span></div>
              <div className="mt-1 flex items-center gap-1.5 text-[10px] text-gray-500">snapshots #{v.source_snapshot_id} / #{v.target_snapshot_id}{v.approved_by_name && <> · by {v.approved_by_name}</>}
                <span className="ms-auto flex gap-1">
                  {v.status === 'approved' && <button type="button" onClick={() => go('compare', { versionId: v.id })} className="font-bold text-primary hover:underline">Run</button>}
                  {v.status === 'draft' && canEdit && <button type="button" onClick={() => onApprove(v.id)} className="font-bold text-emerald-700 hover:underline">Approve</button>}
                </span></div>
            </li>
          ))}
        </ul>
      )}
    </Panel>
  )
}

// ---- adding datasets: suggested table pairs, or one picked by hand ------------------------------------------------------------
function AddDatasets({ mappingId, sMeta, tMeta, existing, onClose, onAdd }: { mappingId: number; sMeta: Snapshot['meta']; tMeta: Snapshot['meta']; existing: Dataset[]; onClose: () => void; onAdd: (d: Dataset[]) => void }) {
  const pairs = useQuery({ queryKey: ['dbc', 'pairs', mappingId], queryFn: () => send<{ pairs: any[] }>('POST', `/mappings/${mappingId}/suggest-tables`, {}) })
  const taken = new Set(existing.map((d) => `${d.source.tables[0]?.schema}.${d.source.tables[0]?.table}`))
  const [chosen, setChosen] = useState<Record<string, boolean>>({})
  const [ms, setMs] = useState(''), [mt, setMt] = useState('')
  const [busy, setBusy] = useState(false)
  const all = (meta: Snapshot['meta']) => meta.schemas.flatMap((s) => s.tables.map((t) => `${s.name}.${t.name}`))
  const build = async (list: { source: { schema: string; table: string }; target: { schema: string; table: string } }[]) => {
    setBusy(true)
    try {
      const out: Dataset[] = []
      for (const p of list) {
        const side = (x: { schema: string; table: string }): SideRef => ({ tables: [{ alias: 't0', schema: x.schema, table: x.table }], joins: [] })
        const sg = await send<{ columns: ColMap[]; key: string[]; key_reason: string }>('POST', `/mappings/${mappingId}/suggest-columns`, { source: side(p.source), target: side(p.target) })
        out.push({ id: newId('ds'), name: p.source.table === p.target.table ? p.source.table : `${p.source.table} → ${p.target.table}`, relation: '1:1', source: side(p.source), target: side(p.target), columns: sg.columns, key: sg.key })
      }
      onAdd(out)
      toast.success(`${out.length} dataset(s) added with suggested column mappings: review and accept them`)
    } catch (e) { toast.error((e as Error).message) } finally { setBusy(false) }
  }
  const split = (s: string) => { const i = s.indexOf('.'); return { schema: s.slice(0, i), table: s.slice(i + 1) } }
  const list = (pairs.data?.pairs ?? []).filter((p) => !taken.has(`${p.source.schema}.${p.source.table}`))
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="max-h-[90vh] max-w-3xl overflow-y-auto">
        <DialogHeader className="flex-col items-start gap-1"><DialogTitle className="flex items-center gap-2"><Sparkles className="h-5 w-5 text-amber-500" /> Add datasets</DialogTitle>
          <DialogDescription className="block text-xs font-normal leading-snug text-gray-600">Suggested pairs come from table names and how well their columns correspond. Columns are then suggested for you to review: nothing is accepted automatically.</DialogDescription></DialogHeader>
        {pairs.isLoading ? <Skeleton rows={3} /> : pairs.error ? <ErrorBox error={pairs.error} /> : (
          <div className="max-h-[42vh] overflow-y-auto rounded-xl border border-border">
            {!list.length ? <div className="p-4 text-center text-sm text-gray-500">No (more) table pairs to suggest. Pick a pair by hand below.</div> : (
              <table className="w-full text-sm">
                <thead className="sticky top-0 bg-surface"><tr className="border-b border-border text-[11px] uppercase tracking-wider text-gray-500">
                  <th className="w-8 p-2"><input type="checkbox" aria-label="Select all" checked={list.every((p) => chosen[`${p.source.schema}.${p.source.table}`])}
                    onChange={(e) => setChosen(Object.fromEntries(list.map((p) => [`${p.source.schema}.${p.source.table}`, e.target.checked])))} /></th>
                  <th className="p-2 text-start">Source</th><th className="p-2 text-start">Target</th><th className="p-2 text-start">Confidence</th><th className="p-2 text-start">Why</th></tr></thead>
                <tbody>{list.map((p) => {
                  const k = `${p.source.schema}.${p.source.table}`
                  return (
                    <tr key={k} className="border-b border-border/60 last:border-0">
                      <td className="p-2"><input type="checkbox" aria-label={`Add ${k}`} checked={!!chosen[k]} onChange={(e) => setChosen((c) => ({ ...c, [k]: e.target.checked }))} /></td>
                      <td className="p-2 font-mono text-[12px]">{k}</td><td className="p-2 font-mono text-[12px]">{p.target.schema}.{p.target.table}</td>
                      <td className="p-2"><Confidence v={p.confidence} /></td><td className="p-2 text-[11px] text-gray-500">{p.reasons.join(' · ')}</td>
                    </tr>
                  )
                })}</tbody>
              </table>
            )}
          </div>
        )}
        <div className="rounded-xl border border-dashed border-border p-3">
          <div className="mb-2 text-xs font-bold text-gray-600">Or pick a pair by hand</div>
          <div className="flex flex-wrap items-center gap-2">
            <select value={ms} onChange={(e) => setMs(e.target.value)} aria-label="Source table" className="min-w-[200px] flex-1 rounded-lg border border-border bg-surface px-2 py-1.5 font-mono text-sm"><option value="">source table…</option>{all(sMeta).map((x) => <option key={x}>{x}</option>)}</select>
            <span className="text-gray-400">→</span>
            <select value={mt} onChange={(e) => setMt(e.target.value)} aria-label="Target table" className="min-w-[200px] flex-1 rounded-lg border border-border bg-surface px-2 py-1.5 font-mono text-sm"><option value="">target table…</option>{all(tMeta).map((x) => <option key={x}>{x}</option>)}</select>
            <Button size="sm" variant="outline" disabled={!ms || !mt || busy} onClick={() => void build([{ source: split(ms), target: split(mt) }])}><Plus className="h-3.5 w-3.5" /> Add pair</Button>
          </div>
        </div>
        <DialogFooter><Button variant="outline" onClick={onClose}>Close</Button>
          <Button disabled={busy || !list.some((p) => chosen[`${p.source.schema}.${p.source.table}`])} onClick={() => void build(list.filter((p) => chosen[`${p.source.schema}.${p.source.table}`]))}>
            <Wand2 className="h-4 w-4" /> {busy ? 'Suggesting columns…' : `Add ${list.filter((p) => chosen[`${p.source.schema}.${p.source.table}`]).length} dataset(s)`}</Button></DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

export function Confidence({ v }: { v?: number }) {
  if (v == null) return <span className="text-[11px] text-gray-400">—</span>
  const p = Math.round(v * 100)
  const c = p >= 85 ? '#16a34a' : p >= 65 ? '#f59e0b' : '#ef4444'
  return <span className="inline-flex items-center gap-1.5"><span className="h-1.5 w-12 overflow-hidden rounded-full bg-muted"><span className="block h-full rounded-full" style={{ width: `${p}%`, background: c }} /></span><span className="num text-[11px] font-bold" style={{ color: c }}>{p}%</span></span>
}

// ---- the canvas: tables as nodes, columns as pins, mappings as wires ------------------------------------------------------------
interface SideCol { alias: string; table: string; name: string; type: string; family: string; pk: boolean; nullable: boolean }
function sideCols(side: SideRef, meta: Snapshot['meta']): { alias: string; label: string; cols: SideCol[] }[] {
  return side.tables.map((t) => {
    const tbl = meta.schemas.find((s) => s.name === t.schema)?.tables.find((x) => x.name === t.table)
    return { alias: t.alias, label: `${t.schema}.${t.table}`, cols: (tbl?.columns ?? []).map((c) => ({ alias: t.alias, table: t.table, name: c.name, type: c.type, family: c.family, pk: (tbl?.pk ?? []).includes(c.name), nullable: c.nullable })) }
  })
}
const pinKey = (alias: string, col: string) => `${alias}\u0001${col}`

function Canvas({ ds, sMeta, tMeta, canEdit, setDs, sel, setSel, mappingId }: {
  ds: Dataset; sMeta: Snapshot['meta']; tMeta: Snapshot['meta']; canEdit: boolean; setDs: (fn: (d: Dataset) => void) => void; sel: string | null; setSel: (s: string | null) => void; mappingId: number; projectId: number
}) {
  const wrap = useRef<HTMLDivElement>(null)
  const pins = useRef(new Map<string, HTMLElement>())
  const [geo, setGeo] = useState<Record<string, { x: number; y: number }>>({})
  const [drag, setDrag] = useState<{ from: string; x: number; y: number } | null>(null)
  const [filter, setFilter] = useState<'all' | 'pending'>('all')
  const S = useMemo(() => sideCols(ds.source, sMeta), [ds.source, sMeta])
  const T = useMemo(() => sideCols(ds.target, tMeta), [ds.target, tMeta])
  const bySrc = useMemo(() => new Map(ds.columns.map((c) => [pinKey(c.source.alias, c.source.column), c])), [ds.columns])
  const byTgt = useMemo(() => new Map(ds.columns.map((c) => [pinKey(c.target.alias, c.target.column), c])), [ds.columns])
  const measure = useCallback(() => {
    const w = wrap.current; if (!w) return
    const b = w.getBoundingClientRect(), out: Record<string, { x: number; y: number }> = {}
    pins.current.forEach((el, k) => { const r = el.getBoundingClientRect(); out[k] = { x: r.left + r.width / 2 - b.left, y: r.top + r.height / 2 - b.top } })
    setGeo(out)
  }, [])
  useLayoutEffect(() => { measure() }, [measure, ds.columns, S, T, filter])
  useEffect(() => { const ro = new ResizeObserver(measure); if (wrap.current) ro.observe(wrap.current); return () => ro.disconnect() }, [measure])
  const decide = useRecord(mappingId)
  const connect = (from: string, to: string) => {
    const [sa, sc] = from.split('\u0001'), [ta, tc] = to.split('\u0001')
    setDs((d) => {
      d.columns = d.columns.filter((c) => !(c.target.alias === ta && c.target.column === tc) && !(c.source.alias === sa && c.source.column === sc && c.status !== 'rejected'))
      d.columns.push({ id: newId('cm'), source: { alias: sa, column: sc }, target: { alias: ta, column: tc }, source_transform: [], target_transform: [], compare: true, mask: false, status: 'manual' })
    })
    decide([{ source: sc, target: tc, accepted: true }])
  }
  const onPinDown = (k: string, e: React.PointerEvent) => {
    if (!canEdit) return
    const b = wrap.current!.getBoundingClientRect()
    setDrag({ from: k, x: e.clientX - b.left, y: e.clientY - b.top });
    (e.target as HTMLElement).setPointerCapture?.(e.pointerId)
  }
  const onMove = (e: React.PointerEvent) => { if (drag) { const b = wrap.current!.getBoundingClientRect(); setDrag({ ...drag, x: e.clientX - b.left, y: e.clientY - b.top }) } }
  const onUp = (e: React.PointerEvent) => {
    if (!drag) return
    const el = document.elementFromPoint(e.clientX, e.clientY)?.closest('[data-tpin]') as HTMLElement | null
    if (el?.dataset.tpin) connect(drag.from, el.dataset.tpin)
    setDrag(null)
  }
  const visible = (c: ColMap) => filter === 'all' || c.status === 'suggested' || c.status === 'needs_review'
  const selected = ds.columns.find((c) => c.id === sel) ?? null
  const pending = ds.columns.filter((c) => c.status === 'suggested' || c.status === 'needs_review')
  const acceptAll = () => {
    decide(pending.map((c) => ({ source: c.source.column, target: c.target.column, accepted: true })))
    setDs((d) => { for (const c of d.columns) if (c.status === 'suggested' || c.status === 'needs_review') c.status = 'accepted' })
  }
  const node = (side: 'source' | 'target', tables: ReturnType<typeof sideCols>) => (
    <div className="space-y-3">
      {tables.map((t) => (
        <div key={t.alias} className={cn('overflow-hidden rounded-2xl border-2 bg-surface shadow-md', side === 'source' ? 'border-teal-400/70' : 'border-violet-400/70')}>
          <div className={cn('flex items-center gap-2 px-3 py-2 text-white', side === 'source' ? 'bg-gradient-to-r from-teal-500 to-sky-500' : 'bg-gradient-to-r from-violet-500 to-fuchsia-500')}>
            <span className="truncate font-mono text-[12px] font-bold">{t.label}</span>{tables.length > 1 && <span className="ms-auto rounded bg-white/25 px-1 font-mono text-[10px]">{t.alias}</span>}
          </div>
          <ul className="py-1">
            {t.cols.map((c) => {
              const k = pinKey(c.alias, c.name)
              const m = side === 'source' ? bySrc.get(k) : byTgt.get(k)
              const live = m && m.status !== 'rejected'
              return (
                <li key={k} className={cn('relative flex items-center gap-2 px-3 py-[3px] text-[12px]', m && m.id === sel && 'bg-primary/10', side === 'target' && 'flex-row-reverse text-end')}>
                  <span className="h-1.5 w-1.5 shrink-0 rounded-full" style={{ background: FAM_DOT[c.family] ?? '#94a3b8' }} title={c.family} />
                  <span className={cn('min-w-0 flex-1 truncate font-mono', live ? 'font-bold text-gray-900' : 'text-gray-500')}>{c.name}</span>
                  {c.pk && <KeyRound className="h-3 w-3 shrink-0 text-amber-500" aria-label="primary key" />}
                  {m && ds.key.includes(m.id) && <span className="shrink-0 rounded bg-amber-400 px-1 text-[9px] font-black text-amber-950">KEY</span>}
                  <span className="hidden shrink-0 font-mono text-[10px] text-gray-400 sm:inline">{c.type.length > 16 ? c.type.slice(0, 15) + '…' : c.type}</span>
                  <span ref={(el) => { if (el) pins.current.set(`${side[0]}:${k}`, el); else pins.current.delete(`${side[0]}:${k}`) }}
                    {...(side === 'target' ? { 'data-tpin': k } : {})}
                    onPointerDown={side === 'source' ? (e) => onPinDown(k, e) : undefined}
                    role={side === 'source' && canEdit ? 'button' : undefined} aria-label={side === 'source' ? `Drag ${c.name} onto a target column` : `Target pin ${c.name}`}
                    className={cn('absolute top-1/2 h-3 w-3 -translate-y-1/2 rounded-full border-2 bg-surface transition-transform hover:scale-125',
                      side === 'source' ? '-end-1.5 cursor-crosshair border-teal-500' : '-start-1.5 border-violet-500', live && (side === 'source' ? 'bg-teal-500' : 'bg-violet-500'), drag && side === 'target' && 'scale-125 ring-4 ring-violet-300/50')} />
                </li>
              )
            })}
          </ul>
        </div>
      ))}
    </div>
  )
  return (
    <div className="grid gap-3 2xl:grid-cols-[minmax(0,1fr)_320px]">
      <section className="relative min-w-0 overflow-hidden rounded-2xl border border-border shadow-card"
        style={{ backgroundColor: 'rgb(var(--surface))', backgroundImage: 'radial-gradient(rgb(var(--border)) 1px, transparent 1px)', backgroundSize: '18px 18px' }}>
        <div className="flex flex-wrap items-center gap-2 border-b border-border bg-surface/90 px-3 py-2 backdrop-blur">
          <span className="text-xs font-bold text-gray-600">{fmtInt(ds.columns.filter((c) => c.status !== 'rejected').length)} mapped · {fmtInt(pending.length)} to review</span>
          <Seg size="xs" label="Show" value={filter} onChange={setFilter} options={[{ id: 'all', label: 'All wires' }, { id: 'pending', label: 'To review' }]} />
          <span className="flex flex-wrap items-center gap-2 text-[10px] text-gray-500">{(Object.keys(ST) as MapStatus[]).map((s) => <span key={s} className="flex items-center gap-1"><svg width="18" height="6"><line x1="0" y1="3" x2="18" y2="3" stroke={ST[s].color} strokeWidth="2.5" strokeDasharray={ST[s].dash} /></svg>{ST[s].label}</span>)}</span>
          {canEdit && pending.length > 0 && <Button size="sm" className="ms-auto" onClick={acceptAll}><CheckCheck className="h-3.5 w-3.5" /> Accept all {pending.length}</Button>}
        </div>
        <div ref={wrap} className="relative grid grid-cols-[minmax(0,1fr)_minmax(80px,0.6fr)_minmax(0,1fr)] gap-0 p-4" onPointerMove={onMove} onPointerUp={onUp}>
          <div>{node('source', S)}</div><div aria-hidden /><div>{node('target', T)}</div>
          <svg className="pointer-events-none absolute inset-0 h-full w-full overflow-visible" aria-hidden>
            {ds.columns.filter(visible).map((c) => {
              const a = geo[`s:${pinKey(c.source.alias, c.source.column)}`], b = geo[`t:${pinKey(c.target.alias, c.target.column)}`]
              if (!a || !b) return null
              const st = ST[c.status], dx = Math.max(40, (b.x - a.x) * 0.5), on = c.id === sel
              const d = `M${a.x},${a.y} C${a.x + dx},${a.y} ${b.x - dx},${b.y} ${b.x},${b.y}`
              return (
                <g key={c.id} className="pointer-events-auto cursor-pointer" onClick={() => setSel(on ? null : c.id)}>
                  <path d={d} stroke="transparent" strokeWidth={12} fill="none" />
                  <path d={d} stroke={st.color} strokeWidth={on ? 3.5 : 2} strokeDasharray={st.dash} fill="none" opacity={c.status === 'rejected' ? 0.45 : 0.95} className="transition-[stroke-width]" />
                  {ds.key.includes(c.id) && <circle cx={(a.x + b.x) / 2} cy={(a.y + b.y) / 2} r={6} fill="#fbbf24" stroke="#78350f" strokeWidth={1} />}
                  {(c.source_transform.length > 0 || c.target_transform.length > 0) && <rect x={(a.x + b.x) / 2 - 7} y={(a.y + b.y) / 2 - 14 - 7} width={14} height={14} rx={3} fill="#6366f1" />}
                </g>
              )
            })}
            {drag && geo[`s:${drag.from}`] && (() => { const a = geo[`s:${drag.from}`]; const dx = Math.max(40, (drag.x - a.x) * 0.5)
              return <path d={`M${a.x},${a.y} C${a.x + dx},${a.y} ${drag.x - dx},${drag.y} ${drag.x},${drag.y}`} stroke="#2563eb" strokeWidth={2.5} fill="none" strokeDasharray="4 3" /> })()}
          </svg>
        </div>
        {canEdit && <div className="border-t border-border bg-surface/90 px-3 py-1.5 text-[11px] text-gray-500">Drag from a <span className="font-bold text-teal-600">source pin</span> onto a <span className="font-bold text-violet-600">target pin</span> to map two columns by hand. Click a wire to inspect it.</div>}
      </section>
      <Inspector c={selected} ds={ds} canEdit={canEdit} setDs={setDs} sMeta={sMeta} tMeta={tMeta} onClose={() => setSel(null)} mappingId={mappingId} />
    </div>
  )
}

function useRecord(mappingId: number) {
  return useCallback((decisions: { source: string; target: string; accepted: boolean }[]) => {
    if (decisions.length) void send('POST', `/mappings/${mappingId}/decisions`, { decisions }).catch(() => undefined)   // learning only: never blocks editing
  }, [mappingId])
}

function colInfo(meta: Snapshot['meta'], side: SideRef, alias: string, col: string) {
  const t = side.tables.find((x) => x.alias === alias)
  return meta.schemas.find((s) => s.name === t?.schema)?.tables.find((x) => x.name === t?.table)?.columns.find((c) => c.name === col)
}

function Inspector({ c, ds, canEdit, setDs, sMeta, tMeta, onClose, mappingId }: { c: ColMap | null; ds: Dataset; canEdit: boolean; setDs: (fn: (d: Dataset) => void) => void; sMeta: Snapshot['meta']; tMeta: Snapshot['meta']; onClose: () => void; mappingId: number }) {
  const decide = useRecord(mappingId)
  if (!c) return (
    <aside className="rounded-2xl border border-dashed border-border bg-surface/60 p-4 text-center text-sm text-gray-500">
      <Workflow className="mx-auto mb-2 h-8 w-8 text-gray-300" />Select a wire to see why it was suggested, accept or reject it, add transformations or make it part of the key.
    </aside>
  )
  const sc = colInfo(sMeta, ds.source, c.source.alias, c.source.column), tc = colInfo(tMeta, ds.target, c.target.alias, c.target.column)
  const mut = (fn: (x: ColMap) => void) => setDs((d) => { const x = d.columns.find((y) => y.id === c.id); if (x) fn(x) })
  const setStatus = (s: MapStatus) => { mut((x) => { x.status = s }); if (s === 'accepted' || s === 'rejected') decide([{ source: c.source.column, target: c.target.column, accepted: s === 'accepted' }]) }
  const isKey = ds.key.includes(c.id)
  return (
    <aside className="space-y-3 rounded-2xl border border-border bg-surface p-3 shadow-card">
      <div className="flex items-start gap-2">
        <div className="min-w-0 flex-1 space-y-1">
          <div className="flex items-center gap-1.5"><SideTag side="source">S</SideTag><span className="truncate font-mono text-[13px] font-bold">{c.source.column}</span><span className="font-mono text-[10px] text-gray-400">{sc?.type}</span></div>
          <div className="flex items-center gap-1.5"><SideTag side="target">T</SideTag><span className="truncate font-mono text-[13px] font-bold">{c.target.column}</span><span className="font-mono text-[10px] text-gray-400">{tc?.type}</span></div>
        </div>
        <button type="button" aria-label="Close inspector" onClick={onClose} className="rounded p-1 text-gray-400 hover:bg-muted"><X className="h-4 w-4" /></button>
      </div>
      <div className="flex items-center justify-between"><span className="text-[11px] font-bold uppercase tracking-wider text-gray-500">Confidence</span><Confidence v={c.confidence} /></div>
      {(c.reasons?.length || c.warnings?.length) ? <ul className="space-y-0.5 text-[12px]">{c.reasons?.map((r) => <li key={r} className="flex gap-1.5 text-emerald-700"><Check className="mt-0.5 h-3 w-3 shrink-0" />{r}</li>)}
        {c.warnings?.map((w) => <li key={w} className="flex gap-1.5 text-amber-700"><CircleAlert className="mt-0.5 h-3 w-3 shrink-0" />{w}</li>)}</ul> : null}
      {canEdit && <div className="grid grid-cols-2 gap-1.5">
        {(['accepted', 'rejected', 'needs_review', 'manual'] as MapStatus[]).map((s) => (
          <button key={s} type="button" onClick={() => setStatus(s)} aria-pressed={c.status === s}
            className={cn('rounded-lg border-2 px-2 py-1 text-xs font-bold', c.status === s ? 'text-white' : 'border-border text-gray-700 hover:bg-muted')} style={c.status === s ? { background: ST[s].color, borderColor: ST[s].color } : undefined}>{ST[s].label}</button>
        ))}
      </div>}
      {!!c.alternatives?.length && canEdit && <div><div className="mb-1 text-[11px] font-bold uppercase tracking-wider text-gray-500">Alternatives</div>
        <div className="flex flex-wrap gap-1">{c.alternatives.map((a) => <button key={a.column} type="button" onClick={() => mut((x) => { x.target = { alias: a.alias, column: a.column }; x.status = 'manual' })}
          className="rounded-lg border border-border px-1.5 py-0.5 font-mono text-[11px] hover:bg-muted">{a.column} <span className="text-gray-400">{Math.round(a.confidence * 100)}%</span></button>)}</div></div>}
      <label className="flex items-center justify-between gap-2 text-sm"><span className="flex items-center gap-1.5 font-semibold"><KeyRound className="h-3.5 w-3.5 text-amber-500" /> Part of the matching key</span>
        <input type="checkbox" disabled={!canEdit} checked={isKey} onChange={(e) => setDs((d) => { d.key = e.target.checked ? [...d.key, c.id] : d.key.filter((k) => k !== c.id) })} /></label>
      <label className="flex items-center justify-between gap-2 text-sm"><span className="font-semibold">Compare this column</span><input type="checkbox" disabled={!canEdit} checked={c.compare} onChange={(e) => mut((x) => { x.compare = e.target.checked })} /></label>
      <label className="flex items-center justify-between gap-2 text-sm"><span className="flex items-center gap-1.5 font-semibold"><EyeOff className="h-3.5 w-3.5" /> Mask values (sensitive)</span><input type="checkbox" disabled={!canEdit} checked={c.mask} onChange={(e) => mut((x) => { x.mask = e.target.checked })} /></label>
      <TransformEditor label="Source transformation" value={c.source_transform} canEdit={canEdit} onChange={(v) => mut((x) => { x.source_transform = v })} />
      <TransformEditor label="Target transformation" value={c.target_transform} canEdit={canEdit} onChange={(v) => mut((x) => { x.target_transform = v })} />
      {canEdit && <button type="button" onClick={() => { setDs((d) => { d.columns = d.columns.filter((x) => x.id !== c.id); d.key = d.key.filter((k) => k !== c.id) }); onClose() }}
        className="flex items-center gap-1 text-xs font-bold text-red-600 hover:underline"><Trash2 className="h-3 w-3" /> Remove this mapping</button>}
    </aside>
  )
}

function TransformEditor({ label, value, onChange, canEdit }: { label: string; value: Transform[]; onChange: (v: Transform[]) => void; canEdit: boolean }) {
  const [op, setOp] = useState('trim')
  const spec = TRANSFORMS.find((t) => t.op === op)!
  const [args, setArgs] = useState<string[]>([])
  const add = () => onChange([...value, { op, args: spec.args.map((k, i) => (k === 'int' ? Number(args[i] ?? 0) : k === 'unit' ? (args[i] || 'second') : (args[i] ?? ''))) }])
  return (
    <div>
      <div className="mb-1 text-[11px] font-bold uppercase tracking-wider text-gray-500">{label}</div>
      <div className="flex flex-wrap gap-1">
        {value.map((t, i) => <span key={i} className="inline-flex items-center gap-1 rounded-lg bg-indigo-100 px-1.5 py-0.5 font-mono text-[11px] font-bold text-indigo-900">
          {t.op}{t.args.length ? `(${t.args.map((a) => JSON.stringify(a)).join(', ')})` : ''}{canEdit && <button type="button" aria-label="Remove step" onClick={() => onChange(value.filter((_, j) => j !== i))}><X className="h-3 w-3" /></button>}</span>)}
        {!value.length && <span className="text-[11px] text-gray-400">none</span>}
      </div>
      {canEdit && value.length < 8 && <div className="mt-1 flex flex-wrap items-center gap-1">
        <select value={op} onChange={(e) => { setOp(e.target.value); setArgs([]) }} aria-label={`${label}: step`} className="h-7 rounded-md border border-border bg-surface px-1 text-[11px]">{TRANSFORMS.map((t) => <option key={t.op} value={t.op}>{t.label}</option>)}</select>
        {spec.args.map((k, i) => k === 'unit'
          ? <select key={i} value={args[i] ?? 'second'} onChange={(e) => setArgs((a) => { const b = [...a]; b[i] = e.target.value; return b })} aria-label="unit" className="h-7 rounded-md border border-border bg-surface px-1 text-[11px]">{['second', 'minute', 'hour', 'day'].map((u) => <option key={u}>{u}</option>)}</select>
          : <input key={i} type={k === 'int' ? 'number' : 'text'} value={args[i] ?? ''} onChange={(e) => setArgs((a) => { const b = [...a]; b[i] = e.target.value; return b })} aria-label={`argument ${i + 1}`} className="h-7 w-16 rounded-md border border-border bg-surface px-1 text-[11px]" />)}
        <button type="button" onClick={add} className="h-7 rounded-md border border-border px-2 text-[11px] font-bold hover:bg-muted"><Plus className="inline h-3 w-3" /> add</button>
      </div>}
    </div>
  )
}

// ---- column grid ----------------------------------------------------------------------------------------------------------------
function ColumnGrid({ ds, sMeta, tMeta, canEdit, setDs, mappingId }: { ds: Dataset; sMeta: Snapshot['meta']; tMeta: Snapshot['meta']; canEdit: boolean; setDs: (fn: (d: Dataset) => void) => void; mappingId: number }) {
  const decide = useRecord(mappingId)
  const S = sideCols(ds.source, sMeta).flatMap((t) => t.cols), T = sideCols(ds.target, tMeta).flatMap((t) => t.cols)
  const [ns, setNs] = useState(''), [nt, setNt] = useState('')
  const move = (i: number, d: number) => setDs((x) => { const j = i + d; if (j < 0 || j >= x.columns.length) return; [x.columns[i], x.columns[j]] = [x.columns[j], x.columns[i]] })
  const compat = (a?: string, b?: string) => (!a || !b ? '' : a === b ? 'exact' : (['integer', 'decimal', 'float'].includes(a) && ['integer', 'decimal', 'float'].includes(b)) || (a.startsWith('timestamp') && b.startsWith('timestamp')) || [a, b].includes('date') ? 'compatible' : [a, b].includes('text') ? 'as text' : 'incompatible')
  return (
    <Panel title={`Column mappings — ${ds.name}`} icon={ListChecks} tone="from-violet-500 to-fuchsia-500" bodyClass="p-0">
      <div className="overflow-x-auto">
        <table className="w-full min-w-[900px] text-sm">
          <thead className="bg-muted/50"><tr className="text-[11px] uppercase tracking-wider text-gray-500">
            <th className="p-2 text-start">#</th><th className="p-2 text-start"><SideTag side="source">Source</SideTag></th><th className="p-2 text-start">Type</th><th className="p-2 text-start"><SideTag side="target">Target</SideTag></th>
            <th className="p-2 text-start">Type</th><th className="p-2 text-start">Compatibility</th><th className="p-2 text-start">Transform</th><th className="p-2 text-start">Status</th><th className="p-2 text-start">Conf.</th><th className="p-2" /></tr></thead>
          <tbody>{ds.columns.map((c, i) => {
            const sc = S.find((x) => x.alias === c.source.alias && x.name === c.source.column), tc = T.find((x) => x.alias === c.target.alias && x.name === c.target.column)
            const cp = compat(sc?.family, tc?.family)
            return (
              <tr key={c.id} className={cn('border-t border-border', c.status === 'rejected' && 'opacity-50')}>
                <td className="p-2 text-[11px] text-gray-400">{i + 1}{ds.key.includes(c.id) && <KeyRound className="ms-1 inline h-3 w-3 text-amber-500" />}</td>
                <td className="p-2 font-mono text-[12px] font-bold">{c.source.column}</td><td className="p-2 font-mono text-[11px] text-gray-500">{sc?.type ?? '?'}</td>
                <td className="p-2 font-mono text-[12px] font-bold">{c.target.column}</td><td className="p-2 font-mono text-[11px] text-gray-500">{tc?.type ?? '?'}</td>
                <td className="p-2"><span className={cn('rounded-full px-2 py-0.5 text-[10px] font-bold', cp === 'exact' ? 'bg-emerald-100 text-emerald-800' : cp === 'incompatible' ? 'bg-red-100 text-red-800' : 'bg-amber-100 text-amber-900')}>{cp || '?'}</span></td>
                <td className="p-2 font-mono text-[10px] text-indigo-700">{[...c.source_transform.map((t) => `S:${t.op}`), ...c.target_transform.map((t) => `T:${t.op}`)].join(' ') || <span className="text-gray-300">—</span>}</td>
                <td className="p-2">{canEdit ? <select value={c.status} aria-label={`Status of ${c.source.column}`} onChange={(e) => { const s = e.target.value as MapStatus; setDs((d) => { d.columns[i].status = s }); if (s === 'accepted' || s === 'rejected') decide([{ source: c.source.column, target: c.target.column, accepted: s === 'accepted' }]) }}
                  className="h-7 rounded-md border border-border bg-surface px-1 text-[11px] font-bold" style={{ color: ST[c.status].color }}>{(Object.keys(ST) as MapStatus[]).map((s) => <option key={s} value={s}>{ST[s].label}</option>)}</select>
                  : <span className="text-[11px] font-bold" style={{ color: ST[c.status].color }}>{ST[c.status].label}</span>}</td>
                <td className="p-2"><Confidence v={c.confidence} /></td>
                <td className="whitespace-nowrap p-2">{canEdit && <span className="flex gap-0.5">
                  <button type="button" aria-label="Move up" onClick={() => move(i, -1)} className="rounded p-1 text-gray-400 hover:bg-muted"><ArrowUp className="h-3 w-3" /></button>
                  <button type="button" aria-label="Move down" onClick={() => move(i, 1)} className="rounded p-1 text-gray-400 hover:bg-muted"><ArrowDown className="h-3 w-3" /></button>
                  <button type="button" aria-label="Remove" onClick={() => setDs((d) => { d.columns.splice(i, 1); d.key = d.key.filter((k) => k !== c.id) })} className="rounded p-1 text-gray-400 hover:bg-red-50 hover:text-red-600"><Trash2 className="h-3 w-3" /></button></span>}</td>
              </tr>
            )
          })}</tbody>
        </table>
      </div>
      {canEdit && <div className="flex flex-wrap items-center gap-2 border-t border-border p-3">
        <span className="text-xs font-bold text-gray-600">Add by hand</span>
        <select value={ns} onChange={(e) => setNs(e.target.value)} aria-label="Source column" className="h-8 rounded-lg border border-border bg-surface px-2 font-mono text-[12px]"><option value="">source column…</option>{S.map((c) => <option key={pinKey(c.alias, c.name)} value={pinKey(c.alias, c.name)}>{c.alias}.{c.name}</option>)}</select>
        <span className="text-gray-400">→</span>
        <select value={nt} onChange={(e) => setNt(e.target.value)} aria-label="Target column" className="h-8 rounded-lg border border-border bg-surface px-2 font-mono text-[12px]"><option value="">target column…</option>{T.map((c) => <option key={pinKey(c.alias, c.name)} value={pinKey(c.alias, c.name)}>{c.alias}.{c.name}</option>)}</select>
        <Button size="sm" variant="outline" disabled={!ns || !nt} onClick={() => { const [sa, sc] = ns.split('\u0001'), [ta, tc] = nt.split('\u0001')
          setDs((d) => { d.columns = d.columns.filter((c) => !(c.target.alias === ta && c.target.column === tc)); d.columns.push({ id: newId('cm'), source: { alias: sa, column: sc }, target: { alias: ta, column: tc }, source_transform: [], target_transform: [], compare: true, mask: false, status: 'manual' }) })
          setNs(''); setNt('') }}><Plus className="h-3.5 w-3.5" /> Map</Button>
      </div>}
    </Panel>
  )
}

// ---- key --------------------------------------------------------------------------------------------------------------------
function KeyPanel({ ds, canEdit, setDs, mappingId, dirty }: { ds: Dataset; sMeta: Snapshot['meta']; tMeta: Snapshot['meta']; canEdit: boolean; setDs: (fn: (d: Dataset) => void) => void; mappingId: number; dirty: boolean }) {
  const [res, setRes] = useState<Record<string, any>>({})
  const [sample, setSample] = useState('')
  const analyze = useAct((side: 'source' | 'target') => send<any>('POST', `/mappings/${mappingId}/analyze-key`, { dataset_id: ds.id, side, sample_pct: sample ? Number(sample) : null }),
    { onDone: (r) => setRes((x) => ({ ...x, [r.__side ?? 'last']: r })) })
  const run = async (side: 'source' | 'target') => { const r = await analyze.mutateAsync(side); setRes((x) => ({ ...x, [side]: r })) }
  const active = ds.columns.filter((c) => c.status !== 'rejected')
  return (
    <Panel title="Matching key" icon={KeyRound} tone="from-amber-500 to-orange-500" info="Rows match by key; duplicate and NULL keys are reported, not matched.">
      <div className="grid gap-4 lg:grid-cols-2">
        <div>
          <div className="mb-2 text-[11px] font-black uppercase tracking-widest text-gray-500">Key columns (in order)</div>
          <ul className="space-y-1">{active.map((c) => {
            const on = ds.key.includes(c.id)
            return (
              <li key={c.id}><label className={cn('flex items-center gap-2 rounded-xl border px-3 py-1.5 text-sm', on ? 'border-amber-400 bg-amber-50' : 'border-border')}>
                <input type="checkbox" disabled={!canEdit} checked={on} onChange={(e) => setDs((d) => { d.key = e.target.checked ? [...d.key, c.id] : d.key.filter((k) => k !== c.id) })} />
                <span className="font-mono font-bold">{c.source.column}</span><span className="text-gray-400">↔</span><span className="font-mono font-bold">{c.target.column}</span>
                {on && <span className="ms-auto rounded bg-amber-400 px-1.5 text-[10px] font-black text-amber-950">#{ds.key.indexOf(c.id) + 1}</span>}
              </label></li>
            )
          })}</ul>
          <label className="mt-3 flex items-start gap-2 rounded-xl border border-dashed border-border p-3 text-sm">
            <input type="checkbox" disabled={!canEdit || ds.key.length > 0} checked={!!ds.fallback_fingerprint} onChange={(e) => setDs((d) => { d.fallback_fingerprint = e.target.checked })} className="mt-1" />
            <span><b>No reliable key: match by row fingerprint</b><br /><span className="text-xs text-gray-500">Rows are matched by a hash of all compared columns. Identical rows match; a changed row appears once as missing in each side. Use only when there is truly no key.</span></span>
          </label>
        </div>
        <div>
          <div className="mb-2 flex items-center gap-1 text-[11px] font-black uppercase tracking-widest text-gray-500">Key analysis<InfoTip text="Runs a counting query on that database: use a sample on large tables." /></div>
          <div className="mb-3 flex flex-wrap items-end gap-2">
            <label className="text-xs font-bold text-gray-600">Sample %<Input type="number" min={0.01} max={100} step="any" value={sample} onChange={(e) => setSample(e.target.value)} placeholder="all rows" className="mt-1 h-8 w-28" /></label>
            {(['source', 'target'] as const).map((s) => <Button key={s} size="sm" variant="outline" disabled={!canEdit || !ds.key.length || dirty || analyze.isPending} onClick={() => void run(s)} title={dirty ? 'Save the draft first' : undefined}>Analyze {s}</Button>)}
          </div>
          {(['source', 'target'] as const).map((s) => res[s] && (
            <div key={s} className={cn('mb-2 rounded-xl border p-3 text-sm', res[s].verdict === 'unique' ? 'border-emerald-300 bg-emerald-50' : 'border-red-300 bg-red-50')}>
              <div className="mb-1 flex items-center gap-2"><SideTag side={s} /><b>{res[s].verdict === 'unique' ? 'Unique, no NULLs' : 'Not unique'}</b>{res[s].sampled && <span className="text-[11px] text-gray-500">(sample)</span>}</div>
              <div className="grid grid-cols-3 gap-2 text-xs"><span>Rows <b className="num">{fmtInt(res[s].total)}</b></span><span>NULL keys <b className="num">{fmtInt(res[s].null_keys)}</b> ({(res[s].null_rate * 100).toFixed(2)}%)</span>
                <span>Duplicate rows <b className="num">{fmtInt(res[s].duplicate_rows)}</b> ({(res[s].duplicate_rate * 100).toFixed(2)}%)</span></div>
            </div>
          ))}
        </div>
      </div>
    </Panel>
  )
}

// ---- logical dataset builder ------------------------------------------------------------------------------------------------
function JoinBuilder({ ds, sMeta, tMeta, canEdit, setDs }: { ds: Dataset; sMeta: Snapshot['meta']; tMeta: Snapshot['meta']; canEdit: boolean; setDs: (fn: (d: Dataset) => void) => void }) {
  return (
    <div className="grid gap-3 lg:grid-cols-2">
      {(['source', 'target'] as const).map((side) => <SideJoins key={side} side={side} ref_={ds[side]} meta={side === 'source' ? sMeta : tMeta} canEdit={canEdit}
        onChange={(v) => setDs((d) => { d[side] = v; const n = (s: SideRef) => s.tables.length; d.relation = n(d.source) > 1 && n(d.target) > 1 ? 'N:M' : n(d.source) > 1 ? 'N:1' : n(d.target) > 1 ? '1:N' : '1:1' })} />)}
    </div>
  )
}

function SideJoins({ side, ref_, meta, canEdit, onChange }: { side: 'source' | 'target'; ref_: SideRef; meta: Snapshot['meta']; canEdit: boolean; onChange: (v: SideRef) => void }) {
  const [add, setAdd] = useState('')
  const all = meta.schemas.flatMap((s) => s.tables.map((t) => ({ schema: s.name, table: t.name, t })))
  const cols = (alias: string) => { const t = ref_.tables.find((x) => x.alias === alias); return (all.find((x) => x.schema === t?.schema && x.table === t?.table)?.t.columns ?? []).map((c) => c.name) }
  const addTable = () => {
    const [schema, table] = [add.slice(0, add.indexOf('.')), add.slice(add.indexOf('.') + 1)]
    const alias = `t${ref_.tables.length}`
    const tbl = all.find((x) => x.schema === schema && x.table === table)?.t as Table | undefined
    const first = ref_.tables[0]
    const firstT = all.find((x) => x.schema === first.schema && x.table === first.table)?.t
    // propose ON from a foreign key between the two tables, else from same-named columns
    let on: [string, string, string, string][] = []
    const fk = tbl?.fks.find((f) => f.ref_table === first.table && f.ref_schema === first.schema) ?? firstT?.fks.find((f) => f.ref_table === table && f.ref_schema === schema)
    if (fk) on = fk.ref_table === first.table ? fk.columns.map((c, i) => [first.alias, fk.ref_columns[i], alias, c]) : fk.columns.map((c, i) => [first.alias, c, alias, fk.ref_columns[i]])
    else { const common = (tbl?.columns ?? []).map((c) => c.name).filter((n) => (firstT?.columns ?? []).some((c) => c.name === n)); if (common[0]) on = [[first.alias, common[0], alias, common[0]]] }
    onChange({ tables: [...ref_.tables, { alias, schema, table }], joins: [...ref_.joins, { type: 'inner', left: first.alias, right: alias, on }] })
    setAdd('')
  }
  return (
    <Panel title={<SideTag side={side}>{side} dataset</SideTag>} icon={GitMerge} tone={side === 'source' ? 'from-teal-500 to-sky-500' : 'from-violet-500 to-fuchsia-500'}
     >
      <ol className="space-y-2">
        {ref_.tables.map((t, i) => {
          const j = ref_.joins.find((x) => x.right === t.alias)
          return (
            <li key={t.alias} className="rounded-xl border border-border p-2.5">
              <div className="flex items-center gap-2 text-sm"><span className="rounded bg-muted px-1.5 font-mono text-[11px] font-bold">{t.alias}</span><span className="font-mono font-bold">{t.schema}.{t.table}</span>
                {i > 0 && canEdit && <button type="button" aria-label="Remove table" onClick={() => onChange({ tables: ref_.tables.filter((x) => x.alias !== t.alias), joins: ref_.joins.filter((x) => x.right !== t.alias) })} className="ms-auto rounded p-1 text-gray-400 hover:text-red-600"><Trash2 className="h-3.5 w-3.5" /></button>}</div>
              {j && (
                <div className="mt-2 space-y-1.5 border-t border-border pt-2 text-xs">
                  <label className="flex items-center gap-2 font-bold text-gray-600">Join
                    <select disabled={!canEdit} value={j.type} onChange={(e) => onChange({ ...ref_, joins: ref_.joins.map((x) => (x === j ? { ...x, type: e.target.value as any } : x)) })} className="h-7 rounded-md border border-border bg-surface px-1">
                      <option value="inner">INNER</option><option value="left">LEFT</option><option value="right">RIGHT</option><option value="full">FULL OUTER</option></select></label>
                  {j.on.map((c, k) => (
                    <div key={k} className="flex flex-wrap items-center gap-1 font-mono">
                      <select disabled={!canEdit} value={c[0]} onChange={(e) => onChange({ ...ref_, joins: ref_.joins.map((x) => (x === j ? { ...x, on: x.on.map((y, z) => (z === k ? [e.target.value, y[1], y[2], y[3]] as any : y)) } : x)) })} className="h-7 rounded-md border border-border bg-surface px-1">{ref_.tables.filter((x) => x.alias !== t.alias).map((x) => <option key={x.alias}>{x.alias}</option>)}</select>.
                      <select disabled={!canEdit} value={c[1]} onChange={(e) => onChange({ ...ref_, joins: ref_.joins.map((x) => (x === j ? { ...x, on: x.on.map((y, z) => (z === k ? [y[0], e.target.value, y[2], y[3]] as any : y)) } : x)) })} className="h-7 rounded-md border border-border bg-surface px-1">{cols(c[0]).map((n) => <option key={n}>{n}</option>)}</select>
                      <span>=</span><span className="rounded bg-muted px-1">{t.alias}</span>.
                      <select disabled={!canEdit} value={c[3]} onChange={(e) => onChange({ ...ref_, joins: ref_.joins.map((x) => (x === j ? { ...x, on: x.on.map((y, z) => (z === k ? [y[0], y[1], y[2], e.target.value] as any : y)) } : x)) })} className="h-7 rounded-md border border-border bg-surface px-1">{cols(t.alias).map((n) => <option key={n}>{n}</option>)}</select>
                      {canEdit && <button type="button" aria-label="Remove condition" onClick={() => onChange({ ...ref_, joins: ref_.joins.map((x) => (x === j ? { ...x, on: x.on.filter((_, z) => z !== k) } : x)) })} className="text-gray-400 hover:text-red-600"><X className="h-3 w-3" /></button>}
                    </div>
                  ))}
                  {canEdit && <button type="button" onClick={() => onChange({ ...ref_, joins: ref_.joins.map((x) => (x === j ? { ...x, on: [...x.on, [ref_.tables[0].alias, cols(ref_.tables[0].alias)[0] ?? '', t.alias, cols(t.alias)[0] ?? '']] } : x)) })} className="font-bold text-primary hover:underline"><Plus className="inline h-3 w-3" /> condition</button>}
                </div>
              )}
            </li>
          )
        })}
      </ol>
      {canEdit && ref_.tables.length < 8 && <div className="mt-3 flex gap-2">
        <select value={add} onChange={(e) => setAdd(e.target.value)} aria-label={`Add a ${side} table`} className="h-8 min-w-0 flex-1 rounded-lg border border-border bg-surface px-2 font-mono text-[12px]"><option value="">join another table…</option>{all.map((x) => <option key={`${x.schema}.${x.table}`}>{x.schema}.{x.table}</option>)}</select>
        <Button size="sm" variant="outline" disabled={!add} onClick={addTable}><Plus className="h-3.5 w-3.5" /> Join</Button>
      </div>}
    </Panel>
  )
}

// ---- normalization overrides ------------------------------------------------------------------------------------------------
export const POLICY_FIELDS: { k: string; label: string; help: string; type: 'bool' | 'select' | 'int'; opts?: string[] }[] = [
  { k: 'null_equals_empty', label: 'NULL equals empty string', help: "Treat '' like NULL (Oracle stores '' as NULL)", type: 'bool' },
  { k: 'trim', label: 'Whitespace', help: 'Ignore surrounding spaces in text', type: 'select', opts: ['none', 'right', 'both'] },
  { k: 'case_insensitive', label: 'Ignore letter case', help: 'Compare text case-insensitively', type: 'bool' },
  { k: 'unicode_nfc', label: 'Unicode normalization (NFC)', help: 'é written two ways compares equal', type: 'bool' },
  { k: 'decimal_scale', label: 'Decimal places', help: 'Round decimals half-even to n places (empty = exact)', type: 'int' },
  { k: 'float_digits', label: 'Float significant digits', help: 'For binary floating-point columns only', type: 'int' },
  { k: 'timestamp_precision', label: 'Timestamp precision', help: 'Round timestamps like TIMESTAMP(n) does', type: 'select', opts: ['us', 'ms', 's'] },
  { k: 'verify_identical', label: 'Verify identical rows field by field', help: 'Paranoid: do not trust equal fingerprints alone (slower)', type: 'bool' },
]

export function PolicyEditor({ value, onChange, canEdit, base }: { value: Record<string, any>; onChange: (v: Record<string, any>) => void; canEdit: boolean; base?: Record<string, any> }) {
  return (
    <div className="grid gap-2 md:grid-cols-2">
      {POLICY_FIELDS.map((f) => {
        const v = value[f.k]
        const inherited = v === undefined
        return (
          <div key={f.k} className={cn('flex items-center justify-between gap-3 rounded-xl border px-3 py-2', inherited ? 'border-border' : 'border-primary/50 bg-primary/5')}>
            <div className="min-w-0"><div className="text-sm font-bold text-gray-900">{f.label}</div><div className="text-[11px] text-gray-500">{f.help}{inherited && base ? ` · default: ${String(base[f.k] ?? '—')}` : ''}</div></div>
            {f.type === 'bool' ? <input type="checkbox" disabled={!canEdit} checked={!!(inherited ? base?.[f.k] : v)} onChange={(e) => onChange({ ...value, [f.k]: e.target.checked })} />
              : f.type === 'select' ? <select disabled={!canEdit} value={inherited ? base?.[f.k] ?? '' : v} onChange={(e) => onChange({ ...value, [f.k]: e.target.value })} className="h-8 rounded-lg border border-border bg-surface px-2 text-sm">{f.opts!.map((o) => <option key={o}>{o}</option>)}</select>
                : <input type="number" disabled={!canEdit} value={inherited ? '' : v ?? ''} placeholder={String(base?.[f.k] ?? 'exact')} onChange={(e) => onChange({ ...value, [f.k]: e.target.value === '' ? null : Number(e.target.value) })} className="h-8 w-20 rounded-lg border border-border bg-surface px-2 text-sm" />}
          </div>
        )
      })}
    </div>
  )
}

function PolicyPanel({ ds, canEdit, setDs }: { ds: Dataset; canEdit: boolean; setDs: (fn: (d: Dataset) => void) => void }) {
  return (
    <Panel title={`Normalization — ${ds.name}`} icon={ShieldCheck} tone="from-emerald-500 to-teal-500"
      actions={canEdit && Object.keys(ds.policy ?? {}).length > 0 && <Button size="sm" variant="ghost" onClick={() => setDs((d) => { d.policy = {} })}>Reset</Button>}>
      <PolicyEditor value={ds.policy ?? {}} canEdit={canEdit} onChange={(v) => setDs((d) => { d.policy = v })} />
    </Panel>
  )
}
