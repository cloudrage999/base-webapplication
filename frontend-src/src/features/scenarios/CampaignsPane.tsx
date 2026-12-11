import { useEffect, useState } from 'react'
import { useTabPollFn } from '@/lib/tabActive'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import { FileDown, FileText, Play, RotateCcw, Share2 } from 'lucide-react'
import { apiFetch } from '@/lib/api'
import { authedBlob, shareToTeam } from '@/lib/teamShare'
import { useReportViewer } from '@/components/team/ReportViewer'
import { Card, CardContent, SectionPill } from '@/components/ui/card'
import { Button } from '@/components/ui/button'
import { fmtDateTime } from '@/lib/time'
import { API, Any, Empty, StatusBadge, VerdictBadge, downloadAuthed, n0 } from './shared'
import { useScenarioNav } from './scenarioCtx'

/** Everything that was sent as a list: each row is one list run; open it to see the verdict of every scenario, replay one, read its report, download or share the results. */
export function CampaignsPane({ focusId, onReuse, groupId }: { focusId?: number | null; onReuse?: (suite: { scenario_id: number; name: string }[]) => void; groupId?: number }) {
  const qc = useQueryClient()
  const nav = useScenarioNav()
  const [open, setOpen] = useState<number | null>(focusId ?? null)
  useEffect(() => { if (focusId) setOpen(focusId) }, [focusId])
  const [cmp, setCmp] = useState<number[]>([])
  const tabPoll = useTabPollFn()
  const list = useQuery({ queryKey: ['scn-camps'], queryFn: () => apiFetch<Any>(`${API}/campaigns`), refetchInterval: tabPoll(3000) })
  const detail = useQuery({ queryKey: ['scn-camp', open], enabled: open !== null, queryFn: () => apiFetch<Any>(`${API}/campaigns/${open}`), refetchInterval: tabPoll(1500) })
  const cmpq = useQuery({ queryKey: ['scn-camp-cmp', cmp], enabled: cmp.length === 2, queryFn: () => apiFetch<Any>(`${API}/campaigns/compare?a=${cmp[0]}&b=${cmp[1]}`) })
  const confirm = useMutation({ mutationFn: (id: number) => apiFetch(`${API}/gates/c${id}/confirm`, { method: 'POST' }), onError: (e) => toast.error((e as Error).message) })
  const cancel = useMutation({ mutationFn: (id: number) => apiFetch(`${API}/campaigns/${id}/cancel`, { method: 'POST' }), onSuccess: () => void qc.invalidateQueries({ queryKey: ['scn-camps'] }) })
  const camps: Any[] = (list.data?.campaigns ?? []).filter((c: Any) => groupId === undefined || c.options?.group_id === groupId)
  const d = detail.data
  const fname = d ? `list-run-${d.id}.json` : 'list-run.json'
  const failed = (d?.results ?? []).filter((r: Any) => r.state && !['pass', 'no_baseline'].includes(r.state)).length

  return (
    <div className="space-y-3">
      <Card><CardContent className="!p-3">
        <SectionPill color="teal">History</SectionPill>
        {camps.length === 0 ? <Empty>Nothing has been sent yet.</Empty> : (
          <div className="max-h-80 overflow-auto"><table className="w-full text-xs"><thead><tr><th /><th>Name</th><th>Build</th><th>Hub</th><th>Status</th><th>Result</th><th>Seconds</th><th>Started</th><th>Reports</th></tr></thead>
            <tbody>{camps.map((c) => (
              <tr key={c.id} className={`cursor-pointer border-t border-border hover:bg-muted ${open === c.id ? 'bg-primary/5' : ''}`} onClick={() => setOpen(c.id)}>
                <td onClick={(e) => e.stopPropagation()}><input type="checkbox" aria-label="Select two to compare them" title="Select two to compare them" checked={cmp.includes(c.id)} onChange={(e) => setCmp((x) => (e.target.checked ? [...x, c.id].slice(-2) : x.filter((y) => y !== c.id)))} /></td>
                <td className="py-1" data-no-i18n>{c.name}</td><td data-no-i18n>{c.build_label || '—'}</td><td data-no-i18n>{c.hub_name || (c.target === 'hub' ? '—' : 'simulator')}</td><td><StatusBadge status={c.status} /></td>
                <td className="num" data-no-i18n>{c.summary?.total ? <span className={c.summary.passed === c.summary.total ? 'font-bold text-green-700' : 'font-bold text-red-700'}>{c.summary.passed}/{c.summary.total} as expected</span> : '—'}</td>
                <td className="num">{c.summary?.seconds ?? '—'}</td><td>{fmtDateTime(c.created_at)}</td>
                <td className="whitespace-nowrap" onClick={(e) => e.stopPropagation()}>
                  <Button size="icon" variant="ghost" className="h-8 w-8" aria-label="View the report" title="View the report" onClick={() => void authedBlob(`${API}/campaigns/${c.id}/report?format=html`).then((b) => useReportViewer.getState().show(`List run: ${c.name}`, b)).catch((e: Error) => toast.error(e.message))}><FileText className="h-4 w-4" /></Button>
                  <Button size="icon" variant="ghost" className="h-8 w-8" aria-label="Download the report" title="Download the report (HTML)" onClick={() => void downloadAuthed(`${API}/campaigns/${c.id}/report?format=html`, `list-run-${c.id}.html`).catch((e: Error) => toast.error(e.message))}><FileDown className="h-4 w-4" /></Button>
                  <Button size="icon" variant="ghost" className="h-8 w-8" aria-label="Share the report" title="Share the report with a team group" onClick={() => shareToTeam({ kind: 'file', title: c.name, filename: `list-run-${c.id}.html`, description: 'List run report', getBlob: () => authedBlob(`${API}/campaigns/${c.id}/report?format=html`) })}><Share2 className="h-4 w-4" /></Button>
                </td>
              </tr>))}</tbody></table></div>
        )}
        {cmp.length === 2 && cmpq.data && (
          <div className="mt-3 rounded-lg border border-border p-2 text-xs">
            <div className="mb-1 font-bold">The two list runs compared</div>
            <table className="w-full"><thead><tr className="text-start text-gray-500"><th className="text-start">Scenario</th><th className="text-start">First</th><th className="text-start">Second</th><th className="text-start">Change</th></tr></thead>
              <tbody>{(cmpq.data.scenarios ?? []).map((r: Any, i: number) => <tr key={i} className="border-t border-border"><td className="py-1" data-no-i18n>{r.name}</td><td><VerdictBadge state={r.a} /></td><td><VerdictBadge state={r.b} /></td><td>{!r.comparable ? 'not comparable' : r.diff_orders ? `${n0(r.diff_orders)} orders differ` : 'identical'}</td></tr>)}</tbody></table>
          </div>
        )}
      </CardContent></Card>

      {d && (
        <Card><CardContent className="!p-3">
          <div className="mb-2 flex flex-wrap items-center gap-2">
            <SectionPill color="pink" className="!mb-0">{d.name}</SectionPill><StatusBadge status={d.status} />
            {d.status === 'done' && <span className={`text-xs font-bold ${failed ? 'text-red-700' : 'text-green-700'}`}>{failed ? `${failed} of ${(d.results ?? []).length} need a look` : 'all as expected'}</span>}
            <div className="ms-auto flex flex-wrap gap-1.5">
              {['queued', 'running', 'awaiting_reset'].includes(d.status) && <Button size="sm" variant="danger" onClick={() => cancel.mutate(d.id)}>Cancel</Button>}
              {onReuse && <Button size="sm" variant="outline" onClick={() => onReuse((d.suite ?? []).map((s: Any) => ({ scenario_id: s.scenario_id, name: s.name })))}><RotateCcw className="h-3.5 w-3.5" /> Use as new list</Button>}
              <Button size="sm" variant="outline" onClick={() => void downloadAuthed(`${API}/campaigns/${d.id}/report?format=junit`, `list-run-${d.id}.xml`).catch((e: Error) => toast.error(e.message))}><FileDown className="h-3.5 w-3.5" /> JUnit</Button>
              <Button size="sm" variant="outline" onClick={() => void downloadAuthed(`${API}/campaigns/${d.id}/report?format=json`, fname).catch((e: Error) => toast.error(e.message))}><FileDown className="h-3.5 w-3.5" /> JSON</Button>
              <Button size="sm" variant="outline" onClick={() => shareToTeam({ kind: 'file', title: d.name, filename: fname, description: `${(d.suite ?? []).length} scenarios run in order`, getBlob: () => authedBlob(`${API}/campaigns/${d.id}/report?format=json`) })}><Share2 className="h-3.5 w-3.5" /> Share</Button>
            </div>
          </div>
          {d.status === 'awaiting_reset' && <div className="mb-2 flex flex-wrap items-center gap-2 rounded bg-amber-50 p-2 text-xs text-amber-900">Reset the hub to the clean state, then continue.<Button size="sm" onClick={() => confirm.mutate(d.id)}>Hub reset — continue</Button></div>}
          {d.error && <div className="mb-2 rounded bg-red-50 p-2 text-xs text-red-700">{d.error}</div>}
          <div className="overflow-x-auto"><table className="w-full text-xs"><thead><tr className="text-start text-gray-500"><th className="py-1 text-start">#</th><th className="text-start">Scenario</th><th className="text-start">{groupId !== undefined ? 'Run replayed' : 'Verdict'}</th><th className="text-end">Checks failed</th><th className="text-end">Differing orders</th><th className="text-end">Seconds</th><th /></tr></thead>
            <tbody>{(d.suite ?? []).map((s: Any, i: number) => {
              const r = (d.results ?? [])[i] ?? {}
              const running = d.current_index === i && d.status === 'running'
              return (
                <tr key={i} className="border-t border-border">
                  <td className="num py-1">{i + 1}</td><td data-no-i18n>{s.name}{running ? ' …' : ''}</td><td>{running && !r.state ? <span className="inline-flex items-center gap-1 text-sky-700"><Play className="h-3 w-3" />running</span> : groupId !== undefined ? <span data-no-i18n className="text-gray-600">{s.source_run ?? '—'}</span> : <VerdictBadge state={r.state} />}</td>
                  <td className="num text-end">{r.expectations?.failed ?? '—'}</td><td className="num text-end">{n0(r.diff_orders)}</td><td className="num text-end">{r.seconds ?? '—'}</td>
                  <td className="whitespace-nowrap text-end">{r.run_id && <>
                    <Button size="sm" variant="ghost" onClick={() => nav.open(s.scenario_id, r.run_id, 'replay')}>Open run</Button>
                    <Button size="sm" variant="ghost" aria-label="Report" title="Read the report of this run" onClick={() => void authedBlob(`${API}/runs/${r.run_id}/report?format=html`).then((b) => { void useReportViewer.getState().show(`Report: ${s.name}`, b) }).catch((e: Error) => toast.error(e.message))}><FileText className="h-3.5 w-3.5" /></Button></>}</td>
                </tr>)
            })}</tbody></table></div>
          <p className="mt-2 text-[11px] text-gray-500">Every row is a normal run: it also appears in that scenario’s Runs tab.</p>
        </CardContent></Card>
      )}
    </div>
  )
}
