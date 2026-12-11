import { Hint } from '@/components/ui/hint'
import { Fragment, useEffect, useMemo, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Copy, Download, FileUp, Hammer, Radio, Repeat2, ScanSearch, Search, Send } from 'lucide-react'
import { m } from 'motion/react'
import { toast } from 'sonner'
import { apiFetch } from '@/lib/api'
import { Card, CardContent } from '@/components/ui/card'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Combobox } from '@/components/ui/pickers'
import { SubTabs } from '@/components/ui/SubTabs'
import { FieldCard } from '@/components/ui/FieldCard'
import { EnumPick, enumFor } from '@/features/orders/OrderParts'
import { AdminDataEditor, WireChecks, type WireCheck, DEFAULT_ADMIN, LiveFeed, SendPanel, type AdminSpec } from './HubTraffic'
import { copyWithToast } from '@/lib/clipboard'

interface Msg { type: string; title: string }
interface Family { id: string; label: string; available: boolean; messages: Msg[] }
interface Catalog { admin_data_size: number; families: Family[] }
interface Fld { key: string; name: string; group: string; offset: number; length: number; type: 'numeric' | 'alphanumeric'; description: string }
interface Group { name: string; names: string[]; description: string; max: number; count: number; offset: number; length: number }
interface Template { size: number; fields: Fld[]; defaults: Record<string, string>; groups: Group[]; side: string | null }
interface Built { raw: string; app_data: string; app_length: number; total_length: number }

/** Advanced generator: pick a family (SLE / RLC), then a message type (both searchable); every field starts at zero and the
 *  362-byte admin data is spaces only. The raw message updates as you type. */
interface ParsedField extends Fld { value: string }
interface ParsedMsg { line: number; family: string | null; message_type: string | null; title: string; admin_data: number; length: number; fields: ParsedField[]; error?: string }

/** Paste or load SLE / RLC messages (one per line, with or without the 362-byte admin data): the family and type are detected. */
function MessageParser() {
  const [text, setText] = useState('')
  const [out, setOut] = useState<ParsedMsg[] | null>(null)
  const [busy, setBusy] = useState(false)
  const [open, setOpen] = useState<number | null>(0)
  const run = async (t: string) => {
    setBusy(true)
    try {
      const r = await apiFetch<{ messages: ParsedMsg[] }>('/api/msggen/parse', { method: 'POST', body: { text: t } })
      setOut(r.messages); setOpen(0)
    } catch (e) { toast.error(e instanceof Error ? e.message : 'Parse failed') } finally { setBusy(false) }
  }
  const load = async (f: File | undefined) => {
    if (!f) return
    const t = (await f.slice(0, 5_000_000).text())
    setText(t.length > 20000 ? t.slice(0, 20000) : t)
    await run(t)
  }
  return (
    <div className="space-y-3">
      <textarea value={text} onChange={(e) => setText(e.target.value)} rows={5} spellCheck={false}
        placeholder="Paste one SLE or RLC message per line (with or without the 362-byte admin data)…"
        className="adv-field w-full p-3 font-mono text-xs" />
      <div className="flex flex-wrap gap-2">
        <Button onClick={() => void run(text)} disabled={busy || !text.trim()}>{busy ? 'Parsing…' : 'Parse'}</Button>
        <label className="btn-neo inline-flex cursor-pointer items-center gap-1.5 rounded-xl bg-gradient-primary px-4 py-2 text-sm font-bold text-white shadow-glow hover:brightness-110 hover:bg-gray-50">
          <FileUp className="h-4 w-4" /> Load file
          <input type="file" className="hidden" onChange={(e) => { void load(e.target.files?.[0]); e.target.value = '' }} />
        </label>
      </div>
      {out?.map((m, i) => (
        <div key={i} className="rounded-2xl border-2 border-primary/25 bg-gradient-to-br from-primary/5 to-transparent shadow-sm">
          <button className="flex w-full items-center justify-between gap-2 px-3 py-2 text-start text-sm" onClick={() => setOpen(open === i ? null : i)}>
            <span className="font-semibold">Line {m.line}: {m.family ? `${m.family}-${m.message_type} · ${m.title}` : 'Unrecognised'}</span>
            <span className="text-xs text-gray-500">{m.error ?? `${m.length} bytes${m.admin_data ? ' + 362 admin' : ''} · ${m.fields.length} fields`}</span>
          </button>
          {open === i && m.fields.length > 0 && <ParsedFields fields={m.fields} />}
        </div>
      ))}
      <AdminParser />
    </div>
  )
}

