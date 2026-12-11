import { useState } from 'react'
import { useMutation, useQuery } from '@tanstack/react-query'
import { useTabPoll } from '@/lib/tabActive'
import { toast } from 'sonner'
import { AtSign, Bell, CheckCheck, FileText, Link2, ListTodo, MessageSquare } from 'lucide-react'
import { Card, CardContent, SectionPill } from '@/components/ui/card'
import { Button } from '@/components/ui/button'
import { ago, get, qs, send, type Notification, type Paged } from './api'
import { Empty, useInvalidateWs } from './shared'
import { ctxMenu } from '@/components/ui/context-menu'

const ICON: Record<string, typeof Bell> = { mention: AtSign, assignment: ListTodo, share: Link2, comment: MessageSquare }

export function NotificationsPane({ onOpen }: { onOpen: (type: 'thread' | 'task', id: number) => void }) {
  const inv = useInvalidateWs()
  const poll = useTabPoll(30000)
  const [unreadOnly, setUnreadOnly] = useState(false)
  const q = useQuery({ queryKey: ['ws', 'notifications', unreadOnly], queryFn: () => get<Paged<Notification> & { unread: number }>(`/notifications${qs({ unread_only: unreadOnly, limit: 100 })}`), refetchInterval: poll })
  const read = useMutation({ mutationFn: (b: { ids?: number[]; all?: boolean }) => send('POST', '/notifications/read', b), onSuccess: inv, onError: (e) => toast.error((e as Error).message) })
  const items = q.data?.items ?? []
  const unread = q.data?.unread ?? 0
  const open = (n: Notification) => {
    if (!n.is_read) read.mutate({ ids: [n.id] })
    if (n.ref_type === 'thread' || n.ref_type === 'task') onOpen(n.ref_type, n.ref_id!)
  }
  return (
    <Card><CardContent>
      <div className="mb-2 flex flex-wrap items-center gap-2">
        <SectionPill color="blue" className="mb-0">Inbox{unread ? ` (${unread} unread)` : ''}</SectionPill>
        <label className="ms-auto flex items-center gap-1 text-xs"><input type="checkbox" checked={unreadOnly} onChange={(e) => setUnreadOnly(e.target.checked)} /> Unread only</label>
        <Button size="sm" variant="outline" disabled={!unread || read.isPending} onClick={() => read.mutate({ all: true })}><CheckCheck className="h-3.5 w-3.5" /> Mark all read</Button>
      </div>
      {q.isLoading && <Empty>Loading…</Empty>}
      {q.isError && <Empty>{(q.error as Error).message}</Empty>}
      {q.data && items.length === 0 && <Empty>{unreadOnly ? 'You are all caught up.' : 'No notifications yet. Mentions, assignments, shares and replies show up here.'}</Empty>}
      <ul className="divide-y divide-border">
        {items.map((n) => {
          const Icon = ICON[n.kind] ?? FileText
          return (
            <li key={n.id} {...ctxMenu(() => [
              (n.ref_type === 'thread' || n.ref_type === 'task') && { label: 'Open', icon: Icon, onSelect: () => open(n) },
              !n.is_read && { label: 'Mark as read', icon: CheckCheck, onSelect: () => read.mutate({ ids: [n.id] }) },
              { label: 'Mark all as read', icon: CheckCheck, disabled: !unread, separatorBefore: true, onSelect: () => read.mutate({ all: true }) },
            ])}>
              <button onClick={() => open(n)} className={`flex w-full items-start gap-3 px-1 py-2.5 text-start text-sm hover:bg-muted ${n.is_read ? 'text-gray-600' : 'font-semibold text-gray-900'}`}>
                <span role="img" className={`mt-1.5 h-2 w-2 shrink-0 rounded-full ${n.is_read ? 'bg-transparent' : 'bg-primary'}`} aria-label={n.is_read ? 'read' : 'unread'} />
                <Icon className="mt-0.5 h-4 w-4 shrink-0 text-gray-400" />
                <span className="min-w-0 flex-1"><span className="block">{n.text}</span><span className="text-[11px] font-normal text-gray-500">{ago(n.created_at)}</span></span>
              </button>
            </li>
          )
        })}
      </ul>
    </CardContent></Card>
  )
}
