// Add / edit a server: one short form, a step-by-step connection test, and the host key to approve.
import { useEffect, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import { CheckCircle2, CircleDashed, FlaskConical, KeyRound, Laptop, Loader2, Server, ShieldAlert, ShieldCheck, XCircle } from 'lucide-react'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { PasswordInput } from '@/components/ui/password-input'
import { Seg } from '@/features/dbcompare/ui'
import { cn } from '@/lib/utils'
import { infra, type ServerRow, type TestResult } from './api'

const STAGE: Record<string, string> = { network: 'Network: name lookup + port open', dns: 'Name lookup', tcp: 'Port open (SSH answering)', handshake: 'SSH handshake', hostkey: 'Host key', auth: 'Login', login: 'Login', command: 'Reading /proc', connect: 'Connection', rdp: 'Remote desktop port (RDP)', vnc: 'VNC port' }

interface Form {
  name: string; transport: 'ssh' | 'local'; host: string; port: number; username: string; auth: 'password' | 'key'; password: string; private_key: string; passphrase: string
  profile: 'modern' | 'legacy'; jump_id: number | null; interval_s: number; enabled: boolean; tags: string; log_paths: string; notes: string
  os_family: 'linux' | 'windows' | 'other'; monitor: boolean; protocols: ('ssh' | 'rdp' | 'vnc')[]; rdp_port: number; vnc_port: number; rdp_domain: string; rdp_security: 'any' | 'nla' | 'tls' | 'rdp'; rdp_ignore_cert: boolean
}
const EMPTY: Form = { name: '', transport: 'ssh', host: '', port: 22, username: '', auth: 'password', password: '', private_key: '', passphrase: '', profile: 'modern', jump_id: null, interval_s: 15, enabled: true, tags: '', log_paths: '', notes: '', os_family: 'linux', monitor: true, protocols: ['ssh'], rdp_port: 3389, vnc_port: 5900, rdp_domain: '', rdp_security: 'any', rdp_ignore_cert: true }

function Field({ label, hint, children, className }: { label: string; hint?: string; children: React.ReactNode; className?: string }) {
  return (
    <label className={cn('block min-w-0', className)}>
      <span className="mb-1 block text-xs font-bold text-gray-700">{label}</span>
      {children}
      {hint && <span className="mt-0.5 block text-[11px] leading-snug text-gray-500">{hint}</span>}
    </label>
  )
}

export function ServerDialog({ open, onOpenChange, edit, servers, hasLocal }: { open: boolean; onOpenChange: (o: boolean) => void; edit?: ServerRow | null; servers: ServerRow[]; hasLocal: boolean }) {
  const qc = useQueryClient()
  const [f, setF] = useState<Form>(EMPTY)
  const [test, setTest] = useState<TestResult | null>(null)
  const [testing, setTesting] = useState(false)
  const [trust, setTrust] = useState(false)
  const [saving, setSaving] = useState(false)
  const [more, setMore] = useState(false)

  useEffect(() => {
    if (!open) return
    setTest(null); setTrust(false); setMore(false)
    setF(edit ? { ...EMPTY, ...edit, password: '', private_key: '', passphrase: '', tags: edit.tags.join(', '), log_paths: (edit.log_paths || []).join('\n'), notes: edit.notes || '' }
      : { ...EMPTY, transport: hasLocal ? 'ssh' : 'ssh' })
  }, [open, edit, hasLocal])

  const set = <K extends keyof Form>(k: K, v: Form[K]) => { setF((o) => ({ ...o, [k]: v })); if (['host', 'port', 'username', 'password', 'private_key', 'profile', 'jump_id', 'auth'].includes(k)) setTest(null) }
  const body = (forTest: boolean) => ({
    name: f.name.trim() || (f.transport === 'local' ? 'This server' : f.host.trim()), transport: f.transport, host: f.host.trim(), port: Number(f.port) || 22, username: f.username.trim(), auth: f.auth,
    password: f.auth === 'password' ? (f.password || (edit?.has_password ? null : '')) : null,
    private_key: f.auth === 'key' ? (f.private_key || (edit?.has_key ? null : '')) : null,
    passphrase: f.auth === 'key' ? (f.passphrase || null) : null,
    profile: f.profile, jump_id: f.jump_id, interval_s: Number(f.interval_s) || 15, enabled: f.enabled,
    os_family: f.os_family, monitor: f.os_family === 'linux' && f.protocols.includes('ssh') && f.monitor, protocols: f.protocols, rdp_port: Number(f.rdp_port) || 3389, vnc_port: Number(f.vnc_port) || 5900,
    rdp_domain: f.rdp_domain, rdp_security: f.rdp_security, rdp_ignore_cert: f.rdp_ignore_cert,
    tags: f.tags.split(',').map((t) => t.trim()).filter(Boolean), notes: f.notes, log_paths: f.log_paths.split('\n').map((p) => p.trim()).filter(Boolean),
    ...(forTest && edit ? { server_id: edit.id } : {}),
  })
  const runTest = async () => {
    setTesting(true); setTest(null); setTrust(false)
    try { setTest(await infra.post<TestResult>('/api/infra/test', body(true))) } catch (e) { toast.error((e as Error).message) } finally { setTesting(false) }
  }
  const ssh = f.transport === 'ssh' && f.protocols.includes('ssh')
  const needKey = ssh && !!test?.host_key && test.host_key !== edit?.host_key
  const keyChanged = test?.host_key_status === 'changed'
  const canSave = f.transport === 'local' || (f.host.trim() && f.username.trim() && (!needKey || trust))

  const save = async () => {
    setSaving(true)
    try {
      const row = edit ? await infra.put<ServerRow>(`/api/infra/servers/${edit.id}`, body(false)) : await infra.post<ServerRow>('/api/infra/servers', body(false))
      if (needKey && trust && test?.host_key) await infra.post(`/api/infra/servers/${row.id}/host-key`, { fingerprint: test.host_key, algorithm: test.host_key_alg || '' })
      toast.success(edit ? 'Server saved' : f.transport === 'ssh' && !(needKey && trust) && !row.host_key ? 'Server added: test the connection and approve its host key to start monitoring' : 'Server added: first figures in a few seconds')
      void qc.invalidateQueries({ queryKey: ['infra'] })
      onOpenChange(false)
    } catch (e) { toast.error((e as Error).message) } finally { setSaving(false) }
  }

  const jumpable = servers.filter((s) => s.transport === 'ssh' && s.id !== edit?.id && !s.jump_id)
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[92vh] max-w-2xl overflow-y-auto">
        <DialogHeader className="flex-col items-start gap-1">
          <DialogTitle className="flex items-center gap-2"><Server className="h-5 w-5 text-primary" />{edit ? `Edit ${edit.name}` : 'Add a server'}</DialogTitle>
          <DialogDescription className="block text-xs font-normal leading-snug text-gray-600">
            Nothing is installed on the server: it is read over SSH with standard commands (any Linux, including very old ones). A read-only user is enough.
          </DialogDescription>
        </DialogHeader>

        <div className="mt-4 space-y-4">
          {!edit && (
            <div className="grid grid-cols-2 gap-2">
              {([['ssh', Server, 'A server over SSH', 'Any Linux machine you can log in to'], ['local', Laptop, 'This server', hasLocal ? 'Already in the list' : 'The machine this application runs on']] as const).map(([id, I, t, d]) => (
                <button key={id} type="button" disabled={id === 'local' && hasLocal} onClick={() => set('transport', id)}
                  className={cn('flex items-start gap-3 rounded-xl border-2 p-3 text-start transition-colors disabled:cursor-not-allowed disabled:opacity-50', f.transport === id ? 'border-primary bg-primary/5' : 'border-border hover:border-primary/40')}>
                  <I className={cn('mt-0.5 h-5 w-5 shrink-0', f.transport === id ? 'text-primary' : 'text-gray-400')} aria-hidden />
                  <span><span className="block text-sm font-bold text-gray-900">{t}</span><span className="block text-[11px] text-gray-500">{d}</span></span>
                </button>
              ))}
            </div>
          )}

          <div className="grid gap-3 sm:grid-cols-6">
            <Field label="Name" className="sm:col-span-6"><Input value={f.name} onChange={(e) => set('name', e.target.value)} placeholder={f.transport === 'local' ? 'This server' : 'e.g. db-prod-1'} maxLength={80} /></Field>
            {f.transport === 'ssh' && (<>
              <Field label="Host or IP address" className="sm:col-span-4"><Input value={f.host} onChange={(e) => set('host', e.target.value)} placeholder="10.0.0.12 or server.example.com" autoComplete="off" /></Field>
              <div className="sm:col-span-2">
                <span className="mb-1 block text-xs font-bold text-gray-700">Operating system</span>
                <Seg label="Operating system" value={f.os_family} onChange={(v) => { setF((o) => ({ ...o, os_family: v, protocols: v === 'windows' ? ['rdp'] : v === 'linux' ? ['ssh'] : o.protocols, auth: v === 'windows' ? 'password' : o.auth })); setTest(null) }}
                  options={[{ id: 'linux', label: 'Linux' }, { id: 'windows', label: 'Windows' }, { id: 'other', label: 'Other' }]} />
              </div>
              <div className="sm:col-span-6">
                <span className="mb-1 block text-xs font-bold text-gray-700">Reach it with</span>
                <div className="flex flex-wrap gap-2">
                  {([['ssh', 'SSH', 'port', 'terminal, files, monitoring'], ['rdp', 'Remote Desktop (RDP)', 'rdp_port', 'Windows desktop'], ['vnc', 'VNC', 'vnc_port', 'graphical desktop']] as const).map(([id, label, pk, hint]) => {
                    const on = f.protocols.includes(id)
                    return (
                      <div key={id} className={cn('flex items-center gap-2 rounded-xl border-2 px-3 py-2 transition-colors', on ? 'border-primary bg-primary/5' : 'border-border')}>
                        <label className="flex cursor-pointer items-center gap-2 text-sm font-bold text-gray-800">
                          <input type="checkbox" className="h-4 w-4 accent-primary" checked={on} onChange={(e) => set('protocols', e.target.checked ? [...f.protocols, id] : f.protocols.filter((x) => x !== id))} />
                          <span>{label}<span className="block text-[10px] font-normal text-gray-500">{hint}</span></span>
                        </label>
                        {on && <Input type="number" min={1} max={65535} aria-label={`${label} port`} className="h-8 w-20 text-xs" value={f[pk]} onChange={(e) => set(pk, Number(e.target.value))} />}
                      </div>
                    )
                  })}
                </div>
              </div>
              <Field label={f.os_family === 'windows' ? 'User (DOMAIN\\user or user)' : 'User'} className="sm:col-span-2"><Input value={f.username} onChange={(e) => set('username', e.target.value)} placeholder={f.os_family === 'windows' ? 'Administrator' : 'monitor'} autoComplete="off" /></Field>
              <div className="sm:col-span-4">
                <span className="mb-1 block text-xs font-bold text-gray-700">Sign in with</span>
                <Seg label="Sign in with" value={f.auth} onChange={(v) => set('auth', v)} options={[{ id: 'password', label: 'Password' }, ...(ssh ? [{ id: 'key' as const, label: 'Private key' }] : [])]} />
              </div>
              {f.auth === 'password' ? (
                <Field label="Password" className="sm:col-span-6" hint={edit?.has_password ? 'Leave empty to keep the saved password.' : 'Stored encrypted; never shown again or sent to the browser.'}>
                  <PasswordInput value={f.password} onChange={(e) => set('password', e.target.value)} autoComplete="new-password" placeholder={edit?.has_password ? '•••••••• (saved)' : ''} />
                </Field>
              ) : (<>
                <Field label="Private key (OpenSSH or PEM)" className="sm:col-span-6" hint={edit?.has_key ? 'Leave empty to keep the saved key.' : 'Paste the whole key, including the BEGIN and END lines. Stored encrypted.'}>
                  <textarea value={f.private_key} onChange={(e) => set('private_key', e.target.value)} rows={4} spellCheck={false} placeholder={edit?.has_key ? '(saved)' : '-----BEGIN OPENSSH PRIVATE KEY-----'}
                    className="w-full rounded-xl border border-border bg-surface px-3 py-2 font-mono text-[11px] outline-none focus:ring-2 focus:ring-primary/40" />
                </Field>
                <Field label="Key passphrase (if any)" className="sm:col-span-6"><PasswordInput value={f.passphrase} onChange={(e) => set('passphrase', e.target.value)} autoComplete="new-password" /></Field>
              </>)}
              {f.protocols.includes('rdp') && (<>
                <Field label="Windows domain (optional)" className="sm:col-span-2"><Input value={f.rdp_domain} onChange={(e) => set('rdp_domain', e.target.value)} placeholder="CORP" maxLength={64} /></Field>
                <Field label="RDP security" className="sm:col-span-2">
                  <select value={f.rdp_security} onChange={(e) => set('rdp_security', e.target.value as Form['rdp_security'])} className="h-10 w-full rounded-xl border border-border bg-surface px-3 text-sm">
                    <option value="any">Automatic (recommended)</option><option value="nla">NLA</option><option value="tls">TLS</option><option value="rdp">Standard RDP (old servers)</option>
                  </select>
                </Field>
                <label className="flex items-center gap-2 self-end pb-2 text-xs font-semibold text-gray-700 sm:col-span-2"><input type="checkbox" className="h-4 w-4 accent-primary" checked={f.rdp_ignore_cert} onChange={(e) => set('rdp_ignore_cert', e.target.checked)} />Accept its self-signed certificate</label>
              </>)}
              {f.os_family === 'linux' && f.protocols.includes('ssh') && (
                <label className="flex items-center gap-2 text-sm font-semibold text-gray-700 sm:col-span-6"><input type="checkbox" className="h-4 w-4 accent-primary" checked={f.monitor} onChange={(e) => set('monitor', e.target.checked)} />Monitor it (CPU, memory, disks, processes, alerts) as well as reaching it</label>
              )}
              {ssh && <div className="sm:col-span-6">
                <span className="mb-1 block text-xs font-bold text-gray-700">SSH compatibility</span>
                <Seg label="SSH compatibility" value={f.profile} onChange={(v) => set('profile', v)}
                  options={[{ id: 'modern', label: 'Modern (recommended)' }, { id: 'legacy', label: 'Legacy server', tip: 'For old systems such as CentOS 5/6 or old network devices' }]} />
                <p className={cn('mt-1 text-[11px] leading-snug', f.profile === 'legacy' ? 'text-amber-700' : 'text-gray-500')}>
                  {f.profile === 'legacy'
                    ? 'Also allows older, weaker algorithms (SHA-1 key exchange, ssh-rsa, CBC ciphers) for THIS server only, after the modern ones. Use it only when the test says no algorithm is in common.'
                    : 'Only current algorithms. If an old server refuses with “no algorithm in common”, switch to Legacy for that server.'}
                </p>
              </div>}
            </>)}
          </div>

          <button type="button" onClick={() => setMore((m) => !m)} className="text-xs font-bold text-primary hover:underline">{more ? 'Fewer options' : 'More options (interval, jump host, tags, log files)'}</button>
          {more && (
            <div className="grid gap-3 rounded-xl border border-border bg-muted/30 p-3 sm:grid-cols-6">
              <Field label="Collect every (seconds)" className="sm:col-span-2" hint="While its page is open: every 2 s."><Input type="number" min={5} max={3600} value={f.interval_s} onChange={(e) => set('interval_s', Number(e.target.value))} /></Field>
              {ssh && (
                <Field label="Through a jump host" className="sm:col-span-4" hint="For servers you can only reach through a bastion.">
                  <select value={f.jump_id ?? ''} onChange={(e) => set('jump_id', e.target.value ? Number(e.target.value) : null)} className="h-10 w-full rounded-xl border border-border bg-surface px-3 text-sm">
                    <option value="">Direct connection</option>
                    {jumpable.map((s) => <option key={s.id} value={s.id}>{s.name} ({s.host})</option>)}
                  </select>
                </Field>
              )}
              <Field label="Tags (comma separated)" className="sm:col-span-6"><Input value={f.tags} onChange={(e) => set('tags', e.target.value)} placeholder="production, database" /></Field>
              <Field label="Extra log files to view (one path per line)" className="sm:col-span-6" hint="Common system logs are found by themselves.">
                <textarea value={f.log_paths} onChange={(e) => set('log_paths', e.target.value)} rows={2} spellCheck={false} placeholder="/opt/app/logs/app.log"
                  className="w-full rounded-xl border border-border bg-surface px-3 py-2 font-mono text-xs outline-none focus:ring-2 focus:ring-primary/40" />
              </Field>
              <label className="flex items-center gap-2 text-sm sm:col-span-6"><input type="checkbox" checked={f.enabled} onChange={(e) => set('enabled', e.target.checked)} className="h-4 w-4 accent-primary" />Monitoring on (untick to pause without deleting)</label>
            </div>
          )}

          {test && (
            <div className="rounded-xl border border-border p-3" aria-live="polite">
              <ol className="space-y-1.5">
                {test.stages.map((s, i) => (
                  <li key={i} className="flex items-start gap-2 text-sm">
                    {s.ok ? <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-emerald-600" aria-hidden /> : <XCircle className="mt-0.5 h-4 w-4 shrink-0 text-red-600" aria-hidden />}
                    <div className="min-w-0">
                      <span className="font-semibold text-gray-900">{STAGE[s.stage] ?? s.stage}</span>
                      {s.ms != null && <span className="ms-2 text-xs tabular-nums text-gray-500">{s.ms} ms</span>}
                      {s.server_version && <span className="ms-2 font-mono text-[11px] text-gray-500">{s.server_version}</span>}
                      {s.message && <div className={cn('text-xs', s.ok ? 'text-gray-500' : 'text-red-700')}>{s.message}</div>}
                    </div>
                  </li>
                ))}
              </ol>
              {test.inventory?.hostname && (
                <div className="mt-2 rounded-lg bg-emerald-50 px-3 py-2 text-xs text-emerald-900">
                  <b>{test.inventory.hostname}</b> · {test.inventory.os} {test.inventory.os_version} · kernel {test.inventory.kernel} · {test.inventory.cpus} CPU · init {test.inventory.init}
                </div>
              )}
              {needKey && (
                <div className={cn('mt-2 rounded-lg border px-3 py-2 text-xs', keyChanged ? 'border-red-300 bg-red-50 text-red-900' : 'border-amber-300 bg-amber-50 text-amber-900')}>
                  <div className="flex items-center gap-1.5 font-bold">{keyChanged ? <ShieldAlert className="h-4 w-4" /> : <KeyRound className="h-4 w-4" />}{keyChanged ? 'The host key CHANGED since it was approved' : 'Check the server’s host key'}</div>
                  <div className="mt-1 break-all font-mono text-[11px]">{test.host_key_alg} {test.host_key}</div>
                  <p className="mt-1 leading-snug">{keyChanged ? 'This happens after a reinstall, or when someone is intercepting the connection. Approve only if you know why it changed.' : 'Compare it with the server (ssh-keygen -lf /etc/ssh/ssh_host_*_key.pub). Once approved, any other key stops the connection.'}</p>
                  <label className="mt-1.5 flex items-center gap-2 font-semibold"><input type="checkbox" checked={trust} onChange={(e) => setTrust(e.target.checked)} className="h-4 w-4 accent-amber-600" />I trust this key</label>
                </div>
              )}
              {ssh && test.host_key && !needKey && <div className="mt-2 flex items-center gap-1.5 text-xs text-emerald-700"><ShieldCheck className="h-4 w-4" />Host key matches the approved one.</div>}
            </div>
          )}
        </div>

        <DialogFooter className="mt-5 flex flex-wrap items-center gap-2">
          <Button variant="outline" onClick={runTest} disabled={testing || (f.transport === 'ssh' && (!f.host.trim() || !f.username.trim()))}>
            {testing ? <Loader2 className="h-4 w-4 animate-spin" /> : <FlaskConical className="h-4 w-4" />}Test connection
          </Button>
          {ssh && !test && !edit?.host_key && <span className="flex items-center gap-1 text-[11px] text-gray-500"><CircleDashed className="h-3.5 w-3.5" />Test first to see and approve the host key</span>}
          <div className="ms-auto flex gap-2">
            <Button variant="ghost" onClick={() => onOpenChange(false)}>Cancel</Button>
            <Button onClick={save} disabled={saving || !canSave}>{saving && <Loader2 className="h-4 w-4 animate-spin" />}{edit ? 'Save' : 'Add server'}</Button>
          </div>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
