import { useMemo, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { ListPlus, X } from 'lucide-react'
import { apiFetch } from '@/lib/api'
import { Card, CardContent } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Button } from '@/components/ui/button'
import { Hint } from '@/components/ui/hint'
import { cn } from '@/lib/utils'
import { API, Any } from './shared'
import { FieldsDialog } from './ResponseFieldsDialog'

export interface CmpField { msg: string; field: string; expected: string | null }
export interface TypeCfg { outcome: 'pass' | 'fail' | null; accept: string[]; reject: string[]; compare: { mode: 'all' | 'selected'; fields: CmpField[] } }
export type Types = Record<string, TypeCfg>
export const blankType = (): TypeCfg => ({ outcome: null, accept: [], reject: [], compare: { mode: 'all', fields: [] } })

/** The catalogue of response fields (name, meaning, whether it is a date or a time) shared by the rules and the per-order editor. */
export function useFieldCatalog() {
  return useQuery({ queryKey: ['scn-response-fields'], staleTime: 600_000, queryFn: () => apiFetch<Any>(`${API}/response-fields`) })
}

export function Choice<T extends string | null>({ value, options, onChange, disabled, label }: { value: T; options: [T, string, string?][]; onChange: (v: T) => void; disabled?: boolean; label?: string }) {
  return (
    <div className="inline-flex rounded-lg border border-border bg-muted/50 p-0.5" role="group" aria-label={label}>
      {options.map(([v, text, tone]) => (
        <button key={String(v)} type="button" disabled={disabled} onClick={() => onChange(v)} aria-pressed={value === v}
          className={cn('rounded-md px-2.5 py-1 text-xs font-bold transition-colors disabled:opacity-50', value === v ? `bg-surface shadow ${tone ?? 'text-primary'}` : 'text-gray-500 hover:text-gray-800')}>{text}</button>
      ))}
    </div>
  )
}

const codes = (t: string) => t.split(/[\s,;]+/).map((x) => x.trim()).filter(Boolean)

function OneType({ sid, rt, name, cfg, orders, ro, cat, onChange }: { sid: number; rt: string; name: string; cfg: TypeCfg; orders: number; ro: boolean; cat: Any; onChange: (c: TypeCfg) => void }) {
  const [pick, setPick] = useState(false)
  const [acc, setAcc] = useState(cfg.accept.join(', '))
  const [rej, setRej] = useState(cfg.reject.join(', '))
  const meta = useMemo(() => {
    const m = new Map<string, Any>()
    for (const g of cat?.messages ?? []) for (const f of g.fields) m.set(`${g.msg}.${f.name}`, f)
    return m
  }, [cat])
  const setFields = (fields: CmpField[]) => onChange({ ...cfg, compare: { ...cfg.compare, fields } })
  return (
    <div className="space-y-2 rounded-xl border border-border p-3">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
        <div className="min-w-[9rem]"><span className="num rounded-md bg-primary/10 px-1.5 py-0.5 text-sm font-extrabold text-primary">{rt}</span> <span className="text-sm font-bold">{name}</span>
          <div className="text-[11px] text-gray-500">{orders.toLocaleString()} order{orders === 1 ? '' : 's'} in this scenario</div></div>
        <div className="flex items-center gap-1.5 text-xs font-semibold">Should be
          <Choice disabled={ro} label={`Expected outcome of ${rt}`} value={cfg.outcome} onChange={(v) => onChange({ ...cfg, outcome: v })} options={[[null, 'Not set'], ['pass', 'ACC', 'text-green-700'], ['fail', 'REJ', 'text-red-700']]} /></div>
      </div>
      <div className="flex flex-wrap items-center gap-2 border-t border-border pt-2">
        <span className="text-xs font-semibold">Compare</span>
        <Choice disabled={ro} label={`Fields compared for ${rt}`} value={cfg.compare.mode} onChange={(m) => onChange({ ...cfg, compare: { ...cfg.compare, mode: m } })}
          options={[['all', 'All (exclude Date & Time)'], ['selected', 'Selected fields only']]} />
        {!ro && <Button size="sm" variant={cfg.compare.fields.length ? 'aqua' : 'outline'} onClick={() => setPick(true)}><ListPlus className="h-3.5 w-3.5" /> Choose fields…{cfg.compare.fields.length ? ` (${cfg.compare.fields.length})` : ''}</Button>}
        {cfg.compare.mode === 'all' && <span className="text-[11px] text-gray-500">Every response field is compared except dates and times{cfg.compare.fields.some((f) => f.expected) ? '; the expected values below are still checked.' : '.'}</span>}
      </div>
      {(cfg.compare.mode === 'selected' || cfg.compare.fields.length > 0) && (
        <div className="space-y-2">
          {cfg.compare.fields.length > 0 && (
            <table className="w-full text-xs">
              <thead><tr className="text-start text-gray-500"><th className="py-1 text-start">Response · field</th><th className="text-start">Meaning</th><th className="text-start">Expected value <span className="font-normal">(optional)</span></th><th /></tr></thead>
              <tbody>{cfg.compare.fields.map((f, i) => {
                const m = meta.get(`${f.msg}.${f.field}`)
                return (
                  <tr key={`${f.msg}.${f.field}`} className="border-t border-border">
                    <td className="py-1 font-semibold" data-no-i18n>{f.msg} · {f.field}{m?.datetime && <span className="ms-1 rounded bg-amber-100 px-1 text-[10px] font-bold text-amber-800">date/time</span>}</td>
                    <td className="max-w-[16rem] truncate text-gray-600" title={m?.description} data-no-i18n>{m?.description}</td>
                    <td><Input disabled={ro} className="h-8" placeholder="any value (just compare runs)" value={f.expected ?? ''} aria-label={`Expected value of ${f.field}`}
                      onChange={(e) => setFields(cfg.compare.fields.map((x, k) => (k === i ? { ...x, expected: e.target.value } : x)))} /></td>
                    <td className="text-end"><button type="button" disabled={ro} aria-label={`Remove ${f.field}`} className="rounded p-1 text-gray-400 hover:text-red-600" onClick={() => setFields(cfg.compare.fields.filter((_, k) => k !== i))}><X className="h-3.5 w-3.5" /></button></td>
                  </tr>)
              })}</tbody>
            </table>
          )}
          {cfg.compare.mode === 'selected' && cfg.compare.fields.length === 0 && <p className="text-[11px] text-amber-700">No field is selected, so nothing but the response codes is compared for {rt} orders.</p>}
        </div>
      )}
      <details className="text-xs"><summary className="cursor-pointer font-semibold text-gray-600">Which response codes mean ACC and REJ</summary>
        <div className="mt-2 flex flex-wrap items-center gap-x-4 gap-y-2">
        <label className="flex items-center gap-1.5 text-xs font-semibold">ACC = response
          <Input disabled={ro} className="h-8 w-32" placeholder="0172" aria-label={`Response codes that mean accepted for ${rt}`} value={acc} onChange={(e) => setAcc(e.target.value)} onBlur={() => { const c = codes(acc); onChange({ ...cfg, accept: c }) }} /></label>
        <label className="flex items-center gap-1.5 text-xs font-semibold">REJ = response
          <Input disabled={ro} className="h-8 w-40" placeholder="0144, 0147, 0182" aria-label={`Response codes that mean rejected for ${rt}`} value={rej} onChange={(e) => setRej(e.target.value)} onBlur={() => { const c = codes(rej); onChange({ ...cfg, reject: c }) }} /></label>
        </div></details>
      <FieldsDialog open={pick} onClose={() => setPick(false)} sid={sid} readOnly={ro} selectable title={`Response fields compared for ${rt} · ${name}`}
        intro="Tick the response fields that matter for this order type; give a field a value only if it must be exactly that (otherwise it is compared run against baseline). Date and time fields stay hidden and never count unless you tick them yourself."
        value={cfg.compare.fields.map((f) => ({ msg: f.msg, field: f.field, expected: f.expected }))} msgsHint={['0172', '0144']}
        onSave={(v) => onChange({ ...cfg, compare: { mode: v.length ? 'selected' : cfg.compare.mode, fields: v.map((x) => ({ msg: x.msg, field: x.field, expected: x.expected })) } })} />
    </div>
  )
}

