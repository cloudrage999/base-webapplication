import { useEffect, useState } from 'react'
import { useMutation, useQuery } from '@tanstack/react-query'
import { useTabPoll } from '@/lib/tabActive'
import { toast } from 'sonner'
import { ArrowRightLeft, CalendarDays, CheckCircle2, ListTodo, LayoutGrid, List, MessageSquare, Plus, Send, Trash2, Undo2 } from 'lucide-react'
import { apiFetch } from '@/lib/api'
import { Card, CardContent, SectionPill } from '@/components/ui/card'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { confirmDialog } from '@/store/confirm'
import { PRIORITIES, SELECT, STATUSES, STATUS_LABEL, ago, can, get, qs, send, useGroupDetail, type Comment, type Evidence, type Focus, type Group, type Paged, type Priority, type Status, type Task, type TStatus } from './api'
import { Body, Empty, EvidenceChip, MentionBox, PriorityBadge, useInvalidateWs } from './shared'
import { Hint } from '@/components/ui/hint'
import { ctxMenu, type CtxItem } from '@/components/ui/context-menu'

/** Everyone an Admin may hand a task to (demand 4): the group's members first, then every other active user. A user outside the group is
 *  added to it (as an Analyst) by the server when the task is assigned. */
interface AssignOpt { user_id: number; username: string; label: string }
function useAssignable(gid: number, members: { user_id: number; username: string; role?: string }[] | undefined, enabled: boolean): AssignOpt[] {
  const users = useQuery({
    queryKey: ['ws', 'assignable', gid], enabled: enabled && gid > 0, staleTime: 60_000,
    queryFn: () => get<{ items: { user_id: number; username: string; member?: boolean }[] }>(`/users${qs({ limit: 500, group_id: gid })}`),
  })
  const inGroup = new Set((members ?? []).map((m) => m.user_id))
  const own: AssignOpt[] = (members ?? []).map((m) => ({ user_id: m.user_id, username: m.username, label: `${m.username}${m.role === 'Admin' ? ' (admin)' : ''}` }))
  const rest: AssignOpt[] = (users.data?.items ?? []).filter((u) => !inGroup.has(u.user_id)).map((u) => ({ user_id: u.user_id, username: u.username, label: `${u.username} (not in group: will be added)` }))
  return [...own, ...rest.sort((x, y) => x.username.localeCompare(y.username))]
}

const COL_TONE: Record<TStatus, string> = { todo: 'border-t-gray-400', doing: 'border-t-blue-500', blocked: 'border-t-amber-500', review: 'border-t-purple-500', done: 'border-t-green-500' }
const PRIO_EDGE: Record<string, string> = { urgent: 'border-s-red-500', high: 'border-s-orange-400', med: 'border-s-sky-400', low: 'border-s-gray-300' }
const Avatar = ({ name }: { name: string }) => <span className="inline-flex h-5 w-5 items-center justify-center rounded-full bg-gradient-primary text-[10px] font-bold text-white" title={name}>{name.charAt(0).toUpperCase()}</span>
const WORKER_STATUSES: TStatus[] = ['todo', 'doing', 'blocked']   // what an assignee may set; finishing = submit a result, an Admin approves
const overdue = (t: Task) => !!t.due_date && t.status !== 'done' && t.due_date < new Date().toISOString().slice(0, 10)

function TaskCard({ t, onOpen, canMove, options, onMove, menu }: { t: Task; onOpen: () => void; canMove: boolean; options: readonly TStatus[]; onMove: (s: TStatus) => void; menu: () => (CtxItem | false)[] }) {
  return (
    <div {...ctxMenu(menu)} draggable={canMove} onDragStart={(e) => e.dataTransfer.setData('text/task', String(t.id))} className={`hover-pop rounded-lg border border-s-4 border-border bg-surface p-2.5 text-sm shadow-card ${PRIO_EDGE[t.priority] ?? ""}`}>
      <button className="w-full text-start font-semibold hover:underline" onClick={onOpen}>{t.title}</button>
      <div className="mt-1 flex flex-wrap items-center gap-1 text-[11px] text-gray-500">
        <PriorityBadge p={t.priority} />
        {t.assignee_name ? <span className="inline-flex items-center gap-1"><Avatar name={t.assignee_name} />{t.assignee_name}</span> : <span>unassigned</span>}
        {t.due_date && <span className={`inline-flex items-center gap-0.5 ${overdue(t) ? 'font-bold text-danger' : ''}`}><CalendarDays className="h-3 w-3" />{t.due_date}</span>}
        {!!t.comment_count && <span className="inline-flex items-center gap-0.5"><MessageSquare className="h-3 w-3" />{t.comment_count}</span>}
      </div>
      {canMove && <select className="mt-1 h-7 w-full rounded border border-input bg-surface px-1 text-[11px]" aria-label="Move to" value={t.status} onChange={(e) => onMove(e.target.value as TStatus)}>{options.map((s) => <option key={s} value={s}>{STATUS_LABEL[s]}</option>)}</select>}
      {t.status === 'review' && <div className="mt-1 rounded bg-purple-50 px-1.5 py-0.5 text-[11px] font-semibold text-purple-800">Result submitted: waiting for an Admin</div>}
    </div>
  )
}

