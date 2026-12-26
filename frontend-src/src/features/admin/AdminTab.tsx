import { fmtDateTime } from '@/lib/time'
import { useEffect, useMemo, useState } from 'react'
import { usePersistedState } from '@/lib/usePersistedState'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import {
  Copy,
  KeyRound,
  LayoutGrid,
  Power,
  Pencil,
  ShieldCheck,
  ShieldOff,
  Trash2,
  UserPlus,
  Users,
  CalendarClock,
} from 'lucide-react'
import { apiFetch } from '@/lib/api'
import { confirmDialog, promptDialog } from '@/store/confirm'
import { useAuthStore } from '@/store/auth'
import { Card, CardContent, CardHeader, SectionPill } from '@/components/ui/card'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Combobox } from '@/components/ui/pickers'
import { Badge } from '@/components/ui/badge'
import { Checkbox } from '@/components/ui/checkbox'
import { PasswordInput } from '@/components/ui/password-input'
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogFooter } from '@/components/ui/dialog'
import { ctxMenu } from '@/components/ui/context-menu'
import { TAB_ACCESS_KEY, TabPermissionsButton, TabPermissionsDialog, type TabAccessData } from './TabPermissions'
import type { AdminUser, UserCreatePayload, UserUpdatePayload, UserRole } from '@/types/api'
import { copyWithToast } from '@/lib/clipboard'
import { useTabPoll } from '@/lib/tabActive'
import { EVENT_TYPE_LABELS } from '@/features/logs/eventLabels'

const USERS_PER_PAGE = 10

interface ActivityEntry {
  id: number
  username: string | null
  event_type: string
  severity: string
  detail: string | null
  created_at: string
}

