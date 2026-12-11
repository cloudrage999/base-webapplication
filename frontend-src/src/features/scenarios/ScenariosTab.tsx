import { ctxMenu } from '@/components/ui/context-menu'
import { useEffect, useMemo, useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import { ChevronDown, Clapperboard, FileDown, ClipboardCheck, Copy as CopyIcon, Database, FileUp, GitCompare, History, Info, ListOrdered, Package, PencilLine, Play, Plus, Search, Share2, ShieldCheck, SlidersHorizontal, Trash2 } from 'lucide-react'
import { shareToTeam, authedBlob } from '@/lib/teamShare'
import { useTabPollFn } from '@/lib/tabActive'
import { apiFetch } from '@/lib/api'
import { confirmDialog, promptDialog } from '@/store/confirm'
import { Card, CardContent } from '@/components/ui/card'
import { cn } from '@/lib/utils'
import { NoTip as Tooltip } from '@/components/ui/tooltip'
import { VerticalTabs, type VGroup } from '@/components/ui/VerticalTabs'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Frame, FlowArrow, StudioBar, posterHue } from './studio'
import { IconAction, IconRow, ScenarioInfoBar } from './IconBar'
import { API, Any, Empty, VerdictBadge, downloadAuthed } from './shared'
import { DesignPane } from './DesignPane'
import { OrderPane } from './OrderPane'
import { SidebarRuns } from './SidebarRuns'
import { Workbench, type Part } from './Workbench'
import { ScenarioDetails } from './ScenarioDetails'
import { ViewdataDialog } from './ViewdataDialog'
import { useScenarioNav } from './scenarioCtx'
import { startScenarioDrag } from './scenarioDrag'
import { copyWithToast } from '@/lib/clipboard'

type Sub = 'replay' | 'runs' | 'expect' | 'db' | 'order' | 'rules'
// The two ways of working, as the person described them: look at how a recorded session behaves (watch / compare),
// or say what each order must get back (expected results, database values) and see it pass or fail.
const rail = (): VGroup<Sub>[] => [
  { tabs: [
    { id: 'replay', label: 'Runs & compare', icon: Clapperboard, tone: 'from-violet-500 to-fuchsia-500', tip: 'Run the scenario again with its recorded timing, watch the charts against a baseline and read, download or share the report of any run.' },
    { id: 'expect', label: 'Expected results', icon: ClipboardCheck, tone: 'from-emerald-500 to-teal-400', tip: 'Orders, what each must get back (accepted or rejected, response fields), database values, pass / fail rules and the fields compared.' },
    { id: 'order', label: 'Run in order', icon: ListOrdered, tone: 'from-indigo-500 to-blue-400', tip: 'Build a list of scenarios, send it to the hub, read its history.' }] },
]

