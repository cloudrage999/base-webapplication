import { useEffect, useMemo, useRef, useState } from 'react'
import { useQueries } from '@tanstack/react-query'
import { toast } from 'sonner'
import { Ban, Bookmark, Check, Code2, Columns3, Database, Filter, Link2, Loader2, Play, Plus, Search, Table2, Trash2, X } from 'lucide-react'
import { apiFetch } from '@/lib/api'
import { Button } from '@/components/ui/button'
import { Combobox } from '@/components/ui/pickers'
import { cn } from '@/lib/utils'
import { promptDialog } from '@/store/confirm'
import { deleteSavedQuery, recentTables, rememberTable, runQuery, saveQuery, savedQueries, useQbRelations, useQbTables } from './api'
import { FilterBuilder, filterProblems, type FieldOpt } from './FilterBuilder'
import { ResultGrid } from './ResultGrid'
import { emptyGroup, isGroup, toWire, type QbColumn, type QbCondition, type QbDefinition, type QbGroup, type QbJoin, type QbResult, type QbSelect, type QbTableRef, type QueryBuilderConfig } from './types'

/** One step of the builder: a numbered, coloured badge on a timeline, and the step's card. */
function Step({ n, title, icon: Icon, tone, sub, done, last, right, children }: { n: number; title: string; icon: typeof Table2; tone: string; sub?: React.ReactNode; done?: boolean; last?: boolean; right?: React.ReactNode; children: React.ReactNode }) {
  return (
    <section className="relative ps-12">
      {!last && <span aria-hidden className="absolute bottom-[-0.75rem] start-[19px] top-11 w-0.5 rounded-full bg-gradient-to-b from-primary/35 to-primary/5" />}
      <span className={cn('absolute start-0 top-0 flex h-10 w-10 items-center justify-center rounded-2xl bg-gradient-to-br text-white shadow-md', tone)} aria-hidden>
        {done ? <Check className="h-5 w-5" /> : <Icon className="h-5 w-5" />}
      </span>
      <div className="rounded-2xl border border-border bg-surface/80 p-3 shadow-sm">
        <div className="mb-2 flex flex-wrap items-center gap-2">
          <span className="text-[10px] font-extrabold uppercase tracking-widest text-gray-400">Step {n}</span>
          <h4 className="text-sm font-extrabold text-gray-900">{title}</h4>
          {sub && <span className="text-xs text-gray-500">{sub}</span>}
          {right && <span className="ms-auto">{right}</span>}
        </div>
        {children}
      </div>
    </section>
  )
}
const aliasFor = (used: string[]) => { for (let i = 0; i < 26; i++) { const a = String.fromCharCode(65 + i); if (!used.includes(a)) return a } return `T${used.length + 1}` }   // A, B, C ... never one in use

/** Conditions of a filter, rewritten: drop those on a table that left the query, give a table to those that had none. */
function retarget(g: QbGroup, drop: string | null, fill: string | null): QbGroup {
  return { ...g, items: g.items.flatMap((it): (QbCondition | QbGroup)[] => {
    if (isGroup(it)) return [retarget(it, drop, fill)]
    if (drop && it.table === drop) return []
    return [fill && !it.table ? { ...it, table: fill } : it]
  }) }
}