const GROUP_TONES = ['violet', 'sky', 'emerald', 'amber'] as const
const toneOf = (g: string) => { let h = 0; for (const c of g || '') h = (h * 31 + c.charCodeAt(0)) >>> 0; return GROUP_TONES[h % GROUP_TONES.length] }
const lastPart = (k: string) => k.split('_').pop() ?? k

/** Parsed message → fields grouped by section, each a card; hover / focus shows description, name, position, length and type. */
function ParsedFields({ fields }: { fields: ParsedField[] }) {
  const [onlyFilled, setOnlyFilled] = useState(false)
  const groups = useMemo(() => {
    const g = new Map<string, ParsedField[]>()
    for (const f of fields) {
      if (onlyFilled && (f.value.trim() === '' || /^0+$/.test(f.value.trim()))) continue
      const k = f.group || 'Message'
      g.set(k, [...(g.get(k) ?? []), f])
    }
    return [...g.entries()]
  }, [fields, onlyFilled])
  return (
    <div className="space-y-3 border-t border-gray-100 p-3">
      <label className="inline-flex cursor-pointer items-center gap-1.5 text-xs text-gray-600">
        <input type="checkbox" checked={onlyFilled} onChange={(e) => setOnlyFilled(e.target.checked)} /> Hide empty / zero fields
      </label>
      {groups.map(([g, list], gi) => (
        <section key={g}>
          <h4 className="mb-1.5 text-[11px] font-semibold uppercase tracking-wide text-gray-500">{g.replace(/_/g, ' › ')} <span className="font-normal normal-case text-gray-400">· {list.length}</span></h4>
          <div className="grid gap-2 sm:grid-cols-2 xl:grid-cols-3 2xl:grid-cols-4">
            {list.map((f) => {
              const empty = f.value.trim() === ''
              return (
                <FieldCard key={f.key} tone={GROUP_TONES[gi % GROUP_TONES.length]} meta={{ name: f.key.replace(/_/g, ' › '), group: f.group, offset: f.offset, length: f.length, type: f.type, description: f.description }}>
                  <div className={`truncate whitespace-pre rounded-md bg-gray-50 px-2 py-1 font-mono text-xs ${empty ? 'text-gray-400' : 'text-gray-900'}`}>
                    {empty ? '␣'.repeat(Math.min(f.value.length, 12)) || '—' : f.value}
                  </div>
                  <div className="mt-1 truncate text-[10px] text-gray-400">{lastPart(f.key) !== f.key ? lastPart(f.key) : f.description}</div>
                </FieldCard>
              )
            })}
          </div>
        </section>
      ))}
    </div>
  )
}

interface AdminDesc { checks?: WireCheck[]; type: string; known: boolean; title: string; role: string; length: number; expected_size: number | null; size_ok: boolean | null; hex: string; fields: { name: string; offset: number; length: number; enc: string; help: string; value: string; present: boolean }[]; nested?: AdminDesc }

