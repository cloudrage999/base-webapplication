import { confirmDialog } from '@/store/confirm'
import { useEffect, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import { GripVertical, ListOrdered, Play, Plus, Save, Trash2, X } from 'lucide-react'
import { apiFetch } from '@/lib/api'
import { useSessionStore } from '@/store/session'
import { Card, CardContent, SectionPill } from '@/components/ui/card'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { API, Any, Empty, SELECT } from './shared'
import { Hint } from '@/components/ui/hint'

/** Scenario groups: an ordered list of scenarios that run one after another (as a campaign). Drag scenarios from
 *  the end-hand list into the group, drag inside the group to reorder. */
export function GroupsPane({ scenarios, onRan }: { scenarios: Any[]; onRan: () => void }) {
  const qc = useQueryClient()
  const hubName = useSessionStore((s) => s.currentHubName)
  const hubConnected = useSessionStore((s) => s.hubConnected)
  const groups = useQuery({ queryKey: ['scn-groups'], queryFn: () => apiFetch<Any>(`${API}/groups`) })
  const list: Any[] = groups.data?.groups ?? []
  const [gid, setGid] = useState<number | null>(null)
  const [newName, setNewName] = useState('')
  const g = list.find((x) => x.id === gid)
  const [items, setItems] = useState<number[]>([])
  const [desc, setDesc] = useState('')
  const [dirty, setDirty] = useState(false)
  const [drag, setDrag] = useState<{ kind: 'new' | 'move'; id: number; from?: number } | null>(null)
  const [over, setOver] = useState<number | null>(null)
  const [target, setTarget] = useState('sim-clean')
  const [build, setBuild] = useState('')
  const [reset, setReset] = useState('none')
  useEffect(() => { setItems((g?.items ?? []).map((i: Any) => i.scenario_id)); setDesc(g?.description ?? ''); setDirty(false) }, [gid, g?.updated_at]) // eslint-disable-line react-hooks/exhaustive-deps
  const name = (id: number) => scenarios.find((s) => s.id === id)?.name ?? `#${id} (not available)`
  const inv = () => void qc.invalidateQueries({ queryKey: ['scn-groups'] })

  const create = useMutation({ mutationFn: () => apiFetch<Any>(`${API}/groups`, { method: 'POST', body: { name: newName.trim(), scenario_ids: [] } }), onSuccess: (r) => { setNewName(''); setGid(r.id); inv() }, onError: (e) => toast.error((e as Error).message) })
  const save = useMutation({ mutationFn: () => apiFetch(`${API}/groups/${gid}`, { method: 'PUT', body: { scenario_ids: items, description: desc } }), onSuccess: () => { toast.success('Group saved'); setDirty(false); inv() }, onError: (e) => toast.error((e as Error).message) })
  const del = useMutation({ mutationFn: () => apiFetch(`${API}/groups/${gid}`, { method: 'DELETE' }), onSuccess: () => { setGid(null); inv() }, onError: (e) => toast.error((e as Error).message) })
  const run = useMutation({
    mutationFn: async () => { if (dirty) await apiFetch(`${API}/groups/${gid}`, { method: 'PUT', body: { scenario_ids: items, description: desc } }); return apiFetch<Any>(`${API}/groups/${gid}/run`, { method: 'POST', body: { target, hub_name: target === 'hub' ? hubName : undefined, build_label: build, reset_mode: target === 'hub' ? reset : 'none' } }) },
    onSuccess: () => { toast.success('Group started — follow it under Campaigns'); inv(); onRan() },
    onError: (e) => toast.error((e as Error).message),
  })

  const drop = (at: number) => {
    if (!drag) return
    setItems((cur) => {
      const next = [...cur]
      if (drag.kind === 'move' && drag.from !== undefined) { const [x] = next.splice(drag.from, 1); next.splice(at > drag.from ? at - 1 : at, 0, x) } else next.splice(at, 0, drag.id)
      return next
    })
    setDirty(true); setDrag(null); setOver(null)
  }
  const move = (i: number, d: number) => { const j = i + d; if (j < 0 || j >= items.length) return; const n = [...items]; [n[i], n[j]] = [n[j], n[i]]; setItems(n); setDirty(true) }

  return (
    <div className="grid gap-4 lg:grid-cols-[17rem_1fr]">
      <Card><CardContent>
        <SectionPill color="indigo">Scenario groups</SectionPill>
        <div className="mb-2 flex gap-1"><Input className="h-8" placeholder="New group name" value={newName} onChange={(e) => setNewName(e.target.value)} onKeyDown={(e) => e.key === 'Enter' && newName.trim() && create.mutate()} /><Button size="sm" disabled={!newName.trim() || create.isPending} onClick={() => create.mutate()}><Plus className="h-4 w-4" /></Button></div>
        {list.length === 0 && <Empty>No groups yet.</Empty>}
        <div className="space-y-1">{list.map((x) => (
          <button key={x.id} onClick={() => setGid(x.id)} className={`w-full rounded-lg border px-3 py-2 text-start text-sm ${gid === x.id ? 'border-indigo-400 bg-indigo-50' : 'border-border bg-surface hover:bg-muted'}`}>
            <div className="font-semibold">{x.name}</div><div className="text-[11px] text-gray-500">{x.items.length} scenario{x.items.length === 1 ? '' : 's'} · {x.owner_name}</div>
          </button>))}</div>
      </CardContent></Card>

      {!g ? <Card><CardContent><Empty>Select or create a group. A group runs its scenarios in order, one after the other.</Empty></CardContent></Card> : (
        <div className="space-y-4">
          <Card><CardContent>
            <div className="mb-2 flex flex-wrap items-center gap-2">
              <ListOrdered className="h-4 w-4 text-indigo-600" /><h3 className="text-base font-bold">{g.name}</h3>
              <div className="ms-auto flex gap-2">
                <Button size="sm" variant="outline" disabled={!dirty || save.isPending} onClick={() => save.mutate()}><Save className="h-3.5 w-3.5" /> Save order</Button>
                <Button size="sm" variant="ghost" onClick={() => void confirmDialog({ title: 'Delete group', message: `Delete group “${g.name}”? The scenarios themselves are kept.`, confirmLabel: 'Delete', destructive: true }).then((ok) => { if (ok) del.mutate() })}><Trash2 className="h-4 w-4 text-red-600" /></Button>
              </div>
            </div>
            <Input className="mb-3 h-8" placeholder="Description" value={desc} onChange={(e) => { setDesc(e.target.value); setDirty(true) }} />
            <div className="grid gap-3 md:grid-cols-[1fr_15rem]">
              <div onDragOver={(e) => { e.preventDefault(); if (over === null) setOver(items.length) }} onDrop={() => drop(over ?? items.length)} className="min-h-32 rounded-xl border border-dashed border-border p-2">
                <div className="mb-1 text-[11px] font-bold uppercase text-gray-500">Run order (drag to reorder, drop scenarios here)</div>
                {items.length === 0 && <Empty>Drag scenarios here from the list on the right.</Empty>}
                {items.map((id, i) => (
                  <div key={`${id}-${i}`}>
                    {over === i && drag && <div className="h-1 rounded bg-indigo-500" />}
                    <div draggable onDragStart={() => setDrag({ kind: 'move', id, from: i })} onDragEnd={() => { setDrag(null); setOver(null) }}
                      onDragOver={(e) => { e.preventDefault(); e.stopPropagation(); setOver(i) }} onDrop={(e) => { e.stopPropagation(); drop(i) }}
                      className="mb-1 flex cursor-grab items-center gap-2 rounded-lg border border-border bg-surface px-2 py-1.5 text-sm active:cursor-grabbing">
                      <GripVertical className="h-4 w-4 text-gray-400" /><span className="num w-5 text-xs text-gray-500">{i + 1}</span><span className="flex-1 font-semibold">{name(id)}</span>
                      <button className="text-xs text-gray-400 hover:text-gray-700" title="Move up" onClick={() => move(i, -1)}>▲</button>
                      <button className="text-xs text-gray-400 hover:text-gray-700" title="Move down" onClick={() => move(i, 1)}>▼</button>
                      <button className="text-gray-400 hover:text-red-600" title="Remove" onClick={() => { setItems(items.filter((_, k) => k !== i)); setDirty(true) }}><X className="h-3.5 w-3.5" /></button>
                    </div>
                  </div>))}
                {over === items.length && drag && items.length > 0 && <div className="h-1 rounded bg-indigo-500" />}
              </div>
              <div>
                <div className="mb-1 text-[11px] font-bold uppercase text-gray-500">Your scenarios</div>
                <div className="max-h-72 space-y-1 overflow-auto">{scenarios.filter((s) => s.current_version).map((s) => (
                  <div key={s.id} draggable onDragStart={() => setDrag({ kind: 'new', id: s.id })} onDragEnd={() => { setDrag(null); setOver(null) }}
                    className="flex cursor-grab items-center gap-1 rounded-lg border border-border bg-muted/40 px-2 py-1 text-xs active:cursor-grabbing">
                    <GripVertical className="h-3.5 w-3.5 text-gray-400" /><span className="flex-1 truncate">{s.name}</span>
                    <button className="text-indigo-600 hover:underline" onClick={() => { setItems([...items, s.id]); setDirty(true) }}>add</button>
                  </div>))}</div>
              </div>
            </div>
          </CardContent></Card>
          <Card><CardContent>
            <SectionPill color="teal">Run the group</SectionPill>
            <div className="flex flex-wrap items-end gap-2">
              <label className="text-xs">Target<select className={`${SELECT} mt-1 block`} value={target} onChange={(e) => setTarget(e.target.value)}>
                <option value="sim-clean">Simulator (correct hub)</option><option value="sim-mutated">Simulator (hub with defects)</option><option value="hub" disabled={!hubConnected}>Connected hub{hubConnected ? ` — ${hubName}` : ''}</option></select></label>
              <label className="text-xs">Build label<Input className="mt-1 h-9 w-44" value={build} onChange={(e) => setBuild(e.target.value)} placeholder="e.g. 2026.10-rc2" /></label>
              {target === 'hub' && <label className="text-xs">Between scenarios<select className={`${SELECT} mt-1 block`} value={reset} onChange={(e) => setReset(e.target.value)}><option value="none">go straight on</option><option value="manual">wait for me to reset the hub</option></select></label>}
              <Button disabled={items.length === 0 || run.isPending || (target === 'hub' && !hubConnected)} onClick={() => run.mutate()}><Play className="h-4 w-4" /> Run {items.length} in order</Button>
            </div>
            <Hint className="mt-2">Each scenario runs as a normal run (stored with its own replayable timeline); progress and per-scenario results appear under Campaigns.</Hint>
          </CardContent></Card>
        </div>
      )}
    </div>
  )
}
