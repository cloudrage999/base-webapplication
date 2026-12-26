// Who may reach which server, and how: grants per user and server (terminal, desktop, files, optional end date), network
// limits per user and for everyone. Users can only open sessions to the servers listed here, never to an address they type.
import { useMemo, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import { Activity, Globe2, KeyRound, Monitor, Network, PowerOff, Search, TerminalSquare, UserRound } from 'lucide-react'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Panel, Skeleton } from '@/components/ui/kit'
import { apiFetch } from '@/lib/api'
import { cn } from '@/lib/utils'
import { infra } from './api'

interface AUser { id: number; username: string; role: string }
interface AServer { id: number; name: string; host: string; protocols: string[]; os_family: string; transport: string }
interface AGrant { user_id: number; server_id: number; protocols: string[]; files: boolean; desktop_files?: boolean; clipboard?: boolean; expires_at: number | null }
interface Access { users: AUser[]; servers: AServer[]; grants: AGrant[]; policies: Record<string, string[]>; allowed_networks: string[]; enabled: boolean; record_sessions: boolean }
const LBL: Record<string, string> = { ssh: 'Terminal', rdp: 'Desktop', vnc: 'VNC', files: 'Files', desktop_files: 'Drop files', clipboard: 'Clipboard' }
const TONE: Record<string, string> = { ssh: 'bg-slate-700 text-white', rdp: 'bg-sky-600 text-white', vnc: 'bg-violet-600 text-white', files: 'bg-amber-500 text-white', desktop_files: 'bg-amber-600 text-white', clipboard: 'bg-teal-600 text-white' }

