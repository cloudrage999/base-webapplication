import { Hint } from '@/components/ui/hint'
import { useEffect, useMemo, useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Info, Radio, Send, Trash2 } from 'lucide-react'
import { toast } from 'sonner'
import { apiFetch } from '@/lib/api'
import { wsManager } from '@/lib/websocket'
import { useSessionStore } from '@/store/session'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { EnumPick } from '@/features/orders/OrderParts'
import { FieldCard } from '@/components/ui/FieldCard'
import { confirmDialog } from '@/store/confirm'
import { copyWithToast } from '@/lib/clipboard'

// ---------------------------------------------------------------- admin data editor ---------------------------------------------

export interface AdminSpec {
  type: string                        // AUTO | M0 | E0 | E1 | A1 | A2 | G0 | B1..B5 | RR | RAW
  fields: Record<string, string>
  raw: string
  on_member: string
  nested?: { type: string; fields: Record<string, string> }
}
export const DEFAULT_ADMIN: AdminSpec = { type: 'AUTO', fields: {}, raw: 'E0{MSGID}{SENDTIME}', on_member: '' }

// Hub domains (MMTP Expert Guide): the class a message belongs to. P, M and S address a destination; the rest are hub-internal.
const DOMAIN_ENUM = { options: [['P', 'public'], ['M', 'member'], ['S', 'subscriber'], ['I', 'intermediate'], ['X', 'internal'], ['R', 'rejected'], ['L', 'lost'], ['A', 'start of extent'], ['Z', 'end of extent']].map(([value, w]) => ({ value, label: `${value} — ${w}` })) }
interface LField { name: string; offset: number; length: number; enc: string; auto: string; help: string }
export interface WireCheck { ok: boolean | null; text: string }
interface LayoutInfo { title: string; size: number; verified: boolean; evidence?: string; documented: boolean; family: string; status: string; role: string; fields: LField[] }
interface Layouts { types: string[]; max_bytes: number; layouts: Record<string, LayoutInfo> }
interface PField { name: string; offset: number; length: number; enc: string; help: string; value: string }
interface Preview { checks?: WireCheck[]; type: string; known: boolean; length: number; text: string; hex: string; size_ok: boolean | null; expected_size: number | null; fields: PField[]; error?: string }

export function specBody(a: AdminSpec): { admin: Record<string, unknown>; on_member: string } {
  return { admin: { type: a.type, fields: a.fields, raw: a.raw, nested: a.nested }, on_member: a.on_member }
}

const ASCII_TYPES = ['M0', 'E0', 'E1', 'A1', 'A2', 'G0']
const BIN_TYPES = ['B3', 'B2', 'B4', 'B5', 'B1', 'RR']
const STATUS: Record<string, { label: string; cls: string }> = {
  ok: { label: 'documented', cls: 'bg-emerald-100 text-emerald-800' },
  deprecated: { label: 'deprecated', cls: 'bg-amber-100 text-amber-800' },
  'needs-negotiation': { label: 'needs binary option #6', cls: 'bg-sky-100 text-sky-800' },
  'output-only': { label: 'hub → client', cls: 'bg-violet-100 text-violet-800' },
  rare: { label: 'rare', cls: 'bg-gray-100 text-gray-600' },
  custom: { label: 'custom', cls: 'bg-amber-100 text-amber-800' },
}

/** Coloured byte map of the block: one segment per field, width proportional to its length. */
function ByteMap({ fields, size }: { fields: PField[]; size: number }) {
  const tones = ['bg-violet-400', 'bg-sky-400', 'bg-emerald-400', 'bg-amber-400', 'bg-rose-400', 'bg-teal-400']
  return (
    <div className="flex h-6 overflow-hidden rounded-md border border-gray-200 bg-gray-100" aria-label={`Admin block of ${size} bytes`}>
      {fields.map((f, i) => (
        <div key={f.name + f.offset} style={{ width: `${(f.length / size) * 100}%` }} title={`${f.name} @${f.offset} · ${f.length}`}
          className={`flex items-center justify-center overflow-hidden border-e border-white/60 text-[9px] font-semibold text-white ${/^Filler/.test(f.name) ? 'bg-gray-300' : tones[i % tones.length]}`}>
          {f.length * 100 / size > 7 ? f.name : ''}
        </div>
      ))}
    </div>
  )
}

