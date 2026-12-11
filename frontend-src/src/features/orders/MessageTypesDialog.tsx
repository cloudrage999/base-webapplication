import { useEffect, useMemo, useState } from 'react'
import { toast } from 'sonner'
import { Boxes, Clock, Info, LineChart, ListFilter, Send, ShieldQuestion } from 'lucide-react'
import { apiFetch } from '@/lib/api'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { NoTip as Tooltip } from '@/components/ui/tooltip'

interface TypeRow { id: number; family: string; code: string; label: string; role: 'order' | 'answer' | 'notice' | 'market' | 'unknown'; count: number; checked: boolean }
interface TypesDoc { typed: boolean; filename?: string; total: number; types?: TypeRow[]; selected?: number | null; applied?: boolean; times?: { first_ms: number; last_ms: number; source: string } | null }

const GROUPS: { role: TypeRow['role'][]; title: string; hint: string; icon: typeof Send; chip: string }[] = [
  { role: ['order'], title: 'Orders', hint: 'What the trading unit sends to the hub', icon: Send, chip: 'from-violet-500 to-sky-500' },
  { role: ['answer', 'notice'], title: 'Answers and notices (SLE)', hint: 'What came back — used to build the expected results of a scenario', icon: LineChart, chip: 'from-emerald-500 to-teal-400' },
  { role: ['market'], title: 'Market data (RLC)', hint: 'Prices, trades, states — they set the pace of a replay', icon: Boxes, chip: 'from-amber-500 to-orange-400' },
  { role: ['unknown'], title: 'Not recognised', hint: 'Lines that match no known message', icon: ShieldQuestion, chip: 'from-slate-500 to-slate-400' },
]
const clock = (ms: number) => { const s = Math.floor(ms / 1000) % 86400; return `${String(Math.floor(s / 3600)).padStart(2, '0')}:${String(Math.floor(s % 3600 / 60)).padStart(2, '0')}:${String(s % 60).padStart(2, '0')}` }
const span = (ms: number) => { const m = Math.round(ms / 60000); return m >= 60 ? `${Math.floor(m / 60)} h ${m % 60} min` : `${m} min` }
const BASE = '/api/batch'

/** After a file is loaded: what kinds of message it holds and which of them go to the hub.
 *  The counts were taken while the file was stored, so this opens at once however large the file is. */
