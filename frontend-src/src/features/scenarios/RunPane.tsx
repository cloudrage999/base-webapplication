import { promptDialog } from '@/store/confirm'
import { useState } from 'react'
import { useTabPollFn } from '@/lib/tabActive'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import { GitCompare, Play, Repeat, Trash2 } from 'lucide-react'
import { apiFetch } from '@/lib/api'
import { useSessionStore } from '@/store/session'
import { Card, CardContent, SectionPill } from '@/components/ui/card'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Dialog, DialogContent, DialogFooter, DialogHeader } from '@/components/ui/dialog'
import { API, Any, Empty, Kpi, SELECT, StatusBadge, VerdictBadge, n0 } from './shared'
import { Hint } from '@/components/ui/hint'

const STATE_BADGE: Record<string, string> = { stable: 'bg-green-100 text-green-800', flaky: 'bg-red-100 text-red-800', running: 'bg-sky-100 text-sky-800', incomplete: 'bg-slate-100 text-slate-600' }
const fmt = (st?: Any, unit = '') => (st ? `${st.min}–${st.max}${unit} (median ${st.median}${unit})` : '—')

export function RepeatSummary({ sid, group, onCompare }: { sid: number; group: string; onCompare?: (ids: string[]) => void }) {
  const tabPoll = useTabPollFn()
  const q = useQuery({ queryKey: ['scn-repeat', sid, group], queryFn: () => apiFetch<Any>(`${API}/${sid}/repeat/${group}`), refetchInterval: (x) => (x.state.data?.state === 'running' ? tabPoll(1500) : false) })
  const d = q.data
  if (!d) return null
  const ids: string[] = d.runs.filter((r: Any) => r.status === 'done').map((r: Any) => r.id)
  return (
    <div className="mt-2 rounded-lg border border-border bg-surface p-3 text-xs">
      <div className="flex flex-wrap items-center gap-2">
        <span className={`rounded-full px-2 py-0.5 font-bold ${STATE_BADGE[d.state] ?? ''}`}>{d.state === 'running' ? `running ${d.runs.length}/${d.planned ?? '?'}` : d.state}</span>
        <span className="text-gray-600">{ids.length} finished run(s){d.outcomes_identical ? ' · the hub answered identically every time' : ' · answers differed between runs'}</span>
        {ids.length > 1 && onCompare && <Button size="sm" variant="outline" className="ms-auto" onClick={() => onCompare(ids.slice(0, 8))}><GitCompare className="h-3.5 w-3.5" /> Compare these</Button>}
      </div>
      {d.reasons?.length > 0 && <ul className="mt-1 list-disc ps-5 text-red-700">{d.reasons.map((x: string) => <li key={x}>{x}</li>)}</ul>}
      {d.metrics && ids.length > 0 && (
        <div className="mt-2 grid gap-x-6 gap-y-0.5 sm:grid-cols-2">
          <div>latency p50: {fmt(d.metrics.p50_ms, ' ms')}</div><div>latency p99: {fmt(d.metrics.p99_ms, ' ms')}</div>
          <div>receive rate: {fmt(d.metrics.recv_per_s_avg, '/s')}</div><div>duration: {fmt(d.metrics.duration_s, ' s')}</div>
        </div>
      )}
    </div>
  )
}

function Explorer({ runId, cohorts }: { runId: string; cohorts: number }) {
  const [dim, setDim] = useState('qty')
  const [cohort, setCohort] = useState('')
  const q = useQuery({ queryKey: ['scn-explore', runId, dim, cohort], queryFn: () => apiFetch<Any>(`${API}/runs/${runId}/explore?dim=${dim}${cohort ? `&cohort=${cohort}` : ''}`) })
  const d = q.data
  return (
    <div>
      <div className="mb-2 flex flex-wrap items-center gap-2 text-xs">
        Outcome by <select className={SELECT} value={dim} onChange={(e) => setDim(e.target.value)}>{['qty', 'price', 'side', 'otype', 'isin', 'cohort'].map((x) => <option key={x}>{x}</option>)}</select>
        <select className={SELECT} value={cohort} onChange={(e) => setCohort(e.target.value)}><option value="">all cohorts</option>{Array.from({ length: cohorts }, (_, i) => <option key={i} value={i}>cohort {i + 1}</option>)}</select>
      </div>
      {d && d.rows.length > 0 ? (
        <div className="overflow-x-auto"><table className="w-full text-xs">
          <thead><tr className="text-start text-gray-500"><th className="py-1">{dim}</th>{d.columns.map((c: string) => <th key={c} className="px-2 text-end">{c}</th>)}<th className="px-2 text-end">total</th></tr></thead>
          <tbody>{d.rows.map((r: Any) => <tr key={r.label} className="border-t border-border"><td className="py-1 mono-num">{r.label}</td>{r.counts.map((c: number, i: number) => <td key={i} className={`num px-2 text-end ${c ? '' : 'text-gray-300'}`}>{n0(c)}</td>)}<td className="num px-2 text-end font-semibold">{n0(r.total)}</td></tr>)}</tbody>
        </table></div>
      ) : <Empty>No data.</Empty>}
    </div>
  )
}

