import { useEffect, useMemo, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Eraser, Search } from 'lucide-react'
import { apiFetch } from '@/lib/api'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Dialog, DialogContent, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { FieldCard, type FieldMeta } from '@/components/ui/FieldCard'
import { cn } from '@/lib/utils'
import { EnumPick, enumFor } from '@/features/orders/OrderParts'
import { API, Any } from './shared'
import { useFieldCatalog } from './TypeRules'

export interface OrderField { msg: string; field: string; value: string }
export interface PickedField { msg: string; field: string; expected: string | null }

const KIND: Record<string, string> = { n: 'numeric', a: 'alphanumeric', p: 'numeric' }
const meta = (g: Any, f: Any): FieldMeta => ({ name: f.name, group: `response ${g}`, offset: f.offset ?? 0, length: f.length ?? 0, type: KIND[f.kind] ?? f.kind ?? 'alphanumeric', description: f.description })

/** Response fields as the same field cards the Orders and Generate-orders tabs use: what the hub sent (grey), what you expect (blue), and a tick or cross between them.
 *  Two uses: one order's expected values (`selectable` off: a field you fill in is checked), or the fields an order type compares (`selectable` on: tick the fields, a value is optional). */
export function FieldsDialog({ open, onClose, title, intro, sid, position, runId, value, readOnly, selectable, msgsHint, onSave }: {
  open: boolean; onClose: () => void; title: string; intro: string; sid: number; position?: number; runId?: string | null; value: PickedField[]; readOnly: boolean; selectable?: boolean; msgsHint?: string[]; onSave: (v: PickedField[]) => void
}) {
  const cat = useFieldCatalog()
  const actual = useQuery({ queryKey: ['scn-order-resp', sid, position, runId], enabled: open && position !== undefined && !!runId, queryFn: () => apiFetch<Any>(`${API}/${sid}/orders/${position}/responses?run=${runId}`), retry: false })
  const [vals, setVals] = useState<Record<string, string | null>>({})        // key -> expected text; presence of the key = picked
  const [msg, setMsg] = useState('')
  const [find, setFind] = useState('')
  const [dt, setDt] = useState(false)
  useEffect(() => { if (open) { setVals(Object.fromEntries(value.map((v) => [`${v.msg}.${v.field}`, v.expected ?? '']))); setFind(''); setDt(false) } }, [open]) // eslint-disable-line react-hooks/exhaustive-deps
  const msgs: string[] = useMemo(() => {
    const seen = (actual.data?.responses ?? []).map((r: Any) => r.msg)
    const all = (cat.data?.messages ?? []).map((m: Any) => m.msg)
    return Array.from(new Set([...seen, ...value.map((v) => v.msg), ...(msgsHint ?? []), ...(seen.length ? [] : all)]))
  }, [actual.data, value, cat.data, msgsHint])
  const cur = msg && msgs.includes(msg) ? msg : msgs[0] ?? '0172'
  const act = new Map<string, string>()
  for (const r of actual.data?.responses ?? []) if (r.msg === cur) for (const f of r.fields) act.set(f.name, f.value)
  const fields: Any[] = (cat.data?.messages ?? []).find((m: Any) => m.msg === cur)?.fields ?? []
  const picked = (k: string) => k in vals && (selectable || (vals[k] ?? '').trim() !== '')
  const rows = fields.filter((f) => (dt || !f.datetime || picked(`${cur}.${f.name}`)) && (!find.trim() || `${f.name} ${f.description}`.toLowerCase().includes(find.trim().toLowerCase())))
  const chosen = Object.keys(vals).filter(picked)
  const setV = (k: string, v: string | null) => setVals((o) => { const n = { ...o }; if (v === null) delete n[k]; else n[k] = v; return n })
  const save = () => { onSave(chosen.map((k) => { const [m, ...f] = k.split('.'); const t = (vals[k] ?? '').trim(); return { msg: m, field: f.join('.'), expected: t === '' ? null : t } })); onClose() }
  return (
    <Dialog open={open} onOpenChange={(o) => { if (!o) onClose() }}>
      <DialogContent className="max-w-4xl">
        <DialogHeader><DialogTitle>{title}</DialogTitle></DialogHeader>
        <p className="text-xs text-gray-600">{intro}</p>
        {actual.isError && <p className="rounded bg-amber-50 p-2 text-xs text-amber-900">{(actual.error as Error).message}</p>}
        <div className="flex flex-wrap items-center gap-2">
          <div className="inline-flex rounded-lg border border-border bg-muted/50 p-0.5" role="group" aria-label="Response">{msgs.map((m) => <button key={m} type="button" aria-pressed={cur === m} onClick={() => setMsg(m)} className={cn('num rounded-md px-2.5 py-1 text-xs font-bold', cur === m ? 'bg-surface text-primary shadow' : 'text-gray-500 hover:text-gray-800')}>{m}<span className="ms-1 font-normal text-gray-400">{(cat.data?.messages ?? []).find((x: Any) => x.msg === m)?.name ?? ''}</span></button>)}</div>
          <div className="relative min-w-[10rem] flex-1"><Search className="pointer-events-none absolute start-2 top-2.5 h-3.5 w-3.5 text-gray-400" /><Input className="h-9 ps-7" placeholder="Find a field" value={find} onChange={(e) => setFind(e.target.value)} /></div>
          <label className="flex items-center gap-1.5 text-xs"><input type="checkbox" checked={dt} onChange={(e) => setDt(e.target.checked)} /> show date &amp; time fields</label>
        </div>
        <div className="grid max-h-[55vh] gap-2 overflow-auto pe-1 sm:grid-cols-2 lg:grid-cols-3">
          {rows.map((f) => {
            const k = `${cur}.${f.name}`, a = act.get(f.name), on = picked(k), v = vals[k] ?? ''
            const ok = on && v.trim() !== '' && a !== undefined ? (v.trim() === a ? '✓' : '≠') : ''
            return (
              <FieldCard key={k} meta={meta(cur, f)} tone={on ? 'emerald' : f.datetime ? 'amber' : 'violet'} title={f.description}>
                {selectable && <label className="mb-1 flex items-center gap-1.5 text-[11px] font-semibold"><input type="checkbox" disabled={readOnly} checked={on} onChange={(e) => setV(k, e.target.checked ? '' : null)} /> compare this field</label>}
                <div className="mb-1 flex items-center gap-1 text-[11px]">
                  <span className="text-gray-500">got</span>
                  {a !== undefined ? <button type="button" disabled={readOnly} title="Use this value as the expected one" onClick={() => setV(k, a)} className="num max-w-[9rem] truncate rounded bg-muted px-1.5 py-0.5 text-gray-700 hover:bg-primary/10" data-no-i18n>{a || '—'}</button> : <span className="text-gray-400">{runId && position !== undefined ? 'not in this response' : '—'}</span>}
                  {ok && <span className={cn('ms-auto font-extrabold', ok === '✓' ? 'text-green-600' : 'text-red-600')} aria-label={ok === '✓' ? 'matches' : 'differs'}>{ok}</span>}
                </div>
                {(() => { const em = enumFor(f.name, f.name); return em && !(readOnly || (selectable && !on)) ? <EnumPick meta={em} value={v} length={f.length ?? 8} onChange={(w) => setV(k, w)} /> : <Input disabled={readOnly || (selectable && !on)} className={cn('h-8 font-semibold text-sky-700', ok === '≠' && 'border-red-400', ok === '✓' && 'border-green-500')} placeholder={selectable ? 'any value' : 'expected'} value={v} aria-label={`Expected ${f.name}`}
                  onChange={(e) => setV(k, e.target.value)} /> })()}
              </FieldCard>)
          })}
          {rows.length === 0 && <p className="col-span-full p-4 text-center text-xs text-gray-500">No field matches.</p>}
        </div>
        <div className="flex items-center gap-2">
          <span className="text-xs text-gray-600">{chosen.length} field{chosen.length === 1 ? '' : 's'} {selectable ? 'selected' : 'with an expected value'}</span>
          <Button variant="ghost" size="sm" disabled={readOnly || !chosen.length} onClick={() => setVals({})}><Eraser className="h-3.5 w-3.5" /> Clear all</Button>
          <span className="ms-auto flex gap-2"><Button variant="outline" onClick={onClose}>Cancel</Button><Button disabled={readOnly} onClick={save}>Use these</Button></span>
        </div>
      </DialogContent>
    </Dialog>
  )
}

/** One order's expected response values (the dialog above in its "fill in to check" form). */
export function ResponseFieldsDialog({ open, onClose, sid, position, runId, value, readOnly, onSave }: {
  open: boolean; onClose: () => void; sid: number; position: number; runId: string | null; value: OrderField[]; readOnly: boolean; onSave: (v: OrderField[]) => void
}) {
  return <FieldsDialog open={open} onClose={onClose} sid={sid} position={position} runId={runId} readOnly={readOnly}
    title={`Response fields · order ${position + 1}`} intro={`Type the value you expect in a field of the response to this order; only the fields you fill in are checked, and they win over the order-type rules. ${runId ? 'The grey value is what the chosen run really received: click it to expect the same.' : 'Pick a run in “Did a run behave as expected?” to see what the hub really sent.'}`}
    value={value.map((v) => ({ msg: v.msg, field: v.field, expected: v.value }))} onSave={(v) => onSave(v.filter((x) => x.expected).map((x) => ({ msg: x.msg, field: x.field, value: x.expected as string })))} />
}
