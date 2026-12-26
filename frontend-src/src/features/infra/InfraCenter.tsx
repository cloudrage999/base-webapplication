// Infrastructure Center (Monitoring → Infrastructure): every server at a glance, one click for the details.
import { lazy, Suspense, useEffect, useMemo, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import { BellRing, Check, Cpu, KeyRound, MonitorSmartphone, HardDrive, Laptop, MemoryStick, Plus, Search, Server, Settings2, ShieldAlert, Trash2 } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { SubTabs, TabBadge, useSub } from '@/components/ui/SubTabs'
import { Input } from '@/components/ui/input'
import { confirmDialog } from '@/store/confirm'
import { ErrorBox, Kpi, Panel, Seg, Skeleton } from '@/components/ui/kit'
import { cn } from '@/lib/utils'
import { InfoTip } from '@/components/ui/hint'
import { apiFetch } from '@/lib/api'
import { ago, bits, dur, infra, level, LEVEL_COLOR, METRIC_LABEL, STATE_INFO, type Alert, type OverviewServer, type Rule, type ServerRow, type Settings } from './api'
import { ServerDialog } from './ServerDialog'
import { AccessView } from './AccessView'
import { ServerPage } from './ServerPage'
import { StateBadge } from './StateBadge'
import { Spark } from './TimeChart'

const RemoteTab = lazy(() => import('@/features/remote/RemoteTab').then((m) => ({ default: m.RemoteTab })))

type View = 'servers' | 'remote' | 'alerts' | 'access' | 'settings'
const VIEWS: View[] = ['servers', 'remote', 'alerts', 'access', 'settings']

export function InfraCenter({ active = true }: { active?: boolean }) {
  const qc = useQueryClient()
  const [view, setView] = useSub<View>('infra-view', VIEWS, 'servers')
  // Remote Access keeps its open terminals and desktops while another view is shown: mounted once opened, then only hidden
  const [remoteSeen, setRemoteSeen] = useState(view === 'remote')
  useEffect(() => { if (view === 'remote') setRemoteSeen(true) }, [view])
  useEffect(() => {                                       // other screens open a view here (e.g. a server page's "Open remote")
    const h = (e: Event) => { const v = (e as CustomEvent<View>).detail; if (VIEWS.includes(v)) { setSel(null); setView(v) } }
    window.addEventListener('infra:view', h)
    return () => window.removeEventListener('infra:view', h)
  }, [setView])
  const [sel, setSel] = useState<number | null>(() => { try { const v = sessionStorage.getItem('appbase.infra.sel'); return v ? Number(v) : null } catch { return null } })
  const [dlg, setDlg] = useState<{ open: boolean; edit: ServerRow | null }>({ open: false, edit: null })
  const ov = useQuery({ queryKey: ['infra', 'overview'], queryFn: infra.overview, refetchInterval: active && sel == null ? 5000 : false })
  const servers = useQuery({ queryKey: ['infra', 'servers'], queryFn: infra.servers, staleTime: 10000 })
  const settings = useQuery({ queryKey: ['infra', 'settings'], queryFn: infra.settings, staleTime: 15000 })
  useEffect(() => { try { if (sel == null) sessionStorage.removeItem('appbase.infra.sel'); else sessionStorage.setItem('appbase.infra.sel', String(sel)) } catch { /* private mode */ } }, [sel])
  useEffect(() => { if (sel != null && servers.data && !servers.data.some((s) => s.id === sel)) setSel(null) }, [sel, servers.data])

  const openEdit = (s: ServerRow | null) => setDlg({ open: true, edit: s })
  const hasLocal = (servers.data ?? []).some((s) => s.transport === 'local')
  const addLocal = async () => {
    try {
      await infra.post('/api/infra/servers', { name: 'This server', transport: 'local', interval_s: 15 })
      toast.success('This server is now monitored: first figures in a few seconds')
      void qc.invalidateQueries({ queryKey: ['infra'] })
    } catch (e) { toast.error((e as Error).message) }
  }
  const c = ov.data?.counts

  return (
    <div className="space-y-4">
      {sel != null && <ServerPage id={sel} onBack={() => setSel(null)} onEdit={(s) => openEdit(s)} settings={settings.data} />}
      {/* the views stay mounted while a server page is open (only hidden), so Remote Access keeps its sessions */}
      <div hidden={sel != null}>
        <SubTabs id="infra-view" label="Infrastructure view" value={view} onChange={setView} vertical tabs={[
          { id: 'servers', label: 'Servers', icon: Server },
          { id: 'remote', label: 'Remote Access', icon: MonitorSmartphone },
          { id: 'alerts', label: 'Alerts', icon: BellRing, badge: <TabBadge n={c?.alerts ?? 0} /> },
          { id: 'access', label: 'Access', icon: KeyRound },
          { id: 'settings', label: 'Settings', icon: Settings2 },
        ]}>
          {view === 'servers' && (
            <div className="space-y-4">
              <div className="flex justify-end"><Button size="sm" onClick={() => openEdit(null)}><Plus className="h-4 w-4" />Add server</Button></div>
              {ov.error ? <ErrorBox error={ov.error} retry={() => ov.refetch()} /> : !ov.data ? <Skeleton rows={3} /> : ov.data.servers.length === 0 ? (
                <EmptyState onLocal={addLocal} onAdd={() => openEdit(null)} hasLocal={hasLocal} />
              ) : (
                <ServersGrid data={ov.data.servers} counts={ov.data.counts} fields={ov.data.fields} onOpen={setSel}
                  onKey={(id) => { const s = servers.data?.find((x) => x.id === id); if (s) openEdit(s) }} />
              )}
            </div>
          )}
          {remoteSeen && <div hidden={view !== 'remote'}><Suspense fallback={<Skeleton rows={3} />}><RemoteTab embedded /></Suspense></div>}
          {view === 'alerts' && <AlertsView servers={servers.data ?? []} />}
          {view === 'access' && <AccessView />}
          {view === 'settings' && <SettingsView data={settings.data} servers={servers.data ?? []} onEdit={openEdit} />}
        </SubTabs>
      </div>

      <ServerDialog open={dlg.open} onOpenChange={(o) => setDlg((d) => ({ ...d, open: o }))} edit={dlg.edit} servers={servers.data ?? []} hasLocal={hasLocal} />
    </div>
  )
}

// ---- overview ----------------------------------------------------------------------------------------------------------------------
function RackArt() {
  return (
    <svg viewBox="0 0 200 120" className="h-28 w-auto" aria-hidden>
      <defs>
        <linearGradient id="infR" x1="0" x2="1"><stop offset="0" stopColor="#0ea5e9" /><stop offset="1" stopColor="#6366f1" /></linearGradient>
      </defs>
      {[0, 1, 2].map((i) => (
        <g key={i} transform={`translate(${30 + i * 50},${14 + (i === 1 ? -6 : 0)})`}>
          <rect width="40" height="92" rx="6" fill="url(#infR)" opacity={i === 1 ? 1 : 0.75} />
          {[0, 1, 2, 3, 4].map((r) => (
            <g key={r}><rect x="5" y={8 + r * 16} width="30" height="11" rx="2.5" fill="#fff" opacity=".22" /><circle cx="30" cy={13.5 + r * 16} r="2" fill={r === 1 && i === 2 ? '#f59e0b' : '#34d399'} /></g>
          ))}
        </g>
      ))}
      <path d="M10 112 H190" stroke="currentColor" className="text-gray-300" strokeWidth="2" strokeLinecap="round" />
    </svg>
  )
}

function EmptyState({ onLocal, onAdd, hasLocal }: { onLocal: () => void; onAdd: () => void; hasLocal: boolean }) {
  return (
    <div className="card-neo flex flex-col items-center gap-3 rounded-2xl border border-border bg-surface px-6 py-12 text-center shadow-card">
      <RackArt />
      <div className="text-lg font-extrabold text-gray-900">Watch your servers here</div>
      <p className="max-w-lg text-sm text-gray-500">CPU, memory, disks, network, processes, services and logs of any Linux server, live. Nothing to install on the servers: they are read over SSH, from current distributions down to CentOS 5.</p>
      <div className="mt-2 flex flex-wrap justify-center gap-2">
        {!hasLocal && <Button variant="outline" onClick={onLocal}><Laptop className="h-4 w-4" />Monitor this server</Button>}
        <Button onClick={onAdd}><Plus className="h-4 w-4" />Add a server over SSH</Button>
      </div>
    </div>
  )
}

function ServersGrid({ data, counts, fields, onOpen, onKey }: { data: OverviewServer[]; counts: { servers: number; ok: number; down: number; alerts: number }; fields: string[]; onOpen: (id: number) => void; onKey: (id: number) => void }) {
  const [find, setFind] = useState('')
  const [only, setOnly] = useState<'all' | 'problems'>('all')
  const list = useMemo(() => data.filter((s) => (!find || `${s.name} ${s.host} ${s.tags.join(' ')} ${s.os ?? ''}`.toLowerCase().includes(find.toLowerCase()))
    && (only === 'all' || s.state !== 'ok' || Object.keys(s.alerts).length > 0)), [data, find, only])
  const avg = (k: 'cpu' | 'mem') => { const v = data.map((s) => s.summary[k]).filter((x): x is number => x != null); return v.length ? v.reduce((a, b) => a + b, 0) / v.length : null }
  return (
    <div className="space-y-4">
      <div className="grid grid-cols-2 gap-3 md:grid-cols-5">
        <Kpi label="Servers" icon={Server} value={counts.servers} sub={`${counts.ok} online`} accent="#257de0" />
        <Kpi label="Problems" icon={ShieldAlert} value={counts.down} sub={counts.down ? 'unreachable or blocked' : 'none'} tone={counts.down ? 'text-red-600' : 'text-gray-900'} accent={counts.down ? LEVEL_COLOR.crit : LEVEL_COLOR.ok} />
        <Kpi label="Firing alerts" icon={BellRing} value={counts.alerts} tone={counts.alerts ? 'text-amber-600' : 'text-gray-900'} accent={counts.alerts ? LEVEL_COLOR.warn : LEVEL_COLOR.ok} />
        <Kpi label="Average CPU" icon={Cpu} value={avg('cpu') == null ? '–' : `${avg('cpu')!.toFixed(0)}%`} accent={LEVEL_COLOR[level(avg('cpu'))]} />
        <Kpi label="Average memory" icon={MemoryStick} value={avg('mem') == null ? '–' : `${avg('mem')!.toFixed(0)}%`} accent={LEVEL_COLOR[level(avg('mem'))]} />
      </div>
      {data.length > 4 && (
        <div className="flex flex-wrap items-center gap-2">
          <div className="relative"><Search className="pointer-events-none absolute start-2.5 top-2.5 h-4 w-4 text-gray-400" /><Input value={find} onChange={(e) => setFind(e.target.value)} placeholder="Name, address, tag or OS" className="h-9 w-64 ps-8" aria-label="Find a server" /></div>
          <Seg label="Show" value={only} onChange={setOnly} options={[{ id: 'all', label: 'All' }, { id: 'problems', label: 'Only problems' }]} />
        </div>
      )}
      <div className="grid gap-4 md:grid-cols-2 2xl:grid-cols-3">
        {list.map((s) => <ServerCard key={s.id} s={s} fields={fields} onOpen={() => onOpen(s.id)} onKey={() => onKey(s.id)} />)}
      </div>
      {list.length === 0 && <p className="py-6 text-center text-sm text-gray-400">No server matches.</p>}
    </div>
  )
}

function MiniBar({ label, v, icon: I, sub }: { label: string; v: number | null | undefined; icon: typeof Cpu; sub?: string }) {
  const lv = level(v)
  return (
    <div className="min-w-0">
      <div className="flex items-center gap-1 text-[10px] font-bold uppercase tracking-wide text-gray-500"><I className="h-3 w-3" aria-hidden />{label}<span className="ms-auto text-xs font-extrabold normal-case tabular-nums text-gray-900">{v == null ? '–' : `${v.toFixed(0)}%`}</span></div>
      <div className="mt-1 h-1.5 overflow-hidden rounded-full bg-muted"><div className="h-full rounded-full transition-[width] duration-700" style={{ width: `${Math.min(100, v ?? 0)}%`, background: lv === 'ok' ? '#257de0' : LEVEL_COLOR[lv] }} /></div>
      {sub && <div className="mt-0.5 truncate text-[10px] text-gray-400">{sub}</div>}
    </div>
  )
}

function ServerCard({ s, fields, onOpen, onKey }: { s: OverviewServer; fields: string[]; onOpen: () => void; onKey: () => void }) {
  const ci = fields.indexOf('cpu')
  const cpu = s.spark.map((p) => p[ci] as number | null)
  const tone = STATE_INFO[s.state]?.tone ?? 'none'
  const nAlerts = Object.values(s.alerts).reduce((a, b) => a + b, 0)
  const stripe = s.alerts.critical || tone === 'crit' ? LEVEL_COLOR.crit : nAlerts || tone === 'warn' ? LEVEL_COLOR.warn : tone === 'ok' ? '#257de0' : LEVEL_COLOR.none
  return (
    <div role="button" tabIndex={0} onClick={onOpen} onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); onOpen() } }}
      className="card-neo group relative cursor-pointer overflow-hidden rounded-2xl border border-border border-t-4 bg-surface p-4 shadow-card transition hover:shadow-card-hover focus:outline-none focus-visible:ring-2 focus-visible:ring-primary/50"
      style={{ borderTopColor: stripe }} aria-label={`${s.name}: ${STATE_INFO[s.state]?.label}`}>
      <div className="flex items-start gap-2">
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-2"><span className="truncate text-base font-extrabold text-gray-900">{s.name}</span>{nAlerts > 0 && <span className="inline-flex items-center gap-0.5 rounded-full px-1.5 text-[10px] font-bold text-white" style={{ background: s.alerts.critical ? LEVEL_COLOR.crit : LEVEL_COLOR.warn }}><BellRing className="h-2.5 w-2.5" />{nAlerts}</span>}</div>
          <div className="truncate text-[11px] text-gray-500">{s.transport === 'local' ? 'this server' : s.host}{s.os ? ` · ${s.os} ${s.os_version ?? ''}` : ''}{s.cpus ? ` · ${s.cpus} CPU` : ''}</div>
        </div>
        <StateBadge state={s.state} />
      </div>
      {s.state === 'ok' || s.summary.cpu != null ? (
        <>
          <div className="mt-3 grid grid-cols-3 gap-3">
            <MiniBar label="CPU" icon={Cpu} v={s.summary.cpu} sub={s.summary.load_per_core != null ? `load ${s.summary.load_per_core.toFixed(2)}/core` : undefined} />
            <MiniBar label="Memory" icon={MemoryStick} v={s.summary.mem} sub={s.summary.swap ? `swap ${s.summary.swap.toFixed(0)}%` : undefined} />
            <MiniBar label="Disk" icon={HardDrive} v={s.summary.disk} sub={s.summary.disk_mount ?? undefined} />
          </div>
          <Spark values={cpu} max={100} className="mt-3" height={38} />
          <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-0.5 text-[11px] text-gray-500">
            <span>↓ <b className="tabular-nums text-gray-700">{bits(s.summary.rx)}</b></span><span>↑ <b className="tabular-nums text-gray-700">{bits(s.summary.tx)}</b></span>
            <span>up <b className="text-gray-700">{dur(s.summary.uptime_s)}</b></span>
            {s.summary.failed_services ? <span className="font-bold text-red-600">{s.summary.failed_services} failed service{s.summary.failed_services > 1 ? 's' : ''}</span> : null}
            {s.state !== 'ok' && <span className="ms-auto text-red-600">stale: {ago(s.last_ok)}</span>}
          </div>
        </>
      ) : (
        <div className="mt-3 rounded-xl bg-muted/50 px-3 py-3 text-xs text-gray-600">
          {s.state === 'hostkey_new' ? (
            <div className="flex items-center gap-2"><span>Approve this server’s host key to start.</span><Button size="sm" variant="outline" className="ms-auto" onClick={(e) => { e.stopPropagation(); onKey() }}>Approve…</Button></div>
          ) : s.state === 'remote_only' ? <span className="inline-flex items-center gap-1.5"><MonitorSmartphone className="h-4 w-4 text-primary" />{(s.protocols ?? []).map((p) => p.toUpperCase()).join(', ')} · not monitored</span> : s.state === 'disabled' ? 'Monitoring paused.' : s.error ? <><b className="text-red-700">{s.error.message}</b><div className="mt-0.5 text-gray-500">last success {ago(s.last_ok)}</div></> : 'Connecting…'}
        </div>
      )}
    </div>
  )
}

