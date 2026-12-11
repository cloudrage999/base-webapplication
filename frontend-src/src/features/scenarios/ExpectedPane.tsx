import { useEffect, useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import { Database, CheckCircle2, ChevronLeft, ChevronRight, CircleSlash, ListPlus, PenSquare, Save, Undo2, Wand2, XCircle } from 'lucide-react'
import { apiFetch } from '@/lib/api'
import { confirmDialog } from '@/store/confirm'
import { Card, CardContent } from '@/components/ui/card'
import { Button } from '@/components/ui/button'
import { Hint } from '@/components/ui/hint'
import { API, Any, Empty, SELECT, runName } from './shared'
import { TypeRules, type Types } from './TypeRules'
import { OrderEditorDialog } from './OrderEditorDialog'
import { OrderDbDialog } from './OrderDbDialog'
import { ResponseFieldsDialog, type OrderField } from './ResponseFieldsDialog'

type V = 'pass' | 'fail' | null
interface Draft { default: V; cohorts: Record<string, 'pass' | 'fail'>; ranges: [number, number, V][]; types: Types; order_fields: Record<string, OrderField[]>; waits: Record<string, number> }
const EMPTY: Draft = { default: null, cohorts: {}, ranges: [], types: {}, order_fields: {}, waits: {} }
const fromServer = (e: Any): Draft => ({ default: e?.default ?? null, cohorts: e?.cohorts ?? {}, ranges: e?.ranges ?? [], types: e?.types ?? {}, order_fields: e?.order_fields ?? {}, waits: e?.waits ?? {} })

/** Paint positions a..b with v on top of the existing ranges (later wins), keeping the list small. */
function paint(rs: Draft['ranges'], a: number, b: number, v: V): Draft['ranges'] {
  const out: Draft['ranges'] = []
  for (const [x, y, w] of rs) {
    if (y < a || x > b) { out.push([x, y, w]); continue }
    if (x < a) out.push([x, a - 1, w])
    if (y > b) out.push([b + 1, y, w])
  }
  out.push([a, b, v])
  out.sort((p, q) => p[0] - q[0])
  const m: Draft['ranges'] = []
  for (const r of out) { const l = m[m.length - 1]; if (l && l[2] === r[2] && l[1] + 1 === r[0]) l[1] = r[1]; else m.push([...r]) }
  return m
}
const valueAt = (d: Draft, pos: number, cohort: number): V => {
  for (let i = d.ranges.length - 1; i >= 0; i--) if (d.ranges[i][0] <= pos && pos <= d.ranges[i][1]) return d.ranges[i][2]
  return d.cohorts[String(cohort)] ?? d.default
}

function Seg({ value, onChange, disabled }: { value: V; onChange: (v: V) => void; disabled?: boolean }) {
  const o: [V, string, string][] = [[null, 'Not set', 'text-gray-600'], ['pass', 'ACC', 'text-green-700'], ['fail', 'REJ', 'text-red-700']]
  return (
    <div className="inline-flex rounded-lg border border-border bg-muted/50 p-0.5" role="group">
      {o.map(([v, label, tone]) => (
        <button key={label} type="button" disabled={disabled} onClick={() => onChange(v)} aria-pressed={value === v}
          className={`rounded-md px-2.5 py-1 text-xs font-bold transition-colors disabled:opacity-50 ${value === v ? `bg-surface shadow ${tone}` : 'text-gray-500 hover:text-gray-800'}`}>{label}</button>
      ))}
    </div>
  )
}

/** Expected result per order, for scenarios that have no baseline: pass = a 0172 arrives, fail = a 0144/0147 arrives. */
export function ExpectedPane({ sid, runs, canEdit, selectedRun }: { sid: number; runs: Any[]; canEdit: boolean; selectedRun: string | null }) {
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['scn-expected', sid], queryFn: () => apiFetch<Any>(`${API}/${sid}/expected`), refetchOnMount: 'always', staleTime: 0 })
  const [draft, setDraft] = useState<Draft>(EMPTY)
  const [dirty, setDirty] = useState(false)
  useEffect(() => { if (q.data && !dirty) setDraft(fromServer(q.data.expected)) }, [q.data]) // eslint-disable-line react-hooks/exhaustive-deps
  const edit = (f: (d: Draft) => Draft) => { setDraft(f); setDirty(true) }
  const cohorts: Any[] = q.data?.cohorts ?? []
  const total: number = q.data?.orders ?? 0
  const version = q.data?.version

  const save = useMutation({
    mutationFn: () => apiFetch<Any>(`${API}/${sid}/expected`, { method: 'PUT', body: draft }),
    onSuccess: () => { toast.success('Expected results saved: the next runs are judged against them'); setDirty(false); void qc.invalidateQueries({ queryKey: ['scn-expected', sid] }); void qc.invalidateQueries({ queryKey: ['scn-xcheck'] }) },
    onError: (e) => toast.error((e as Error).message),
  })
  const [from, setFrom] = useState<string>(selectedRun ?? '')
  const adopt = useMutation({
    mutationFn: () => apiFetch<Any>(`${API}/${sid}/expected/from-run/${from}`, { method: 'POST' }),
    onSuccess: () => { toast.success('Copied from the run: now change the orders that should behave differently'); setDirty(false); void qc.invalidateQueries({ queryKey: ['scn-expected', sid] }) },
    onError: (e) => toast.error((e as Error).message),
  })
  const done = runs.filter((r) => r.status === 'done' && r.version === version)

  // live check of one run against the draft that is saved
  const [chk, setChk] = useState<string>(selectedRun ?? '')
  const check = useQuery({ queryKey: ['scn-xcheck', chk, q.data?.counts?.pass, q.data?.counts?.fail], enabled: !!chk && !!q.data?.expected, queryFn: () => apiFetch<Any>(`${API}/runs/${chk}/expected-check`) })

  // per-order editor
  const [scope, setScope] = useState('all')
  const [coh, setCoh] = useState(-1)   // -1 = every order, one list
  const [editPos, setEditPos] = useState<number | null>(null)
  const [editOrder, setEditOrder] = useState<number | null>(null)
  const [dbPos, setDbPos] = useState<number | null>(null)
  const dbCount = useMemo(() => { const m: Record<number, number> = {}; for (const e of (q.data?.expected?.db ?? []) as Any[]) if (e.after_order) m[e.after_order] = (m[e.after_order] ?? 0) + 1; return m }, [q.data])
  const [page, setPage] = useState(0)
  const PAGE = 25
  const cohortOf = (pos: number) => { let a = 0; for (let i = 0; i < cohorts.length; i++) { a += Number(cohorts[i].count); if (pos < a) return i } return Math.max(0, cohorts.length - 1) }
  const ords = useQuery({ queryKey: ['scn-xorders', sid, version, coh, page], enabled: version != null && total > 0, queryFn: () => apiFetch<Any>(`${API}/${sid}/versions/${version}/orders?${coh >= 0 ? `cohort=${coh}&` : ''}offset=${page * PAGE}&limit=${PAGE}`) })
  const counts = useMemo(() => {
    let pass = 0, fail = 0
    const sizes = cohorts.map((c) => Number(c.count))
    sizes.forEach((n, i) => { const v = draft.cohorts[String(i)] ?? draft.default; if (v === 'pass') pass += n; else if (v === 'fail') fail += n })
    return { pass, fail }
  }, [draft, cohorts])
  const shown = dirty ? null : q.data?.counts

  if (q.isLoading) return <Card><CardContent><p className="py-6 text-center text-sm text-gray-500">Loading…</p></CardContent></Card>
  if (q.isError) return <Card><CardContent><Empty>Could not load the expected results: {(q.error as Error).message}</Empty></CardContent></Card>
  if (!total) return <Card><CardContent><Empty>{version ? 'The saved version of this scenario holds no orders.' : 'This scenario has no saved version yet: record a session or import a message file to give it orders.'}</Empty></CardContent></Card>
  const ro = !canEdit
  return (
    <div className="space-y-4">
      <Card><CardContent className="space-y-3">
        <div className="flex flex-wrap items-center gap-2">
          <h3 className="text-base font-extrabold">Expected results</h3>
          <span className="ms-auto flex flex-wrap items-center gap-1.5 text-xs font-bold">
            <span className="rounded-full bg-green-100 px-2.5 py-0.5 text-green-800">{(shown?.pass ?? counts.pass).toLocaleString()} pass</span>
            <span className="rounded-full bg-red-100 px-2.5 py-0.5 text-red-800">{(shown?.fail ?? counts.fail).toLocaleString()} fail</span>
            <span className="rounded-full bg-slate-100 px-2.5 py-0.5 text-slate-600">{shown ? shown.unset.toLocaleString() : '…'} not set</span>
          </span>
        </div>
        <div className="flex flex-wrap items-center gap-x-6 gap-y-2 rounded-xl bg-muted/40 p-3">
          <div className="flex flex-wrap items-center gap-2 text-xs font-semibold">Set
            <select className={SELECT} aria-label="Which orders" value={scope} onChange={(e) => setScope(e.target.value)} disabled={ro}>
              <option value="all">all {total.toLocaleString()} orders</option>
              {cohorts.map((c, i) => <option key={i} value={String(i)}>{c.name || `burst ${i + 1}`} · {Number(c.count).toLocaleString()} orders</option>)}
            </select>
            to <Seg disabled={ro} value={scope === 'all' ? draft.default : draft.cohorts[scope] ?? null}
              onChange={(v) => edit((d) => {
                if (scope === 'all') return { ...d, default: v, cohorts: {}, ranges: [] }
                const cs = { ...d.cohorts }; if (v) cs[scope] = v; else delete cs[scope]
                return { ...d, cohorts: cs }
              })} /></div>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Button disabled={ro || !dirty || save.isPending} onClick={() => save.mutate()}><Save className="h-4 w-4" /> Save expected results</Button>
          <Button variant="ghost" disabled={!dirty} onClick={() => { setDirty(false); void q.refetch().then((r) => r.data && setDraft(fromServer(r.data.expected))) }}><Undo2 className="h-4 w-4" /> Undo changes</Button>
          <Button variant="ghost" disabled={ro || (!q.data?.expected && !dirty)} onClick={() => void confirmDialog({ title: 'Clear expected results', message: 'Remove every expectation of this scenario: ACC/REJ marks, order-type rules, expected response fields and expected database values?', confirmLabel: 'Clear', destructive: true }).then((ok) => { if (ok) { setDraft(EMPTY); void apiFetch(`${API}/${sid}/expected`, { method: 'PUT', body: { default: null, cohorts: {}, ranges: [], types: {}, order_fields: {}, db: [] } }).then(() => { setDirty(false); void qc.invalidateQueries({ queryKey: ['scn-expected', sid] }) }) } })}><CircleSlash className="h-4 w-4" /> Clear all</Button>
          {dirty && <span className="text-xs font-semibold text-amber-700">Not saved yet</span>}
        </div>
        <div className="flex flex-wrap items-center gap-2 border-t border-border pt-3">
          <span className="ms-auto flex flex-wrap items-center gap-1.5 text-xs font-semibold">This page
            <Seg disabled={ro} value={null} onChange={(v) => { const ps: Any[] = ords.data?.orders ?? []; if (ps.length) edit((d) => ({ ...d, ranges: ps.reduce((r, o) => paint(r, o.position, o.position, v), d.ranges) })) }} />
            <select className={SELECT} aria-label="Burst" value={coh} onChange={(e) => { setCoh(Number(e.target.value)); setPage(0) }}><option value={-1}>all orders</option>{cohorts.map((c, i) => <option key={i} value={i}>{c.name || `burst ${i + 1}`}</option>)}</select></span>
        </div>
        <div className="overflow-x-auto"><table className="mx-auto w-full text-center text-xs">
          <thead><tr className="bg-gradient-to-r from-primary/15 to-sky-100 text-center text-gray-700"><th className="py-1.5 ps-2 text-center">#</th><th className="text-center">Instrument</th><th className="text-center">Side</th><th className="text-center">Qty</th><th className="text-center">Price</th><th className="text-center">Expected</th><th className="text-center">Wait after (s)</th><th className="text-center">Edit</th></tr></thead>
          <tbody>{(ords.data?.orders ?? []).map((o: Any) => (
            <tr key={o.position} className={`border-t border-border transition-colors ${({ pass: 'bg-green-50', fail: 'bg-red-50' } as Record<string, string>)[valueAt(draft, o.position, coh >= 0 ? coh : cohortOf(o.position)) ?? ''] ?? 'even:bg-muted/30'}`}><td className="num py-1.5">{o.position + 1}</td><td data-no-i18n>{o.isin}</td><td>{o.side}</td><td className="num text-center">{Number(o.qty).toLocaleString()}</td><td className="num text-center">{o.price ?? 'market'}</td>
              <td className="py-1 text-center"><Seg disabled={ro} value={valueAt(draft, o.position, coh >= 0 ? coh : cohortOf(o.position))} onChange={(v) => edit((d) => ({ ...d, ranges: paint(d.ranges, o.position, o.position, v) }))} /></td>
              <td className="text-center"><input type="number" min={0} max={600} step={0.5} disabled={ro} aria-label={`Seconds to wait after order ${o.position + 1}`} placeholder="0" value={draft.waits[String(o.position)] ?? ''} className="h-8 w-20 rounded-lg border border-input bg-surface px-2 text-center text-xs" data-ds="off"
                onChange={(e) => edit((d) => { const w = { ...d.waits }; const n = parseFloat(e.target.value); if (Number.isFinite(n) && n > 0) w[String(o.position)] = Math.min(600, n); else delete w[String(o.position)]; return { ...d, waits: w } })} /></td>
              <td className="whitespace-nowrap text-center"><Button size="sm" variant="ghost" disabled={!canEdit} onClick={() => setEditOrder(o.position)}><PenSquare className="h-3.5 w-3.5" /> Order</Button><Button size="sm" variant={draft.order_fields[String(o.position)]?.length ? 'aqua' : 'ghost'} onClick={() => setEditPos(o.position)}><ListPlus className="h-3.5 w-3.5" /> Response fields{draft.order_fields[String(o.position)]?.length ? ` (${draft.order_fields[String(o.position)].length})` : ''}</Button><Button size="sm" variant={dbCount[o.position + 1] ? 'aqua' : 'ghost'} onClick={() => setDbPos(o.position)}><Database className="h-3.5 w-3.5" /> Database{dbCount[o.position + 1] ? ` (${dbCount[o.position + 1]})` : ''}</Button></td></tr>))}
          </tbody></table></div>
        <div className="flex items-center justify-end gap-2 text-xs">
          <Button size="sm" variant="outline" disabled={page === 0} onClick={() => setPage((p) => p - 1)}><ChevronLeft className="h-3.5 w-3.5" /></Button>
          <span className="num">{page * PAGE + 1}–{Math.min((page + 1) * PAGE, ords.data?.total ?? 0)} of {(ords.data?.total ?? 0).toLocaleString()}</span>
          <Button size="sm" variant="outline" disabled={(page + 1) * PAGE >= (ords.data?.total ?? 0)} onClick={() => setPage((p) => p + 1)}><ChevronRight className="h-3.5 w-3.5" /></Button>
        </div>
      </CardContent></Card>

      {dbPos !== null && <OrderDbDialog open onClose={() => setDbPos(null)} sid={sid} position={dbPos} ro={ro} />}
      {editOrder !== null && <OrderEditorDialog open onClose={() => setEditOrder(null)} sid={sid} position={editOrder} />}
      {editPos !== null && <ResponseFieldsDialog open onClose={() => setEditPos(null)} sid={sid} position={editPos} runId={chk || selectedRun} readOnly={ro} value={draft.order_fields[String(editPos)] ?? []}
        onSave={(v) => edit((d) => { const of = { ...d.order_fields }; if (v.length) of[String(editPos)] = v; else delete of[String(editPos)]; return { ...d, order_fields: of } })} />}

    </div>
  )
}