export function ScenariosTab({ active }: { active: boolean }) {
  const qc = useQueryClient()
  const [sid, setSid] = useState<number | null>(null)
  const [sub, setSub] = useState<Sub>('replay')
  const [find, setFind] = useState('')
  const [newName, setNewName] = useState('')
  const [adding, setAdding] = useState(false)
  const [openRuns, setOpenRuns] = useState<number | null>(null)
  const [hdrRuns, setHdrRuns] = useState<{ left: Any | null; right: Any | null }>({ left: null, right: null })
  const [details, setDetails] = useState<number | null>(null)
  const fileRef = useRef<HTMLInputElement>(null)
  const nav = useScenarioNav()
  const [wbNav, setWbNav] = useState<{ runId: string | null; sub: string | null; seq: number }>({ runId: null, sub: null, seq: 0 })
  useEffect(() => {          // "open this scenario/run" coming from the recorder in the status bar or a shared item
    if (nav.sid === null) return
    setSid(nav.sid); setSub(nav.sub === 'design' ? 'expect' : 'replay')
    setWbNav({ runId: nav.runId, sub: nav.sub, seq: nav.seq })
    void qc.invalidateQueries({ queryKey: ['scn-list'] })
  }, [nav.seq]) // eslint-disable-line react-hooks/exhaustive-deps

  const status = useQuery({ queryKey: ['scn-status'], queryFn: () => apiFetch<Any>(`${API}/status`), enabled: active })
  const tabPoll = useTabPollFn()
  // refetchOnMount 'always' + a slow poll: a scenario saved by the recorder (or another user) is in the list as soon as the tab is looked at
  const list = useQuery({ queryKey: ['scn-list'], queryFn: () => apiFetch<Any>(API), enabled: active, refetchOnMount: 'always', refetchInterval: tabPoll(5000) })
  useEffect(() => { if (active) void qc.invalidateQueries({ queryKey: ['scn-list'], refetchType: 'all' }) }, [active]) // eslint-disable-line react-hooks/exhaustive-deps
  // the newest scenario (created or imported last) is at the top
  const scs: Any[] = useMemo(() => [...(list.data?.scenarios ?? [])].sort((a: Any, b: Any) => String(b.created_at).localeCompare(String(a.created_at)) || b.id - a.id), [list.data])
  const cur = scs.find((s) => s.id === sid)
  const detail = useQuery({ queryKey: ['scn', sid], queryFn: () => apiFetch<Any>(`${API}/${sid}`), enabled: sid !== null && active })
  const canEdit = !!detail.data?.can_edit
  const shown = useMemo(() => scs.filter((s) => !find.trim() || s.name.toLowerCase().includes(find.trim().toLowerCase())), [scs, find])
  useEffect(() => { if (sid === null && nav.sid === null && scs.length > 0) setSid(scs[0].id) }, [scs, sid]) // eslint-disable-line react-hooks/exhaustive-deps
  const refresh = () => { void qc.invalidateQueries({ queryKey: ['scn-list'] }); void qc.invalidateQueries({ queryKey: ['scn'] }); void qc.invalidateQueries({ queryKey: ['scn-details'] }) }
  // a hand-made choice of sub-tab drops the old "open this run" request, so a stale request can never push the person to another tab
  const goSub = (x: Sub) => { setSub(x === 'runs' ? 'replay' : x === 'db' || x === 'rules' ? 'expect' : x); setWbNav((n) => (n.seq ? { runId: null, sub: null, seq: 0 } : n)) }
  const pick = (id: number) => { setSid(id); setSub((x) => (x === 'order' ? x : 'replay')); setWbNav((n) => (n.seq ? { runId: null, sub: null, seq: 0 } : n)) }

  const create = useMutation({
    mutationFn: () => apiFetch<Any>(API, { method: 'POST', body: { name: newName.trim() } }),
    onSuccess: (s) => { setNewName(''); setAdding(false); setSid(s.id); setSub('expect'); setWbNav({ runId: null, sub: 'design', seq: Date.now() }); refresh() },
    onError: (e) => toast.error((e as Error).message),
  })
  const del = useMutation({
    mutationFn: (id: number) => apiFetch(`${API}/${id}`, { method: 'DELETE' }),
    onSuccess: (_, id) => { if (sid === id) setSid(null); refresh() },
    onError: (e) => toast.error((e as Error).message),
  })
  const selftest = useMutation({
    mutationFn: () => apiFetch<Any>(`${API}/selftest`, { method: 'POST' }),
    onSuccess: (r) => (r.ok === false || r.passed === false ? toast.error('Self-test failed — see details in the backend log') : toast.success(`Self-test passed (${r.checks?.length ?? ''} checks): the engine detects exactly the defects of a mutated hub`)),
    onError: (e) => toast.error((e as Error).message),
  })
  const [vd, setVd] = useState<File | null>(null)
  const doImport = async (f?: File) => {
    if (!f) return
    if (!/\.json$/i.test(f.name)) { setVd(f); return }          // anything else is read as a text file of messages
    try {
      const r = await apiFetch<Any>(`${API}/import`, { method: 'POST', body: JSON.parse(await f.text()) })
      toast.success('Imported'); pick(r.id); refresh()
    } catch (e) { toast.error(`Import failed: ${(e as Error).message}`) }
  }
  const remove = async (s: Any) => { if (await confirmDialog({ title: 'Delete scenario', message: `Delete scenario “${s.name}” with all its runs? This cannot be undone.`, confirmLabel: 'Delete', destructive: true })) del.mutate(s.id) }
  const rename = async (s: Any) => {
    const v = await promptDialog({ title: 'Rename scenario', message: 'The new name of this scenario:', defaultValue: s.name })
    if (v === null || !v.trim() || v.trim() === s.name) return
    try { await apiFetch(`${API}/${s.id}`, { method: 'PATCH', body: { name: v.trim() } }); refresh() } catch (e) { toast.error((e as Error).message) }
  }
  const copyIt = async (s: Any) => {
    const v = await promptDialog({ title: 'Copy scenario', message: `Name of the copy of “${s.name}” (orders and expected results are copied, runs are not):`, defaultValue: `${s.name} copy` })
    if (v === null || !v.trim()) return
    try { const r = await apiFetch<Any>(`${API}/${s.id}/copy`, { method: 'POST', body: { name: v.trim() } }); toast.success(`Copied as “${v.trim()}”`); refresh(); pick(r.id) } catch (e) { toast.error((e as Error).message) }
  }
  const exportPkg = (s: Any) => void downloadAuthed(`${API}/${s.id}/package`, `${s.name}.package.json`).catch((e) => toast.error(e.message))
  const shareIt = (s: Any) => shareToTeam({ kind: 'scenario', title: s.name, filename: `${s.name}.package.json`, getBlob: () => authedBlob(`${API}/${s.id}/package`) })
  const menu = (s: Any) => () => [
    { label: 'Open', icon: Play, onSelect: () => pick(s.id) },
    { label: 'Details…', icon: Info, onSelect: () => setDetails(s.id) },
    { label: 'Rename…', icon: PencilLine, onSelect: () => void rename(s), separatorBefore: true, disabled: s.owner_id != null && !s.can_edit && false },
    { label: 'Copy name', icon: CopyIcon, onSelect: () => void copyWithToast(s.name, 'Name copied') },
    { label: 'Export (with runs)', icon: Package, onSelect: () => exportPkg(s), disabled: !s.current_version, separatorBefore: true },
    { label: 'Share with the team…', icon: Share2, onSelect: () => shareIt(s), disabled: !s.current_version },
    { label: 'Delete…', icon: Trash2, danger: true, onSelect: () => void remove(s), separatorBefore: true },
  ]

  const sel = cur && sid !== null
  return (
    <div className="scn-calm space-y-3">
      <ViewdataDialog file={vd} onClose={() => setVd(null)} onDone={(r) => { setVd(null); toast.success('Viewdata imported', { description: `${r.orders.toLocaleString()} orders, ${r.responses.toLocaleString()} responses` }); pick(r.scenario_id); refresh() }} />
      <StudioBar subtitle="Record a real session once, then replay it any time: on the hub, after every release, and see exactly what changed. Press the red Record button in the top bar, work in the Orders tab, press Stop: your orders and every response are saved as a scenario.">
        <Frame compact n={1} title="Record" hue="#8b5cf6" icon={<span className="scn-rec-dot h-2.5 w-2.5 rounded-full bg-red-500 ring-2 ring-white/80" />} text="Press the red Record button in the top bar, work in the Orders tab, press Stop. Your orders and every response are saved as a scenario." />
        <FlowArrow />
        <Frame compact n={2} title="Run again" hue="#10b981" icon={<Play />} text="Replay the same orders on the current hub, e.g. after a new release." />
        <FlowArrow />
        <Frame compact n={3} title="Compare" hue="#f59e0b" icon={<GitCompare />} text="Put runs next to their baseline: delay, throughput, results — and see what changed." />
      </StudioBar>

      <div className="grid gap-3 lg:grid-cols-[18rem_minmax(0,1fr)]">
        <div className="space-y-3 lg:sticky lg:top-[4.6rem] lg:self-start">
        <Card className="scn-panel !border-0"><div className="scn-strip thin" aria-hidden /><CardContent className="relative space-y-2 !p-3 !pt-4">
          {/* first row: act on the selected scenario, or bring a new one in */}
          <IconRow label="Scenario actions">
            <IconAction label="Import" icon={FileUp} variant="vivid" onClick={() => fileRef.current?.click()} />
            <IconAction label="Export" icon={FileDown} variant="aqua" disabled={!sel || !cur.current_version} onClick={() => exportPkg(cur)} />
            <IconAction label="Add" icon={Plus} variant="success" onClick={() => setAdding(true)} />
            <IconAction label="Copy" icon={CopyIcon} variant="outline" disabled={!sel || !cur.current_version} onClick={() => void copyIt(cur)} />
            <IconAction label="Share" icon={Share2} variant="info" disabled={!sel || !cur.current_version} onClick={() => shareIt(cur)} />
            <IconAction label="Delete" icon={Trash2} variant="danger" disabled={!sel || !canEdit} onClick={() => void remove(cur)} />
            <input ref={fileRef} type="file" className="hidden" onChange={(e) => { void doImport(e.target.files?.[0]); e.target.value = '' }} />
          </IconRow>
          {adding && <div className="flex gap-1"><Input autoFocus className="h-8" placeholder="Scenario name" value={newName} onChange={(e) => setNewName(e.target.value)} onKeyDown={(e) => { if (e.key === 'Enter' && newName.trim()) create.mutate(); if (e.key === 'Escape') setAdding(false) }} /><Button size="sm" disabled={!newName.trim() || create.isPending} onClick={() => create.mutate()}>Add</Button></div>}
          {scs.length > 5 && <div className="relative"><Search className="pointer-events-none absolute start-2 top-2.5 h-3.5 w-3.5 text-gray-400" /><Input className="h-9 ps-7" placeholder="Find a scenario" value={find} onChange={(e) => setFind(e.target.value)} /></div>}
          <div className="max-h-[34vh] space-y-1 overflow-y-auto pe-0.5">
            {shown.map((s) => (
              <div key={s.id} className="relative">
              <button draggable onDragStart={(e) => startScenarioDrag(e, { id: s.id, name: s.name })} onClick={() => pick(s.id)} {...ctxMenu(menu(s))} data-on={sid === s.id ? '1' : '0'} style={{ ['--poster' as string]: posterHue(s.name || '?') }} className={`scn-poster group flex w-full items-center gap-3 border py-2 ${(s.runs ?? 0) > 0 ? 'pe-14' : 'pe-8'} ps-5 text-start text-sm ${sid === s.id ? 'border-transparent bg-primary/10' : 'border-border bg-surface'}`}>
                <span className="scn-sprockets" aria-hidden />
                <span className="scn-title relative flex h-10 w-10 shrink-0 items-center justify-center rounded-xl text-lg font-bold italic text-white shadow-md" style={{ background: 'linear-gradient(135deg, var(--poster), color-mix(in srgb, var(--poster) 50%, #1e1b4b))' }}>{(s.name || '?').trim().charAt(0).toUpperCase()}</span>
                <span className="min-w-0 flex-1">
                  <span data-no-i18n title={s.name} className="block truncate font-bold">{s.name}</span>
                  <span className="flex items-center gap-1.5 text-[11px] text-gray-500"><span className="min-w-0 truncate">{s.order_count ? `${Number(s.order_count).toLocaleString()} order${Number(s.order_count) === 1 ? '' : 's'}` : 'no orders yet'} · {s.runs ?? 0} run{s.runs === 1 ? '' : 's'}{s.shared ? ' · shared' : ''}</span>{s.last_verdict?.state && s.last_verdict.state !== 'no_baseline' && <span className="ms-auto shrink-0"><VerdictBadge state={s.last_verdict.state} /></span>}</span>
                </span>
              </button>
              <button type="button" aria-label={`Rename ${s.name}`} onClick={() => void rename(s)} className={cn('absolute top-1.5 rounded-md p-1 text-gray-400 hover:bg-muted hover:text-primary', (s.runs ?? 0) > 0 ? 'end-7' : 'end-1.5')}><PencilLine className="h-3.5 w-3.5" /></button>
              {(s.runs ?? 0) > 0 && <button type="button" aria-label={`Show the runs of ${s.name}`} aria-expanded={openRuns === s.id} onClick={() => setOpenRuns(openRuns === s.id ? null : s.id)} className="absolute end-1.5 top-1.5 rounded-md p-0.5 text-gray-500 hover:bg-muted"><ChevronDown className={cn('h-4 w-4 transition-transform', openRuns === s.id && 'rotate-180')} /></button>}
              {openRuns === s.id && <SidebarRuns sid={s.id} scenario={s.name} onOpen={(rid) => { pick(s.id); setWbNav((n) => ({ runId: rid, sub: 'replay', seq: n.seq + 1 })) }} />}
              </div>
            ))}
          </div>
          {scs.length === 0 && <Empty big art="reel">No scenarios yet. Press <b>Record</b> in the top bar, or create one by hand with +.</Empty>}
        </CardContent></Card>
        </div>

        <div className="min-w-0 space-y-3">
          <div className="flex items-start gap-2">
          <div className="min-w-0 max-w-full"><VerticalTabs horizontal sticky={false} ariaLabel="Scenario sections" groups={rail()} value={sub} onChange={goSub} /></div>
          <ScenarioInfoBar cur={cur ?? null} />
          </div>
          {sub === 'order' ? <OrderPane status={status.data} scenarios={scs} /> : !sel ? (
            <div className="space-y-3"><Card className="scn-panel !border-0"><div className="scn-strip thin" aria-hidden /><CardContent className="relative pt-4"><Empty big art="camera">{scs.length ? 'Pick a scenario on the left.' : 'Nothing here yet — start with Record in the top bar.'}</Empty></CardContent></Card></div>
          ) : !cur.current_version && sub === 'expect' ? <DesignPane key={`${sid}-${detail.data?.current_version ?? 0}`} sid={sid} onRunsTab={() => goSub('replay')} />
            : cur.current_version
              ? <Workbench key={sid} onRuns={setHdrRuns} onLeft={(s2, rid) => { pick(s2); setWbNav((n) => ({ runId: rid, sub: 'replay', seq: n.seq + 1 })) }} sid={sid} cur={cur} scenarios={scs} canEdit={canEdit} nav={wbNav} part={sub as Part} onPart={(p) => goSub(p)} />
              : <Card><CardContent><Empty>This scenario has no orders yet. Record a session with the red Record button, or add orders in <button type="button" className="font-bold text-primary underline" onClick={() => goSub('rules')}>Advanced rules</button>.</Empty></CardContent></Card>}
        </div>
      </div>
      <ScenarioDetails sid={details} onClose={() => setDetails(null)} />
    </div>
  )
}
