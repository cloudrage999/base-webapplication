// Remote Access: the servers an administrator shared with you, and your open sessions (terminal, files, desktop) as tabs.
import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { ArrowLeftRight, FolderOpen, PanelRightClose, PanelRightOpen, Upload, Monitor, MonitorSmartphone, Search, Server, ShieldCheck, SquareTerminal, X } from 'lucide-react'
import { SlidingTabs } from '@/components/ui/SlidingTabs'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { apiFetch } from '@/lib/api'
import { cn } from '@/lib/utils'
import { InfoTip } from '@/components/ui/hint'
import { TerminalView } from '@/features/infra/Terminal'
import { Desktop } from './Desktop'
import { Files } from './Files'

interface RServer { id: number; name: string; host: string; os_family: 'linux' | 'windows' | 'other'; os?: string; os_version?: string; tags: string[]; protocols: ('ssh' | 'rdp' | 'vnc')[]; files: boolean; desktop_files?: boolean; clipboard?: boolean; expires_at: number | null; state?: string; summary: { cpu?: number | null; mem?: number | null }; needs_host_key: boolean }
interface Mine { servers: RServer[]; enabled: boolean; is_admin: boolean; gateway: boolean | null; max_upload_mb: number }
type Kind = 'ssh' | 'rdp' | 'vnc' | 'files'
interface Session { key: string; server: RServer | null; kind: Kind | 'transfer' }
const KIND: Record<Kind, { label: string; icon: typeof Monitor; tone: string }> = {
  ssh: { label: 'Terminal', icon: SquareTerminal, tone: 'from-slate-600 to-slate-800' },
  files: { label: 'Files', icon: FolderOpen, tone: 'from-amber-500 to-orange-500' },
  rdp: { label: 'Desktop', icon: Monitor, tone: 'from-sky-500 to-indigo-500' },
  vnc: { label: 'VNC desktop', icon: MonitorSmartphone, tone: 'from-violet-500 to-fuchsia-500' },
}

/** Two servers side by side: drag files from one to the other (copied server to server), onto a folder to move, or to the desktop. */
function TransferView({ servers, maxMb }: { servers: RServer[]; maxMb: number }) {
  const withFiles = servers.filter((s) => s.files)
  const [left, setLeft] = useState(withFiles[0]?.id ?? 0)
  const [right, setRight] = useState(withFiles[1]?.id ?? withFiles[0]?.id ?? 0)
  const pane = (sid: number, set: (n: number) => void, label: string) => {
    const srv = withFiles.find((x) => x.id === sid)
    return (
      <div className="flex min-h-0 min-w-0 flex-1 flex-col gap-2 rounded-2xl border border-border bg-surface/70 p-3 shadow-card">
        <label className="flex items-center gap-2 text-xs font-bold text-gray-600">{label}
          <select aria-label={label} value={sid} onChange={(e) => set(Number(e.target.value))} className="h-9 min-w-0 flex-1 rounded-xl border border-border bg-surface px-2 text-sm font-semibold text-gray-900">
            {withFiles.map((x) => <option key={x.id} value={x.id}>{x.name} ({x.host})</option>)}
          </select>
        </label>
        {srv ? <Files key={sid} serverId={sid} serverName={srv.name} maxMb={maxMb} compact /> : <p className="p-6 text-center text-sm text-gray-400">No server with file access.</p>}
      </div>
    )
  }
  return (
    <div className="flex h-full min-h-0 flex-col gap-2">
      <p className="flex items-center gap-1 text-xs font-semibold text-gray-600">Drag a file across to copy it<InfoTip text="Copied server to server; drag out of the browser to save it on your computer." /></p>
      <div className="flex min-h-0 flex-1 gap-3">{pane(left, setLeft, 'Left')}<span className="hidden self-center text-primary lg:block"><ArrowLeftRight className="h-6 w-6" /></span>{pane(right, setRight, 'Right')}</div>
    </div>
  )
}

