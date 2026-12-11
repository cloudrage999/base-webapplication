import { memo, useState } from 'react'
import type { MutableRefObject } from 'react'
import { m } from 'motion/react'
import { Ban, Code2, EyeOff, PenSquare, ScanSearch } from 'lucide-react'
import { apiFetch } from '@/lib/api'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Combobox } from '@/components/ui/pickers'
import { GEN_ENUM_FIELDS } from '@/features/generateorders/genHelpers'
import { DOC_ENUMS } from './docEnums'
import type { MessageFieldDef, MessageStructureResponse, ParseMessageResponse } from '@/types/api'

export interface ResponseEntry {
  messageType: string
  raw: string
  timestamp: number
}
export interface HistoryItem {
  orderId: string
  rawMessage: string
  messageType: string
  timestamp: number
  responses: ResponseEntry[]
  accepted: boolean
}

export interface HistoryActions {
  onModify: (item: HistoryItem) => void
  onCancel: (item: HistoryItem) => void
  onEdit: (item: HistoryItem) => void
  onInspect: (item: HistoryItem) => void
}

/* ─────────────────────────────────────────────────────────────────────────
   Response / order colour language. Every kind of row has its OWN colour so
   an order and each of its responses can be told apart at a glance:
     order itself          → light GREY (always, whatever happened to it)
     0172  accepted        → light green
     0144 / 0147 / 0182    → pink/red -- the same hot pink the Rejected
                             slice uses in the Distribution pie
     0105  executed (fill) → cyan
     0103  trade info      → sky
   ───────────────────────────────────────────────────────────────────────── */
export const RESPONSE_META: Record<string, { label: string; box: string; chip: string; description: string }> = {
  '0172': {
    label: 'Accepted',
    box: 'border-s-st-accepted bg-st-accepted/10 border-st-accepted/30',
    chip: 'bg-fill-success text-white',
    description: 'Order accepted by the hub (0172 – order confirmation)',
  },
  '0144': {
    label: 'Rejected',
    box: 'border-s-st-rejected bg-st-rejected/10 border-st-rejected/30',
    chip: 'bg-rose-700 text-white',
    description: 'Order rejected (0144 – order rejection notice)',
  },
  '0147': {
    label: 'Rejected',
    box: 'border-s-st-rejected bg-st-rejected/10 border-st-rejected/30',
    chip: 'bg-rose-700 text-white',
    description: 'Order rejected (0147 – order rejection detail)',
  },
  '0182': {
    label: 'Rejected',
    box: 'border-s-st-rejected bg-st-rejected/10 border-st-rejected/30',
    chip: 'bg-rose-800 text-white',
    description: 'Order rejected (0182 – modification/cancellation rejection)',
  },
  '0105': {
    label: 'Executed',
    box: 'border-s-st-executed bg-st-executed/10 border-st-executed/30',
    chip: 'bg-cyan-700 text-white',
    description: 'Trade fill (0105 – order executed)',
  },
  '0103': {
    label: 'Trade info',
    box: 'border-s-sky-500 bg-sky-100 border-sky-300',
    chip: 'bg-sky-700 text-white',
    description: 'Trade creation notice (0103 – informational, not counted)',
  },
}
const DEFAULT_META = {
  label: 'Response',
  box: 'border-s-slate-400 bg-slate-50 border-slate-200',
  chip: 'bg-slate-600 text-white',
  description: 'Hub response',
}

// The order's own card: always light grey, independent of its responses
// (they carry their own colours inside it).
const ORDER_BOX = 'border-s-st-pending bg-muted border-border'

/* ─────────────────────────────────────────────────────────────────────────
   Field grid: walks the backend structure (aggregates nest sub-fields),
   shows the BARE field name as the label and puts the full path +
   description + length in a hover tooltip, exactly like the legacy
   renderSingleField(). Values are keyed by the same composite key the
   backend parser produces (`parent_child`).
   ───────────────────────────────────────────────────────────────────────── */
interface GridProps {
  fields: MessageFieldDef[]
  values: Record<string, string>
  onChange?: (compositeKey: string, value: string) => void
  readOnly?: boolean
  locked?: Set<string>
  parentKey?: string
  trail?: string[]
  compact?: boolean
}

/** A stable accent (0..5) for a field name, so the same field always has the same colour. */
const hueOf = (name: string) => { let h = 0; for (let i = 0; i < name.length; i++) h = (h * 31 + name.charCodeAt(i)) >>> 0; return h % 6 }