// ---- alerts ------------------------------------------------------------------------------------------------------------------------
function AlertsView({ servers }: { servers: ServerRow[] }) {
  const qc = useQueryClient()
  const [scope, setScope] = useState<'firing' | 'all'>('firing')
  const alerts = useQuery({ queryKey: ['infra', 'alerts-list', scope], queryFn: () => apiFetch<Alert[]>(`/api/infra/alerts?state=${scope}`), refetchInterval: 10000 })
  const ack = async (a: Alert) => { await infra.post(`/api/infra/alerts/${a.id}/ack`); void qc.invalidateQueries({ queryKey: ['infra'] }) }
  return (
    <div className="space-y-4">
      <Panel title="Alerts" icon={BellRing} tone="from-rose-500 to-orange-500" actions={<Seg label="Alerts shown" value={scope} onChange={setScope} options={[{ id: 'firing', label: 'Firing now' }, { id: 'all', label: 'History' }]} />}>
        {!alerts.data ? <Skeleton rows={2} /> : alerts.data.length === 0 ? (
          <div className="flex items-center justify-center gap-2 py-6 text-sm text-emerald-700"><Check className="h-4 w-4" />{scope === 'firing' ? 'Nothing is firing.' : 'No alert yet.'}</div>
        ) : (
          <div className="divide-y divide-border overflow-hidden rounded-xl border border-border">
            {alerts.data.map((a) => (
              <div key={a.id} className="flex flex-wrap items-center gap-3 px-3 py-2 text-sm">
                <span className="rounded-full px-2 py-0.5 text-[10px] font-bold uppercase text-white" style={{ background: a.state === 'resolved' ? LEVEL_COLOR.none : a.severity === 'critical' ? LEVEL_COLOR.crit : a.severity === 'warning' ? LEVEL_COLOR.warn : '#257de0' }}>{a.state === 'resolved' ? 'resolved' : a.severity}</span>
                <span className="min-w-0 flex-1 text-gray-900">{a.message}</span>
                <span className="text-xs text-gray-500">{ago(a.started_at)}{a.resolved_at ? ` → resolved ${ago(a.resolved_at)}` : ''}</span>
                {a.acked_by ? <span className="text-[11px] text-gray-500">seen by {a.acked_by}</span> : a.state === 'firing' && <Button size="sm" variant="outline" onClick={() => ack(a)}><Check className="h-3.5 w-3.5" />Acknowledge</Button>}
              </div>
            ))}
          </div>
        )}
      </Panel>
      <RulesEditor servers={servers} />
    </div>
  )
}

