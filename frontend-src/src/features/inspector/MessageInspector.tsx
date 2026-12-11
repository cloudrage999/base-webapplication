import { useEffect, useMemo, useState } from 'react'
import * as DialogPrimitive from '@radix-ui/react-dialog'
import { X, ScanSearch } from 'lucide-react'
import { cn } from '@/lib/utils'
import { loadParsed } from '@/features/orders/OrderParts'
import type { MessageFieldDef } from '@/types/api'

// Protocol-aware message inspector: lays the raw fixed-width message out as
// a ruler, colouring each field's byte span (offsets/lengths come from the
// backend's own sle_message_parser structure), with hover names, and diffs
// the SENT order against any response on the fields they share by name.
export interface InspectResponse {
  messageType: string
  raw: string
  timestamp: number
}
export interface InspectTarget {
  orderId: string
  rawMessage: string
  messageType: string
  responses: InspectResponse[]
}

const HUES = [
  'bg-violet-200 text-violet-900',
  'bg-sky-200 text-sky-900',
  'bg-emerald-200 text-emerald-900',
  'bg-amber-200 text-amber-900',
  'bg-rose-200 text-rose-900',
  'bg-cyan-200 text-cyan-900',
]

interface Parsed {
  structure: MessageFieldDef[]
  fields: Record<string, string>
}

/** name -> value for the top-level scalar fields of one message. */
function valuesByName(structure: MessageFieldDef[], raw: string): Record<string, string> {
  const out: Record<string, string> = {}
  for (const f of structure) {
    if (f.is_aggregate) continue
    out[f.name] = raw.slice(f.offset, f.offset + f.length).trim()
  }
  return out
}

function Ruler({ raw, structure }: { raw: string; structure: MessageFieldDef[] }) {
  const [hover, setHover] = useState<MessageFieldDef | null>(null)
  const fields = useMemo(() => structure.filter((f) => f.offset < raw.length).sort((a, b) => a.offset - b.offset), [structure, raw])
  // Build segments, including uncovered gaps, so every byte is shown once.
  const segs: { start: number; end: number; field: MessageFieldDef | null; hue: number }[] = []
  let pos = 0
  fields.forEach((f, i) => {
    if (f.offset > pos) segs.push({ start: pos, end: f.offset, field: null, hue: -1 })
    const end = Math.min(raw.length, f.offset + f.length)
    segs.push({ start: f.offset, end, field: f, hue: i % HUES.length })
    pos = Math.max(pos, end)
  })
  if (pos < raw.length) segs.push({ start: pos, end: raw.length, field: null, hue: -1 })
  return (
    <div>
      <div className="min-h-[3.25rem] rounded-lg border border-border bg-muted/50 px-3 py-2 text-xs" aria-live="polite">
        {hover ? (
          <>
            <div className="font-bold text-gray-900">{hover.name} <span className="mono-num font-normal text-gray-500">· bytes {hover.offset}–{hover.offset + hover.length - 1} ({hover.length})</span></div>
            <div className="text-gray-600">{hover.description || 'No description'}</div>
          </>
        ) : (
          <span className="text-gray-500">Hover a coloured span to see which field owns those bytes.</span>
        )}
      </div>
      <div className="mt-2 overflow-x-auto rounded-lg border border-border bg-surface p-2">
        <div className="mono-num flex min-w-max flex-wrap text-[12px] leading-6" role="group" aria-label="Message bytes by field">
          {segs.map((s, i) => (
            <span
              key={i}
              onMouseEnter={() => setHover(s.field)}
              onFocus={() => setHover(s.field)}
              tabIndex={s.field ? 0 : -1}
              title={s.field ? `${s.field.name} [${s.field.offset}..${s.field.offset + s.field.length - 1}]` : 'unmapped'}
              className={cn('whitespace-pre rounded-sm px-px', s.field ? HUES[s.hue] : 'bg-gray-100 text-gray-500')}
            >
              {raw.slice(s.start, s.end).replace(/ /g, '·')}
            </span>
          ))}
        </div>
      </div>
    </div>
  )
}