/** Expected response field values against what the run received: the expected value, the actual one, and the verdict, never mixed. */
function FieldChecks({ fc }: { fc: Any }) {
  return (
    <div className="space-y-2 rounded-xl border border-border p-3">
      <div className={`text-sm font-bold ${fc.mismatched_orders ? 'text-red-700' : 'text-green-700'}`}>Expected response field values: {fc.mismatched_orders ? `${fc.mismatched_orders.toLocaleString()} order(s) differ` : `all ${fc.checked.toLocaleString()} checked values are as expected`}</div>
      <table className="w-full text-xs"><thead><tr className="text-start text-gray-500"><th className="text-start">Order type</th><th className="text-start">Response · field</th><th className="text-start">Expected</th><th className="text-end">Checked</th><th className="text-end">Differ</th><th className="text-start ps-3">First differences (order: actual)</th></tr></thead>
        <tbody>{fc.fields.map((f: Any, i: number) => (
          <tr key={i} className="border-t border-border"><td data-no-i18n>{f.order_type ?? 'single orders'}</td><td data-no-i18n>{f.msg} · {f.field}</td><td className="font-semibold text-sky-700" data-no-i18n>{f.expected}</td><td className="num text-end">{f.checked}</td>
            <td className={`num text-end font-bold ${f.mismatched ? 'text-red-700' : 'text-green-700'}`}>{f.mismatched}</td><td className="ps-3 text-gray-600" data-no-i18n>{f.examples.map((e: Any) => `${e.position + 1}: ${e.actual}`).join(', ')}</td></tr>))}</tbody></table>
    </div>
  )
}