/** Decode one admin-data block (text for the ASCII types, hex for the binary ones). */
function AdminParser() {
  const [mode, setMode] = useState<'text' | 'hex'>('text')
  const [src, setSrc] = useState('')
  const [d, setD] = useState<AdminDesc | null>(null)
  const [err, setErr] = useState('')
  const run = async () => {
    setErr('')
    try { setD(await apiFetch<AdminDesc>('/api/admin-data/parse', { method: 'POST', body: mode === 'hex' ? { hex: src } : { text: src } })) }
    catch (e) { setD(null); setErr(e instanceof Error ? e.message : 'Could not parse') }
  }
  return (
    <div className="space-y-2 rounded-2xl border-2 border-primary/25 bg-gradient-to-br from-primary/5 to-transparent p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="text-sm font-extrabold text-primary">Parse an admin-data block</div>
        <div className="flex gap-1 rounded-xl border-2 border-primary/30 bg-primary/5 p-1 text-xs">
          {(['text', 'hex'] as const).map((m) => (
            <button key={m} type="button" onClick={() => setMode(m)} className={`rounded-lg px-3 py-1 font-bold ${mode === m ? 'bg-fill-primary text-white shadow-md' : 'text-gray-700 hover:bg-primary/10'}`}>{m === 'text' ? 'Text (E0, M0, A1…)' : 'Hex (B3, B4…)'}</button>
          ))}
        </div>
      </div>
      <textarea value={src} onChange={(e) => setSrc(e.target.value)} rows={2} spellCheck={false}
        placeholder={mode === 'hex' ? 'e.g. 42 33 30 30 30 …  (the bytes of a binary block)' : 'Paste the admin bytes as text: first two characters are the type (M0, E0, A1…)'}
        className="adv-field w-full p-3 font-mono text-xs" />
      <Button size="sm" onClick={() => void run()} disabled={!src.trim()}>Parse admin data</Button>
      {err && <p className="text-xs text-rose-600">{err}</p>}
      {d && <AdminResult d={d} />}
    </div>
  )
}

function AdminResult({ d }: { d: AdminDesc }) {
  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-2 text-xs">
        <b>{d.known ? d.title : `Unknown type "${d.type}"`}</b>
        <span className="rounded bg-gray-100 px-1.5 py-0.5 font-mono text-[10px]">{d.length} bytes</span>
        {d.expected_size != null && <span className={`rounded px-1.5 py-0.5 text-[10px] font-semibold ${d.size_ok ? 'bg-emerald-100 text-emerald-800' : 'bg-rose-100 text-rose-800'}`}>{d.size_ok ? 'size correct' : `the hub expects exactly ${d.expected_size} bytes`}</span>}
      </div>
      {d.role && <p className="text-xs text-gray-600">{d.role}</p>}
      <WireChecks checks={d.checks} />
      <div className="grid gap-2 sm:grid-cols-2 xl:grid-cols-3 2xl:grid-cols-4">
        {d.fields.map((f) => (
          <FieldCard key={f.name + f.offset} meta={{ name: f.name, offset: f.offset, length: f.length, type: f.enc, description: f.help }}>
            <div className={`truncate whitespace-pre rounded-md bg-gray-50 px-2 py-1 font-mono text-xs ${f.present ? '' : 'text-rose-500'}`}>{f.present ? (f.value || '␣') : 'missing (block too short)'}</div>
          </FieldCard>
        ))}
      </div>
      {d.nested && <div className="rounded-lg border border-dashed border-violet-300 p-2"><div className="mb-1 text-[11px] font-semibold text-gray-500">Embedded header (Ett)</div><AdminResult d={d.nested} /></div>}
    </div>
  )
}

type AdvMode = 'build' | 'parse' | 'send' | 'feed'
const ADV_TABS: { id: AdvMode; label: string; icon: typeof Hammer }[] = [
  { id: 'build', label: 'Build a message', icon: Hammer },
  { id: 'parse', label: 'Parse messages', icon: ScanSearch },
  { id: 'send', label: 'Send to hub', icon: Send },
  { id: 'feed', label: 'Live feed', icon: Radio },
]

