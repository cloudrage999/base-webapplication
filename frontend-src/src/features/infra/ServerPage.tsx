// One server: live summary, history charts, processes, services, storage, network, logs and the terminal.
import { Fragment, useMemo, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import {
  Activity, ArrowLeft, Cpu, FileText, GitFork, HardDrive, ListTree, MemoryStick, MonitorSmartphone, Network, Pencil, Play, RefreshCw, RotateCcw, Search, ServerCog,
  Square, TerminalSquare, Thermometer, Timer, Zap,
} from 'lucide-react'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { SubTabs, TabBadge, useSub } from '@/components/ui/SubTabs'
import { confirmDialog } from '@/store/confirm'
import { ErrorBox, Kpi, Panel, Seg, Skeleton } from '@/features/dbcompare/ui'
import { cn } from '@/lib/utils'
import { apiFetch } from '@/lib/api'
import { ago, bits, bytes, dur, infra, level, LEVEL_COLOR, num, pct, rate, STATE_INFO, type Detail, type Proc, type ServerRow, type Settings } from './api'
import { Ring, TimeChart, type Series } from './TimeChart'
import { TerminalView } from './Terminal'
import { StateBadge } from './StateBadge'

const x8 = (v: (number | null)[]) => v.map((n) => (n == null ? null : n * 8))
type Tab = 'overview' | 'processes' | 'services' | 'storage' | 'network' | 'logs' | 'terminal'
const RANGES = ['15m', '1h', '6h', '24h'] as const

export function ServerPage({ id, onBack, onEdit, settings }: { id: number; onBack: () => void; onEdit: (s: ServerRow) => void; settings?: Settings }) {
  const [tab, setTab] = useSub<Tab>('infra.server', ['overview', 'processes', 'services', 'storage', 'network', 'logs', 'terminal'], 'overview')
  const q = useQuery({ queryKey: ['infra', 'detail', id], queryFn: () => infra.detail(id), refetchInterval: (qq) => (qq.state.data?.state === 'remote_only' ? 30000 : 2000) })
  const d = q.data
  if (q.error) return <ErrorBox error={q.error} retry={() => q.refetch()} />
  if (!d) return <Skeleton rows={5} />
  const s = d.server
  const inv = d.inventory ?? s.inventory ?? {}
  const termOk = s.transport === 'ssh' && !!settings?.allow_terminal
  const remoteOnly = d.state === 'remote_only'
  const tabs = [
    { id: 'overview' as const, label: 'Overview', icon: Activity, badge: <TabBadge n={d.alerts.length} /> },
    { id: 'processes' as const, label: 'Processes', icon: ListTree },
    { id: 'services' as const, label: 'Services', icon: ServerCog, badge: <TabBadge n={d.slow?.failed_services ?? 0} tone="warn" /> },
    { id: 'storage' as const, label: 'Storage', icon: HardDrive },
    { id: 'network' as const, label: 'Network', icon: Network },
    { id: 'logs' as const, label: 'Logs', icon: FileText },
    ...(termOk ? [{ id: 'terminal' as const, label: 'Terminal', icon: TerminalSquare }] : []),
  ]
  const cur = tab === 'terminal' && !termOk ? 'overview' : tab
  return (
    <div className="space-y-4">
      <div className="card-neo flex flex-wrap items-center gap-x-4 gap-y-2 rounded-2xl border border-border bg-surface px-4 py-3 shadow-card">
        <Button variant="ghost" size="sm" onClick={onBack} aria-label="Back to all servers"><ArrowLeft className="h-4 w-4" />All servers</Button>
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <h3 className="truncate text-lg font-extrabold text-gray-900">{s.name}</h3>
            <StateBadge state={d.state} />
            {d.live && d.state === 'ok' && <span className="inline-flex items-center gap-1 text-[11px] font-bold text-emerald-600"><span className="h-1.5 w-1.5 animate-pulse rounded-full bg-emerald-500 motion-reduce:animate-none" />live · 2 s</span>}
          </div>
          <div className="truncate text-xs text-gray-500">
            {s.transport === 'local' ? 'this server' : remoteOnly ? `${s.host} · ${(s.protocols ?? []).map((p) => `${p.toUpperCase()} ${p === 'rdp' ? s.rdp_port : p === 'vnc' ? s.vnc_port : s.port}`).join(' · ')}` : `${s.username}@${s.host}:${s.port}`}{inv.os ? ` · ${inv.os} ${inv.os_version ?? ''}` : ''}{inv.kernel ? ` · kernel ${inv.kernel}` : ''}
            {d.summary?.uptime_s != null ? ` · up ${dur(d.summary.uptime_s)}` : ''}{d.rtt_ms != null ? ` · ${d.rtt_ms} ms per collection` : ''}
          </div>
        </div>
        <Button variant="outline" size="sm" className="ms-auto" onClick={() => onEdit(s)}><Pencil className="h-3.5 w-3.5" />Edit</Button>
      </div>

      {d.error && d.state !== 'ok' && (
        <div role="alert" className="rounded-xl border border-red-300 bg-red-50 px-4 py-3 text-sm text-red-900">
          <b>{STATE_INFO[d.state]?.label ?? 'Error'}:</b> {d.error.message} <span className="text-xs text-red-700">(last success {ago(d.last_ok)}{d.failures ? `, ${d.failures} failed attempts, retrying with back-off` : ''})</span>
        </div>
      )}
      {d.state === 'hostkey_new' && <div role="status" className="rounded-xl border border-amber-300 bg-amber-50 px-4 py-3 text-sm text-amber-900">This server is not contacted until its host key is approved: press <b>Edit</b>, <b>Test connection</b>, then tick <b>I trust this key</b>.</div>}

      {remoteOnly ? (
        <div className="card-neo flex flex-col items-center gap-3 rounded-2xl border border-border bg-surface px-6 py-12 text-center shadow-card">
          <span className="flex h-14 w-14 items-center justify-center rounded-2xl bg-gradient-to-br from-sky-500 to-indigo-600 text-white shadow-md"><MonitorSmartphone className="h-7 w-7" /></span>
          <div className="text-lg font-extrabold text-gray-900">Reached, not monitored</div>
          <p className="max-w-lg text-sm text-gray-500">
            {s.os_family === 'linux' ? 'Monitoring is switched off for this server. Press Edit and tick “Monitor it” to see its CPU, memory, disks, processes and alerts here.'
              : 'Only Linux servers are monitored. This one is opened from the Remote Access tab; who may open it is set in the Access view.'}
          </p>
          <div className="flex flex-wrap justify-center gap-2">
            <Button size="sm" onClick={() => window.dispatchEvent(new CustomEvent('infra:view', { detail: 'remote' }))}><MonitorSmartphone className="h-3.5 w-3.5" />Open Remote Access</Button>
            <Button size="sm" variant="outline" onClick={() => onEdit(s)}><Pencil className="h-3.5 w-3.5" />Edit</Button>
          </div>
        </div>
      ) : <>
      <SubTabs id="infra-srv" label="Server views" value={cur} onChange={setTab} tabs={tabs} />
      {cur === 'overview' && <OverviewTab d={d} id={id} />}
      {cur === 'processes' && <ProcessesTab id={id} canSignal={!!settings?.allow_process_control} ncpu={inv.cpus ?? 1} memTotal={(d.fast?.mem?.total as number) ?? 0} />}
      {cur === 'services' && <ServicesTab id={id} />}
      {cur === 'storage' && <StorageTab d={d} />}
      {cur === 'network' && <NetworkTab d={d} />}
      {cur === 'logs' && <LogsTab id={id} />}
      {cur === 'terminal' && termOk && <Panel title="Terminal" icon={TerminalSquare} tone="from-slate-600 to-slate-800"><TerminalView serverId={id} serverName={s.name} /></Panel>}
      </>}
    </div>
  )
}

// ---- overview ----------------------------------------------------------------------------------------------------------------------
function OverviewTab({ d, id }: { d: Detail; id: number }) {
  const [range, setRange] = useState<(typeof RANGES)[number]>('15m')
  const h = useQuery({ queryKey: ['infra', 'hist', id, range], queryFn: () => infra.history(id, range), refetchInterval: range === '15m' ? 4000 : 30000 })
  const s = d.summary ?? {}
  const inv = d.inventory ?? d.server.inventory ?? {}
  const mem = d.fast?.mem ?? {}
  const cpu = d.fast?.cpu
  const col = useMemo(() => {
    const f = h.data?.fields ?? []
    const pts = h.data?.points ?? []
    const get = (name: string) => { const i = f.indexOf(name); return pts.map((p) => (i < 0 ? null : (p[i] as number | null))) }
    return { t: pts.map((p) => p[0] as number), get }
  }, [h.data])
  const charts: { title: string; icon: typeof Cpu; series: Series[]; max?: number; fmt: (v: number) => string; binary?: boolean }[] = useMemo(() => [
    { title: 'CPU', icon: Cpu, max: 100, fmt: (v: number) => `${v.toFixed(0)}%`, series: [{ name: 'Busy', color: 'blue', values: col.get('cpu') }, { name: 'I/O wait', color: 'orange', values: col.get('iowait') }] },
    { title: 'Memory', icon: MemoryStick, max: 100, fmt: (v: number) => `${v.toFixed(0)}%`, series: [{ name: 'Used', color: 'blue', values: col.get('mem') }, { name: 'Swap', color: 'orange', values: col.get('swap') }] },
    { title: 'Network', icon: Network, fmt: (v: number) => bits(v / 8), series: [{ name: 'In', color: 'blue', values: x8(col.get('rx')) }, { name: 'Out', color: 'orange', values: x8(col.get('tx')) }] },   // plotted in bits: round grid steps
    { title: 'Disk I/O', icon: HardDrive, binary: true, fmt: (v: number) => rate(v), series: [{ name: 'Read', color: 'blue', values: col.get('dr') }, { name: 'Write', color: 'orange', values: col.get('dw') }] },
    { title: 'Load (1 min)', icon: Activity, fmt: (v: number) => v.toFixed(1), series: [{ name: 'Load', color: 'blue', values: col.get('load1') }] },
    { title: 'Processes', icon: ListTree, fmt: (v: number) => v.toFixed(0), series: [{ name: 'Processes', color: 'blue', values: col.get('procs') }] },
  ], [col])
  const brk = cpu ? [['User', cpu.user + cpu.nice, 'bg-[#257de0]'], ['System', cpu.system + cpu.irq + cpu.softirq, 'bg-[#f47230]'], ['I/O wait', cpu.iowait, 'bg-[#00b894]'], ['Steal', cpu.steal, 'bg-[#f2a600]']] as [string, number, string][] : []
  return (
    <div className="space-y-4">
      {d.alerts.length > 0 && (
        <div className="space-y-1 rounded-xl border border-rose-300 bg-rose-50 px-4 py-2.5 text-sm">
          {d.alerts.map((a) => <div key={a.id} className="flex items-center gap-2"><span className="rounded-full px-1.5 text-[10px] font-bold uppercase text-white" style={{ background: a.severity === 'critical' ? LEVEL_COLOR.crit : LEVEL_COLOR.warn }}>{a.severity}</span><span className="text-gray-900">{a.message}</span><span className="ms-auto text-xs text-gray-500">{ago(a.started_at)}</span></div>)}
        </div>
      )}
      <div className="grid gap-4 xl:grid-cols-[minmax(0,1.15fr)_minmax(0,1fr)]">
        <Panel title="Right now" icon={Zap} tone="from-sky-500 to-indigo-500">
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
            <Ring value={s.cpu} label="CPU" sub={`${inv.cpus ?? '?'} cores${d.slow?.mhz ? ` · ${(d.slow.mhz / 1000).toFixed(1)} GHz` : ''}`} />
            <Ring value={s.mem} label="Memory" sub={`${bytes(mem.used as number)} of ${bytes(mem.total as number)}`} />
            <Ring value={s.swap} label="Swap" warn={40} crit={75} sub={mem.swap_total ? `of ${bytes(mem.swap_total as number)}` : 'none'} />
            <Ring value={s.disk} label="Fullest disk" sub={s.disk_mount ?? ''} />
          </div>
          {brk.length > 0 && (
            <div className="mt-4">
              <div className="mb-1 flex flex-wrap gap-x-3 gap-y-0.5 text-[11px] text-gray-600">
                {brk.map(([n, v, c]) => <span key={n} className="inline-flex items-center gap-1"><span className={cn('h-2 w-2.5 rounded-sm', c)} aria-hidden />{n} <b className="tabular-nums text-gray-900">{v.toFixed(1)}%</b></span>)}
              </div>
              <div className="flex h-3 w-full gap-[2px] overflow-hidden rounded-full bg-muted" role="img" aria-label="CPU time by kind">
                {brk.map(([n, v, c]) => v > 0.05 && <div key={n} className={cn('h-full first:rounded-s-full', c)} style={{ width: `${v}%`, transition: 'width .5s' }} />)}
              </div>
            </div>
          )}
          {(d.fast?.cores?.length ?? 0) > 1 && (
            <div className="mt-4">
              <div className="mb-1 text-[11px] font-bold uppercase tracking-wide text-gray-500">Per core</div>
              <div className="flex flex-wrap gap-1">
                {d.fast!.cores.map((c, i) => (
                  <div key={i} title={`CPU ${i}: ${c.toFixed(0)}%`} className="relative h-9 w-5 overflow-hidden rounded-md bg-muted">
                    <div className="absolute inset-x-0 bottom-0 transition-[height] duration-500" style={{ height: `${Math.max(2, c)}%`, background: c >= 90 ? LEVEL_COLOR.crit : c >= 75 ? LEVEL_COLOR.warn : '#257de0' }} />
                  </div>
                ))}
              </div>
            </div>
          )}
        </Panel>
        <div className="grid grid-cols-2 gap-3 self-start">
          <Kpi label="Load per core" icon={Activity} value={num(s.load_per_core, 2)} sub={`load ${num(d.fast?.load?.load1 as number, 2)} / ${num(d.fast?.load?.load5 as number, 2)} / ${num(d.fast?.load?.load15 as number, 2)}`} accent={LEVEL_COLOR[level((s.load_per_core ?? 0) * 100, 100, 200)]} />
          <Kpi label="Network" icon={Network} value={<span className="text-base">↓ {bits(s.rx)}</span>} sub={`↑ ${bits(s.tx)}`} accent="#257de0" />
          <Kpi label="Disk I/O" icon={HardDrive} value={<span className="text-base">R {rate(s.dr)}</span>} sub={`W ${rate(s.dw)}`} accent="#257de0" />
          <Kpi label="Processes" icon={ListTree} value={s.procs ?? '–'} sub={`${d.fast?.procs_running ?? 0} running · ${d.fast?.procs_blocked ?? 0} blocked${s.zombies ? ` · ${s.zombies} zombie` : ''}`} accent={s.zombies ? LEVEL_COLOR.warn : undefined} />
          <Kpi label="Uptime" icon={Timer} value={dur(s.uptime_s)} sub={inv.boot_time ? `since ${new Date(inv.boot_time * 1000).toLocaleDateString()}` : undefined} />
          <Kpi label={s.temp != null ? 'Hottest sensor' : 'I/O wait'} icon={s.temp != null ? Thermometer : Timer} value={s.temp != null ? `${s.temp.toFixed(0)} °C` : pct(s.iowait, 1)}
            sub={s.temp != null ? `I/O wait ${pct(s.iowait, 1)}` : `steal ${pct(s.steal, 1)}`} accent={LEVEL_COLOR[level(s.temp ?? s.iowait, s.temp != null ? 75 : 20, s.temp != null ? 90 : 40)]} />
        </div>
      </div>

      <Panel title="History" icon={Activity} tone="from-indigo-500 to-violet-500" actions={<Seg label="Time range" value={range} onChange={setRange} options={RANGES.map((r) => ({ id: r, label: r }))} />}
        sub={h.data?.resolution === '1m' ? 'one point per minute (averages; disk: maximum)' : 'every collection'}>
        <div className="grid gap-x-6 gap-y-5 md:grid-cols-2">
          {charts.map((c) => (
            <div key={c.title} className="min-w-0">
              <div className="mb-1 flex items-center gap-1.5 text-sm font-bold text-gray-800"><c.icon className="h-4 w-4 text-gray-400" aria-hidden />{c.title}</div>
              <TimeChart t={col.t} series={c.series} max={c.max} fmt={c.fmt} binary={c.binary} height={150} empty={h.isLoading ? 'Loading…' : 'Collecting data…'} />
            </div>
          ))}
        </div>
      </Panel>

      <div className="grid gap-4 lg:grid-cols-2">
        <Panel title="Busiest processes" icon={Cpu} tone="from-orange-500 to-rose-500">
          {(d.top ?? []).length === 0 ? <p className="py-4 text-center text-sm text-gray-400">Measuring…</p> : (
            <div className="space-y-1.5">
              {d.top!.map((p) => (
                <div key={p.pid} className="flex items-center gap-3 text-sm">
                  <span className="w-16 shrink-0 font-mono text-xs text-gray-500">{p.pid}</span>
                  <span className="min-w-0 flex-1 truncate font-semibold text-gray-900">{p.name}<span className="ms-1.5 text-xs font-normal text-gray-400">{p.user}</span></span>
                  <span className="w-28 shrink-0"><Meter v={(p.cpu ?? 0) / (inv.cpus || 1)} label={`${num(p.cpu, 0)}%`} /></span>
                  <span className="w-20 shrink-0 text-end text-xs tabular-nums text-gray-600">{bytes(p.rss)}</span>
                </div>
              ))}
            </div>
          )}
        </Panel>
        <Panel title="System" icon={ServerCog} tone="from-teal-500 to-emerald-500">
          <dl className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-4 gap-y-1 text-sm">
            {([['Host name', inv.hostname], ['Operating system', `${inv.os ?? ''} ${inv.os_version ?? ''}`], ['Kernel', `${inv.kernel ?? ''} ${inv.arch ?? ''}`], ['Processor', inv.cpu_model],
              ['CPUs', inv.cpus ? `${inv.cpus} logical${inv.cores ? `, ${inv.cores} cores` : ''}${inv.sockets ? `, ${inv.sockets} socket${inv.sockets > 1 ? 's' : ''}` : ''}` : ''],
              ['IP addresses', Object.entries(d.slow?.ifaces ?? {}).filter(([n]) => n !== 'lo').flatMap(([, m]) => m.addresses ?? []).map((a) => a.split('/')[0]).filter((a) => !a.startsWith('127.') && !a.startsWith('fe80') && a !== '::1').slice(0, 6).join(', ')],
              ['Memory', bytes(mem.total as number)], ['Platform', inv.virtualization || 'physical or unknown'], ['Init system', inv.init], ['Time zone', inv.timezone],
              ['SSH server', d.ssh?.server_version], ['Host key', d.server.host_key ? `${d.server.host_key_alg} ${d.server.host_key}` : '']] as [string, string | undefined][])
              .filter(([, v]) => v && v.trim()).map(([k, v]) => <Fragment key={k}><dt className="text-gray-500">{k}</dt><dd className="truncate font-medium text-gray-900" title={v}>{v}</dd></Fragment>)}
          </dl>
        </Panel>
      </div>
    </div>
  )
}

function Meter({ v, label }: { v: number; label: string }) {
  const c = v >= 90 ? LEVEL_COLOR.crit : v >= 70 ? LEVEL_COLOR.warn : '#257de0'
  return (
    <div className="flex items-center gap-2">
      <div className="h-1.5 min-w-0 flex-1 overflow-hidden rounded-full bg-muted"><div className="h-full rounded-full transition-[width] duration-500" style={{ width: `${Math.min(100, Math.max(1, v))}%`, background: c }} /></div>
      <span className="w-12 shrink-0 text-end text-xs tabular-nums text-gray-700">{label}</span>
    </div>
  )
}

// ---- processes ---------------------------------------------------------------------------------------------------------------------
const PSTATE: Record<string, [string, string]> = { R: ['running', 'bg-emerald-100 text-emerald-800'], S: ['sleeping', 'bg-slate-100 text-slate-600'], I: ['idle', 'bg-slate-100 text-slate-500'], D: ['disk wait', 'bg-amber-100 text-amber-800'], Z: ['zombie', 'bg-red-100 text-red-800'], T: ['stopped', 'bg-violet-100 text-violet-800'], t: ['traced', 'bg-violet-100 text-violet-800'] }
type SortKey = 'cpu' | 'rss' | 'name' | 'pid' | 'threads'

function ProcessesTab({ id, canSignal, ncpu, memTotal }: { id: number; canSignal: boolean; ncpu: number; memTotal: number }) {
  const q = useQuery({ queryKey: ['infra', 'procs', id], queryFn: () => infra.procs(id), refetchInterval: 2000 })
  const [filter, setFilter] = useState('')
  const [sort, setSort] = useState<SortKey>('cpu')
  const [tree, setTree] = useState(false)
  const [open, setOpen] = useState<number | null>(null)
  const procs = q.data?.procs ?? []
  const rows = useMemo(() => {
    const f = filter.trim().toLowerCase()
    const match = (p: Proc) => !f || p.name.toLowerCase().includes(f) || String(p.pid) === f || (p.user ?? '').toLowerCase() === f
    const cmp = (a: Proc, b: Proc) => sort === 'name' ? a.name.localeCompare(b.name) : sort === 'pid' ? a.pid - b.pid : sort === 'rss' ? b.rss - a.rss : sort === 'threads' ? b.threads - a.threads : (b.cpu ?? -1) - (a.cpu ?? -1) || b.rss - a.rss
    if (!tree) return procs.filter(match).sort(cmp).map((p) => ({ p, depth: 0 }))
    const kids = new Map<number, Proc[]>()
    const pids = new Set(procs.map((p) => p.pid))
    for (const p of procs) { const k = pids.has(p.ppid) ? p.ppid : 0; kids.set(k, [...(kids.get(k) ?? []), p]) }
    const out: { p: Proc; depth: number }[] = []
    const walk = (pid: number, depth: number) => { for (const c of (kids.get(pid) ?? []).sort(cmp)) { if (match(c) || f === '') out.push({ p: c, depth }); if (depth < 30) walk(c.pid, depth + 1) } }
    walk(0, 0)
    return f ? out.filter((r) => match(r.p)) : out
  }, [procs, filter, sort, tree])
  const shown = rows.slice(0, 400)
  const hd = (k: SortKey, label: string, cls = '') => (
    <th className={cn('px-3 py-2 font-semibold', cls)}><button type="button" onClick={() => setSort(k)} className={cn('hover:opacity-80', sort === k && 'underline decoration-2 underline-offset-4')} aria-pressed={sort === k}>{label}{sort === k ? ' ▾' : ''}</button></th>
  )
  if (q.error) return <ErrorBox error={q.error} />
  return (
    <Panel title={`Processes${procs.length ? ` (${procs.length})` : ''}`} icon={ListTree} tone="from-orange-500 to-amber-500"
      actions={<>
        <div className="relative"><Search className="pointer-events-none absolute start-2.5 top-2.5 h-4 w-4 text-gray-400" /><Input value={filter} onChange={(e) => setFilter(e.target.value)} placeholder="Name, PID or user" className="h-9 w-52 ps-8" aria-label="Filter processes" /></div>
        <Seg label="View" value={tree ? 'tree' : 'list'} onChange={(v) => setTree(v === 'tree')} options={[{ id: 'list', label: 'List' }, { id: 'tree', label: <span className="inline-flex items-center gap-1"><GitFork className="h-3 w-3" />Tree</span> }]} />
      </>}
      sub={`CPU is per core, like top (two busy cores = 200%). Refreshed every 2 s while this view is open.`}>
      {!q.data ? <Skeleton rows={6} /> : (
        <div className="overflow-x-auto rounded-xl border border-border">
          <table className="w-full min-w-[760px] text-sm">
            <thead className="bg-muted/60 text-xs text-gray-500"><tr>{hd('pid', 'PID')}{hd('name', 'Process', 'text-start')}<th className="px-3 py-2 font-semibold">User</th><th className="px-3 py-2 font-semibold">State</th>{hd('cpu', 'CPU')}{hd('rss', 'Memory')}{hd('threads', 'Threads')}<th className="px-3 py-2 font-semibold">Started</th></tr></thead>
            <tbody>
              {shown.map(({ p, depth }) => {
                const st = PSTATE[p.state] ?? [p.state, 'bg-slate-100 text-slate-600']
                return (
                  <Fragment key={`${p.pid}`}>
                    <tr onClick={() => setOpen(open === p.pid ? null : p.pid)} className={cn('cursor-pointer border-t border-border transition-colors hover:bg-primary/5', open === p.pid && 'bg-primary/5')}>
                      <td className="px-3 py-1.5 font-mono text-xs text-gray-500">{p.pid}</td>
                      <td className="max-w-[18rem] px-3 py-1.5 font-semibold text-gray-900"><div className={cn('truncate', tree && 'text-start')} style={tree ? { paddingInlineStart: `${depth * 1.1}rem` } : undefined}>{depth > 0 && <span className="me-1 text-gray-300">└</span>}{p.name}</div></td>
                      <td className="px-3 py-1.5 text-xs text-gray-600">{p.user ?? '–'}</td>
                      <td className="px-3 py-1.5"><span className={cn('rounded-full px-1.5 py-0.5 text-[10px] font-bold', st[1])}>{st[0]}</span></td>
                      <td className="w-36 px-3 py-1.5"><Meter v={(p.cpu ?? 0) / ncpu} label={p.cpu == null ? '…' : `${p.cpu.toFixed(1)}%`} /></td>
                      <td className="w-36 px-3 py-1.5"><Meter v={memTotal ? (100 * p.rss) / memTotal : 0} label={bytes(p.rss, 0)} /></td>
                      <td className="px-3 py-1.5 text-xs tabular-nums">{p.threads}</td>
                      <td className="px-3 py-1.5 text-xs text-gray-500">{p.started ? ago(p.started) : '–'}</td>
                    </tr>
                    {open === p.pid && <tr className="bg-muted/30"><td colSpan={8} className="px-4 py-3"><ProcDetail id={id} p={p} canSignal={canSignal} /></td></tr>}
                  </Fragment>
                )
              })}
            </tbody>
          </table>
          {rows.length > shown.length && <div className="border-t border-border px-3 py-2 text-center text-xs text-gray-500">Showing {shown.length} of {rows.length}: type in the filter to narrow.</div>}
          {rows.length === 0 && <div className="py-6 text-center text-sm text-gray-400">No process matches.</div>}
        </div>
      )}
    </Panel>
  )
}

function ProcDetail({ id, p, canSignal }: { id: number; p: Proc; canSignal: boolean }) {
  const qc = useQueryClient()
  const det = useQuery({ queryKey: ['infra', 'procd', id, p.pid], queryFn: () => apiFetch<{ cmdline: string; cwd: string; exe: string; fds: number | null; status: Record<string, string>; io: Record<string, number>; limits: string[]; children: number[] }>(`/api/infra/servers/${id}/processes/${p.pid}`), retry: false })
  const signal = async (sig: string) => {
    if (!(await confirmDialog({ title: `Send ${sig} to ${p.name}?`, message: `Process ${p.pid} (${p.name}) on this server. ${sig === 'KILL' ? 'KILL cannot be caught: the process stops at once, without cleaning up.' : sig === 'TERM' ? 'TERM asks the process to exit cleanly.' : ''}`, confirmLabel: `Send ${sig}`, destructive: sig === 'KILL' || sig === 'TERM' }))) return
    try {
      const r = await infra.post<{ ok: boolean; output: string }>(`/api/infra/servers/${id}/processes/${p.pid}/signal`, { signal: sig })
      if (r.ok) toast.success(`${sig} sent to ${p.pid}`); else toast.error(r.output || 'The signal was refused')
      void qc.invalidateQueries({ queryKey: ['infra', 'procs', id] })
    } catch (e) { toast.error((e as Error).message) }
  }
  if (det.error) return <p className="text-sm text-gray-500">{(det.error as Error).message}</p>
  if (!det.data) return <p className="text-sm text-gray-400">Reading…</p>
  const x = det.data
  return (
    <div className="space-y-2 text-start text-xs">
      <div className="break-all rounded-lg bg-slate-900 px-3 py-2 font-mono text-[11px] text-slate-100 scheme-light">{x.cmdline || `[${p.name}]`}</div>
      <div className="grid gap-x-6 gap-y-1 sm:grid-cols-3">
        <span><b className="text-gray-500">Parent PID</b> {p.ppid}</span><span><b className="text-gray-500">Open files</b> {x.fds ?? 'no permission'}</span><span><b className="text-gray-500">Nice</b> {p.nice}</span>
        <span className="truncate" title={x.exe}><b className="text-gray-500">Program</b> {x.exe || '–'}</span><span className="truncate" title={x.cwd}><b className="text-gray-500">Directory</b> {x.cwd || '–'}</span>
        <span><b className="text-gray-500">CPU time</b> {dur(p.cpu_time_s)}</span>
        {x.status.VmSwap && <span><b className="text-gray-500">In swap</b> {x.status.VmSwap}</span>}
        {x.io.read_bytes != null && <span><b className="text-gray-500">Disk read / written</b> {bytes(x.io.read_bytes)} / {bytes(x.io.write_bytes)}</span>}
        {x.status.voluntary_ctxt_switches && <span><b className="text-gray-500">Context switches</b> {x.status.voluntary_ctxt_switches} + {x.status.nonvoluntary_ctxt_switches} forced</span>}
        {x.children.length > 0 && <span><b className="text-gray-500">Children</b> {x.children.length}</span>}
        {x.limits.map((l) => <span key={l} className="text-gray-500">{l}</span>)}
      </div>
      {canSignal ? (
        <div className="flex flex-wrap gap-1.5 pt-1">
          {['TERM', 'HUP', 'STOP', 'CONT', 'KILL'].map((sg) => <Button key={sg} size="sm" variant={sg === 'KILL' ? 'danger' : 'outline'} onClick={() => signal(sg)}>{sg}</Button>)}
        </div>
      ) : <p className="text-gray-400">Sending signals is turned off (Infrastructure settings).</p>}
    </div>
  )
}

// ---- services ----------------------------------------------------------------------------------------------------------------------
function ServicesTab({ id }: { id: number }) {
  const q = useQuery({ queryKey: ['infra', 'svc', id], queryFn: () => apiFetch<{ init: string; services: { name: string; active: string; sub: string; description: string; enabled: string; failed: boolean; load: string }[]; can_control: boolean }>(`/api/infra/servers/${id}/services`), refetchInterval: 30000 })
  const [show, setShow] = useState<'all' | 'running' | 'failed'>('all')
  const [filter, setFilter] = useState('')
  const [open, setOpen] = useState<string | null>(null)
  const [out, setOut] = useState<string>('')
  const [busy, setBusy] = useState('')
  const list = (q.data?.services ?? []).filter((s) => (show === 'all' || (show === 'failed' ? s.failed : s.sub === 'running')) && (!filter || s.name.toLowerCase().includes(filter.toLowerCase()) || s.description.toLowerCase().includes(filter.toLowerCase())))
  const nFailed = (q.data?.services ?? []).filter((s) => s.failed).length
  const toggle = async (name: string) => {
    if (open === name) { setOpen(null); return }
    setOpen(name); setOut('Reading…')
    try { setOut((await apiFetch<{ output: string }>(`/api/infra/servers/${id}/services/${encodeURIComponent(name)}`)).output || '(no output)') } catch (e) { setOut((e as Error).message) }
  }
  const act = async (name: string, action: string) => {
    if (!(await confirmDialog({ title: `${action[0].toUpperCase()}${action.slice(1)} ${name}?`, message: `This runs “${action}” for the service ${name} on the server${action === 'stop' ? ': whatever it provides stops until it is started again' : ''}.`, confirmLabel: action, destructive: action === 'stop' || action === 'restart' }))) return
    setBusy(name)
    try {
      const r = await infra.post<{ ok: boolean; output: string }>(`/api/infra/servers/${id}/services/${encodeURIComponent(name)}`, { action })
      if (r.ok) toast.success(`${name}: ${action} done`); else toast.error(r.output || `${action} failed`, { duration: 9000 })
      void q.refetch()
      if (open === name) setOut('')
    } catch (e) { toast.error((e as Error).message) } finally { setBusy('') }
  }
  if (q.error) return <ErrorBox error={q.error} retry={() => q.refetch()} />
  return (
    <Panel title={`Services${q.data ? ` (${q.data.services.length}, ${q.data.init})` : ''}`} icon={ServerCog} tone="from-violet-500 to-fuchsia-500"
      actions={<>
        <Input value={filter} onChange={(e) => setFilter(e.target.value)} placeholder="Find a service" className="h-9 w-44" aria-label="Find a service" />
        <Seg label="Show" value={show} onChange={setShow} options={[{ id: 'all', label: 'All' }, { id: 'running', label: 'Running' }, { id: 'failed', label: `Failed${nFailed ? ` (${nFailed})` : ''}` }]} />
        <Button size="sm" variant="outline" onClick={() => q.refetch()} aria-label="Refresh"><RefreshCw className={cn('h-3.5 w-3.5', q.isFetching && 'animate-spin')} /></Button>
      </>}
      sub={q.data && !q.data.can_control ? 'Starting and stopping services is turned off (Infrastructure settings).' : undefined}>
      {!q.data ? <Skeleton rows={6} /> : (
        <div className="overflow-hidden rounded-xl border border-border">
          {list.length === 0 && <div className="py-6 text-center text-sm text-gray-400">No service matches.</div>}
          {list.map((s) => (
            <div key={s.name} className="border-t border-border first:border-0">
              <div className="flex flex-wrap items-center gap-3 px-3 py-2 text-sm hover:bg-primary/5">
                <span className={cn('h-2.5 w-2.5 shrink-0 rounded-full')} style={{ background: s.failed ? LEVEL_COLOR.crit : s.active === 'active' ? LEVEL_COLOR.ok : LEVEL_COLOR.none }} aria-hidden />
                <button type="button" onClick={() => toggle(s.name)} className="min-w-0 flex-1 text-start">
                  <span className="font-semibold text-gray-900">{s.name}</span>
                  {s.description && <span className="ms-2 text-xs text-gray-500">{s.description}</span>}
                </button>
                <span className={cn('rounded-full px-2 py-0.5 text-[10px] font-bold', s.failed ? 'bg-red-100 text-red-800' : s.active === 'active' ? 'bg-emerald-100 text-emerald-800' : 'bg-slate-100 text-slate-600')}>{s.sub || s.active}</span>
                {s.enabled && <span className="w-16 text-[11px] text-gray-500">{s.enabled}</span>}
                {q.data.can_control && (
                  <span className="flex gap-1">
                    {s.active === 'active'
                      ? <><Button size="sm" variant="outline" disabled={!!busy} onClick={() => act(s.name, 'restart')} title="Restart"><RotateCcw className="h-3.5 w-3.5" /></Button><Button size="sm" variant="outline" disabled={!!busy} onClick={() => act(s.name, 'stop')} title="Stop"><Square className="h-3.5 w-3.5" /></Button></>
                      : <Button size="sm" variant="outline" disabled={!!busy} onClick={() => act(s.name, 'start')} title="Start"><Play className="h-3.5 w-3.5" /></Button>}
                  </span>
                )}
              </div>
              {open === s.name && <pre className="scheme-light max-h-72 overflow-auto bg-slate-900 px-4 py-3 font-mono text-[11px] leading-relaxed text-slate-100">{out}</pre>}
            </div>
          ))}
        </div>
      )}
    </Panel>
  )
}

// ---- storage -----------------------------------------------------------------------------------------------------------------------
function StorageTab({ d }: { d: Detail }) {
  const fss = d.slow?.filesystems ?? []
  const disks = d.fast?.disks ?? []
  return (
    <div className="space-y-4">
      <Panel title={`Filesystems (${fss.length})`} icon={HardDrive} tone="from-emerald-500 to-teal-500" sub="Space and inodes (a disk can be “full” with free space when it runs out of inodes).">
        <div className="grid gap-3 md:grid-cols-2">
          {fss.map((f) => (
            <div key={f.mount + f.device} className="rounded-xl border border-border p-3">
              <div className="flex items-baseline gap-2">
                <span className="truncate font-mono text-sm font-bold text-gray-900">{f.mount}</span>
                <span className="truncate text-[11px] text-gray-500">{f.device} · {f.fstype}{f.read_only ? ' · read-only' : ''}</span>
                <span className="ms-auto text-sm font-extrabold tabular-nums" style={{ color: f.read_only ? undefined : LEVEL_COLOR[level(f.used_pct, 80, 90)] }}>{f.used_pct.toFixed(0)}%</span>
              </div>
              <div className="mt-1.5 h-2.5 overflow-hidden rounded-full bg-muted"><div className="h-full rounded-full" style={{ width: `${f.used_pct}%`, background: f.read_only ? LEVEL_COLOR.none : LEVEL_COLOR[level(f.used_pct, 80, 90)] === LEVEL_COLOR.ok ? '#257de0' : LEVEL_COLOR[level(f.used_pct, 80, 90)] }} /></div>
              <div className="mt-1 flex justify-between text-[11px] text-gray-500"><span>{bytes(f.used)} used of {bytes(f.total)}</span><span>{bytes(f.free)} free{f.inodes_used_pct != null ? ` · inodes ${f.inodes_used_pct.toFixed(0)}%` : ''}</span></div>
            </div>
          ))}
          {fss.length === 0 && <p className="text-sm text-gray-400">Measuring…</p>}
        </div>
      </Panel>
      <Panel title="Disk activity" icon={Activity} tone="from-sky-500 to-blue-500" sub="Busy % is the share of time the disk was working; a disk near 100% is the bottleneck even when throughput looks low.">
        <div className="overflow-x-auto rounded-xl border border-border">
          <table className="w-full min-w-[640px] text-sm">
            <thead className="bg-muted/60 text-xs text-gray-500"><tr>{['Disk', 'Read', 'Write', 'Reads/s', 'Writes/s', 'Busy', 'Wait per I/O'].map((h) => <th key={h} className="px-3 py-2 font-semibold">{h}</th>)}</tr></thead>
            <tbody>
              {disks.map((k) => (
                <tr key={k.name} className="border-t border-border">
                  <td className="px-3 py-1.5 font-mono font-bold">{k.name}</td><td className="px-3 py-1.5 tabular-nums">{rate(k.read_bps)}</td><td className="px-3 py-1.5 tabular-nums">{rate(k.write_bps)}</td>
                  <td className="px-3 py-1.5 tabular-nums">{num(k.read_iops, 0)}</td><td className="px-3 py-1.5 tabular-nums">{num(k.write_iops, 0)}</td>
                  <td className="w-40 px-3 py-1.5"><Meter v={k.util_pct ?? 0} label={pct(k.util_pct)} /></td><td className="px-3 py-1.5 tabular-nums">{k.await_ms == null ? '–' : `${k.await_ms.toFixed(1)} ms`}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {disks.length === 0 && <div className="py-6 text-center text-sm text-gray-400">No block devices visible.</div>}
        </div>
      </Panel>
    </div>
  )
}

// ---- network -----------------------------------------------------------------------------------------------------------------------
function NetworkTab({ d }: { d: Detail }) {
  const ifs = (d.fast?.net ?? []).slice().sort((a, b) => (b.rx_bps ?? 0) + (b.tx_bps ?? 0) - (a.rx_bps ?? 0) - (a.tx_bps ?? 0))
  const meta = d.slow?.ifaces ?? {}
  const tcp = d.slow?.tcp ?? {}
  const snmp = d.slow?.snmp ?? {}
  const ports = d.slow?.listening ?? []
  return (
    <div className="space-y-4">
      <Panel title="Interfaces" icon={Network} tone="from-blue-500 to-indigo-500">
        <div className="overflow-x-auto rounded-xl border border-border">
          <table className="w-full min-w-[720px] text-sm">
            <thead className="bg-muted/60 text-xs text-gray-500"><tr>{['Interface', 'State', 'Speed', 'Addresses', 'In', 'Out', 'Errors / drops'].map((h) => <th key={h} className="px-3 py-2 font-semibold">{h}</th>)}</tr></thead>
            <tbody>
              {ifs.map((i) => {
                const m = meta[i.name] ?? {}
                const bad = (i.err_per_s ?? 0) > 0 || (i.drop_per_s ?? 0) > 0
                return (
                  <tr key={i.name} className="border-t border-border">
                    <td className="px-3 py-1.5 font-mono font-bold">{i.name}</td>
                    <td className="px-3 py-1.5"><span className={cn('rounded-full px-1.5 py-0.5 text-[10px] font-bold', m.state === 'up' ? 'bg-emerald-100 text-emerald-800' : m.state === 'down' ? 'bg-red-100 text-red-800' : 'bg-slate-100 text-slate-600')}>{m.state ?? '–'}</span></td>
                    <td className="px-3 py-1.5 text-xs">{m.speed_mbps ? (m.speed_mbps >= 1000 ? `${m.speed_mbps / 1000} Gbit/s` : `${m.speed_mbps} Mbit/s`) : '–'}</td>
                    <td className="max-w-[16rem] truncate px-3 py-1.5 font-mono text-[11px]" title={(m.addresses ?? []).join(', ')}>{(m.addresses ?? []).join(', ') || '–'}</td>
                    <td className="px-3 py-1.5 tabular-nums">{bits(i.rx_bps)}<div className="text-[10px] text-gray-400">{bytes(i.rx_bytes)} total</div></td>
                    <td className="px-3 py-1.5 tabular-nums">{bits(i.tx_bps)}<div className="text-[10px] text-gray-400">{bytes(i.tx_bytes)} total</div></td>
                    <td className={cn('px-3 py-1.5 text-xs tabular-nums', bad && 'font-bold text-red-700')}>{i.rx_errors + i.tx_errors} / {i.rx_drop + i.tx_drop}{bad ? ' (now)' : ''}</td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      </Panel>
      <div className="grid gap-4 lg:grid-cols-2">
        <Panel title="TCP connections" icon={Activity} tone="from-cyan-500 to-sky-500" sub={snmp.tcp_RetransSegs != null && snmp.tcp_OutSegs ? `retransmitted ${(100 * snmp.tcp_RetransSegs / snmp.tcp_OutSegs).toFixed(2)}% of segments since boot` : undefined}>
          <div className="flex flex-wrap gap-2">
            {Object.entries(tcp).sort((a, b) => b[1] - a[1]).map(([k, v]) => (
              <div key={k} className="rounded-xl border border-border px-3 py-2 text-center"><div className="text-lg font-extrabold tabular-nums text-gray-900">{v}</div><div className="text-[10px] font-bold uppercase tracking-wide text-gray-500">{k.replace('_', ' ')}</div></div>
            ))}
            {Object.keys(tcp).length === 0 && <p className="text-sm text-gray-400">Measuring…</p>}
          </div>
        </Panel>
        <Panel title={`Listening ports (${ports.length})`} icon={Network} tone="from-teal-500 to-cyan-500" sub="open to: all = every address, local = this machine only">
          <div className="flex flex-wrap gap-1.5">
            {ports.map((p) => <span key={p.proto + p.port} className={cn('rounded-lg border px-2 py-0.5 font-mono text-xs', p.scope === 'all' ? 'border-amber-300 bg-amber-50 text-amber-900' : 'border-border text-gray-700')} title={`${p.proto.toUpperCase()} ${p.port}, open to ${p.scope}`}>{p.proto === 'udp' ? 'udp/' : ''}{p.port}</span>)}
          </div>
        </Panel>
      </div>
    </div>
  )
}

// ---- logs --------------------------------------------------------------------------------------------------------------------------
function LogsTab({ id }: { id: number }) {
  const [source, setSource] = useState('')
  const [lines, setLines] = useState(200)
  const [follow, setFollow] = useState(true)
  const [find, setFind] = useState('')
  const src = useQuery({ queryKey: ['infra', 'logsrc', id], queryFn: () => apiFetch<{ sources: { id: string; label: string }[] }>(`/api/infra/servers/${id}/logs`) })
  const cur = source || src.data?.sources[0]?.id || ''
  const q = useQuery({
    queryKey: ['infra', 'log', id, cur, lines], enabled: !!cur, refetchInterval: follow ? 3000 : false,
    queryFn: () => apiFetch<{ lines: string[] }>(`/api/infra/servers/${id}/logs?source=${encodeURIComponent(cur)}&lines=${lines}`),
  })
  const shown = (q.data?.lines ?? []).filter((l) => !find || l.toLowerCase().includes(find.toLowerCase()))
  const tone = (l: string) => (/\b(error|err|fatal|crit|critical|panic|fail(ed)?|denied|segfault|oom)\b/i.test(l) ? 'text-rose-300' : /\b(warn(ing)?)\b/i.test(l) ? 'text-amber-300' : 'text-slate-200')
  return (
    <Panel title="Logs" icon={FileText} tone="from-slate-500 to-slate-700"
      actions={<>
        <select value={cur} onChange={(e) => setSource(e.target.value)} className="h-9 max-w-[20rem] rounded-xl border border-border bg-surface px-2 text-sm" aria-label="Log">
          {(src.data?.sources ?? []).map((s) => <option key={s.id} value={s.id}>{s.label}</option>)}
        </select>
        <Seg label="Lines" value={String(lines)} onChange={(v) => setLines(Number(v))} options={['100', '200', '500', '2000'].map((n) => ({ id: n, label: n }))} />
        <Input value={find} onChange={(e) => setFind(e.target.value)} placeholder="Filter lines" className="h-9 w-40" aria-label="Filter lines" />
        <label className="flex items-center gap-1.5 text-xs font-semibold text-gray-700"><input type="checkbox" checked={follow} onChange={(e) => setFollow(e.target.checked)} className="h-4 w-4 accent-primary" />Follow</label>
      </>}
      sub="Only system logs found on the server and the paths an administrator added can be read.">
      {q.error ? <ErrorBox error={q.error} /> : (
        <pre className="scheme-light h-[min(60vh,560px)] overflow-auto rounded-xl bg-[#0d1117] px-4 py-3 font-mono text-[11.5px] leading-relaxed" ref={(el) => { if (el && follow) el.scrollTop = el.scrollHeight }}>
          {!q.data ? <span className="text-slate-400">Reading…</span> : shown.length === 0 ? <span className="text-slate-400">{find ? 'No line matches the filter.' : 'The log is empty.'}</span> : shown.map((l, i) => <div key={i} className={tone(l)}>{l || ' '}</div>)}
        </pre>
      )}
    </Panel>
  )
}
