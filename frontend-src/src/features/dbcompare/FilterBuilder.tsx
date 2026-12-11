// Visual filter builder: nested AND / OR groups (with NOT), typed conditions. Produces the AST the backend validates and
// compiles into bind parameters for each database: nothing typed here is ever pasted into SQL.
import { Braces, Plus, Trash2 } from 'lucide-react'
import { cn } from '@/lib/utils'
import type { FNode } from './api'

export interface FCol { id: string; label: string; family: string }
const CMP: { id: string; label: string; fams?: string[] }[] = [
  { id: '=', label: '=' }, { id: '!=', label: '≠' }, { id: '<', label: '<', fams: ['integer', 'decimal', 'float', 'timestamp', 'timestamptz', 'date', 'text'] },
  { id: '<=', label: '≤', fams: ['integer', 'decimal', 'float', 'timestamp', 'timestamptz', 'date', 'text'] }, { id: '>', label: '>', fams: ['integer', 'decimal', 'float', 'timestamp', 'timestamptz', 'date', 'text'] },
  { id: '>=', label: '≥', fams: ['integer', 'decimal', 'float', 'timestamp', 'timestamptz', 'date', 'text'] }, { id: 'between', label: 'between', fams: ['integer', 'decimal', 'float', 'timestamp', 'timestamptz', 'date', 'text'] },
  { id: 'in', label: 'in list' }, { id: 'not_in', label: 'not in list' }, { id: 'is_null', label: 'is NULL' }, { id: 'not_null', label: 'is not NULL' },
  { id: 'like', label: 'like', fams: ['text', 'uuid', 'other'] }, { id: 'not_like', label: 'not like', fams: ['text', 'uuid', 'other'] },
]
const inputType = (fam: string) => (['integer', 'decimal', 'float'].includes(fam) ? 'number' : fam === 'date' ? 'date' : fam.startsWith('timestamp') ? 'datetime-local' : 'text')

export const emptyGroup = (): FNode => ({ type: 'group', op: 'and', children: [] })

export function FilterBuilder({ value, onChange, cols, depth = 0 }: { value: FNode; onChange: (v: FNode) => void; cols: FCol[]; depth?: number }) {
  if (value.type !== 'group') return null
  const g = value
  const setChild = (i: number, n: FNode | null) => onChange({ ...g, children: n ? g.children.map((c, j) => (j === i ? n : c)) : g.children.filter((_, j) => j !== i) })
  const tone = ['border-indigo-300 bg-indigo-500/5', 'border-fuchsia-300 bg-fuchsia-500/5', 'border-teal-300 bg-teal-500/5', 'border-amber-300 bg-amber-500/5'][depth % 4]
  return (
    <div className={cn('rounded-2xl border-2 border-dashed p-2.5', tone)} role="group" aria-label={`${g.op.toUpperCase()} group`}>
      <div className="mb-2 flex flex-wrap items-center gap-2">
        <Braces className="h-4 w-4 text-gray-400" aria-hidden />
        <div className="inline-flex rounded-lg border border-border bg-surface p-0.5" role="radiogroup" aria-label="Join conditions with">
          {(['and', 'or'] as const).map((op) => <button key={op} type="button" role="radio" aria-checked={g.op === op} onClick={() => onChange({ ...g, op })}
            className={cn('rounded-md px-2.5 py-0.5 text-[11px] font-black', g.op === op ? 'bg-primary text-white' : 'text-gray-500')}>{op.toUpperCase()}</button>)}
        </div>
        <label className="flex items-center gap-1 text-[11px] font-bold text-gray-600"><input type="checkbox" checked={!!g.not} onChange={(e) => onChange({ ...g, not: e.target.checked })} /> NOT</label>
        <span className="text-[11px] text-gray-500">{g.children.length ? `${g.op === 'and' ? 'all' : 'any'} of these must hold${g.not ? ' — negated' : ''}` : 'empty group (matches every row)'}</span>
        <span className="ms-auto flex gap-1">
          <button type="button" onClick={() => onChange({ ...g, children: [...g.children, { type: 'cond', column: cols[0]?.id ?? '', cmp: '=', value: '' }] })} className="rounded-lg border border-border bg-surface px-2 py-0.5 text-[11px] font-bold hover:bg-muted"><Plus className="inline h-3 w-3" /> Condition</button>
          {depth < 4 && <button type="button" onClick={() => onChange({ ...g, children: [...g.children, emptyGroup()] })} className="rounded-lg border border-border bg-surface px-2 py-0.5 text-[11px] font-bold hover:bg-muted"><Plus className="inline h-3 w-3" /> Group</button>}
        </span>
      </div>
      <div className="space-y-1.5">
        {g.children.map((c, i) => (
          <div key={i} className="flex items-start gap-1.5">
            {i > 0 && <span className="mt-1.5 w-8 shrink-0 text-center text-[10px] font-black text-gray-400">{g.op.toUpperCase()}</span>}
            {i === 0 && <span className="w-8 shrink-0" />}
            <div className="min-w-0 flex-1">
              {c.type === 'group' ? <FilterBuilder value={c} onChange={(n) => setChild(i, n)} cols={cols} depth={depth + 1} /> : <Cond c={c} cols={cols} onChange={(n) => setChild(i, n)} />}
            </div>
            <button type="button" aria-label="Remove" onClick={() => setChild(i, null)} className="mt-1 rounded p-1 text-gray-400 hover:bg-red-50 hover:text-red-600"><Trash2 className="h-3.5 w-3.5" /></button>
          </div>
        ))}
      </div>
    </div>
  )
}

