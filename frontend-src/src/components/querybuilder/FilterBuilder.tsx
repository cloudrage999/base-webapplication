import { useId, useMemo, useState } from 'react'
import { AnimatePresence, m } from 'motion/react'
import { CalendarDays, ChevronDown, Clock3, Eye, EyeOff, Filter, FolderPlus, Hash, Plus, ToggleLeft, Trash2, Type, X } from 'lucide-react'
import { Combobox, DatePicker, DateTimePicker, type ComboOption } from '@/components/ui/pickers'
import { cn } from '@/lib/utils'
import { useQbValues } from './api'
import { OP_LABEL, OP_SYMBOL, emptyGroup, isGroup, isList, isRange, needsNoValue, qbId, type Op, type QbColumn, type QbCondition, type QbGroup } from './types'

/** A column the conditions may use: `alias` is the table's alias in the query (omit for single-table filters), `table` its real name. */
export interface FieldOpt { alias?: string; table: string; column: QbColumn }

const SEL = 'h-9 rounded-lg border border-input bg-surface px-2 text-sm focus:outline-none focus:ring-2 focus:ring-primary/40 disabled:opacity-60'
const INP = 'h-9 w-full min-w-0 rounded-lg border border-input bg-surface px-2.5 text-sm focus:outline-none focus:ring-2 focus:ring-primary/40 disabled:opacity-60'
const TONE = ['border-s-violet-500', 'border-s-sky-500', 'border-s-amber-500', 'border-s-emerald-500', 'border-s-pink-500']
const condKey = (c: { table?: string; column: string }) => `${c.table ?? ''}|${c.column}`
const keyOf = (f: FieldOpt) => `${f.alias ?? ''}|${f.column.name}`

/** Checks one value against the column type; returns a message or null. */
export function valueError(kind: QbColumn['kind'], v: unknown): string | null {
  const s = String(v ?? '').trim()
  if (!s) return 'value required'
  if (kind === 'number' && !/^[-+]?(\d+\.?\d*|\.\d+)([eE][-+]?\d+)?$/.test(s.replace(/,/g, ''))) return `“${s.slice(0, 20)}” is not a number`
  if ((kind === 'date' || kind === 'datetime') && Number.isNaN(Date.parse(s.replace(' ', 'T')))) return `“${s.slice(0, 20)}” is not a date`
  return null
}

/** Excel / column paste: split on new lines, tabs, commas, semicolons; trim; drop empties and duplicates. */
export function splitPaste(text: string): string[] {
  const out: string[] = []
  for (const p of text.split(/[\r\n\t,;]+/)) { const t = p.trim(); if (t && !out.includes(t)) out.push(t) }
  return out
}

function ListInput({ kind, value, onChange, disabled }: { kind: QbColumn['kind']; value: unknown; onChange: (v: string[]) => void; disabled?: boolean }) {
  const vals: string[] = Array.isArray(value) ? value.map(String) : splitPaste(String(value ?? ''))
  const [draft, setDraft] = useState('')
  const add = (t: string) => { const next = [...vals]; for (const x of splitPaste(t)) if (!next.includes(x)) next.push(x); onChange(next); setDraft('') }
  const bad = vals.filter((v) => valueError(kind, v))
  return (
    <div className={cn('flex min-h-9 w-full min-w-0 flex-wrap items-center gap-1 rounded-lg border bg-surface px-1.5 py-1', bad.length ? 'border-danger' : 'border-input')}>
      {vals.slice(0, 60).map((v) => (
        <span key={v} className={cn('inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 text-xs font-semibold', valueError(kind, v) ? 'bg-danger-light text-danger' : 'bg-primary/10 text-primary')} data-no-i18n>
          {v}{!disabled && <button type="button" aria-label={`Remove ${v}`} onClick={() => onChange(vals.filter((x) => x !== v))}><X className="h-3 w-3" /></button>}
        </span>
      ))}
      {vals.length > 60 && <span className="text-xs text-gray-500">+{vals.length - 60} more</span>}
      <input disabled={disabled} value={draft} placeholder={vals.length ? 'add…' : 'type or paste a list (Excel column works)'} aria-label="Add values"
        className="h-6 min-w-[8rem] flex-1 bg-transparent text-sm outline-none"
        onChange={(e) => setDraft(e.target.value)}
        onPaste={(e) => { const t = e.clipboardData.getData('text'); if (/[\r\n\t,;]/.test(t)) { e.preventDefault(); add(t) } }}
        onKeyDown={(e) => { if ((e.key === 'Enter' || e.key === ',') && draft.trim()) { e.preventDefault(); add(draft) } else if (e.key === 'Backspace' && !draft && vals.length) onChange(vals.slice(0, -1)) }}
        onBlur={() => draft.trim() && add(draft)} />
      {vals.length > 1 && !disabled && <button type="button" className="ms-auto text-[11px] font-semibold text-gray-500 hover:text-danger" onClick={() => onChange([])}>clear</button>}
      {bad.length > 0 && <span className="basis-full text-[11px] font-semibold text-danger">{valueError(kind, bad[0])}{bad.length > 1 ? ` (+${bad.length - 1})` : ''}</span>}
    </div>
  )
}