// Last preview per admin spec. The editor is unmounted when you leave the Send to hub tab; without this it came back empty and only
// filled after the 250 ms typing debounce plus a server round trip. A remembered preview shows at once and is refreshed behind it.
/** Rules of the MMTP Expert Guide applied to one admin block: green = satisfied, red = the hub / CAP would refuse it, grey = good to know. */
export function WireChecks({ checks }: { checks?: WireCheck[] }) {
  if (!checks?.length) return null
  const bad = checks.filter((c) => c.ok === false).length
  return (
    <details open={bad > 0} className={`rounded-lg border p-2 text-[11px] ${bad ? 'border-rose-300 bg-rose-50/70' : 'border-emerald-300/60 bg-emerald-50/50'}`}>
      <summary className="cursor-pointer select-none font-semibold">{bad ? `${bad} protocol problem${bad > 1 ? 's' : ''} (the hub or CAP would refuse this block)` : 'Protocol checks passed'} <span className="font-normal text-gray-500">· from the MMTP Expert Guide</span></summary>
      <ul className="mt-1.5 space-y-1">
        {checks.map((c, i) => (
          <li key={i} className="flex items-start gap-1.5">
            <span className={`mt-0.5 inline-block h-3.5 w-3.5 shrink-0 rounded-full text-center text-[9px] font-bold leading-[14px] text-white ${c.ok === false ? 'bg-rose-500' : c.ok ? 'bg-emerald-500' : 'bg-slate-400'}`}>{c.ok === false ? '!' : c.ok ? '✓' : 'i'}</span>
            <span className={c.ok === false ? 'font-medium text-rose-700' : ''}>{c.text}</span>
          </li>
        ))}
      </ul>
    </details>
  )
}

const previewCache = new Map<string, Preview>()
const specKey = (v: AdminSpec) => JSON.stringify(specBody(v))
const rememberPreview = (k: string, p: Preview) => { if (previewCache.size >= 50) previewCache.delete(previewCache.keys().next().value as string); previewCache.set(k, p) }