// Port of admin.js. Two behavioral notes vs. the original:
//  - The old panel kept an in-memory-only activity log (never persisted,
//    reset on every page load) fed purely by the actions THIS browser tab
//    took. Same here via local state -- it was never meant to be a real
//    audit trail (that's the Logs tab, backed by /api/logs).
//  - The old edit modal always showed an "Active Account" checkbox, even
//    for Create, despite the backend's create_user always hardcoding
//    is_active=True regardless of what's sent. That checkbox only ever
//    did anything on Edit, so it's shown for Edit only here -- less
//    confusing, same actual behavior.
export function AdminTab() {
  const currentUserId = useAuthStore((s) => s.userId)
  const queryClient = useQueryClient()

  const [search, setSearch] = usePersistedState('appbase.admin.search', '')
  const [roleFilter, setRoleFilter] = usePersistedState('appbase.admin.role', '')
  const [statusFilter, setStatusFilter] = usePersistedState('appbase.admin.status', '')
  const [page, setPage] = usePersistedState('appbase.admin.page', 1)

  const [formOpen, setFormOpen] = useState(false)
  const [editingUser, setEditingUser] = useState<AdminUser | null>(null)

  const {
    data: users = [],
    isLoading,
    error,
  } = useQuery({
    queryKey: ['admin', 'users'],
    queryFn: () => apiFetch<AdminUser[]>('/api/admin/users'),
  })

  // Recent Activity is the audit log itself (newest admin-relevant events, by anyone), not just this browser tab's actions
  const pollActivity = useTabPoll(5000)
  const activityQ = useQuery({
    queryKey: ['admin-activity'], refetchInterval: pollActivity,
    queryFn: () => apiFetch<{ entries: ActivityEntry[] }>('/api/logs?limit=25'),
  })
  const activity = activityQ.data?.entries ?? []
  const logActivity = (_action: string, _detail: string) => { void queryClient.invalidateQueries({ queryKey: ['admin-activity'] }) }

  const createMutation = useMutation({
    mutationFn: (payload: UserCreatePayload) =>
      apiFetch<AdminUser>('/api/admin/users', { method: 'POST', body: payload }),
    onSuccess: (_data, variables) => {
      queryClient.invalidateQueries({ queryKey: ['admin', 'users'] })
      logActivity('User Created', `${variables.username} (${variables.role})`)
      toast.success(`User "${variables.username}" created`)
      setFormOpen(false)
    },
    onError: (err: Error) => toast.error(err.message),
  })

  const updateMutation = useMutation({
    mutationFn: ({ id, payload }: { id: number; payload: UserUpdatePayload }) =>
      apiFetch<AdminUser>(`/api/admin/users/${id}`, { method: 'PUT', body: payload }),
    onSuccess: (data) => {
      queryClient.invalidateQueries({ queryKey: ['admin', 'users'] })
      logActivity('User Updated', `${data.username} (${data.role})`)
      toast.success('User updated')
      setFormOpen(false)
    },
    onError: (err: Error) => toast.error(err.message),
  })

  const deleteMutation = useMutation({
    mutationFn: (user: AdminUser) => apiFetch(`/api/admin/users/${user.id}`, { method: 'DELETE' }),
    onSuccess: (_data, user) => {
      queryClient.invalidateQueries({ queryKey: ['admin', 'users'] })
      logActivity('User Deleted', user.username)
      toast.success(`User "${user.username}" deleted`)
    },
    onError: (err: Error) => toast.error(err.message),
  })

  const resetPasswordMutation = useMutation({
    mutationFn: ({ user, newPassword }: { user: AdminUser; newPassword: string }) =>
      apiFetch(`/api/admin/users/${user.id}/reset-password`, {
        method: 'POST',
        body: { new_password: newPassword },
      }),
    onSuccess: (_data, variables) => {
      queryClient.invalidateQueries({ queryKey: ['admin', 'users'] })
      logActivity('Password Reset', variables.user.username)
      toast.success('Password reset — user must change it on next login.')
    },
    onError: (err: Error) => toast.error(err.message),
  })

  const resetMfaMutation = useMutation({
    mutationFn: (user: AdminUser) => apiFetch(`/api/admin/users/${user.id}/mfa/reset`, { method: 'POST' }),
    onSuccess: (_d, user) => {
      queryClient.invalidateQueries({ queryKey: ['admin', 'users'] })
      queryClient.invalidateQueries({ queryKey: ['admin', 'mfa-policy'] })
      logActivity('MFA Reset', user.username)
      toast.success(`Multi-factor sign-in of "${user.username}" was reset; their sessions ended.`)
    },
    onError: (err: Error) => toast.error(err.message),
  })
  const handleResetMfa = async (user: AdminUser) => {
    const ok = await confirmDialog({
      title: 'Reset multi-factor sign-in',
      message: `Remove the authenticator app of "${user.username}" (for example after a lost phone)? They are signed out everywhere and sign in with the password again${mfaPolicy.data && mfaPolicy.data.policy !== 'off' ? ', then set up a new app' : ''}.`,
      confirmLabel: 'Reset',
      cancelLabel: 'Cancel',
      destructive: true,
    })
    if (ok) resetMfaMutation.mutate(user)
  }
  type MfaPolicy = { policy: 'off' | 'admins' | 'all'; users: number; enrolled: number; admins: number; admins_enrolled: number }
  const mfaPolicy = useQuery({ queryKey: ['admin', 'mfa-policy'], queryFn: () => apiFetch<MfaPolicy>('/api/admin/mfa-policy'), staleTime: 15_000 })
  const setMfaPolicy = useMutation({
    mutationFn: (policy: string) => apiFetch<MfaPolicy>('/api/admin/mfa-policy', { method: 'PUT', body: { policy } }),
    onSuccess: (d) => {
      queryClient.setQueryData(['admin', 'mfa-policy'], d)
      toast.success(d.policy === 'off' ? 'Multi-factor sign-in is optional' : `Multi-factor sign-in is required for ${d.policy === 'all' ? 'everyone' : 'administrators'}: they set it up at their next sign-in`)
    },
    onError: (err: Error) => toast.error(err.message),
  })
  const changeMfaPolicy = async (policy: string) => {
    if (!mfaPolicy.data || policy === mfaPolicy.data.policy) return
    if (policy !== 'off') {
      const ok = await confirmDialog({
        title: 'Require multi-factor sign-in',
        message: `${policy === 'all' ? 'Everyone' : 'Every administrator'} without an authenticator app will have to set one up at the next sign-in before using the application. Signed-in sessions continue until they sign in again.`,
        confirmLabel: 'Require it', cancelLabel: 'Cancel',
      })
      if (!ok) return
    }
    setMfaPolicy.mutate(policy)
  }

  const stats = useMemo(() => {
    const total = users.length
    const active = users.filter((u) => u.is_active).length
    const admins = users.filter((u) => u.role === 'admin').length
    const dayAgo = Date.now() - 24 * 60 * 60 * 1000
    const recent = users.filter((u) => u.last_login && new Date(u.last_login).getTime() > dayAgo).length
    return { total, active, admins, recent }
  }, [users])

  const filteredUsers = useMemo(() => {
    const term = search.toLowerCase()
    return users.filter((u) => {
      const matchesSearch = u.username.toLowerCase().includes(term)
      const matchesRole = !roleFilter || u.role === roleFilter
      const matchesStatus = !statusFilter || (statusFilter === 'active' ? u.is_active : !u.is_active)
      return matchesSearch && matchesRole && matchesStatus
    })
  }, [users, search, roleFilter, statusFilter])

  const totalPages = Math.max(1, Math.ceil(filteredUsers.length / USERS_PER_PAGE))
  const pageUsers = filteredUsers.slice((page - 1) * USERS_PER_PAGE, page * USERS_PER_PAGE)

  const updateFilter = (fn: () => void) => {
    fn()
    setPage(1)
  }

  const openCreate = () => {
    setEditingUser(null)
    setFormOpen(true)
  }
  const openEdit = (user: AdminUser) => {
    setEditingUser(user)
    setFormOpen(true)
  }

  const handleDelete = async (user: AdminUser) => {
    const ok = await confirmDialog({
      title: 'Confirm Delete',
      message: `Are you sure you want to delete user "${user.username}"? This action cannot be undone.`,
      confirmLabel: 'Delete',
      cancelLabel: 'Cancel',
      destructive: true,
    })
    if (ok) deleteMutation.mutate(user)
  }

  // which tabs each person may use (the Tabs button in each row)
  const tabAccess = useQuery({ queryKey: TAB_ACCESS_KEY, queryFn: () => apiFetch<TabAccessData>('/api/admin/tab-access') })
  const tabIds = tabAccess.data?.tabs ?? []
  const hiddenOf = (id: number) => tabAccess.data?.users.find((u) => u.id === id)?.hidden ?? []
  const [tabsFor, setTabsFor] = useState<AdminUser | null>(null)

  const handleResetPassword = async (user: AdminUser) => {
    const newPassword = await promptDialog({
      title: 'Reset Password',
      message:
        'Enter new password (10-24 chars, upper+lower+digit+symbol). The user will be REQUIRED to change it on next login:',
    })
    if (!newPassword) return
    if (newPassword.length < 10 || newPassword.length > 24) {
      toast.error('Password must be 10-24 characters, with uppercase, lowercase, a digit, and a symbol')
      return
    }
    resetPasswordMutation.mutate({ user, newPassword })
  }

  return (
    <div className="space-y-4">
      <TabPermissionsDialog user={tabsFor} hidden={tabsFor ? hiddenOf(tabsFor.id) : []} tabIds={tabIds} open={!!tabsFor} onOpenChange={(o) => { if (!o) setTabsFor(null) }} />
      <Card className="border-t-4 border-t-red-400">
        <CardContent className="pt-5">
          <div className="grid grid-cols-2 gap-4 sm:grid-cols-4">
            <StatBox label="Total Users" value={stats.total} />
            <StatBox label="Active Users" value={stats.active} />
            <StatBox label="Admins" value={stats.admins} />
            <StatBox label="Last 24h Logins" value={stats.recent} />
          </div>
        </CardContent>
      </Card>

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-[minmax(0,2fr)_minmax(0,1fr)]">
        <Card className="border-t-4 border-t-indigo-400">
          <CardHeader className="border-none pb-0">
            <SectionPill icon={Users} color="indigo" className="mb-0">
              User Management
            </SectionPill>
          </CardHeader>
          <CardContent>
            <div className="mb-4 flex flex-wrap items-center gap-2">
              <Input
                placeholder="🔍 Search users..."
                className="min-w-[180px] flex-1"
                value={search}
                onChange={(e) => updateFilter(() => setSearch(e.target.value))}
              />
              <Combobox
                className="w-[150px]"
                value={roleFilter}
                onChange={(v) => updateFilter(() => setRoleFilter(v))}
                options={[{ value: '', label: 'All Roles' }, { value: 'admin', label: 'Admin' }, { value: 'user', label: 'User' }]}
              />
              <Combobox
                className="w-[150px]"
                value={statusFilter}
                onChange={(v) => updateFilter(() => setStatusFilter(v))}
                options={[{ value: '', label: 'All Status' }, { value: 'active', label: 'Active' }, { value: 'inactive', label: 'Inactive' }]}
              />
              <Button size="sm" onClick={openCreate}>
                <UserPlus className="h-3.5 w-3.5" /> Create User
              </Button>
            </div>

            {mfaPolicy.data && (
              <div className="mb-3 flex flex-wrap items-center gap-2 rounded-xl border border-border bg-muted/40 px-3 py-2 text-sm" data-testid="mfa-policy">
                <ShieldCheck className="h-4 w-4 text-primary" aria-hidden />
                <span className="font-semibold">Multi-factor sign-in required for</span>
                <Combobox
                  className="w-[170px]"
                  value={mfaPolicy.data.policy}
                  onChange={(v) => void changeMfaPolicy(v)}
                  options={[{ value: 'off', label: 'Nobody (optional)' }, { value: 'admins', label: 'Administrators' }, { value: 'all', label: 'Everyone' }]}
                />
                <span className="text-xs text-gray-500"><span>Set up</span>: <span dir="ltr">{mfaPolicy.data.enrolled}/{mfaPolicy.data.users}</span> <span>active users</span> · <span>Admins</span> <span dir="ltr">{mfaPolicy.data.admins_enrolled}/{mfaPolicy.data.admins}</span></span>
              </div>
            )}
            <div className="min-h-[420px] overflow-x-auto">
              <table className="w-full text-sm">
                <thead>
                  <tr className="bg-fill-primary text-start text-xs uppercase tracking-wider text-white">
                    <th className="rounded-ts-xl p-3.5 font-bold">Username</th>
                    <th className="p-3.5 font-bold">Role</th>
                    <th className="p-3.5 font-bold">Status</th>
                    <th className="p-3.5 font-bold">Last Login</th>
                    <th className="p-3.5 font-bold">Tabs</th>
                    <th className="rounded-te-xl p-3.5 font-bold">Actions</th>
                  </tr>
                </thead>
                <tbody>
                  {error && (
                    <tr>
                      <td colSpan={6} className="p-5 text-center text-danger">
                        Failed to load users: {(error as Error).message}
                      </td>
                    </tr>
                  )}
                  {!error && isLoading && (
                    <tr>
                      <td colSpan={6} className="p-5 text-center text-gray-400">
                        Loading…
                      </td>
                    </tr>
                  )}
                  {!error && !isLoading && pageUsers.length === 0 && (
                    <tr>
                      <td colSpan={6} className="p-5 text-center text-gray-400">
                        No users found
                      </td>
                    </tr>
                  )}
                  {!error &&
                    pageUsers.map((user, idx) => (
                      <tr key={user.id} {...ctxMenu(() => [
                        { label: 'Edit user', icon: Pencil, onSelect: () => openEdit(user) },
                        { label: user.is_active ? 'Disable account' : 'Enable account', icon: Power, disabled: user.id === currentUserId, onSelect: () => updateMutation.mutate({ id: user.id, payload: { is_active: !user.is_active } }) },
                        { label: 'Reset password…', icon: KeyRound, onSelect: () => handleResetPassword(user) },
                        { label: 'Tabs…', icon: LayoutGrid, disabled: user.role === 'admin', onSelect: () => setTabsFor(user) },
                        { label: 'Reset multi-factor sign-in…', icon: ShieldOff, disabled: !user.mfa_enabled, onSelect: () => void handleResetMfa(user) },
                        { label: 'Copy username', icon: Copy, onSelect: () => void copyWithToast(user.username, 'Username copied') },
                        { label: 'Delete user', icon: Trash2, danger: true, separatorBefore: true, disabled: user.id === currentUserId, onSelect: () => handleDelete(user) },
                      ])} className={`border-b border-slate-100 transition-colors last:border-0 hover:bg-violet-50/70 ${idx % 2 ? 'bg-slate-50/60' : 'bg-surface'}`}>
                        <td className="p-3">
                          <div className="flex items-center gap-3">
                            <span
                              className={`flex h-9 w-9 shrink-0 items-center justify-center rounded-full text-sm font-extrabold uppercase text-white shadow ${
                                user.role === 'admin' ? 'bg-gradient-to-br from-rose-500 to-orange-500' : 'bg-gradient-to-br from-indigo-500 to-sky-500'
                              }`}
                            >
                              {user.username.slice(0, 1)}
                            </span>
                            <span className="font-bold text-slate-800">{user.username}</span>
                          </div>
                        </td>
                        <td className="p-3">
                          <span className={`rounded-full px-2.5 py-1 text-xs font-bold ${user.role === 'admin' ? 'bg-rose-100 text-rose-700 ring-1 ring-rose-200' : 'bg-sky-100 text-sky-700 ring-1 ring-sky-200'}`}>
                            {user.role}
                          </span>
                        </td>
                        <td className="p-3">
                          <div className="flex flex-wrap gap-1">
                            <Badge variant={user.is_active ? 'success' : 'danger'}>
                              {user.is_active ? 'Active' : 'Inactive'}
                            </Badge>
                            {user.mfa_enabled && (
                              <Badge variant="info" title="An authenticator app is set up (multi-factor sign-in)">
                                <ShieldCheck className="me-0.5 inline h-3 w-3" aria-hidden />2FA
                              </Badge>
                            )}
                            {user.must_change_password && (
                              <Badge variant="warning" title="User must change password on next login">
                                Pending PW change
                              </Badge>
                            )}
                          </div>
                        </td>
                        <td className="p-3 text-gray-500">
                          {user.last_login ? fmtDateTime(user.last_login) : 'Never'}
                        </td>
                        <td className="p-3">
                          <TabPermissionsButton role={user.role} hidden={hiddenOf(user.id)} tabIds={tabIds} onOpen={() => setTabsFor(user)} />
                        </td>
                        <td className="p-3">
                          <div className="flex gap-1">
                            <Button variant="ghost" size="icon" title="Edit" onClick={() => openEdit(user)}>
                              <Pencil className="h-3.5 w-3.5" />
                            </Button>
                            <Button
                              variant="ghost"
                              size="icon"
                              title="Reset Password"
                              onClick={() => handleResetPassword(user)}
                            >
                              <KeyRound className="h-3.5 w-3.5" />
                            </Button>
                            <Button
                              variant="ghost"
                              size="icon"
                              title={user.id === currentUserId ? 'Cannot delete yourself' : 'Delete'}
                              className="text-danger hover:bg-fill-danger hover:text-white"
                              disabled={user.id === currentUserId}
                              onClick={() => handleDelete(user)}
                            >
                              <Trash2 className="h-3.5 w-3.5" />
                            </Button>
                          </div>
                        </td>
                      </tr>
                    ))}
                </tbody>
              </table>
            </div>

            {filteredUsers.length > 0 && (
              <div className="mt-4 flex items-center justify-center gap-3">
                <Button variant="outline" size="sm" disabled={page <= 1} onClick={() => setPage((p) => p - 1)}>
                  Previous
                </Button>
                <span className="text-sm text-gray-500">
                  Page {page} of {totalPages}
                </span>
                <Button variant="outline" size="sm" disabled={page >= totalPages} onClick={() => setPage((p) => p + 1)}>
                  Next
                </Button>
              </div>
            )}
          </CardContent>
        </Card>

        <Card noFold className="border-t-4 border-t-amber-400">
          <CardHeader className="border-none pb-0">
            <SectionPill icon={CalendarClock} color="amber" className="mb-0">
              Recent Activity
            </SectionPill>
          </CardHeader>
          <CardContent className="max-h-[600px] overflow-y-auto p-0">
            {activity.length === 0 ? (
              <div className="p-5 text-center text-gray-500">No recent activity</div>
            ) : (
              activity.map((entry) => (
                <div key={entry.id} className="flex justify-between gap-3 border-b border-border p-3 last:border-0">
                  <div className="min-w-0">
                    <div className="flex items-center gap-1.5 font-semibold">
                      <span className={`h-2 w-2 shrink-0 rounded-full ${entry.severity === 'error' ? 'bg-red-500' : entry.severity === 'warning' ? 'bg-amber-500' : 'bg-sky-500'}`} aria-hidden />
                      {EVENT_TYPE_LABELS[entry.event_type] || entry.event_type}
                    </div>
                    <div className="truncate text-xs text-gray-500" title={entry.detail || ''}>{entry.username ? <b className="font-semibold">{entry.username}</b> : null}{entry.username && entry.detail ? ' · ' : ''}{entry.detail}</div>
                  </div>
                  <div className="whitespace-nowrap text-xs text-gray-400">{fmtDateTime(entry.created_at, true)}</div>
                </div>
              ))
            )}
          </CardContent>
        </Card>
      </div>

      <UserFormDialog
        open={formOpen}
        onOpenChange={setFormOpen}
        user={editingUser}
        onCreate={(payload) => createMutation.mutate(payload)}
        onUpdate={(id, payload) => updateMutation.mutate({ id, payload })}
        submitting={createMutation.isPending || updateMutation.isPending}
      />
    </div>
  )
}