export function MessageInspector({ target, onClose }: { target: InspectTarget | null; onClose: () => void }) {
  const [sent, setSent] = useState<Parsed | null>(null)
  const [resp, setResp] = useState<(Parsed | null)[]>([])
  const [sel, setSel] = useState(-1) // -1 = the sent order
  const [err, setErr] = useState('')

  useEffect(() => {
    if (!target) return
    let live = true
    setSel(-1)
    setSent(null)
    setResp([])
    setErr('')
    ;(async () => {
      try {
        const s = await loadParsed(target.rawMessage, target.messageType)
        const r = await Promise.all(target.responses.map((x) => loadParsed(x.raw, x.messageType).catch(() => null)))
        if (live) {
          setSent(s)
          setResp(r)
        }
      } catch (e) {
        if (live) setErr(e instanceof Error ? e.message : 'Parse failed')
      }
    })()
    return () => {
      live = false
    }
  }, [target])

  const current = sel === -1 ? sent : resp[sel]
  const raw = sel === -1 ? target?.rawMessage ?? '' : target?.responses[sel]?.raw ?? ''
  const diff = useMemo(() => {
    if (!sent || !target || sel === -1 || !resp[sel]) return null
    const a = valuesByName(sent.structure, target.rawMessage)
    const b = valuesByName(resp[sel]!.structure, target.responses[sel].raw)
    return Object.keys(a)
      .filter((k) => k in b && !k.toLowerCase().includes('filler'))   // diff of two DIFFERENT message types: their reserved areas are unrelated
      .map((k) => ({ name: k, sent: a[k], got: b[k], same: a[k] === b[k] }))
  }, [sent, resp, sel, target])

  return (
    <DialogPrimitive.Root open={!!target} onOpenChange={(o) => !o && onClose()}>
      <DialogPrimitive.Portal>
        <DialogPrimitive.Overlay className="fixed inset-0 z-50 bg-slate-900/60 backdrop-blur-[2px]" />
        <DialogPrimitive.Content aria-describedby={undefined} className="fixed left-1/2 top-1/2 z-50 max-h-[88vh] w-[min(980px,calc(100vw-20px))] -translate-x-1/2 -translate-y-1/2 overflow-y-auto rounded-2xl border border-border bg-surface p-5 shadow-glow-lg">
          <div className="mb-3 flex items-center justify-between gap-2">
            <DialogPrimitive.Title className="flex items-center gap-2 text-base font-bold"><ScanSearch className="h-4 w-4" /> Inspect order <span className="mono-num text-gray-600">{target?.orderId}</span></DialogPrimitive.Title>
            <DialogPrimitive.Close className="rounded-full p-1 text-gray-500 hover:bg-muted" aria-label="Close"><X className="h-4 w-4" /></DialogPrimitive.Close>
          </div>
          {target && (
            <div role="tablist" aria-label="Message to inspect" className="mb-3 flex flex-wrap gap-1.5">
              {[{ label: `Sent ${target.messageType}`, i: -1 }, ...target.responses.map((r, i) => ({ label: `${r.messageType} #${i + 1}`, i }))].map((t) => (
                <button key={t.i} role="tab" aria-selected={sel === t.i} onClick={() => setSel(t.i)}
                  className={cn('rounded-full border px-3 py-1 text-xs font-semibold', sel === t.i ? 'border-transparent bg-fill-primary text-white' : 'border-border text-gray-700 hover:bg-muted')}>
                  {t.label}
                </button>
              ))}
            </div>
          )}
          {err && <p className="text-sm text-danger">{err}</p>}
          {!current && !err && <p className="py-8 text-center text-sm text-gray-500">Loading field layout…</p>}
          {current && <Ruler raw={raw} structure={current.structure} />}
          {diff && (
            <div className="mt-4">
              <h3 className="mb-1.5 text-sm font-bold">Sent vs this response <span className="font-normal text-gray-500">(fields with the same name)</span></h3>
              {diff.length === 0 ? <p className="text-xs text-gray-500">These two message types share no named fields.</p> : (
                <table className="w-full text-xs">
                  <thead><tr className="text-start text-gray-500"><th className="py-1">Field</th><th>Sent</th><th>Response</th><th className="w-20 text-end">Δ</th></tr></thead>
                  <tbody>
                    {diff.map((d) => (
                      <tr key={d.name} className={cn('border-t border-border', !d.same && 'bg-st-rejected/5')}>
                        <th scope="row" className="py-1 text-start font-semibold">{d.name}</th>
                        <td className="mono-num">{d.sent || '—'}</td>
                        <td className="mono-num">{d.got || '—'}</td>
                        <td className={cn('text-end font-bold', d.same ? 'text-st-accepted' : 'text-st-rejected')}>{d.same ? 'same' : 'changed'}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </div>
          )}
          {current && (
            <details className="mt-4">
              <summary className="cursor-pointer text-sm font-semibold">All parsed fields</summary>
              <table className="mt-2 w-full text-xs">
                <tbody>
                  {Object.entries(current.fields).filter(([, v]) => v !== '').map(([k, v]) => (
                    <tr key={k} className="border-t border-border"><th scope="row" className="py-1 pe-3 text-start font-semibold text-gray-600">{k}</th><td className="mono-num break-all">{v}</td></tr>
                  ))}
                </tbody>
              </table>
            </details>
          )}
        </DialogPrimitive.Content>
      </DialogPrimitive.Portal>
    </DialogPrimitive.Root>
  )
}
