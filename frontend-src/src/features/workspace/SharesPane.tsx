import { useState } from 'react'
import { useMutation, useQuery } from '@tanstack/react-query'
import { toast } from 'sonner'
import { Copy, ExternalLink, Link2, Pencil, Trash2 } from 'lucide-react'
import { useScenarioNav } from '@/features/scenarios/scenarioCtx'
import { useTabsStore } from '@/store/tabs'
import { apiFetch } from '@/lib/api'
import { Card, CardContent, SectionPill } from '@/components/ui/card'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Badge } from '@/components/ui/badge'
import { ITEM_LABEL, ITEM_TYPES, SELECT, ago, can, get, qs, send, type Group, type Paged, type Share, type Status } from './api'
import { Empty, useInvalidateWs } from './shared'
import { Hint } from '@/components/ui/hint'
import { ctxMenu } from '@/components/ui/context-menu'
import { confirmDialog } from '@/store/confirm'
import { copyWithToast } from '@/lib/clipboard'

const PERM = ['view', 'comment', 'edit'] as const

export function SharesPane({ groups, gid, status }: { groups: Group[]; gid: number | null; status?: Status }) {
  const inv = useInvalidateWs()
  const [type, setType] = useState('')
  const [form, setForm] = useState({ group: 0, item_type: 'scenario', item_ref: '', title: '', permission: 'view' })
  const shareable = groups.filter((g) => can(g.my_role, 'share'))
  const target = form.group || gid || shareable[0]?.id || 0
  const list = useQuery({ queryKey: ['ws', 'shares', gid, type], queryFn: () => get<Paged<Share>>(`/shares${qs({ group_id: gid, item_type: type, limit: 100 })}`) })
  // scenarios you own can be picked instead of typing an id
  const scn = useQuery({ queryKey: ['ws', 'my-scenarios'], queryFn: () => apiFetch<{ scenarios: { id: number; name: string; owner_id: number }[] }>('/api/scenarios'), enabled: form.item_type === 'scenario' && shareable.length > 0, retry: false })
  const mine = (scn.data?.scenarios ?? []).filter((s) => s.owner_id === status?.user_id || status?.platform_admin)
  const create = useMutation({
    mutationFn: () => send('POST', `/groups/${target}/shares`, { item_type: form.item_type, item_ref: form.item_ref.trim(), title: form.title.trim(), permission: form.permission }),
    onSuccess: () => { toast.success('Shared'); setForm((f) => ({ ...f, item_ref: '', title: '' })); inv() },
    onError: (e) => toast.error((e as Error).message),
  })
  const patch = useMutation({ mutationFn: (v: { id: number; permission: string }) => send('PATCH', `/shares/${v.id}`, { permission: v.permission }), onSuccess: inv, onError: (e) => toast.error((e as Error).message) })
  const stop = async (s: Share) => { if (await confirmDialog({ title: 'Stop sharing', message: `Stop sharing "${s.title}" with ${s.group_name}? People in the group lose access to it.`, destructive: true, confirmLabel: 'Stop sharing' })) del.mutate(s.id) }
  const del = useMutation({ mutationFn: (id: number) => send('DELETE', `/shares/${id}`), onSuccess: () => { toast.success('Sharing stopped'); inv() }, onError: (e) => toast.error((e as Error).message) })
  const rows = list.data?.items ?? []
  const nav = useScenarioNav()
  // Open what was shared: scenarios and runs jump to the Design Scenarios tab (the server still checks that you may see them)
  const openShared = async (s: Share) => {
    try {
      if (s.item_type === 'scenario') nav.open(Number(s.item_ref), null, 'runs')
      else if (s.item_type === 'run' || s.item_type === 'comparison') {
        const id = s.item_ref.split(',')[0]
        const r = await apiFetch<{ scenario_id: number; id: string }>(`/api/scenarios/runs/${encodeURIComponent(id)}`)
        nav.open(r.scenario_id, r.id, s.item_type === 'run' ? 'runs' : 'replay')
      } else return
      useTabsStore.getState().setActiveTab('scenarios')
    } catch (e) { toast.error(`Cannot open it: ${(e as Error).message}`) }
  }
  const group = (id: number) => groups.find((g) => g.id === id)

  return (
    <div className="grid gap-4 lg:grid-cols-[1fr_22rem]">
      <Card><CardContent>
        <div className="mb-2 flex flex-wrap items-center gap-2">
          <SectionPill color="blue" className="mb-0">Shared with the team</SectionPill>
          <select className={`${SELECT} ms-auto`} value={type} onChange={(e) => setType(e.target.value)} aria-label="Filter by type"><option value="">All types</option>{ITEM_TYPES.map((t) => <option key={t} value={t}>{ITEM_LABEL[t]}</option>)}</select>
        </div>
        {list.isLoading && <Empty>Loading…</Empty>}
        {list.isError && <Empty>{(list.error as Error).message}</Empty>}
        {list.data && rows.length === 0 && <Empty>Nothing is shared yet. Pick a scenario on the right and share it, or press <b>Share</b> inside Design Scenarios, so your group can open it in one click.</Empty>}
        <ul className="divide-y divide-border">
          {rows.map((s) => {
            const r = group(s.group_id)?.my_role
            const canChange = can(r, 'manage') || (can(r, 'share') && s.shared_by === status?.user_id)
            return (
              <li key={s.id} className="flex flex-wrap items-center gap-2 py-2 text-sm" {...ctxMenu(() => [
                ['scenario', 'run', 'comparison'].includes(s.item_type) && { label: 'Open', icon: ExternalLink, onSelect: () => void openShared(s) },
                { label: 'Copy reference', icon: Copy, onSelect: () => void copyWithToast(s.item_ref, 'Reference copied') },
                ...(canChange ? PERM.filter((p) => p !== s.permission).map((p, i) => ({ label: `Allow: ${p}`, icon: Pencil, separatorBefore: i === 0, onSelect: () => patch.mutate({ id: s.id, permission: p }) })) : []),
                canChange && { label: 'Stop sharing', icon: Trash2, danger: true, separatorBefore: true, onSelect: () => void stop(s) },
              ])}>
                <Link2 className="h-4 w-4 shrink-0 text-gray-400" />
                <div className="min-w-0 flex-1">
                  <div className="truncate font-semibold">{s.title}</div>
                  <div className="text-[11px] text-gray-500">{ITEM_LABEL[s.item_type]} · {s.item_ref} · {s.group_name} · by {s.shared_by_name} · {ago(s.created_at)}</div>
                </div>
                {['scenario', 'run', 'comparison'].includes(s.item_type) && <Button size="sm" variant="outline" onClick={() => void openShared(s)}><ExternalLink className="h-3.5 w-3.5" /> Open</Button>}
                {canChange ? (
                  <select className={SELECT} value={s.permission} aria-label="Permission" onChange={(e) => patch.mutate({ id: s.id, permission: e.target.value })}>{PERM.map((p) => <option key={p}>{p}</option>)}</select>
                ) : <Badge variant="info">{s.permission}</Badge>}
                {canChange && <Button size="sm" variant="ghost" title="Stop sharing" onClick={() => void stop(s)}><Trash2 className="h-3.5 w-3.5 text-danger" /></Button>}
              </li>
            )
          })}
        </ul>
      </CardContent></Card>

      <Card><CardContent>
        <SectionPill color="green">Share an item</SectionPill>
        {shareable.length === 0 ? <Empty>You need the Tester role (or higher) in a group to share items.</Empty> : (
          <div className="space-y-2 text-sm">
            <select className={`${SELECT} w-full`} value={target} onChange={(e) => setForm({ ...form, group: Number(e.target.value) })} aria-label="Group">{shareable.map((g) => <option key={g.id} value={g.id}>{g.name}</option>)}</select>
            <select className={`${SELECT} w-full`} value={form.item_type} onChange={(e) => setForm({ ...form, item_type: e.target.value, item_ref: '', title: '' })} aria-label="Item type">{ITEM_TYPES.map((t) => <option key={t} value={t}>{ITEM_LABEL[t]}</option>)}</select>
            {form.item_type === 'scenario' && mine.length > 0 && (
              <select className={`${SELECT} w-full`} value={form.item_ref} aria-label="Pick one of your scenarios" onChange={(e) => { const s = mine.find((x) => String(x.id) === e.target.value); setForm({ ...form, item_ref: e.target.value, title: s?.name ?? form.title }) }}>
                <option value="">Pick one of your scenarios…</option>{mine.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
              </select>
            )}
            {!(form.item_type === 'scenario' && mine.length > 0) && <>
              <Input maxLength={120} placeholder={form.item_type === 'comparison' ? 'Run ids, comma separated (2–5)' : form.item_type === 'run' ? 'Run id (copy it from the run in Design Scenarios)' : 'Reference to share'} value={form.item_ref} onChange={(e) => setForm({ ...form, item_ref: e.target.value })} />
              {form.item_type === 'scenario' && <Hint>You have no scenarios of your own yet. Record one in Design Scenarios and it will show up here to pick.</Hint>}
            </>}
            <Input maxLength={200} placeholder="Title shown to the team" value={form.title} onChange={(e) => setForm({ ...form, title: e.target.value })} />
            <select className={`${SELECT} w-full`} value={form.permission} onChange={(e) => setForm({ ...form, permission: e.target.value })} aria-label="Permission">{PERM.map((p) => <option key={p} value={p}>{p === 'view' ? 'Can view' : p === 'comment' ? 'Can comment' : 'Can edit'}</option>)}</select>
            <Button className="w-full" disabled={!form.item_ref.trim() || !form.title.trim() || create.isPending} onClick={() => create.mutate()}>Share</Button>
            <Hint>Only a reference and title are shared with the team. Orders, credentials and connection settings are never copied.</Hint>
          </div>
        )}
      </CardContent></Card>
    </div>
  )
}
