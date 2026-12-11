import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Archive, Crown, FolderKanban, Pencil, Plus, Tag, Trash2, UserPlus, Users } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { get, send, type Project, type Role } from './api'
import { useDbc } from './state'
import { Empty, ErrorBox, Panel, Skeleton, StatusBadge, ago, fmtInt, useAct } from './ui'

export function Projects({ projects, loading }: { projects: Project[]; loading: boolean }) {
  const { projectId, setProject, go } = useDbc()
  const [edit, setEdit] = useState<Project | 'new' | null>(null)
  const sel = projects.find((p) => p.id === projectId)
  if (loading) return <Skeleton rows={4} />
  return (
    <div className={sel ? 'grid gap-4 xl:grid-cols-[1.2fr_1fr]' : 'grid gap-4'}>
      <Panel title="Projects" icon={FolderKanban} tone="from-slate-500 to-slate-700" bodyClass="p-0"
        actions={<Button size="sm" onClick={() => setEdit('new')}><Plus className="h-3.5 w-3.5" /> New project</Button>}>
        {projects.length === 0 ? <Empty title="No project yet" action={<Button onClick={() => setEdit('new')}><Plus className="h-4 w-4" /> New project</Button>} /> : (
          <ul className="max-h-[26rem] divide-y divide-border overflow-y-auto">
            {projects.map((p) => (
              <li key={p.id} className={p.id === projectId ? 'bg-primary/5' : ''}>
                <button type="button" onClick={() => setProject(p.id)} className="flex w-full items-center gap-3 px-4 py-3 text-start hover:bg-muted/60" aria-current={p.id === projectId}>
                  <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-gradient-to-br from-indigo-500 to-violet-500 text-sm font-black text-white shadow-sm">{p.name.slice(0, 2).toUpperCase()}</span>
                  <span className="min-w-0 flex-1">
                    <span className="flex items-center gap-2"><span className="truncate font-bold text-gray-900">{p.name}</span>{p.my_role === 'owner' && <Crown className="h-3.5 w-3.5 text-amber-500" aria-label="you own this project" />}
                      {p.last_run_status && <StatusBadge status={p.last_run_status} />}</span>
                    <span className="block truncate text-xs text-gray-500">{p.description || 'No description'}</span>
                    <span className="mt-1 flex flex-wrap gap-1">{(p.tags || []).map((t) => <span key={t} className="inline-flex items-center gap-0.5 rounded-md bg-muted px-1.5 text-[10px] font-bold text-gray-600"><Tag className="h-2.5 w-2.5" />{t}</span>)}</span>
                  </span>
                  <span className="hidden text-end text-[11px] text-gray-500 sm:block">{fmtInt(p.connections)} conn. · {fmtInt(p.mappings)} map. · {fmtInt(p.runs)} runs<br />updated {ago(p.updated_at)}</span>
                </button>
              </li>
            ))}
          </ul>
        )}
      </Panel>
      {sel && <ProjectDetail id={sel.id} onEdit={(p) => setEdit(p)} onOpen={() => go('connections')} />}
      {edit && <ProjectDialog project={edit === 'new' ? null : edit} onClose={() => setEdit(null)} onSaved={(p) => { setProject(p.id); setEdit(null) }} />}
    </div>
  )
}