export function AdvancedGenerator() {
  const [mode, setMode] = useState<AdvMode>('build')
  const [draft, setDraft] = useState('')                       // messages waiting in the Send tab
  const [admin, setAdmin] = useState<AdminSpec>(DEFAULT_ADMIN)  // admin data chosen once, used by Build preview and Send
  return (
    <Card className="adv-ui border-t-4 border-t-fuchsia-400">
      <CardContent className="space-y-4 pt-5">
        <SubTabs id="advanced-mode" label="Advanced mode" value={mode} onChange={setMode} vertical
          tabs={ADV_TABS.map((t) => ({ id: t.id, label: t.label, icon: t.icon, badge: t.id === 'send' && draft.trim() ? <span className="rounded-full bg-violet-600 px-1.5 text-[10px] font-bold leading-4 text-white">{draft.split('\n').filter((l) => l.trim()).length}</span> : undefined }))}>
        <div className="min-h-[420px] min-w-0">
        <m.div key={mode} initial={{ opacity: 0 }} animate={{ opacity: 1 }} transition={{ duration: 0.16, ease: 'easeOut' }}>
        {mode === 'build' && <MessageBuilder admin={admin} setAdmin={setAdmin} onUse={(raw) => { setDraft((d) => (d ? d + '\n' : '') + raw); setMode('send'); toast.success('Added to Send to hub') }} />}
        {mode === 'parse' && <MessageParser />}
        {mode === 'send' && <SendPanel text={draft} setText={setDraft} admin={admin} setAdmin={setAdmin} />}
        {mode === 'feed' && <LiveFeed />}
        </m.div>
        </div>
        </SubTabs>
      </CardContent>
    </Card>
  )
}