export function AccessView() {
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['infra', 'access'], queryFn: () => apiFetch<Access>('/api/infra/access') })
  const [find, setFind] = useState('')
  const [cell, setCell] = useState<{ u: AUser; s: AServer; g?: AGrant } | null>(null)
  const [nets, setNets] = useState<{ u: AUser | null; text: string } | null>(null)
  const grants = useMemo(() => { const m = new Map<string, AGrant>(); for (const g of q.data?.grants ?? []) m.set(`${g.user_id}:${g.server_id}`, g); return m }, [q.data])
  if (!q.data) return <Skeleton rows={4} />
  const d = q.data
  const users = d.users.filter((u) => u.role !== 'admin' && (!find || u.username.toLowerCase().includes(find.toLowerCase())))
  const refresh = () => void qc.invalidateQueries({ queryKey: ['infra', 'access'] })
  const saveNets = async () => {
    if (!nets) return
    const list = nets.text.split(/[\s,;]+/).filter(Boolean)
    try {
      if (nets.u) await infra.put('/api/infra/access/policy', { user_id: nets.u.id, networks: list })
      else await infra.put('/api/infra/access/networks', { allowed_networks: list })
      toast.success('Networks saved'); setNets(null); refresh()
    } catch (e) { toast.error((e as Error).message) }
  }
  return (
    <div className="space-y-4">
      {!d.enabled && <div role="status" className="rounded-xl border border-amber-300 bg-amber-50 px-4 py-3 text-sm text-amber-900">Remote sessions are turned off for everyone. Turn them on in Settings (Actions on servers &gt; Remote sessions).</div>}
      <div className="grid gap-4 lg:grid-cols-2">
        <Panel title="Networks for everyone" icon={Globe2} tone="from-sky-500 to-indigo-500" info="Sessions may only go to these networks.">
          <div className="flex flex-wrap gap-1.5">{d.allowed_networks.length ? d.allowed_networks.map((n) => <span key={n} className="rounded-lg bg-sky-50 px-2 py-0.5 font-mono text-xs text-sky-800">{n}</span>) : <span className="text-xs text-gray-400">no limit</span>}</div>
          <Button size="sm" variant="outline" className="mt-2" onClick={() => setNets({ u: null, text: d.allowed_networks.join('\n') })}><Network className="h-3.5 w-3.5" />Edit</Button>
        </Panel>
        <Panel title="At a glance" icon={KeyRound} tone="from-violet-500 to-fuchsia-500">
          <div className="grid grid-cols-3 gap-2 text-center">
            {[['servers', d.servers.length], ['people', d.users.filter((u) => u.role !== 'admin').length], ['grants', d.grants.length]].map(([l, n]) => (
              <div key={l as string} className="rounded-xl bg-muted/50 py-2"><div className="text-xl font-extrabold text-gray-900">{n}</div><div className="text-[10px] font-bold uppercase text-gray-500">{l}</div></div>))}
          </div>
        </Panel>
      </div>
      <LiveSessions />
      <Panel title="Who can reach what" icon={UserRound} tone="from-amber-500 to-orange-500" info="People reach only the servers ticked here; admins reach all. Every session is audited."
        actions={<div className="relative"><Search className="pointer-events-none absolute start-2.5 top-2.5 h-4 w-4 text-gray-400" /><Input value={find} onChange={(e) => setFind(e.target.value)} placeholder="Find a person" className="h-9 w-48 ps-8" aria-label="Find a person" /></div>}>
        {d.servers.length === 0 ? <p className="py-6 text-center text-sm text-gray-400">Add servers first (Servers view).</p> : (
          <div className="overflow-auto rounded-xl border border-border">
            <table className="w-full text-sm">
              <thead className="sticky top-0 z-10 bg-muted text-xs text-gray-600"><tr>
                <th className="sticky start-0 z-20 bg-muted px-3 py-2 text-start font-semibold">Person</th>
                {d.servers.map((s) => <th key={s.id} className="min-w-[8rem] px-2 py-2 font-semibold"><div className="truncate" title={s.host}>{s.name}</div><div className="text-[10px] font-normal opacity-75">{s.protocols.map((p) => LBL[p]).join(' · ')}</div></th>)}
              </tr></thead>
              <tbody>
                {users.map((u) => (
                  <tr key={u.id} className="border-t border-border">
                    <td className="sticky start-0 z-10 bg-surface px-3 py-2 text-start">
                      <div className="font-semibold text-gray-900">{u.username}</div>
                      <button type="button" className="text-[11px] text-primary hover:underline" onClick={() => setNets({ u, text: (d.policies[u.id] ?? []).join('\n') })}>{(d.policies[u.id] ?? []).length ? `networks: ${(d.policies[u.id] ?? []).join(', ')}` : 'any network'}</button>
                    </td>
                    {d.servers.map((s) => { const g = grants.get(`${u.id}:${s.id}`); const items = [...(g?.protocols ?? []), ...(g?.files ? ['files'] : []), ...(g?.desktop_files ? ['desktop_files'] : []), ...(g?.clipboard ? ['clipboard'] : [])]; return (
                      <td key={s.id} className="px-2 py-1.5">
                        <button type="button" onClick={() => setCell({ u, s, g })} className={cn('flex min-h-[2rem] w-full flex-wrap items-center justify-center gap-1 rounded-lg border border-dashed px-1 py-1 transition-colors hover:border-primary hover:bg-primary/5', items.length ? 'border-transparent' : 'border-border')}>
                          {items.length ? items.map((p) => <span key={p} className={cn('shrink-0 whitespace-nowrap rounded-md px-1.5 py-0.5 text-[10px] font-bold', TONE[p])}>{LBL[p]}</span>) : <span className="text-[11px] text-gray-300">none</span>}
                          {g?.expires_at && <span className="w-full text-[9px] text-amber-700">until {new Date(g.expires_at * 1000).toLocaleDateString()}</span>}
                        </button>
                      </td>) })}
                  </tr>
                ))}
                {users.length === 0 && <tr><td colSpan={d.servers.length + 1} className="py-6 text-center text-sm text-gray-400">No person matches (administrators always have access).</td></tr>}
              </tbody>
            </table>
          </div>
        )}
      </Panel>
      {cell && <GrantDialog cell={cell} onClose={() => setCell(null)} onSaved={() => { setCell(null); refresh() }} />}
      <Dialog open={!!nets} onOpenChange={(o) => !o && setNets(null)}>
        <DialogContent className="max-w-md">
          <DialogHeader className="flex-col items-start gap-1">
            <DialogTitle>{nets?.u ? `Networks for ${nets.u.username}` : 'Networks for everyone'}</DialogTitle>
            <DialogDescription className="block text-xs font-normal leading-snug text-gray-600">One per line: a network (10.20.0.0/16), a single address (192.168.1.10) or IPv6. Empty: no limit{nets?.u ? ' for this person (the networks for everyone still apply)' : ''}.</DialogDescription>
          </DialogHeader>
          <textarea value={nets?.text ?? ''} onChange={(e) => setNets((n) => (n ? { ...n, text: e.target.value } : n))} rows={6} spellCheck={false} className="mt-3 w-full rounded-xl border border-border bg-surface p-3 font-mono text-sm" placeholder={'10.20.0.0/16\n192.168.1.10'} />
          <DialogFooter className="mt-3 gap-2"><Button variant="ghost" onClick={() => setNets(null)}>Cancel</Button><Button onClick={() => void saveNets()}>Save</Button></DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  )
}

