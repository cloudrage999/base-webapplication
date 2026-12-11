import { useEffect, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Braces, FileDown, FileSpreadsheet, FileText, Maximize2, Printer, Send, Share2 } from 'lucide-react'
import { toast } from 'sonner'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { useReportViewer } from '@/components/team/ReportViewer'
import { apiFetch } from '@/lib/api'
import { download, getText, send, TERMINAL, type Project, type Run } from './api'
import { RunPicker } from './ExecutionMonitor'
import { useDbc } from './state'
import { ClassBar, Empty, ErrorBox, Panel, Skeleton, StatusBadge, fmtInt, when } from './ui'

const FINISHED = ['completed', 'completed_with_warnings', 'partially_completed', 'failed']

export function Reports({ project }: { project: Project }) {
  const { runId, go } = useDbc()
  const rq = useQuery({ queryKey: ['dbc', 'run', runId], enabled: !!runId, queryFn: () => get(runId!) })
  const html = useQuery({ queryKey: ['dbc', 'report', runId], enabled: !!runId && !!rq.data && TERMINAL.includes(rq.data.status), staleTime: 60_000, queryFn: () => getText(`/runs/${runId}/report`) })
  const [share, setShare] = useState(false)
  const list = useQuery({ queryKey: ['dbc', 'runs', project.id], queryFn: () => apiFetch<{ runs: { id: number; status: string }[] }>(`/api/dbcompare/projects/${project.id}/runs?limit=100`) })
  useEffect(() => { if (!runId && list.data) { const f = list.data.runs.find((x) => FINISHED.includes(x.status)); if (f) go('reports', { runId: f.id }) } }, [list.data]) // eslint-disable-line react-hooks/exhaustive-deps
  const r = rq.data
  const dl = (path: string, name: string) => void download(path, name).then(() => toast.success('Download started')).catch((e) => toast.error((e as Error).message))
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2 rounded-2xl border border-border bg-surface px-3 py-2 shadow-sm">
        <FileText className="h-4 w-4 text-indigo-500" aria-hidden />
        <RunPicker project={project} value={runId} onChange={(id) => go('reports', { runId: id })} filter={(x) => TERMINAL.includes(x.status)} />
        {r && <StatusBadge status={r.status} />}
      </div>
      {!runId ? <div className="rounded-3xl border border-border bg-surface shadow-card"><Empty title="Pick a finished run">Reports, exports and sharing are per run.</Empty></div>
        : rq.isLoading ? <Skeleton rows={5} /> : rq.error ? <ErrorBox error={rq.error} /> : r && (
          <div className="grid gap-3 xl:grid-cols-[320px_minmax(0,1fr)]">
            <aside className="space-y-3">
              <Panel title="Export" icon={FileDown} tone="from-emerald-500 to-teal-500" bodyClass="p-3 space-y-2">
                <ExportBtn icon={FileSpreadsheet} title="Differences as CSV" onClick={() => dl(`/runs/${r.id}/export?fmt=csv`, `run-${r.id}.csv`)} />
                <ExportBtn icon={Braces} title="Differences as JSON" onClick={() => dl(`/runs/${r.id}/export?fmt=json`, `run-${r.id}.json`)} />
                <ExportBtn icon={FileText} title="Summary report (HTML)" disabled={!html.data}
                  onClick={() => { if (html.data) { const u = URL.createObjectURL(new Blob([html.data], { type: 'text/html' })); const a = document.createElement('a'); a.href = u; a.download = `run-${r.id}-report.html`; a.click(); setTimeout(() => URL.revokeObjectURL(u), 2000) } }} />
              </Panel>
              <Panel title="Share" icon={Share2} tone="from-violet-500 to-fuchsia-500" bodyClass="p-3" info="Masked values are never shared.">
                                <Button className="w-full" disabled={!FINISHED.includes(r.status)} onClick={() => setShare(true)}><Send className="h-4 w-4" /> Share to a team</Button>
              </Panel>
              <Panel title="At a glance" icon={FileText} tone="from-slate-500 to-slate-700" bodyClass="p-3 space-y-2 text-[12px]">
                <div className="flex justify-between"><span className="text-gray-500">Mapping</span><b>{r.mapping?.name} v{r.mapping?.version}</b></div>
                <div className="flex justify-between"><span className="text-gray-500">Finished</span><b>{when(r.finished_at)}</b></div>
                <div className="flex justify-between"><span className="text-gray-500">Differences</span><b className="num">{fmtInt(r.summary?.differences)}</b></div>
                <ClassBar counts={r.summary ?? {}} />
              </Panel>
            </aside>
            <Panel title="Report preview" icon={Printer} tone="from-indigo-500 to-violet-500" bodyClass="p-0"
              actions={html.data && <Button size="sm" variant="outline" onClick={() => void useReportViewer.getState().show(`Run #${r.id} report`, new Blob([html.data!]))}><Maximize2 className="h-3.5 w-3.5" /> Full screen</Button>}>
              {html.isLoading ? <div className="p-4"><Skeleton rows={8} /></div> : html.error ? <div className="p-4"><ErrorBox error={html.error} /></div>
                : html.data && <iframe title={`Run ${r.id} report`} sandbox="" referrerPolicy="no-referrer" srcDoc={html.data} className="h-[75vh] w-full bg-white" />}
            </Panel>
          </div>
        )}
      {share && r && <ShareDialog r={r} onClose={() => setShare(false)} />}
    </div>
  )
}

