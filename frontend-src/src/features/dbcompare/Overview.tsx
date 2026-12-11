import { Activity, ArrowRight, Boxes, Cable, Check, FolderKanban, GitCompareArrows, Workflow } from 'lucide-react'
import { useDbc } from './state'
import { ClassBar, Empty, ErrorBox, Panel, Skeleton, StatusBadge, ago, fmtInt } from './ui'
import { isActive, type Project, type RunStatus } from './api'

// the path of one reconciliation: each step is done, the next one, or still ahead
const STEPS = [
  { id: 'projects', label: 'Project', icon: FolderKanban },
  { id: 'connections', label: 'Connections', icon: Cable },
  { id: 'mapping', label: 'Mapping', icon: Workflow },
  { id: 'compare', label: 'Run', icon: GitCompareArrows },
  { id: 'results', label: 'Results', icon: Boxes },
] as const
const TERMINAL_OK = (s?: string | null) => !!s && (s.startsWith('completed') || s === 'partially_completed')

function Path({ project }: { project: Project | null }) {
  const { go } = useDbc()
  const done = [!!project, (project?.connections ?? 0) >= 2, (project?.mappings ?? 0) > 0, (project?.runs ?? 0) > 0, TERMINAL_OK(project?.last_run_status)]
  const next = done.indexOf(false)
  const NEXT_LABEL = ['Choose or create a project', 'Add the two connections', 'Make a mapping', 'Start a comparison', 'Open the results']
  const cur = next === -1 ? 4 : next
  return (
    <div className="flex flex-wrap items-center gap-3 rounded-3xl border border-border bg-surface p-3 shadow-card">
      <ol className="flex min-w-0 flex-1 items-center gap-1 overflow-x-auto" aria-label="Steps">
        {STEPS.map((st, i) => (
          <li key={st.id} className="flex flex-1 items-center gap-1 last:flex-none">
            <button type="button" onClick={() => go(st.id)} aria-current={i === cur ? 'step' : undefined}
              className={`flex items-center gap-2 whitespace-nowrap rounded-xl px-2 py-1.5 text-sm font-bold ${i === cur ? 'bg-primary/10 text-primary' : done[i] ? 'text-gray-800 hover:bg-muted' : 'text-gray-400 hover:bg-muted'}`}>
              <span className={`flex h-7 w-7 items-center justify-center rounded-full text-xs ${done[i] ? 'bg-emerald-500 text-white' : i === cur ? 'bg-primary text-white' : 'border border-border bg-surface'}`}>
                {done[i] ? <Check className="h-3.5 w-3.5" /> : <st.icon className="h-3.5 w-3.5" />}</span>{st.label}
            </button>
            {i < STEPS.length - 1 && <span className={`h-0.5 min-w-3 flex-1 rounded ${done[i] ? 'bg-emerald-400' : 'bg-border'}`} aria-hidden />}
          </li>
        ))}
      </ol>
      <button type="button" onClick={() => go(STEPS[cur].id)} className="flex shrink-0 items-center gap-1.5 rounded-xl bg-gradient-primary px-4 py-2 text-sm font-bold text-white shadow-glow">
        {NEXT_LABEL[cur]}<ArrowRight className="h-4 w-4 rtl:rotate-180" /></button>
    </div>
  )
}

export function Overview({ data, loading, error, project }: { data: any; loading: boolean; error: unknown; project: Project | null }) {
  const { go, setProject } = useDbc()
  if (loading) return <Skeleton rows={4} />
  if (error) return <ErrorBox error={error} />
  const runs = (data?.recent_runs ?? []).filter((r: any) => !project || r.project_id === project.id).slice(0, 6)
  return (
    <div className="space-y-4">
      <Path project={project} />
      <div>
        <Panel title="Recent runs" icon={Activity} tone="from-blue-500 to-indigo-500" bodyClass="p-0">
          {runs.length === 0 ? <Empty title="No comparison yet" action={<button type="button" onClick={() => go('compare')} className="rounded-xl bg-gradient-primary px-4 py-2 text-sm font-bold text-white">Start a comparison</button>}>
</Empty> : (
            <ul className="divide-y divide-border">
              {runs.map((r: any) => {
                const total = Object.values(r.summary || {}).reduce((a: number, v: any) => a + (typeof v === 'number' ? v : 0), 0)
                return (
                  <li key={r.id}>
                    <button type="button" className="grid w-full grid-cols-[1fr_auto] items-center gap-x-3 gap-y-1 px-4 py-2.5 text-start hover:bg-muted/60"
                      onClick={() => { setProject(r.project_id); go(isActive(r.status as RunStatus) ? 'monitor' : 'results', { projectId: r.project_id, runId: r.id }) }}>
                      <span className="min-w-0 truncate text-sm font-bold text-gray-900">{r.name || `Run ${r.id}`} <span className="font-normal text-gray-500">· {r.project}</span></span>
                      <StatusBadge status={r.status} />
                      <span className="col-span-2 flex items-center gap-3">
                        <ClassBar counts={r.summary || {}} className="flex-1" height={6} />
                        <span className="num shrink-0 text-[11px] text-gray-500">{total ? `${fmtInt(r.summary?.differences)} diff.` : r.phase || '—'} · {ago(r.created_at)}</span>
                      </span>
                    </button>
                  </li>
                )
              })}
            </ul>
          )}
        </Panel>
      </div>
    </div>
  )
}
