import { useEffect, useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTabPollFn } from '@/lib/tabActive'
import { toast } from 'sonner'
import { ArrowRight, BarChart3, Info, Link2, Pause, Play, Radio, RotateCcw, SkipBack, SkipForward, X, Zap } from 'lucide-react'
import { apiFetch } from '@/lib/api'
import { useSessionStore } from '@/store/session'
import { cn } from '@/lib/utils'
import { Card, CardContent } from '@/components/ui/card'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { NoTip as Tooltip } from '@/components/ui/tooltip'
import { API, Any, Empty, SELECT, runName } from './shared'
import { COL_A, COL_B, CompareTable, EventStrip, LIVE, OverlayView, Side, fmtT, useTimeline, usePlayer, type View } from './ReplayPane'
import { BaselinePicker, ScenarioStrip, when } from './BaselineSection'
import { RunHistory } from './RunHistory'
import { CompareReport } from './CompareReport'
import { hasRunDrag, readRunDrag } from './SidebarRuns'
import { ExpectedPane } from './ExpectedPane'
import { DesignPane } from './DesignPane'
import { RepeatSummary } from './RunPane'

export type Part = 'replay' | 'runs' | 'expect' | 'db' | 'rules'
const lsGet = (k: string) => { try { return localStorage.getItem(k) } catch { return null } }
const lsSet = (k: string, v: string | null) => { try { if (v === null) localStorage.removeItem(k); else localStorage.setItem(k, v) } catch { /* private window */ } }
const MODES: [string, string][] = [['run', 'This run only'], ['overlay', 'Overlay']]