const STAT_TONES = [
  'from-violet-100 to-fuchsia-50 border-violet-200 text-violet-700',
  'from-emerald-100 to-teal-50 border-emerald-200 text-emerald-700',
  'from-rose-100 to-orange-50 border-rose-200 text-rose-700',
  'from-sky-100 to-indigo-50 border-sky-200 text-sky-700',
]
let statToneIdx = 0
function StatBox({ label, value }: { label: string; value: number }) {
  const tone = STAT_TONES[statToneIdx++ % STAT_TONES.length]
  return (
    <div className={`rounded-2xl border-2 bg-gradient-to-br p-5 text-center shadow-sm transition-all duration-200 hover:shadow-card-hover ${tone}`}>
      <div className="text-3xl font-extrabold">{value}</div>
      <div className="mt-1 text-xs font-bold uppercase tracking-wide opacity-80">{label}</div>
    </div>
  )
}

interface UserFormDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  user: AdminUser | null
  onCreate: (payload: UserCreatePayload) => void
  onUpdate: (id: number, payload: UserUpdatePayload) => void
  submitting: boolean
}

function UserFormDialog({ open, onOpenChange, user, onCreate, onUpdate, submitting }: UserFormDialogProps) {
  const isEdit = Boolean(user)
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [role, setRole] = useState<UserRole>('user')
  const [active, setActive] = useState(true)

  // Reset every field whenever the dialog opens (fresh for Create, or
  // populated for a specific user for Edit) -- matches the old
  // showCreateUserModal()/editUser() pair, which explicitly reset every
  // field on open rather than relying on the previous modal state.
  useEffect(() => {
    if (!open) return
    setUsername(user?.username ?? '')
    setPassword('')
    setRole(user?.role ?? 'user')
    setActive(user?.is_active ?? true)
  }, [open, user])

  const handleSubmit = () => {
    const trimmed = username.trim()
    if (!trimmed) {
      toast.error('Username is required')
      return
    }
    if (!/^[a-z0-9]{3,16}$/.test(trimmed) && trimmed !== (user?.username ?? '')) {
      toast.error('Username: 3-16 characters, lowercase English letters and digits only')
      return
    }
    if (!isEdit && !password) {
      toast.error('Password is required for new users')
      return
    }
    if (password && (password.length < 10 || password.length > 24)) {
      toast.error('Password must be 10-24 characters, with uppercase, lowercase, a digit, and a symbol')
      return
    }

    if (isEdit && user) {
      onUpdate(user.id, { username: trimmed, role, is_active: active })
    } else {
      onCreate({ username: trimmed, password, role })
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{isEdit ? 'Edit User' : 'Create User'}</DialogTitle>
        </DialogHeader>

        <div className="space-y-4">
          <div className="space-y-1.5">
            <Label htmlFor="modalUsername">Username *</Label>
            <Input
              id="modalUsername"
              placeholder="Enter username"
              minLength={3}
              maxLength={24}
              value={username}
              onChange={(e) => setUsername(e.target.value)}
            />
          </div>

          {!isEdit && (
            <div className="space-y-1.5">
              <Label htmlFor="modalPassword">Password *</Label>
              <PasswordInput
                id="modalPassword"
                placeholder="Enter password"
                minLength={10}
                maxLength={24}
                value={password}
                onChange={(e) => setPassword(e.target.value)}
              />
              <p className="text-xs text-gray-500">
                10-24 characters, with uppercase, lowercase, a digit, and a symbol
              </p>
            </div>
          )}

          <div className="space-y-1.5">
            <Label htmlFor="modalRole">Role *</Label>
            <Combobox value={role} onChange={(v) => setRole(v as UserRole)} options={[{ value: 'user', label: 'User' }, { value: 'admin', label: 'Admin' }]} />
          </div>

          {isEdit && (
            <div className="flex items-center gap-2">
              <Checkbox id="modalActive" checked={active} onCheckedChange={(v) => setActive(Boolean(v))} />
              <Label htmlFor="modalActive" className="cursor-pointer font-normal">
                Active Account
              </Label>
            </div>
          )}
        </div>

        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button onClick={handleSubmit} disabled={submitting}>
            {isEdit ? 'Save Changes' : 'Create User'}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