/** Terminal with an optional Files panel beside it. Files dropped on the terminal are uploaded into the folder the panel shows. */
function SshSession({ server, maxMb }: { server: RServer; maxMb: number }) {
  const [side, setSide] = useState(false)
  const [drag, setDrag] = useState(false)
  const [incoming, setIncoming] = useState<{ id: number; files: File[] } | null>(null)
  const can = server.files
  return (
    <div className="relative flex h-full min-h-0 gap-3"
      onDragOver={(e) => { if (e.defaultPrevented) { setDrag(false); return } if (can && e.dataTransfer.types.includes('Files')) { e.preventDefault(); setDrag(true) } }}
      onDragLeave={(e) => { if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setDrag(false) }}
      onDrop={(e) => { setDrag(false); if (e.defaultPrevented || !can || !e.dataTransfer.files.length) return; e.preventDefault(); setSide(true); setIncoming({ id: Date.now(), files: Array.from(e.dataTransfer.files) }) }}>
      <div className="relative min-w-0 flex-1">
        <TerminalView serverId={server.id} serverName={server.name} remote autoConnect height="calc(100vh - 19rem)"
          actions={can && <Button size="sm" variant={side ? 'default' : 'outline'} onClick={() => setSide((v) => !v)} aria-pressed={side} title={side ? 'Hide the files panel' : 'Files of this server'}>
            {side ? <PanelRightClose className="h-3.5 w-3.5" /> : <PanelRightOpen className="h-3.5 w-3.5" />}Files</Button>} />
        {drag && <div className="pointer-events-none absolute inset-0 z-20 grid place-items-center rounded-2xl bg-sky-500/20 ring-4 ring-sky-400"><span className="inline-flex items-center gap-2 rounded-xl bg-white/90 px-4 py-2 text-base font-extrabold text-sky-800 shadow"><Upload className="h-5 w-5" />Drop to upload to {server.name}</span></div>}
      </div>
      {side && <div className="w-[min(42%,560px)] min-w-[320px] shrink-0"><Files serverId={server.id} serverName={server.name} maxMb={maxMb} incoming={incoming} compact /></div>}
    </div>
  )
}

function OsBadge({ s }: { s: RServer }) {
  const win = s.os_family === 'windows'
  return <span className={cn('flex h-11 w-11 shrink-0 items-center justify-center rounded-2xl bg-gradient-to-br text-white shadow-md', win ? 'from-sky-500 to-blue-700' : s.os_family === 'linux' ? 'from-amber-500 to-orange-600' : 'from-slate-500 to-slate-700')}>
    {win ? <Monitor className="h-5 w-5" /> : <Server className="h-5 w-5" />}
  </span>
}