function OrderBrowser({ runId, cohorts, initial }: { runId: string; cohorts: number; initial?: { diff_class?: string } }) {
  const [state, setState] = useState('')
  const [code, setCode] = useState('')
  const [cohort, setCohort] = useState('')
  const [diffClass, setDiffClass] = useState(initial?.diff_class ?? '')
  const [offset, setOffset] = useState(0)
  const qs = new URLSearchParams({ offset: String(offset), limit: '10' })
  if (state) qs.set('state', state)
  if (code) qs.set('code', code)
  if (cohort) qs.set('cohort', cohort)
  if (diffClass) qs.set('diff_class', diffClass)
  const q = useQuery({ queryKey: ['scn-orders', runId, qs.toString()], queryFn: () => apiFetch<Any>(`${API}/runs/${runId}/orders?${qs}`) })
  const reset = (f: () => void) => { f(); setOffset(0) }
  return (
    <div>
      <div className="mb-2 flex flex-wrap items-center gap-2 text-xs">
        <select className={SELECT} value={state} onChange={(e) => reset(() => setState(e.target.value))}><option value="">any outcome</option>{['accepted', 'rejected', 'filled', 'partial', 'unanswered'].map((s) => <option key={s}>{s}</option>)}</select>
        <Input className="h-9 w-28" placeholder="reject code" value={code} onChange={(e) => reset(() => setCode(e.target.value))} />
        <select className={SELECT} value={cohort} onChange={(e) => reset(() => setCohort(e.target.value))}><option value="">all cohorts</option>{Array.from({ length: cohorts }, (_, i) => <option key={i} value={i}>cohort {i + 1}</option>)}</select>
        {diffClass && <button className="rounded bg-amber-100 px-2 py-1 text-amber-800" onClick={() => reset(() => setDiffClass(''))}>difference class: {diffClass} ✕</button>}
        <span className="ms-auto text-gray-500">{n0(q.data?.total)} orders</span>
        <Button size="sm" variant="outline" disabled={offset === 0} onClick={() => setOffset((o) => Math.max(0, o - 10))}>‹</Button>
        <Button size="sm" variant="outline" disabled={!q.data || offset + 10 >= q.data.total} onClick={() => setOffset((o) => o + 10)}>›</Button>
      </div>
      <div className="space-y-2">
        {(q.data?.orders ?? []).map((o: Any) => (
          <details key={o.position} className="rounded-lg border border-border bg-surface p-2 text-xs">
            <summary className="cursor-pointer">
              <span className="num font-semibold">#{o.position}</span> · cohort {o.cohort + 1} · {o.order.side === 'A' ? 'buy' : 'sell'} {n0(o.order.qty)} {o.order.isin} @ {o.order.price ?? 'mkt'} → <b>{o.state}</b> <span className="text-gray-500">{o.signature}</span>
            </summary>
            <div className="mt-2 space-y-2">
              {o.responses.length === 0 && <div className="text-gray-500">No response captured.</div>}
              {o.responses.map((r: Any, i: number) => (
                <div key={i} className="rounded bg-muted p-2">
                  <div className="font-semibold">{r.type}</div>
                  <div className="mt-1 grid grid-cols-2 gap-x-4 sm:grid-cols-3">{Object.entries(r.fields ?? {}).map(([k, v]) => <div key={k}><span className="text-gray-500">{k}</span> <span className="mono-num">{String(v)}</span></div>)}</div>
                </div>
              ))}
            </div>
          </details>
        ))}
      </div>
    </div>
  )
}