function Cond({ c, cols, onChange }: { c: Extract<FNode, { type: 'cond' }>; cols: FCol[]; onChange: (n: FNode) => void }) {
  const col = cols.find((x) => x.id === c.column) ?? cols[0]
  const fam = col?.family ?? 'text'
  const ops = CMP.filter((o) => !o.fams || o.fams.includes(fam))
  const it = inputType(fam)
  const cls = 'h-8 rounded-lg border border-border bg-surface px-2 text-sm'
  return (
    <div className="flex flex-wrap items-center gap-1.5 rounded-xl border border-border bg-surface p-1.5 shadow-sm">
      <select value={c.column} onChange={(e) => onChange({ ...c, column: e.target.value })} aria-label="Column" className={cn(cls, 'max-w-[220px] font-mono text-[12px]')}>
        {cols.map((x) => <option key={x.id} value={x.id}>{x.label}</option>)}
      </select>
      <span className="rounded bg-muted px-1 font-mono text-[10px] text-gray-500">{fam}</span>
      <select value={c.cmp} onChange={(e) => onChange({ ...c, cmp: e.target.value })} aria-label="Comparison" className={cls}>{ops.map((o) => <option key={o.id} value={o.id}>{o.label}</option>)}</select>
      {fam === 'boolean' && !['is_null', 'not_null', 'in', 'not_in'].includes(c.cmp) ? (
        <select value={String(c.value ?? 'true')} onChange={(e) => onChange({ ...c, value: e.target.value })} aria-label="Value" className={cls}><option value="true">true</option><option value="false">false</option></select>
      ) : c.cmp === 'between' ? (<>
        <input type={it} step="any" value={c.value ?? ''} onChange={(e) => onChange({ ...c, value: e.target.value })} aria-label="From" className={cn(cls, 'w-40')} />
        <span className="text-xs text-gray-500">and</span>
        <input type={it} step="any" value={c.value2 ?? ''} onChange={(e) => onChange({ ...c, value2: e.target.value })} aria-label="To" className={cn(cls, 'w-40')} />
      </>) : c.cmp === 'in' || c.cmp === 'not_in' ? (
        <input type="text" value={(c.values ?? []).join(', ')} onChange={(e) => onChange({ ...c, values: e.target.value.split(',').map((s) => s.trim()).filter(Boolean) })} aria-label="Values" placeholder="a, b, c" className={cn(cls, 'min-w-[200px] flex-1')} />
      ) : c.cmp === 'is_null' || c.cmp === 'not_null' ? null : (
        <input type={it} step="any" value={c.value ?? ''} onChange={(e) => onChange({ ...c, value: e.target.value })} aria-label="Value" placeholder={c.cmp.includes('like') ? 'pattern: % any, _ one character' : ''} className={cn(cls, 'min-w-[160px] flex-1')} />
      )}
    </div>
  )
}

/** A readable sentence for a filter tree. */
export function describe(n: FNode, cols: FCol[]): string {
  if (n.type === 'group') {
    const s = n.children.map((c) => (c.type === 'group' ? `(${describe(c, cols)})` : describe(c, cols))).join(` ${n.op.toUpperCase()} `)
    return n.not ? `NOT (${s})` : s || 'every row'
  }
  const l = cols.find((c) => c.id === n.column)?.label ?? n.column
  if (n.cmp === 'is_null') return `${l} IS NULL`
  if (n.cmp === 'not_null') return `${l} IS NOT NULL`
  if (n.cmp === 'between') return `${l} BETWEEN ${n.value} AND ${n.value2}`
  if (n.cmp === 'in' || n.cmp === 'not_in') return `${l} ${n.cmp === 'in' ? 'IN' : 'NOT IN'} (${(n.values ?? []).join(', ')})`
  return `${l} ${CMP.find((o) => o.id === n.cmp)?.label ?? n.cmp} ${n.value}`
}
