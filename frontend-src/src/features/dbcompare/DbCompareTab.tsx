import { lazy, Suspense, useEffect } from 'react'
import { useQuery } from '@tanstack/react-query'
import {
  Boxes, Cable, DatabaseZap, GitCompareArrows, History, LayoutDashboard, Network, ScanSearch, ShieldCheck, Workflow,
} from 'lucide-react'
import { PageHero } from '@/components/ui/PageHero'
import { VerticalTabs, type VTab } from '@/components/ui/VerticalTabs'
import { ErrorBoundary } from '@/components/ui/ErrorBoundary'
import { useTabPoll } from '@/lib/tabActive'
import { get, type Project } from './api'
import { useDbc, type Sub } from './state'
import { Empty, Skeleton, fmtInt } from './ui'
import { Overview } from './Overview'
import { Projects } from './Projects'
import { Connections } from './Connections'

// Heavier workspaces are their own chunks, loaded on first use.
const SchemaExplorer = lazy(() => import('./SchemaExplorer').then((m) => ({ default: m.SchemaExplorer })))
const MappingStudio = lazy(() => import('./MappingStudio').then((m) => ({ default: m.MappingStudio })))
const ComparisonStudio = lazy(() => import('./ComparisonStudio').then((m) => ({ default: m.ComparisonStudio })))
const ExecutionMonitor = lazy(() => import('./ExecutionMonitor').then((m) => ({ default: m.ExecutionMonitor })))
const ResultsExplorer = lazy(() => import('./ResultsExplorer').then((m) => ({ default: m.ResultsExplorer })))
const RunHistory = lazy(() => import('./RunHistory').then((m) => ({ default: m.RunHistory })))
const Reports = lazy(() => import('./Reports').then((m) => ({ default: m.Reports })))
const Administration = lazy(() => import('./Administration').then((m) => ({ default: m.Administration })))

const NEEDS_PROJECT: Sub[] = ['connections', 'schema', 'mapping', 'compare', 'monitor', 'results', 'history', 'reports']