function ApproveDialog({ run, open, onClose }: { run: Any; open: boolean; onClose: () => void }) {
  const qc = useQueryClient()
  const [reason, setReason] = useState('')
  const [ref, setRef] = useState('')
  const [exp, setExp] = useState('')
  const [allowUncert, setAllowUncert] = useState(false)
  const failing = (run.rule_results ?? []).filter((r: Any) => !r.pass)
  const m = useMutation({
    mutationFn: () => apiFetch(`${API}/${run.scenario_id}/baselines`, { method: 'POST', body: {
      run_id: run.id, version: run.version, reason, allow_uncertified: allowUncert,
      known_issue: failing.length ? { reference: ref, expires: exp, rules: failing.map((r: Any) => r.id) } : undefined } }),
    onSuccess: () => { toast.success('Baseline approved'); void qc.invalidateQueries({ queryKey: ['scn-baselines', run.scenario_id] }); void qc.invalidateQueries({ queryKey: ['scn', run.scenario_id] }); onClose() },
    onError: (e) => toast.error((e as Error).message),
  })
  return (
    <Dialog open={open} onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="max-w-lg">
        <DialogHeader>Approve this run as the baseline</DialogHeader>
        <Hint className="mb-3">Future runs of this version are compared against it. Normally a baseline is certified by two identical runs on clean hubs (use “Certify” in the Baseline tab).</Hint>
        <div className="space-y-2 text-sm">
          <Input placeholder="Why is this the correct behaviour? (required)" value={reason} onChange={(e) => setReason(e.target.value)} />
          <label className="flex items-center gap-2 text-xs"><input type="checkbox" checked={allowUncert} onChange={(e) => setAllowUncert(e.target.checked)} /> Approve without certification (single run)</label>
          {failing.length > 0 && (
            <div className="rounded-lg border border-amber-300 bg-amber-50 p-2 text-xs">
              <div className="mb-1 font-semibold text-amber-800">{failing.length} expectation(s) fail in this run. A known issue is required:</div>
              <Input className="mb-1" placeholder="Reference (ticket / defect id)" value={ref} onChange={(e) => setRef(e.target.value)} />
              <Input type="date" value={exp} onChange={(e) => setExp(e.target.value)} />
              <div className="mt-1 text-gray-500">Expires within one year; after that the violation counts as a failure again.</div>
            </div>
          )}
        </div>
        <DialogFooter><Button variant="outline" onClick={onClose}>Cancel</Button><Button disabled={m.isPending || reason.trim().length < 3} onClick={() => m.mutate()}>Approve</Button></DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

export function RunView({ runId }: { runId: string }) {
  const qc = useQueryClient()
  const tabPoll = useTabPollFn()
  const run = useQuery({ queryKey: ['scn-run', runId], queryFn: () => apiFetch<Any>(`${API}/runs/${runId}`), refetchInterval: (q) => (['done', 'error', 'cancelled'].includes(q.state.data?.status) ? false : tabPoll(1500)) })
  const [view, setView] = useState<'summary' | 'explore' | 'orders'>('summary')
  const [approve, setApprove] = useState(false)
  const [ordersInit, setOrdersInit] = useState<{ diff_class?: string }>({})
  const cancel = useMutation({ mutationFn: () => apiFetch(`${API}/runs/${runId}/cancel`, { method: 'POST' }), onSuccess: () => void run.refetch() })
  const re = useMutation({ mutationFn: () => apiFetch(`${API}/runs/${runId}/reanalyze`, { method: 'POST' }), onSuccess: () => { toast.success('Re-analysis started'); void run.refetch() }, onError: (e) => toast.error((e as Error).message) })
  const props = useMutation({ mutationFn: () => apiFetch<Any>(`${API}/runs/${runId}/proposals`), onError: (e) => toast.error((e as Error).message) })
  const addRules = useMutation({
    mutationFn: async (rules: Any[]) => {
      const sc = await apiFetch<Any>(`${API}/${run.data.scenario_id}`)
      const spec = sc.version?.spec ?? {}
      return apiFetch(`${API}/${run.data.scenario_id}/versions`, { method: 'POST', body: { cohorts: (spec.cohorts ?? []).map((_: Any, i: number) => ({ keep_index: i, name: spec.cohorts[i].name })), rules: [...(spec.rules ?? []), ...rules], policy: spec.policy, note: 'expectations from run' } })
    },
    onSuccess: () => { toast.success('Saved as a new version with those expectations'); void qc.invalidateQueries({ queryKey: ['scn'] }) },
    onError: (e) => toast.error((e as Error).message),
  })
  const [ticked, setTicked] = useState<Record<string, boolean>>({})
  const manual = useMutation({
    mutationFn: (b: { cohort: number | null; state: string | null; note?: string }) => apiFetch(`${API}/runs/${runId}/manual`, { method: 'PUT', body: b }),
    onSuccess: () => { void run.refetch(); void qc.invalidateQueries({ queryKey: ['scn-runs'] }) },
    onError: (e) => toast.error((e as Error).message),
  })

  const r = run.data
  if (!r) return <Empty>Loading…</Empty>
  const s = r.summary
  const v = r.verdict
  const running = !['done', 'error', 'cancelled'].includes(r.status)
  const cohortsN = s?.cohorts?.length ?? 0
  const classes: Any[] = v?.comparison?.classes ?? []

  return (
    <Card><CardContent>
      <div className="mb-3 flex flex-wrap items-center gap-2">
        <SectionPill color="pink" className="!mb-0">Run {String(r.id).slice(0, 8)} · v{r.version} · {r.target}</SectionPill>
        <StatusBadge status={r.status} /><VerdictBadge state={r.manual?.run?.state ?? v?.state} />{r.manual?.run && <span className="text-[11px] text-gray-500">set by {r.manual.run.by} (automatic: {v?.state ?? '—'})</span>}
        {r.phase && running && <span className="text-xs text-gray-500">{r.phase}</span>}
        <div className="ms-auto flex gap-2">
          {running && <Button size="sm" variant="danger" onClick={() => cancel.mutate()}>Cancel</Button>}
          {r.status === 'done' && <><Button size="sm" variant="outline" onClick={() => re.mutate()}>Re-analyze</Button><Button size="sm" onClick={() => setApprove(true)}>Approve as baseline</Button></>}
        </div>
      </div>
      {r.error && <div className="mb-3 rounded-lg bg-red-50 p-2 text-xs text-red-700">{r.error}</div>}
      <div className="mb-3 grid grid-cols-2 gap-2 sm:grid-cols-4">
        <Kpi label="Orders" value={n0(r.order_count)} sub={`sent ${n0(r.sent)}`} />
        <Kpi label="Responses" value={n0(r.live?.responses ?? r.responses)} sub={r.expected_total ? `expected ≥ ${n0(r.expected_total)}` : undefined} />
        <Kpi label="Expectations" value={v ? `${v.expectations.total - v.expectations.failed}/${v.expectations.total}` : '—'} tone={v?.expectations.failed ? 'text-st-rejected' : undefined} sub={v?.expectations.waived ? `${v.expectations.waived} waived (known issue)` : undefined} />
        <Kpi label="Differences vs baseline" value={v?.diff_orders === null || v?.diff_orders === undefined ? '—' : n0(v.diff_orders)} tone={v?.differs ? 'text-amber-600' : undefined} />
      </div>
      {r.status === 'done' && (
        <div className="mb-3 flex flex-wrap items-center gap-2 rounded-lg bg-muted/60 p-2 text-xs">
          <span className="font-semibold text-gray-600">Your verdict for this run:</span>
          {(['pass', 'fail', 'review'] as const).map((st) => (
            <Button key={st} size="sm" variant={r.manual?.run?.state === st ? 'default' : 'outline'} disabled={manual.isPending} onClick={() => void promptDialog({ title: `Mark this run as “${st}”`, message: 'Note (optional):', defaultValue: r.manual?.run?.note ?? '' }).then((note) => { if (note !== null) manual.mutate({ cohort: null, state: st, note }) })}>{st}</Button>
          ))}
          {r.manual?.run && <Button size="sm" variant="ghost" onClick={() => manual.mutate({ cohort: null, state: null })}>use the automatic result</Button>}
          {r.manual?.run?.note && <span className="text-gray-500">“{r.manual.run.note}”</span>}
        </div>
      )}
      {v?.environment_note && <div className="mb-3 rounded-lg bg-amber-50 p-2 text-xs text-amber-800">{v.environment_note}</div>}
      {s && (
        <>
          <div className="mb-3 flex gap-1 text-xs">
            {(['summary', 'explore', 'orders'] as const).map((t) => <button key={t} onClick={() => { if (t === 'orders') setOrdersInit({}); setView(t) }} className={`rounded-md px-3 py-1.5 font-semibold ${view === t ? 'bg-gradient-primary text-white' : 'bg-muted text-gray-700'}`}>{t === 'summary' ? 'Summary' : t === 'explore' ? 'Outcome explorer' : 'Orders & responses'}</button>)}
          </div>
          {view === 'explore' && <Explorer runId={runId} cohorts={cohortsN} />}
          {view === 'orders' && <OrderBrowser key={ordersInit.diff_class ?? ''} runId={runId} cohorts={cohortsN} initial={ordersInit} />}
          {view === 'summary' && (
            <div className="space-y-4">
              <div className="grid gap-4 lg:grid-cols-2">
                <div>
                  <div className="mb-1 text-xs font-bold uppercase text-gray-500">Outcomes</div>
                  <table className="w-full text-xs"><tbody>{s.outcomes.map((o: Any, i: number) => <tr key={i} className="border-t border-border"><td className="py-1">{o.state}{o.code ? ` · ${o.code}` : ''}</td><td className="num text-end">{n0(o.count)}</td></tr>)}</tbody></table>
                </div>
                <div>
                  <div className="mb-1 text-xs font-bold uppercase text-gray-500">Response sequences</div>
                  <table className="w-full text-xs"><tbody>{Object.entries(s.signatures).map(([k, c]) => <tr key={k} className="border-t border-border"><td className="mono-num py-1">{k}</td><td className="num text-end">{n0(c as number)}</td></tr>)}</tbody></table>
                </div>
              </div>
              <div>
                <div className="mb-1 text-xs font-bold uppercase text-gray-500">Cohorts</div>
                <table className="w-full text-xs"><thead><tr className="text-start text-gray-500"><th className="py-1">Cohort</th><th className="text-end">Orders</th><th className="text-end">Fills</th><th className="text-end">Filled qty</th><th className="text-end">VWAP</th><th>Outcomes</th></tr></thead>
                  <tbody>{s.cohorts.map((c: Any) => <tr key={c.index} className="border-t border-border"><td className="py-1">{c.index + 1}</td><td className="num text-end">{n0(c.orders)}</td><td className="num text-end">{n0(c.fills)}</td><td className="num text-end">{n0(c.filled_qty)}</td><td className="num text-end">{c.vwap ?? '—'}</td><td>{c.outcomes.map((o: Any) => `${o.state}${o.code ? ' ' + o.code : ''} ${n0(o.count)}`).join(' · ')}</td></tr>)}</tbody></table>
              </div>
              {(v?.cohorts?.length > 1 || r.verdict?.bursts?.length > 0) && (
                <div>
                  <div className="mb-1 text-xs font-bold uppercase text-gray-500">Bursts (each file / send) — status and speed</div>
                  <table className="w-full text-xs"><thead><tr className="text-start text-gray-500"><th className="py-1">Burst</th><th className="text-end">Orders</th><th className="text-end">Responses</th><th className="text-end">p50</th><th className="text-end">p99</th><th className="text-end">Rate</th><th className="text-end">Active</th><th>Checks</th><th>Status</th></tr></thead>
                    <tbody>{(v.cohorts ?? []).filter((c: Any) => c.index !== null).map((c: Any) => {
                      const b = (v.bursts ?? [])[c.index]
                      const man = r.manual?.[String(c.index)]
                      const st = man?.state ?? c.state
                      return (
                        <tr key={c.index} className="border-t border-border">
                          <td className="py-1 font-semibold">{c.name}</td><td className="num text-end">{n0(b?.orders)}</td><td className="num text-end">{b ? `${n0(b.received)}/${n0(b.sent)}` : '—'}</td>
                          <td className="num text-end">{b?.p50_ms != null ? `${b.p50_ms.toFixed(1)} ms` : '—'}</td><td className="num text-end">{b?.p99_ms != null ? `${b.p99_ms.toFixed(1)} ms` : '—'}</td>
                          <td className="num text-end">{b ? `${n0(b.recv_per_s_avg)}/s` : '—'}</td><td className="num text-end">{b ? `${b.duration_s}s` : '—'}</td>
                          <td>{c.rules ? `${c.rules - c.failed}/${c.rules} pass` : <span className="text-gray-400">no checks</span>}</td>
                          <td className="whitespace-nowrap"><span className={`rounded px-1.5 py-0.5 text-[10px] font-bold ${st === 'pass' ? 'bg-green-100 text-green-800' : st === 'fail' ? 'bg-red-100 text-red-800' : st === 'review' ? 'bg-amber-100 text-amber-800' : 'bg-slate-100 text-slate-500'}`}>{st === 'none' ? 'no checks' : st}{man ? ' ✋' : ''}</span>
                            {r.status === 'done' && (['pass', 'fail', 'review'] as const).map((x) => <button key={x} title={`mark this burst ${x}`} className="ms-1 text-[10px] text-gray-400 hover:text-gray-900" onClick={() => manual.mutate({ cohort: c.index, state: x })}>{x[0].toUpperCase()}</button>)}
                            {man && <button className="ms-1 text-[10px] text-gray-400 hover:text-gray-900" title="clear" onClick={() => manual.mutate({ cohort: c.index, state: null })}>✕</button>}</td>
                        </tr>
                      )
                    })}</tbody></table>
                </div>
              )}
              {r.rule_results?.length > 0 && (
                <div>
                  <div className="mb-1 text-xs font-bold uppercase text-gray-500">Expectations</div>
                  {r.rule_results.map((x: Any) => (
                    <div key={x.id} className={`mb-1 rounded-lg border p-2 text-xs ${x.pass ? 'border-green-200 bg-green-50' : 'border-red-200 bg-red-50'}`}>
                      <b>{x.pass ? '✓' : '✗'} {x.layer === 3 ? 'speed' : `L${x.layer}`} {x.label || x.kind}{x.cohort != null ? ` (burst ${x.cohort + 1})` : ''}</b> <span className="text-gray-600">— {x.detail}</span>
                      {!x.pass && x.examples?.length > 0 && <span className="ms-2 text-gray-500">e.g. orders {x.examples.slice(0, 5).join(', ')}</span>}
                    </div>
                  ))}
                </div>
              )}
              {classes.length > 0 && (
                <div>
                  <div className="mb-1 text-xs font-bold uppercase text-gray-500">Differences from the baseline, by class</div>
                  {classes.map((c) => (
                    <div key={c.key} className="mb-1 flex items-center gap-2 rounded-lg border border-amber-200 bg-amber-50 p-2 text-xs">
                      <span className="flex-1">{c.description}</span><span className="num font-semibold">{n0(c.count)}</span>
                      <Button size="sm" variant="outline" onClick={() => { setOrdersInit({ diff_class: c.key }); setView('orders') }}>Show orders</Button>
                    </div>
                  ))}
                </div>
              )}
              {r.status === 'done' && (
                <div>
                  <Button size="sm" variant="outline" onClick={() => props.mutate(undefined, { onSuccess: (d) => setTicked(Object.fromEntries((d.proposals ?? []).map((p: Any) => [p.id, !!p.recommended]))) })}>Suggest expectations from this run</Button>
                  {props.data && (
                    <div className="mt-2 space-y-1">
                      {props.data.proposals.map((p: Any) => (
                        <label key={p.id} className="flex items-start gap-2 text-xs"><input type="checkbox" checked={!!ticked[p.id]} onChange={(e) => setTicked((t) => ({ ...t, [p.id]: e.target.checked }))} /><span>{p.label} <span className="text-gray-500">({p.evidence})</span></span></label>
                      ))}
                      <Button size="sm" disabled={addRules.isPending} onClick={() => addRules.mutate(props.data.proposals.filter((p: Any) => ticked[p.id]).map(({ id: _i, evidence: _e, recommended: _r, ...rule }: Any) => rule))}>Add ticked as expectations (new version)</Button>
                    </div>
                  )}
                </div>
              )}
            </div>
          )}
        </>
      )}
      {approve && <ApproveDialog run={r} open onClose={() => setApprove(false)} />}
    </CardContent></Card>
  )
}