function SingleInput({ kind, value, onChange, disabled, suggest, listId }: { kind: QbColumn['kind']; value: unknown; onChange: (v: string) => void; disabled?: boolean; suggest?: unknown[]; listId: string }) {
  const s = value == null ? '' : String(value)
  if (kind === 'date') return <DatePicker value={s.slice(0, 10)} onChange={onChange} disabled={disabled} className="h-9 min-w-[10rem]" />
  if (kind === 'datetime') return <DateTimePicker value={s.replace(' ', 'T').slice(0, 19)} onChange={onChange} disabled={disabled} className="h-9 min-w-[14rem]" />
  const err = s ? valueError(kind, s) : null
  return (
    <span className="relative min-w-0 flex-1">
      <input disabled={disabled} value={s} onChange={(e) => onChange(e.target.value)} inputMode={kind === 'number' ? 'decimal' : undefined} list={suggest?.length ? listId : undefined}
        placeholder={kind === 'number' ? '0' : 'value'} aria-invalid={!!err} className={cn(INP, err && 'border-danger')} data-no-i18n />
      {suggest && suggest.length > 0 && <datalist id={listId}>{suggest.slice(0, 50).map((v) => <option key={String(v)} value={String(v)} />)}</datalist>}
      {err && <span className="absolute -bottom-4 start-1 text-[10px] font-semibold text-danger">{err}</span>}
    </span>
  )
}

const KIND_ICON: Record<string, { icon: typeof Hash; label: string; cls: string }> = {
  text: { icon: Type, label: 'text', cls: 'from-sky-500 to-indigo-500' },
  number: { icon: Hash, label: 'number', cls: 'from-amber-500 to-orange-500' },
  date: { icon: CalendarDays, label: 'date', cls: 'from-emerald-500 to-teal-500' },
  datetime: { icon: Clock3, label: 'date and time', cls: 'from-emerald-500 to-teal-500' },
  boolean: { icon: ToggleLeft, label: 'yes / no', cls: 'from-fuchsia-500 to-pink-500' },
}
const kindOf = (k?: string) => KIND_ICON[k ?? 'text'] ?? KIND_ICON.text

function KindChip({ kind }: { kind?: string }) {
  const k = kindOf(kind); const I = k.icon
  return <span title={k.label} className={cn('flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-gradient-to-br text-white shadow-sm', k.cls)}><I className="h-4 w-4" aria-hidden /></span>
}

