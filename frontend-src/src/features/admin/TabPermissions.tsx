import { useEffect, useMemo, useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import { LayoutGrid, Lock, RotateCcw, ScrollText, ShieldCheck, Users, type LucideIcon } from 'lucide-react'
import { apiFetch } from '@/lib/api'
import { cn } from '@/lib/utils'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { PRODUCT, PRODUCT_TABS } from '@/app/product'

// Admin Panel > User Management > Tabs: which main tabs one person may use. The server's list (tab_access.TABS) decides
// which tabs can be switched off; this file only gives them words and icons. Home, Monitoring, Configuration and the Admin
// Panel are not in it: Home is for everyone, the others are administrators only anyway.

export interface TabAccessData { tabs: string[]; users: { id: number; username: string; role: string; is_active: boolean; hidden: string[] }[] }
export const TAB_ACCESS_KEY = ['admin', 'tab-access'] as const

interface TabInfo { id: string; label: string; icon: LucideIcon; hint: string; group: string }

const BASE_TABS: TabInfo[] = [
  { id: 'team', label: 'Team Workspace', icon: Users, hint: 'Groups, chat, the shared library and the chat bubble', group: 'Team & tools' },
  { id: 'logs', label: 'Logs', icon: ScrollText, hint: 'Their own activity and sign-in history', group: 'Team & tools' },
]

const ADMIN_ONLY = (() => {                                   // tabs that only administrators have, in words
  const names = [...PRODUCT_TABS.filter((t) => t.adminOnly).map((t) => t.label), 'Monitoring', 'Configuration', 'the Admin Panel']
  return `${names.slice(0, -1).join(', ')} and ${names[names.length - 1]}`
})()

function catalog(ids: string[]): TabInfo[] {
  const known: TabInfo[] = [
    ...PRODUCT_TABS.filter((t) => !t.adminOnly).map((t) => ({ id: t.id, label: t.label, icon: t.icon, hint: t.hint ?? '', group: `${PRODUCT.name} ${PRODUCT.accent}` })),
    ...BASE_TABS,
  ]
  return ids.map((id) => known.find((t) => t.id === id) ?? { id, label: id, icon: LayoutGrid, hint: '', group: 'Other' })
}

/** One switch per tab. Saved with Save; applies at once in the person's open sessions, and the server refuses the
 *  requests of a tab that is off. */
export function TabPermissionsDialog({ user, hidden, tabIds, open, onOpenChange }: {
  user: { id: number; username: string } | null; hidden: string[]; tabIds: string[]; open: boolean; onOpenChange: (o: boolean) => void
}) {
  const qc = useQueryClient()
  const [off, setOff] = useState<string[]>(hidden)
  useEffect(() => { if (open) setOff(hidden) }, [open, hidden])
  const tabs = useMemo(() => catalog(tabIds), [tabIds])
  const groups = [...new Set(tabs.map((t) => t.group))]
  const on = tabs.filter((t) => !off.includes(t.id)).length
  const changed = [...off].sort().join() !== [...hidden].sort().join()
  const save = useMutation({
    mutationFn: () => apiFetch<{ hidden: string[] }>(`/api/admin/tab-access/${user!.id}`, { method: 'PUT', body: { hidden: off } }),
    onSuccess: (r) => {
      qc.setQueryData<TabAccessData>(TAB_ACCESS_KEY, (d) => d && { ...d, users: d.users.map((u) => (u.id === user!.id ? { ...u, hidden: r.hidden } : u)) })
      toast.success(`Tabs saved for ${user!.username}`, { description: r.hidden.length ? `${r.hidden.length} tab${r.hidden.length > 1 ? 's' : ''} turned off` : 'Every tab is on' })
      onOpenChange(false)
    },
    onError: (e) => toast.error((e as Error).message),
  })
  const flip = (t: TabInfo) => {
    if (!off.includes(t.id) && on <= 1) { toast.error('At least one tab must stay on'); return }
    setOff((o) => (o.includes(t.id) ? o.filter((x) => x !== t.id) : [...o, t.id]))
  }
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-3xl" data-tab-permissions>
        <DialogHeader className="mb-2 flex-col items-start gap-1">
          <DialogTitle className="flex items-center gap-2">
            <span className="grid h-8 w-8 place-items-center rounded-lg bg-primary/10 text-primary"><LayoutGrid className="h-4 w-4" aria-hidden /></span>
            Tabs<span className="text-gray-400">·</span><span className="text-primary" data-no-i18n>{user?.username}</span>
          </DialogTitle>
          <DialogDescription className="text-sm font-normal text-gray-500">Choose the tabs this person can use. A tab that is off disappears from their app at once, and the server refuses its requests too.</DialogDescription>
        </DialogHeader>
        <div className="flex flex-wrap items-center gap-2 rounded-xl border border-border bg-muted/40 px-3 py-2 text-xs">
          <span className="font-bold text-gray-900"><span className="tabular-nums">{on}</span> of <span className="tabular-nums">{tabs.length}</span> tabs on</span>
          <span className="h-1.5 w-32 overflow-hidden rounded-full bg-gray-200" aria-hidden><span className="block h-full rounded-full bg-gradient-to-r from-emerald-400 to-emerald-600 transition-[width]" style={{ width: `${tabs.length ? (on / tabs.length) * 100 : 0}%` }} /></span>
          <span className="ms-auto flex items-center gap-1 text-gray-500"><ShieldCheck className="h-3.5 w-3.5" aria-hidden />Home is always on; {ADMIN_ONLY} are for administrators</span>
        </div>
        <div className="max-h-[60vh] space-y-4 overflow-y-auto pe-1">
          {groups.map((g) => (
            <section key={g} aria-label={g}>
              <h3 className="mb-1.5 text-[11px] font-bold uppercase tracking-wider text-gray-500">{g}</h3>
              <div className="grid gap-2 sm:grid-cols-2">
                {tabs.filter((t) => t.group === g).map((t) => {
                  const isOn = !off.includes(t.id), Icon = t.icon
                  return (
                    <button key={t.id} type="button" role="switch" aria-checked={isOn} aria-label={`${t.label}: ${isOn ? 'on' : 'off'}`} onClick={() => flip(t)} data-tab={t.id}
                      className={cn('group flex items-center gap-3 rounded-xl border p-3 text-start transition-all duration-150 hover:-translate-y-px hover:shadow-md',
                        isOn ? 'border-emerald-300 bg-emerald-50/70 hover:border-emerald-500 dark:bg-emerald-950/30' : 'border-dashed border-gray-300 bg-surface hover:border-primary')}>
                      <span className={cn('grid h-9 w-9 shrink-0 place-items-center rounded-lg transition-colors', isOn ? 'bg-emerald-500 text-white shadow-sm' : 'bg-muted text-gray-400')}><Icon className="h-[18px] w-[18px]" aria-hidden /></span>
                      <span className="min-w-0 flex-1">
                        <span className={cn('block text-sm font-bold', isOn ? 'text-gray-900' : 'text-gray-500')}>{t.label}</span>
                        {t.hint && <span className="block truncate text-[11px] text-gray-500" title={t.hint}>{t.hint}</span>}
                      </span>
                      <span aria-hidden className={cn('relative h-5 w-9 shrink-0 rounded-full transition-colors', isOn ? 'bg-emerald-500' : 'bg-gray-300')}>
                        <span className={cn('absolute top-0.5 h-4 w-4 rounded-full bg-white shadow transition-[inset-inline-start] duration-150', isOn ? 'start-[18px]' : 'start-0.5')} />
                      </span>
                    </button>
                  )
                })}
              </div>
            </section>
          ))}
        </div>
        <DialogFooter className="items-center gap-2 sm:justify-between">
          <Button variant="ghost" size="sm" onClick={() => setOff([])} disabled={!off.length}><RotateCcw className="h-3.5 w-3.5" />Turn every tab on</Button>
          <div className="flex gap-2">
            <Button variant="outline" onClick={() => onOpenChange(false)}>Cancel</Button>
            <Button onClick={() => save.mutate()} disabled={!changed || save.isPending}>{save.isPending ? 'Saving…' : 'Save'}</Button>
          </div>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

/** The cell in the users table: how many tabs are off, and the button that opens the dialog. */
export function TabPermissionsButton({ role, hidden, tabIds, onOpen }: { role: string; hidden: string[]; tabIds: string[]; onOpen: () => void }) {
  if (role === 'admin') return <span className="inline-flex items-center gap-1 whitespace-nowrap text-[11px] text-gray-400" title="Administrators always have every tab"><Lock className="h-3 w-3" aria-hidden />all tabs</span>
  const n = hidden.filter((h) => tabIds.includes(h)).length
  return (
    <Button variant="outline" size="sm" className="h-7 gap-1 whitespace-nowrap px-2 text-[11px]" onClick={onOpen} aria-label="Tabs" title="Tabs: which tabs this person can use">
      <LayoutGrid className="h-3.5 w-3.5" aria-hidden />
      {n ? <span className="font-bold text-amber-700">{n} off</span> : <span>All tabs</span>}
    </Button>
  )
}
