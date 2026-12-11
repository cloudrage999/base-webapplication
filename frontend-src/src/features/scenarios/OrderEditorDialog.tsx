import { useEffect, useMemo, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import { Search, Undo2 } from 'lucide-react'
import { apiFetch } from '@/lib/api'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { FieldCard, type FieldMeta } from '@/components/ui/FieldCard'
import { cn } from '@/lib/utils'
import { EnumPick, enumFor } from '@/features/orders/OrderParts'
import { API, Any } from './shared'

interface Fld { key: string; name: string; offset: number; length: number; value: string; description: string }

/** The fields of one order as the same field cards the Orders and Generate-orders tabs use. Change what you need; only changed fields are written.
 *  "This order" or "Every order of this type" (set a price or a quantity for the whole scenario at once). Saving makes a new version of the
 *  scenario; older versions and their runs stay as they were, and orders keep their positions, so expected results still line up. */
export function OrderEditorDialog({ open, onClose, sid, position }: { open: boolean; onClose: () => void; sid: number; position: number }) {
  const qc = useQueryClient()
  const [msg, setMsg] = useState('')
  const [fields, setFields] = useState<Fld[]>([])
  const [vals, setVals] = useState<Record<string, string>>({})
  const [err, setErr] = useState('')
  const [find, setFind] = useState('')
  const [dt, setDt] = useState(false)
  const [scope, setScope] = useState<'one' | 'type'>('one')
  const [busy, setBusy] = useState(false)
  useEffect(() => {
    if (!open) return
    setErr(''); setFields([]); setVals({}); setFind(''); setDt(false); setScope('one')
    let live = true
    void (async () => {
      try {
        const cur = await apiFetch<Any>(`${API}/${sid}`)
        const v = cur.current_version
        const o = await apiFetch<Any>(`${API}/${sid}/versions/${v}/orders?offset=${position}&limit=1`)
        const m: string = o.orders?.[0]?.message
        if (!m) throw new Error('This order could not be read')
        const d = await apiFetch<{ messages: { fields: Fld[]; message_type: string }[] }>('/api/msggen/parse', { method: 'POST', body: { text: m } })
        const f = d.messages[0]?.fields ?? []
        if (live) { setMsg(m); setFields(f) }
      } catch (e) { if (live) setErr((e as Error).message) }
    })()
    return () => { live = false }
  }, [open, sid, position])
  const isDt = (f: Fld) => /date|time|heure|^[DH][A-Z]/i.test(f.name) && /date|time|hour|heure|stamp/i.test(f.description)
  const rows = useMemo(() => fields.filter((f) => f.length > 0 && !/^(admin|filler)/i.test(f.name) && (dt || !isDt(f) || f.key in vals) && (!find.trim() || `${f.name} ${f.description}`.toLowerCase().includes(find.trim().toLowerCase()))), [fields, dt, find, vals]) // eslint-disable-line react-hooks/exhaustive-deps
  const changed = fields.filter((f) => f.key in vals && vals[f.key] !== f.value.trim())
  const save = async () => {
    setBusy(true)
    try {
      const r = await apiFetch<{ version: number; changed: number }>(`${API}/${sid}/orders/edit`, { method: 'PUT', body: { position, scope, edits: changed.map((f) => ({ offset: f.offset, length: f.length, value: vals[f.key] })) } })
      toast.success(r.changed ? `Saved as version ${r.version}` : 'Nothing changed', { description: r.changed ? `${r.changed.toLocaleString()} order${r.changed === 1 ? '' : 's'} changed. Earlier versions and their runs are kept.` : undefined })
      for (const k of ['scn', 'scn-details', 'scn-list', 'scn-expected', 'scn-xorders', 'scn-orders']) void qc.invalidateQueries({ queryKey: [k] })
      onClose()
    } catch (e) { toast.error(`Could not save: ${(e as Error).message}`) } finally { setBusy(false) }
  }
  return (
    <Dialog open={open} onOpenChange={(o) => { if (!o && !busy) onClose() }}>
      <DialogContent className="max-w-4xl">
        <DialogHeader className="block space-y-0">
          <DialogTitle className="text-base font-extrabold">Edit order {position + 1}</DialogTitle>
          <DialogDescription className="mt-1 block text-xs text-gray-600">Change the fields you need — only those are written. A value takes the field's width (numbers are padded with zeros).</DialogDescription>
        </DialogHeader>
        {err && <p className="rounded bg-red-50 p-2 text-xs text-red-800">{err}</p>}
        {!err && !fields.length && <p className="py-8 text-center text-sm text-gray-500">Reading the order…</p>}
        {fields.length > 0 && (
          <>
            <div className="flex flex-wrap items-center gap-2">
              <div className="relative min-w-[10rem] flex-1"><Search className="pointer-events-none absolute start-2 top-2.5 h-3.5 w-3.5 text-gray-400" /><Input className="h-9 ps-7" placeholder="Find a field (e.g. price, quantity, side)…" value={find} onChange={(e) => setFind(e.target.value)} /></div>
              <label className="flex items-center gap-1.5 text-xs"><input type="checkbox" checked={dt} onChange={(e) => setDt(e.target.checked)} /> show date &amp; time fields</label>
            </div>
            <div className="grid max-h-[52vh] gap-2 overflow-auto pe-1 sm:grid-cols-2 lg:grid-cols-3">
              {rows.map((f) => {
                const meta: FieldMeta = { name: f.name, group: f.key.includes('_') ? f.key.slice(0, f.key.lastIndexOf('_')) : undefined, offset: f.offset, length: f.length, type: /^\s*\d+\s*$/.test(f.value) ? 'numeric' : 'alphanumeric', description: f.description }
                const v = vals[f.key] ?? f.value.trim(); const dirty = f.key in vals && vals[f.key] !== f.value.trim()
                return (
                  <FieldCard key={f.key} meta={meta} tone={dirty ? 'amber' : 'violet'} title={f.description}>
                    <div className="flex items-center gap-1">
                      {(() => { const em = enumFor(f.key, f.name); return em ? <div className="min-w-0 flex-1"><EnumPick meta={em} value={v} length={f.length} onChange={(w) => setVals((o) => ({ ...o, [f.key]: w }))} /></div> : <Input className={cn('h-8 font-semibold', dirty && 'border-amber-400 text-amber-700')} maxLength={f.length} value={v} onChange={(e) => setVals((o) => ({ ...o, [f.key]: e.target.value }))} /> })()}
                      {dirty && <button type="button" aria-label="Undo" title={`Back to ${f.value.trim() || 'empty'}`} className="rounded p-1 text-gray-400 hover:bg-muted hover:text-gray-800" onClick={() => setVals((o) => { const n = { ...o }; delete n[f.key]; return n })}><Undo2 className="h-3.5 w-3.5" /></button>}
                    </div>
                  </FieldCard>)
              })}
              {rows.length === 0 && <p className="col-span-full p-4 text-center text-xs text-gray-500">No field matches.</p>}
            </div>
            <div className="flex flex-wrap items-center gap-3 border-t pt-3">
              <div className="inline-flex rounded-lg border border-border bg-muted/50 p-0.5" role="group" aria-label="Apply to">
                {([['one', 'This order'], ['type', `Every ${msg.slice(16, 20)} order`]] as const).map(([k, l]) => (
                  <button key={k} type="button" aria-pressed={scope === k} onClick={() => setScope(k)} className={cn('rounded-md px-3 py-1 text-xs font-bold transition-colors', scope === k ? 'bg-violet-600 text-white' : 'text-gray-600 hover:bg-muted')}>{l}</button>))}
              </div>
              <span className="text-xs text-gray-600">{changed.length} field{changed.length === 1 ? '' : 's'} changed{scope === 'type' ? ' — written into every order of this type in the scenario' : ''}</span>
              <span className="ms-auto flex gap-2"><Button variant="outline" onClick={onClose} disabled={busy}>Cancel</Button><Button disabled={!changed.length || busy} onClick={() => void save()}>{busy ? 'Saving…' : 'Save as a new version'}</Button></span>
            </div>
          </>
        )}
      </DialogContent>
    </Dialog>
  )
}