function ConditionRow({ c, fields, profile, onChange, onRemove, disabled }: { c: QbCondition; fields: FieldOpt[]; profile: string; onChange: (c: QbCondition) => void; onRemove: () => void; disabled?: boolean }) {
  const f = fields.find((x) => keyOf(x) === condKey(c)) ?? fields.find((x) => x.column.name === c.column)
  const kind = f?.column.kind ?? 'text'
  const ops = (f?.column.operators ?? ['=']) as Op[]
  const listId = useId()
  const [hint, setHint] = useState('')
  const wantSuggest = kind === 'text' && !needsNoValue(c.operator) && !isRange(c.operator)
  const sug = useQbValues(profile, f?.table, f?.column.name, isList(c.operator) ? hint : String(c.value ?? ''), wantSuggest && !disabled)
  const multiTable = new Set(fields.map((x) => x.alias ?? '')).size > 1
  const colOpts: ComboOption[] = fields.map((x) => ({ value: keyOf(x), label: multiTable ? `${x.alias}.${x.column.name}` : x.column.name, hint: `${x.column.comment ? `${x.column.comment} · ` : ''}${x.column.type}` }))
  const setCol = (k: string) => {
    const nf = fields.find((x) => keyOf(x) === k); if (!nf) return
    const op = (nf.column.operators as Op[]).includes(c.operator) ? c.operator : (nf.column.operators[0] as Op)
    onChange({ ...c, table: nf.alias, column: nf.column.name, operator: op, value: nf.column.kind === kind ? c.value : undefined, value2: undefined })
  }
  return (
    <div className={cn('qb-row group/row rounded-2xl border border-border bg-surface p-2 shadow-sm transition-[box-shadow,opacity,border-color] hover:border-primary/40 hover:shadow-md', c.disabled && 'opacity-55 [&_.qb-val]:line-through')}>
      <div className="[grid-area:kind]"><KindChip kind={kind} /></div>
      <div className="min-w-0 [grid-area:col]">
        <Combobox value={f ? keyOf(f) : ''} onChange={setCol} options={colOpts} searchable size="sm" placeholder="Column…" disabled={disabled} />
        {f?.column.comment && <div className="mt-0.5 truncate px-1 text-[10.5px] text-gray-500" title={f.column.comment}>{f.column.comment}</div>}
      </div>
      <div className="relative min-w-0 [grid-area:op]">
        <select aria-label="Operator" disabled={disabled || !f} value={c.operator}
          className="h-9 w-full appearance-none rounded-xl border border-primary/25 bg-primary/5 pe-8 ps-3 text-sm font-bold text-primary transition-colors hover:bg-primary/10 focus:outline-none focus:ring-2 focus:ring-primary/40 disabled:opacity-60"
          onChange={(e) => { const op = e.target.value as Op; onChange({ ...c, operator: op, ...(isList(op) !== isList(c.operator) || isRange(op) !== isRange(c.operator) ? { value: undefined, value2: undefined } : {}) }) }}>
          {ops.map((o) => <option key={o} value={o}>{OP_SYMBOL[o] ? `${OP_SYMBOL[o]}  ${OP_LABEL[o]}` : OP_LABEL[o]}</option>)}
        </select>
        <ChevronDown className="pointer-events-none absolute end-2.5 top-2.5 h-4 w-4 text-primary/70" aria-hidden />
      </div>
      <div className="qb-val flex min-w-0 items-center gap-2 pb-1 [grid-area:val]">
        {!f ? <span className="text-xs text-gray-400">pick a column</span>
          : needsNoValue(c.operator) ? <span className="rounded-lg bg-muted px-2.5 py-1.5 text-xs font-semibold text-gray-500">no value needed</span>
          : isList(c.operator) ? <span className="w-full" onKeyUp={(e) => setHint((e.target as HTMLInputElement).value ?? '')}>
              <ListInput kind={kind} value={c.value} onChange={(v) => onChange({ ...c, value: v })} disabled={disabled} />
              {wantSuggest && (sug.data?.length ?? 0) > 0 && !disabled && (
                <span className="mt-1 flex flex-wrap gap-1">{(sug.data ?? []).slice(0, 12).map((v) => { const sv = String(v); const vals = Array.isArray(c.value) ? (c.value as string[]) : []; return vals.includes(sv) ? null : <button key={sv} type="button" className="rounded-full border border-dashed border-border px-2 text-[11px] text-gray-600 transition-colors hover:border-primary hover:bg-primary/5 hover:text-primary" onClick={() => onChange({ ...c, value: [...vals, sv] })} data-no-i18n>+ {sv}</button> })}</span>)}
            </span>
          : isRange(c.operator) ? <>
              <SingleInput kind={kind} value={c.value} onChange={(v) => onChange({ ...c, value: v })} disabled={disabled} listId={`${listId}a`} />
              <span className="shrink-0 rounded-full bg-muted px-2 py-0.5 text-[10px] font-extrabold uppercase text-gray-500">and</span>
              <SingleInput kind={kind} value={c.value2} onChange={(v) => onChange({ ...c, value2: v })} disabled={disabled} listId={`${listId}b`} />
            </>
          : <SingleInput kind={kind} value={c.value} onChange={(v) => onChange({ ...c, value: v })} disabled={disabled} suggest={wantSuggest ? sug.data : undefined} listId={listId} />}
      </div>
      {!disabled && <span className="flex shrink-0 items-start justify-end gap-0.5 [grid-area:act]">
        <button type="button" className="rounded-lg p-2 text-gray-400 transition-colors hover:bg-muted hover:text-gray-700" aria-label={c.disabled ? 'Use this condition' : 'Ignore this condition for now'} title={c.disabled ? 'Use this condition' : 'Ignore this condition for now'} onClick={() => onChange({ ...c, disabled: !c.disabled })}>
          {c.disabled ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}</button>
        <button type="button" className="rounded-lg p-2 text-gray-400 transition-colors hover:bg-danger-light hover:text-danger" aria-label="Remove condition" title="Remove condition" onClick={onRemove}><Trash2 className="h-4 w-4" /></button>
      </span>}
    </div>
  )
}