const get = (id: number) => apiFetch<Run>(`/api/dbcompare/runs/${id}`)

function ExportBtn({ icon: I, title, sub, onClick, disabled }: { icon: typeof FileText; title: string; sub?: string; onClick: () => void; disabled?: boolean }) {
  return (
    <button type="button" onClick={onClick} disabled={disabled} className="group flex w-full items-center gap-3 rounded-xl border border-border p-2.5 text-start transition-colors hover:border-primary/50 hover:bg-muted/50 disabled:opacity-50">
      <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-gradient-to-br from-emerald-500 to-teal-500 text-white shadow-sm"><I className="h-4 w-4" /></span>
      <span className="min-w-0"><span className="block text-sm font-bold text-gray-900">{title}</span>{sub && <span className="block text-[11px] text-gray-500">{sub}</span>}</span>
    </button>
  )
}

function ShareDialog({ r, onClose }: { r: Run; onClose: () => void }) {
  const groups = useQuery({ queryKey: ['ws', 'groups'], queryFn: () => apiFetch<{ items: { id: number; name: string; my_role: string }[] }>('/api/workspace/groups?limit=200') })
  const [gid, setGid] = useState<number | ''>('')
  const [title, setTitle] = useState(`DB comparison — ${r.mapping?.name ?? 'run'} #${r.id}`)
  const [desc, setDesc] = useState('')
  const [busy, setBusy] = useState(false)
  const go = async () => {
    setBusy(true)
    try { await send('POST', `/runs/${r.id}/share`, { group_id: gid, title, description: desc }); toast.success('Report shared to the team library'); onClose() }
    catch (e) { toast.error((e as Error).message) } finally { setBusy(false) }
  }
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="max-w-md">
        <DialogHeader className="flex-col items-start gap-1"><DialogTitle>Share the report</DialogTitle><DialogDescription className="block text-xs font-normal leading-snug text-gray-600">Members of the group see it in their library as a database comparison report.</DialogDescription></DialogHeader>
        <div className="space-y-3">
          <label className="block text-xs font-bold text-gray-600">Group<select value={gid} onChange={(e) => setGid(Number(e.target.value))} className="mt-1 block w-full rounded-lg border border-border bg-surface px-2 py-1.5 text-sm">
            <option value="">Choose…</option>{(groups.data?.items ?? []).map((g) => <option key={g.id} value={g.id}>{g.name} ({g.my_role})</option>)}</select></label>
          <label className="block text-xs font-bold text-gray-600">Title<Input value={title} maxLength={200} onChange={(e) => setTitle(e.target.value)} className="mt-1" /></label>
          <label className="block text-xs font-bold text-gray-600">Note<textarea value={desc} maxLength={2000} rows={3} onChange={(e) => setDesc(e.target.value)} className="mt-1 w-full rounded-lg border border-border bg-surface p-2 text-sm" /></label>
        </div>
        <DialogFooter><Button variant="outline" onClick={onClose}>Cancel</Button><Button disabled={!gid || !title.trim() || busy} onClick={() => void go()}><Send className="h-4 w-4" /> Share</Button></DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