function GrantDialog({ cell, onClose, onSaved }: { cell: { u: AUser; s: AServer; g?: AGrant }; onClose: () => void; onSaved: () => void }) {
  const offered = cell.s.protocols.filter((p) => p !== 'ssh' || cell.s.transport === 'ssh')
  const [protos, setProtos] = useState<string[]>(cell.g?.protocols ?? [])
  const [files, setFiles] = useState(!!cell.g?.files)
  const [deskFiles, setDeskFiles] = useState(!!cell.g?.desktop_files)
  const [clip, setClip] = useState(cell.g ? !!cell.g.clipboard : true)
  const desk = protos.some((p) => p === 'rdp' || p === 'vnc')
  const [until, setUntil] = useState(cell.g?.expires_at ? new Date(cell.g.expires_at * 1000 - new Date().getTimezoneOffset() * 60000).toISOString().slice(0, 16) : '')
  const save = async (none = false) => {
    try {
      await infra.put('/api/infra/access/grant', { user_id: cell.u.id, server_id: cell.s.id, protocols: none ? [] : protos, files: none ? false : files, desktop_files: !none && deskFiles && protos.includes('rdp'), clipboard: !none && clip && desk, expires_at: !none && until ? Math.floor(new Date(until).getTime() / 1000) : null })
      toast.success(none ? 'Access removed' : 'Access saved'); onSaved()
    } catch (e) { toast.error((e as Error).message) }
  }
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="max-w-md">
        <DialogHeader className="flex-col items-start gap-1">
          <DialogTitle>{cell.u.username} on {cell.s.name}</DialogTitle>
          <DialogDescription className="block text-xs font-normal leading-snug text-gray-600">{cell.s.host} · what this person may open from the Remote Access tab.</DialogDescription>
        </DialogHeader>
        <div className="mt-3 space-y-2">
          {offered.map((p) => (
            <label key={p} className="flex cursor-pointer items-center gap-3 rounded-xl border border-border p-2.5 hover:bg-muted/40">
              <input type="checkbox" className="h-4 w-4 accent-primary" checked={protos.includes(p)} onChange={(e) => setProtos((x) => (e.target.checked ? [...x, p] : x.filter((y) => y !== p)))} />
              <span className={cn('shrink-0 whitespace-nowrap rounded-md px-1.5 py-0.5 text-[10px] font-bold', TONE[p])}>{LBL[p]}</span>
              <span className="text-xs text-gray-600">{p === 'ssh' ? 'interactive shell' : p === 'rdp' ? 'Windows desktop (screen, keyboard, mouse)' : 'graphical desktop (screen, keyboard, mouse)'}</span>
            </label>
          ))}
          {offered.includes('ssh') && (
            <label className="flex cursor-pointer items-center gap-3 rounded-xl border border-border p-2.5 hover:bg-muted/40">
              <input type="checkbox" className="h-4 w-4 accent-primary" checked={files} onChange={(e) => setFiles(e.target.checked)} />
              <span className={cn('shrink-0 whitespace-nowrap rounded-md px-1.5 py-0.5 text-[10px] font-bold', TONE.files)}>Files</span>
              <span className="text-xs text-gray-600">browse, upload, download (SFTP)</span>
            </label>
          )}
          {desk && (
            <label className="flex cursor-pointer items-center gap-3 rounded-xl border border-border p-2.5 hover:bg-muted/40">
              <input type="checkbox" className="h-4 w-4 accent-primary" checked={clip} onChange={(e) => setClip(e.target.checked)} />
              <span className={cn('shrink-0 whitespace-nowrap rounded-md px-1.5 py-0.5 text-[10px] font-bold', TONE.clipboard)}>Clipboard</span>
              <span className="text-xs text-gray-600">copy and paste text between this computer and the desktop</span>
            </label>
          )}
          {protos.includes('rdp') && (
            <label className="flex cursor-pointer items-center gap-3 rounded-xl border border-border p-2.5 hover:bg-muted/40">
              <input type="checkbox" className="h-4 w-4 accent-primary" checked={deskFiles} onChange={(e) => setDeskFiles(e.target.checked)} />
              <span className={cn('shrink-0 whitespace-nowrap rounded-md px-1.5 py-0.5 text-[10px] font-bold', TONE.desktop_files)}>Drop files</span>
              <span className="text-xs text-gray-600">put files into the session drive of the Windows desktop</span>
            </label>
          )}
          {desk && <p className="text-[11px] text-gray-500">Never possible on a desktop: copying files out of it, printing, microphone. SSH port forwarding and tunnels are never offered either.</p>}
          <label className="block text-xs font-bold text-gray-700">Until (optional)
            <Input type="datetime-local" value={until} onChange={(e) => setUntil(e.target.value)} className="mt-1" />
          </label>
        </div>
        <DialogFooter className="mt-4 flex gap-2">
          {cell.g && <Button variant="ghost" className="me-auto text-danger" onClick={() => void save(true)}>Remove access</Button>}
          <Button variant="ghost" onClick={onClose}>Cancel</Button>
          <Button onClick={() => void save()} disabled={!protos.length && !files}>Save</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

interface LiveSession { id: string; user_id: number; username: string | null; server: string; protocol: string; started: number }

function since(t: number) {
  const s = Math.max(0, Math.floor(Date.now() / 1000 - t))
  return s < 60 ? `${s} s` : s < 3600 ? `${Math.floor(s / 60)} min` : `${Math.floor(s / 3600)} h ${Math.floor((s % 3600) / 60)} min`
}

/** Sessions open right now (every backend worker), with End. Polled every 5 s while the Access view is shown. */
function LiveSessions() {
  const q = useQuery({ queryKey: ['infra', 'access', 'sessions'], queryFn: () => apiFetch<{ sessions: LiveSession[]; recheck_s: number }>('/api/infra/access/sessions'), refetchInterval: 5000 })
  const [busy, setBusy] = useState<string | null>(null)
  const list = q.data?.sessions ?? []
  const end = async (x: LiveSession) => {
    setBusy(x.id)
    try {
      const r = await apiFetch<{ within_s: number }>(`/api/infra/access/sessions/${x.id}/end`, { method: 'POST' })
      toast.success(`Ending the session of ${x.username ?? `user #${x.user_id}`} on ${x.server} (within ${r.within_s} s)`)
    } catch (e) { toast.error((e as Error).message) } finally { setBusy(null); void q.refetch() }
  }
  return (
    <Panel title="Live sessions" icon={Activity} tone="from-rose-500 to-pink-500">
      {q.isLoading ? <Skeleton className="h-12" /> : list.length === 0 ? <p className="py-2 text-center text-xs text-gray-400">No session is open right now.</p> : (
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead><tr><th className="px-3 py-2">Person</th><th className="px-3 py-2">Server</th><th className="px-3 py-2">Kind</th><th className="px-3 py-2">Open for</th><th className="px-3 py-2" /></tr></thead>
            <tbody>{list.map((x) => (
              <tr key={x.id}>
                <td className="px-3 py-1.5 font-semibold">{x.username ?? `#${x.user_id}`}</td>
                <td className="px-3 py-1.5">{x.server}</td>
                <td className="px-3 py-1.5"><span className={cn('inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 text-[11px] font-bold', TONE[x.protocol] ?? 'bg-gray-200')}>{x.protocol === 'ssh' ? <TerminalSquare className="h-3 w-3" /> : <Monitor className="h-3 w-3" />}{LBL[x.protocol] ?? x.protocol}</span></td>
                <td className="px-3 py-1.5 tabular-nums text-gray-600">{since(x.started)}</td>
                <td className="px-3 py-1.5"><Button size="sm" variant="outline" disabled={busy === x.id} onClick={() => void end(x)} className="text-rose-700"><PowerOff className="h-3.5 w-3.5" />End</Button></td>
              </tr>))}
            </tbody>
          </table>
        </div>)}
    </Panel>
  )
}