const RAIL = ['bg-violet-400/60', 'bg-sky-400/60', 'bg-amber-400/60', 'bg-emerald-400/60', 'bg-pink-400/60']

function GroupBox({ g, fields, profile, onChange, onRemove, depth, disabled }: { g: QbGroup; fields: FieldOpt[]; profile: string; onChange: (g: QbGroup) => void; onRemove?: () => void; depth: number; disabled?: boolean }) {
  const set = (i: number, v: QbCondition | QbGroup) => onChange({ ...g, items: g.items.map((x, k) => (k === i ? v : x)) })
  const del = (i: number) => onChange({ ...g, items: g.items.filter((_, k) => k !== i) })
  const first = fields[0]
  const condFor = (fo: FieldOpt | undefined): QbCondition => ({ id: qbId(), table: fo?.alias, column: fo?.column.name ?? '', operator: (fo?.column.operators[0] ?? '=') as Op })
  const flip = () => !disabled && onChange({ ...g, op: g.op === 'AND' ? 'OR' : 'AND' })
  const quick = depth === 0 && !disabled && fields.length > 0 && fields.length <= 10
  return (
    <div className={cn('rounded-2xl border border-border border-t-4 p-3', TONE[depth % TONE.length].replace('border-s-', 'border-t-'), depth === 0 ? 'bg-surface/70 shadow-card' : 'bg-muted/40')}>
      <div className="mb-2 flex flex-wrap items-center gap-2">
        <span className="flex items-center gap-1.5 text-sm font-bold text-gray-800">
          {depth === 0 ? <Filter className="h-4 w-4 text-primary" aria-hidden /> : <FolderPlus className="h-4 w-4 text-gray-500" aria-hidden />}
          {depth === 0 ? (g.negate ? 'Leave out rows that match' : 'Rows that match') : (g.negate ? 'and not' : 'Group: rows that match')}
        </span>
        <div role="radiogroup" aria-label="Combine conditions" className="inline-flex rounded-full border border-border bg-muted/60 p-0.5 text-xs font-bold">
          {(['AND', 'OR'] as const).map((op) => (
            <button key={op} type="button" role="radio" aria-checked={g.op === op} disabled={disabled} onClick={() => onChange({ ...g, op })}
              className={cn('rounded-full px-3 py-1 transition-all duration-200', g.op === op ? 'bg-fill-primary text-white shadow-glow' : 'text-gray-600 hover:text-gray-900')}>{op === 'AND' ? 'all' : 'any'}</button>
          ))}
        </div>
        <span className="text-sm font-bold text-gray-800">of these</span>
        <label className="ms-1 inline-flex cursor-pointer items-center gap-1.5 rounded-full border border-border px-2 py-0.5 text-[11px] font-semibold text-gray-600 hover:bg-muted" title="Turn the whole block around: keep the rows that do NOT match">
          <input type="checkbox" className="h-3.5 w-3.5 accent-primary" disabled={disabled} checked={!!g.negate} onChange={(e) => onChange({ ...g, negate: e.target.checked })} />invert
        </label>
        {!disabled && <span className="ms-auto flex items-center gap-1">
          <button type="button" onClick={() => onChange({ ...g, items: [...g.items, condFor(first)] })} disabled={!first} className="inline-flex items-center gap-1 rounded-xl bg-primary/10 px-2.5 py-1.5 text-xs font-bold text-primary transition-colors hover:bg-primary/20"><Plus className="h-3.5 w-3.5" />Condition</button>
          {depth < 4 && <button type="button" onClick={() => onChange({ ...g, items: [...g.items, { ...emptyGroup(g.op === 'AND' ? 'OR' : 'AND'), items: [condFor(first)] }] })} disabled={!first} className="inline-flex items-center gap-1 rounded-xl px-2.5 py-1.5 text-xs font-bold text-gray-600 transition-colors hover:bg-muted"><FolderPlus className="h-3.5 w-3.5" />Group</button>}
          {onRemove && <button type="button" onClick={onRemove} aria-label="Remove group" title="Remove group" className="rounded-lg p-1.5 text-gray-400 hover:bg-danger-light hover:text-danger"><Trash2 className="h-4 w-4" /></button>}
        </span>}
      </div>
      {g.items.length === 0 && (
        <div className="rounded-xl border-2 border-dashed border-border px-3 py-4 text-center text-xs text-gray-500">
          {depth === 0 ? 'No condition yet: every row is used (up to the row limit). Add one below or with + Condition.' : 'Empty group: add a condition.'}
        </div>
      )}
      <div className="qb-items relative">
        {g.items.length > 1 && <span aria-hidden className={cn('absolute bottom-6 start-[17px] top-6 w-0.5 rounded-full', RAIL[depth % RAIL.length])} />}
        <AnimatePresence initial={false}>
          {g.items.map((it, i) => (
            <m.div key={it.id} initial={{ opacity: 0, y: -6 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, height: 0, marginTop: 0 }} transition={{ duration: 0.18 }} className="relative">
              {i > 0 && (
                <div className="relative z-10 py-1">
                  <button type="button" onClick={flip} disabled={disabled} title="Click to switch between AND and OR"
                    className={cn('rounded-full border px-2 py-0.5 text-[10px] font-extrabold uppercase tracking-wider shadow-sm transition-colors', g.op === 'AND' ? 'border-violet-300 bg-violet-50 text-violet-700 hover:bg-violet-100' : 'border-amber-300 bg-amber-50 text-amber-800 hover:bg-amber-100')}>
                    {g.op === 'AND' ? 'and' : 'or'}
                  </button>
                </div>
              )}
              {isGroup(it)
                ? <GroupBox g={it} fields={fields} profile={profile} onChange={(v) => set(i, v)} onRemove={() => del(i)} depth={depth + 1} disabled={disabled} />
                : <ConditionRow c={it} fields={fields} profile={profile} onChange={(v) => set(i, v)} onRemove={() => del(i)} disabled={disabled} />}
            </m.div>
          ))}
        </AnimatePresence>
      </div>
      {quick && (
        <div className="mt-3 flex flex-wrap items-center gap-1.5 border-t border-border/70 pt-2.5">
          <span className="me-1 text-[11px] font-bold uppercase tracking-wide text-gray-500">Quick add</span>
          {fields.map((fo) => { const k = kindOf(fo.column.kind); const I = k.icon; return (
            <button key={keyOf(fo)} type="button" onClick={() => onChange({ ...g, items: [...g.items, condFor(fo)] })} title={`${fo.column.name}${fo.column.comment ? ` · ${fo.column.comment}` : ''}`}
              className="inline-flex items-center gap-1.5 rounded-full border border-border bg-surface px-2.5 py-1 text-xs font-semibold text-gray-700 shadow-sm transition-all hover:border-primary/50 hover:text-primary hover:shadow-md">
              <I className="h-3.5 w-3.5 opacity-70" aria-hidden />{fo.column.comment || fo.column.name}
            </button>) })}
        </div>
      )}
    </div>
  )
}

