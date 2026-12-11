import { useEffect, useState } from 'react'
import { useMutation, useQuery } from '@tanstack/react-query'
import { toast } from 'sonner'
import { ChevronDown, ChevronRight, LogOut, MessageCircle, Plus, Trash2, UserCog, UserPlus } from 'lucide-react'
import { Card, CardContent, SectionPill } from '@/components/ui/card'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Badge } from '@/components/ui/badge'
import { confirmDialog } from '@/store/confirm'
import { ROLES, SELECT, ago, can, get, qs, send, useGroupDetail, type AuditRow, type Group, type Paged, type Role, type Status } from './api'
import { Empty, RoleBadge, useInvalidateWs } from './shared'
import { Hint } from '@/components/ui/hint'
import { UserSearch } from '@/components/ui/UserSearch'
import { ctxMenu } from '@/components/ui/context-menu'
import { useTeamUi } from '@/lib/teamShare'
import { apiFetch } from '@/lib/api'

const MATRIX: [Role, string][] = [
  ['Viewer', 'Read everything in the group'],
  ['Analyst', 'Comment, open discussions, create tasks'],
  ['Tester', 'Share their own items with the group'],
  ['Maintainer', 'Manage any share, task, discussion or comment'],
  ['Admin', 'Manage the group and its members'],
]