function TableSearch({ profile, fixed, allowed, onPick, storageKey, exclude }: { profile: string; fixed: boolean; allowed?: string[]; onPick: (name: string) => void; storageKey: string; exclude: string[] }) {
  const [q, setQ] = useState('')
  const [open, setOpen] = useState(false)
  const box = useRef<HTMLDivElement>(null)
  const res = useQbTables(profile, q, fixed)
  useEffect(() => { const f = (e: MouseEvent) => { if (box.current && !box.current.contains(e.target as Node)) setOpen(false) }; document.addEventListener('mousedown', f); return () => document.removeEventListener('mousedown', f) }, [])
  const items = (res.data ?? []).filter((t) => (!allowed || allowed.includes(t.name)) && !exclude.includes(t.full) && !exclude.includes(t.name))
  const recent = recentTables(storageKey).filter((t) => !exclude.includes(t) && (!allowed || allowed.includes(t.split('.').pop() ?? t)))
  return (
    <div ref={box} className="relative w-full max-w-md">
      <Search className="pointer-events-none absolute start-2.5 top-2.5 h-4 w-4 text-gray-400" />
      <input value={q} onChange={(e) => { setQ(e.target.value); setOpen(true) }} onFocus={() => setOpen(true)} placeholder="Find a table or view (type part of the name)…" aria-label="Find a table"
        className="h-9 w-full rounded-lg border border-input bg-surface ps-8 pe-2 text-sm focus:outline-none focus:ring-2 focus:ring-primary/40" spellCheck={false} />
      {open && (
        <div role="listbox" className="absolute z-40 mt-1 max-h-72 w-full overflow-auto rounded-xl border border-border bg-surface p-1 shadow-xl">
          {!fixed && q.trim().length < 2 && recent.length > 0 && <>
            <p className="px-2 pt-1 text-[10px] font-bold uppercase tracking-wide text-gray-400">Recently used</p>
            {recent.map((t) => <button key={t} type="button" role="option" aria-selected={false} className="block w-full truncate rounded-md px-2 py-1.5 text-start text-xs font-semibold hover:bg-primary/10" onClick={() => { onPick(t); setOpen(false); setQ('') }} data-no-i18n>{t}</button>)}
          </>}
          {!fixed && q.trim().length < 2 && recent.length === 0 && <p className="px-2 py-1.5 text-xs text-gray-500">Type at least 2 characters.</p>}
          {res.isFetching && <p className="flex items-center gap-1 px-2 py-1.5 text-xs text-gray-500"><Loader2 className="h-3 w-3 animate-spin" />Searching…</p>}
          {res.isError && <p className="px-2 py-1.5 text-xs font-semibold text-danger">{(res.error as Error).message}</p>}
          {items.map((t) => (
            <button key={t.full} type="button" role="option" aria-selected={false} className="flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-start hover:bg-primary/10" onClick={() => { onPick(t.full); setOpen(false); setQ('') }}>
              <Database className="h-3.5 w-3.5 shrink-0 text-violet-500" />
              <span className="min-w-0 flex-1"><span className="block truncate text-xs font-bold" data-no-i18n>{t.name}</span>{t.comment && <span className="block truncate text-[11px] text-gray-500">{t.comment}</span>}</span>
              <span className="shrink-0 text-[10px] text-gray-400" data-no-i18n>{t.owner}{t.kind === 'view' ? ' · view' : ''}</span>
            </button>
          ))}
          {res.data && !items.length && !res.isFetching && (fixed || q.trim().length >= 2) && <p className="px-2 py-1.5 text-xs text-gray-500">No table matches.</p>}
        </div>
      )}
    </div>
  )
}

/** The reusable Visual Oracle Query Builder: tables → columns → conditions → execute → results. Every module configures it with its own
 *  QueryBuilderConfig; the server enforces the matching profile. Results are shown inline or handed to `onResult`. */
