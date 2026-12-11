import { Hint } from '@/components/ui/hint'
import { useQuery } from '@tanstack/react-query'
import { useTabPoll } from '@/lib/tabActive'
import { Card, CardContent, SectionPill } from '@/components/ui/card'
import { ago, get, qs, type Activity, type Paged } from './api'
import { Empty, Kpi } from './shared'
import { Button } from '@/components/ui/button'
import { useTeamNav } from '@/store/teamNav'
import { useTeamUi } from '@/lib/teamShare'

const ICON: Record<string, string> = { commented: '💬', thread_opened: '🧵', resolved: '✅', reopened: '↩️', task_created: '🆕', task_updated: '🔧', shared: '🔗', unshared: '⛓️‍💥', member_added: '👤', member_removed: '🚪', member_role: '🎖️', created: '✨', updated: '✏️' }

export function OverviewPane({ gid, onOpen }: { gid: number | null; onOpen: (type: 'thread' | 'task', id: number) => void }) {
  const poll = useTabPoll(30000)
  const ov = useQuery({ queryKey: ['ws', 'overview'], queryFn: () => get<Record<string, any>>('/overview'), refetchInterval: poll })
  const act = useQuery({ queryKey: ['ws', 'activity', gid], queryFn: () => get<Paged<Activity>>(`/activity${qs({ group_id: gid, limit: 50 })}`), refetchInterval: poll })
  const o = ov.data
  const go = useTeamNav((x) => x.setSub)
  const by = (o?.tasks_by_status ?? {}) as Record<string, number>
  return (
    <div className="space-y-4">
      <div className="grid grid-cols-2 gap-3 md:grid-cols-4 xl:grid-cols-7">
        <Kpi label="My groups" value={o?.groups ?? '—'} onClick={() => go('groups')} />
        <Kpi label="My open tasks" value={o?.my_open_tasks ?? '—'} onClick={() => go('tasks')} />
        <Kpi label="Overdue" value={o?.my_overdue_tasks ?? '—'} tone={o?.my_overdue_tasks ? 'text-danger' : undefined} onClick={() => go('tasks')} />
        <Kpi label="Open discussions" value={o?.open_threads ?? '—'} onClick={() => go('discussions')} />
        <Kpi label="Shared items" value={o?.shared_items ?? '—'} onClick={() => go('shared')} />
        <Kpi label="Blocked tasks" value={by.blocked ?? 0} tone={by.blocked ? 'text-warning' : undefined} onClick={() => go('tasks')} />
        <Kpi label="Unread" value={o?.unread ?? '—'} onClick={() => go('inbox')} />
      </div>
      {o && o.groups === 0 && (
        <Card><CardContent className="flex flex-wrap items-center gap-3">
          <div className="min-w-0 flex-1"><div className="font-extrabold">Welcome to your team space</div><p className="flex items-center gap-1 text-sm text-gray-600">Start a group, or message a teammate. <Hint>Start a group for the people you test with, or message a teammate directly. Right-click almost anything for more actions.</Hint></p></div>
          <Button onClick={() => go('groups')}>Create a group</Button>
          <Button variant="outline" onClick={() => useTeamUi.getState().openChat()}>Message someone</Button>
        </CardContent></Card>
      )}
      {o && o.groups > 0 && (
        <div className="flex flex-wrap gap-2" role="group" aria-label="Quick actions">
          <Button size="sm" onClick={() => go('discussions')}>Start a discussion</Button>
          <Button size="sm" variant="outline" onClick={() => go('tasks')}>Hand out a task</Button>
          <Button size="sm" variant="outline" onClick={() => go('shared')}>Share a scenario</Button>
          <Button size="sm" variant="outline" onClick={() => go('library')}>Upload a file</Button>
          <Button size="sm" variant="outline" onClick={() => go('chat')}>Open chat</Button>
        </div>
      )}
      <Card><CardContent>
        <SectionPill color="indigo">Recent activity{gid ? '' : ' in all my groups'}</SectionPill>
        {act.isLoading && <Empty>Loading…</Empty>}
        {act.isError && <Empty>Could not load activity: {(act.error as Error).message}</Empty>}
        {act.data && act.data.items.length === 0 && <Empty>Nothing yet. Open a discussion, create a task or share an item to get started.</Empty>}
        <ul className="divide-y divide-border">
          {act.data?.items.map((a) => {
            const link = a.ref_type === 'thread' || a.ref_type === 'task' ? a.ref_type : null
            return (
              <li key={a.id} className="flex items-start gap-3 py-2 text-sm">
                <span aria-hidden className="w-5 text-center">{ICON[a.verb] ?? '•'}</span>
                <div className="min-w-0 flex-1">
                  {link && a.ref_id ? <button className="text-start hover:underline" onClick={() => onOpen(link, a.ref_id!)}>{a.summary}</button> : <span>{a.summary}</span>}
                  <div className="text-[11px] text-gray-500">{a.group_name} · {ago(a.created_at)}</div>
                </div>
              </li>
            )
          })}
        </ul>
      </CardContent></Card>
    </div>
  )
}