export function AdminDataEditor({ value, onChange }: { value: AdminSpec; onChange: (v: AdminSpec) => void }) {
  const lay = useQuery({ queryKey: ['admin-layouts'], queryFn: () => apiFetch<Layouts>('/api/admin-data/layouts'), staleTime: 600_000 })
  const [prev, setPrev] = useState<Preview | null>(() => previewCache.get(specKey(value)) ?? null)
  const firstRun = useRef(true)
  const [help, setHelp] = useState(false)
  const typ = value.type === 'AUTO' ? 'M0' : value.type
  const l = value.type === 'RAW' ? undefined : lay.data?.layouts[typ]
  const editable = value.type === 'AUTO' ? [] : (l?.fields ?? []).filter((f) => !f.auto && f.enc !== 'nested' && !/^Filler/.test(f.name))
  const nestedTypes = [...ASCII_TYPES.filter((t) => t !== 'G0'), ...BIN_TYPES]
  const nested = value.nested ?? { type: 'M0', fields: {} }
  const nl = lay.data?.layouts[nested.type]
  const nestedEditable = (nl?.fields ?? []).filter((f) => !f.auto && !/^Filler/.test(f.name))

  useEffect(() => {
    const key = specKey(value)
    const cached = previewCache.get(key)
    if (cached) setPrev(cached)
    let live = true
    const run = () => {
      apiFetch<Preview>('/api/admin-data/preview', { method: 'POST', body: specBody(value) })
        .then((p) => { rememberPreview(key, p); if (live) setPrev(p) })
        .catch((e) => { if (live) setPrev({ type: '', known: false, length: 0, text: '', hex: '', fields: [], size_ok: null, expected_size: null, error: e instanceof Error ? e.message : String(e) }) })
    }
    // first fetch right away (mounting the tab); later ones wait out typing
    const h = setTimeout(run, firstRun.current ? 0 : 250)
    firstRun.current = false
    return () => { live = false; clearTimeout(h) }
  }, [value])

  const pick = (t: string) => onChange({ ...value, type: t, fields: {} })
  const chip = (t: string, label?: string) => {
    const li = lay.data?.layouts[t]
    return (
      <button key={t} type="button" role="radio" aria-checked={value.type === t} onClick={() => pick(t)} title={li ? `${li.title} (${li.size} bytes)` : t}
        className={`rounded-md px-2.5 py-1 text-xs font-semibold ${value.type === t ? 'bg-violet-600 text-white shadow-sm' : 'text-gray-600 hover:bg-card'}`}>
        {label ?? t}{li && value.type !== t && <span className="ms-1 text-[9px] font-normal text-gray-400">{li.size}</span>}
      </button>
    )
  }
  const st = l ? STATUS[l.status] : undefined

  return (
    <div className="space-y-3 rounded-xl border border-gray-200 bg-card p-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="text-sm font-semibold">Admin data (MMTP envelope)</div>
        <button type="button" onClick={() => setHelp(!help)} className="inline-flex items-center gap-1 text-xs text-violet-600 hover:underline"><Info className="h-3.5 w-3.5" /> What is this?</button>
      </div>
      {help && (
        <div className="space-y-1.5 rounded-lg bg-violet-50 p-3 text-xs leading-relaxed text-violet-900">
          <p>Every DATA-MSG is <b>admin data (0–256 bytes) + application data (your SLE / RLC message)</b>. The first 2 bytes of the admin data are its <b>type</b>. For the 12 known types the size is fixed — a known type with a wrong size makes the hub answer <i>ERR-IND InvalidField</i> and drop the connection — so this editor always builds the exact size.</p>
          <p><b>ASCII types</b> (M0 · E0 · E1 · A1 · A2 · G0) are fixed-width text fields. <b>Binary types</b> (B1–B5, RR) carry big-endian numbers; the hub only accepts <b>B3</b> from a client and only sends <b>B4</b> back when binary admin data was negotiated (CONX-REQ option #6). Its access-control check understands only <b>M0, B3 and G0</b>; any other type is refused (ERR-IND 11).</p>
          <p>M0 is the layout proven on the wire by this application. The other layouts come from the hub source analysis (“Admin Data in MMTP”) and the MMTPx64Port header; they were not run against a live hub here — if your hub differs, correct them in Configuration › MMTP_ADMIN_LAYOUTS or use <b>Raw</b>.</p>
        </div>
      )}
      <div role="radiogroup" aria-label="Admin data type" className="space-y-1.5 rounded-lg border border-gray-200 bg-gray-50 p-1.5">
        <div className="flex flex-wrap items-center gap-1">
          <span className="w-16 shrink-0 ps-1 text-[10px] font-semibold uppercase tracking-wide text-gray-400">General</span>
          {chip('AUTO', 'Automatic')}{chip('RAW', 'Raw')}
        </div>
        <div className="flex flex-wrap items-center gap-1">
          <span className="w-16 shrink-0 ps-1 text-[10px] font-semibold uppercase tracking-wide text-gray-400">ASCII</span>
          {ASCII_TYPES.map((t) => chip(t))}
        </div>
        <div className="flex flex-wrap items-center gap-1">
          <span className="w-16 shrink-0 ps-1 text-[10px] font-semibold uppercase tracking-wide text-gray-400">Binary</span>
          {BIN_TYPES.map((t) => chip(t))}
        </div>
      </div>
      {value.type === 'AUTO' && <p className="text-xs text-gray-600">As this application has always sent it: an <b>M0</b> envelope with a fresh message id and the send time; the member / broker is taken from the order itself (SLE 0001 / 0002 / 0003; other messages: blank unless you type one).</p>}
      {value.type === 'RAW' && <p className="text-xs text-gray-600">Type every admin byte yourself (max 256). <code>{'{MSGID}'}</code> and <code>{'{SENDTIME}'}</code> are replaced for each message. Text only — use a typed binary layout for B-types.</p>}
      {l && value.type !== 'AUTO' && (
        <div className="space-y-1 rounded-lg bg-gray-50 p-2.5 text-xs">
          <div className="flex flex-wrap items-center gap-2">
            <b>{l.title}</b><span className="rounded bg-gray-200 px-1.5 py-0.5 font-mono text-[10px]">{l.size} bytes</span>
            {st && <span className={`rounded px-1.5 py-0.5 text-[10px] font-semibold ${st.cls}`}>{st.label}</span>}
            {!l.verified && value.type !== 'RAW' && <span className="rounded bg-sky-100 px-1.5 py-0.5 text-[10px] font-semibold text-sky-800" title="Offsets and sizes match the CAP and hub source code (MMTP Expert Guide, section 8). Not yet tried on a live hub from this application: a wrong byte makes the hub drop the session.">matches CAP + hub source</span>}
            {l.verified && <span className="rounded bg-emerald-100 px-1.5 py-0.5 text-[10px] font-semibold text-emerald-800">proven on the wire</span>}
          </div>
          <p className="leading-relaxed text-gray-600">{l.role}</p>
        </div>
      )}
      {l?.status === 'needs-negotiation' && <p className="flex items-center gap-1 rounded-lg bg-amber-50 p-2 text-[11px] text-amber-800">Binary admin data is not negotiated for this session. <Hint>Binary admin data is only accepted when the session negotiated option #6 (MmtpOptBinAdminDataAllowed). This application does not set that option when it logs in yet, so a hub that enforces it will refuse B-types.</Hint></p>}
      {value.type === 'RAW' ? (
        <textarea value={value.raw} onChange={(e) => onChange({ ...value, raw: e.target.value })} rows={3} spellCheck={false}
          className="w-full rounded-lg border border-gray-200 bg-card p-2 font-mono text-[11px] outline-none focus:border-violet-400" placeholder="E0{MSGID}{SENDTIME}…" />
      ) : value.type === 'AUTO' ? (
        <label className="block max-w-xs text-xs">
          <span className="font-semibold text-gray-700">Member / broker (OnMember)</span>
          <Input className="mt-1 font-mono" maxLength={9} placeholder="blank = the order's broker (SLE 0001/0002/0003)" value={value.on_member} onChange={(e) => onChange({ ...value, on_member: e.target.value })} />
        </label>
      ) : null}
      {editable.length > 0 && (
        <div className="grid gap-2 sm:grid-cols-2 xl:grid-cols-3">
          {editable.map((f) => {
            const numeric = f.enc !== 'a'
            return (
              <FieldCard key={f.name} meta={{ name: f.name, offset: f.offset, length: f.length, type: f.enc, description: f.help }}>
                {f.name === 'Domain' && f.length === 1 ? (
                  <EnumPick meta={DOMAIN_ENUM} value={(value.fields[f.name] ?? '').trim()} length={1} onChange={(v) => onChange({ ...value, fields: { ...value.fields, [f.name]: v } })} />
                ) : (
                  <Input className="h-8 font-mono text-xs" maxLength={numeric ? 20 : f.length} inputMode={numeric ? 'numeric' : undefined} value={value.fields[f.name] ?? ''}
                    placeholder={f.auto === 'now_us' ? 'blank = now (µs)' : numeric ? '0' : ''}
                    onChange={(e) => onChange({ ...value, fields: { ...value.fields, [f.name]: e.target.value } })} />
                )}
              </FieldCard>
            )
          })}
        </div>
      )}
      {value.type === 'G0' && (
        <div className="space-y-2 rounded-lg border border-dashed border-violet-300 p-2.5">
          <div className="flex flex-wrap items-center gap-2 text-xs">
            <b>Embedded header (Ett, 128 bytes at offset 127)</b>
            <select value={nested.type} onChange={(e) => onChange({ ...value, nested: { type: e.target.value, fields: {} } })} className="adv-field px-2 py-1.5 text-xs">
              {nestedTypes.map((t) => <option key={t} value={t}>{t}</option>)}
            </select>
            <span className="text-gray-500">A G0 cannot wrap another G0.</span>
          </div>
          <div className="grid gap-2 sm:grid-cols-2 xl:grid-cols-3">
            {nestedEditable.map((f) => (
              <FieldCard key={f.name} tone="sky" meta={{ name: f.name, offset: f.offset, length: f.length, type: f.enc, description: f.help }}>
                <Input className="h-8 font-mono text-xs" maxLength={f.enc === 'a' ? f.length : 20} value={nested.fields[f.name] ?? ''}
                  onChange={(e) => onChange({ ...value, nested: { ...nested, fields: { ...nested.fields, [f.name]: e.target.value } } })} />
              </FieldCard>
            ))}
          </div>
        </div>
      )}
      <div className="space-y-1.5">
        <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-gray-500">
          <span>Preview of the admin bytes — {prev?.length ?? '…'} bytes{prev?.expected_size ? ` (type size ${prev.expected_size}${prev.size_ok ? ' ✓' : ' ✗'})` : ''}; the first message uses id 000001</span>
          {prev?.hex && <button type="button" className="text-violet-600 hover:underline" onClick={() => { void copyWithToast(prev.hex, 'Hex copied') }}>Copy hex</button>}
        </div>
        {prev?.error && <p className="text-xs text-rose-600">{prev.error}</p>}
        <WireChecks checks={prev?.checks} />
        {prev && prev.fields.length > 0 && <ByteMap fields={prev.fields} size={Math.max(prev.length, 1)} />}
        <pre className="max-h-28 overflow-auto whitespace-pre-wrap break-all rounded-lg bg-slate-900 p-2 font-mono text-[11px] text-sky-200">{prev?.text?.replace(/ /g, '·') ?? ''}</pre>
      </div>
    </div>
  )
}

// ---------------------------------------------------------------- send ----------------------------------------------------------

interface SendResult { ok: boolean; error: string; family: string; message_type: string; length: number }

export function SendPanel({ text, setText, admin, setAdmin }: { text: string; setText: (s: string) => void; admin: AdminSpec; setAdmin: (a: AdminSpec) => void }) {
  const hub = useSessionStore((s) => s.currentHubName)
  const connected = useSessionStore((s) => s.hubConnected)
  const [busy, setBusy] = useState(false)
  const [res, setRes] = useState<{ sent: number; failed: number; results: SendResult[] } | null>(null)
  const lines = useMemo(() => text.split('\n').filter((l) => l.trim()), [text])
  const send = async () => {
    setBusy(true)
    try {
      const post = (confirm: boolean) => apiFetch<{ sent: number; failed: number; results: SendResult[] }>('/api/hub/send-raw', {
        method: 'POST', body: { hub_name: hub, messages: lines.map((t) => ({ text: t })), ...specBody(admin), ...(confirm ? { confirm_risky: true } : {}) },
      })
      // ask first (same rules the server enforces), so a risky type never produces a failed request
      let risks: string[] = []
      if (!['AUTO', 'M0', 'E0'].includes(String(admin.type).toUpperCase())) {
        try {
          risks = (await apiFetch<{ risks?: string[] }>('/api/admin-data/preview', { method: 'POST', body: specBody(admin) })).risks ?? []
        } catch { /* the send below still gets the server's answer */ }
      }
      const ask = (reasons: string[]) => confirmDialog({
        title: 'This admin data can disconnect your session',
        message: reasons.map((x) => `• ${x.trim()}`).join('\n') + '\n\nAutomatic, M0 and E0 are the types a CAP accepts. Send anyway?',
        confirmLabel: 'Send anyway', destructive: true,
      })
      if (risks.length && !(await ask(risks))) return
      let r: { sent: number; failed: number; results: SendResult[] }
      try {
        r = await post(risks.length > 0)
      } catch (e) {
        // an admin type that can get the session dropped: the server lists why; send only after the user agrees
        const msg = e instanceof Error ? e.message : ''
        if (!msg.startsWith('confirm_required:')) throw e
        if (!(await ask(msg.replace('confirm_required:', '').split(' | ')))) return
        r = await post(true)
      }
      setRes(r)
      if (r.failed) toast.warning(`${r.sent} sent, ${r.failed} not sent`)
      else toast.success(`${r.sent} message${r.sent === 1 ? '' : 's'} sent`)
    } catch (e) { toast.error(e instanceof Error ? e.message : 'Send failed') } finally { setBusy(false) }
  }
  return (
    <div className="space-y-3">
      <AdminDataEditor value={admin} onChange={setAdmin} />
      <textarea value={text} onChange={(e) => setText(e.target.value)} rows={6} spellCheck={false}
        placeholder="One message per line – SLE or RLC, as built in the Build tab or pasted (a leading 362-space admin area is ignored: the admin data above is what is sent)."
        className="w-full rounded-lg border border-gray-200 bg-card p-2 font-mono text-[11px] outline-none focus:border-violet-400" />
      <div className="flex flex-wrap items-center gap-3">
        <Button onClick={() => void send()} disabled={busy || !connected || !hub || lines.length === 0}>
          <Send className="h-4 w-4" /> {busy ? 'Sending…' : `Send ${lines.length || ''} to ${hub || 'hub'}`}
        </Button>
        <span className="text-xs text-gray-500">{!connected ? 'Connect a hub with a sender first (Configuration).' : 'The hub may refuse or answer nothing for a message type your login may not send – that is shown in the hub, not here.'}</span>
      </div>
      {res && (
        <div className="max-h-48 overflow-auto rounded-lg border border-gray-200 text-xs">
          {res.results.map((r, i) => (
            <div key={i} className={`flex justify-between gap-2 border-b border-gray-50 px-3 py-1 ${r.ok ? '' : 'bg-rose-50 text-rose-700'}`}>
              <span>#{i + 1} {r.family}{r.message_type ? `-${r.message_type}` : ''} · {r.length} bytes</span><span>{r.ok ? 'sent' : r.error}</span>
            </div>
          ))}
        </div>
      )}
    </div>
  )
}

// ---------------------------------------------------------------- live feed -------------------------------------------------------

interface FeedRow { seq: number; t: number; family: string; message_type: string; title?: string; length: number; text: string; fields?: { key: string; value: string; offset: number; length: number; description: string }[] }
interface Tick { total: number; rate: number; counts: Record<string, number> }

export function LiveFeed() {
  const hub = useSessionStore((s) => s.currentHubName)
  const connected = useSessionStore((s) => s.hubConnected)
  const [tick, setTick] = useState<Tick | null>(null)
  const [rows, setRows] = useState<FeedRow[]>([])
  const [sel, setSel] = useState<string>('')
  const [open, setOpen] = useState<number | null>(null)
  const selRef = useRef(sel)
  selRef.current = sel

  // polling runs only while a receiver-only session exists (the server says so; a feed tick says it again) and the page is visible
  const [tap, setTap] = useState(true)
  useEffect(() => wsManager.subscribe('feed_tick', (m) => {
    if (m.hub_name && m.hub_name !== hub) return
    setTap(true)
    setTick({ total: Number(m.total), rate: Number(m.rate), counts: (m.counts ?? {}) as Record<string, number> })
  }), [hub])

  const load = async () => {
    if (!hub || document.hidden) return
    const [fam, typ] = selRef.current ? selRef.current.split(':') : ['', '']
    try {
      const r = await apiFetch<{ tap?: boolean; messages: FeedRow[] }>(`/api/feed/${encodeURIComponent(hub)}/recent?limit=60&family=${encodeURIComponent(fam)}&message_type=${encodeURIComponent(typ ?? '')}`)
      setRows(r.messages)
      if (r.tap === false) setTap(false)
    } catch { setRows([]) }
  }
  useEffect(() => { setTap(true) }, [hub, connected])
  useEffect(() => { if (!connected || !tap) return; void load(); const h = setInterval(() => void load(), 2000); return () => clearInterval(h) }, [hub, connected, sel, tap])  // eslint-disable-line react-hooks/exhaustive-deps

  const kinds = Object.entries(tick?.counts ?? {}).sort((a, b) => b[1] - a[1])
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-3 rounded-lg border border-gray-200 bg-card p-3 text-sm">
        <Radio className="h-4 w-4 text-emerald-500" />
        <span className="font-semibold">{tick ? `${tick.total.toLocaleString()} received` : 'Waiting for messages…'}</span>
        {tick && <span className="text-gray-500">{tick.rate.toLocaleString()} msg/s</span>}
        <span className="ms-auto flex gap-2">
          <Button size="sm" variant="outline" onClick={() => { void apiFetch(`/api/feed/${encodeURIComponent(hub)}/clear`, { method: 'POST' }).then(() => { setRows([]); setTick(null) }) }}><Trash2 className="h-3.5 w-3.5" /> Clear</Button>
        </span>
      </div>
      {!connected && <div className="flex items-center gap-1 rounded-lg bg-amber-50 px-3 py-2 text-xs text-amber-800">Connect a “Receiver only” hub to watch its feed. <Hint>Connect a hub configured as “Receiver only” to watch what the hub routes to you. (A hub with both sides feeds the order pipeline instead.)</Hint></div>}
      <div className="flex flex-wrap gap-1.5">
        <button type="button" onClick={() => setSel('')} className={`rounded-full border px-2.5 py-0.5 text-xs ${sel === '' ? 'border-violet-500 bg-violet-600 text-white' : 'border-gray-200 bg-card hover:bg-gray-50'}`}>All</button>
        {kinds.map(([k, n]) => (
          <button key={k} type="button" onClick={() => setSel(k)} className={`rounded-full border px-2.5 py-0.5 text-xs ${sel === k ? 'border-violet-500 bg-violet-600 text-white' : 'border-gray-200 bg-card hover:bg-gray-50'}`}>{k.replace(':', '-')} · {n.toLocaleString()}</button>
        ))}
      </div>
      <div className="max-h-[28rem] overflow-auto rounded-lg border border-gray-200 bg-card">
        {rows.map((r) => (
          <div key={r.seq} className="border-b border-gray-50">
            <button className="flex w-full items-center justify-between gap-3 px-3 py-1.5 text-start text-xs" onClick={() => setOpen(open === r.seq ? null : r.seq)}>
              <span className="font-semibold">#{r.seq} {r.family}-{r.message_type} <span className="font-normal text-gray-500">{r.title}</span></span>
              <span className="truncate font-mono text-[10px] text-gray-400" dir="ltr">{r.text.slice(0, 60)}</span>
            </button>
            {open === r.seq && r.fields && (
              <table className="w-full text-start text-[11px]"><tbody>
                {r.fields.map((f) => (<tr key={f.key} className="border-t border-gray-50"><td className="px-3 py-0.5 font-medium">{f.key.replace(/_/g, ' › ')}</td><td className="whitespace-pre px-2 font-mono">{f.value.trim() === '' ? '␣' : f.value}</td><td className="px-2 text-gray-400">@{f.offset}·{f.length}</td></tr>))}
              </tbody></table>
            )}
          </div>
        ))}
        {rows.length === 0 && <div className="p-4 text-center text-xs text-gray-400">No messages yet.</div>}
      </div>
    </div>
  )
}