export function QueryBuilder(cfg: QueryBuilderConfig) {
  const profile = cfg.profile ?? 'general'
  const storageKey = cfg.storageKey ?? profile
  const fixedTables = !!cfg.allowedTables && cfg.allowedTables.length > 0 && profile === 'positions'
  const [tables, setTables] = useState<QbTableRef[]>(() => (cfg.defaultTable ? [{ name: cfg.defaultTable, alias: 'A' }] : []))
  const [select, setSelect] = useState<QbSelect[]>(() => (cfg.defaultTable && cfg.defaultColumns ? cfg.defaultColumns.map((c) => ({ table: 'A', column: c })) : []))
  const [joins, setJoins] = useState<QbJoin[]>([])
  const [filters, setFilters] = useState<QbGroup>(() => emptyGroup())
  const [limit, setLimit] = useState(Math.min(cfg.maxRows ?? 500, 500))
  const [result, setResult] = useState<QbResult | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [showSql, setShowSql] = useState(false)
  const [sqlPreview, setSqlPreview] = useState<{ sql: string; binds: Record<string, unknown> } | null>(null)
  const [saved, setSaved] = useState(() => (cfg.savedQueries ? savedQueries(storageKey) : []))
  const abort = useRef<AbortController | null>(null)

  const colQs = useQueries({
    queries: tables.map((t) => ({
      queryKey: ['qb', 'columns', profile, t.name], staleTime: 10 * 60_000, retry: false,
      queryFn: () => apiFetch<{ owner: string; name: string; full: string; columns: QbColumn[] }>(`/api/qb/columns?profile=${encodeURIComponent(profile)}&table=${encodeURIComponent(t.name)}`),
    })),
  })
  const colsBy = useMemo(() => {
    const m: Record<string, { name: string; full: string; columns: QbColumn[] }> = {}
    tables.forEach((t, i) => {
      const d = colQs[i]?.data
      if (!d) return
      const allow = cfg.allowedColumns?.[d.name]
      m[t.alias] = { name: d.name, full: d.full, columns: allow ? d.columns.filter((c) => allow.includes(c.name)) : d.columns }
    })
    return m
  }, [tables, colQs, cfg.allowedColumns])
  const fields: FieldOpt[] = useMemo(() => tables.flatMap((t) => (colsBy[t.alias]?.columns ?? []).map((c) => ({ alias: tables.length > 1 ? t.alias : undefined, table: colsBy[t.alias].full, column: c }))), [tables, colsBy])
  const rels = useQbRelations(profile, tables.map((t) => colsBy[t.alias]?.full ?? t.name), (cfg.joins ?? true) && tables.length > 1)

  // with one table, conditions carry no alias; with several they need one: keep them consistent when tables change
  useEffect(() => {
    if (tables.length === 1) setSelect((s) => s.map((x) => ({ ...x, table: tables[0].alias })))
    if (tables.length > 1) setFilters((f) => retarget(f, null, tables[0].alias))      // with two tables every condition must say which
  }, [tables])

  const addTable = (name: string) => {
    if (tables.length && !(cfg.multiTable ?? true)) { setTables([{ name, alias: 'A' }]); setSelect([]); setJoins([]); setFilters(emptyGroup()); return }
    const alias = aliasFor(tables.map((t) => t.alias))
    setTables((ts) => [...ts, { name, alias }])
    if (tables.length) setJoins((js) => [...js, { left: tables[tables.length - 1].alias, right: alias, type: 'INNER' }])
    rememberTable(storageKey, name)
  }
  const removeTable = (alias: string) => {
    const rest = tables.filter((t) => t.alias !== alias)
    setTables(rest)
    setSelect((s) => s.filter((x) => x.table !== alias))
    setFilters((f) => retarget(f, alias, null))
    // keep the chain joined: a table that was joined through the removed one is joined to the table before it
    setJoins((js) => {
      const kept = js.filter((j) => j.left !== alias && j.right !== alias)
      const joined = new Set(rest.length ? [rest[0].alias] : [])
      for (const j of kept) { joined.add(j.left); joined.add(j.right) }
      const out = [...kept]
      rest.forEach((t, i) => { if (i > 0 && !joined.has(t.alias)) { out.push({ left: rest[i - 1].alias, right: t.alias, type: 'INNER' }); joined.add(t.alias) } })
      return out
    })
  }

  const def = (offset = 0): QbDefinition => ({
    tables, select: select.length ? select : [], joins: tables.length > 1 ? joins : undefined,
    filters, limit, offset,
  })
  const problems = useMemo(() => [
    ...(tables.length ? [] : ['pick a table']),
    ...filterProblems(filters, fields),
    ...(tables.length > 1 ? joins.filter((j) => {
      const l = colsBy[j.left]?.full, r = colsBy[j.right]?.full
      const opts = (rels.data ?? []).filter((x) => (x.left === l && x.right === r) || (x.left === r && x.right === l))
      return j.relation ? !opts.some((x) => x.name === j.relation) : opts.length !== 1     // none, or several to choose from
    }).map((j) => `say how ${j.left} and ${j.right} are related`) : []),
  ], [tables, filters, fields, joins, rels.data, colsBy])

  const execute = async (offset = 0) => {
    abort.current?.abort()
    const ac = new AbortController(); abort.current = ac
    setBusy(true); setError(null)
    try {
      const r = await runQuery(profile, def(offset), { signal: ac.signal, count: offset === 0 })
      setResult(r)
      cfg.onResult?.(r, def(offset))
    } catch (e) {
      if ((e as Error).name === 'AbortError') return
      setError((e as Error).message); setResult(null)
    } finally {
      if (abort.current === ac) { setBusy(false); abort.current = null }
    }
  }
  const cancel = () => { abort.current?.abort(); abort.current = null; setBusy(false); toast.info('Query cancelled') }
  const preview = async () => {
    setShowSql((s) => !s)
    if (showSql) return
    try { setSqlPreview(await apiFetch(`/api/qb/preview`, { method: 'POST', body: { profile, definition: { ...def(), filters: toWire(filters) } } })) } catch (e) { setSqlPreview({ sql: `-- ${(e as Error).message}`, binds: {} }) }
  }

  const colOptions = fields.filter((f) => !select.some((s) => s.table === (f.alias ?? tables[0]?.alias) && s.column === f.column.name))
    .map((f) => ({ value: `${f.alias ?? tables[0]?.alias}|${f.column.name}`, label: tables.length > 1 ? `${f.alias}.${f.column.name}` : f.column.name, hint: f.column.type }))

  return (
    <div className="space-y-3">
      {/* 1 · tables */}
      <Step n={1} title={(cfg.multiTable ?? true) ? 'Tables' : 'Table'} icon={Table2} tone="from-violet-500 to-fuchsia-500" done={tables.length > 0} last={tables.length === 0}
        sub={tables.length > 1 ? 'joined on their known relationships' : (cfg.multiTable ?? true) && tables.length === 1 ? 'add another table to join it' : undefined}
        right={cfg.savedQueries && saved.length > 0 ? (
          <select aria-label="Saved queries" className="h-8 rounded-xl border border-input bg-surface px-2 text-xs font-semibold" value="" onChange={(e) => { const s = saved.find((x) => x.name === e.target.value); if (s) { setTables(s.def.tables); setSelect(s.def.select); setJoins(s.def.joins ?? []); setFilters(s.def.filters ?? emptyGroup()); setLimit(s.def.limit ?? limit) } }}>
            <option value="">Saved queries…</option>{saved.map((s) => <option key={s.name} value={s.name}>{s.name}</option>)}
          </select>) : undefined}>
        <div className="flex flex-wrap items-center gap-2">
          {tables.map((t, i) => (
            <span key={t.alias} className="inline-flex items-center gap-2 rounded-xl border border-violet-200 bg-gradient-to-br from-violet-50 to-fuchsia-50 px-2.5 py-1.5 text-xs font-bold text-violet-900 shadow-sm" data-no-i18n>
              {tables.length > 1 ? <span className="flex h-5 w-5 items-center justify-center rounded-md bg-gradient-to-br from-violet-600 to-fuchsia-600 text-[10px] text-white">{t.alias}</span> : <Database className="h-3.5 w-3.5 text-violet-600" aria-hidden />}
              {colsBy[t.alias]?.full ?? t.name}{colQs[i]?.isFetching && <Loader2 className="h-3 w-3 animate-spin" />}
              {!fixedTables && <button type="button" className="rounded p-0.5 text-violet-500 hover:bg-violet-200/60 hover:text-violet-900" aria-label={`Remove ${t.name}`} onClick={() => removeTable(t.alias)}><X className="h-3.5 w-3.5" /></button>}
            </span>
          ))}
          {colQs.some((q) => q.isError) && <span className="text-xs font-semibold text-danger">{(colQs.find((q) => q.isError)?.error as Error)?.message}</span>}
          {!fixedTables && (tables.length === 0 || ((cfg.multiTable ?? true) && tables.length < 6)) && (
            <div className="min-w-[16rem] flex-1"><TableSearch profile={profile} fixed={false} allowed={cfg.allowedTables} onPick={addTable} storageKey={storageKey} exclude={tables.map((t) => t.name)} /></div>)}
        </div>
        {tables.length > 1 && (
          <div className="mt-2 space-y-1.5">
            {joins.map((j, i) => {
              const l = colsBy[j.left]?.full, r = colsBy[j.right]?.full
              const opts = (rels.data ?? []).filter((x) => (x.left === l && x.right === r) || (x.left === r && x.right === l))
              return (
                <div key={`${j.left}-${j.right}`} className={cn('flex flex-wrap items-center gap-2 rounded-xl border px-2.5 py-2 text-xs', opts.length === 0 && !rels.isFetching ? 'border-amber-300 bg-amber-50/70' : 'border-sky-200 bg-sky-50/60')}>
                  <Link2 className="h-4 w-4 text-sky-600" aria-hidden />
                  <span className="rounded-md bg-violet-600 px-1.5 py-0.5 text-[10px] font-bold text-white" data-no-i18n>{j.left}</span>
                  <select aria-label="Join type" className="h-8 rounded-full border border-sky-300 bg-surface px-2.5 text-xs font-bold text-sky-800" value={j.type} onChange={(e) => setJoins((js) => js.map((x, k) => (k === i ? { ...x, type: e.target.value as 'INNER' | 'LEFT' } : x)))}>
                    <option value="INNER">rows in both</option><option value="LEFT">all of {j.left}, matching {j.right}</option>
                  </select>
                  <span className="rounded-md bg-violet-600 px-1.5 py-0.5 text-[10px] font-bold text-white" data-no-i18n>{j.right}</span>
                  {rels.isFetching ? <Loader2 className="h-3 w-3 animate-spin" />
                    : opts.length === 0 ? <span className="font-semibold text-amber-900">No known relationship between these tables yet: an administrator can approve one (QB_RELATIONS).</span>
                    : opts.length === 1 ? <span className="font-mono text-[11px] text-gray-600" data-no-i18n>on {opts[0].left_columns.map((c, k) => `${c} = ${opts[0].right_columns[k]}`).join(', ')} <span className="font-sans text-gray-400">({opts[0].source})</span></span>
                    : <select aria-label="Relationship" className={cn('h-8 rounded-lg border bg-surface px-1.5', j.relation ? 'border-input' : 'border-danger')} value={j.relation ?? ''} onChange={(e) => setJoins((js) => js.map((x, k) => (k === i ? { ...x, relation: e.target.value || undefined } : x)))}>
                        <option value="">choose how they are related…</option>{opts.map((o) => <option key={o.name} value={o.name}>{o.name}: {o.left_columns.join(', ')} → {o.right_columns.join(', ')}</option>)}
                      </select>}
                </div>
              )
            })}
          </div>
        )}
      </Step>

      {/* 2 · columns */}
      {tables.length > 0 && (
        <Step n={2} title="Columns to return" icon={Columns3} tone="from-sky-500 to-cyan-500" done={select.length > 0}
          sub={select.length ? `${select.length} chosen` : 'none chosen: all columns of the first table'}>
          <div className="flex flex-wrap items-center gap-1.5">
            {select.map((s) => (
              <span key={`${s.table}.${s.column}`} className="inline-flex items-center gap-1 rounded-full border border-sky-200 bg-sky-50 py-0.5 pe-1 ps-2.5 text-xs font-semibold text-sky-900" data-no-i18n>
                {tables.length > 1 ? <span className="text-sky-500">{s.table}.</span> : null}{s.column}
                <button type="button" className="rounded-full p-0.5 text-sky-500 hover:bg-sky-200/70 hover:text-sky-900" aria-label={`Remove ${s.column}`} onClick={() => setSelect((x) => x.filter((y) => !(y.table === s.table && y.column === s.column)))}><X className="h-3 w-3" /></button>
              </span>
            ))}
            {colOptions.length > 0 && <div className="w-60"><Combobox value="" onChange={(v) => { const [t, c] = v.split('|'); setSelect((x) => [...x, { table: t, column: c }]) }} options={colOptions} searchable size="sm" placeholder="+ Add a column…" accent="sky" /></div>}
            {colOptions.length > 0 && <button type="button" className="rounded-full px-2 py-1 text-xs font-bold text-sky-700 hover:bg-sky-50" onClick={() => setSelect((x) => [...x, ...colOptions.map((o) => { const [t, c] = o.value.split('|'); return { table: t, column: c } })])}>add all</button>}
            {select.length > 0 && <button type="button" className="rounded-full px-2 py-1 text-xs font-semibold text-gray-500 hover:text-danger" onClick={() => setSelect([])}>clear</button>}
          </div>
        </Step>
      )}

      {/* 3 · conditions */}
      {tables.length > 0 && (
        <Step n={3} title="Conditions" icon={Filter} tone="from-amber-500 to-orange-500" last
          sub={problems.length ? <span className="font-semibold text-amber-700">{problems[0]}</span> : 'which rows to keep'}>
          <FilterBuilder value={filters} onChange={setFilters} fields={fields} profile={profile} />
          <div className="mt-3 flex flex-wrap items-center gap-2 rounded-2xl border border-border bg-muted/40 px-3 py-2">
            {busy
              ? <Button variant="danger" onClick={cancel}><Ban className="h-4 w-4" />Cancel</Button>
              : <Button onClick={() => execute(0)} disabled={problems.length > 0} title={problems[0]} className="shadow-glow"><Play className="h-4 w-4" />Execute query</Button>}
            <label className="flex items-center gap-1.5 text-xs font-semibold text-gray-600">Rows
              <input type="number" min={1} max={cfg.maxRows ?? 5000} value={limit} onChange={(e) => setLimit(Math.max(1, Math.min(cfg.maxRows ?? 5000, Number(e.target.value) || 1)))} className="h-8 w-24 rounded-lg border border-input bg-surface px-2 text-sm" /></label>
            <span className="ms-auto flex items-center gap-1">
              <button type="button" onClick={preview} className={cn('inline-flex items-center gap-1 rounded-lg px-2 py-1.5 text-xs font-semibold hover:bg-surface', showSql ? 'text-primary' : 'text-gray-500')}><Code2 className="h-3.5 w-3.5" />SQL</button>
              {cfg.savedQueries && <button type="button" className="inline-flex items-center gap-1 rounded-lg px-2 py-1.5 text-xs font-semibold text-gray-500 hover:bg-surface" onClick={() => void promptDialog({ title: 'Save query', message: 'Name for this query (kept in this browser)' }).then((n) => { if (n?.trim()) { saveQuery(storageKey, n.trim().slice(0, 60), def()); setSaved(savedQueries(storageKey)); toast.success('Query saved in this browser') } })}><Bookmark className="h-3.5 w-3.5" />Save</button>}
              {cfg.savedQueries && saved.length > 0 && <button type="button" className="inline-flex items-center gap-1 rounded-lg px-2 py-1.5 text-xs font-semibold text-gray-400 hover:text-danger" title="Delete a saved query" onClick={() => void promptDialog({ title: 'Delete a saved query', message: `Type the name of the query to delete:\n${saved.map((s) => s.name).join('\n')}` }).then((n) => { if (n) { deleteSavedQuery(storageKey, n); setSaved(savedQueries(storageKey)) } })}><Trash2 className="h-3.5 w-3.5" /></button>}
            </span>
          </div>
        </Step>
      )}
      {showSql && sqlPreview && (
        <pre className="scheme-light ms-12 overflow-auto rounded-xl bg-gray-900 p-3 text-[11px] leading-relaxed text-emerald-200" data-no-i18n>{sqlPreview.sql}{Object.keys(sqlPreview.binds).length ? `\n\n-- binds: ${JSON.stringify(sqlPreview.binds)}` : ''}</pre>
      )}

      {(cfg.resultMode ?? 'inline') === 'inline'
        ? <ResultGrid result={result} loading={busy} error={error} onPage={(o) => execute(o)} className="ms-12" />
        : error ? <ResultGrid error={error} className="ms-12" /> : result && <p className="ps-12 text-xs font-semibold text-emerald-700"><Plus className="me-1 inline h-3.5 w-3.5" />{result.row_count.toLocaleString()} rows returned in {result.duration_ms} ms</p>}
    </div>
  )
}