function ProjectDetail({ id, onEdit, onOpen }: { id: number; onEdit: (p: Project) => void; onOpen: () => void }) {
  const q = useQuery({ queryKey: ['dbc', 'project', id], queryFn: () => get<Project>(`/projects/${id}`) })
  const [user, setUser] = useState('')
  const [role, setRole] = useState<Role>('viewer')
  const add = useAct(() => send<Project>('POST', `/projects/${id}/members`, { username: user, role }), { ok: 'Member updated', invalidate: [['dbc', 'project', id], ['dbc', 'projects']], onDone: () => setUser('') })
  const del = useAct((uid: number) => send<Project>('DELETE', `/projects/${id}/members/${uid}`), { ok: 'Member removed', invalidate: [['dbc', 'project', id]] })
  const archive = useAct((p: Project) => send<Project>('PATCH', `/projects/${id}`, { version: p.version, status: p.status === 'active' ? 'archived' : 'active' }),
    { ok: 'Project updated', invalidate: [['dbc', 'projects'], ['dbc', 'project', id], ['dbc', 'overview']] })
  if (q.isLoading) return <Skeleton rows={3} />
  if (q.error || !q.data) return <ErrorBox error={q.error} />
  const p = q.data
  const owner = p.my_role === 'owner'
  return (
    <Panel title={p.name} icon={Users} tone="from-indigo-500 to-violet-500" sub={`owner ${p.owner_name ?? `#${p.owner_id}`} · created ${ago(p.created_at)} · v${p.version}`}
      actions={<>
        <Button size="sm" variant="outline" onClick={onOpen}>Open</Button>
        {p.my_role !== 'viewer' && <Button size="sm" variant="outline" onClick={() => onEdit(p)}><Pencil className="h-3.5 w-3.5" /> Edit</Button>}
        {owner && <Button size="sm" variant="ghost" onClick={() => archive.mutate(p)} title={p.status === 'active' ? 'Archive: hides the project; nothing is deleted' : 'Restore'}><Archive className="h-3.5 w-3.5" /> {p.status === 'active' ? 'Archive' : 'Restore'}</Button>}
      </>}>
      <p className="mb-4 whitespace-pre-wrap text-sm text-gray-700">{p.description || <span className="text-gray-400">No description.</span>}</p>
      <div className="mb-2 text-[11px] font-black uppercase tracking-widest text-gray-500">Members</div>
      <ul className="mb-3 divide-y divide-border rounded-xl border border-border">
        {(p.members ?? []).map((m) => (
          <li key={m.user_id} className="flex items-center gap-2 px-3 py-2 text-sm">
            <span className="flex h-7 w-7 items-center justify-center rounded-full bg-muted text-[11px] font-black text-gray-700">{(m.username || '?').slice(0, 2).toUpperCase()}</span>
            <span className="flex-1 font-semibold text-gray-900">{m.username ?? `#${m.user_id}`}</span>
            <span className={`rounded-full px-2 py-0.5 text-[10px] font-black uppercase ${m.role === 'owner' ? 'bg-amber-100 text-amber-800' : m.role === 'editor' ? 'bg-blue-100 text-blue-800' : 'bg-slate-100 text-slate-700'}`}>{m.role}</span>
            {owner && m.user_id !== p.owner_id && <button type="button" aria-label={`Remove ${m.username}`} onClick={() => del.mutate(m.user_id)} className="rounded p-1 text-gray-400 hover:bg-red-50 hover:text-red-600"><Trash2 className="h-3.5 w-3.5" /></button>}
          </li>
        ))}
      </ul>
      {owner && (
        <form className="flex flex-wrap items-end gap-2" onSubmit={(e) => { e.preventDefault(); if (user.trim()) add.mutate(undefined) }}>
          <label className="min-w-[160px] flex-1 text-xs font-bold text-gray-600">User name<Input value={user} onChange={(e) => setUser(e.target.value)} placeholder="exact user name" className="mt-1" /></label>
          <label className="text-xs font-bold text-gray-600">Role
            <select value={role} onChange={(e) => setRole(e.target.value as Role)} className="mt-1 block h-9 rounded-lg border border-border bg-surface px-2 text-sm">
              <option value="viewer">Viewer — read only</option><option value="editor">Editor — map, run, review</option><option value="owner">Owner — members, archive</option>
            </select></label>
          <Button type="submit" size="sm" disabled={!user.trim() || add.isPending}><UserPlus className="h-3.5 w-3.5" /> Add / change</Button>
        </form>
      )}
    </Panel>
  )
}

function ProjectDialog({ project, onClose, onSaved }: { project: Project | null; onClose: () => void; onSaved: (p: Project) => void }) {
  const [name, setName] = useState(project?.name ?? '')
  const [desc, setDesc] = useState(project?.description ?? '')
  const [tags, setTags] = useState((project?.tags ?? []).join(', '))
  const body = () => ({ name: name.trim(), description: desc, tags: tags.split(',').map((t) => t.trim()).filter(Boolean) })
  const save = useAct(() => (project ? send<Project>('PATCH', `/projects/${project.id}`, { version: project.version, ...body() }) : send<Project>('POST', '/projects', body())),
    { ok: project ? 'Project saved' : 'Project created', invalidate: [['dbc', 'projects'], ['dbc', 'overview'], ...(project ? [['dbc', 'project', project.id]] : [])], onDone: onSaved })
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="max-w-lg">
        <DialogHeader className="flex-col items-start gap-1"><DialogTitle>{project ? 'Edit project' : 'New project'}</DialogTitle>
          <DialogDescription className="block text-xs font-normal leading-snug text-gray-600">Connections, mappings and runs live in a project; you become its owner.</DialogDescription></DialogHeader>
        <form id="dbc-project" className="space-y-3" onSubmit={(e) => { e.preventDefault(); if (name.trim()) save.mutate(undefined) }}>
          <label className="block text-xs font-bold text-gray-600">Name<Input autoFocus required maxLength={120} value={name} onChange={(e) => setName(e.target.value)} className="mt-1" placeholder="e.g. Core banking – prod vs DR" /></label>
          <label className="block text-xs font-bold text-gray-600">Description<textarea maxLength={4000} value={desc} onChange={(e) => setDesc(e.target.value)} rows={4} className="mt-1 w-full rounded-lg border border-border bg-surface p-2 text-sm" placeholder="What is reconciled, why, and who to ask" /></label>
          <label className="block text-xs font-bold text-gray-600">Tags<Input value={tags} onChange={(e) => setTags(e.target.value)} className="mt-1" placeholder="comma separated: migration, monthly" /></label>
        </form>
        <DialogFooter><Button variant="outline" onClick={onClose}>Cancel</Button><Button type="submit" form="dbc-project" disabled={!name.trim() || save.isPending}>{project ? 'Save' : 'Create project'}</Button></DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
