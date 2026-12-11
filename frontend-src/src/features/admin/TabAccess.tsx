import { useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import { Check, EyeOff, LayoutGrid, Search } from 'lucide-react'
import { apiFetch } from '@/lib/api'
import { cn } from '@/lib/utils'
import { Card, CardContent, CardHeader, SectionPill } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { InfoTip } from '@/components/ui/hint'

interface Row { id: number; username: string; role: string; is_active: boolean; hidden: string[] }
interface Data { tabs: string[]; users: Row[] }

const LABEL: Record<string, string> = {
  dashboard: 'Dashboard', orders: 'Orders', marketView: 'Market View', generateOrders: 'Generate Orders', scenarios: 'Design Scenarios',
  dbcompare: 'Database Compare', team: 'Team Workspace', configuration: 'Configuration', logs: 'Logs',
}

/** Which main tabs each person sees. A click hides or shows one tab for one person, saved at once and applied in their open sessions. */
export function TabAccess() {
  const qc = useQueryClient()
  const [find, setFind] = useState('')
  const q = useQuery({ queryKey: ['admin', 'tab-access'], queryFn: () => apiFetch<Data>('/api/admin/tab-access') })
  const put = useMutation({
    mutationFn: ({ id, hidden }: { id: number; hidden: string[] }) => apiFetch<{ hidden: string[] }>(`/api/admin/tab-access/${id}`, { method: 'PUT', body: { hidden } }),
    onMutate: async ({ id, hidden }) => {
      await qc.cancelQueries({ queryKey: ['admin', 'tab-access'] })
      const prev = qc.getQueryData<Data>(['admin', 'tab-access'])
      if (prev) qc.setQueryData<Data>(['admin', 'tab-access'], { ...prev, users: prev.users.map((u) => (u.id === id ? { ...u, hidden } : u)) })
      return { prev }
    },
    onError: (e, _v, ctx) => { if (ctx?.prev) qc.setQueryData(['admin', 'tab-access'], ctx.prev); toast.error((e as Error).message) },
  })
  const rows = useMemo(() => {
    const f = find.trim().toLowerCase()
    return (q.data?.users ?? []).filter((u) => u.role !== 'admin' && (!f || u.username.toLowerCase().includes(f)))
  }, [q.data, find])
  const tabs = q.data?.tabs ?? []
  const toggle = (u: Row, t: string) => {
    const hidden = u.hidden.includes(t) ? u.hidden.filter((x) => x !== t) : [...u.hidden, t]
    if (hidden.length >= tabs.length) { toast.error('At least one tab must stay visible'); return }
    put.mutate({ id: u.id, hidden })
  }
  return (
    <Card noFold className="border-t-4 border-t-pink-400">
      <CardHeader className="flex flex-row flex-wrap items-center gap-2 border-none pb-0">
        <SectionPill icon={LayoutGrid} color="pink" className="mb-0">Tab access</SectionPill>
        <InfoTip text="Click a cell to hide or show that tab for that person. Administrators always see every tab." />
        <div className="relative ms-auto w-56"><Search className="pointer-events-none absolute start-2.5 top-2.5 h-4 w-4 text-gray-400" />
          <Input value={find} onChange={(e) => setFind(e.target.value)} placeholder="Find a person" aria-label="Find a person" className="h-9 ps-8" /></div>
      </CardHeader>
      <CardContent>
        {q.isLoading ? <div className="h-24 animate-pulse rounded-xl bg-muted/60" /> : q.isError ? <p className="py-4 text-sm text-red-700">{(q.error as Error).message}</p> : (
          <div className="max-h-[480px] overflow-auto rounded-xl border border-border">
            <table className="w-full min-w-[56rem] text-xs">
              <thead className="sticky top-0 z-10 bg-muted">
                <tr>
                  <th className="sticky start-0 z-10 bg-muted px-3 py-2 text-start font-bold text-gray-700">Person</th>
                  {tabs.map((t) => <th key={t} className="px-2 py-2 text-center font-bold text-gray-700">{LABEL[t] ?? t}</th>)}
                </tr>
              </thead>
              <tbody>
                {rows.length === 0 && <tr><td colSpan={tabs.length + 1} className="py-6 text-center text-gray-500">No person found.</td></tr>}
                {rows.map((u) => (
                  <tr key={u.id} className="border-t border-border">
                    <td className="sticky start-0 bg-surface px-3 py-1.5 font-semibold text-gray-900" data-no-i18n>{u.username}{!u.is_active && <span className="ms-1 text-[10px] font-normal text-gray-400">inactive</span>}</td>
                    {tabs.map((t) => {
                      const off = u.hidden.includes(t)
                      return (
                        <td key={t} className="px-1.5 py-1 text-center">
                          <button type="button" onClick={() => toggle(u, t)} aria-pressed={!off} aria-label={`${LABEL[t] ?? t} for ${u.username}: ${off ? 'hidden' : 'shown'}`}
                            className={cn('inline-flex h-7 w-full min-w-[4.5rem] items-center justify-center gap-1 rounded-lg border text-[11px] font-bold transition-colors',
                              off ? 'border-dashed border-gray-300 text-gray-400 hover:border-primary hover:text-gray-600' : 'border-emerald-300 bg-emerald-50 text-emerald-800 hover:border-emerald-500')}>
                            {off ? <><EyeOff className="h-3 w-3" />hidden</> : <><Check className="h-3 w-3" />shown</>}
                          </button>
                        </td>
                      )
                    })}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </CardContent>
    </Card>
  )
}
