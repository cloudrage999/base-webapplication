import { useEffect, useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import { ArrowDownToLine, ArrowUpFromLine, Gauge, Globe2, Plus, Save, Server, Trash2, Undo2, Users } from 'lucide-react'
import { apiFetch } from '@/lib/api'
import { confirmDialog } from '@/store/confirm'
import { Card, CardContent, CardHeader } from '@/components/ui/card'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { NoTip as Tooltip } from '@/components/ui/tooltip'
import { Combobox } from '@/components/ui/pickers'
import { cn } from '@/lib/utils'
import { InfoTip } from '@/components/ui/hint'

/** A limit as typed: '' = inherit, '0' = unlimited, 'n' = n per second. */
type Cell = { send: string; recv: string }
interface HubRule { mode: 'shape' | 'refuse'; burst: string; hub: Cell; default_user: Cell; users: Record<string, Cell> }
type Rules = Record<string, HubRule>
interface ApiRules { hubs?: Record<string, { mode?: string; burst?: number; hub?: Partial<Record<'send' | 'recv', number | null>>; default_user?: Partial<Record<'send' | 'recv', number | null>>; users?: Record<string, Partial<Record<'send' | 'recv', number | null>>> }> }
interface Live { user_id: number; username: string; hub_name: string; direction: 'send' | 'recv'; mode: string; user_rate: number; hub_rate: number; admitted: number; refused: number; delayed_s: number; redis_fallbacks: number }
interface Resp { rules: ApiRules; hubs: string[]; users: { id: number; username: string; role: string }[]; live: Live[]; live_scope: string }

const ALL = '*'
const cell = (p?: Partial<Record<'send' | 'recv', number | null>>): Cell => ({ send: p?.send == null ? '' : String(p.send), recv: p?.recv == null ? '' : String(p.recv) })
const blankRule = (): HubRule => ({ mode: 'shape', burst: '', hub: cell(), default_user: cell(), users: {} })
const fromApi = (r: ApiRules): Rules => Object.fromEntries(Object.entries(r.hubs ?? {}).map(([k, h]) => [k, {
  mode: h.mode === 'refuse' ? 'refuse' : 'shape', burst: h.burst ? String(h.burst) : '', hub: cell(h.hub), default_user: cell(h.default_user),
  users: Object.fromEntries(Object.entries(h.users ?? {}).map(([u, c]) => [u, cell(c)])),
}]))
const num = (s: string) => (s.trim() === '' ? null : Number(s))
const toApi = (r: Rules) => ({ hubs: Object.fromEntries(Object.entries(r).map(([k, h]) => [k, {
  mode: h.mode, burst: num(h.burst) ?? 0,
  hub: { send: num(h.hub.send), recv: num(h.hub.recv) }, default_user: { send: num(h.default_user.send), recv: num(h.default_user.recv) },
  users: Object.fromEntries(Object.entries(h.users).map(([u, c]) => [u, { send: num(c.send), recv: num(c.recv) }])),
}])) })
const sameRules = (a: Rules, b: Rules) => JSON.stringify(toApi(a)) === JSON.stringify(toApi(b))

/** One number box: empty = inherit, 0 = unlimited. */
function Lim({ value, onChange, tone, inherit }: { value: string; onChange: (v: string) => void; tone: 'send' | 'recv'; inherit?: string }) {
  const bad = value !== '' && !/^\d+$/.test(value)
  return (
    <div className="relative">
      <Input inputMode="numeric" value={value} placeholder={inherit ?? 'inherit'} onChange={(e) => onChange(e.target.value.replace(/[^\d]/g, ''))} aria-invalid={bad}
        className={cn('h-10 pe-10 text-end font-mono tabular-nums', tone === 'send' ? 'focus-visible:ring-sky-400' : 'focus-visible:ring-emerald-400')} />
      <span className="pointer-events-none absolute end-2.5 top-1/2 -translate-y-1/2 text-[10px] font-semibold text-gray-400">
        {value === '0' ? '∞' : '/s'}
      </span>
    </div>
  )
}

const HEAD = 'grid grid-cols-[minmax(12rem,1fr)_9rem_9rem_2.5rem] items-center gap-3'

export function RateLimitSection() {
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['rate-limits'], queryFn: () => apiFetch<Resp>('/api/admin/rate-limits'), refetchInterval: 4000, refetchOnWindowFocus: false })
  const [rules, setRules] = useState<Rules>({})
  const [saved, setSaved] = useState<Rules>({})
  const [hub, setHub] = useState<string>(ALL)
  const [newHub, setNewHub] = useState('')
  const [addUser, setAddUser] = useState('')

  // Load the saved rules once (and again after a save); never overwrite what is being edited by the 4 s live refresh.
  const loaded = useMemo(() => (q.data ? JSON.stringify(q.data.rules) : ''), [q.data])
  const [seen, setSeen] = useState('')
  useEffect(() => {
    if (!q.data || loaded === seen) return
    const r = fromApi(q.data.rules)
    if (!seen || sameRules(rules, saved)) setRules(r)
    setSaved(r); setSeen(loaded)
  }, [q.data, loaded, seen, rules, saved])

  const dirty = !sameRules(rules, saved)
  const save = useMutation({
    mutationFn: () => apiFetch<{ rules: ApiRules }>('/api/admin/rate-limits', { method: 'PUT', body: { rules: toApi(rules) } }),
    onSuccess: (d) => { const r = fromApi(d.rules); setRules(r); setSaved(r); setSeen(JSON.stringify(d.rules)); void qc.invalidateQueries({ queryKey: ['rate-limits'] }); toast.success('Rate limits saved: live sessions pick them up within a few seconds') },
    onError: (e: Error) => toast.error(e.message),
  })

  const users = q.data?.users ?? []
  const uname = (id: string) => users.find((u) => String(u.id) === id)?.username ?? `user ${id}`
  const hubNames = useMemo(() => [ALL, ...Array.from(new Set([...(q.data?.hubs ?? []), ...Object.keys(rules).filter((k) => k !== ALL)])).sort()], [q.data, rules])
  const cur = rules[hub] ?? blankRule()
  const all = rules[ALL]
  const patch = (fn: (h: HubRule) => HubRule) => setRules((r) => ({ ...r, [hub]: fn(r[hub] ?? blankRule()) }))
  const inh = (k: 'send' | 'recv', pick: (h: HubRule) => Cell) => (hub !== ALL && all ? (pick(all)[k] === '' ? 'no limit' : `${pick(all)[k]} (all hubs)`) : 'no limit')
  const activeCount = (h: HubRule) => [h.hub.send, h.hub.recv, h.default_user.send, h.default_user.recv, ...Object.values(h.users).flatMap((c) => [c.send, c.recv])].filter((v) => v !== '' && v !== '0').length
  const live = (q.data?.live ?? []).filter((l) => hub === ALL || l.hub_name === hub)

  const reset = async () => { if (await confirmDialog({ title: 'Discard changes?', message: 'Go back to the saved rate limits.', confirmLabel: 'Discard' })) setRules(saved) }
  const clearHub = async () => {
    if (!(await confirmDialog({ title: `Remove all limits of ${hub === ALL ? 'all hubs' : hub}?`, message: 'The hub goes back to no limits (or to the "All hubs" rule). Press Save to apply.', confirmLabel: 'Remove', destructive: true }))) return
    setRules((r) => { const n = { ...r }; delete n[hub]; return n })
  }

  return (
    <div className="space-y-4">
      <Card className="border-t-4 border-t-sky-400">
        <CardHeader>
          <Gauge className="h-5 w-5 text-sky-600" /> Rate limit
          <div className="ms-auto flex items-center gap-2">
            {dirty && <span className="rounded-full bg-amber-100 px-2.5 py-0.5 text-[11px] font-semibold text-amber-800">Unsaved changes</span>}
            <Button variant="outline" size="sm" disabled={!dirty} onClick={reset}><Undo2 className="h-4 w-4" /> Discard</Button>
            <Button size="sm" disabled={!dirty || save.isPending} onClick={() => save.mutate()}><Save className="h-4 w-4" /> Save</Button>
          </div>
        </CardHeader>
        <CardContent className="space-y-5">
          {/* Hub picker */}
          <div className="flex flex-wrap items-center gap-2" role="tablist" aria-label="Hub">
            {hubNames.map((h) => {
              const n = rules[h] ? activeCount(rules[h]) : 0
              return (
                <button key={h} type="button" role="tab" aria-selected={hub === h} onClick={() => setHub(h)}
                  className={cn('inline-flex items-center gap-1.5 rounded-xl border-2 px-3 py-1.5 text-sm font-semibold transition', hub === h ? 'border-sky-500 bg-sky-500/10 text-sky-700 shadow-sm' : 'border-border bg-surface text-gray-700 hover:border-sky-300')}>
                  {h === ALL ? <Globe2 className="h-4 w-4" /> : <Server className="h-4 w-4" />}
                  {h === ALL ? 'All hubs' : h}
                  {n > 0 && <span className="rounded-full bg-sky-600 px-1.5 text-[10px] font-bold leading-4 text-white">{n}</span>}
                </button>
              )
            })}
            <div className="flex items-center gap-1">
              <Input className="h-9 w-40" placeholder="Hub name…" value={newHub} onChange={(e) => setNewHub(e.target.value)} />
              <Button variant="outline" size="sm" disabled={!newHub.trim()} onClick={() => { const n = newHub.trim(); setRules((r) => ({ ...r, [n]: r[n] ?? blankRule() })); setHub(n); setNewHub('') }}><Plus className="h-4 w-4" /></Button>
            </div>
          </div>

          {/* Mode + burst */}
          <div className="flex flex-wrap items-end gap-6">
            <div>
              <div className="mb-1 text-[11px] font-bold uppercase tracking-wide text-gray-500">When sending is over the limit</div>
              <div className="inline-flex rounded-xl border-2 border-border p-0.5" role="radiogroup" aria-label="Send mode">
                {([['shape', 'Shape (wait)', 'Orders wait for their turn, up to 20 s; whatever still does not fit is refused.'], ['refuse', 'Refuse', 'Orders over the limit are refused at once and never sent.']] as const).map(([v, l, t]) => (
                  <Tooltip key={v} content={t}>
                    <button type="button" role="radio" aria-checked={cur.mode === v} onClick={() => patch((h) => ({ ...h, mode: v }))}
                      className={cn('rounded-[10px] px-4 py-1.5 text-sm font-semibold transition', cur.mode === v ? 'bg-sky-600 text-white shadow' : 'text-gray-600 hover:bg-muted')}>{l}</button>
                  </Tooltip>
                ))}
              </div>
            </div>
            <div className="w-40">
              <div className="mb-1 flex items-center gap-1 text-[11px] font-bold uppercase tracking-wide text-gray-500">Burst<InfoTip text="Orders that may go out at once after a quiet moment. Empty: one second's worth." /></div>
              <div><Lim value={cur.burst} onChange={(v) => patch((h) => ({ ...h, burst: v }))} tone="send" inherit="= rate" /></div>
            </div>
            <Button variant="ghost" size="sm" className="ms-auto text-danger" disabled={!rules[hub]} onClick={clearHub}><Trash2 className="h-4 w-4" /> Remove this hub's limits</Button>
          </div>

          {/* The limits table */}
          <div className="rounded-2xl border-2 border-border">
            <div className={cn(HEAD, 'border-b border-border bg-muted/50 px-4 py-2.5 text-[11px] font-bold uppercase tracking-wide text-gray-500')}>
              <span>Who</span>
              <span className="flex items-center gap-1.5 text-sky-700"><ArrowUpFromLine className="h-3.5 w-3.5" /> Send / s</span>
              <span className="flex items-center gap-1.5 text-emerald-700"><ArrowDownToLine className="h-3.5 w-3.5" /> Receive / s</span>
              <span />
            </div>
            <div className={cn(HEAD, 'border-b border-border px-4 py-3')}>
              <span className="flex items-center gap-2 text-sm font-semibold"><Server className="h-4 w-4 text-violet-600" /> Whole hub <span className="text-xs font-normal text-gray-500">shared by all users</span></span>
              <Lim tone="send" value={cur.hub.send} inherit={inh('send', (h) => h.hub)} onChange={(v) => patch((h) => ({ ...h, hub: { ...h.hub, send: v } }))} />
              <Lim tone="recv" value={cur.hub.recv} inherit={inh('recv', (h) => h.hub)} onChange={(v) => patch((h) => ({ ...h, hub: { ...h.hub, recv: v } }))} />
              <span />
            </div>
            <div className={cn(HEAD, 'border-b border-border px-4 py-3')}>
              <span className="flex items-center gap-2 text-sm font-semibold"><Users className="h-4 w-4 text-amber-600" /> Each user <span className="text-xs font-normal text-gray-500">default</span></span>
              <Lim tone="send" value={cur.default_user.send} inherit={inh('send', (h) => h.default_user)} onChange={(v) => patch((h) => ({ ...h, default_user: { ...h.default_user, send: v } }))} />
              <Lim tone="recv" value={cur.default_user.recv} inherit={inh('recv', (h) => h.default_user)} onChange={(v) => patch((h) => ({ ...h, default_user: { ...h.default_user, recv: v } }))} />
              <span />
            </div>
            {Object.entries(cur.users).map(([uid, c]) => (
              <div key={uid} className={cn(HEAD, 'border-b border-border px-4 py-2.5')}>
                <span className="flex items-center gap-2 text-sm font-medium"><span className="flex h-6 w-6 items-center justify-center rounded-full bg-primary/15 text-[11px] font-bold text-primary">{uname(uid)[0]?.toUpperCase()}</span>{uname(uid)}</span>
                <Lim tone="send" value={c.send} inherit="default" onChange={(v) => patch((h) => ({ ...h, users: { ...h.users, [uid]: { ...h.users[uid], send: v } } }))} />
                <Lim tone="recv" value={c.recv} inherit="default" onChange={(v) => patch((h) => ({ ...h, users: { ...h.users, [uid]: { ...h.users[uid], recv: v } } }))} />
                <Tooltip content="Remove this user's own limits (the default applies)"><Button variant="ghost" size="icon" aria-label={`Remove ${uname(uid)}`} onClick={() => patch((h) => { const u = { ...h.users }; delete u[uid]; return { ...h, users: u } })}><Trash2 className="h-4 w-4 text-danger" /></Button></Tooltip>
              </div>
            ))}
            <div className="flex flex-wrap items-center gap-2 px-4 py-3">
              <div className="w-60">
                <Combobox searchable value={addUser} onChange={setAddUser} placeholder="Add a user with their own limit…"
                  options={users.filter((u) => !(String(u.id) in cur.users)).map((u) => ({ value: String(u.id), label: u.username, hint: u.role }))} />
              </div>
              <Button variant="outline" size="sm" disabled={!addUser} onClick={() => { patch((h) => ({ ...h, users: { ...h.users, [addUser]: { send: '', recv: '' } } })); setAddUser('') }}><Plus className="h-4 w-4" /> Add user</Button>
            </div>
          </div>
        </CardContent>
      </Card>

      <Card className="border-t-4 border-t-emerald-400">
        <CardHeader>
          <Gauge className="h-5 w-5 text-emerald-600" /> Live counters
        </CardHeader>
        <CardContent>
          {live.length === 0 ? (
            <p className="rounded-xl border-2 border-dashed border-border p-5 text-center text-sm text-gray-500">No live session has used a limit yet{hub !== ALL ? ` on ${hub}` : ''}.</p>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-sm">
                <thead><tr className="text-start text-[11px] font-bold uppercase tracking-wide text-gray-500">
                  <th className="px-2 py-1.5 text-start">User</th><th className="px-2 text-start">Hub</th><th className="px-2 text-start">Direction</th>
                  <th className="px-2 text-end">User /s</th><th className="px-2 text-end">Hub /s</th><th className="px-2 text-end">Passed</th><th className="px-2 text-end">Refused</th><th className="px-2 text-end">Waited</th>
                </tr></thead>
                <tbody>
                  {live.map((l) => (
                    <tr key={`${l.user_id}-${l.hub_name}-${l.direction}`} className="border-t border-border">
                      <td className="px-2 py-1.5 font-medium">{l.username}</td><td className="px-2">{l.hub_name}</td>
                      <td className="px-2"><span className={cn('inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-xs font-semibold', l.direction === 'send' ? 'bg-sky-100 text-sky-800' : 'bg-emerald-100 text-emerald-800')}>{l.direction === 'send' ? <ArrowUpFromLine className="h-3 w-3" /> : <ArrowDownToLine className="h-3 w-3" />}{l.direction === 'send' ? 'Send' : 'Receive'}</span></td>
                      <td className="px-2 text-end font-mono">{l.user_rate || '∞'}</td><td className="px-2 text-end font-mono">{l.hub_rate || '∞'}</td>
                      <td className="px-2 text-end font-mono">{l.admitted.toLocaleString()}</td>
                      <td className={cn('px-2 text-end font-mono', l.refused > 0 && 'font-bold text-danger')}>{l.refused.toLocaleString()}</td>
                      <td className="px-2 text-end font-mono">{l.delayed_s.toFixed(1)} s</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </CardContent>
      </Card>
    </div>
  )
}