export function GroupsPane({ groups, status, gid, setGid }: { groups: Group[]; status?: Status; gid: number | null; setGid: (id: number | null) => void }) {
  const inv = useInvalidateWs()
  const sel = gid ?? groups[0]?.id ?? null
  const detail = useGroupDetail(sel)
  const g = detail.data
  const admin = can(g?.my_role, 'admin')
  const [name, setName] = useState('')
  const [newName, setNewName] = useState('')
  const [desc, setDesc] = useState('')
  const [uname, setUname] = useState('')
  const [urole, setUrole] = useState<Role>('Viewer')
  const [auditOpen, setAuditOpen] = useState(false)
  useEffect(() => { setName(g?.name ?? ''); setDesc(g?.description ?? '') }, [g?.id, g?.name, g?.description])
  const audit = useQuery({ queryKey: ['ws', 'audit', sel], queryFn: () => get<Paged<AuditRow>>(`/groups/${sel}/audit?limit=50`), enabled: admin && auditOpen })
  const done = (msg?: string) => () => { if (msg) toast.success(msg); inv() }
  const fail = (e: unknown) => toast.error((e as Error).message)

  const create = useMutation({ mutationFn: () => send<Group>('POST', '/groups', { name: newName.trim() }), onSuccess: (r) => { setNewName(''); setGid(r.id); done('Group created')() }, onError: fail })
  const save = useMutation({ mutationFn: () => send('PATCH', `/groups/${sel}`, { name: name.trim(), description: desc }), onSuccess: done('Saved'), onError: fail })
  const add = useMutation({ mutationFn: () => send('POST', `/groups/${sel}/members`, { username: uname.trim(), role: urole }), onSuccess: () => { setUname(''); done('Member added')() }, onError: fail })
  const setRole = useMutation({ mutationFn: (v: { id: number; role: Role }) => send('PATCH', `/groups/${sel}/members/${v.id}`, { role: v.role }), onSuccess: done(), onError: fail })
  const remove = useMutation({ mutationFn: (id: number) => send('DELETE', `/groups/${sel}/members/${id}`), onSuccess: done('Removed'), onError: fail })
  const leave = useMutation({ mutationFn: (x: { id: number }) => send<{ new_admin?: string; group_deleted?: boolean }>('DELETE', `/groups/${x.id}/members/${status?.user_id}`), onSuccess: (r, x) => { if (x.id === sel) setGid(null); done(r.group_deleted ? 'You left; the group was empty and is deleted' : r.new_admin ? `You left; ${r.new_admin} is now Admin` : 'You left the group')() }, onError: fail })
  const delById = useMutation({ mutationFn: (id: number) => send('DELETE', `/groups/${id}`), onSuccess: (_r, id) => { if (id === sel) setGid(null); done('Group deleted')() }, onError: fail })
  const message = async (username: string) => { try { const r = await apiFetch<{ channel: string }>('/api/workspace/chat/dm', { method: 'POST', body: { username } }); useTeamUi.getState().openChat(r.channel) } catch (e) { fail(e) } }
  const askLeave = async (x: Group) => { if (await confirmDialog({ title: 'Leave group', message: x.my_role === 'Admin' ? `Leave ${x.name}? You are its Admin, so the group passes to its longest-standing member (if you are the last member it is deleted).` : `Leave ${x.name}? You stop seeing its chat, tasks and shared items.`, destructive: true, confirmLabel: 'Leave' })) leave.mutate({ id: x.id }) }
  const askDelete = async (x: Group) => { if (await confirmDialog({ title: 'Delete group', message: `Delete ${x.name} with all its discussions, tasks, chat and shares for everybody? The audit log is kept.`, destructive: true, confirmLabel: 'Delete group' })) delById.mutate(x.id) }
  const del = useMutation({ mutationFn: () => send('DELETE', `/groups/${sel}`), onSuccess: () => { setGid(null); done('Group deleted')() }, onError: fail })

  return (
    <div className="grid gap-4 lg:grid-cols-[17rem_1fr]">
      <Card><CardContent>
        <SectionPill color="indigo">My groups</SectionPill>
        {status?.can_create_groups && (
          <div className="mb-2 flex gap-1">
            <Input className="h-8" maxLength={80} placeholder="New group name" value={newName} onChange={(e) => setNewName(e.target.value)} onKeyDown={(e) => e.key === 'Enter' && newName.trim().length > 1 && create.mutate()} />
            <Button size="sm" aria-label="Create group" disabled={newName.trim().length < 2 || create.isPending} onClick={() => create.mutate()}><Plus className="h-4 w-4" /></Button>
          </div>
        )}
        {groups.length === 0 && <Empty>No groups yet. Create one above, or ask a teammate to add you. Right-click a group for more actions.</Empty>}
        <div className="space-y-1">
          {groups.map((x) => (
            <button key={x.id} onClick={() => setGid(x.id)} {...ctxMenu(() => [
              { label: 'Open', icon: UserCog, onSelect: () => setGid(x.id) },
              { label: 'Open its chat', icon: MessageCircle, onSelect: () => useTeamUi.getState().openChat(`g:${x.id}`) },
              (x.my_role === 'Admin' && x.kind !== 'admins') && { label: 'Delete group', icon: Trash2, danger: true, separatorBefore: true, onSelect: () => void askDelete(x) },
              x.is_member !== false && x.kind !== 'admins' && { label: 'Leave group', icon: LogOut, danger: true, separatorBefore: x.my_role !== 'Admin', onSelect: () => void askLeave(x) },
            ])} className={`w-full rounded-lg border px-3 py-2 text-start text-sm ${sel === x.id ? 'border-indigo-400 bg-indigo-50' : 'border-border bg-surface hover:bg-muted'}`}>
              <div className="flex items-center justify-between gap-2"><span className="truncate font-semibold">{x.name}</span><RoleBadge role={x.my_role} /></div>
              <div className="text-[11px] text-gray-500">{x.member_count} members · {x.open_tasks} open tasks · {x.open_threads} discussions</div>
            </button>
          ))}
        </div>
      </CardContent></Card>

      {!g ? <Card><CardContent><Empty>{detail.isError ? (detail.error as Error).message : 'Select a group.'}</Empty></CardContent></Card> : (
        <div className="space-y-4">
          <Card><CardContent>
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="text-lg font-extrabold">{g.name}</h2><RoleBadge role={g.my_role} />
              {!g.is_member && <Badge variant="info">viewing as platform admin</Badge>}
              <span className="ms-auto flex gap-1.5">
                <Button size="sm" variant="outline" onClick={() => useTeamUi.getState().openChat(`g:${g.id}`)}><MessageCircle className="h-3.5 w-3.5" /> Chat</Button>
                {g.is_member !== false && g.kind !== 'admins' && <Button size="sm" variant="outline" onClick={() => void askLeave(g)}><LogOut className="h-3.5 w-3.5" /> Leave</Button>}
                {admin && (!g.kind || g.kind === 'normal') && <Button size="sm" variant="danger" onClick={() => void askDelete(g)}><Trash2 className="h-3.5 w-3.5" /> Delete</Button>}
              </span>
            </div>
            {admin ? (
              <div className="mt-3 grid gap-2 md:grid-cols-[16rem_1fr_auto]">
                <Input maxLength={80} value={name} onChange={(e) => setName(e.target.value)} aria-label="Group name" />
                <Input maxLength={1000} value={desc} onChange={(e) => setDesc(e.target.value)} placeholder="Description" aria-label="Description" />
                <Button size="sm" disabled={name.trim().length < 2 || (name === g.name && desc === g.description) || save.isPending} onClick={() => save.mutate()}>Save</Button>
              </div>
            ) : <p className="mt-1 text-sm text-gray-600">{g.description || 'No description.'}</p>}
          </CardContent></Card>

          <Card><CardContent>
            <SectionPill color="teal">Members ({g.members?.length ?? 0})</SectionPill>
            <div className="overflow-x-auto">
              <table className="w-full text-sm">
                <thead><tr className="text-start text-[11px] uppercase text-gray-500"><th className="py-1">User</th><th>Role</th><th>Since</th><th /></tr></thead>
                <tbody>
                  {g.members?.map((m) => (
                    <tr key={m.user_id} className="border-t border-border" {...ctxMenu(() => [
                      m.user_id !== status?.user_id && { label: `Message ${m.username}`, icon: MessageCircle, onSelect: () => void message(m.username) },
                      ...(admin && g.kind !== 'admins' ? ROLES.filter((r) => r !== m.role).map((r, i) => ({ label: `Make ${r}`, icon: UserCog, separatorBefore: i === 0, onSelect: () => setRole.mutate({ id: m.user_id, role: r }) })) : []),
                      (admin || m.user_id === status?.user_id) && g.kind !== 'admins' && { label: m.user_id === status?.user_id ? 'Leave group' : 'Remove from group', icon: m.user_id === status?.user_id ? LogOut : Trash2, danger: true, separatorBefore: true, onSelect: () => (m.user_id === status?.user_id ? void askLeave(g) : void (async () => { if (await confirmDialog({ message: `Remove ${m.username} from ${g.name}? Their open tasks become unassigned.`, destructive: true, confirmLabel: 'Remove' })) remove.mutate(m.user_id) })()) },
                    ])}>
                      <td className="py-1.5 font-semibold">{m.username}{m.user_id === status?.user_id ? ' (you)' : ''}</td>
                      <td>{admin ? (
                        <select className={SELECT} value={m.role} aria-label={`Role of ${m.username}`} onChange={(e) => setRole.mutate({ id: m.user_id, role: e.target.value as Role })}>{ROLES.map((r) => <option key={r}>{r}</option>)}</select>
                      ) : <RoleBadge role={m.role} />}</td>
                      <td className="text-xs text-gray-500">{ago(m.added_at)}</td>
                      <td className="text-end">
                        {(admin || m.user_id === status?.user_id) && (
                          <Button size="sm" variant="ghost" title={m.user_id === status?.user_id ? 'Leave group' : 'Remove member'} onClick={async () => { if (await confirmDialog({ message: m.user_id === status?.user_id ? `Leave ${g.name}?` : `Remove ${m.username} from ${g.name}? Their open tasks become unassigned.`, destructive: true, confirmLabel: 'Remove' })) remove.mutate(m.user_id) }}><Trash2 className="h-3.5 w-3.5 text-danger" /></Button>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            {admin && (
              <div className="mt-3 flex flex-wrap items-center gap-2 border-t border-border pt-3">
                <UserPlus className="h-4 w-4 text-gray-500" />
                <UserSearch className="w-56" groupId={g.id} placeholder="Search a username…" clearOnPick={false} onPick={(u) => setUname(u.username)} />
                <select className={SELECT} value={urole} onChange={(e) => setUrole(e.target.value as Role)} aria-label="Role for the new member">{ROLES.map((r) => <option key={r}>{r}</option>)}</select>
                <Button size="sm" disabled={!uname.trim() || add.isPending} onClick={() => add.mutate()}>{uname.trim() ? `Add ${uname.trim()}` : 'Add member'}</Button>
              </div>
            )}
          </CardContent></Card>

          <Card><CardContent>
            <SectionPill color="amber">What each role can do</SectionPill>
            <ul className="grid gap-1 text-sm md:grid-cols-2">
              {MATRIX.map(([r, t]) => <li key={r} className="flex items-center gap-2"><RoleBadge role={r} /><span className="text-gray-700">{t}</span></li>)}
            </ul>
            <Hint className="mt-2">Each role includes everything the roles above it can do. These rules are enforced by the server.</Hint>
          </CardContent></Card>

          {admin && (
            <Card><CardContent>
              <button className="flex items-center gap-1 text-sm font-bold" onClick={() => setAuditOpen((o) => !o)}>{auditOpen ? <ChevronDown className="h-4 w-4" /> : <ChevronRight className="h-4 w-4" />} Audit log (every change, who and when)</button>
              {auditOpen && (
                <div className="mt-2 max-h-80 overflow-auto">
                  {audit.isLoading && <Empty>Loading…</Empty>}
                  <table className="w-full text-xs">
                    <tbody>{audit.data?.items.map((a) => (
                      <tr key={a.id} className="border-t border-border align-top"><td className="whitespace-nowrap py-1 pe-2 text-gray-500">{new Date(a.at).toLocaleString()}</td><td className="pe-2 font-semibold">{a.actor_name}</td><td className="pe-2 font-mono">{a.action}</td><td className="break-all text-gray-600">{JSON.stringify(a.detail)}</td></tr>
                    ))}</tbody>
                  </table>
                </div>
              )}
              <div className="mt-3 border-t border-border pt-3">
                {g.kind && g.kind !== 'normal' ? <span className="rounded-full bg-fill-primary/10 px-2 py-0.5 text-xs font-semibold text-primary" title="Default groups are managed by the system and cannot be deleted or renamed">Default group</span> : <Button size="sm" variant="danger" onClick={async () => { if (await confirmDialog({ title: 'Delete group', message: `Delete ${g.name} with all its discussions, tasks and shares? The audit log is kept.`, destructive: true, confirmLabel: 'Delete group' })) del.mutate() }}><Trash2 className="h-3.5 w-3.5" /> Delete group</Button>}
              </div>
            </CardContent></Card>
          )}
        </div>
      )}
    </div>
  )
}
