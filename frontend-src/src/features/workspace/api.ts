import { useQuery } from '@tanstack/react-query'
import { apiFetch } from '@/lib/api'

export const WS = '/api/workspace'
export const SELECT = 'h-9 rounded-md border border-input bg-surface px-2 text-sm'

export const ROLES = ['Viewer', 'Analyst', 'Tester', 'Maintainer', 'Admin'] as const
export type Role = (typeof ROLES)[number]
export const rank = (r?: string | null) => (r ? ROLES.indexOf(r as Role) : -1)
/** Mirror of the backend capability table (the backend enforces it; this only hides what would be refused). */
export const NEED = { comment: 'Analyst', task: 'Analyst', share: 'Tester', manage: 'Maintainer', admin: 'Admin' } as const
export const can = (role: string | null | undefined, need: keyof typeof NEED) => rank(role) >= rank(NEED[need])

export const PRIORITIES = ['low', 'med', 'high', 'urgent'] as const
export const STATUSES = ['todo', 'doing', 'blocked', 'review', 'done'] as const
export type Priority = (typeof PRIORITIES)[number]
export type TStatus = (typeof STATUSES)[number]
export const STATUS_LABEL: Record<TStatus, string> = { todo: 'To do', doing: 'Doing', blocked: 'Blocked', review: 'In review', done: 'Done' }
export const ITEM_TYPES = ['orders_file', 'scenario', 'run', 'comparison', 'config'] as const
export const ITEM_LABEL: Record<string, string> = { orders_file: 'Orders file', scenario: 'Scenario', run: 'Scenario run', comparison: 'Run comparison', config: 'Config' }
export const TARGETS = ['generic', 'scenario', 'run', 'comparison', 'time_range'] as const
export const TARGET_LABEL: Record<string, string> = { generic: 'General', scenario: 'Scenario', run: 'Run', comparison: 'Comparison', time_range: 'Time range', asset: 'Asset' }

export interface Paged<T> { items: T[]; total: number; limit: number; offset: number }
export interface Member { user_id: number; username: string; role: Role; added_at?: string }
export interface Group {
  id: number; name: string; description: string; my_role: Role; member_count?: number; open_threads?: number; open_tasks?: number; share_count?: number
  members?: Member[]; is_member?: boolean; created_at: string; kind?: 'normal' | 'admins' | 'user'; owner_user_id?: number | null
}
export interface Status { user_id: number; username: string; platform_admin: boolean; can_create_groups: boolean; can_list_users: boolean }
export interface Share { id: number; group_id: number; group_name?: string; item_type: string; item_ref: string; title: string; permission: string; shared_by: number; shared_by_name: string; created_at: string }
export interface Thread {
  id: number; group_id: number; group_name?: string; title: string; target_type: string; target_ref: string | null; t_from_s: number | null; t_to_s: number | null
  status: 'open' | 'resolved'; created_by: number; created_by_name: string; created_at: string; updated_at: string; comment_count?: number
  resolved_by_name?: string | null; my_role?: Role; comments?: Paged<Comment>
}
export interface Comment { id: number; thread_id: number | null; task_id: number | null; parent_id: number | null; author_id: number; author_name: string; body: string; mentions: { user_id: number; username: string }[]; created_at: string }
export interface Evidence { type: 'run' | 'time_range' | 'comparison' | 'scenario' | 'asset'; ref: string; t_from_s?: number; t_to_s?: number; label?: string; by?: string }
export interface Task {
  id: number; group_id: number; group_name?: string; title: string; description: string; assignee_id: number | null; assignee_name: string | null
  priority: Priority; status: TStatus; due_date: string | null; evidence: Evidence[]; created_by: number; created_by_name: string; created_at: string; updated_at: string
  comment_count?: number; my_role?: Role; comments?: Paged<Comment>
  result_note?: string; submitted_at?: string | null; reviewed_by_name?: string | null; review_note?: string
}
export interface Notification { id: number; group_id: number | null; kind: string; ref_type: string | null; ref_id: number | null; actor_name: string | null; text: string; is_read: boolean; created_at: string }
export interface Activity { id: number; group_id: number; group_name?: string; actor_name: string | null; verb: string; ref_type: string | null; ref_id: number | null; summary: string; created_at: string }
export interface AuditRow { id: number; at: string; actor_name: string | null; action: string; ref_type: string | null; ref_id: string | null; detail: Record<string, unknown> }
export type Focus = { type: 'thread' | 'task'; id: number; seq: number } | null

export const get = <T,>(path: string) => apiFetch<T>(`${WS}${path}`)
export const send = <T,>(method: 'POST' | 'PUT' | 'PATCH' | 'DELETE', path: string, body?: unknown) => apiFetch<T>(`${WS}${path}`, { method, body })
export const qs = (o: Record<string, string | number | boolean | null | undefined>) => {
  const p = new URLSearchParams()
  Object.entries(o).forEach(([k, v]) => { if (v !== null && v !== undefined && v !== '' && v !== false) p.set(k, String(v)) })
  const s = p.toString()
  return s ? `?${s}` : ''
}

/** Unread badge for the tab button.  Polls every 30 s, but only while the app is visible (also while another
 *  tab is showing, which is why this does not use useTabPoll). */
export function useWsUnread(): number {
  const q = useQuery({
    queryKey: ['ws', 'unread'],
    queryFn: () => get<{ unread: number }>('/notifications/unread-count'),
    refetchInterval: () => (typeof document !== 'undefined' && document.hidden ? false : 30000),
    refetchIntervalInBackground: false,
    retry: false,
  })
  return q.data?.unread ?? 0
}

export function useGroupDetail(gid: number | null | undefined) {
  return useQuery({ queryKey: ['ws', 'group', gid], queryFn: () => get<Group>(`/groups/${gid}`), enabled: !!gid })
}

export function ago(ts?: string | null): string {
  if (!ts) return ''
  const s = Math.max(0, (Date.now() - new Date(ts).getTime()) / 1000)
  if (s < 60) return 'just now'
  if (s < 3600) return `${Math.floor(s / 60)} min ago`
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`
  if (s < 86400 * 14) return `${Math.floor(s / 86400)} d ago`
  return new Date(ts).toLocaleDateString()
}
