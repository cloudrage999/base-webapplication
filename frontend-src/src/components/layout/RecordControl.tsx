import { useEffect, useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import { Circle, Square } from 'lucide-react'
import { apiFetch } from '@/lib/api'
import { useSessionStore } from '@/store/session'
import { setRecordingActive } from '@/lib/recordMarker'
import { useRecordUi, useScenarioNav } from '@/features/scenarios/scenarioCtx'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Hint } from '@/components/ui/hint'
import { Tooltip } from '@/components/ui/tooltip'
import { Dialog, DialogContent, DialogFooter, DialogHeader } from '@/components/ui/dialog'
import type { TabId } from '@/store/tabs'

// eslint-disable-next-line @typescript-eslint/no-explicit-any
type Any = any
const API = '/api/scenarios/capture'
const stamp = () => new Date().toLocaleString('sv').slice(0, 16)

/** Record / Stop for Design Scenarios. While a hub is connected: Record starts capturing everything done in the
 *  Orders tab (orders sent, every response, per-second delay/throughput, server load); Stop saves it as a scenario
 *  with a replayable run. Losing the hub connection ends the capture and saves what was recorded. */
export function RecordControl({ onNavigate }: { onNavigate: (t: TabId) => void }) {
  const qc = useQueryClient()
  const hubConnected = useSessionStore((s) => s.hubConnected)
  const hubName = useSessionStore((s) => s.currentHubName)
  const [open, setOpen] = useState(false)
  const [name, setName] = useState('')
  const [desc, setDesc] = useState('')
  const [mins, setMins] = useState('')
  const st = useQuery({ queryKey: ['scn-capture'], queryFn: () => apiFetch<Any>(`${API}/status`), refetchInterval: 2000 })
  const s = st.data
  const active = !!s?.active
  const wasActive = useRef(false)
  useEffect(() => { setRecordingActive(!!s?.active); return () => setRecordingActive(false) }, [s?.active])
  const recSeq = useRecordUi((x) => x.seq)
  const firstSeq = useRef(recSeq)
  useEffect(() => {                         // the Scenarios tab asked to start a recording
    if (recSeq === firstSeq.current) return
    firstSeq.current = recSeq
    if (!hubConnected) { toast.info('Connect to a hub first (Configuration tab), then press Record again.'); return }
    if (active) { toast.info('A recording is already running — press Stop & save in the status bar.'); return }
    setName(`Capture ${stamp()}`); setDesc(''); setMins(''); setOpen(true)
  }, [recSeq]) // eslint-disable-line react-hooks/exhaustive-deps
  const [tick, setTick] = useState(0)
  useEffect(() => { if (!active) return; const id = setInterval(() => setTick((x) => x + 1), 1000); return () => clearInterval(id) }, [active])

  // Each capture result is announced exactly once (demand 5): by the Stop button's reply, or by the status poll when the capture ended on
  // its own. The id is the capture's start time, so a stale result from an earlier capture can never be shown again.
  const announced = useRef<string | null>(null)
  const saved = (r: Any) => {
    const id = r?.capture_id ? String(r.capture_id) : null
    if (id && announced.current === id) return
    if (id) announced.current = id
    void qc.invalidateQueries({ queryKey: ['scn-list'], refetchType: 'all' })
    if (r?.saved) {
      toast.success('Scenario saved', {
        description: `“${r.scenario_name}” · ${r.orders.toLocaleString()} orders, ${r.responses.toLocaleString()} responses${r.ended_because && r.ended_because !== 'stopped by user' ? ` (capture ended: ${r.ended_because})` : ''}`,
        duration: 15000, action: { label: 'Open replay', onClick: () => { useScenarioNav.getState().open(r.scenario_id, r.run_id, 'replay'); onNavigate('scenarios') } },
      })
    } else toast.warning(r?.reason ?? 'Nothing was saved')
  }

  const start = useMutation({
    mutationFn: () => apiFetch<Any>(`${API}/start`, { method: 'POST', body: { hub_name: hubName, name: name.trim(), description: desc.trim(), max_minutes: mins.trim() ? Math.max(1, Math.round(Number(mins))) : undefined, tz_offset_min: -new Date().getTimezoneOffset() } }),
    onSuccess: () => { setOpen(false); toast.info('Recording started', { description: 'Work in the Orders tab, then press Stop & save in the top bar.', duration: 6000 }); void qc.invalidateQueries({ queryKey: ['scn-capture'] }) },
    onError: (e) => toast.error((e as Error).message),
  })
  const stop = useMutation({
    mutationFn: () => apiFetch<Any>(`${API}/stop`, { method: 'POST' }),
    onSuccess: (r) => { wasActive.current = false; saved(r); void qc.invalidateQueries({ queryKey: ['scn-capture'] }) },
    onError: (e) => toast.error((e as Error).message),
  })
  useEffect(() => {          // capture ended on its own (hub disconnected / time limit): announce the saved result once
    if (s?.saving || stop.isPending) return                     // Stop is still writing it: its own reply announces the result
    if (wasActive.current && s && !s.active && s.last) saved(s.last)
    wasActive.current = active
  }, [active, s?.saving, s?.last?.capture_id]) // eslint-disable-line react-hooks/exhaustive-deps
  void tick
  if (active) {
    const el = Math.max(0, Math.round(s.elapsed_s + (Date.now() - st.dataUpdatedAt) / 1000))
    const left = Math.max(0, Math.round(s.remaining_s - (Date.now() - st.dataUpdatedAt) / 1000))
    return (
      <div className="flex shrink-0 items-center gap-2 whitespace-nowrap rounded-lg bg-red-50 px-2 py-1 text-xs font-semibold text-red-700" title={`Recording “${s.name}” on ${s.hub}. Auto-stop in ${Math.floor(left / 60)}:${String(left % 60).padStart(2, '0')} (System Configuration: SCN_CAPTURE_MAX_MINUTES).`}>
        <span className="relative flex h-2.5 w-2.5"><span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-red-500 opacity-60" /><span className="relative inline-flex h-2.5 w-2.5 rounded-full bg-red-600" /></span>
        REC <span className="num inline-block min-w-[3.2ch] text-end">{Math.floor(el / 60)}:{String(el % 60).padStart(2, '0')}</span>
        {/* fixed-width counters: a growing number must never push the bar into a second line */}
        <span className="num hidden font-normal text-red-900/80 min-[1700px]:inline"><span className="inline-block min-w-[8ch] text-end">{s.sent.toLocaleString()}</span> sent · <span className="inline-block min-w-[8ch] text-end">{s.received.toLocaleString()}</span> resp</span>
        <span className={`num hidden font-normal min-[1900px]:inline ${left < 120 ? 'font-bold text-red-700' : 'text-red-900/70'}`}>stops in <span className="inline-block min-w-[3.2ch] text-end">{Math.floor(left / 60)}:{String(left % 60).padStart(2, '0')}</span></span>
        <button type="button" disabled={stop.isPending} onClick={() => stop.mutate()} className="flex items-center gap-1 rounded bg-red-600 px-2 py-0.5 text-white hover:bg-red-700 disabled:opacity-60"><Square className="h-3 w-3 fill-current" /> Stop &amp; save</button>
      </div>
    )
  }
  return (
    <>
      <button type="button" disabled={!hubConnected} onClick={() => { setName(`Capture ${stamp()}`); setDesc(''); setMins(''); setOpen(true) }}
        className="flex items-center gap-1.5 rounded-lg px-2 py-1 text-xs font-semibold text-red-700 hover:bg-red-50 disabled:cursor-not-allowed disabled:text-gray-400 disabled:hover:bg-transparent"
        title={hubConnected ? 'Record what you do in the Orders tab as a scenario (stop to save)' : 'Connect to a hub to record a scenario'}>
        <Circle className="h-3.5 w-3.5 fill-current" aria-hidden /> Record scenario
      </button>
      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent className="max-w-md">
          <DialogHeader><span className="flex items-center gap-2">Start recording a scenario
            <Hint>From now until you press Stop, every order you send from the Orders tab on {hubName} and every response is recorded, together with delay, throughput and server metrics. If the hub disconnects, recording ends and what was captured is saved.</Hint></span></DialogHeader>
          <div className="space-y-2 text-sm">
            <Input autoFocus placeholder="Scenario name" value={name} onChange={(e) => setName(e.target.value)} />
            <Input placeholder="Description" value={desc} onChange={(e) => setDesc(e.target.value)} />
            <Input type="number" min={1} placeholder="Auto-stop after (minutes)" value={mins} onChange={(e) => setMins(e.target.value)} />
          </div>
          <DialogFooter><Button variant="outline" onClick={() => setOpen(false)}>Cancel</Button><Button disabled={!name.trim() || start.isPending} onClick={() => start.mutate()}><Circle className="h-3.5 w-3.5 fill-red-500 text-red-500" /> Start recording</Button></DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  )
}
