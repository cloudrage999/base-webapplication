import { useEffect, useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import { Plus, Save, Trash2, Upload, Wand2 } from 'lucide-react'
import { apiFetch } from '@/lib/api'
import { Card, CardContent, SectionPill } from '@/components/ui/card'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { API, Any, Empty, SELECT, linesToOrders, n0 } from './shared'
import { useScenarioCtx } from './scenarioCtx'
import { useTabsStore } from '@/store/tabs'
import { Hint } from '@/components/ui/hint'

const STATES = ['accepted', 'rejected', 'filled', 'partial', 'unanswered']
const RULE_KINDS = ['state', 'count', 'signature', 'echo', 'fill_qty', 'fill_price', 'aggregate', 'perf']
const PERF_METRICS: [string, string][] = [['p50_ms', 'latency p50 (ms)'], ['p99_ms', 'latency p99, worst second (ms)'], ['max_ms', 'latency max (ms)'], ['mean_ms', 'latency mean (ms)'],
  ['recv_per_s_avg', 'receive rate avg (/s)'], ['recv_per_s_peak', 'receive rate peak (/s)'], ['send_per_s_avg', 'send rate avg (/s)'], ['send_per_s_peak', 'send rate peak (/s)'],
  ['rejected_pct', 'rejected share (%)'], ['duration_s', 'time first send → last response (s)'], ['unanswered', 'orders without a response']]
const POLICY_MODES = ['exact', 'ignore', 'pattern', 'relational']

function RuleRow({ r, cohorts, onChange, onDelete }: { r: Any; cohorts: Any[]; onChange: (r: Any) => void; onDelete: () => void }) {
  const set = (p: Any) => onChange({ ...r, ...p })
  const num = (k: string, w = 'w-20') => (
    <Input className={`h-8 ${w}`} type="number" value={r[k] ?? ''} onChange={(e) => set({ [k]: e.target.value === '' ? undefined : Number(e.target.value) })} />
  )
  return (
    <div className="flex flex-wrap items-center gap-2 rounded-lg border border-border bg-surface p-2 text-xs">
      <select className={SELECT} value={r.kind} onChange={(e) => set(e.target.value === 'perf' ? { kind: 'perf', metric: 'p99_ms', op: '<=', value: 250 } : { kind: e.target.value })}>
        {RULE_KINDS.map((k) => <option key={k}>{k}</option>)}
      </select>
      <select className={SELECT} value={r.cohort ?? ''} onChange={(e) => set({ cohort: e.target.value === '' ? undefined : Number(e.target.value) })}>
        <option value="">{r.kind === 'perf' ? 'whole run' : 'all cohorts'}</option>
        {cohorts.map((c, i) => <option key={i} value={i}>{c.name || `cohort ${i + 1}`}</option>)}
      </select>
      {(r.kind === 'state' || r.kind === 'count') && (
        <select className={SELECT} value={r.state ?? 'accepted'} onChange={(e) => set({ state: e.target.value })}>
          {STATES.map((s) => <option key={s}>{s}</option>)}
        </select>
      )}
      {(r.kind === 'state' || r.kind === 'count') && r.state === 'rejected' && (
        <Input className="h-8 w-24" placeholder="code" value={r.code ?? ''} onChange={(e) => set({ code: e.target.value })} />
      )}
      {r.kind === 'state' && <>min % {num('min_pct')} max % {num('max_pct')}</>}
      {r.kind === 'count' && <>exactly {num('count')}</>}
      {r.kind === 'signature' && <>
        <Input className="h-8 w-44" placeholder="0172>0105" value={r.signature ?? ''} onChange={(e) => set({ signature: e.target.value })} /> min % {num('min_pct')}
      </>}
      {r.kind === 'echo' && <Input className="h-8 w-44" value={(r.fields ?? ['qty', 'side', 'isin']).join(',')} onChange={(e) => set({ fields: e.target.value.split(',').map((x: string) => x.trim()).filter(Boolean) })} />}
      {r.kind === 'fill_qty' && <label className="flex items-center gap-1"><input type="checkbox" checked={!!r.require_full} onChange={(e) => set({ require_full: e.target.checked })} /> must fill fully</label>}
      {r.kind === 'perf' && <>
        <select className={SELECT} value={r.metric ?? 'p99_ms'} onChange={(e) => set({ metric: e.target.value })}>{PERF_METRICS.map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select>
        <select className={SELECT} value={r.op ?? '<='} onChange={(e) => set({ op: e.target.value })}><option>&lt;=</option><option>&gt;=</option></select>
        {num('value', 'w-28')}
      </>}
      {r.kind === 'aggregate' && <>
        <select className={SELECT} value={r.metric ?? 'fills'} onChange={(e) => set({ metric: e.target.value })}>
          <option>fills</option><option>filled_qty</option><option>vwap</option>
        </select>
        <select className={SELECT} value={r.op ?? '=='} onChange={(e) => set({ op: e.target.value })}><option>==</option><option>&gt;=</option><option>&lt;=</option></select>
        {num('value', 'w-28')}
      </>}
      <Input className="h-8 min-w-[10rem] flex-1" placeholder="label" value={r.label ?? ''} onChange={(e) => set({ label: e.target.value })} />
      <button className="text-gray-400 hover:text-red-600" onClick={onDelete} title="Remove"><Trash2 className="h-4 w-4" /></button>
    </div>
  )
}

export function DesignPane({ sid, onRunsTab }: { sid: number; onRunsTab: () => void }) {
  const qc = useQueryClient()
  const sc = useQuery({ queryKey: ['scn', sid], queryFn: () => apiFetch<Any>(`${API}/${sid}`) })
  const [cohorts, setCohorts] = useState<Any[]>([])
  const [allCoh, setAllCoh] = useState(false)
  const [rules, setRules] = useState<Any[]>([])
  const [policy, setPolicy] = useState<Record<string, Any>>({})
  const [note, setNote] = useState('')
  const [dirty, setDirty] = useState(false)
  const [peek, setPeek] = useState<{ ci: number; rows: Any[]; total: number } | null>(null)
  const fileRef = useRef<HTMLInputElement>(null)
  const ctx = useScenarioCtx()
  const setTab = useTabsStore((s) => s.setActiveTab)

  const can = !!sc.data?.can_edit
  useEffect(() => {
    const v = sc.data?.version
    if (!sc.data) return
    const d = sc.data.draft
    const spec = v?.spec ?? { cohorts: [], rules: [], policy: {} }
    setCohorts((d?.cohorts ?? spec.cohorts ?? []).map((c: Any, i: number) => ({ ...c, keep_index: c.keep_index ?? (d ? undefined : i) })))
    setRules(d?.rules ?? spec.rules ?? [])
    setPolicy(d?.policy ?? spec.policy ?? {})
    setDirty(!!d)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sc.data?.id, sc.data?.current_version])

  // Draft autosave (rules + policy + cohort names) so a closed tab loses nothing.
  useEffect(() => {
    if (!dirty || !can) return
    const t = setTimeout(() => { void apiFetch(`${API}/${sid}/draft`, { method: 'PUT', body: { cohorts: cohorts.map((c) => ({ name: c.name, keep_index: c.keep_index })), rules, policy } }).catch(() => undefined) }, 1500)
    return () => clearTimeout(t)
  }, [dirty, cohorts, rules, policy, sid, can])

  const save = useMutation({
    mutationFn: (extra?: Any[]) => apiFetch<Any>(`${API}/${sid}/versions`, {
      method: 'POST',
      body: {
        cohorts: [
          ...cohorts.filter((c) => c.keep_index !== undefined).map((c) => ({ keep_index: c.keep_index, name: c.name })),
          ...cohorts.filter((c) => c.keep_index === undefined && c.messages).map((c) => ({ name: c.name, messages: c.messages, source: c.source ?? 'file', recipe: c.recipe, seed: c.seed })),
          ...(extra ?? []),
        ],
        rules, policy, note,
      },
    }),
    onSuccess: (r) => { toast.success(`Saved as version ${r.version?.version ?? ''}`); setNote(''); setDirty(false); void qc.invalidateQueries({ queryKey: ['scn', sid] }); void qc.invalidateQueries({ queryKey: ['scn-list'] }); void qc.invalidateQueries({ queryKey: ['scn-expected'] }); void qc.invalidateQueries({ queryKey: ['scn-details'] }) },
    onError: (e) => toast.error((e as Error).message),
  })

  const markDirty = <T,>(fn: (v: T) => void) => (v: T) => { fn(v); setDirty(true) }

  const onFile = async (f: File | undefined) => {
    if (!f) return
    const orders = linesToOrders(await f.text())
    if (!orders.length) return toast.error('No order lines found in that file')
    setCohorts((c) => [...c, { name: f.name.replace(/\.[^.]+$/, ''), count: orders.length, messages: orders, source: 'file' }])
    setDirty(true)
    toast.success(`${orders.length.toLocaleString()} orders added — save to freeze them`)
  }

  const look = async (ci: number) => {
    const c = cohorts[ci]
    if (c.keep_index === undefined) return toast.info('Save first to browse frozen orders')
    const r = await apiFetch<Any>(`${API}/${sid}/versions/${sc.data.current_version}/orders?cohort=${c.keep_index}&limit=20`)
    setPeek({ ci, rows: r.orders, total: r.total })
  }

  if (sc.isLoading) return <Empty>Loading…</Empty>
  const curVersion = sc.data?.current_version ?? 0

  return (
    <div className="space-y-4">
      <Card><CardContent>
        <SectionPill color="indigo">Cohorts — groups of orders designed to probe one behaviour</SectionPill>
        <Hint className="mb-2">Only 0001 orders. Orders are frozen into each version, so every run sends exactly the same bytes. Version {curVersion || '—'}.</Hint>
        {cohorts.length === 0 && <Empty>No cohorts yet. Generate orders in the Generate Orders tab (scenario mode), load a file, or promote orders from the Orders tab.</Empty>}
        <div className="space-y-2">
          {cohorts.map((c, i) => (!allCoh && i >= 12 ? null : (
            <div key={i} className="flex flex-wrap items-center gap-2 rounded-lg border border-border bg-surface p-2 text-sm">
              <span className="w-6 text-center text-xs text-gray-400">{i + 1}</span>
              <Input className="h-8 w-56" disabled={!can} value={c.name ?? ''} placeholder="Cohort name" onChange={(e) => markDirty(() => setCohorts((cs) => cs.map((x, j) => (j === i ? { ...x, name: e.target.value } : x))))(null)} />
              <span className="num text-xs text-gray-600">{n0(c.count ?? c.messages?.length)} orders</span>
              {c.source && <span className="rounded bg-muted px-1.5 py-0.5 text-[11px] text-gray-600">{c.source}</span>}
              {c.messages && <span className="text-[11px] text-amber-600">unsaved</span>}
              <div className="ms-auto flex gap-1">
                <Button size="sm" variant="ghost" onClick={() => void look(i)}>Browse</Button>
                {can && <button className="px-1 text-gray-400 hover:text-red-600" onClick={() => { setCohorts((cs) => cs.filter((_, j) => j !== i)); setDirty(true) }}><Trash2 className="h-4 w-4" /></button>}
              </div>
            </div>
          )))}
          {cohorts.length > 12 && <button type="button" className="w-full rounded-lg border border-dashed border-border py-1.5 text-xs font-bold text-primary hover:bg-primary/5" onClick={() => setAllCoh((v) => !v)}>{allCoh ? 'Show the first 12 only' : `Show all ${cohorts.length} bursts`}</button>}
        </div>
        {peek && (
          <div className="mt-3 overflow-x-auto rounded-lg border border-border">
            <table className="w-full text-xs">
              <thead><tr className="bg-muted text-start"><th className="px-2 py-1">#</th><th>ISIN</th><th>Side</th><th>Qty</th><th>Type</th><th>Price</th></tr></thead>
              <tbody>{peek.rows.map((o) => <tr key={o.position} className="border-t border-border"><td className="px-2 py-1">{o.position}</td><td className="mono-num">{o.isin}</td><td>{o.side}</td><td className="num">{o.qty}</td><td>{o.otype}</td><td className="num">{o.price ?? '—'}</td></tr>)}</tbody>
            </table>
            <div className="px-2 py-1 text-[11px] text-gray-500">First {peek.rows.length} of {n0(peek.total)} orders.</div>
          </div>
        )}
        {can && (
          <div className="mt-3 flex flex-wrap gap-2">
            <Button size="sm" variant="outline" onClick={() => { ctx.set(sid, sc.data.name); setTab('generateOrders') }}><Wand2 className="h-3.5 w-3.5" /> Add generated cohort…</Button>
            <Button size="sm" variant="outline" onClick={() => fileRef.current?.click()}><Upload className="h-3.5 w-3.5" /> Add cohort from file</Button>
            <input ref={fileRef} type="file" className="hidden" accept=".txt,.csv,text/plain" onChange={(e) => { void onFile(e.target.files?.[0]); e.target.value = '' }} />
          </div>
        )}
      </CardContent></Card>

      <Card><CardContent>
        <SectionPill color="teal">Expectations (what the hub answers · response content · speed per burst)</SectionPill>
        <div className="space-y-2">
          {rules.map((r, i) => <RuleRow key={i} r={r} cohorts={cohorts} onChange={(nr) => { setRules((rs) => rs.map((x, j) => (j === i ? nr : x))); setDirty(true) }} onDelete={() => { setRules((rs) => rs.filter((_, j) => j !== i)); setDirty(true) }} />)}
          {rules.length === 0 && <Empty>No expectations yet — run the scenario once, then use “Suggest expectations” from the run.</Empty>}
        </div>
        {can && <Button size="sm" variant="outline" className="mt-2" onClick={() => { setRules((rs) => [...rs, { kind: 'state', state: 'accepted', min_pct: 100, max_pct: 100 }]); setDirty(true) }}><Plus className="h-3.5 w-3.5" /> Add expectation</Button>}
      </CardContent></Card>

      <Card><CardContent>
        <SectionPill color="pink">Field comparison policy</SectionPill>
        <Hint className="mb-2">How each response field takes part when a run is compared with a baseline. Dates and times are ignored by default; everything else is compared exactly.</Hint>
        <div className="space-y-1">
          {Object.entries(policy).map(([k, v]) => (
            <div key={k} className="flex flex-wrap items-center gap-2 text-xs">
              <span className="mono-num w-56">{k}</span>
              <select className={SELECT} disabled={!can} value={v.mode} onChange={(e) => { setPolicy((p) => ({ ...p, [k]: { ...v, mode: e.target.value } })); setDirty(true) }}>{POLICY_MODES.map((m) => <option key={m}>{m}</option>)}</select>
              {v.mode === 'pattern' && <Input className="h-8 w-64" value={v.pattern ?? ''} placeholder="regex" onChange={(e) => { setPolicy((p) => ({ ...p, [k]: { ...v, pattern: e.target.value } })); setDirty(true) }} />}
              {can && <button className="text-gray-400 hover:text-red-600" onClick={() => { setPolicy((p) => { const { [k]: _x, ...rest } = p; return rest }); setDirty(true) }}><Trash2 className="h-3.5 w-3.5" /></button>}
            </div>
          ))}
        </div>
        {can && <PolicyAdd onAdd={(k) => { setPolicy((p) => ({ ...p, [k]: { mode: 'ignore' } })); setDirty(true) }} />}
      </CardContent></Card>

      {can && (
        <div className="flex flex-wrap items-center gap-2">
          <Input className="h-9 w-72" placeholder="Version note (what changed and why)" value={note} onChange={(e) => setNote(e.target.value)} />
          <Button disabled={save.isPending || cohorts.length === 0} onClick={() => save.mutate(undefined)}><Save className="h-4 w-4" /> Save as new version</Button>
          {dirty && <span className="text-xs text-amber-600">unsaved changes (draft kept)</span>}
          {!dirty && curVersion > 0 && <Button variant="outline" onClick={onRunsTab}>Go to runs →</Button>}
        </div>
      )}
    </div>
  )
}

function PolicyAdd({ onAdd }: { onAdd: (k: string) => void }) {
  const [v, setV] = useState('')
  return (
    <div className="mt-2 flex gap-2">
      <Input className="h-8 w-64" placeholder="field or 0172.field (e.g. 0172.NSeqOM)" value={v} onChange={(e) => setV(e.target.value)} />
      <Button size="sm" variant="outline" disabled={!v.trim()} onClick={() => { onAdd(v.trim()); setV('') }}>Add field rule</Button>
    </div>
  )
}