export type EnumMeta = { options: { value: string; label: string }[] }
const IFT_OPTIONS: EnumMeta = { options: [{ value: '', label: '(blank)' }, ...Array.from({ length: 10 }, (_, d) => ({ value: String(d), label: `${d} — ${d} decimal${d === 1 ? '' : 's'}` })), ...'ABCDEFGHIJ'.split('').map((c, d) => ({ value: c, label: `${c} — negative, ${d} decimal${d === 1 ? '' : 's'}` }))] }
const EXTRA_ENUMS: Record<string, EnumMeta> = {
  IFt: IFT_OPTIONS,
  YCpteOMCie: { options: GEN_ENUM_FIELDS.AdonCompOmAplKL_YCpteOM.options.map((o) => ({ value: o.value, label: o.label })) },
  IPrsQTitRest: { options: [{ value: '0', label: '0 — No quantity remaining' }, { value: '1', label: '1 — Quantity remaining' }] },
  ISensXVarIdxPhJClV: { options: [{ value: '+', label: '+ — Positive or no variation' }, { value: '-', label: '- — Negative variation' }, { value: '', label: '(blank) — Not provided' }] },
  ISensOM: { options: [{ value: 'A', label: 'A — Buy' }, { value: 'V', label: 'V — Sell' }, { value: '2', label: '2 — Cross' }] },
}
/** Fields that have a short list of known values (the same lists as the Generate Orders tab) get a combo box with a "Custom…" entry. */
export function enumFor(compositeKey: string, leaf: string): EnumMeta | null {
  leaf = leaf.replace(/#\d+$/, '')                 // a field repeated under the same name in one message is called Name#2: same documented values
  compositeKey = compositeKey.replace(/#\d+/g, '')
  const g = GEN_ENUM_FIELDS[compositeKey] ?? GEN_ENUM_FIELDS[leaf] ?? EXTRA_ENUMS[leaf] ?? (DOC_ENUMS[leaf] ? { options: DOC_ENUMS[leaf] } : undefined)
  if (!g) return null
  // Entries are de-duplicated by their key, not by their wire value: Stop Loss ('S') and Stop Limit ('S#limit') are both sent as 'S'.
  const seen = new Set<string>()
  const options = g.options.map((o) => ({ value: o.value.trim() === '' ? '' : o.value.includes('#') ? o.value : o.value.trim(), label: o.label })).filter((o) => (seen.has(o.value) ? false : (seen.add(o.value), true)))
  return { options }
}
const rtrim = (v: string) => v.replace(/\s+$/, '')

/** Combo box for a field with a short list of known values, plus "Custom…" for anything else. Stop Loss and Stop Limit are one wire value ('S'); this picks which one to show. */
export function EnumPick({ meta, value, length, limitSet, onChange }: { meta: EnumMeta; value: string; length: number; limitSet?: boolean; onChange: (wire: string) => void }) {
  const [stopKind, setStopKind] = useState<'loss' | 'limit' | null>(null)        // the user's own pick between the two kinds of 'S'
  const [custom, setCustom] = useState(false)
  const hasStop = meta.options.some((o) => o.value === 'S#limit')
  // The wire value is the same for both kinds, so the box shows the kind the user picked, else the one the limit price implies.
  const key = hasStop && value === 'S' ? ((stopKind ?? (limitSet ? 'limit' : 'loss')) === 'limit' ? 'S#limit' : 'S') : value
  const known = meta.options.some((o) => o.value === key)
  const unset = !custom && !known && /^0*$/.test(value)          // the builder's all-zeros default is not a real choice: ask for one instead of showing Custom
  const isCustom = custom || (!known && !unset)
  return (
    <>
      <Combobox
        accent="amber"
        size="sm"
        value={isCustom ? '__custom__' : unset ? '' : key}
        placeholder="Choose…"
        onChange={(v) => { if (v === '__custom__') setCustom(true); else { setCustom(false); if (v === 'S' || v === 'S#limit') setStopKind(v === 'S' ? 'loss' : 'limit'); onChange(v.split('#')[0]) } }}
        options={[...meta.options, { value: '__custom__', label: 'Custom…' }]}
      />
      {isCustom && <Input className="mt-1 h-8 text-xs" maxLength={length} value={value} onChange={(e) => onChange(e.target.value)} />}
    </>
  )
}

function FieldBox({
  label, compositeKey, path, description, length, value, numeric, readOnly, onChange, compact, limitSet,
}: {
  label: string
  compositeKey: string
  path: string[]
  description: string
  length: number
  value: string
  numeric: boolean
  readOnly: boolean
  onChange?: (v: string) => void
  compact?: boolean
  /** True when the message carries a non-zero limit price (tells Stop Limit from Stop Loss on a parsed 'S'). */
  limitSet?: boolean
}) {
  const fullName = path.length > 0 ? `${path.join(' › ')} › ${label}` : label
  const meta = !readOnly ? enumFor(compositeKey, label) : null
  const shown = rtrim(value)                       // a blank field arrives as spaces; showing them would fill the box and block typing
  const flat = compact && readOnly
  const tone = readOnly ? 'border-slate-200 bg-gradient-to-br from-slate-50 to-surface' : meta ? 'border-amber-300 bg-gradient-to-br from-amber-50 to-surface hover:border-amber-400' : 'border-sky-300 bg-gradient-to-br from-sky-50 to-surface hover:border-sky-400'
  const pad = () => { if (numeric && /^\d+$/.test(shown) && shown.length < length) onChange?.(shown.padStart(length, '0')) }
  return (
    <div
      data-hue={flat ? hueOf(label) : undefined}
      className={`group relative z-0 min-w-0 hover:z-50 ${flat ? 'ms-tile p-2' : `rounded-xl border-2 p-2.5 shadow-sm transition-all duration-200 hover:shadow-card ${tone}`} ${
        // Long values (e.g. the LEr rejection text in 0144/0147) get a wider cell so more of the text is visible before you even scroll.
        flat && value.length > 110 ? 'col-span-full' : flat && value.length > 40 ? 'col-span-2' : ''
      }`}
    >
      {path.length > 0 && !flat && <div className="truncate text-[9.5px] font-semibold uppercase tracking-wider text-violet-600">{path[path.length - 1]}</div>}
      <div className="mb-1 flex items-center gap-1 truncate text-[10.5px] font-bold uppercase tracking-wide text-gray-700">
        <span className="truncate">{label}</span>
        {!flat && <span aria-hidden className="inline-block h-1.5 w-1.5 shrink-0 rounded-full bg-gradient-to-br from-violet-400 to-pink-400" />}
      </div>
      {flat ? (
        // Scrollable, not truncated: a long value (LEr's log text...) must stay readable by scrolling sideways.
        <div className="min-h-[18px] select-text overflow-x-auto whitespace-nowrap pb-1 font-mono text-[11px] text-gray-800 [scrollbar-width:thin]">{value || '—'}</div>
      ) : meta ? (
        <EnumPick meta={meta} value={shown} length={length} limitSet={limitSet} onChange={(v) => onChange?.(v)} />
      ) : (
        <Input
          className={`h-8 text-xs ${readOnly ? 'bg-muted/60' : 'bg-surface/80'} ${numeric ? 'font-mono' : ''}`}
          maxLength={length}
          inputMode={numeric ? 'numeric' : undefined}
          placeholder={numeric ? '0'.repeat(Math.min(length, 9)) : ''}
          value={shown}
          readOnly={readOnly}
          onChange={(e) => onChange?.(numeric ? e.target.value.replace(/[^\d]/g, '') : e.target.value)}
          onBlur={pad}
        />
      )}
      <div className="pointer-events-none absolute bottom-[calc(100%+8px)] left-1/2 z-[100] w-max max-w-[300px] -translate-x-1/2 rounded-lg bg-slate-900 px-3 py-2 text-[11px] leading-snug text-white opacity-0 shadow-xl transition-opacity group-hover:opacity-100">
        <div className="font-bold text-violet-300">{fullName}</div>
        <div className="mt-0.5 text-slate-100">{description || 'No description available'}</div>
        <div className="mt-0.5 text-slate-400">{length} chars{numeric ? ' · digits, left-padded with 0' : ''}</div>
        <span className="absolute left-1/2 top-full -translate-x-1/2 border-[6px] border-transparent border-t-slate-900" />
      </div>
    </div>
  )
}

interface FlatField { key: string; field: MessageFieldDef; trail: string[] }
/** Aggregates (price = IFt + QMt, clearing data...) are unfolded into the one grid, so the fields always sit four to a row. */
function flatten(fields: MessageFieldDef[], parentKey: string, trail: string[], base = 0): FlatField[] {
  const out: FlatField[] = []
  for (const f of fields) {
    if (f.is_aggregate && f.aggregate_fields?.length) out.push(...flatten(f.aggregate_fields, parentKey ? `${parentKey}_${f.name}` : f.name, [...trail, f.name], base + f.offset))
    else {
      // Filler / reserved areas are fields like any other (they can carry notes). Several share the name "Filler", so
      // their key carries the absolute offset, exactly like the backend (SLEMessageParser.leaf_key).
      const name = f.name.toLowerCase().includes('filler') ? `${f.name}@${base + f.offset}` : f.name
      out.push({ key: parentKey ? `${parentKey}_${name}` : name, field: f, trail })
    }
  }
  return out
}
/** Every leaf field with its key, for the send step. */
export const flatFields = (structure: MessageFieldDef[]) => flatten(structure, '', [])
/** Numbers typed without leading zeros are zero-padded to the field width before sending (blank stays blank). */
export function finaliseValues(structure: MessageFieldDef[], values: Record<string, string>): Record<string, string> {
  const out = { ...values }
  for (const { key, field } of flatFields(structure)) {
    const v = rtrim(out[key] ?? '')
    if (field.type === 'numeric' && /^\d+$/.test(v) && v.length < field.length) out[key] = v.padStart(field.length, '0')
  }
  return out
}

export function FieldGrid({ fields, values, onChange, readOnly = false, locked, parentKey = '', trail = [], compact }: GridProps) {
  return (
    <div className="grid grid-cols-2 gap-2.5 md:grid-cols-4">
      {flatten(fields, parentKey, trail).map(({ key, field, trail: tr }) => {
        const isLocked = readOnly || Boolean(locked?.has(key) || locked?.has(field.name))
        return (
          <FieldBox
            key={key}
            label={field.name}
            compositeKey={key}
            path={tr}
            description={field.description}
            length={field.length}
            value={values[key] || ''}
            numeric={field.type === 'numeric'}
            readOnly={isLocked}
            onChange={(v) => onChange?.(key, v)}
            compact={compact && readOnly}
            limitSet={/[1-9]/.test(values['PLimSaiOM_QMt'] ?? '')}
          />
        )
      })}
    </div>
  )
}

/** Fetch structure+parse for a raw message so the grid can show names/descriptions. */
export async function loadParsed(raw: string, messageType: string) {
  const structure = await apiFetch<MessageStructureResponse>(`/api/messages/structure/${messageType}?length=${raw.length}`)
  const parsed = await apiFetch<ParseMessageResponse>('/api/messages/parse', {
    method: 'POST',
    body: { raw_message: raw, message_type: messageType },
  })
  return { structure: structure.fields, fields: parsed.fields }
}

function useParseToggle(raw: string, messageType: string) {
  const [data, setData] = useState<{ structure: MessageFieldDef[]; fields: Record<string, string> } | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const toggle = async () => {
    if (data) {
      setData(null)
      return
    }
    setBusy(true)
    setError(null)
    try {
      setData(await loadParsed(raw, messageType))
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Parse failed')
    } finally {
      setBusy(false)
    }
  }
  return { data, busy, error, toggle }
}

/* ─────────────────────────────────────────────────────────────────────────
   Response row
   ───────────────────────────────────────────────────────────────────────── */
export function ResponseRow({ response }: { response: ResponseEntry }) {
  const meta = RESPONSE_META[response.messageType] ?? DEFAULT_META
  const { data, busy, error, toggle } = useParseToggle(response.raw, response.messageType)
  return (
    <div className={`rounded-lg border border-s-4 p-2.5 ${meta.box}`}>
      <div className="flex items-center justify-between gap-2">
        <span className="flex items-center gap-2 text-[11px]" title={meta.description}>
          <strong className="font-semibold text-gray-600">Response:</strong>
          <span className={`rounded-full px-2 py-0.5 text-[10.5px] font-bold ${meta.chip}`}>{response.messageType}</span>
          <span className="font-semibold text-gray-700">{meta.label}</span>
        </span>
        <div className="flex items-center gap-1.5">
          <span className="text-[10px] text-gray-500">{new Date(response.timestamp).toLocaleTimeString()}</span>
          <Button size="sm" variant="parse" onClick={toggle} disabled={busy} title="Parse this response into named fields">
            {busy ? '…' : data ? <><EyeOff className="h-3 w-3" /> Hide</> : <><Code2 className="h-3 w-3" /> Parse</>}
          </Button>
        </div>
      </div>
      <div className="mt-1.5 truncate font-mono text-[10.5px] text-gray-600" title={response.raw}>
        {response.raw.slice(0, 150)}
        {response.raw.length > 150 ? '…' : ''}
      </div>
      {error && <p className="mt-1 text-[10.5px] text-danger">{error}</p>}
      {data && (
        <div className="mt-2 rounded-md border border-border bg-surface/80 p-2">
          <FieldGrid fields={data.structure} values={data.fields} readOnly compact />
        </div>
      )}
    </div>
  )
}

/* ─────────────────────────────────────────────────────────────────────────
   Order history card (memoised: during a bulk send hundreds of responses
   arrive and only the cards whose `item` changed should re-render)
   ───────────────────────────────────────────────────────────────────────── */
function OrderHistoryCardImpl({ item, actions }: { item: HistoryItem; actions: MutableRefObject<HistoryActions> }) {
  const canAct = item.messageType === '0001' && item.accepted
  const { data, busy, error, toggle } = useParseToggle(item.rawMessage, item.messageType)
  return (
    <m.div
      initial={{ opacity: 0, y: -6 }}
      animate={{ opacity: 1, y: 0 }}
      className={`rounded-xl border border-s-4 p-3 shadow-sm transition-colors ${ORDER_BOX}`}
    >
      <div className="mb-1.5 flex flex-wrap items-center justify-between gap-2">
        <span className="font-mono text-xs font-semibold text-gray-700">
          Order ID: {item.orderId}{' '}
          <span className="ms-1 rounded-full bg-fill-primary px-2 py-0.5 text-[10px] font-bold text-white">{item.messageType}</span>
        </span>
        <div className="flex items-center gap-1.5">
          <span className="text-[11px] text-gray-500">{new Date(item.timestamp).toLocaleTimeString()}</span>
          <Button size="sm" variant="parse" onClick={toggle} disabled={busy} title="Parse the sent message into named fields">
            {busy ? '…' : data ? <><EyeOff className="h-3 w-3" /> Hide</> : <><Code2 className="h-3 w-3" /> Parse</>}
          </Button>
          <Button size="sm" variant="outline" onClick={() => actions.current.onInspect(item)} title="Byte-level inspector: field ruler and sent-vs-response diff">
            <ScanSearch className="h-3 w-3" /> Inspect
          </Button>
          <Button size="sm" variant="warning" onClick={() => actions.current.onEdit(item)} title="Open this order's fields for editing and resend">
            <PenSquare className="h-3 w-3" /> Edit
          </Button>
          {canAct && (
            <>
              <Button size="sm" variant="success" onClick={() => actions.current.onModify(item)} title="Send a 0002 modification for this accepted order">
                0002
              </Button>
              <Button size="sm" variant="danger" onClick={() => actions.current.onCancel(item)} title="Send a 0003 cancellation for this accepted order">
                <Ban className="h-3 w-3" /> 0003
              </Button>
            </>
          )}
        </div>
      </div>
      <div className="truncate rounded-md bg-surface/70 px-2 py-1 font-mono text-[11px] text-gray-600" title={item.rawMessage}>
        SENT: {item.rawMessage.slice(0, 160)}
        {item.rawMessage.length > 160 ? '…' : ''}
      </div>

      {error && <p className="mt-1.5 text-[11px] text-danger">{error}</p>}
      {data && (
        <div className="mt-2 rounded-md border border-border bg-surface/80 p-2">
          <FieldGrid fields={data.structure} values={data.fields} readOnly compact />
        </div>
      )}

      {item.responses.length > 0 && (
        <div className="mt-2 space-y-1.5">
          <div className="text-[10.5px] font-bold uppercase tracking-wide text-gray-500">Responses ({item.responses.length})</div>
          {item.responses.map((r, i) => (
            <ResponseRow key={i} response={r} />
          ))}
        </div>
      )}
    </m.div>
  )
}

export const OrderHistoryCard = memo(OrderHistoryCardImpl, (a, b) => a.item === b.item)