/** Response checks per order type (0001 new order, 0002 modification, 0003 cancellation): what counts as accepted / rejected, which response fields are compared and what they should hold.
 *  Only the types the scenario really has are listed (plus any that were configured); the rest sit behind "other types". */
export function TypeRules({ sid, types, onChange, ro, counts }: { sid: number; types: Types; onChange: (t: Types) => void; ro: boolean; counts: Record<string, number> }) {
  const cat = useFieldCatalog()
  const [more, setMore] = useState(false)
  const all: Any[] = cat.data?.order_types ?? [{ code: '0001', name: 'Order entry' }, { code: '0002', name: 'Order modification' }, { code: '0003', name: 'Order cancellation' }]
  const used = (t: Any) => (counts[t.code] ?? 0) > 0 || !!types[t.code]
  const shown = all.filter((t) => used(t) || more)
  const hidden = all.filter((t) => !used(t)).length
  return (
    <Card><CardContent className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <h3 className="text-base font-extrabold">Response checks by order type</h3>
        <Hint>Each order is of type 0001 (new order), 0002 (modification) or 0003 (cancellation), read from its message. For every type say whether the hub should accept (ACC) or reject (REJ) it, and which response fields are compared (by default all, except dates and times); a field can also be given the exact value it must hold.</Hint>
      </div>
      <div className="space-y-2">
        {shown.map((t: Any) => <OneType key={t.code} sid={sid} rt={t.code} name={t.name} cfg={types[t.code] ?? blankType()} orders={counts[t.code] ?? 0} ro={ro} cat={cat.data} onChange={(c) => onChange({ ...types, [t.code]: c })} />)}
        {hidden > 0 && <button type="button" className="text-xs font-semibold text-primary hover:underline" onClick={() => setMore(!more)}>{more ? 'Hide the types this scenario does not use' : `Also set up the ${hidden} other order type${hidden === 1 ? '' : 's'} (no such order in this scenario yet)`}</button>}
      </div>
    </CardContent></Card>
  )
}