/** The Replay and Runs tabs of a scenario. One component serves both, so the chosen run and the one it is compared with stay the same when the person switches between them. */
export function Workbench({ sid, cur, scenarios, canEdit, nav, part, onPart, onLeft, onRuns }: { onRuns?: (r: { left: Any | null; right: Any | null }) => void; onLeft?: (sid: number, runId: string) => void; sid: number; cur: Any; scenarios: Any[]; canEdit: boolean; nav: { runId: string | null; sub: string | null; seq: number }; part: Part; onPart: (p: Part) => void }) {
  const qc = useQueryClient()
  const tabPoll = useTabPollFn()
  const hubName = useSessionStore((s) => s.currentHubName)
  const hubConnected = useSessionStore((s) => s.hubConnected)
  const runsQ = useQuery({ queryKey: ['scn-runs', sid], queryFn: () => apiFetch<Any>(`${API}/${sid}/runs`), refetchInterval: tabPoll(2000) })
  const runs: Any[] = runsQ.data?.runs ?? []
  const newest = (xs: Any[]) => xs.slice().sort((a, b) => String(b.started_at ?? b.created_at).localeCompare(String(a.started_at ?? a.created_at)))[0]
  const [runId, setRunIdState] = useState<string | null>(() => lsGet(`scnRun:${sid}`))
  const setRunId = (id: string | null) => { setRunIdState(id); lsSet(`scnRun:${sid}`, id) }
  const [baseOverride, setBaseOverride] = useState<string | null>(null)
  const [hot, setHot] = useState<'l' | 'r' | null>(null)
  const [mode, setMode] = useState('overlay')
  const [pickBase, setPickBase] = useState(false)
  const awaiting = useRef<number | null>(null)

  // the run (and so its baseline) the person was looking at survives a page refresh; a run that no longer exists falls back to the newest
  useEffect(() => { setBaseOverride(null) }, [sid])
  useEffect(() => { if (runs.length && (!runId || !runs.some((r) => r.id === runId))) setRunId(newest(runs).id) }, [runs.length, sid]) // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { if (awaiting.current !== null && runs.length > awaiting.current) { awaiting.current = null; setRunId(newest(runs).id); onPart('replay') } }, [runs.length]) // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { // other parts of the app ("open replay", a shared run) ask for a run
    if (!nav.seq) return
    if (nav.runId) { setRunId(nav.runId); setBaseOverride(null) }
    if (nav.sub === 'design') { onPart('rules'); return }
    if (nav.sub === 'runs' || nav.sub === 'trend' || nav.sub === 'baseline') onPart('runs'); else { onPart('replay') }
  }, [nav.seq]) // eslint-disable-line react-hooks/exhaustive-deps

  const run = runs.find((r) => r.id === runId)
  const baseId: string | null = baseOverride ?? run?.base_run_id ?? null
  const baseQ = useQuery({ queryKey: ['scn-run', baseId], enabled: !!baseId, queryFn: () => apiFetch<Any>(`${API}/runs/${baseId}`) })
  const live = !!run && LIVE.includes(run.status)
  // when a run finishes, read its final numbers once more: the last live poll was taken before the run was complete
  const wasLive = useRef(false)
  useEffect(() => {
    if (wasLive.current && !live) { void qc.invalidateQueries({ queryKey: ['scn-tl'] }); void qc.invalidateQueries({ queryKey: ['scn-run'] }); void qc.invalidateQueries({ queryKey: ['scn-runs', sid] }); void qc.invalidateQueries({ queryKey: ['scn-list'] }) }
    wasLive.current = live
  }, [live]) // eslint-disable-line react-hooks/exhaustive-deps
  const tlB = useTimeline(runId, live)
  const tlA = useTimeline(baseId, false)
  const tB = tlB.data?.timeline, tA = tlA.data?.timeline
  const maxT = Math.max(2, tB?.seconds ?? 0, baseId ? tA?.seconds ?? 0 : 0)
  const markers: Any[] = tB?.markers ?? []
  const P = usePlayer(maxT, live, `${runId}|${baseId}`, markers)

  // ---- starting runs: always on the current hub; "N times every T seconds" repeats it
  const [many, setMany] = useState(false)
  const [n, setN] = useState('3')
  const [t, setT] = useState('0')
  const [group, setGroup] = useState<string | null>(null)
  const target = hubConnected ? 'hub' : 'sim-clean'
  // a scenario made from a message file carries the orders' own times: it can be replayed live, at its own pace or faster / slower
  const detQ = useQuery({ queryKey: ['scn-details', sid], queryFn: () => apiFetch<Any>(`${API}/${sid}/details`), staleTime: 30_000 })
  const liveSec: number | null = hubConnected && typeof detQ.data?.live_seconds === 'number' && detQ.data.live_seconds > 0.5 ? detQ.data.live_seconds : null
  const [speed, setSpeed2] = useState<string>(() => lsGet(`scnSpeed:${sid}`) ?? '1')
  const setSpeed = (v: string) => { setSpeed2(v); lsSet(`scnSpeed:${sid}`, v) }
  const body = { target, hub_name: hubConnected ? hubName : undefined, purpose: 'regression', ...(liveSec ? { options: speed === 'max' ? { live: false } : { live: true, time_scale: Number(speed) || 1 } } : {}) }
  const liveEta = liveSec && speed !== 'max' ? liveSec / (Number(speed) || 1) : null
  const afterStart = () => { awaiting.current = runs.length; void qc.invalidateQueries({ queryKey: ['scn-runs', sid] }); void qc.invalidateQueries({ queryKey: ['scn-list'] }); P.setFollow(true) }
  const start = useMutation({
    mutationFn: () => many ? apiFetch<Any>(`${API}/${sid}/repeat`, { method: 'POST', body: { ...body, count: Math.max(2, Math.min(20, Number(n) || 2)), pause_s: Math.max(0, Number(t) || 0) } }) : apiFetch<Any>(`${API}/${sid}/runs`, { method: 'POST', body }),
    onSuccess: (r) => { toast.success(many ? `Running ${r.count} times` : 'Run started'); if (many) setGroup(r.group); afterStart() },
    onError: (e) => toast.error((e as Error).message),
  })
  const hubText = hubConnected ? `hub “${hubName}”` : 'the built-in simulator (no hub is connected)'
  const startTip = `This run will be made on ${hubText}. Make sure the hub is clean and ready before you start.`

  // ---- the live "note" that used to be a yellow bar under the player
  const dur = (x: Any) => (x ? Math.round(x.seconds ?? 0) : null)
  const note = !run ? 'Choose or start a run.' : live ? 'The run is in progress: the charts follow it live.' : tB && tB.seconds < 6
    ? `This run finished in about ${dur(tB)} s${baseId && tA ? ` and the other run in about ${dur(tA)} s` : ''}: the charts are short because the recorded traffic is. Press play or drag the bar to see it second by second.`
    : `This run lasted about ${dur(tB)} s${baseId && tA ? `, the other run ${dur(tA)} s` : ''}. Space plays or pauses, ← → move by 5 s (Shift: 30 s).`

  const sc = scenarios.find((s) => s.id === baseQ.data?.scenario_id)
  const view: View | null = part === 'replay' ? 'both' : null
  const effMode = baseId ? mode : 'run'
  useEffect(() => { onRuns?.({ left: run ?? null, right: baseQ.data ?? null }) }, [run, baseQ.data]) // eslint-disable-line react-hooks/exhaustive-deps
  const runLabel = run ? runName(run) : '—'
  const baseLabel = baseQ.data ? (baseQ.data.name || baseId?.slice(0, 8)) : '…'
  // comparing is remembered on the run, so its report (and a later visit) knows what it was compared with
  const openCompare = (ids: string[], base: string | null) => {
    if (ids[0]) setRunId(ids[0]); setBaseOverride(base ?? ''); onPart('replay'); document.getElementById('main-panel')?.scrollTo({ top: 0, behavior: 'smooth' })
    if (ids[0] && base && canEdit) void apiFetch(`${API}/runs/${ids[0]}`, { method: 'PATCH', body: { base_run_id: base } }).then(() => qc.invalidateQueries({ queryKey: ['scn-runs', sid] })).catch(() => { /* the comparison on screen still works */ })
  }
  const baseFor = (id: string): string | null => (id === runId ? baseId : runs.find((x) => x.id === id)?.base_run_id ?? null)

  const setBase = (id: string | null) => {   // for the shown run, and as the scenario's default when it has none yet (so a new run starts with it too)
    setBaseOverride(id ?? '')
    const jobs: Promise<unknown>[] = []
    if (runId) jobs.push(apiFetch(`${API}/runs/${runId}`, { method: 'PATCH', body: { base_run_id: id ?? '' } }))
    if (id === null || !cur?.base_run_id) jobs.push(apiFetch(`${API}/${sid}`, { method: 'PATCH', body: { base_run_id: id ?? '' } }))
    void Promise.all(jobs).then(() => { void qc.invalidateQueries({ queryKey: ['scn-runs', sid] }); void qc.invalidateQueries({ queryKey: ['scn-list'] }); void qc.invalidateQueries({ queryKey: ['scn', sid] }); void qc.invalidateQueries({ queryKey: ['scn-details', sid] }) }).catch((e: Error) => toast.error(e.message))
  }
  const baseFull = baseId ? `${sc?.name ?? baseQ.data?.scenario_name ?? ''} › ${baseLabel}` : ''
  const runFull = `${cur?.name} › ${run ? `${runLabel} · ${when(run.started_at ?? run.created_at)}` : 'no runs yet'}`

  return (
    <div className="space-y-3">
      {part === 'replay' && (
        <Card><CardContent className="space-y-2.5 !p-3">
          {/* row 1: run + baseline on the left (they shrink, the full names are in the tooltips), "run N times every T s" and Start run stay on the right */}
          <div className="flex flex-wrap items-center gap-x-3 gap-y-2 lg:flex-nowrap">
            <div className="flex min-w-0 flex-1 items-center gap-2 text-sm">
              <span title={runFull} onDragOver={(e) => { if (hasRunDrag(e)) { e.preventDefault(); setHot('l') } }} onDragLeave={() => setHot(null)} onDrop={(e) => { const d = readRunDrag(e); setHot(null); if (!d) return; e.preventDefault(); if (d.sid === sid) { setRunId(d.id); setBaseOverride(null) } else onLeft?.(d.sid, d.id) }}
                className={cn('flex min-w-0 flex-1 items-center gap-1.5 rounded-xl border-2 px-2 py-1', hot === 'l' && 'bg-primary/10 ring-2 ring-primary')} style={{ borderColor: COL_B }}>
                <Radio className="h-4 w-4 shrink-0" style={{ color: COL_B }} aria-hidden /><span className="min-w-0 max-w-[45%] shrink truncate font-extrabold" data-no-i18n>{cur?.name}</span>
                <select title={runFull} className={cn(SELECT, 'h-7 min-w-0 flex-1 truncate text-xs')} aria-label="Run to show" value={runId ?? ''} onChange={(e) => { setRunId(e.target.value); setBaseOverride(null) }}>
                  {runs.length === 0 && <option value="">no runs yet</option>}{runs.map((r) => <option key={r.id} value={r.id}>{runName(r)} · {when(r.started_at ?? r.created_at)}</option>)}</select>
              </span>
              <ArrowRight className="h-4 w-4 shrink-0 text-gray-400 rtl:rotate-180" aria-hidden />
              <span title={baseFull || 'Compare with another run'} onDragOver={(e) => { if (hasRunDrag(e)) { e.preventDefault(); setHot('r') } }} onDragLeave={() => setHot(null)} onDrop={(e) => { const d = readRunDrag(e); setHot(null); if (!d) return; e.preventDefault(); setBase(d.id) }}
                className={cn('flex min-w-0 flex-1 items-center gap-1.5 rounded-xl border-2 px-2 py-1', hot === 'r' && 'bg-primary/10 ring-2 ring-primary')} style={{ borderColor: baseId ? COL_A : 'var(--border)' }}>
                <Link2 className="h-4 w-4 shrink-0" style={{ color: COL_A }} aria-hidden />
                {baseId ? <span data-no-i18n className="min-w-0 flex-1 truncate"><span className="font-extrabold">{sc?.name ?? baseQ.data?.scenario_name ?? '…'}</span> <span className="text-xs text-gray-600">› {baseLabel}</span></span> : <span className="min-w-0 flex-1 truncate text-xs text-gray-500">compare with another run</span>}
                {canEdit && run && <button type="button" className="shrink-0 rounded-md px-1.5 text-[11px] font-bold text-primary hover:bg-primary/10" onClick={() => setPickBase(true)}>{baseId ? 'change' : 'choose a run'}</button>}
                {canEdit && baseId && <button type="button" aria-label="Stop comparing" title="Stop comparing" className="shrink-0 rounded-md p-0.5 text-gray-400 hover:bg-muted hover:text-red-600" onClick={() => setBase(null)}><X className="h-3.5 w-3.5" /></button>}
              </span>
            </div>
            <div className="flex shrink-0 flex-nowrap items-center gap-2 whitespace-nowrap">
              <label className="flex items-center gap-1.5 text-xs font-semibold"><input type="checkbox" checked={many} onChange={(e) => setMany(e.target.checked)} /> Run
                <Input type="number" min={2} max={20} disabled={!many} aria-label="Number of runs" className="h-8 w-14" value={n} onChange={(e) => setN(e.target.value)} /> times, every
                <Input type="number" min={0} disabled={!many} aria-label="Seconds between runs" className="h-8 w-14" value={t} onChange={(e) => setT(e.target.value)} /> s</label>
              {liveSec && (
                <Tooltip content={`Live market replay: the first order goes out now and every other order follows at the time difference it has in the file${liveEta ? ` (about ${fmtT(liveEta)} at this speed)` : ''}. Pauses longer than a minute are shortened. When the last order is out the run waits a few seconds for late answers, then ends.`} side="bottom">
                  <label className="flex items-center gap-1.5 text-xs font-semibold"><Zap className="h-3.5 w-3.5 text-amber-500" aria-hidden /> Speed
                    <select className={cn(SELECT, 'h-8 text-xs')} aria-label="Live replay speed" value={speed} onChange={(e) => setSpeed(e.target.value)}>
                      {[['0.25', '0.25×'], ['0.5', '0.5×'], ['1', '1× (as filed)'], ['2', '2×'], ['5', '5×'], ['10', '10×'], ['50', '50×'], ['max', 'as fast as possible']].map(([v, l]) => <option key={v} value={v}>{l}</option>)}
                    </select>
                  </label>
                </Tooltip>
              )}
              <Tooltip content={startTip} side="bottom"><span><Button disabled={start.isPending || !canEdit} onClick={() => start.mutate()}><Play className="h-4 w-4" /> {many ? `Start ${Number(n) || 2} runs` : 'Start run'}</Button></span></Tooltip>
            </div>
          </div>
          {group && <RepeatSummary sid={sid} group={group} onCompare={(ids) => openCompare(ids, baseId)} />}

          {/* row 2: the video bar */}
          <div className="flex flex-wrap items-center gap-2 rounded-xl bg-muted/50 px-3 py-1.5">
            <Button size="icon" variant="ghost" aria-label="Previous event" onClick={() => P.jump(-1)}><SkipBack className="h-4 w-4" /></Button>
            <Button size="icon" aria-label={P.playing ? 'Pause' : 'Play'} onClick={() => { P.setFollow(false); if (!P.playing && P.t.current >= maxT - 0.1) P.seek(0); P.setPlaying(!P.playing) }}>{P.playing ? <Pause className="h-4 w-4" /> : <Play className="h-4 w-4" />}</Button>
            <Button size="icon" variant="ghost" aria-label="Next event" onClick={() => P.jump(1)}><SkipForward className="h-4 w-4" /></Button>
            <Button size="icon" variant="ghost" aria-label="Back to the start" onClick={() => { P.seek(0); P.setPlaying(false) }}><RotateCcw className="h-4 w-4" /></Button>
            <span className="num min-w-[5.5rem] text-sm font-extrabold">{fmtT(P.pos)} / {fmtT(maxT)}</span>
            {live && <span className="text-[10px] font-extrabold uppercase tracking-wide text-sky-600">live</span>}
            <input type="range" aria-label="Playhead" className="min-w-[8rem] flex-1" min={0} max={maxT} step={0.05} value={P.pos} onChange={(e) => { P.setFollow(false); P.seek(Number(e.target.value)) }} />
            <select className={cn(SELECT, 'h-8 text-xs')} aria-label="Speed" value={P.speed} onChange={(e) => P.setSpeed(Number(e.target.value))}>{[0.5, 1, 2, 5, 10].map((x) => <option key={x} value={x}>{x}×</option>)}</select>
            <label className="flex items-center gap-1 text-xs"><input type="checkbox" checked={P.loop} onChange={(e) => P.setLoop(e.target.checked)} /> loop</label>
            {live && <label className="flex items-center gap-1 text-xs"><input type="checkbox" checked={P.follow} onChange={(e) => P.setFollow(e.target.checked)} /> follow live</label>}
          </div>
          {markers.length > 0 && <EventStrip markers={markers} maxT={maxT} pos={P.pos} onSeek={(x) => { P.setFollow(false); P.seek(x) }} />}
        </CardContent></Card>
      )}

      <div className="min-w-0 space-y-3">
        {part === 'replay' && view && (
          !run ? <Card><CardContent><Empty big>No runs yet. Press <b>Start run</b> to send this scenario to the hub and watch the answers arrive.</Empty></CardContent></Card> : (
            <>
              <div className="flex flex-wrap items-center gap-2">
                <div className="inline-flex rounded-xl border border-border bg-muted/50 p-0.5" role="group" aria-label="How to draw the runs">
                  {MODES.map(([k, l]) => <button key={k} type="button" disabled={!baseId && k !== 'run'} onClick={() => setMode(k)} aria-pressed={effMode === k} className={cn('rounded-lg px-3 py-1 text-xs font-bold disabled:opacity-40', effMode === k ? 'bg-surface text-primary shadow' : 'text-gray-600 hover:text-gray-900')}>{l}</button>)}
                </div>
                <span className="ms-auto flex items-center gap-3 text-xs"><span className="flex items-center gap-1"><i className="h-2.5 w-2.5 rounded-sm" style={{ background: COL_B }} />{runLabel}</span>{baseId && <span className="flex items-center gap-1"><i className="h-2.5 w-2.5 rounded-sm" style={{ background: COL_A }} />base: {baseLabel}</span>}</span>
              </div>
              {effMode === 'overlay' ? <OverlayView view={view} pos={P.pos} items={[...(baseId ? [{ label: baseLabel, color: COL_A, tl: tlA.data }] : []), { label: runLabel, color: COL_B, tl: tlB.data }]} />
                : <Side title="This run" color={COL_B} run={run} tl={tlB.data} pos={P.pos} />}
              {baseQ.data && run && effMode !== 'run' && <CompareTable a={baseQ.data} b={run} sa={tA?.stats} sb={tB?.stats} la={baseLabel} lb={runLabel} />}
            </>))}
        {(part === 'runs' || part === 'replay') && <>
          <RunHistory sid={sid} cur={cur} runs={runs} baseFor={baseFor} compareBox={baseQ.data && run ? <CompareReport a={baseQ.data} b={run} name={sc?.name ?? cur?.name ?? ''} /> : null} scenarios={scenarios} selected={runId} canEdit={canEdit} onSelect={(id) => { setRunId(id); setBaseOverride(null) }} onWatch={(id) => { setRunId(id); setBaseOverride(null); onPart('replay') }} onCompare={openCompare} />
        </>}
        {(part === 'expect' || part === 'db' || part === 'rules') && <>
          <ExpectedPane sid={sid} runs={runs} canEdit={canEdit} selectedRun={runId} />
          {!cur.current_version && <DesignPane key={`${sid}-0`} sid={sid} onRunsTab={() => onPart('replay')} />}
        </>}
      </div>
      <BaselinePicker open={pickBase} onClose={() => setPickBase(false)} scenarios={scenarios} current={cur} title="Compare with…" extra="The run you are looking at is compared against it from now on, and new runs of this scenario start with it."
        onPick={(id) => setBase(id)} />
    </div>
  )
}