function RulesEditor({ servers }: { servers: ServerRow[] }) {
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['infra', 'rules'], queryFn: () => apiFetch<{ rules: Rule[]; metrics: string[] }>('/api/infra/rules') })
  const [rows, setRows] = useState<Rule[] | null>(null)
  useEffect(() => { if (q.data) setRows(q.data.rules) }, [q.data])
  const dirty = rows != null && q.data != null && JSON.stringify(rows) !== JSON.stringify(q.data.rules)
  const set = (i: number, patch: Partial<Rule>) => setRows((r) => (r ?? []).map((x, j) => (j === i ? { ...x, ...patch } : x)))
  const save = async () => {
    try { await infra.put('/api/infra/rules', rows); toast.success('Alert rules saved'); void qc.invalidateQueries({ queryKey: ['infra'] }) } catch (e) { toast.error((e as Error).message) }
  }
  const cell = 'h-8 rounded-lg border border-border bg-surface px-2 text-xs'
  return (
    <Panel title="Alert rules" icon={ShieldAlert} tone="from-amber-500 to-orange-500"
      info="Fires when the value stays past the threshold for the time set; clears after two good readings."
      actions={<>
        <Button size="sm" variant="outline" onClick={() => setRows((r) => [...(r ?? []), { metric: 'cpu', op: '>', threshold: 90, for_s: 300, severity: 'warning', server_id: null, enabled: true }])}><Plus className="h-3.5 w-3.5" />Add rule</Button>
        <Button size="sm" disabled={!dirty} onClick={save}>Save rules</Button>
      </>}>
      {!rows ? <Skeleton rows={3} /> : (
        <div className="overflow-x-auto rounded-xl border border-border">
          <table className="w-full min-w-[720px] text-sm">
            <thead className="bg-muted/60 text-xs text-gray-500"><tr>{['On', 'When', '', 'Threshold', 'For (s)', 'Severity', 'Servers', ''].map((h, i) => <th key={i} className="px-2 py-2 font-semibold">{h}</th>)}</tr></thead>
            <tbody>
              {rows.map((r, i) => (
                <tr key={r.id ?? `n${i}`} className={cn('border-t border-border', !r.enabled && 'opacity-50')}>
                  <td className="px-2 py-1.5"><input type="checkbox" checked={r.enabled} onChange={(e) => set(i, { enabled: e.target.checked })} className="h-4 w-4 accent-primary" aria-label="Rule on" /></td>
                  <td className="px-2 py-1.5"><select className={cell} value={r.metric} onChange={(e) => set(i, { metric: e.target.value })} aria-label="Metric">{(q.data?.metrics ?? []).map((m) => <option key={m} value={m}>{METRIC_LABEL[m] ?? m}</option>)}</select></td>
                  <td className="px-2 py-1.5"><select className={cell} value={r.op} onChange={(e) => set(i, { op: e.target.value as Rule['op'] })} aria-label="Comparison" disabled={r.metric === 'down'}><option value=">">above</option><option value="<">below</option></select></td>
                  <td className="px-2 py-1.5"><Input type="number" className="h-8 w-24 text-xs" value={r.threshold} onChange={(e) => set(i, { threshold: Number(e.target.value) })} disabled={r.metric === 'down'} aria-label="Threshold" /></td>
                  <td className="px-2 py-1.5"><Input type="number" min={0} className="h-8 w-20 text-xs" value={r.for_s} onChange={(e) => set(i, { for_s: Number(e.target.value) })} aria-label="For seconds" /></td>
                  <td className="px-2 py-1.5"><select className={cell} value={r.severity} onChange={(e) => set(i, { severity: e.target.value as Rule['severity'] })} aria-label="Severity"><option value="info">info</option><option value="warning">warning</option><option value="critical">critical</option></select></td>
                  <td className="px-2 py-1.5"><select className={cell} value={r.server_id ?? ''} onChange={(e) => set(i, { server_id: e.target.value ? Number(e.target.value) : null })} aria-label="Servers"><option value="">All servers</option>{servers.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}</select></td>
                  <td className="px-2 py-1.5"><button type="button" onClick={() => setRows((x) => (x ?? []).filter((_, j) => j !== i))} className="rounded p-1 text-gray-400 hover:bg-red-50 hover:text-red-600" aria-label="Delete rule"><Trash2 className="h-4 w-4" /></button></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Panel>
  )
}

// ---- settings ----------------------------------------------------------------------------------------------------------------------
function SettingsView({ data, servers, onEdit }: { data?: Settings; servers: ServerRow[]; onEdit: (s: ServerRow) => void }) {
  const qc = useQueryClient()
  const put = async (patch: Partial<Settings>) => {
    try { await infra.put('/api/infra/settings', patch); void qc.invalidateQueries({ queryKey: ['infra', 'settings'] }) } catch (e) { toast.error((e as Error).message) }
  }
  const remove = async (s: ServerRow) => {
    if (!(await confirmDialog({ title: `Remove ${s.name}?`, message: 'Monitoring stops and its history and alerts are deleted. The server itself is not touched.', confirmLabel: 'Remove', destructive: true }))) return
    try { await infra.del(`/api/infra/servers/${s.id}`); toast.success(`${s.name} removed`); void qc.invalidateQueries({ queryKey: ['infra'] }) } catch (e) { toast.error((e as Error).message) }
  }
  if (!data) return <Skeleton rows={3} />
  const toggles: [keyof Settings, string, string][] = [
    ['allow_process_control', 'Send signals to processes', ''],
    ['allow_service_control', 'Start, stop and restart services', 'The SSH user needs root or sudo without a password.'],
    ['allow_terminal', 'Remote sessions', ''],
    ['record_sessions', 'Record desktop sessions', ''],
  ]
  return (
    <div className="grid gap-4 lg:grid-cols-2">
      <Panel title="Actions on servers" icon={ShieldAlert} tone="from-rose-500 to-pink-500" info="Every action is audited.">
        <div className="space-y-3">
          {toggles.map(([k, t, d]) => (
            <label key={k} className="flex cursor-pointer items-center gap-3 rounded-xl border border-border p-3 hover:bg-muted/40">
              <input type="checkbox" checked={!!data[k]} onChange={(e) => put({ [k]: e.target.checked })} className="h-4 w-4 accent-primary" />
              <span className="flex flex-wrap items-center gap-1"><span className="text-sm font-bold text-gray-900">{t}</span>{d && <InfoTip text={d} />}</span>
            </label>
          ))}
          <label className="flex items-center gap-3 rounded-xl border border-border p-3">
            <span className="flex flex-1 items-center gap-1"><span className="text-sm font-bold text-gray-900">When access cannot be checked</span><InfoTip text="Every open remote session is checked again while it runs. If the check cannot be made (the database, name resolution or Redis does not answer), the session is NOT treated as allowed: it is closed after this time. A removed grant always closes it at once." /></span>
            <select value={data.revalidation_grace_s ?? 30} onChange={(e) => put({ revalidation_grace_s: Number(e.target.value) })} className="h-9 rounded-xl border border-border bg-surface px-2 text-sm" aria-label="When access cannot be checked">
              {[0, 15, 30, 60, 120, 300].map((v) => <option key={v} value={v}>{v === 0 ? 'close at once' : `close after ${v < 60 ? `${v} s` : `${v / 60} min`}`}</option>)}
            </select>
          </label>
          <label className="flex items-center gap-3 rounded-xl border border-border p-3">
            <span className="flex flex-1 items-center gap-1"><span className="text-sm font-bold text-gray-900">Open a session only when</span><InfoTip text="Every remote session is written to the audit log before it starts. Recorded in the database: the strictest. Recorded somewhere: the database, or the local audit spool when the database does not answer (moved into the database later). Always: the session opens even if its opening could not be written down." /></span>
            <select value={data.audit_policy ?? 'durable'} onChange={(e) => put({ audit_policy: e.target.value as Settings['audit_policy'] })} className="h-9 rounded-xl border border-border bg-surface px-2 text-sm" aria-label="Open a session only when">
              <option value="strict">it is recorded in the database</option>
              <option value="durable">it is recorded somewhere</option>
              <option value="best_effort">always</option>
            </select>
          </label>
          <label className="flex items-center gap-3 rounded-xl border border-border p-3">
            <span className="flex flex-1 items-center gap-1"><span className="text-sm font-bold text-gray-900">Keep minute history for</span><InfoTip text="Older than an hour: 1-minute averages." /></span>
            <select value={data.history_hours} onChange={(e) => put({ history_hours: Number(e.target.value) })} className="h-9 rounded-xl border border-border bg-surface px-2 text-sm">
              {[6, 24, 72, 168].map((h) => <option key={h} value={h}>{h < 48 ? `${h} hours` : `${h / 24} days`}</option>)}
            </select>
          </label>
        </div>
      </Panel>
      <div className="space-y-4">
        <Panel title="Collector" icon={Cpu} tone="from-sky-500 to-indigo-500">
          <div className="grid grid-cols-2 gap-3 text-sm">
            <Kpi label="This process" value={data.collector.leader ? 'collecting' : 'standing by'} sub={data.collector.leader ? 'holds the collector lease' : 'another backend process collects'} />
            <Kpi label="Servers polled" value={data.collector.servers} sub={`${data.collector.cycles.toLocaleString()} collections, ${data.collector.errors} errors`} />
          </div>
          {!data.ssh_available && <div className="mt-3 rounded-xl border border-amber-300 bg-amber-50 px-3 py-2 text-xs text-amber-900"><b>SSH support is not installed on this backend</b> (Python package asyncssh, in backend/requirements.txt). Rebuild the backend image to monitor remote servers; “This server” works without it.</div>}
        </Panel>
        <Panel title={`Servers (${servers.length})`} icon={Server} tone="from-teal-500 to-emerald-500">
          <div className="divide-y divide-border">
            {servers.map((s) => (
              <div key={s.id} className="flex items-center gap-2 py-2 text-sm">
                <span className="min-w-0 flex-1 truncate"><b className="text-gray-900">{s.name}</b> <span className="text-xs text-gray-500">{s.transport === 'local' ? 'this server' : `${s.username}@${s.host}:${s.port}`}{s.profile === 'legacy' ? ' · legacy' : ''}{s.enabled ? '' : ' · paused'}</span></span>
                <Button size="sm" variant="outline" onClick={() => onEdit(s)}>Edit</Button>
                <Button size="sm" variant="ghost" onClick={() => remove(s)} aria-label={`Remove ${s.name}`}><Trash2 className="h-4 w-4 text-red-600" /></Button>
              </div>
            ))}
            {servers.length === 0 && <p className="py-3 text-sm text-gray-400">No server yet.</p>}
          </div>
        </Panel>
      </div>
    </div>
  )
}