export function DbCompareTab({ active = true }: { active?: boolean }) {
  const { sub, go, projectId, setProject } = useDbc()
  const poll = useTabPoll(active ? 15000 : 600000)
  const projects = useQuery({ queryKey: ['dbc', 'projects'], queryFn: () => get<{ projects: Project[] }>('/projects'), refetchInterval: poll })
  const overview = useQuery({ queryKey: ['dbc', 'overview'], queryFn: () => get<any>('/overview'), refetchInterval: useTabPoll(active ? 5000 : 600000) })
  const list = projects.data?.projects ?? []
  const project = list.find((p) => p.id === projectId) ?? null
  // a project that disappeared (archived, access removed) is forgotten; with exactly one project it is chosen for you
  useEffect(() => {
    if (!projects.data) return
    if (projectId && !list.some((p) => p.id === projectId)) setProject(null)
    else if (!projectId && list.length === 1) setProject(list[0].id)
  }, [projects.data]) // eslint-disable-line react-hooks/exhaustive-deps

  const act = overview.data?.totals?.active ?? 0
  // ONE row of tabs: Projects live under Overview, the live monitor with the comparison set-up, Reports with Run History
  // (the old workspace ids still work, so links and hand-offs such as "start a run -> monitor" land in the right place)
  const TAB_OF: Partial<Record<Sub, Sub>> = { projects: 'overview', monitor: 'compare', reports: 'history' }
  const rail: VTab<Sub>[] = [
    { id: 'overview', label: 'Overview', icon: LayoutDashboard },
    { id: 'connections', label: 'Connections', icon: Cable },
    { id: 'schema', label: 'Schema', icon: ScanSearch },
    { id: 'mapping', label: 'Mapping', icon: Workflow },
    { id: 'compare', label: 'Run', icon: GitCompareArrows,
      badge: act ? <span className="rounded-full bg-blue-600 px-1.5 text-[10px] font-black text-white">{act}</span> : undefined },
    { id: 'results', label: 'Results', icon: Boxes },
    { id: 'history', label: 'History & reports', icon: History },
    { id: 'admin', label: 'Administration', icon: ShieldCheck },
  ]
  const tab = TAB_OF[sub] ?? sub
  // a hand-off to a part shown lower in a merged tab scrolls to it
  useEffect(() => { if (sub === 'projects' || sub === 'reports' || sub === 'monitor') window.setTimeout(() => document.getElementById(`dbc-part-${sub}`)?.scrollIntoView({ behavior: 'smooth', block: 'start' }), 120) }, [sub])
  const t = overview.data?.totals
  return (
    <div className="dbc scn-calm space-y-4">
      <PageHero icon={DatabaseZap} title="Database Compare"
        stats={t ? [
          { label: 'Projects', value: fmtInt(list.length) },
          { label: 'Active runs', value: fmtInt(t.active), tone: t.active ? 'good' : 'default' },
          { label: 'Rows compared', value: fmtInt(t.rows) },
          { label: 'Differences found', value: fmtInt(t.differences), tone: t.differences ? 'warn' : 'default' },
          ...(overview.data?.kill_switch ? [{ label: 'Kill switch', value: 'ENGAGED', tone: 'bad' as const }] : []),
        ] : undefined}
        actions={
          <label className="flex items-center gap-2 rounded-2xl border border-border bg-surface/90 px-3 py-1.5 text-xs font-bold text-gray-600 shadow-sm backdrop-blur">
            <Network className="h-4 w-4 text-primary" aria-hidden />Project
            <select value={projectId ?? ''} onChange={(e) => setProject(e.target.value ? Number(e.target.value) : null)} aria-label="Current project"
              className="min-w-[180px] max-w-[260px] rounded-lg border border-border bg-surface px-2 py-1 text-sm font-bold text-gray-900">
              <option value="">{list.length ? 'Choose a project…' : 'No project yet'}</option>
              {list.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
            </select>
          </label>
        }>
        <VerticalTabs ariaLabel="Database Compare sections" tabs={rail} value={tab} onChange={(s) => go(s)} />
      </PageHero>
      {project && NEEDS_PROJECT.includes(sub) && (
        <div className="flex flex-wrap items-center gap-2 px-1 text-xs text-gray-500">
          <span className="font-bold text-gray-800">{project.name}</span>·<span>{fmtInt(project.connections)} connection(s)</span>·<span>{fmtInt(project.mappings)} mapping(s)</span>·
          <span>{fmtInt(project.runs)} run(s)</span>·<span>your role: <b className="text-gray-700">{project.my_role}</b></span>
        </div>
      )}
      <ErrorBoundary label="Database Compare">
        <Suspense fallback={<Skeleton rows={4} />}>
          {NEEDS_PROJECT.includes(sub) && !project ? (
            <div className="rounded-3xl border border-border bg-surface shadow-card">
              <Empty title={list.length ? 'Choose a project first' : 'Create your first project'}
                action={<button type="button" onClick={() => go('projects')} className="rounded-xl bg-gradient-primary px-4 py-2 text-sm font-bold text-white shadow-glow">{list.length ? 'Open Projects' : 'New project'}</button>}>
              </Empty>
            </div>
          ) : tab === 'overview' ? (
            <div className="space-y-4">
              <Overview data={overview.data} loading={overview.isLoading} error={overview.error} project={project} />
              <div id="dbc-part-projects" className="scroll-mt-24"><Projects projects={list} loading={projects.isLoading} /></div>
            </div>
          )
            : sub === 'connections' ? <Connections project={project!} />
            : sub === 'schema' ? <SchemaExplorer project={project!} />
            : sub === 'mapping' ? <MappingStudio project={project!} />
            : tab === 'compare' ? (
              <div className="space-y-4">
                {sub === 'monitor' && <div id="dbc-part-monitor" className="scroll-mt-24"><ExecutionMonitor project={project!} active={active} /></div>}
                <ComparisonStudio project={project!} />
                {sub !== 'monitor' && ((project?.runs ?? 0) > 0 || act > 0) && <div id="dbc-part-monitor" className="scroll-mt-24"><ExecutionMonitor project={project!} active={active} /></div>}
              </div>
            )
            : sub === 'results' ? <ResultsExplorer project={project!} />
            : tab === 'history' ? (
              <div className="space-y-4">
                <RunHistory project={project!} />
                {((project?.runs ?? 0) > 0 || sub === 'reports') && <div id="dbc-part-reports" className="scroll-mt-24"><Reports project={project!} /></div>}
              </div>
            )
            : <Administration />}
        </Suspense>
      </ErrorBoundary>
    </div>
  )
}

