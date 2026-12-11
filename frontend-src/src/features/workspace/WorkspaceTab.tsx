import { useEffect, useState } from 'react'
import { SubTabs } from '@/components/ui/SubTabs'
import { useTeamNav, type TeamSub } from '@/store/teamNav'
import { useQuery } from '@tanstack/react-query'
import { Bell, Users, LayoutDashboard, MessagesSquare, FolderGit2, Share2, Library, MessageSquareText, ListChecks, HardDrive, UserCircle2, DatabaseBackup } from 'lucide-react'
import { PageHero } from '@/components/ui/PageHero'
import { cn } from '@/lib/utils'
import { SELECT, get, useWsUnread, type Focus, type Group, type Paged, type Status } from './api'
import { OverviewPane } from './OverviewPane'
import { GroupsPane } from './GroupsPane'
import { SharesPane } from './SharesPane'
import { DiscussionsPane } from './DiscussionsPane'
import { TasksPane } from './TasksPane'
import { NotificationsPane } from './NotificationsPane'
import { LibraryPane } from './LibraryPane'
import { ChatBubble } from '@/components/team/ChatBubble'
import { useAuthStore } from '@/store/auth'
import { ProfilePane } from './ProfilePane'
import { BackupPane } from './BackupPane'
import { StoragePane } from './StoragePane'

type Sub = TeamSub
// Eight top-level sections. "Shared items" lives inside Library, and Storage / Backup inside "Me & settings"
// (the old sub ids still work, so links and the avatar menu keep landing in the right place).
const SUBS: [Sub, string, typeof Bell][] = [['overview', 'Overview', LayoutDashboard], ['chat', 'Chat', MessagesSquare], ['groups', 'Groups & members', Users], ['library', 'Library', Library], ['discussions', 'Discussions', MessageSquareText], ['tasks', 'Tasks', ListChecks], ['inbox', 'Notifications', Bell], ['profile', 'Me & settings', UserCircle2]]
const TOP: Partial<Record<Sub, Sub>> = { shared: 'library', storage: 'profile', backup: 'profile' }
const LIB_VIEWS: [Sub, string, typeof Bell][] = [['library', 'Files & notes', Library], ['shared', 'Shared references', Share2]]
const ME_VIEWS: [Sub, string, typeof Bell][] = [['profile', 'Profile', UserCircle2], ['storage', 'Storage', HardDrive], ['backup', 'Backup & restore', DatabaseBackup]]

export function WorkspaceTab() {
  const sub = useTeamNav((x) => x.sub)
  const setSub = useTeamNav((x) => x.setSub)
  const [gid, setGid] = useState<number | null>(null)       // null = all my groups
  const [focus, setFocus] = useState<Focus>(null)
  const unread = useWsUnread()
  const userId = useAuthStore((x) => x.userId)
  const status = useQuery({ queryKey: ['ws', 'status'], queryFn: () => get<Status>('/status'), retry: false })
  const groupsQ = useQuery({ queryKey: ['ws', 'groups'], queryFn: () => get<Paged<Group>>('/groups?limit=200') })
  const groups = groupsQ.data?.items ?? []
  // a group you left or that was deleted must not stay selected as the scope
  useEffect(() => { if (gid != null && groupsQ.data && !groups.some((g) => g.id === gid)) setGid(null) }, [gid, groupsQ.data]) // eslint-disable-line react-hooks/exhaustive-deps
  const open = (type: 'thread' | 'task', id: number) => { setFocus({ type, id, seq: Date.now() }); setSub(type === 'thread' ? 'discussions' : 'tasks') }

  return (
    <div className="space-y-4">
      <PageHero compact icon={FolderGit2} title="Team workspace" subtitle="Chat, share files and configs, discuss results and hand out tasks: everything your team does around a test run, in one place."
        actions={<select className={cn(SELECT, 'min-w-[11rem]')} aria-label="Group scope" value={gid ?? ''} onChange={(e) => setGid(e.target.value ? Number(e.target.value) : null)}>
          <option value="">All my groups</option>
          {groups.map((g) => <option key={g.id} value={g.id}>{g.name}</option>)}
        </select>}>
        {status.isError && <p className="mt-2 text-sm text-danger">Team workspace is unavailable: {(status.error as Error).message}. This only means the server could not open its team tables yet; it keeps retrying, so reload in a few seconds.</p>}
      </PageHero>

      <SubTabs id="team" label="Team sections" value={(TOP[sub] ?? sub) as Sub} onChange={setSub}
        tabs={SUBS.map(([id, label, icon]) => ({ id, label, icon, badge: id === 'inbox' && unread > 0 ? <span className="rounded-full bg-danger px-1.5 text-[10px] font-bold leading-4 text-white">{unread > 99 ? '99+' : unread}</span> : undefined }))} />
        <div className="min-w-0 space-y-4">
          {(sub === 'library' || sub === 'shared') && <SubTabs id="teamlib" label="Library views" value={sub as 'library' | 'shared'} onChange={setSub} tabs={LIB_VIEWS.map(([id, label, icon]) => ({ id, label, icon }))} />}
          {(sub === 'profile' || sub === 'storage' || sub === 'backup') && (
            <SubTabs id="teamme" label="Settings views" value={sub as 'profile' | 'storage' | 'backup'} onChange={setSub} vertical tabs={ME_VIEWS.map(([id, label, icon]) => ({ id, label, icon }))}>
              {sub === 'storage' && <StoragePane status={status.data} />}
              {sub === 'profile' && <ProfilePane />}
              {sub === 'backup' && <BackupPane />}
            </SubTabs>
          )}
          {sub === 'overview' && <OverviewPane gid={gid} onOpen={open} />}
          {sub === 'groups' && <GroupsPane groups={groups} status={status.data} gid={gid} setGid={setGid} />}
          {sub === 'shared' && <SharesPane groups={groups} gid={gid} status={status.data} />}
          {sub === 'library' && <LibraryPane groups={groups} gid={gid} status={status.data} />}
          {sub === 'discussions' && <DiscussionsPane groups={groups} gid={gid} status={status.data} focus={focus} />}
          {sub === 'tasks' && <TasksPane groups={groups} gid={gid} status={status.data} focus={focus} />}
          {sub === 'inbox' && <NotificationsPane onOpen={open} />}
          {sub === 'chat' && <ChatBubble variant="full" userId={userId ?? undefined} />}
        </div>
    </div>
  )
}
