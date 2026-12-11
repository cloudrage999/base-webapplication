import { useEffect, useState } from 'react'
import { toast } from 'sonner'
import { FileText, ArrowDownToLine, ArrowUpFromLine, TriangleAlert } from 'lucide-react'
import { apiFetch } from '@/lib/api'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { API, Any } from './shared'

/** A hub viewdata file (every message in and out) → a scenario. The file is read first and what was found is shown; nothing is saved until the person confirms. */
export function ViewdataDialog({ file, onClose, onDone }: { file: File | null; onClose: () => void; onDone: (r: Any) => void }) {
  const [text, setText] = useState('')
  const [info, setInfo] = useState<Any | null>(null)
  const [err, setErr] = useState('')
  const [name, setName] = useState('')
  const [busy, setBusy] = useState(false)
  useEffect(() => {
    setInfo(null); setErr(''); setText('')
    if (!file) return
    setName(file.name.replace(/\.[^.]+$/, '').slice(0, 80))
    let live = true
    void (async () => {
      try {
        const t = await file.text()
        const r = await apiFetch<Any>(`${API}/import-viewdata`, { method: 'POST', body: { text: t, dry_run: true } })
        if (live) { setText(t); setInfo(r) }
      } catch (e) { if (live) setErr((e as Error).message) }
    })()
    return () => { live = false }
  }, [file])
  const go = async () => {
    setBusy(true)
    try { onDone(await apiFetch<Any>(`${API}/import-viewdata`, { method: 'POST', body: { text, name } })) } catch (e) { toast.error(`Import failed: ${(e as Error).message}`) } finally { setBusy(false) }
  }
  const ok = info && info.orders > 0
  return (
    <Dialog open={!!file} onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="max-w-lg">
        <DialogHeader className="block space-y-0">
          <div className="flex items-center gap-3"><span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-gradient-to-br from-sky-500 to-violet-500 text-white"><FileText className="h-[18px] w-[18px]" /></span><DialogTitle className="text-base font-extrabold">Import a message file</DialogTitle></div>
          <DialogDescription className="mt-2 block text-xs leading-snug text-gray-600">Every order in the file and every answer that came back becomes one scenario with a finished run, ready to compare or to set expectations on. For a very large file, load it in the Orders tab and use Message types there.</DialogDescription>
        </DialogHeader>
        {!info && !err && <div className="py-6 text-center text-sm text-gray-500">Reading {file?.name}…</div>}
        {err && <div className="rounded-lg border border-red-300 bg-red-50 p-3 text-sm text-red-800">{err}</div>}
        {info && (
          <div className="space-y-3">
            <div className="grid grid-cols-2 gap-2">
              <div className="rounded-xl border p-3"><div className="flex items-center gap-1.5 text-xs font-bold text-gray-500"><ArrowUpFromLine className="h-3.5 w-3.5 text-violet-500" />Orders</div><div className="text-2xl font-extrabold tabular-nums">{info.orders.toLocaleString()}</div></div>
              <div className="rounded-xl border p-3"><div className="flex items-center gap-1.5 text-xs font-bold text-gray-500"><ArrowDownToLine className="h-3.5 w-3.5 text-emerald-500" />Answers matched</div><div className="text-2xl font-extrabold tabular-nums">{info.responses.toLocaleString()}</div></div>
            </div>
            <div className="flex flex-wrap gap-1.5 text-[11px]">{Object.entries(info.by_type as Record<string, number>).map(([k, v]) => <span key={k} className="rounded-full bg-muted px-2 py-0.5 font-mono font-bold">{k} × {v.toLocaleString()}</span>)}</div>
            {(info.unmatched_responses > 0 || info.unreadable_lines > 0) && (
              <div className="flex gap-2 rounded-lg border border-amber-300 bg-amber-50 p-2.5 text-xs text-amber-900"><TriangleAlert className="mt-0.5 h-4 w-4 shrink-0" />
                <span>{info.unmatched_responses > 0 && <>{info.unmatched_responses.toLocaleString()} messages answer an order that is not in the file and are left out. </>}{info.unreadable_lines > 0 && <>{info.unreadable_lines.toLocaleString()} lines were not readable as messages and are skipped.</>}</span></div>
            )}
            {!info.has_times && <div className="text-xs text-gray-500">No time stamps were found in the lines, so the replay uses the file order only; delay charts will be flat.</div>}
            <label className="block text-xs font-bold text-gray-600">Scenario name<Input className="mt-1" value={name} maxLength={100} onChange={(e) => setName(e.target.value)} /></label>
            <div className="text-[11px] text-gray-500">To replay it later, make sure the hub is clean and ready (no old orders or state) so the same orders get the same answers.</div>
          </div>
        )}
        <DialogFooter><Button variant="ghost" onClick={onClose}>Cancel</Button><Button disabled={!ok || busy || !name.trim()} onClick={() => void go()}>{busy ? 'Importing…' : 'Import as scenario'}</Button></DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
