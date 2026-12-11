import { useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import { Anchor, FileDown, FileText, GitCompare, Link2, Link2Off, PencilLine, Play, Share2, Trash2 } from 'lucide-react'
import { apiFetch } from '@/lib/api'
import { confirmDialog, promptDialog } from '@/store/confirm'
import { ctxMenu } from '@/components/ui/context-menu'
import { Card, CardContent } from '@/components/ui/card'
import { Button } from '@/components/ui/button'
import { Hint } from '@/components/ui/hint'
import { authedBlob, shareToTeam } from '@/lib/teamShare'
import { useReportViewer } from '@/components/team/ReportViewer'
import { API, Any, Empty, StatusBadge, downloadAuthed, runName } from './shared'
import { BaselinePicker, when } from './BaselineSection'
import { TimelineChart } from './TimelineChart'

/** Every run of the scenario: right-click a row to rename it, give it a base, make it the scenario's baseline, export or delete it. */
export function RunHistory({ sid, cur, runs, scenarios, selected, onSelect, canEdit, onCompare, onWatch, baseFor, compareBox }: {
  baseFor?: (id: string) => string | null; compareBox?: React.ReactNode; sid: number; cur: Any; runs: Any[]; scenarios: Any[]; selected: string | null; onSelect: (id: string) => void; canEdit: boolean
  onCompare: (ids: string[], base: string | null) => void; onWatch: (id: string) => void
}) {
  const qc = useQueryClient()
  const [ticked, setTicked] = useState<string[]>([])
  const inval = () => { void qc.invalidateQueries({ queryKey: ['scn-runs', sid] }); void qc.invalidateQueries({ queryKey: ['scn-list'] }); void qc.invalidateQueries({ queryKey: ['scn-details', sid] }); void qc.invalidateQueries({ queryKey: ['scn', sid] }) }
  const patch = useMutation({ mutationFn: ({ id, body }: { id: string; body: Any }) => apiFetch(`${API}/runs/${id}`, { method: 'PATCH', body }), onSuccess: inval, onError: (e) => toast.error((e as Error).message) })
  const del = useMutation({ mutationFn: (ids: string[]) => Promise.all(ids.map((i) => apiFetch(`${API}/runs/${i}`, { method: 'DELETE' }))), onSuccess: (_, ids) => { setTicked((t) => t.filter((x) => !ids.includes(x))); inval() }, onError: (e) => toast.error((e as Error).message) })
  const nameOf = (id?: string | null) => { const r = runs.find((x) => x.id === id); return r ? (runName(r)) : id ? 'run of another scenario' : '—' }
  const rename = async (r: Any) => { const v = await promptDialog({ title: 'Rename run', message: 'A name you will recognise later, e.g. “after release 2026.10”.', defaultValue: r.name || '' }); if (v !== null) patch.mutate({ id: r.id, body: { name: v } }) }
  const remove = async (ids: string[]) => { if (await confirmDialog({ title: ids.length > 1 ? `Delete ${ids.length} runs` : 'Delete run', message: ids.length > 1 ? `Delete these ${ids.length} runs with their recorded responses? Runs that used them as base lose that link.` : `Delete run “${nameOf(ids[0])}” with its recorded responses? Runs that used it as base lose that link.`, confirmLabel: 'Delete', destructive: true })) del.mutate(ids) }
  const menu = (r: Any) => () => [
    { label: 'Show on the left', icon: Play, onSelect: () => onWatch(r.id), disabled: r.status !== 'done' },
    { label: 'Compare with the left run', icon: GitCompare, onSelect: () => onCompare([selected ?? r.id], r.id), disabled: r.status !== 'done' || !selected || selected === r.id },
    { label: 'Rename…', icon: PencilLine, onSelect: () => void rename(r), disabled: !canEdit, separatorBefore: true },
    { label: 'Export run', icon: FileDown, onSelect: () => void downloadAuthed(`${API}/runs/${r.id}/package`, `run-${r.id.slice(0, 8)}.json`).catch((e) => toast.error(e.message)) },
    { label: 'Delete…', icon: Trash2, danger: true, onSelect: () => void remove([r.id]), disabled: !canEdit, separatorBefore: true },
  ]
  const reportOf = (r: Any) => {
    const base = baseFor?.(r.id) ?? null     // a run with a baseline gets the comparison report (charts, side-by-side results, differences); one without gets its own report
    if (base && base !== r.id) { const bn = runs.find((x) => x.id === base); return { url: `${API}/runs/${base}/compare/${r.id}/report`, nm: `comparison-${base.slice(0, 8)}-${r.id.slice(0, 8)}.html`, title: `Comparison: ${cur?.name ?? 'scenario'} · ${bn ? runName(bn) : 'baseline'} vs ${runName(r)}`, cmp: true } }
    const url = `${API}/runs/${r.id}/report`; const nm = `report-${(cur?.name ?? 'scenario').replace(/[^\w.-]+/g, '_')}-${r.id.slice(0, 8)}.html`; return { url, nm, title: `Test report: ${cur?.name ?? 'scenario'} · ${runName(r)}`, cmp: false } }
  const reportButtons = (r: Any) => {
    const { url, nm, title, cmp } = reportOf(r)
    const what = cmp ? 'comparison report' : 'report'
    const ib = 'inline-flex h-7 w-7 items-center justify-center rounded-md text-gray-500 hover:bg-primary/10 hover:text-primary'
    return (<>
      <button type="button" className={ib} title={`View ${what}`} aria-label={`View ${what}`} onClick={() => void authedBlob(`${url}?format=html`).then((b) => { void useReportViewer.getState().show(title, b) }).catch((e: Error) => toast.error(e.message))}><FileText className="h-4 w-4" /></button>
      <button type="button" className={ib} title={`Download ${what}`} aria-label={`Download ${what}`} onClick={() => void downloadAuthed(`${url}?format=html`, nm).catch((e: Error) => toast.error(e.message))}><FileDown className="h-4 w-4" /></button>
      <button type="button" className={ib} title={`Share ${what} with a team group`} aria-label={`Share ${what}`} onClick={() => shareToTeam({ kind: 'file', title, filename: nm, description: `${runName(r)} · ${cur?.name ?? ''}`, getBlob: () => authedBlob(`${url}?format=html`) })}><Share2 className="h-4 w-4" /></button>
    </>)
  }
  return (
    <div className="space-y-4">
      <Card><CardContent>
        <div className="mb-2 flex flex-wrap items-center gap-2">
          <h3 className="text-base font-extrabold">Run history</h3><Hint>Click a run to show it on the left; right-click it to compare it with the left run. The icons at the end of a row show, download or share that run's report.</Hint>
          <div className="ms-auto flex gap-2">
            {canEdit && <Button size="sm" variant="outline" disabled={ticked.length < 1 || del.isPending} onClick={() => void remove(ticked)}><Trash2 className="h-3.5 w-3.5 text-red-600" /> Delete{ticked.length ? ` (${ticked.length})` : ''}</Button>}
          </div>
        </div>
        {compareBox && <div className="mb-3">{compareBox}</div>}
        {runs.length === 0 ? <Empty>No runs yet. Press <b>Start run</b> above.</Empty> : (
          <div className="max-h-[26rem] overflow-auto rounded-xl border border-border"><table className="w-full border-collapse text-center text-xs">
            <thead className="sticky top-0 z-10"><tr className="bg-muted text-[11px] uppercase tracking-wide text-gray-500"><th className="px-3 py-2.5 font-bold"></th><th className="px-3 py-2.5 font-bold">Run</th><th className="px-3 py-2.5 font-bold">Started</th><th className="px-3 py-2.5 font-bold">Hub</th><th className="px-3 py-2.5 font-bold">Status</th><th className="px-3 py-2.5 font-bold">Report</th></tr></thead>
            <tbody>{runs.map((r) => (
              <tr key={r.id} {...ctxMenu(menu(r))} onClick={() => onSelect(r.id)} className={`cursor-pointer border-t border-border transition-colors ${selected === r.id ? 'bg-primary/10' : 'odd:bg-transparent even:bg-muted/30 hover:bg-primary/5'}`}>
                <td className="w-9 ps-3" onClick={(e) => e.stopPropagation()}>{r.status === 'done' && <input type="checkbox" aria-label="Tick run" checked={ticked.includes(r.id)} onChange={() => setTicked((t) => (t.includes(r.id) ? t.filter((x) => x !== r.id) : t.length >= 8 ? t : [...t, r.id]))} />}</td>
                <td className="px-3 py-2.5 font-semibold" data-no-i18n>{runName(r)}{r.repeat_group ? <span className="ms-1 rounded bg-indigo-100 px-1 text-[10px] text-indigo-700" title="part of a repeated series">series</span> : null}</td>
                <td className="num px-3 py-2.5">{when(r.started_at ?? r.created_at)}</td><td className="px-3 py-2.5" data-no-i18n>{r.hub_name || r.target}</td>
                <td className="px-3 py-2.5"><StatusBadge status={r.status} /></td>
                <td className="whitespace-nowrap px-3 py-1.5" onClick={(e) => e.stopPropagation()}>{r.status === 'done' && reportButtons(r)}</td>
              </tr>))}</tbody>
          </table></div>
        )}
      </CardContent></Card>
    </div>
  )
}
