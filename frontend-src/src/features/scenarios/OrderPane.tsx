import { useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import { ChevronDown, FileDown, FileUp, GripVertical, Layers, PencilLine, Play, Plus, Share2, Trash2, X } from 'lucide-react'
import { apiFetch } from '@/lib/api'
import { ctxMenu } from '@/components/ui/context-menu'
import { confirmDialog, promptDialog } from '@/store/confirm'
import { useSessionStore } from '@/store/session'
import { Card, CardContent } from '@/components/ui/card'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { cn } from '@/lib/utils'
import { API, Any, Empty, SELECT } from './shared'
import { CampaignsPane } from './CampaignsPane'
import { hasScenarioDrag, readScenarioDrag } from './scenarioDrag'
import { IconAction, IconRow } from './IconBar'
import { authedBlob, shareToTeam } from '@/lib/teamShare'
import { posterHue } from './studio'

const saveBlob = (name: string, data: unknown) => {
  const a = document.createElement('a'); a.href = URL.createObjectURL(new Blob([JSON.stringify(data, null, 1)], { type: 'application/json' })); a.download = name; a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 2000)
}

/** "Run in order": a run group is an ordered list of SCENARIOS. Drag scenarios in from the list on the left (or pick one below), drag to reorder, send the group
 *  to the connected hub (every scenario is run again with its own expected results, through the same sending path as the Orders tab) and read its history below. */