export function MessageTypesDialog({ open, hub, fileName, onClose, onApplied }: { open: boolean; hub: string; fileName: string; onClose: () => void; onApplied: (selected: number | null, total: number) => void }) {
  const [doc, setDoc] = useState<TypesDoc | null>(null)
  const [err, setErr] = useState('')
  const [pick, setPick] = useState<Set<number>>(new Set())
  const [busy, setBusy] = useState<'' | 'apply'>('')
  useEffect(() => {
    if (!open) return
    setDoc(null); setErr('')
    let live = true
    apiFetch<TypesDoc>(`${BASE}/types?hub_name=${encodeURIComponent(hub)}`)
      .then((d) => { if (live) { setDoc(d); setPick(new Set((d.types ?? []).filter((t) => t.checked).map((t) => t.id))) } })
      .catch((e: Error) => { if (live) setErr(/404|No batch/i.test(e.message) ? 'The file is not on the server yet — wait for the upload to finish, then open this again.' : e.message) })
    return () => { live = false }
  }, [open, hub])
  const rows = doc?.types ?? []
  const chosen = useMemo(() => rows.filter((r) => pick.has(r.id)).reduce((a, r) => a + r.count, 0), [rows, pick])
  const orderIds = rows.filter((r) => r.role === 'order').map((r) => r.id)
  const toggle = (id: number) => setPick((p) => { const n = new Set(p); if (n.has(id)) n.delete(id); else n.add(id); return n })

  const apply = async (ids: number[] | null) => {
    const r = await apiFetch<{ selected: number }>(`${BASE}/select`, { method: 'POST', body: { hub_name: hub, ids } })
    onApplied(ids === null ? null : r.selected, doc?.total ?? 0)
    return r.selected
  }
  const doApply = async (ids: number[] | null) => {
    setBusy('apply')
    try {
      const n = await apply(ids)
      toast.success(ids === null ? 'Whole file selected' : 'Selection applied', { description: `${n.toLocaleString()} lines will be sent from now on, on every send, reset and repeat.` })
      onClose()
    } catch (e) { toast.error(`Could not apply: ${(e as Error).message}`) } finally { setBusy('') }
  }
  const t = doc?.times
  return (
    <Dialog open={open} onOpenChange={(o) => !o && !busy && onClose()}>
      <DialogContent className="max-w-2xl overflow-hidden">
        <DialogHeader className="block space-y-0">
          <div className="flex items-center gap-3"><span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-gradient-to-br from-fuchsia-500 to-violet-500 text-white"><ListFilter className="h-[18px] w-[18px]" /></span>
            <DialogTitle className="text-base font-extrabold">Message types in {fileName || 'the file'}</DialogTitle></div>
          <DialogDescription className="mt-2 flex items-center gap-1.5 text-xs text-gray-600">Choose what is sent to the hub
            <Tooltip side="bottom" content="Tick the kinds of message that should go to the hub. Only those lines are sent from now on — by every send, reset, repeat and market day replay. Typically the orders (0001, 0002, 0003) and 0065 if you use it; answers and market data stay in the file. You can open this again at any time and change the ticks. Replay on a clean, ready hub so the same orders get the same answers."><Info className="h-3.5 w-3.5 cursor-help text-violet-600" aria-label="More about this" /></Tooltip></DialogDescription>
        </DialogHeader>
        {!doc && !err && <div className="py-8 text-center text-sm text-gray-500">Reading the file summary…</div>}
        {err && <div className="rounded-lg border border-red-300 bg-red-50 p-3 text-sm text-red-800">{err}</div>}
        {doc && !doc.typed && <div className="rounded-lg border border-amber-300 bg-amber-50 p-3 text-sm text-amber-900">This file was stored before message types were counted — load it again.</div>}
        {doc?.typed && (
          <div className="max-h-[56vh] space-y-3 overflow-y-auto pe-1">
            <div className="flex flex-wrap gap-2 text-xs">
              <span className="rounded-full bg-muted px-2.5 py-1 font-bold tabular-nums">{doc.total.toLocaleString()} lines</span>
              {t && <span className="inline-flex items-center gap-1 rounded-full bg-muted px-2.5 py-1 font-bold"><Clock className="h-3 w-3" />{clock(t.first_ms)} → {clock(t.last_ms)}{t.last_ms >= t.first_ms ? ` · ${span(t.last_ms - t.first_ms)}` : ''} <span className="font-normal text-gray-500">({t.source === 'line' ? 'line stamps' : t.source})</span></span>}
              {!t && <Tooltip side="bottom" content="Orders carry the time they were entered and answers the time they were sent. None could be read from this file, so a market day replay is not possible; sending in file order still works."><span className="inline-flex cursor-help items-center gap-1 rounded-full bg-amber-100 px-2.5 py-1 font-bold text-amber-900"><Clock className="h-3 w-3" />no times found</span></Tooltip>}
              {doc.applied && <span className="rounded-full bg-emerald-100 px-2.5 py-1 font-bold text-emerald-800">Selection active: {doc.selected?.toLocaleString()} lines</span>}
            </div>
            {GROUPS.map((g) => {
              const items = rows.filter((r) => g.role.includes(r.role))
              if (!items.length) return null
              const picked = items.filter((r) => pick.has(r.id)).length
              return (
                <section key={g.title} className="rounded-xl border">
                  <div className="flex items-center gap-2.5 border-b bg-muted/40 px-3 py-2">
                    <span className={`flex h-7 w-7 items-center justify-center rounded-lg bg-gradient-to-br text-white ${g.chip}`}><g.icon className="h-3.5 w-3.5" /></span>
                    <div className="min-w-0 flex-1"><div className="text-sm font-extrabold">{g.title}</div><div className="truncate text-[11px] text-gray-500">{g.hint}</div></div>
                    <span className="rounded-full bg-muted px-2 py-0.5 text-[11px] font-bold tabular-nums text-gray-600">{picked} of {items.length} types</span>
                  </div>
                  <ul className="divide-y">
                    {items.map((r) => (
                      <li key={r.id}>
                        <label className={`flex cursor-pointer items-center gap-3 px-3 py-2.5 transition hover:bg-violet-500/5 ${pick.has(r.id) ? '' : 'opacity-60'}`}>
                          <input type="checkbox" className="h-[18px] w-[18px] shrink-0 accent-violet-600" checked={pick.has(r.id)} onChange={() => toggle(r.id)} />
                          <span className="w-16 shrink-0 rounded-lg bg-muted px-1.5 py-1 text-center font-mono text-xs font-extrabold">{r.family === 'RLC' ? 'RLC ' : ''}{r.code}</span>
                          <span className="min-w-0 flex-1"><span className="block truncate text-sm font-semibold">{r.label}</span>
                            <span className="mt-1 block h-1 overflow-hidden rounded-full bg-muted"><span className="block h-full rounded-full bg-gradient-to-r from-violet-500 to-sky-500" style={{ width: `${Math.max(1.5, 100 * r.count / Math.max(1, doc.total))}%` }} /></span></span>
                          <span className="shrink-0 text-end"><span className="block text-base font-extrabold leading-tight tabular-nums">{r.count.toLocaleString()}</span>
                            <span className="block text-[10px] text-gray-500 tabular-nums">{(100 * r.count / Math.max(1, doc.total)).toFixed(r.count * 1000 < doc.total ? 2 : 1)}%</span></span>
                        </label>
                      </li>
                    ))}
                  </ul>
                </section>
              )
            })}
          </div>
        )}
        <DialogFooter className="flex-wrap gap-2 sm:justify-between">
          <div className="flex items-center gap-2 text-sm"><span className="font-extrabold tabular-nums">{chosen.toLocaleString()}</span><span className="text-gray-500">lines will be sent</span></div>
          <div className="flex flex-wrap items-center gap-2">
            <Button disabled={!!busy || !doc?.typed || !pick.size} onClick={() => void doApply([...pick])}>{busy === 'apply' ? 'Applying…' : 'Use this selection'}</Button>
          </div>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
