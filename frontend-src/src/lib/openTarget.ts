// Opens what a task's evidence or a discussion points at: a shared library asset downloads; a scenario or a run opens in the
// Scenarios workbench; a comparison run opens in Database Compare > Results. Works from any tab (AppShell switches tabs).
import { toast } from 'sonner'
import { apiDownload, apiFetch } from '@/lib/api'
import { useDbc } from '@/features/dbcompare/state'
import { useScenarioNav } from '@/features/scenarios/scenarioCtx'

export interface OpenTarget { type: string; ref: string | null | undefined; label?: string }
const go = (tab: string) => window.dispatchEvent(new CustomEvent('app:navigate', { detail: tab }))
// the Scenarios tab follows useScenarioNav (also when it mounts later), like the recorder's "open this run"
const openScenario = (sid: number, runId?: string) => { useScenarioNav.getState().open(sid, runId ?? null, 'replay'); go('scenarios') }

export const canOpen = (t: OpenTarget) => !!t.ref && ['asset', 'scenario', 'run', 'comparison'].includes(t.type)

export async function openTarget(t: OpenTarget): Promise<void> {
  if (!t.ref) return
  try {
    if (t.type === 'asset') {
      const id = toast.loading(`Downloading ${t.label || `item #${t.ref}`}…`)
      try { await apiDownload(`/api/workspace/items/${t.ref}/download`, t.label || `item-${t.ref}`); toast.success('Downloaded', { id }) } catch (e) { toast.error((e as Error).message, { id }) }
    } else if (t.type === 'scenario') {
      openScenario(Number(t.ref))
    } else if (t.type === 'run') {
      const r = await apiFetch<{ scenario_id: number }>(`/api/scenarios/runs/${encodeURIComponent(t.ref)}`)
      openScenario(r.scenario_id, t.ref)
    } else if (t.type === 'comparison') {
      const r = await apiFetch<{ project_id: number }>(`/api/dbcompare/runs/${encodeURIComponent(t.ref)}`)
      useDbc.getState().go('results', { projectId: r.project_id, runId: Number(t.ref) })
      go('dbcompare')
    }
  } catch (e) {
    toast.error(`Cannot open it: ${(e as Error).message}`)
  }
}
