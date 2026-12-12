import { useEffect, useMemo, useState } from 'react'
import { useMutation, useQuery } from '@tanstack/react-query'
import { useTabPoll } from '@/lib/tabActive'
import { toast } from 'sonner'
import { CheckCircle2, CornerDownRight, MessageSquarePlus, RotateCcw, Search, Trash2 } from 'lucide-react'
import { Card, CardContent, SectionPill } from '@/components/ui/card'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Badge } from '@/components/ui/badge'
import { confirmDialog } from '@/store/confirm'
import { THREAD_TARGETS, threadTarget } from '@/app/registry'
import { SELECT, ago, can, get, qs, send, useGroupDetail, type Comment, type Focus, type Group, type Paged, type Status, type Thread } from './api'
import { Body, Empty, MentionBox, TargetChip, useInvalidateWs } from './shared'
import { Hint } from '@/components/ui/hint'
import { ctxMenu } from '@/components/ui/context-menu'

function Composer({ gid, onSend, pending, parent, onCancel }: { gid: number; onSend: (body: string) => void; pending: boolean; parent?: string; onCancel?: () => void }) {
  const [text, setText] = useState('')
  const members = useGroupDetail(gid).data?.members ?? []
  const submit = () => { if (text.trim() && !pending) { onSend(text.trim()); setText('') } }
  return (
    <div className="space-y-1">
      {parent && <div className="text-[11px] text-gray-500">Replying to {parent} <button className="underline" onClick={onCancel}>cancel</button></div>}
      <MentionBox value={text} onChange={setText} members={members} placeholder="Write a comment…" onSubmit={submit} rows={2} />
      <div className="flex justify-end"><Button size="sm" disabled={!text.trim() || pending} onClick={submit}>Comment</Button></div>
    </div>
  )
}

function ThreadView({ id, groups, status, onGone }: { id: number; groups: Group[]; status?: Status; onGone: () => void }) {
  const inv = useInvalidateWs()
  const poll = useTabPoll(30000)
  const q = useQuery({ queryKey: ['ws', 'thread', id], queryFn: () => get<Thread>(`/threads/${id}?limit=200`), refetchInterval: poll })
  const [reply, setReply] = useState<Comment | null>(null)
  const t = q.data
  const members = useGroupDetail(t?.group_id).data?.members?.map((m) => m.username) ?? []
  const role = t?.my_role
  const mutate = (method: 'POST' | 'DELETE', path: string, body?: unknown) => send(method, path, body)
  const act = useMutation({ mutationFn: (v: { m: 'POST' | 'DELETE'; p: string; b?: unknown }) => mutate(v.m, v.p, v.b), onSuccess: inv, onError: (e) => toast.error((e as Error).message) })
  const del = useMutation({ mutationFn: () => send('DELETE', `/threads/${id}`), onSuccess: () => { onGone(); inv() }, onError: (e) => toast.error((e as Error).message) })
  const comments = t?.comments?.items ?? []
  const roots = comments.filter((c) => !c.parent_id || !comments.some((x) => x.id === c.parent_id))
  const kids = (c: Comment) => comments.filter((x) => x.parent_id === c.id)
  if (q.isError) return <Card><CardContent><Empty>{(q.error as Error).message}</Empty></CardContent></Card>
  if (!t) return <Card><CardContent><Empty>Loading…</Empty></CardContent></Card>
  const mod = can(role, 'manage') || t.created_by === status?.user_id
  const renderC = (c: Comment, depth: number): React.ReactNode => (
    <div key={c.id} className={depth ? 'ms-6 border-s-2 border-border ps-3' : ''}>
      <div className="rounded-lg bg-muted/60 px-3 py-2">
        <div className="mb-0.5 flex items-center gap-2 text-[11px] text-gray-500"><span className="font-bold text-gray-800">{c.author_name}</span>{ago(c.created_at)}
          <span className="ms-auto flex gap-2">
            {can(role, 'comment') && depth === 0 && <button className="inline-flex items-center gap-0.5 hover:text-gray-900" onClick={() => setReply(c)}><CornerDownRight className="h-3 w-3" />Reply</button>}
            {(c.author_id === status?.user_id || can(role, 'manage')) && can(role, 'comment') && <button aria-label="Delete comment" className="hover:text-danger" onClick={async () => { if (await confirmDialog({ message: 'Delete this comment?', destructive: true, confirmLabel: 'Delete' })) act.mutate({ m: 'DELETE', p: `/comments/${c.id}` }) }}><Trash2 className="h-3 w-3" /></button>}
          </span>
        </div>
        <Body text={c.body} members={c.mentions.map((m) => m.username).concat(members)} />
      </div>
      {kids(c).map((k) => renderC(k, depth + 1))}
    </div>
  )
  return (
    <Card><CardContent>
      <div className="flex flex-wrap items-center gap-2">
        <h3 className="text-base font-extrabold">{t.title}</h3>
        <Badge variant={t.status === 'open' ? 'info' : 'success'}>{t.status}</Badge>
        <TargetChip t={t} />
        <span className="ms-auto flex gap-1">
          {mod && can(role, 'comment') && (t.status === 'open'
            ? <Button size="sm" variant="outline" onClick={() => act.mutate({ m: 'POST', p: `/threads/${id}/resolve` })}><CheckCircle2 className="h-3.5 w-3.5" /> Resolve</Button>
            : <Button size="sm" variant="outline" onClick={() => act.mutate({ m: 'POST', p: `/threads/${id}/reopen` })}><RotateCcw className="h-3.5 w-3.5" /> Reopen</Button>)}
          {mod && can(role, 'comment') && <Button size="sm" variant="ghost" aria-label="Delete discussion" onClick={async () => { if (await confirmDialog({ message: `Delete discussion "${t.title}" and its comments?`, destructive: true, confirmLabel: 'Delete' })) del.mutate() }}><Trash2 className="h-3.5 w-3.5 text-danger" /></Button>}
        </span>
      </div>
      <div className="mb-3 text-[11px] text-gray-500">{t.group_name ?? groups.find((g) => g.id === t.group_id)?.name} · opened by {t.created_by_name} {ago(t.created_at)}{t.resolved_by_name && t.status === 'resolved' ? ` · resolved by ${t.resolved_by_name}` : ''}</div>
      <div className="space-y-2">
        {roots.length === 0 && <Empty>No comments yet.</Empty>}
        {roots.map((c) => renderC(c, 0))}
      </div>
      <div className="mt-3 border-t border-border pt-3">
        {can(role, 'comment')
          ? <Composer gid={t.group_id} pending={act.isPending} parent={reply?.author_name} onCancel={() => setReply(null)} onSend={(body) => { act.mutate({ m: 'POST', p: `/threads/${id}/comments`, b: { body, parent_id: reply?.id } }); setReply(null) }} />
          : <Hint label="Read only">Viewers can read discussions but not comment.</Hint>}
      </div>
    </CardContent></Card>
  )
}

