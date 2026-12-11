import { useQuery } from '@tanstack/react-query'
import { apiFetch } from '@/lib/api'
import { Dialog, DialogContent, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Button } from '@/components/ui/button'
import { Clapperboard } from 'lucide-react'
import { API, Any } from './shared'
import { when } from './BaselineSection'

const Row = ({ k, v }: { k: string; v: React.ReactNode }) => <div className="flex justify-between gap-4 border-b border-border py-1.5 text-sm last:border-b-0"><span className="text-gray-500">{k}</span><span className="num text-end font-semibold" data-no-i18n>{v}</span></div>

/** Right-click → Details: the counts and where the scenario came from, at a glance. */
export function ScenarioDetails({ sid, onClose }: { sid: number | null; onClose: () => void }) {
  const q = useQuery({ queryKey: ['scn-details', sid], enabled: sid !== null, queryFn: () => apiFetch<Any>(`${API}/${sid}/details`) })
  const d = q.data
  return (
    <Dialog open={sid !== null} onOpenChange={(o) => { if (!o) onClose() }}>
      <DialogContent className="max-w-md">
        <DialogHeader><DialogTitle className="flex items-center gap-2"><Clapperboard className="h-5 w-5 text-primary" /> <span data-no-i18n>{d?.name ?? 'Scenario'}</span></DialogTitle></DialogHeader>
        {!d ? <p className="py-6 text-center text-sm text-gray-500">{q.isError ? (q.error as Error).message : 'Loading…'}</p> : (
          <div>
            {d.description && <p className="mb-2 text-sm text-gray-600">{d.description}</p>}
            <Row k="Orders" v={d.orders != null ? Number(d.orders).toLocaleString() : '—'} />
            <Row k="Bursts" v={d.cohorts.length ? d.cohorts.map((c: Any, i: number) => `${c.name || `burst ${i + 1}`} (${Number(c.count ?? 0).toLocaleString()})`).join(', ') : '—'} />
            <Row k="Version" v={d.version || '—'} />
            <Row k="Checks (rules)" v={d.rules} />
            <Row k="Expected results set" v={d.expected ? 'yes' : 'no'} />
            <Row k="Captured on hub" v={d.captured_on || '—'} />
            <Row k="Runs" v={`${d.runs_done} finished of ${d.runs}`} />
            <Row k="Last run" v={d.last_run_at ? when(d.last_run_at) : 'never'} />
            <Row k="Compared against" v={d.base ? `${d.base.scenario_name} › ${d.base.run_name || d.base.run_id.slice(0, 8)}` : 'nothing (own reference)'} />
            <Row k="Baseline for" v={d.baseline_for.length ? d.baseline_for.map((b: Any) => b.name).join(', ') : '—'} />
            <Row k="Owner" v={d.owner} />
            <Row k="Created" v={when(d.created_at)} />
            <Row k="Changed" v={when(d.updated_at)} />
          </div>
        )}
        <div className="mt-4 flex justify-end"><Button variant="outline" onClick={onClose}>Close</Button></div>
      </DialogContent>
    </Dialog>
  )
}
