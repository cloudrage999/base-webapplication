import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Check, ChevronLeft, ChevronRight, X } from 'lucide-react'
import { apiFetch } from '@/lib/api'
import { Card, CardContent } from '@/components/ui/card'
import { Hint } from '@/components/ui/hint'
import { cn } from '@/lib/utils'
import { API, Any, Empty, SELECT } from './shared'
import { RUN_COLORS } from './ComparePane'

const PAGE = 40
const EXP_TONE: Record<string, string> = { pass: 'bg-emerald-100 text-emerald-800', fail: 'bg-rose-100 text-rose-800', none: 'bg-muted text-gray-500' }

/** The orders of the chosen runs one under another: what the person expected (pass = 0172, fail = 0144 / 0147) and what each run really got. */
export function OrdersSideBySide({ sid, runIds }: { sid: number; runIds: string[] }) {
  const [only, setOnly] = useState<'judged' | 'all' | 'diff' | 'bad'>('judged')
  const [coh, setCoh] = useState<string>('')
  const [page, setPage] = useState(0)
  const ids = runIds.slice(0, 6)
  const key = ids.join(',')
  const q = useQuery({
    queryKey: ['scn-outcomes', sid, key, only, coh, page], enabled: ids.length > 0, placeholderData: (p) => p,
    queryFn: () => apiFetch<Any>(`${API}/${sid}/outcomes?runs=${key}&only=${only}${coh !== '' ? `&cohort=${coh}` : ''}&offset=${page * PAGE}&limit=${PAGE}`),
  })
  const d = q.data
  const pages = d ? Math.max(1, Math.ceil(d.total / PAGE)) : 1
  return (
    <Card><CardContent className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <h3 className="text-base font-extrabold">Order by order</h3>
        <div className="ms-auto flex flex-wrap items-center gap-2 text-xs">
          <div className="inline-flex rounded-xl border border-border bg-muted/50 p-0.5" role="group" aria-label="Which orders">
            {([['judged', 'With an expectation'], ['bad', 'Not as expected'], ['diff', 'Differences'], ['all', 'All orders']] as const).map(([k, l]) => <button key={k} type="button" aria-pressed={only === k} onClick={() => { setOnly(k); setPage(0) }} className={cn('rounded-lg px-2.5 py-1 font-bold', only === k ? 'bg-surface text-primary shadow' : 'text-gray-600 hover:text-gray-900')}>{l}</button>)}
          </div>
          {d?.cohorts?.length > 1 && <select className={cn(SELECT, 'h-8 text-xs')} aria-label="Burst" value={coh} onChange={(e) => { setCoh(e.target.value); setPage(0) }}><option value="">all bursts</option>{d.cohorts.map((c: Any) => <option key={c.index} value={c.index}>{c.name || `burst ${c.index + 1}`}</option>)}</select>}
        </div>
      </div>
      {q.isError ? <Empty>{(q.error as Error).message}</Empty> : !d ? <Empty>Loading…</Empty> : (
        <>
          <div className="flex flex-wrap gap-2 text-[11px]">
            {d.runs.map((r: Any, i: number) => (
              <span key={r.run_id} className="inline-flex max-w-full items-center gap-1.5 rounded-lg border px-2 py-1" style={{ borderColor: RUN_COLORS[i % RUN_COLORS.length] }} title={`${r.name || r.run_id}${r.hub ? ` · ${r.hub}` : ''}`}>
                <b className="truncate" data-no-i18n>{r.name || r.run_id.slice(0, 8)}</b>
                {r.judged ? <><span className="font-bold text-emerald-700">{`${r.as_expected} as expected`}</span>{r.not_as_expected > 0 && <span className="font-bold text-rose-700">{`${r.not_as_expected} not as expected`}</span>}<span className="text-gray-500">{`of ${r.judged}`}</span></> : <span className="text-gray-500">{r.accepted} accepted · {r.rejected} rejected · {r.silent} silent</span>}
              </span>))}
            {!d.runs.some((r: Any) => r.judged) && <span className="text-gray-500">No expectation is set.</span>}
          </div>
          {d.total === 0 ? <Empty>{only === 'all' ? 'The scenario has no orders.' : only === 'judged' ? 'No order carries an expectation.' : 'Nothing differs: every order behaved as expected and the runs agree.'}</Empty> : (
            <div className="overflow-x-auto">
              <table className="w-full min-w-[34rem] text-xs">
                <thead><tr className="text-start text-gray-500"><th className="py-1 text-start">#</th><th className="text-start">Burst</th><th className="text-start">Order</th><th className="text-start">Expected</th>
                  {d.runs.map((r: Any, i: number) => <th key={r.run_id} className="text-start" style={{ color: RUN_COLORS[i % RUN_COLORS.length] }}><span className="block max-w-[10rem] truncate" title={r.name || r.run_id} data-no-i18n>{r.name || r.run_id.slice(0, 8)}</span></th>)}</tr></thead>
                <tbody>{d.orders.map((o: Any) => (
                  <tr key={o.position} className={cn('border-t border-border', o.runs_differ && 'bg-amber-50/60')}>
                    <td className="num py-1">{o.position + 1}</td>
                    <td className="max-w-[7rem] truncate" data-no-i18n>{d.cohorts.find((c: Any) => c.index === o.cohort)?.name || `burst ${o.cohort + 1}`}{o.order_type && <span className="num ms-1 rounded bg-primary/10 px-1 text-[10px] font-bold text-primary">{o.order_type}</span>}</td>
                    <td className="num whitespace-nowrap" data-no-i18n>{o.order.isin} {o.order.side} {o.order.qty} {o.order.otype}{o.order.price != null ? ` @ ${o.order.price}` : ''}
                      {(o.request ?? []).length > 0 && <details className="mt-0.5 font-sans"><summary className="cursor-pointer text-[10px] text-primary">Order fields</summary>
                        <dl className="mt-0.5 grid grid-cols-[auto_1fr] gap-x-2 text-[10px]">{(o.request as Any[]).map((x) => <div key={x.name} className="contents"><dt className="text-gray-500">{x.name}</dt><dd className="font-semibold text-gray-800">{x.value}</dd></div>)}</dl></details>}</td>
                    <td><span className={cn('rounded-full px-2 py-0.5 font-bold', EXP_TONE[o.expected])}>{o.expected === 'none' ? '—' : o.expected === 'pass' ? 'ACC' : 'REJ'}</span>
                      {(o.cells[0]?.fields ?? []).filter((f: Any) => f.expected != null).map((f: Any) => <div key={`${f.msg}.${f.field}`} className="mt-0.5 text-[10px]" data-no-i18n><span className="text-gray-500">{f.field}</span> = <b>{f.expected}</b></div>)}
                      {(o.cells[0]?.db ?? []).map((x: Any, k: number) => <div key={k} className="mt-0.5 text-[10px]" data-no-i18n><span className="text-gray-500">{x.label || `${x.table}.${x.column}${x.key ? ` [${x.key}]` : ''}`}</span> = <b>{x.expected}</b></div>)}</td>
                    {o.cells.map((c: Any, i: number) => (
                      <td key={i}><span className={cn('inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 font-semibold', c.match === false ? 'bg-rose-100 text-rose-800' : c.match ? 'bg-emerald-50 text-emerald-800' : 'bg-muted text-gray-700')} title={`state: ${c.state}`}>
                        {c.match === false ? <X className="h-3 w-3" /> : c.match ? <Check className="h-3 w-3" /> : null}{c.kind}{c.code ? ` ${String(c.code).padStart(4, '0')}` : ''}</span>
                        {(c.fields ?? []).map((f: Any) => (
                          <div key={`${f.msg}.${f.field}`} className="mt-0.5 flex flex-wrap items-center gap-x-1 text-[10px]" data-no-i18n title={`${f.msg} · ${f.field}`}>
                            <span className="text-gray-500">{f.field}</span><b className={cn(f.ok === false ? 'text-rose-700' : 'text-gray-800')}>{f.actual ?? 'none'}</b>
                            {f.expected != null && <span className={f.ok ? 'text-emerald-700' : 'text-rose-700'}>{f.ok ? '✓' : '✗'}</span>}</div>))}
                        {(c.db ?? []).map((x: Any, k: number) => (
                          <div key={`db${k}`} className="mt-0.5 flex flex-wrap items-center gap-x-1 text-[10px]" data-no-i18n>
                            <span className="text-gray-500">{x.label || `${x.table}.${x.column}`}</span><b className={cn(x.ok ? 'text-gray-800' : 'text-rose-700')}>{x.actual}</b>
                            <span className={x.ok ? 'text-emerald-700' : 'text-rose-700'}>{x.ok ? '✓' : '✗'}</span></div>))}</td>))}
                  </tr>))}</tbody>
              </table>
            </div>)}
          <div className="flex items-center justify-between text-xs text-gray-600">
            <span>{d.total.toLocaleString()} order{d.total === 1 ? '' : 's'} shown of {d.orders_total.toLocaleString()}{d.flagged ? ` · ${d.flagged.toLocaleString()} differ or missed` : ''}. The report lists them all with more detail.</span>
            <span className="flex items-center gap-1"><button type="button" aria-label="Previous page" disabled={page === 0} onClick={() => setPage(page - 1)} className="rounded p-1 hover:bg-muted disabled:opacity-30"><ChevronLeft className="h-4 w-4 rtl:rotate-180" /></button><span className="num">{page + 1}/{pages}</span><button type="button" aria-label="Next page" disabled={page + 1 >= pages} onClick={() => setPage(page + 1)} className="rounded p-1 hover:bg-muted disabled:opacity-30"><ChevronRight className="h-4 w-4 rtl:rotate-180" /></button></span>
          </div>
        </>)}
    </CardContent></Card>
  )
}
