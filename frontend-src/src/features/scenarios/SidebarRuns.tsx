import { useQuery, useQueryClient } from '@tanstack/react-query'
import { GripVertical, PencilLine } from 'lucide-react'
import { toast } from 'sonner'
import { apiFetch } from '@/lib/api'
import { promptDialog } from '@/store/confirm'
import { API, Any, runName } from './shared'
import { when } from './BaselineSection'

/** What is carried when a run is dragged out of the scenario list: into the compare slots or into a run group. */
export const RUN_MIME = 'application/x-scn-run'
export interface DragRun { sid: number; id: string; name: string; scenario: string }
export const startRunDrag = (e: React.DragEvent, r: DragRun) => { e.dataTransfer.setData(RUN_MIME, JSON.stringify(r)); e.dataTransfer.setData('text/plain', `${r.scenario} › ${r.name}`); e.dataTransfer.effectAllowed = 'copyMove' }
export const readRunDrag = (e: React.DragEvent): DragRun | null => { try { const v = e.dataTransfer.getData(RUN_MIME); return v ? JSON.parse(v) : null } catch { return null } }
export const hasRunDrag = (e: React.DragEvent) => Array.from(e.dataTransfer.types).includes(RUN_MIME)

/** The finished runs of one scenario, shown under it in the scenario list; each can be dragged. */
export function SidebarRuns({ sid, scenario, onOpen }: { sid: number; scenario: string; onOpen: (runId: string) => void }) {
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['scn-pick', sid], queryFn: () => apiFetch<Any>(`${API}/${sid}/runs`), staleTime: 5000 })
  // renaming changes only the label: the run keeps its id, so its base links, run groups and history stay as they were
  const rename = async (r: Any) => {
    const v = await promptDialog({ title: 'Rename run', message: '', defaultValue: r.name || runName(r) })
    if (v === null || !v.trim() || v.trim() === r.name) return
    try {
      await apiFetch(`${API}/runs/${r.id}`, { method: 'PATCH', body: { name: v.trim() } })
      for (const k of [['scn-pick', sid], ['scn-runs', sid], ['scn-details', sid], ['scn', sid], ['scn-list']]) void qc.invalidateQueries({ queryKey: k })
    } catch (e) { toast.error((e as Error).message) }
  }
  const runs: Any[] = (q.data?.runs ?? []).filter((r: Any) => r.status === 'done')
  if (q.isLoading) return <p className="px-3 py-1 text-[11px] text-gray-500">Loading…</p>
  if (!runs.length) return <p className="px-3 py-1 text-[11px] text-gray-500">No finished runs yet.</p>
  return (
    <div className="max-h-48 space-y-0.5 overflow-auto rounded-b-xl border border-t-0 border-border bg-muted/30 p-1">
      {runs.map((r) => (
        <div key={r.id} draggable onDragStart={(e) => startRunDrag(e, { sid, id: r.id, name: runName(r), scenario })} onClick={() => onOpen(r.id)}
          title="Click to show on the left of the compare view. Drag into the compare slots or into a run group." className="flex cursor-grab items-center gap-1.5 rounded-lg bg-surface px-1.5 py-1 text-[11px] shadow-sm hover:bg-primary/10 active:cursor-grabbing">
          <GripVertical className="h-3 w-3 shrink-0 text-gray-400" aria-hidden />
          <span data-no-i18n className="min-w-0 flex-1 truncate font-semibold">{runName(r)}</span>
          <span className="shrink-0 text-gray-500">{when(r.started_at ?? r.created_at)}</span>
          <button type="button" aria-label={`Rename ${runName(r)}`} onClick={(e) => { e.stopPropagation(); void rename(r) }} className="shrink-0 rounded p-0.5 text-gray-400 hover:bg-muted hover:text-primary"><PencilLine className="h-3 w-3" /></button>
        </div>))}
    </div>
  )
}