function MessageBuilder({ admin, setAdmin, onUse }: { admin: AdminSpec; setAdmin: (a: AdminSpec) => void; onUse: (raw: string) => void }) {
  const cat = useQuery({ queryKey: ['msggen-catalog'], queryFn: () => apiFetch<Catalog>('/api/msggen/catalog'), staleTime: 3_600_000 })
  const [family, setFamily] = useState('SLE')
  const [type, setType] = useState('')
  const [vals, setVals] = useState<Record<string, string>>({})
  const [filter, setFilter] = useState('')
  const [changedOnly, setChangedOnly] = useState(false)
  const [built, setBuilt] = useState<Built | null>(null)
  const [repeats, setRepeats] = useState<Record<string, number>>({})      // how many times each repeating field is present (default 1)
  // a plain A / V order has no sell-side block; the cross fields belong to a cross order (side 2): the side chosen in the ISensOM field decides
  const side = type === '0001' || type === '0002' ? (['A', 'V', '2'].includes((vals['ISensOM'] ?? '').trim()) ? vals['ISensOM'].trim() : 'A') : 'A'
  const repeatsJson = JSON.stringify(repeats)

  const fam = cat.data?.families.find((f) => f.id === family)
  const tpl = useQuery({
    queryKey: ['msggen-template', family, type, side, repeatsJson], enabled: !!type && !!fam?.available, placeholderData: (prev) => prev,
    queryFn: () => apiFetch<Template>(`/api/msggen/template/${family}/${type}?side=${side}&repeats=${encodeURIComponent(repeatsJson)}`),
  })
  useEffect(() => { setType(''); setBuilt(null); setRepeats({}) }, [family])
  useEffect(() => { setVals({}); setRepeats({}) }, [type])
  // a new field list (another side, another repeat count) keeps what was typed for the fields that are still there and starts the new ones at their defaults
  useEffect(() => { if (tpl.data) setVals((old) => Object.fromEntries(Object.entries(tpl.data!.defaults).map(([k, d]) => [k, k in old && k !== 'ZProdCpsTran' ? old[k] : d]))) }, [tpl.data])
  useEffect(() => {
    if (!tpl.data || !type) return
    const h = setTimeout(() => {
      apiFetch<Built>('/api/msggen/build', { method: 'POST', body: { family, message_type: type, values: vals, side, repeats } }).then(setBuilt).catch(() => undefined)
    }, 200)
    return () => clearTimeout(h)
  }, [vals, tpl.data, family, type, side, repeats])

  const shown = useMemo(() => {
    const q = filter.trim().toLowerCase()
    const base = tpl.data?.defaults ?? {}
    return (tpl.data?.fields ?? []).filter((f) => (!q || f.key.toLowerCase().includes(q) || f.description.toLowerCase().includes(q)) && (!changedOnly || (vals[f.key] ?? '') !== (base[f.key] ?? '')))
  }, [tpl.data, filter, changedOnly, vals])
  const changed = useMemo(() => (tpl.data ? tpl.data.fields.filter((f) => (vals[f.key] ?? '') !== (tpl.data!.defaults[f.key] ?? '')).length : 0), [tpl.data, vals])

  const save = () => {
    if (!built) return
    const url = URL.createObjectURL(new Blob([built.raw + '\n'], { type: 'text/plain' }))
    const a = document.createElement('a'); a.href = url; a.download = `${family}-${type}.txt`; a.click(); URL.revokeObjectURL(url)
  }

  return (
    <div className="space-y-4">
        <div className="flex flex-wrap items-end gap-3">
          <div className="w-36 shrink-0">
            <div className="mb-1.5 inline-flex rounded-md bg-primary/15 px-2 py-0.5 text-[11px] font-extrabold uppercase tracking-wide text-primary">Message family</div>
            <Combobox size="sm" value={family} onChange={setFamily} searchable
              options={(cat.data?.families ?? []).map((f) => ({ value: f.id, label: f.label, hint: f.available ? `${f.messages.length} messages` : 'specification pending' }))} />
          </div>
          <div className="w-full max-w-sm shrink-0">
            <div className="mb-1.5 inline-flex rounded-md bg-primary/15 px-2 py-0.5 text-[11px] font-extrabold uppercase tracking-wide text-primary">Message type</div>
            <Combobox size="sm" value={type} onChange={setType} searchable disabled={!fam?.available} placeholder={fam?.available ? 'Search a message type…' : 'Not available yet'}
              options={(fam?.messages ?? []).map((mm) => ({ value: mm.type, label: `${mm.type} — ${mm.title}` }))} />
          </div>
        </div>
        {fam && !fam.available && (
          <div className="rounded-lg bg-amber-50 px-3 py-2 text-xs text-amber-800">{fam.label} messages need their specification before they can be listed here.</div>
        )}
        {fam?.available && !type && (
          <div className="flex min-h-[120px] items-center justify-center rounded-2xl border-2 border-dashed border-primary/40 bg-primary/5 p-6 text-center text-sm">
            <div className="font-semibold text-gray-800">Choose a message type to start</div>
          </div>
        )}
        {type && tpl.isLoading && <p className="text-sm text-gray-500">Loading the field list…</p>}
        {type && tpl.isError && <p className="text-sm text-danger">Could not load this message type: {(tpl.error as Error).message}</p>}
        {tpl.data && (
          <>
            <div className="flex flex-wrap items-center gap-2">
              <div className="relative min-w-[14rem] flex-1">
                <Search className="pointer-events-none absolute start-2.5 top-2.5 h-4 w-4 text-gray-400" />
                <Input className="adv-field ps-8" placeholder="Filter fields…" value={filter} onChange={(e) => setFilter(e.target.value)} />
              </div>
              <label className="inline-flex cursor-pointer items-center gap-1.5 text-xs text-gray-600"><input type="checkbox" checked={changedOnly} onChange={(e) => setChangedOnly(e.target.checked)} /> Only fields I changed ({changed} of {tpl.data.fields.length})</label>
              <Button variant="outline" disabled={changed === 0} onClick={() => setVals(tpl.data!.defaults)}>Reset to zeros</Button>
            </div>
            {shown.length === 0 && <p className="rounded-lg bg-muted p-3 text-center text-sm text-gray-600">{changedOnly && !filter ? 'You have not changed any field yet.' : 'No field matches the filter.'}</p>}
            <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
              {shown.map((f) => {
                const grp = tpl.data!.groups.find((g) => g.names.some((n) => f.key.startsWith(`${n}[0]`)) && !tpl.data!.fields.some((x) => x !== f && x.offset < f.offset && g.names.some((n) => x.key.startsWith(`${n}[0]`))))
                return (
                <Fragment key={f.key}>
                {grp && (
                  <div className="col-span-full flex flex-wrap items-center gap-3 rounded-xl border-2 border-dashed border-primary/40 bg-primary/5 px-3 py-2">
                    <Repeat2 className="h-4 w-4 text-primary" aria-hidden />
                    <span className="text-sm font-extrabold">{grp.description || grp.name}</span>
                    <span className="text-xs text-gray-500">repeated up to {grp.max} times — how many in this message:</span>
                    <input type="number" min={1} max={grp.max} value={repeats[grp.name] ?? grp.count} data-ds="off" aria-label={`How many times ${grp.description || grp.name} is repeated`}
                      className="h-8 w-20 rounded-lg border border-input bg-surface px-2 text-center font-bold" onChange={(e) => { const n = Math.max(1, Math.min(grp.max, parseInt(e.target.value, 10) || 1)); setRepeats((r) => ({ ...r, [grp.name]: n })) }} />
                    <span className="text-[11px] text-gray-500">{grp.names.length > 1 ? `drives ${grp.names.join(' and ')}` : `${grp.length} bytes each`}</span>
                  </div>
                )}
                <FieldCard tone={toneOf(f.group)} meta={{ name: f.key.replace(/_/g, ' › '), group: f.group, offset: f.offset, length: f.length, type: f.type, description: f.description }}>
                  {(() => {
                    const meta = enumFor(f.key, f.name)
                    const set = (raw: string) => setVals((v) => ({ ...v, [f.key]: f.type === 'numeric' ? raw.replace(/\D/g, '') : raw }))
                    return meta ? (
                      <EnumPick meta={meta} value={(vals[f.key] ?? '').replace(/\s+$/, '')} length={f.length} limitSet={/[1-9]/.test(vals['PLimSaiOM_QMt'] ?? '')} onChange={set} />
                    ) : (
                      <Input className="adv-field h-9 font-mono text-xs" maxLength={f.length} inputMode={f.type === 'numeric' ? 'numeric' : undefined} value={vals[f.key] ?? ''} onChange={(e) => set(e.target.value)} />
                    )
                  })()}
                  <div className="mt-1 truncate text-[10px] text-gray-400">{f.description}</div>
                </FieldCard>
                </Fragment>
              )})}
            </div>
            <AdminDataEditor value={admin} onChange={setAdmin} />
            <div>
              <div className="mb-1 flex items-center justify-between text-xs text-gray-500">
                <span>Raw message: admin data (362 bytes, spaces here) + {built?.app_length ?? '…'} bytes of fields ({built?.total_length ?? '…'} total). The admin data you pick above is applied when you send.</span>
                <span className="flex gap-2">
                  <Button size="sm" variant="outline" disabled={!built} onClick={() => { void copyWithToast(built!.raw) }}><Copy className="h-3.5 w-3.5" /> Copy</Button>
                  <Button size="sm" variant="outline" disabled={!built} onClick={save}><Download className="h-3.5 w-3.5" /> Save .txt</Button>
                  <Button size="sm" disabled={!built} onClick={() => onUse(built!.raw)}><Send className="h-3.5 w-3.5" /> Use in Send to hub</Button>
                </span>
              </div>
              <pre className="max-h-40 overflow-auto whitespace-pre-wrap break-all rounded-lg bg-slate-900 p-3 font-mono text-[11px] text-emerald-200">
                {built ? `${'·'.repeat(362)}|${built.app_data}` : ''}
              </pre>
              <div className="mt-1 flex items-center gap-1 text-[10px] text-gray-400">Dots = admin data <Hint>The dots stand for the 362 admin-data spaces (shown as dots only on screen; the copied/saved message contains real spaces).</Hint></div>
            </div>
          </>
        )}
    </div>
  )
}