export function DiscussionsPane({ groups, gid, status, focus }: { groups: Group[]; gid: number | null; status?: Status; focus: Focus }) {
  const inv = useInvalidateWs()
  const poll = useTabPoll(30000)
  const [sel, setSel] = useState<number | null>(null)
  const [st, setSt] = useState('')
  const [tt, setTt] = useState('')
  const [find, setFind] = useState('')
  const [adding, setAdding] = useState(false)
  const [f, setF] = useState({ group: 0, title: '', target_type: 'generic', target_ref: '', from: '', to: '', body: '' })
  useEffect(() => { if (focus?.type === 'thread') setSel(focus.id) }, [focus?.seq]) // eslint-disable-line react-hooks/exhaustive-deps
  const list = useQuery({ queryKey: ['ws', 'threads', gid, st, tt, find], queryFn: () => get<Paged<Thread>>(`/threads${qs({ group_id: gid, status: st, target_type: tt, q: find, limit: 100 })}`), refetchInterval: poll })
  const writable = groups.filter((g) => can(g.my_role, 'comment'))
  const target = f.group || gid || writable[0]?.id || 0
  const members = useGroupDetail(target).data?.members ?? []
  const TARGETS = [...THREAD_TARGETS.keys()]
  const range = f.target_type === 'time_range'
  const valid = f.title.trim() && (f.target_type === 'generic' || f.target_ref.trim()) && (!range || (f.from !== '' && f.to !== '' && Number(f.from) <= Number(f.to)))
  const create = useMutation({
    mutationFn: () => send<Thread>('POST', `/groups/${target}/threads`, { title: f.title.trim(), target_type: f.target_type, target_ref: f.target_ref.trim() || undefined, t_from_s: range ? Number(f.from) : undefined, t_to_s: range ? Number(f.to) : undefined, body: f.body.trim() }),
    onSuccess: (t) => { setAdding(false); setF({ ...f, title: '', body: '', target_ref: '', from: '', to: '' }); setSel(t.id); inv() },
    onError: (e) => toast.error((e as Error).message),
  })
  const quick = useMutation({ mutationFn: (v: { p: string; del?: boolean }) => send(v.del ? 'DELETE' : 'POST', v.p), onSuccess: (_r, v) => { if (v.del) setSel(null); inv() }, onError: (e) => toast.error((e as Error).message) })
  const items = list.data?.items ?? []
  const selected = useMemo(() => (sel !== null ? sel : null), [sel])

  return (
    <div className="grid gap-4 lg:grid-cols-[22rem_1fr]">
      <Card><CardContent>
        <div className="mb-2 flex items-center gap-2">
          <SectionPill color="pink" className="mb-0">Discussions</SectionPill>
          {writable.length > 0 && <Button size="sm" className="ms-auto" onClick={() => setAdding((a) => !a)}><MessageSquarePlus className="h-3.5 w-3.5" /> New</Button>}
        </div>
        {adding && (
          <div className="mb-3 space-y-2 rounded-lg border border-border p-2 text-sm">
            <select className={`${SELECT} w-full`} value={target} onChange={(e) => setF({ ...f, group: Number(e.target.value) })} aria-label="Group">{writable.map((g) => <option key={g.id} value={g.id}>{g.name}</option>)}</select>
            <Input maxLength={200} placeholder="Title" value={f.title} onChange={(e) => setF({ ...f, title: e.target.value })} />
            {TARGETS.length > 1 && <div className="flex gap-1">
              <select className={SELECT} value={f.target_type} onChange={(e) => setF({ ...f, target_type: e.target.value })} aria-label="About">{TARGETS.map((t) => <option key={t} value={t}>{threadTarget(t).label}</option>)}</select>
              {f.target_type !== 'generic' && <Input className="h-9" maxLength={120} placeholder={threadTarget(f.target_type).placeholder ?? 'Id'} value={f.target_ref} onChange={(e) => setF({ ...f, target_ref: e.target.value })} />}
            </div>}
            {range && <div className="flex items-center gap-1"><Input className="h-9" type="number" min={0} step="any" placeholder="from (s)" value={f.from} onChange={(e) => setF({ ...f, from: e.target.value })} /><span>–</span><Input className="h-9" type="number" min={0} step="any" placeholder="to (s)" value={f.to} onChange={(e) => setF({ ...f, to: e.target.value })} /></div>}
            <MentionBox value={f.body} onChange={(v) => setF({ ...f, body: v })} members={members} placeholder="First comment (optional) — use @ to mention" rows={3} />
            <Button size="sm" className="w-full" disabled={!valid || create.isPending} onClick={() => create.mutate()}>Start discussion</Button>
          </div>
        )}
        <div className="mb-2 flex gap-1">
          <div className="relative flex-1"><Search className="pointer-events-none absolute start-2 top-2.5 h-3.5 w-3.5 text-gray-400" /><Input className="h-9 ps-7" placeholder="Search" maxLength={100} value={find} onChange={(e) => setFind(e.target.value)} /></div>
          <select className={SELECT} value={st} onChange={(e) => setSt(e.target.value)} aria-label="Status"><option value="">All</option><option value="open">Open</option><option value="resolved">Resolved</option></select>
          {THREAD_TARGETS.size > 1 && <select className={SELECT} value={tt} onChange={(e) => setTt(e.target.value)} aria-label="Target"><option value="">Any target</option>{[...THREAD_TARGETS.keys()].map((t) => <option key={t} value={t}>{threadTarget(t).label}</option>)}</select>}
        </div>
        {list.isLoading && <Empty>Loading…</Empty>}
        {list.isError && <Empty>{(list.error as Error).message}</Empty>}
        {list.data && items.length === 0 && <Empty>No discussions match.</Empty>}
        <div className="max-h-[60vh] space-y-1 overflow-y-auto">
          {items.map((t) => (
            <button key={t.id} onClick={() => setSel(t.id)} {...ctxMenu(() => {
              const mod = (can(groups.find((g) => g.id === t.group_id)?.my_role, 'manage') || t.created_by === status?.user_id) && can(groups.find((g) => g.id === t.group_id)?.my_role, 'comment')
              return [
                { label: 'Open', icon: MessageSquarePlus, onSelect: () => setSel(t.id) },
                mod && (t.status === 'open' ? { label: 'Resolve', icon: CheckCircle2, onSelect: () => quick.mutate({ p: `/threads/${t.id}/resolve` }) } : { label: 'Reopen', icon: RotateCcw, onSelect: () => quick.mutate({ p: `/threads/${t.id}/reopen` }) }),
                mod && { label: 'Delete discussion', icon: Trash2, danger: true, separatorBefore: true, onSelect: () => void (async () => { if (await confirmDialog({ message: `Delete discussion "${t.title}" and its comments?`, destructive: true, confirmLabel: 'Delete' })) quick.mutate({ p: `/threads/${t.id}`, del: true }) })() },
              ]
            })} className={`w-full rounded-lg border px-3 py-2 text-start text-sm ${selected === t.id ? 'border-indigo-400 bg-indigo-50' : 'border-border bg-surface hover:bg-muted'}`}>
              <div className="flex items-center gap-2"><span className="truncate font-semibold">{t.title}</span><Badge className="ms-auto shrink-0" variant={t.status === 'open' ? 'info' : 'success'}>{t.status}</Badge></div>
              <div className="mt-0.5 flex flex-wrap items-center gap-1"><TargetChip t={t} /><span className="text-[11px] text-gray-500">{t.comment_count} comments · {ago(t.updated_at)}{gid ? '' : ` · ${t.group_name}`}</span></div>
            </button>
          ))}
        </div>
      </CardContent></Card>
      {selected !== null ? <ThreadView key={selected} id={selected} groups={groups} status={status} onGone={() => setSel(null)} /> : <Card><CardContent><Empty>Select a discussion, or start a new one.</Empty></CardContent></Card>}
    </div>
  )
}