/** Pick what you produced (a scenario or one of its runs) to attach to the result: no ids to type. */
function EvidencePicker({ value, onChange, gid }: { value: Evidence[]; onChange: (v: Evidence[]) => void; gid: number }) {
  const [sid, setSid] = useState('')
  const scn = useQuery({ queryKey: ['ws', 'ev-scenarios'], queryFn: () => apiFetch<{ scenarios: { id: number; name: string }[] }>('/api/scenarios'), retry: false, staleTime: 60000 })
  const runs = useQuery({ queryKey: ['ws', 'ev-runs', sid], enabled: !!sid, queryFn: () => apiFetch<{ runs: { id: string; name?: string; started_at?: string; status: string; verdict?: { state?: string } }[] }>(`/api/scenarios/${sid}/runs`), retry: false })
  const name = scn.data?.scenarios.find((x) => String(x.id) === sid)?.name ?? sid
  const items = useQuery({ queryKey: ['ws', 'ev-items', gid], queryFn: () => apiFetch<{ items: { id: number; title: string; kind: string; filename?: string | null }[] }>(`/api/workspace/groups/${gid}/items?limit=50`), retry: false, staleTime: 30000 })
  const cmp = useQuery({ queryKey: ['ws', 'ev-cmp'], queryFn: () => apiFetch<{ recent_runs: { id: number; name: string | null; project: string; status: string; finished_at: string | null }[] }>('/api/dbcompare/overview'), retry: false, staleTime: 30000 })
  const add = (e: Evidence) => value.some((x) => x.type === e.type && x.ref === e.ref) || value.length >= 10 ? undefined : onChange([...value, e])
  return (
    <div className="mt-2 space-y-1.5">
      <div className="flex flex-wrap items-center gap-1.5 text-xs">
        <span className="font-semibold text-gray-600">Attach:</span>
        <select className={SELECT} aria-label="Scenario" value={sid} onChange={(e) => setSid(e.target.value)}><option value="">a scenario or run…</option>{scn.data?.scenarios.map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}</select>
        {sid && <Button size="sm" variant="outline" onClick={() => add({ type: 'scenario', ref: sid, label: name })}>the scenario</Button>}
        {sid && <select className={SELECT} aria-label="Run" value="" onChange={(e) => { const r = runs.data?.runs.find((x) => x.id === e.target.value); if (r) add({ type: 'run', ref: r.id, label: `${name}: ${r.name || String(r.started_at ?? '').slice(0, 16).replace('T', ' ')}` }) }}>
          <option value="">{runs.isLoading ? 'loading runs…' : 'one of its runs…'}</option>{runs.data?.runs.filter((r) => r.status === 'done').map((r) => <option key={r.id} value={r.id}>{String(r.started_at ?? '').slice(0, 16).replace('T', ' ')} · {r.name || r.verdict?.state || 'run'}</option>)}
        </select>}
        {(items.data?.items.length ?? 0) > 0 && <select className={SELECT} aria-label="Shared asset" value="" onChange={(e) => { const it = items.data?.items.find((x) => String(x.id) === e.target.value); if (it) add({ type: 'asset', ref: String(it.id), label: it.title }) }}>
          <option value="">a shared asset…</option>{items.data?.items.map((it) => <option key={it.id} value={it.id}>{it.title} ({it.kind.replace('_', ' ')})</option>)}
        </select>}
        {(cmp.data?.recent_runs.length ?? 0) > 0 && <select className={SELECT} aria-label="Comparison run" value="" onChange={(e) => { const r = cmp.data?.recent_runs.find((x) => String(x.id) === e.target.value); if (r) add({ type: 'comparison', ref: String(r.id), label: `${r.project}: ${r.name || `run #${r.id}`}` }) }}>
          <option value="">a comparison run…</option>{cmp.data?.recent_runs.map((r) => <option key={r.id} value={r.id}>{r.project} · {r.name || `run #${r.id}`} · {r.status}</option>)}
        </select>}
      </div>
      {value.length > 0 && <div className="flex flex-wrap gap-1">{value.map((e, i) => <span key={i} className="inline-flex items-center gap-1 rounded-full bg-muted px-2 py-0.5 text-[11px]">{e.type}: {e.label || e.ref}<button type="button" aria-label="Remove" className="text-gray-400 hover:text-danger" onClick={() => onChange(value.filter((_, j) => j !== i))}>×</button></span>)}</div>}
    </div>
  )
}

function TaskDialog({ id, groups, status, onClose }: { id: number; groups: Group[]; status?: Status; onClose: () => void }) {
  const inv = useInvalidateWs()
  const poll = useTabPoll(30000)
  const q = useQuery({ queryKey: ['ws', 'task', id], queryFn: () => get<Task>(`/tasks/${id}`), refetchInterval: poll })
  const t = q.data
  const g = useGroupDetail(t?.group_id).data
  const [d, setD] = useState({ title: '', description: '', due: '' })
  const [text, setText] = useState('')
  const [result, setResult] = useState('')
  const [ev, setEv] = useState<Evidence[]>([])
  const [reviewNote, setReviewNote] = useState('')
  useEffect(() => { if (t) setD({ title: t.title, description: t.description, due: t.due_date ?? '' }) }, [t?.id, t?.updated_at]) // eslint-disable-line react-hooks/exhaustive-deps
  const role = t?.my_role
  const isAdmin = can(role, 'admin')
  const isAssignee = !!t && t.assignee_id === status?.user_id
  const editable = !!t && isAdmin                                   // only Admins edit what a task asks for
  const open = !!t && t.status !== 'done'
  const patch = useMutation({ mutationFn: (b: Record<string, unknown>) => send('PATCH', `/tasks/${id}`, b), onSuccess: inv, onError: (e) => toast.error((e as Error).message) })
  const submit = useMutation({ mutationFn: () => send('POST', `/tasks/${id}/submit`, { note: result.trim(), evidence: ev }), onSuccess: () => { toast.success('Result submitted: the Admin will review it'); setResult(''); setEv([]); inv() }, onError: (e) => toast.error((e as Error).message) })
  const review = useMutation({ mutationFn: (decision: 'approve' | 'changes') => send('POST', `/tasks/${id}/review`, { decision, note: reviewNote.trim() }), onSuccess: () => { setReviewNote(''); inv() }, onError: (e) => toast.error((e as Error).message) })
  const comment = useMutation({ mutationFn: () => send('POST', `/tasks/${id}/comments`, { body: text.trim() }), onSuccess: () => { setText(''); inv() }, onError: (e) => toast.error((e as Error).message) })
  const del = useMutation({ mutationFn: () => send('DELETE', `/tasks/${id}`), onSuccess: () => { onClose(); inv() }, onError: (e) => toast.error((e as Error).message) })
  const names = g?.members?.map((m) => m.username) ?? []
  const assignable = useAssignable(t?.group_id ?? 0, g?.members, editable)
  const comments: Comment[] = t?.comments?.items ?? []
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="max-h-[90vh] max-w-2xl overflow-y-auto">
        <DialogHeader><DialogTitle>{t ? `Task #${t.id}` : 'Task'}</DialogTitle></DialogHeader>
        <DialogDescription className="sr-only">Task details, evidence and comments</DialogDescription>
        {!t ? <Empty>{q.isError ? (q.error as Error).message : 'Loading…'}</Empty> : (
          <div className="space-y-3 text-sm">
            <Input disabled={!editable} maxLength={200} value={d.title} onChange={(e) => setD({ ...d, title: e.target.value })} onBlur={() => d.title.trim() && d.title !== t.title && patch.mutate({ title: d.title.trim() })} aria-label="Title" />
            <textarea disabled={!editable} rows={3} maxLength={5000} value={d.description} placeholder="Description" onChange={(e) => setD({ ...d, description: e.target.value })} onBlur={() => d.description !== t.description && patch.mutate({ description: d.description })} className="w-full rounded-md border border-input bg-surface px-3 py-2 text-sm disabled:opacity-60" />
            <div className="grid grid-cols-2 gap-2">
              <label className="text-[11px] font-semibold text-gray-500">Status<select disabled={!(isAdmin || (isAssignee && WORKER_STATUSES.includes(t.status)))} className={`${SELECT} mt-0.5 w-full`} value={t.status} onChange={(e) => patch.mutate({ status: e.target.value })}>{(isAdmin ? STATUSES : WORKER_STATUSES.includes(t.status) ? WORKER_STATUSES : [t.status]).map((s) => <option key={s} value={s}>{STATUS_LABEL[s]}</option>)}</select></label>
              <label className="text-[11px] font-semibold text-gray-500">Priority<select disabled={!editable} className={`${SELECT} mt-0.5 w-full`} value={t.priority} onChange={(e) => patch.mutate({ priority: e.target.value })}>{PRIORITIES.map((p) => <option key={p}>{p}</option>)}</select></label>
              <label className="text-[11px] font-semibold text-gray-500">Assignee<select disabled={!editable} className={`${SELECT} mt-0.5 w-full`} value={t.assignee_id ?? ''} onChange={(e) => patch.mutate({ assignee_id: e.target.value ? Number(e.target.value) : null })}><option value="">Unassigned</option>{assignable.map((m) => <option key={m.user_id} value={m.user_id}>{m.label}</option>)}</select></label>
              <label className="text-[11px] font-semibold text-gray-500">Due<Input disabled={!editable} className="mt-0.5 h-9" type="date" value={d.due} onChange={(e) => { setD({ ...d, due: e.target.value }); patch.mutate({ due_date: e.target.value || null }) }} /></label>
            </div>
            <div className="text-[11px] text-gray-500">{groups.find((x) => x.id === t.group_id)?.name} · created by {t.created_by_name} {ago(t.created_at)}</div>
            {t.status === 'review' && (
              <div className="rounded-lg border border-purple-300 bg-purple-50 p-3">
                <div className="text-[11px] font-bold uppercase text-purple-800">Result submitted {t.submitted_at ? ago(t.submitted_at) : ''}</div>
                <p className="mt-1 whitespace-pre-wrap text-sm">{t.result_note}</p>
                {isAdmin ? (
                  <div className="mt-2 space-y-1.5">
                    <Input maxLength={500} value={reviewNote} onChange={(e) => setReviewNote(e.target.value)} placeholder="Note for the assignee (required when asking for changes)" aria-label="Review note" />
                    <div className="flex gap-2">
                      <Button size="sm" variant="success" disabled={review.isPending} onClick={() => review.mutate('approve')}><CheckCircle2 className="h-3.5 w-3.5" /> Approve: mark done</Button>
                      <Button size="sm" variant="outline" disabled={review.isPending || !reviewNote.trim()} onClick={() => review.mutate('changes')}><Undo2 className="h-3.5 w-3.5" /> Ask for changes</Button>
                    </div>
                  </div>
                ) : <p className="mt-1 text-xs text-purple-800">An Admin will approve it or ask for changes; you get a notification.</p>}
              </div>
            )}
            {t.status === 'done' && t.reviewed_by_name && <div className="rounded-lg border border-green-300 bg-green-50 px-3 py-2 text-xs text-green-800">Approved by {t.reviewed_by_name}{t.review_note ? `: ${t.review_note}` : ''}</div>}
            {t.status === 'doing' && t.review_note && <div className="rounded-lg border border-amber-300 bg-amber-50 px-3 py-2 text-xs text-amber-900"><b>Changes requested by {t.reviewed_by_name}:</b> {t.review_note}</div>}
            {open && t.status !== 'review' && (isAssignee || isAdmin) && (
              <div className="rounded-lg border border-border bg-muted/40 p-3">
                <div className="mb-1 text-[11px] font-bold uppercase text-gray-600">Return your result</div>
                <textarea rows={3} maxLength={4000} value={result} onChange={(e) => setResult(e.target.value)} placeholder="What did you find / do? (required)" aria-label="Result note" className="w-full rounded-md border border-input bg-surface px-3 py-2 text-sm" />
                <EvidencePicker value={ev} onChange={setEv} gid={t.group_id} />
                <div className="mt-2 flex items-center gap-2"><Button size="sm" disabled={!result.trim() || submit.isPending} onClick={() => submit.mutate()}><Send className="h-3.5 w-3.5" /> Submit result</Button><span className="text-[11px] text-gray-500">The Admin who assigned the task is notified and approves it.</span></div>
              </div>
            )}
            {t.evidence.length > 0 && <div><div className="mb-1 text-[11px] font-bold uppercase text-gray-500">Evidence</div><div className="flex flex-wrap gap-1">{t.evidence.map((e, i) => <EvidenceChip key={i} e={e} />)}</div></div>}
            <div>
              <div className="mb-1 text-[11px] font-bold uppercase text-gray-500">Comments ({comments.length})</div>
              <div className="space-y-1.5">{comments.map((c) => (
                <div key={c.id} className="rounded-lg bg-muted/60 px-3 py-1.5"><div className="text-[11px] text-gray-500"><span className="font-bold text-gray-800">{c.author_name}</span> {ago(c.created_at)}</div><Body text={c.body} members={names} /></div>
              ))}</div>
              {can(role, 'comment') ? (
                <div className="mt-2 space-y-1"><MentionBox value={text} onChange={setText} members={g?.members ?? []} rows={2} placeholder="Add a comment…" onSubmit={() => text.trim() && comment.mutate()} /><div className="flex justify-end"><Button size="sm" disabled={!text.trim() || comment.isPending} onClick={() => comment.mutate()}>Comment</Button></div></div>
              ) : <Hint className="mt-1" label="Read only">Viewers cannot comment.</Hint>}
            </div>
            {isAdmin && (
              <Button size="sm" variant="danger" onClick={async () => { if (await confirmDialog({ message: `Delete task "${t.title}"?`, destructive: true, confirmLabel: 'Delete' })) del.mutate() }}><Trash2 className="h-3.5 w-3.5" /> Delete task</Button>
            )}
          </div>
        )}
      </DialogContent>
    </Dialog>
  )
}

export function TasksPane({ groups, gid, status, focus }: { groups: Group[]; gid: number | null; status?: Status; focus: Focus }) {
  const inv = useInvalidateWs()
  const poll = useTabPoll(30000)
  const [view, setView] = useState<'board' | 'list'>('board')
  const [asg, setAsg] = useState('')
  const [pr, setPr] = useState<'' | Priority>('')
  const [find, setFind] = useState('')
  const [open, setOpen] = useState<number | null>(null)
  const [adding, setAdding] = useState(false)
  const [f, setF] = useState({ group: 0, title: '', assignee: '', priority: 'med' as Priority, due: '' })
  useEffect(() => { if (focus?.type === 'task') setOpen(focus.id) }, [focus?.seq]) // eslint-disable-line react-hooks/exhaustive-deps
  const scopeMembers = useGroupDetail(gid).data?.members
  const writable = groups.filter((g) => can(g.my_role, 'admin'))        // only Admins hand out tasks
  const [preset, setPreset] = useState<'all' | 'mine' | 'review'>('all')
  const target = f.group || gid || writable[0]?.id || 0
  const targetMembers = useGroupDetail(target).data?.members
  const targetAssignable = useAssignable(target, targetMembers, writable.some((g) => g.id === target))
  const list = useQuery({
    queryKey: ['ws', 'tasks', gid, asg, pr, find],
    queryFn: () => get<Paged<Task>>(`/tasks${qs({ group_id: gid, assignee_id: asg && asg !== 'none' ? asg : undefined, unassigned: asg === 'none', priority: pr, q: find, limit: 200 })}`),
    refetchInterval: poll,
  })
  const allTasks = list.data?.items ?? []
  const tasks = preset === 'mine' ? allTasks.filter((t) => t.assignee_id === status?.user_id) : preset === 'review' ? allTasks.filter((t) => t.status === 'review' && can(groups.find((g) => g.id === t.group_id)?.my_role, 'admin')) : allTasks
  const toReview = allTasks.filter((t) => t.status === 'review' && can(groups.find((g) => g.id === t.group_id)?.my_role, 'admin')).length
  const roleOf = (t: Task) => groups.find((g) => g.id === t.group_id)?.my_role
  const isAdminOf = (t: Task) => can(roleOf(t), 'admin')
  const canMove = (t: Task) => isAdminOf(t) || (t.assignee_id === status?.user_id && WORKER_STATUSES.includes(t.status))
  const optionsFor = (t: Task): readonly TStatus[] => (isAdminOf(t) ? STATUSES : WORKER_STATUSES)
  const move = useMutation({ mutationFn: (v: { id: number; status: TStatus }) => send('PATCH', `/tasks/${v.id}`, { status: v.status }), onSuccess: inv, onError: (e) => toast.error((e as Error).message) })
  const delTask = useMutation({ mutationFn: (id: number) => send('DELETE', `/tasks/${id}`), onSuccess: () => { toast.success('Task deleted'); inv() }, onError: (e) => toast.error((e as Error).message) })
  const menuFor = (t: Task): (CtxItem | false)[] => [
    { label: 'Open', icon: ListTodo, onSelect: () => setOpen(t.id) },
    ...(canMove(t) ? optionsFor(t).filter((x) => x !== t.status).map((x, i) => ({ label: `Move to ${STATUS_LABEL[x]}`, icon: ArrowRightLeft, separatorBefore: i === 0, onSelect: () => move.mutate({ id: t.id, status: x }) })) : []),
    isAdminOf(t) && { label: 'Delete task', icon: Trash2, danger: true, separatorBefore: true, onSelect: () => void (async () => { if (await confirmDialog({ message: `Delete task "${t.title}"?`, destructive: true, confirmLabel: 'Delete' })) delTask.mutate(t.id) })() },
  ]
  const create = useMutation({
    mutationFn: () => send<Task>('POST', `/groups/${target}/tasks`, { title: f.title.trim(), assignee_id: Number(f.assignee), priority: f.priority, due_date: f.due || undefined, evidence: [] as Evidence[] }),
    onSuccess: () => { setAdding(false); setF({ ...f, title: '', assignee: '', due: '' }); inv() },
    onError: (e) => toast.error((e as Error).message),
  })
  const drop = (s: TStatus) => (e: React.DragEvent) => {
    e.preventDefault()
    const id = Number(e.dataTransfer.getData('text/task'))
    const t = tasks.find((x) => x.id === id)
    if (t && t.status !== s && canMove(t) && optionsFor(t).includes(s)) move.mutate({ id, status: s })
  }

  return (
    <div className="space-y-4">
      <Card><CardContent>
        <div className="flex flex-wrap items-center gap-2">
          <SectionPill color="amber" className="mb-0">Tasks</SectionPill>
          <Input className="h-9 w-44" placeholder="Search tasks" maxLength={100} value={find} onChange={(e) => setFind(e.target.value)} />
          <select className={SELECT} value={asg} onChange={(e) => setAsg(e.target.value)} aria-label="Assignee">
            <option value="">Anyone</option>{status && <option value={status.user_id}>Me</option>}<option value="none">Unassigned</option>
            {scopeMembers?.filter((m) => m.user_id !== status?.user_id).map((m) => <option key={m.user_id} value={m.user_id}>{m.username}</option>)}
          </select>
          <select className={SELECT} value={pr} onChange={(e) => setPr(e.target.value as '' | Priority)} aria-label="Priority"><option value="">Any priority</option>{PRIORITIES.map((p) => <option key={p}>{p}</option>)}</select>
          <div className="ms-auto flex gap-1">
            <Button size="sm" variant={view === 'board' ? 'default' : 'outline'} onClick={() => setView('board')}><LayoutGrid className="h-3.5 w-3.5" /> Board</Button>
            <Button size="sm" variant={view === 'list' ? 'default' : 'outline'} onClick={() => setView('list')}><List className="h-3.5 w-3.5" /> List</Button>
            {writable.length > 0 && <Button size="sm" onClick={() => setAdding((a) => !a)}><Plus className="h-3.5 w-3.5" /> Assign a task</Button>}
          </div>
        </div>
        <div className="mt-3 flex flex-wrap items-center gap-1.5 text-xs">
          {(['all', 'mine', 'review'] as const).map((k) => (
            <button key={k} type="button" onClick={() => setPreset(k)} className={`rounded-full px-3 py-1 font-semibold ${preset === k ? 'bg-gradient-primary text-white' : 'bg-muted text-gray-700 hover:bg-muted/70'}`}>
              {k === 'all' ? 'All tasks' : k === 'mine' ? 'Assigned to me' : 'Waiting for my review'}{k === 'review' && toReview > 0 ? ` (${toReview})` : ''}
            </button>
          ))}
          <span className="ms-2 text-gray-500">{writable.length > 0 ? 'You are an Admin: you assign tasks and approve the results.' : 'Admins assign tasks to you; work them here and return the result.'}</span>
        </div>
        {adding && (
          <div className="mt-3 flex flex-wrap items-center gap-2 border-t border-border pt-3 text-sm">
            <select className={SELECT} value={target} onChange={(e) => setF({ ...f, group: Number(e.target.value), assignee: '' })} aria-label="Group">{writable.map((g) => <option key={g.id} value={g.id}>{g.name}</option>)}</select>
            <Input className="h-9 min-w-[14rem] flex-1" maxLength={200} placeholder="What needs doing?" value={f.title} onChange={(e) => setF({ ...f, title: e.target.value })} onKeyDown={(e) => e.key === 'Enter' && f.title.trim() && f.assignee && create.mutate()} />
            <select className={SELECT} value={f.assignee} onChange={(e) => setF({ ...f, assignee: e.target.value })} aria-label="Assign to"><option value="">Assign to…</option>{targetAssignable.map((m) => <option key={m.user_id} value={m.user_id}>{m.label}</option>)}</select>
            <select className={SELECT} value={f.priority} onChange={(e) => setF({ ...f, priority: e.target.value as Priority })} aria-label="Priority">{PRIORITIES.map((p) => <option key={p}>{p}</option>)}</select>
            <Input className="h-9 w-40" type="date" value={f.due} onChange={(e) => setF({ ...f, due: e.target.value })} aria-label="Due date" />
            <Button size="sm" disabled={!f.title.trim() || !f.assignee || create.isPending} onClick={() => create.mutate()}>Assign task</Button>
          </div>
        )}
      </CardContent></Card>

      {list.isError && <Card><CardContent><Empty>{(list.error as Error).message}</Empty></CardContent></Card>}
      {view === 'board' ? (
        <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-5">
          {STATUSES.map((s) => {
            const col = tasks.filter((t) => t.status === s)
            return (
              <div key={s} onDragOver={(e) => e.preventDefault()} onDrop={drop(s)} className={`min-h-[8rem] rounded-xl border border-border border-t-4 bg-muted/40 p-2 ${COL_TONE[s]}`}>
                <div className="mb-2 flex items-center justify-between px-1 text-xs font-bold uppercase tracking-wide text-gray-600"><span>{STATUS_LABEL[s]}</span><span className="num rounded-full bg-surface px-2 py-0.5 shadow-sm">{col.length}</span></div>
                <div className="space-y-2">{col.map((t) => <TaskCard key={t.id} t={t} menu={() => menuFor(t)} onOpen={() => setOpen(t.id)} canMove={canMove(t)} options={optionsFor(t)} onMove={(st) => move.mutate({ id: t.id, status: st })} />)}</div>
                {col.length === 0 && <p className="py-4 text-center text-xs text-gray-400">Nothing here</p>}
              </div>
            )
          })}
        </div>
      ) : (
        <Card><CardContent className="overflow-x-auto">
          {list.data && tasks.length === 0 && <Empty>No tasks match.</Empty>}
          <table className="w-full text-sm">
            <thead><tr className="text-start text-[11px] uppercase text-gray-500"><th className="py-1">Task</th><th>Status</th><th>Priority</th><th>Assignee</th><th>Due</th>{!gid && <th>Group</th>}</tr></thead>
            <tbody>{tasks.map((t) => (
              <tr key={t.id} className="border-t border-border" {...ctxMenu(() => menuFor(t))}>
                <td className="py-1.5"><button className="text-start font-semibold hover:underline" onClick={() => setOpen(t.id)}>{t.title}</button></td>
                <td>{STATUS_LABEL[t.status]}</td><td><PriorityBadge p={t.priority} /></td><td>{t.assignee_name ?? <span className="text-gray-400">—</span>}</td>
                <td className={overdue(t) ? 'font-bold text-danger' : ''}>{t.due_date ?? ''}</td>{!gid && <td className="text-xs text-gray-500">{t.group_name}</td>}
              </tr>
            ))}</tbody>
          </table>
        </CardContent></Card>
      )}
      {open !== null && <TaskDialog id={open} groups={groups} status={status} onClose={() => setOpen(null)} />}
    </div>
  )
}
