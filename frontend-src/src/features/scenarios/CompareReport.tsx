import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { toast } from 'sonner'
import { FileDown, FileText, Share2, SlidersHorizontal } from 'lucide-react'
import { apiFetch } from '@/lib/api'
import { authedBlob, shareToTeam } from '@/lib/teamShare'
import { useReportViewer } from '@/components/team/ReportViewer'
import { Button } from '@/components/ui/button'
import { API, Any, downloadAuthed, runName } from './shared'

/** Report of two runs side by side. By default everything is compared; the panel limits it to chosen response fields and chosen database values. */
export function CompareReport({ a, b, name }: { a: Any; b: Any; name: string }) {
  const [open, setOpen] = useState(false)
  const [f, setF] = useState<Set<string> | null>(null)
  const [d, setD] = useState<Set<string> | null>(null)
  const q = useQuery({ queryKey: ['scn-cmp-opt', a.id, b.id], enabled: open, queryFn: () => apiFetch<Any>(`${API}/runs/${a.id}/compare/${b.id}/options`) })
  const fields: Any[] = q.data?.fields ?? []
  const dbs: Any[] = q.data?.db ?? []
  const fSel = f ?? new Set(fields.map((x) => x.key))
  const dSel = d ?? new Set(dbs.map((x) => x.key))
  const toggle = (s: Set<string>, set: (v: Set<string>) => void, k: string) => { const n = new Set(s); if (n.has(k)) n.delete(k); else n.add(k); set(n) }
  const url = () => {
    const p = new URLSearchParams({ format: 'html' })
    if (f) p.set('fields', [...f].join(','))
    if (d) p.set('db', [...d].join('~'))
    return `${API}/runs/${a.id}/compare/${b.id}/report?${p}`
  }
  const title = `Comparison: ${name} · ${runName(a)} vs ${runName(b)}`
  const fn = `comparison-${a.id.slice(0, 8)}-${b.id.slice(0, 8)}.html`
  const err = (e: Error) => toast.error(e.message)
  const chip = (on: boolean) => `rounded-full border px-2.5 py-0.5 text-[11px] font-bold ${on ? 'border-primary bg-primary/10 text-primary' : 'border-border text-gray-500'}`
  return (
    <div className="rounded-xl border border-border bg-muted/30 p-2">
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-xs font-extrabold">Comparison report</span>
        <Button size="sm" variant="outline" onClick={() => setOpen(!open)}><SlidersHorizontal className="h-3.5 w-3.5" /> Choose what to compare</Button>
        <span className="ms-auto flex gap-1">
          <Button size="sm" variant="outline" onClick={() => void authedBlob(url()).then((x) => { void useReportViewer.getState().show(title, x) }).catch(err)}><FileText className="h-3.5 w-3.5" /> View</Button>
          <Button size="sm" variant="outline" onClick={() => void downloadAuthed(url(), fn).catch(err)}><FileDown className="h-3.5 w-3.5" /> Download</Button>
          <Button size="sm" variant="outline" onClick={() => shareToTeam({ kind: 'file', title, filename: fn, description: title, getBlob: () => authedBlob(url()) })}><Share2 className="h-3.5 w-3.5" /> Share</Button>
        </span>
      </div>
      {open && (
        <div className="mt-2 grid gap-3 md:grid-cols-2">
          <div>
            <div className="mb-1 flex items-center gap-2 text-xs font-bold">Response fields that differ
              <button type="button" className="text-primary" onClick={() => setF(new Set(fields.map((x) => x.key)))}>all</button>
              <button type="button" className="text-primary" onClick={() => setF(new Set())}>none</button></div>
            <div className="flex flex-wrap gap-1">
              {q.isLoading && <span className="text-xs text-gray-500">reading…</span>}
              {!q.isLoading && fields.length === 0 && <span className="text-xs text-gray-500">No response field differs.</span>}
              {fields.map((x) => <button key={x.key} type="button" className={chip(fSel.has(x.key))} onClick={() => toggle(fSel, setF, x.key)} title={`${x.count} orders`}>{x.msg}.{x.name} · {x.count}</button>)}
            </div>
          </div>
          <div>
            <div className="mb-1 flex items-center gap-2 text-xs font-bold">Database values
              <button type="button" className="text-primary" onClick={() => setD(new Set(dbs.map((x) => x.key)))}>all</button>
              <button type="button" className="text-primary" onClick={() => setD(new Set())}>none</button></div>
            <div className="flex flex-wrap gap-1">
              {!q.isLoading && dbs.length === 0 && <span className="text-xs text-gray-500">Neither run has database values.</span>}
              {dbs.map((x) => <button key={x.key} type="button" className={chip(dSel.has(x.key))} onClick={() => toggle(dSel, setD, x.key)}>{x.after_order ? `#${x.after_order} ` : ''}{x.table || x.label || 'query'}{x.column ? `.${x.column}` : ''}</button>)}
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
