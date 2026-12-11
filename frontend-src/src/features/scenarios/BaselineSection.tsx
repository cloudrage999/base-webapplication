import { fmtDateTime } from '@/lib/time'
import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { CalendarClock, GitCompare, Info, Layers, Radio, Server, Target, Users } from 'lucide-react'
import { apiFetch } from '@/lib/api'
import { useAuthStore } from '@/store/auth'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { NoTip as Tooltip } from '@/components/ui/tooltip'
import { API, Any, SELECT, runName } from './shared'

export const when = (v: unknown) => (v ? fmtDateTime(v) : '')

/** Pick the run for the right-hand side of a comparison: any finished run of any scenario with the same number of orders. */
export function BaselinePicker({ open, onClose, scenarios, current, title, onPick }: {
  open: boolean; onClose: () => void; scenarios: Any[]; current: Any; title: string; onPick: (runId: string, applyToExisting: boolean) => void; extra?: string
}) {
  const [sc, setSc] = useState<number | null>(null)
  const [runId, setRunId] = useState<string | null>(null)
  const target = sc ?? current?.id
  // its own cache key: the runs list of the page is cached in another shape under 'scn-runs'
  const runsQ = useQuery({ queryKey: ['scn-pick', target], enabled: open && target != null, staleTime: 0, refetchOnMount: 'always', queryFn: () => apiFetch<Any>(`${API}/${target}/runs`) })
  const picked = scenarios.find((s) => s.id === target)
  const sameSize = !picked || !current?.order_count || picked.order_count === current.order_count
  const done: Any[] = ((runsQ.data?.runs ?? runsQ.data ?? []) as Any[]).filter((r) => r.status === 'done')
  return (
    <Dialog open={open} onOpenChange={(o) => { if (!o) onClose() }}>
      <DialogContent className="max-w-md">
        <DialogHeader><DialogTitle className="flex items-center gap-2 text-base"><GitCompare className="h-5 w-5 text-primary" />{title}</DialogTitle></DialogHeader>
        <select className={`${SELECT} block w-full`} aria-label="Scenario" value={target ?? ''} onChange={(e) => { setSc(Number(e.target.value)); setRunId(null) }}>
          {scenarios.map((x) => <option key={x.id} value={x.id}>{x.name} · {Number(x.order_count ?? 0).toLocaleString()} orders · {x.runs ?? 0} runs</option>)}
        </select>
        {!sameSize && <p className="rounded-lg bg-amber-500/10 px-3 py-1.5 text-xs text-amber-700">Different number of orders: they cannot be compared order by order.</p>}
        <div className="max-h-56 space-y-1 overflow-auto">
          {done.map((r) => (
            <button key={r.id} type="button" disabled={!sameSize} onClick={() => setRunId(r.id)} onDoubleClick={() => { onPick(r.id, false); onClose(); setRunId(null) }}
              className={`flex w-full items-center gap-2 rounded-xl border-2 px-3 py-1.5 text-start text-xs transition-colors disabled:opacity-40 ${runId === r.id ? 'border-primary bg-primary/10' : 'border-transparent bg-muted/50 hover:bg-primary/5'}`}>
              <span className="min-w-0 truncate font-bold" data-no-i18n>{runName(r)}</span>
              <span className="ms-auto shrink-0 text-gray-500" data-no-i18n>{when(r.started_at ?? r.created_at)} · {r.hub_name || r.target}</span>
            </button>))}
        </div>
        <DialogFooter><Button variant="ghost" onClick={onClose}>Cancel</Button><Button disabled={!runId} onClick={() => { if (runId) { onPick(runId, false); onClose(); setRunId(null) } }}>Compare</Button></DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

const Fact = ({ icon: Icon, label, value, tip }: { icon: typeof Server; label: string; value: React.ReactNode; tip?: React.ReactNode }) => (
  <Tooltip content={tip ?? `${label}: ${typeof value === 'string' || typeof value === 'number' ? value : ''}`}>
    <div className="flex min-w-[6.5rem] flex-1 items-center justify-center gap-2 rounded-lg border border-border bg-muted/40 px-2 py-1 text-center">
      <span className="flex h-6 w-6 shrink-0 items-center justify-center rounded-md bg-primary/10 text-primary"><Icon className="h-3.5 w-3.5" aria-hidden /></span>
      <div className="min-w-0 text-center"><div className="text-[9px] font-bold uppercase leading-tight tracking-wide text-gray-500">{label}</div><div className="num truncate text-xs font-bold leading-tight" data-no-i18n>{value}</div></div>
    </div>
  </Tooltip>
)

/** What is in this scenario: every counter in ONE row (the burst names are in the tooltip of "Bursts"). */
export function ScenarioStrip({ sid, compact }: { sid: number | null; compact?: boolean }) {
  const d = useQuery({ queryKey: ['scn-details', sid], enabled: sid != null, queryFn: () => apiFetch<Any>(`${API}/${sid}/details`) })
  const me = useAuthStore((s) => s.username)
  const x = d.data
  const none = sid == null          // no scenario yet: the row shows what an empty library holds instead of dashes
  const bursts: Any[] = x?.cohorts ?? []
  return (
    <div className={compact ? 'grid min-w-0 flex-1 grid-cols-2 items-stretch gap-2 self-stretch md:grid-cols-4' : 'flex items-stretch gap-2 overflow-x-auto pb-0.5'} aria-label="What is in this scenario">
      <Fact icon={Layers} label="Orders" value={x?.orders != null ? Number(x.orders).toLocaleString() : none || x ? '0' : '…'} />
      <Fact icon={Radio} label="Bursts" value={bursts.length || (none || x ? '0' : '…')} />
      {!compact && <Fact icon={Server} label="Captured on hub" value={x?.captured_on || (none ? 'not yet' : '—')} />}
      <Fact icon={CalendarClock} label="Last run" value={x?.last_run_at ? when(x.last_run_at).slice(5) : 'never'} />
      <Fact icon={Target} label="Runs" value={x ? `${x.runs_done ?? 0}/${x.runs ?? 0}` : none ? '0/0' : '…'} />
      {!compact && <Fact icon={Users} label="Owner" value={x?.owner || me || '—'} />}
    </div>
  )
}