export function RemoteTab({ embedded = false }: { embedded?: boolean } = {}) {
  const q = useQuery({ queryKey: ['remote', 'mine'], queryFn: () => apiFetch<Mine>('/api/remote/servers'), refetchInterval: 30000 })
  const [sessions, setSessions] = useState<Session[]>([])
  const [active, setActive] = useState('home')
  const [find, setFind] = useState('')
  const open = (server: RServer | null, kind: Kind | 'transfer') => {
    const key = `${server?.id ?? 'x'}-${kind}-${Date.now()}`
    setSessions((s) => [...s, { key, server, kind }]); setActive(key)
  }
  const close = (key: string) => { setSessions((s) => s.filter((x) => x.key !== key)); setActive((a) => (a === key ? 'home' : a)) }
  const d = q.data
  const list = (d?.servers ?? []).filter((s) => !find || `${s.name} ${s.host} ${s.tags.join(' ')} ${s.os ?? ''}`.toLowerCase().includes(find.toLowerCase()))
  const tabs = [
    { id: 'home', label: 'Servers', icon: Server },
    ...sessions.map((s) => ({ id: s.key, icon: s.kind === 'transfer' ? ArrowLeftRight : KIND[s.kind].icon, label: <span className="inline-flex items-center gap-1.5">{s.server?.name ?? 'Transfer'}<span className="text-[10px] font-semibold opacity-70">{s.kind === 'transfer' ? 'two servers' : KIND[s.kind].label}</span>
      <span role="button" tabIndex={-1} aria-label={`Close ${s.server?.name ?? 'Transfer'}`} onClick={(e) => { e.stopPropagation(); close(s.key) }} className="ms-1 rounded-full p-0.5 hover:bg-black/15"><X className="h-3 w-3" /></span></span> })),
  ]
  return (
    <div className="space-y-4">
      {tabs.length > 1 && <SlidingTabs idPrefix="remote" ariaLabel="Remote sessions" value={active} onChange={setActive} tabs={tabs} className="sub-tabs !w-fit max-w-full" tabClassName="!flex-none !px-4 !py-2.5" />}
      <div className={cn(active !== 'home' && 'hidden')}>
        {d && !d.enabled && <div role="status" className="mb-3 rounded-xl border border-amber-300 bg-amber-50 px-4 py-3 text-sm text-amber-900">Remote sessions are turned off.{d.is_admin ? ' Turn them on in Settings.' : ' Ask an administrator.'}</div>}
        {d?.gateway === false && <div role="status" className="mb-3 rounded-xl border border-amber-300 bg-amber-50 px-4 py-3 text-sm text-amber-900">Desktops are unavailable: the desktop gateway is not answering. Terminals and files still work.</div>}
        {!d ? <div className="h-40 animate-pulse rounded-2xl bg-muted/60" /> : d.servers.length === 0 ? (
          <div className="card-neo flex flex-col items-center gap-2 rounded-2xl border border-border bg-surface px-6 py-12 text-center shadow-card">
            <ShieldCheck className="h-10 w-10 text-primary" />
            <div className="text-lg font-extrabold text-gray-900">No server shared with you yet</div>
            <p className="max-w-md text-sm text-gray-500">{d.is_admin ? 'Add servers in the Servers view, then give access in the Access view.' : 'Ask an administrator for access.'}</p>
          </div>
        ) : (<>
          <div className="mb-3 flex flex-wrap items-center gap-2">
            {d.servers.length > 6 && <div className="relative w-72"><Search className="pointer-events-none absolute start-2.5 top-2.5 h-4 w-4 text-gray-400" /><Input value={find} onChange={(e) => setFind(e.target.value)} placeholder="Find a server" className="ps-8" aria-label="Find a server" /></div>}
            {d.servers.filter((x) => x.files).length >= 1 && <Button size="sm" variant="outline" className="ms-auto" disabled={!d.enabled} onClick={() => open(null, 'transfer')}
              title="Two servers side by side: drag files between them"><ArrowLeftRight className="h-3.5 w-3.5" />Transfer files</Button>}
          </div>
          <div className="grid gap-4 md:grid-cols-2 2xl:grid-cols-3">
            {list.map((s) => (
              <div key={s.id} className="card-neo rounded-2xl border border-border bg-surface p-4 shadow-card transition hover:shadow-card-hover">
                <div className="flex items-start gap-3">
                  <OsBadge s={s} />
                  <div className="min-w-0 flex-1">
                    <div className="truncate text-base font-extrabold text-gray-900">{s.name}</div>
                    <div className="truncate text-xs text-gray-500">{s.host}{s.os ? ` · ${s.os} ${s.os_version ?? ''}` : s.os_family === 'windows' ? ' · Windows' : ''}</div>
                    {s.expires_at && <div className="text-[11px] text-amber-700">access until {new Date(s.expires_at * 1000).toLocaleString()}</div>}
                  </div>
                  {s.summary.cpu != null && <span className="text-[11px] text-gray-500">CPU {s.summary.cpu.toFixed(0)}% · mem {s.summary.mem?.toFixed(0)}%</span>}
                </div>
                <div className="mt-3 flex flex-wrap gap-2">
                  {([...s.protocols, ...(s.files ? ['files' as const] : [])] as Kind[]).map((k) => { const K = KIND[k]; const blocked = !d.enabled || (k === 'ssh' && s.needs_host_key) || ((k === 'rdp' || k === 'vnc') && d.gateway === false); return (
                    <button key={k} type="button" disabled={blocked} onClick={() => open(s, k)} title={k === 'ssh' && s.needs_host_key ? 'The SSH host key is not approved yet' : undefined}
                      className="group inline-flex items-center gap-2 rounded-xl border border-border bg-surface px-3 py-2 text-sm font-bold text-gray-800 shadow-sm transition hover:border-primary/50 hover:text-primary disabled:cursor-not-allowed disabled:opacity-40">
                      <span className={cn('flex h-7 w-7 items-center justify-center rounded-lg bg-gradient-to-br text-white', K.tone)}><K.icon className="h-4 w-4" /></span>{K.label}
                    </button>) })}
                </div>
              </div>
            ))}
          </div>
        </>)}
      </div>
      {sessions.map((s) => (
        <div key={s.key} className={cn('h-[calc(100vh-15rem)] min-h-[480px]', active !== s.key && 'hidden')}>
          {s.kind === 'transfer' || !s.server ? <TransferView servers={d?.servers ?? []} maxMb={d?.max_upload_mb ?? 2048} />
            : s.kind === 'ssh' ? <SshSession server={s.server} maxMb={d?.max_upload_mb ?? 2048} />
            : s.kind === 'files' ? <Files serverId={s.server.id} serverName={s.server.name} maxMb={d?.max_upload_mb ?? 2048} />
            : <Desktop serverId={s.server.id} serverName={s.server.name} protocol={s.kind} canFiles={!!s.server.desktop_files} canClip={!!s.server.clipboard} />}
        </div>
      ))}
    </div>
  )
}
