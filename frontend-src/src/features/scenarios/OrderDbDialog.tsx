import { useEffect, useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import { Play, Save, Trash2, PencilLine } from 'lucide-react'
import { apiFetch } from '@/lib/api'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Dialog, DialogContent, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { API, Any } from './shared'
import { QueryBuilder, FilterBuilder, filterProblems, describeGroup, emptyGroup, fromWire, toWire, useQbColumns, isGroup, type FieldOpt, type QbGroup } from '@/components/querybuilder'

const useDebounced = <T,>(v: T, ms = 300): T => { const [d, setD] = useState(v); useEffect(() => { const t = setTimeout(() => setD(v), ms); return () => clearTimeout(t) }, [v, ms]); return d }

/** A text box that searches the database while you type and offers what it found underneath. */
function SearchBox({ label, value, onChange, items, busy, error, placeholder, disabled }: { label: string; value: string; onChange: (v: string) => void; items: { key: string; text: string; hint?: string }[]; busy?: boolean; error?: string | null; placeholder: string; disabled?: boolean }) {
  const [open, setOpen] = useState(false)
  const box = useRef<HTMLDivElement>(null)
  useEffect(() => { const f = (e: MouseEvent) => { if (box.current && !box.current.contains(e.target as Node)) setOpen(false) }; document.addEventListener('mousedown', f); return () => document.removeEventListener('mousedown', f) }, [])
  return (
    <div ref={box} className="relative min-w-0">
      <label className="mb-1 block text-[11px] font-bold uppercase tracking-wide text-gray-500">{label}</label>
      <Input disabled={disabled} value={value} placeholder={placeholder} autoComplete="off" spellCheck={false} onFocus={() => setOpen(true)} onChange={(e) => { onChange(e.target.value); setOpen(true) }} />
      {open && !disabled && (busy || error || items.length > 0) && (
        <div className="absolute z-30 mt-1 max-h-52 w-full overflow-auto rounded-lg border border-border bg-surface p-1 shadow-xl" role="listbox">
          {busy && <p className="px-2 py-1.5 text-xs text-gray-500">Searching…</p>}
          {error && <p className="px-2 py-1.5 text-xs font-semibold text-red-700">{error}</p>}
          {items.map((it) => <button key={it.key} type="button" role="option" aria-selected={false} className="flex w-full items-center justify-between gap-2 rounded-md px-2 py-1 text-start text-xs hover:bg-primary/10" onClick={() => { onChange(it.key); setOpen(false) }}><span data-no-i18n className="truncate font-semibold">{it.text}</span>{it.hint && <span className="shrink-0 text-[10px] text-gray-500">{it.hint}</span>}</button>)}
        </div>
      )}
    </div>
  )
}

/** The database values that must hold right after ONE order. Two parts: add / change one expected value (live search of table and column, a WHERE clause,
 *  read it now, the expected value, save) and the history of everything already set for this order. Saved in the scenario itself. */
export function OrderDbDialog({ open, onClose, sid, position, ro }: { open: boolean; onClose: () => void; sid: number; position: number; ro: boolean }) {
  const qc = useQueryClient()
  const at = position + 1
  const q = useQuery({ queryKey: ['scn-expected', sid], queryFn: () => apiFetch<Any>(`${API}/${sid}/expected`), staleTime: 0, enabled: open })
  const [label, setLabel] = useState('')
  const [table, setTable] = useState('')
  const [column, setColumn] = useState('')
  const [where, setWhere] = useState('')
  // conditions: picked visually (Visual Query Builder, values bound) or typed as SQL (kept for older entries and power users)
  const [whereMode, setWhereMode] = useState<'visual' | 'typed'>('visual')
  const [filter, setFilter] = useState<QbGroup>(() => emptyGroup())
  const [explore, setExplore] = useState(false)
  const [expected, setExpected] = useState('')
  const [now, setNow] = useState<Any | null>(null)
  const [editing, setEditing] = useState<number | null>(null)       // index in the stored list
  useEffect(() => { if (open) { setLabel(''); setTable(''); setColumn(''); setWhere(''); setFilter(emptyGroup()); setWhereMode('visual'); setExpected(''); setNow(null); setEditing(null) } }, [open, position])
  const dTable = useDebounced(table.trim()), dCol = useDebounced(column.trim())
  const tables = useQuery({ queryKey: ['scn-db-tables', dTable], enabled: open && dTable.length >= 2 && !dTable.includes(' '), staleTime: 60_000, retry: false, queryFn: () => apiFetch<Any>(`${API}/db/tables?q=${encodeURIComponent(dTable)}`) })
  const exactTable = (tables.data?.tables ?? []).some((t: Any) => t.name === dTable.toUpperCase() || t.table === dTable.toUpperCase())
  const cols = useQuery({ queryKey: ['scn-db-cols', dTable.toUpperCase()], enabled: open && dTable.length >= 2 && (exactTable || dTable.includes('.')), staleTime: 60_000, retry: false, queryFn: () => apiFetch<Any>(`${API}/db/columns?table=${encodeURIComponent(dTable)}`) })
  const all: Any[] = q.data?.expected?.db ?? []
  const mine = all.map((e, i) => ({ e, i })).filter((x) => Number(x.e.after_order) === at)
  const atEnd = all.map((e, i) => ({ e, i })).filter((x) => !Number(x.e.after_order))        // older entries: read once, after the whole run
  const qbCols = useQbColumns('scenario', open && (exactTable || dTable.includes('.')) ? dTable : undefined)
  const fields: FieldOpt[] = (qbCols.data?.columns ?? []).map((c) => ({ table: qbCols.data!.full, column: c }))
  const hasFilter = filter.items.some((x) => (isGroup(x) ? x.items.length > 0 : !x.disabled))
  const problems = whereMode === 'visual' && hasFilter ? filterProblems(filter, fields) : []
  const ready = table.trim() && column.trim() && problems.length === 0
  const body = () => ({
    table: table.trim(), column: column.trim(),
    ...(whereMode === 'visual'
      ? (hasFilter ? { filter: toWire(filter), where_text: describeGroup(filter) } : {})
      : (where.trim() ? { where: where.trim() } : {})),
  })
  // the current value follows the query: it is read again shortly after the table, column or conditions change, and an
  // answer that arrives for an older query is dropped, so the box never shows a value of a query that is no longer set
  const seq = useRef(0)
  const readNow = () => {
    const my = ++seq.current
    setNow({ busy: true })
    apiFetch<Any>(`${API}/db/try`, { method: 'POST', body: body() })
      .then((x) => { if (my === seq.current) setNow(x) })
      .catch((e: Error) => { if (my === seq.current) setNow({ error: e.message, actual: [] }) })
  }
  const qKey = JSON.stringify([table.trim(), column.trim(), whereMode, whereMode === 'visual' ? toWire(filter) : where.trim()])
  const dKey = useDebounced(qKey, 500)
  useEffect(() => {
    seq.current++                       // whatever is still on its way belongs to the query before this change
    if (!open || !ready || dKey !== qKey) { setNow(null); return }
    readNow()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [dKey, qKey, open])
  const put = useMutation({
    mutationFn: (db: Any[]) => apiFetch<Any>(`${API}/${sid}/expected`, { method: 'PUT', body: { db } }),
    onSuccess: () => { void qc.invalidateQueries({ queryKey: ['scn-expected', sid] }) },
    onError: (e) => toast.error((e as Error).message),
  })
  const save = () => {
    const entry = { ...body(), expected: expected.trim(), label: label.trim() || undefined, after_order: at }
    const next = editing !== null ? all.map((e, i) => (i === editing ? entry : e)) : [...all, entry]
    put.mutate(next, { onSuccess: () => { toast.success(`Saved: read right after order ${at}`); setLabel(''); setTable(''); setColumn(''); setWhere(''); setFilter(emptyGroup()); setExpected(''); setNow(null); setEditing(null) } })
  }
  const remove = (i: number) => put.mutate(all.filter((_, k) => k !== i), { onSuccess: () => { if (editing === i) setEditing(null) } })
  const load = (e: Any, i: number) => {
    setEditing(i); setLabel(e.label ?? ''); setTable(e.table ?? ''); setColumn(e.column ?? ''); setExpected(e.expected ?? ''); setNow(null)
    if (e.filter) { setWhereMode('visual'); setFilter(fromWire(e.filter)); setWhere('') } else { setWhereMode(e.where ? 'typed' : 'visual'); setWhere(e.where ?? ''); setFilter(emptyGroup()) }
  }
  const curValue = now?.busy ? 'reading…' : now?.error ? now.error : now ? (now.actual?.length ? now.actual.join(', ') : 'no rows') : ''
  return (
    <Dialog open={open} onOpenChange={(o) => { if (!o) onClose() }}>
      <DialogContent className="max-h-[92vh] max-w-4xl overflow-y-auto">
        <DialogHeader><DialogTitle>Database · order {at}</DialogTitle></DialogHeader>
        <section className="space-y-3 rounded-xl border border-border p-3">
          <h4 className="text-sm font-extrabold">{editing !== null ? 'Change this expected value' : 'New expected value'}</h4>
          <Input disabled={ro} placeholder="Label (optional)" aria-label="Label" value={label} onChange={(e) => setLabel(e.target.value)} />
          <div className="grid gap-2 sm:grid-cols-2">
            <SearchBox label="Table" placeholder="e.g. NSC_TCCPOSITIONS" disabled={ro} value={table} onChange={(v) => { setTable(v); setNow(null) }} busy={tables.isFetching}
              error={tables.isError ? (tables.error as Error).message : null} items={(tables.data?.tables ?? []).map((t: Any) => ({ key: t.name, text: t.name, hint: t.kind }))} />
            <SearchBox label="Column" placeholder={cols.data ? 'type to filter' : 'pick a table first'} disabled={ro} value={column} onChange={(v) => { setColumn(v); setNow(null) }} busy={cols.isFetching}
              items={(cols.data?.columns ?? []).filter((c: Any) => !dCol || c.column.includes(dCol.toUpperCase())).slice(0, 40).map((c: Any) => ({ key: c.column, text: c.column, hint: c.type }))} />
          </div>
          <div className="min-w-0 space-y-1">
            <div className="flex flex-wrap items-center gap-2">
              <label className="text-[11px] font-bold uppercase tracking-wide text-gray-500">Which row</label>
              <div role="radiogroup" aria-label="How to choose the row" className="inline-flex overflow-hidden rounded-lg border border-border text-[11px] font-bold">
                {(['visual', 'typed'] as const).map((md) => (
                  <button key={md} type="button" role="radio" aria-checked={whereMode === md} disabled={ro} onClick={() => { setWhereMode(md); setNow(null) }}
                    className={whereMode === md ? 'bg-primary px-2 py-0.5 text-white' : 'px-2 py-0.5 text-gray-600 hover:bg-muted'}>{md === 'visual' ? 'Pick conditions' : 'Type WHERE'}</button>
                ))}
              </div>
              {problems.length > 0 && <span className="text-[11px] font-semibold text-amber-700">{problems[0]}</span>}
            </div>
            {whereMode === 'visual'
              ? (fields.length ? <FilterBuilder value={filter} onChange={(g) => { setFilter(g); setNow(null) }} fields={fields} profile="scenario" disabled={ro} />
                : <p className="rounded-lg border border-dashed border-border px-3 py-2 text-xs text-gray-500">{qbCols.isFetching ? 'Reading the columns…' : qbCols.isError ? (qbCols.error as Error).message : 'Pick a table first: its columns become the conditions you can set.'}</p>)
              : <Input disabled={ro} placeholder="e.g. CCPT = 'A1' AND ISIN = 'IRO1…'" spellCheck={false} value={where} onChange={(e) => { setWhere(e.target.value); setNow(null) }} />}
          </div>
          <div className="flex flex-wrap items-end gap-2">
            <Button variant="outline" disabled={!ready || now?.busy} onClick={readNow}><Play className="h-3.5 w-3.5" /> Read it now</Button>
            <div className="min-w-[10rem] flex-1"><label className="mb-1 block text-[11px] font-bold uppercase tracking-wide text-gray-500">Current value</label>
              <Input readOnly tabIndex={-1} aria-label="Current value" value={curValue} className={now?.error ? 'font-semibold text-red-700' : 'font-semibold'} data-no-i18n /></div>
            <div className="min-w-[10rem] flex-1"><label className="mb-1 block text-[11px] font-bold uppercase tracking-wide text-gray-500">Expected value</label>
              <Input disabled={ro} aria-label="Expected value" value={expected} onChange={(e) => setExpected(e.target.value)} className="font-semibold text-sky-700" data-no-i18n /></div>
            <Button disabled={ro || !ready || put.isPending} onClick={save}><Save className="h-4 w-4" /> Save</Button>
          </div>
        </section>
        <section className="rounded-xl border border-border p-3">
          <button type="button" className="flex w-full items-center justify-between text-sm font-extrabold" aria-expanded={explore} onClick={() => setExplore((x) => !x)}>
            Explore the data <span className="text-xs font-semibold text-gray-500">{explore ? 'hide' : 'find the row and value with the query builder'}</span>
          </button>
          {explore && <div className="mt-3"><QueryBuilder profile="scenario" storageKey="scenario-db" savedQueries maxRows={200} defaultTable={table.includes('.') ? table.trim() : undefined} /></div>}
        </section>
        <section className="space-y-2 rounded-xl border border-border p-3">
          <h4 className="text-sm font-extrabold">Set for this order</h4>
          {mine.length === 0 ? <p className="py-3 text-center text-sm text-gray-500">Nothing yet.</p> : (
            <div className="max-h-52 overflow-auto"><table className="w-full text-xs"><thead><tr><th>Label</th><th>Table</th><th>Column</th><th>Where</th><th>Expected</th><th /></tr></thead>
              <tbody>{mine.map(({ e, i }) => (
                <tr key={i} className={editing === i ? 'bg-primary/10' : ''}><td data-no-i18n>{e.label || '—'}</td><td data-no-i18n>{e.table || (e.query ? 'own query' : '—')}</td><td data-no-i18n>{e.column || '—'}</td><td data-no-i18n className="max-w-[14rem] truncate" title={e.where || e.where_text || e.query || ''}>{e.where || e.where_text || (e.key_column ? `${e.key_column} = ${e.key_value}` : e.query ? '(query)' : '—')}</td><td className="font-bold text-sky-700" data-no-i18n>{e.expected}</td>
                  <td className="whitespace-nowrap"><Button size="icon" variant="ghost" className="h-7 w-7" aria-label="Edit" disabled={ro || !e.table} onClick={() => load(e, i)}><PencilLine className="h-3.5 w-3.5" /></Button><Button size="icon" variant="ghost" className="h-7 w-7" aria-label="Delete" disabled={ro || put.isPending} onClick={() => remove(i)}><Trash2 className="h-3.5 w-3.5 text-red-600" /></Button></td></tr>))}</tbody></table></div>)}
          {atEnd.length > 0 && (
            <div className="border-t border-border pt-2"><p className="mb-1 text-[11px] font-bold uppercase tracking-wide text-gray-500">Read once, at the end of the run</p>
              {atEnd.map(({ e, i }) => <div key={i} className="flex items-center gap-2 text-xs"><span data-no-i18n className="min-w-0 flex-1 truncate">{e.label ? `${e.label} · ` : ''}{e.table ? `${e.table}.${e.column}` : '(own query)'}{e.where || e.where_text ? ` where ${e.where || e.where_text}` : ''} = <b className="text-sky-700">{e.expected}</b></span>
                <Button size="icon" variant="ghost" className="h-7 w-7" aria-label="Delete" disabled={ro || put.isPending} onClick={() => remove(i)}><Trash2 className="h-3.5 w-3.5 text-red-600" /></Button></div>)}
            </div>)}
        </section>
      </DialogContent>
    </Dialog>
  )
}