/** The conditions part of the Visual Query Builder, usable on its own (Generate Orders positions, Design Scenarios database checks). */
export function FilterBuilder({ value, onChange, fields, profile = 'general', disabled }: { value: QbGroup; onChange: (g: QbGroup) => void; fields: FieldOpt[]; profile?: string; disabled?: boolean }) {
  const sorted = useMemo(() => fields, [fields])
  return <div className="qb"><GroupBox g={value} fields={sorted} profile={profile} onChange={onChange} depth={0} disabled={disabled} /></div>
}

/** Problems that would make the server refuse the filter (shown before anything is sent). */
export function filterProblems(g: QbGroup, fields: FieldOpt[]): string[] {
  const out: string[] = []
  const walk = (x: QbGroup) => x.items.forEach((it) => {
    if (isGroup(it)) { if (it.items.length) walk(it); return }
    if (it.disabled) return
    const f = fields.find((y) => keyOf(y) === condKey(it)) ?? fields.find((y) => y.column.name === it.column)
    if (!f) { out.push(`unknown column ${it.column || '(none)'}`); return }
    const k = f.column.kind
    if (needsNoValue(it.operator)) return
    if (isList(it.operator)) {
      const vs = Array.isArray(it.value) ? it.value : splitPaste(String(it.value ?? ''))
      if (!vs.length) out.push(`${it.column}: add at least one value`)
      else { const e = vs.map((v) => valueError(k, v)).find(Boolean); if (e) out.push(`${it.column}: ${e}`) }
    } else if (isRange(it.operator)) {
      const e = valueError(k, it.value) || valueError(k, it.value2); if (e) out.push(`${it.column}: ${e}`)
    } else { const e = valueError(k, it.value); if (e) out.push(`${it.column}: ${e}`) }
  })
  walk(g)
  return out
}