export function OrderPane({ status, scenarios = [] }: { scenarios?: Any[]; status: Any }) {
  const qc = useQueryClient()
  const hubName = useSessionStore((s) => s.currentHubName)
  const hubConnected = useSessionStore((s) => s.hubConnected)
  const [gid, setGid] = useState<number | null>(null)
  const [openG, setOpenG] = useState<number | null>(null)
  const [drag, setDrag] = useState<number | null>(null)       // index being moved inside the group
  const [over, setOver] = useState<number | null>(null)
  const [build, setBuild] = useState('')
  const [reset, setReset] = useState('none')
  const [simulate, setSimulate] = useState(false)
  const [focus, setFocus] = useState<number | null>(null)
  const fileRef = useRef<HTMLInputElement>(null)
  const q = useQuery({ queryKey: ['scn-groups'], queryFn: () => apiFetch<Any>(`${API}/groups`) })
  const groups: Any[] = q.data?.groups ?? []
  const g = groups.find((x) => x.id === gid) ?? null
  const items: Any[] = g?.items ?? []
  const inv = () => void qc.invalidateQueries({ queryKey: ['scn-groups'] })
  const useHub = hubConnected && !simulate

  const setRuns = async (id: number, scenarioIds: number[]) => {
    try { await apiFetch(`${API}/groups/${id}`, { method: 'PUT', body: { scenario_ids: scenarioIds } }); inv() } catch (e) { toast.error((e as Error).message) }
  }
  const create = async (name?: string, scenarioIds: number[] = []) => {
    const nm = name ?? await promptDialog({ title: 'New run group', message: 'A name for the group, e.g. “Nightly regression”:', defaultValue: '' })
    if (!nm?.trim()) return null
    try { const r = await apiFetch<Any>(`${API}/groups`, { method: 'POST', body: { name: nm.trim(), scenario_ids: scenarioIds } }); setGid(r.id); inv(); return r as Any } catch (e) { toast.error((e as Error).message); return null }
  }
  const rename = async (x: Any) => { const v = await promptDialog({ title: 'Rename run group', message: '', defaultValue: x.name }); if (v?.trim() && v !== x.name) { try { await apiFetch(`${API}/groups/${x.id}`, { method: 'PUT', body: { name: v.trim() } }); inv() } catch (e) { toast.error((e as Error).message) } } }
  const remove = async (x: Any) => {
    if (!(await confirmDialog({ title: 'Delete run group', message: `Delete the group “${x.name}”? The scenarios themselves are kept.`, confirmLabel: 'Delete', destructive: true }))) return
    try { await apiFetch(`${API}/groups/${x.id}`, { method: 'DELETE' }); if (gid === x.id) setGid(null); inv() } catch (e) { toast.error((e as Error).message) }
  }
  const exportG = (x: Any) => saveBlob(`run-group-${x.name.replace(/[^\w.-]+/g, '_')}.json`, { kind: 'scenario-run-group', name: x.name, items: (x.items ?? []).map((i: Any) => ({ scenario: i.name, scenario_id: i.scenario_id })) })
  const importG = async (f?: File) => {
    if (!f) return
    try {
      const d = JSON.parse(await f.text())
      if (d?.kind !== 'scenario-run-group' || !Array.isArray(d.items)) throw new Error('This is not a run group file')
      const found: number[] = []
      for (const i of d.items) { const sc = scenarios.find((x) => x.name === i.scenario) ?? scenarios.find((x) => x.id === i.scenario_id); if (sc) found.push(sc.id) }      // by name first: ids differ between installations
      let name = String(d.name || 'Imported group'); if (groups.some((x) => x.name === name)) name += ' (imported)'
      if (await create(name, found)) toast.success(found.length === d.items.length ? `Imported “${name}”` : `Imported “${name}” with ${found.length} of ${d.items.length} scenarios: the others do not exist here`)
    } catch (e) { toast.error((e as Error).message) }
  }
  const menu = (x: Any) => () => [
    { label: 'Rename…', icon: PencilLine, onSelect: () => void rename(x) },
    { label: 'Export', icon: FileDown, onSelect: () => exportG(x) },
    { label: 'Delete…', icon: Trash2, danger: true, onSelect: () => void remove(x), separatorBefore: true },
  ]

  const addAt = async (at: number, sc: { id: number }) => {
    let id = g?.id as number | undefined
    if (!id) { const n = await create(); id = n?.id; if (!id) return }
    const ids = items.map((i) => i.scenario_id as number); ids.splice(at, 0, sc.id); await setRuns(id, ids)
  }
  const dropAt = async (at: number, e: React.DragEvent) => {
    e.preventDefault(); e.stopPropagation()
    const d = readScenarioDrag(e)
    setOver(null)
    if (d) { await addAt(at, d); return }
    if (drag !== null && g) { const ids = items.map((i) => i.scenario_id as number); const [x] = ids.splice(drag, 1); ids.splice(at > drag ? at - 1 : at, 0, x); setDrag(null); await setRuns(g.id, ids) }
  }
  const send = useMutation({
    mutationFn: () => apiFetch<Any>(`${API}/groups/${g!.id}/run`, { method: 'POST', body: { build_label: build, target: useHub ? 'hub' : 'sim-clean', hub_name: useHub ? hubName : undefined, reset_mode: useHub ? reset : 'none' } }),
    onSuccess: (r) => { toast.success(`Started: ${items.length} scenario${items.length === 1 ? '' : 's'} in this order`); setFocus(r.id ?? null); void qc.invalidateQueries({ queryKey: ['scn-camps'] }) },
    onError: (e) => toast.error((e as Error).message),
  })

  return (
    <div className="grid gap-3 lg:grid-cols-[minmax(13rem,16rem)_minmax(0,1fr)]">
      <Card><CardContent className="space-y-2 !p-3">
        <div className="flex items-center gap-1.5"><Layers className="h-4 w-4 text-primary" /><h3 className="text-sm font-extrabold">Run groups</h3></div>
        <IconRow label="Run group actions">
          <IconAction label="Import" icon={FileUp} variant="vivid" onClick={() => fileRef.current?.click()} />
          <IconAction label="Export" icon={FileDown} variant="aqua" disabled={!g} onClick={() => g && exportG(g)} />
          <IconAction label="Add" icon={Plus} variant="success" onClick={() => void create()} />
          <IconAction label="Share" icon={Share2} variant="info" disabled={!g || !g.items?.length} onClick={() => g && shareToTeam({ kind: 'file', title: g.name, filename: `run-group-${g.name.replace(/[^\w.-]+/g, '_')}.json`, description: `${g.items.length} scenarios run in order`, getBlob: async () => new Blob([JSON.stringify({ kind: 'scenario-run-group', name: g.name, items: g.items.map((i: Any) => ({ scenario: i.name, scenario_id: i.scenario_id })) }, null, 1)], { type: 'application/json' }) })} />
          <IconAction label="Delete" icon={Trash2} variant="danger" disabled={!g} onClick={() => g && void remove(g)} />
          <input ref={fileRef} type="file" accept=".json" className="hidden" onChange={(e) => { void importG(e.target.files?.[0]); e.target.value = '' }} />
        </IconRow>
        <div className="max-h-[30rem] space-y-1 overflow-auto">
          {groups.length === 0 && <Empty>No run group yet. Press + to create one.</Empty>}
          {groups.map((x) => (
            <div key={x.id} style={{ ['--poster' as string]: posterHue(x.name) }}>
              <div {...ctxMenu(menu(x))} onClick={() => setGid(x.id)} className={cn('flex cursor-pointer items-center gap-2 rounded-xl border px-2 py-1.5 text-sm', gid === x.id ? 'border-primary bg-primary/10' : 'border-border bg-surface hover:bg-muted')}>
                <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg text-white shadow" style={{ background: 'linear-gradient(135deg, var(--poster), color-mix(in srgb, var(--poster) 50%, #1e1b4b))' }}><Layers className="h-4 w-4" /></span>
                <span className="min-w-0 flex-1"><span data-no-i18n title={x.name} className="block truncate font-bold">{x.name}</span><span className="block text-[11px] text-gray-500">{(x.items ?? []).length} scenario{(x.items ?? []).length === 1 ? '' : 's'}</span></span>
                <button type="button" aria-label="Show its scenarios" aria-expanded={openG === x.id} onClick={(e) => { e.stopPropagation(); setOpenG(openG === x.id ? null : x.id) }} className="rounded p-0.5 text-gray-500 hover:bg-muted"><ChevronDown className={cn('h-4 w-4 transition-transform', openG === x.id && 'rotate-180')} /></button>
              </div>
              {openG === x.id && <ol className="mx-1 space-y-0.5 rounded-b-xl border border-t-0 border-border bg-muted/30 p-1.5 text-[11px]">
                {(x.items ?? []).length === 0 && <li className="text-gray-500">empty</li>}
                {(x.items ?? []).map((i: Any, k: number) => <li key={k} data-no-i18n className="truncate"><span className="num text-gray-500">{k + 1}.</span> <b>{i.name}</b></li>)}
              </ol>}
            </div>))}
        </div>
      </CardContent></Card>

      <div className="min-w-0 space-y-3">
        <Card><CardContent className="space-y-3 !p-3">
          <div className="flex flex-wrap items-center gap-2">
            <Layers className="h-4 w-4 text-primary" /><h3 data-no-i18n className="text-base font-extrabold">{g ? g.name : 'Run in order'}</h3>
            {g && <span className="num rounded-full bg-muted px-2 py-0.5 text-[11px] font-bold">{items.length}</span>}
            {g && <select className={`${SELECT} ms-auto`} aria-label="Add a scenario" value="" onChange={(e) => { const sc = scenarios.find((x) => String(x.id) === e.target.value); if (sc) void addAt(items.length, sc) }}><option value="">+ Add a scenario…</option>{scenarios.filter((x) => x.current_version).map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}</select>}
          </div>
          <div onDragOver={(e) => { if (hasScenarioDrag(e) || drag !== null) { e.preventDefault(); if (over === null) setOver(items.length) } }} onDragLeave={(e) => { if (!e.currentTarget.contains(e.relatedTarget as Node)) setOver(null) }} onDrop={(e) => void dropAt(over ?? items.length, e)}
            className={cn('min-h-32 rounded-xl border-2 border-dashed p-1.5', over !== null ? 'border-primary bg-primary/5' : 'border-border')}>
            {items.length === 0 && <Empty>{g ? 'Drag scenarios here from the list on the left.' : 'Create a run group with Add, then drag scenarios into it.'}</Empty>}
            {items.map((i, k) => (
              <div key={`${i.scenario_id}-${k}`}>
                {over === k && <div className="h-1 rounded bg-primary" />}
                <div draggable onDragStart={() => setDrag(k)} onDragEnd={() => { setDrag(null); setOver(null) }} onDragOver={(ev) => { if (hasScenarioDrag(ev) || drag !== null) { ev.preventDefault(); ev.stopPropagation(); setOver(k) } }} onDrop={(ev) => void dropAt(k, ev)}
                  className="mb-1 flex cursor-grab items-center gap-2 rounded-lg border border-border bg-surface px-2 py-1.5 text-sm active:cursor-grabbing" style={{ borderInlineStartWidth: 4, borderInlineStartColor: `hsl(${posterHue(i.name)})` }}>
                  <GripVertical className="h-4 w-4 shrink-0 text-gray-400" aria-hidden /><span className="num w-5 shrink-0 text-xs text-gray-500">{k + 1}</span>
                  <span className="min-w-0 flex-1" ><span data-no-i18n className="block truncate font-semibold">{i.name}</span><span data-no-i18n className="block truncate text-[11px] text-gray-500">{scenarios.find((x) => x.id === i.scenario_id)?.order_count?.toLocaleString?.() ?? '?'} orders{i.version ? ` · version ${i.version}` : ''}</span></span>
                  <button type="button" className="rounded p-0.5 text-gray-400 hover:text-red-600" aria-label="Remove" onClick={() => void setRuns(g!.id, items.filter((_, n) => n !== k).map((y) => y.scenario_id))}><X className="h-3.5 w-3.5" /></button>
                </div>
              </div>))}
            {over === items.length && items.length > 0 && <div className="h-1 rounded bg-primary" />}
          </div>
          {g && (
            <div className="flex flex-wrap items-end gap-2 rounded-xl bg-muted/40 p-2.5">
              <label className="text-xs font-semibold">Build label<Input className="mt-1 h-9 w-44" value={build} onChange={(e) => setBuild(e.target.value)} placeholder="e.g. 2026.10-rc2" /></label>
              {useHub && <label className="text-xs font-semibold">Between runs<select className={`${SELECT} mt-1 block`} value={reset} onChange={(e) => setReset(e.target.value)}>
                <option value="none">go straight on</option><option value="manual">wait for me to reset the hub</option><option value="hook" disabled={!status?.reset_hook}>automatic reset hook{status?.reset_hook ? '' : ' (not configured)'}</option></select></label>}
              {hubConnected && <label className="flex items-center gap-1.5 pb-2 text-xs"><input type="checkbox" checked={simulate} onChange={(e) => setSimulate(e.target.checked)} /> use the simulator instead</label>}
              <Button className="ms-auto" disabled={!items.length || send.isPending} onClick={() => send.mutate()}><Play className="h-4 w-4" /> {useHub ? `Send to “${hubName}”` : 'Run on the simulator'}</Button>
            </div>)}
        </CardContent></Card>
        {g && <CampaignsPane groupId={g.id} focusId={focus} />}
      </div>
    </div>
  )
}
