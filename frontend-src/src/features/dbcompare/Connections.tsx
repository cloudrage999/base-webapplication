import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import {
  Archive, Cable, CheckCircle2, CircleAlert, Database, KeyRound, Lock, Pencil, PlugZap, Plus, Power, RefreshCw, ScanSearch, ShieldAlert, XCircle,
} from 'lucide-react'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { cn } from '@/lib/utils'
import { apiFetch } from '@/lib/api'
import { confirmDialog } from '@/store/confirm'
import { get, send, type Connection, type Engine, type Env, type Project, type TestResult } from './api'
import { useDbc } from './state'
import { Empty, EngineMark, EnvBadge, ErrorBox, Panel, Seg, Skeleton, ago, fmtInt, useAct } from './ui'

export function Connections({ project }: { project: Project }) {
  const q = useQuery({ queryKey: ['dbc', 'connections', project.id], queryFn: () => get<{ connections: Connection[] }>(`/projects/${project.id}/connections`) })
  const [edit, setEdit] = useState<Connection | 'new' | null>(null)
  const [rotate, setRotate] = useState<Connection | null>(null)
  const canEdit = project.my_role !== 'viewer'
  const list = q.data?.connections ?? []
  return (
    <Panel title="Connections" icon={Cable} tone="from-teal-500 to-sky-500" info="Use read-only accounts: nothing is ever written to a compared database."
      actions={canEdit && <Button size="sm" onClick={() => setEdit('new')}><Plus className="h-3.5 w-3.5" /> New connection</Button>}>
      {q.isLoading ? <Skeleton rows={3} /> : q.error ? <ErrorBox error={q.error} retry={() => q.refetch()} /> : list.length === 0 ? (
        <Empty title="No connection yet" action={canEdit && <Button onClick={() => setEdit('new')}><Plus className="h-4 w-4" /> Add the first connection</Button>}>
          Add a source and a target: Oracle or PostgreSQL. Passwords are encrypted with a key kept outside the database and never sent back to a browser.</Empty>
      ) : (
        <div className="grid gap-3 md:grid-cols-2 2xl:grid-cols-3">
          {list.map((c) => <ConnCard key={c.id} c={c} canEdit={canEdit} owner={project.my_role === 'owner'} onEdit={() => setEdit(c)} onRotate={() => setRotate(c)} />)}
        </div>
      )}
      {canEdit && <SavedDatabases project={project} used={list.map((c) => c.name)} />}
      {edit && <ConnDialog project={project} conn={edit === 'new' ? null : edit} onClose={() => setEdit(null)} />}
      {rotate && <RotateDialog conn={rotate} onClose={() => setRotate(null)} />}
    </Panel>
  )
}

interface SavedDb { config_name: string; db_server_ip: string; db_port: number; db_name: string; db_sid: string | null; db_username: string; db_connect_type?: string; db_dsn?: string; is_active: boolean }

/** The databases you already saved in the Configuration tab, one click from being a connection here (the password is copied
 *  on the server: it never comes to the browser). */
function SavedDatabases({ project, used }: { project: Project; used: string[] }) {
  const q = useQuery({ queryKey: ['config', 'db'], queryFn: () => apiFetch<{ configs: SavedDb[] }>('/api/config/db') })
  const [pick, setPick] = useState<SavedDb | null>(null)
  const list = q.data?.configs ?? []
  if (!list.length) return null
  return (
    <div className="mt-5 rounded-2xl border border-dashed border-teal-300 bg-teal-50/40 p-3">
      <div className="mb-2 flex flex-wrap items-center gap-2">
        <Database className="h-4 w-4 text-teal-600" aria-hidden />
        <b className="text-sm text-gray-900">Your saved databases</b>
        <span className="text-[11px] text-gray-500">from the Configuration tab: add one as a connection of this project in one click</span>
      </div>
      <div className="grid gap-2 md:grid-cols-2 2xl:grid-cols-4">
        {list.map((d) => {
          const target = d.db_connect_type === 'dsn' ? 'connect string' : `${d.db_server_ip}:${d.db_port} · ${d.db_connect_type === 'sid' || (d.db_connect_type !== 'service' && d.db_sid) ? `SID ${d.db_sid}` : `service ${d.db_name}`}`
          const taken = used.includes(d.config_name)
          return (
            <div key={d.config_name} className="hover-pop flex items-center gap-2 rounded-xl border-2 border-border bg-surface p-2.5">
              <EngineMark engine="oracle" />
              <div className="min-w-0 flex-1">
                <div className="flex items-center gap-1.5"><b className="truncate text-sm">{d.config_name}</b>{d.is_active && <span className="rounded bg-emerald-100 px-1 text-[9px] font-black text-emerald-800">ACTIVE</span>}</div>
                <div className="truncate font-mono text-[10px] text-gray-500" title={target}>{d.db_username}@{target}</div>
              </div>
              <Button size="sm" variant={taken ? 'outline' : 'success'} onClick={() => setPick(d)}>{taken ? 'Add again' : 'Use'}</Button>
            </div>
          )
        })}
      </div>
      {pick && <FromSavedDialog project={project} db={pick} taken={used.includes(pick.config_name)} onClose={() => setPick(null)} />}
    </div>
  )
}

function FromSavedDialog({ project, db, taken, onClose }: { project: Project; db: SavedDb; taken: boolean; onClose: () => void }) {
  const [name, setName] = useState(taken ? `${db.config_name} (2)` : db.config_name)
  const [env, setEnv] = useState<'production' | 'staging' | 'test' | 'development'>('test')
  const [schemas, setSchemas] = useState(db.db_username.toUpperCase())
  const create = useAct(() => send<Connection>('POST', `/projects/${project.id}/connections/from-db-config`, {
    config_name: db.config_name, name, environment: env, schemas: schemas.split(/[\s,]+/).map((x) => x.trim()).filter(Boolean),
  }), { ok: 'Connection added: test it, then discover its schema', invalidate: [['dbc', 'connections', project.id]], onDone: onClose })
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="max-w-md">
        <DialogHeader className="flex-col items-start gap-1"><DialogTitle>Use “{db.config_name}”</DialogTitle>
          <DialogDescription className="block text-xs font-normal leading-snug text-gray-600">Same server, service and user as in the Configuration tab. Its password is copied on the server.</DialogDescription></DialogHeader>
        <div className="space-y-3">
          <label className="block text-xs font-bold text-gray-600">Name in this project<Input value={name} maxLength={120} onChange={(e) => setName(e.target.value)} className="mt-1" /></label>
          <div className="text-xs font-bold text-gray-600">Environment
            <div className="mt-1 grid grid-cols-4 gap-1">{(['production', 'staging', 'test', 'development'] as const).map((e) => <button key={e} type="button" onClick={() => setEnv(e)} aria-pressed={env === e}
              className={cn('rounded-lg border-2 px-1 py-1 text-[11px] font-bold capitalize', env === e ? (e === 'production' ? 'border-red-500 bg-red-50 text-red-700' : 'border-primary bg-primary/10 text-gray-900') : 'border-border text-gray-600')}>{e}</button>)}</div></div>
          <label className="block text-xs font-bold text-gray-600">Schemas to compare <span className="font-normal text-gray-400">(comma separated; empty = all you can read)</span>
            <Input value={schemas} onChange={(e) => setSchemas(e.target.value)} className="mt-1 font-mono" /></label>
        </div>
        <DialogFooter><Button variant="outline" onClick={onClose}>Cancel</Button><Button disabled={!name.trim() || create.isPending} onClick={() => create.mutate(undefined)}><Plus className="h-4 w-4" /> Add connection</Button></DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

function ConnCard({ c, canEdit, owner, onEdit, onRotate }: { c: Connection; canEdit: boolean; owner: boolean; onEdit: () => void; onRotate: () => void }) {
  const { go } = useDbc()
  const inv = [['dbc', 'connections', c.project_id]]
  const test = useAct(() => send<TestResult>('POST', `/connections/${c.id}/test`), { ok: (r) => (r.ok ? `Connected in ${r.latency_ms} ms` : `Failed: ${r.error?.message}`), invalidate: inv })
  const discover = useAct(() => send<any>('POST', `/connections/${c.id}/discover`, {}), {
    ok: (r) => (r.unchanged ? `Schema unchanged (v${r.metadata_version}, ${r.tables} tables)` : `Snapshot v${r.metadata_version}: ${r.tables} tables in ${(r.duration_ms / 1000).toFixed(1)} s`), invalidate: inv })
  const toggle = useAct(() => send<Connection>('PATCH', `/connections/${c.id}`, { version: c.version, enabled: !c.enabled }), { ok: c.enabled ? 'Disabled' : 'Enabled', invalidate: inv })
  const remove = useAct(() => send<any>('DELETE', `/connections/${c.id}`), { ok: (r) => (r.archived ? r.reason : 'Deleted'), invalidate: inv })
  const lt = c.last_test
  const prod = c.environment === 'production'
  const where = c.params.alias ? 'TNS alias' : `${c.params.host}:${c.params.port}${c.engine === 'postgres' ? `/${c.params.database}` : c.params.service_name ? `/${c.params.service_name}` : `:${c.params.sid}`}`
  return (
    <article className={cn('relative overflow-hidden rounded-2xl border bg-surface shadow-sm transition-shadow hover:shadow-md', prod ? 'border-red-400' : 'border-border', !c.enabled && 'opacity-70')}>
      {prod && <div aria-hidden className="h-1.5 w-full" style={{ background: 'repeating-linear-gradient(45deg,#dc2626 0 10px,#fecaca 10px 20px)' }} />}
      <div className="flex items-start gap-3 p-4">
        <EngineMark engine={c.engine} size="lg" />
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-1.5"><h4 className="truncate font-extrabold text-gray-900">{c.name}</h4><EnvBadge env={c.environment} />{!c.enabled && <span className="rounded bg-gray-200 px-1.5 text-[10px] font-black text-gray-600">DISABLED</span>}</div>
          <div className="truncate font-mono text-[11px] text-gray-500" title={where}>{c.params.username}@{where}</div>
          {(c.params.schemas?.length ?? 0) > 0 && <div className="mt-1 flex flex-wrap gap-1">{c.params.schemas.map((s: string) => <span key={s} className="rounded bg-muted px-1.5 font-mono text-[10px] text-gray-600">{s}</span>)}</div>}
        </div>
      </div>
      <div className="mx-4 mb-3 grid grid-cols-2 gap-2 text-[11px]">
        <div className={cn('rounded-xl border px-2.5 py-1.5', !lt ? 'border-border' : lt.ok ? 'border-emerald-300 bg-emerald-50' : 'border-red-300 bg-red-50')}>
          <div className="font-bold text-gray-500">Last test</div>
          <div className="flex items-center gap-1 font-bold text-gray-900">{!lt ? 'never' : lt.ok ? <><CheckCircle2 className="h-3.5 w-3.5 text-emerald-600" />{lt.latency_ms} ms</> : <><XCircle className="h-3.5 w-3.5 text-red-600" />{lt.error?.code}</>}</div>
          <div className="truncate text-gray-500" title={lt?.identity?.version}>{lt?.identity ? `${lt.identity.product} · ${lt.identity.database}` : c.last_ok_at ? `ok ${ago(c.last_ok_at)}` : ''}</div>
        </div>
        <div className="rounded-xl border border-border px-2.5 py-1.5">
          <div className="font-bold text-gray-500">Schema snapshot</div>
          <div className="font-bold text-gray-900">{c.metadata_version ? `v${c.metadata_version}` : 'not discovered'}</div>
          <div className="text-gray-500">{c.discovered_at ? ago(c.discovered_at) : 'run Discover'}</div>
        </div>
      </div>
      {lt?.warnings && lt.warnings.length > 0 && <div className="mx-4 mb-3 flex gap-1.5 rounded-lg bg-amber-50 px-2 py-1.5 text-[11px] text-amber-900"><ShieldAlert className="mt-0.5 h-3.5 w-3.5 shrink-0" />{lt.warnings[0]}</div>}
      <div className="flex flex-wrap items-center gap-1 border-t border-border bg-muted/30 px-3 py-2">
        <Button size="sm" variant="outline" onClick={() => test.mutate(undefined)} disabled={test.isPending}><PlugZap className={cn('h-3.5 w-3.5', test.isPending && 'animate-pulse')} /> Test</Button>
        {canEdit && <Button size="sm" variant="outline" onClick={() => discover.mutate(undefined)} disabled={discover.isPending || !c.enabled}><RefreshCw className={cn('h-3.5 w-3.5', discover.isPending && 'animate-spin')} /> {discover.isPending ? 'Discovering…' : 'Discover'}</Button>}
        {c.metadata_version && <Button size="sm" variant="ghost" onClick={() => go('schema')}><ScanSearch className="h-3.5 w-3.5" /> Explore</Button>}
        <span className="ms-auto flex gap-0.5">
          {canEdit && <IconBtn label="Edit" onClick={onEdit}><Pencil className="h-3.5 w-3.5" /></IconBtn>}
          {canEdit && <IconBtn label={`Rotate credentials${c.secret_rotated_at ? ` (last ${ago(c.secret_rotated_at)})` : ''}`} onClick={onRotate}><KeyRound className="h-3.5 w-3.5" /></IconBtn>}
          {canEdit && <IconBtn label={c.enabled ? 'Disable' : 'Enable'} onClick={() => toggle.mutate(undefined)}><Power className="h-3.5 w-3.5" /></IconBtn>}
          {owner && <IconBtn label="Delete (archived instead when a mapping uses it)" danger onClick={() => void (async () => { if (await confirmDialog({ title: 'Remove this connection?', message: `“${c.name}” is deleted, or archived when a mapping still uses it.`, confirmLabel: 'Remove', destructive: true })) remove.mutate(undefined) })()}><Archive className="h-3.5 w-3.5" /></IconBtn>}
        </span>
      </div>
    </article>
  )
}

function IconBtn({ label, onClick, children, danger }: { label: string; onClick: () => void; children: React.ReactNode; danger?: boolean }) {
  return <button type="button" aria-label={label} title={label} onClick={onClick} className={cn('rounded-lg p-1.5 text-gray-500 hover:bg-surface hover:text-gray-900', danger && 'hover:text-red-600')}>{children}</button>
}

const DEFAULT_PORT: Record<Engine, number> = { postgres: 5432, oracle: 1521 }

function ConnDialog({ project, conn, onClose }: { project: Project; conn: Connection | null; onClose: () => void }) {
  const [engine, setEngine] = useState<Engine>(conn?.engine ?? 'postgres')
  const [env, setEnv] = useState<Env>(conn?.environment ?? 'test')
  const [name, setName] = useState(conn?.name ?? '')
  const p0 = conn?.params ?? {}
  const [f, setF] = useState<Record<string, any>>({ host: p0.host ?? '', port: p0.port ?? DEFAULT_PORT[engine], database: p0.database ?? '', service_name: p0.service_name ?? '', sid: p0.sid ?? '',
    alias: p0.alias ?? '', username: p0.username ?? '', tls: p0.tls?.mode ?? (engine === 'postgres' ? 'prefer' : 'disable'), connect_timeout_s: p0.connect_timeout_s ?? 10, query_timeout_s: p0.query_timeout_s ?? 0,
    schemas: (p0.schemas ?? []).join(', '), oraMode: p0.alias ? 'alias' : p0.sid ? 'sid' : 'service' })
  const [password, setPassword] = useState('')
  const [result, setResult] = useState<TestResult | null>(null)
  const set = (k: string, v: any) => { setF((x) => ({ ...x, [k]: v })); setResult(null) }
  const params = () => {
    const base: Record<string, any> = { username: f.username, tls: { mode: f.tls }, connect_timeout_s: Number(f.connect_timeout_s), query_timeout_s: Number(f.query_timeout_s),
      schemas: String(f.schemas).split(/[,\s]+/).map((s) => s.trim()).filter(Boolean) }
    if (engine === 'oracle' && f.oraMode === 'alias') return { ...base, alias: f.alias }
    Object.assign(base, { host: f.host, port: Number(f.port) })
    if (engine === 'postgres') return { ...base, database: f.database }
    return f.oraMode === 'sid' ? { ...base, sid: f.sid } : { ...base, service_name: f.service_name }
  }
  const test = useAct(() => send<TestResult>('POST', '/connections/test', { engine, params: params(), password, connection_id: conn?.id, project_id: conn ? undefined : project.id }), { onDone: setResult })
  const save = useAct(async () => {
    if (conn) {
      const r = await send<Connection>('PATCH', `/connections/${conn.id}`, { version: conn.version, name, environment: env, params: params() })
      if (password) await send('POST', `/connections/${conn.id}/rotate`, { password })
      return r
    }
    return send<Connection>('POST', `/projects/${project.id}/connections`, { name, engine, environment: env, params: params(), password })
  }, { ok: conn ? 'Connection saved' : 'Connection created', invalidate: [['dbc', 'connections', project.id], ['dbc', 'projects']], onDone: onClose })
  const label = 'block text-xs font-bold text-gray-600'
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="max-h-[90vh] max-w-2xl overflow-y-auto">
        <DialogHeader className="flex-col items-start gap-1"><DialogTitle>{conn ? `Edit ${conn.name}` : 'New connection'}</DialogTitle>
          <DialogDescription className="block text-xs font-normal leading-snug text-gray-600">Use a least-privilege, read-only account. The password is encrypted at rest and never returned.</DialogDescription></DialogHeader>
        <form id="dbc-conn" className="grid gap-3 sm:grid-cols-2" onSubmit={(e) => { e.preventDefault(); save.mutate(undefined) }}>
          <div className="sm:col-span-2 flex flex-wrap items-center gap-3">
            <Seg label="Engine" value={engine} onChange={(v) => { if (!conn) { setEngine(v); set('port', DEFAULT_PORT[v]); set('tls', v === 'postgres' ? 'prefer' : 'disable') } }}
              options={[{ id: 'postgres', label: <span className="flex items-center gap-1.5"><EngineMark engine="postgres" />PostgreSQL</span> }, { id: 'oracle', label: <span className="flex items-center gap-1.5"><EngineMark engine="oracle" />Oracle</span> }]} />
            {conn && <span className="text-[11px] text-gray-500">The engine of an existing connection cannot change.</span>}
          </div>
          <label className={label}>Name<Input required maxLength={120} value={name} onChange={(e) => setName(e.target.value)} className="mt-1" placeholder="Core DB – production" /></label>
          <div className={label}>Environment
            <div className="mt-1 flex flex-wrap gap-1">{(['production', 'staging', 'test', 'development'] as Env[]).map((e) => (
              <button key={e} type="button" onClick={() => setEnv(e)} aria-pressed={env === e} className={cn('rounded-lg border-2 p-0.5', env === e ? 'border-primary' : 'border-transparent opacity-60 hover:opacity-100')}><EnvBadge env={e} /></button>))}</div>
            {env === 'production' && <div className="mt-1 text-[11px] font-semibold text-red-600">Production runs may need an administrator and always need an explicit confirmation.</div>}
          </div>
          {engine === 'oracle' && (
            <div className="sm:col-span-2"><Seg label="Oracle address" value={f.oraMode} onChange={(v) => set('oraMode', v)} options={[{ id: 'service', label: 'Service name' }, { id: 'sid', label: 'SID' }, { id: 'alias', label: 'Descriptor / alias' }]} /></div>
          )}
          {engine === 'oracle' && f.oraMode === 'alias' ? (
            <label className={cn(label, 'sm:col-span-2')}>Connect descriptor or TNS alias<Input value={f.alias} onChange={(e) => set('alias', e.target.value)} className="mt-1 font-mono" placeholder="(DESCRIPTION=(ADDRESS=(PROTOCOL=TCP)(HOST=db1)(PORT=1521))(CONNECT_DATA=(SERVICE_NAME=ORCLPDB1)))" /></label>
          ) : (<>
            <label className={label}>Host<Input required value={f.host} onChange={(e) => set('host', e.target.value)} className="mt-1 font-mono" placeholder="db.internal or 10.0.0.12" /></label>
            <label className={label}>Port<Input required type="number" min={1} max={65535} value={f.port} onChange={(e) => set('port', e.target.value)} className="mt-1" /></label>
            {engine === 'postgres' ? <label className={label}>Database<Input required value={f.database} onChange={(e) => set('database', e.target.value)} className="mt-1 font-mono" /></label>
              : f.oraMode === 'sid' ? <label className={label}>SID<Input required value={f.sid} onChange={(e) => set('sid', e.target.value)} className="mt-1 font-mono" /></label>
                : <label className={label}>Service name<Input required value={f.service_name} onChange={(e) => set('service_name', e.target.value)} className="mt-1 font-mono" /></label>}
          </>)}
          <label className={label}>User<Input required value={f.username} onChange={(e) => set('username', e.target.value)} className="mt-1 font-mono" autoComplete="off" /></label>
          <label className={label}>Password<div className="relative mt-1"><Lock className="pointer-events-none absolute start-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-gray-400" />
            <Input type="password" value={password} onChange={(e) => { setPassword(e.target.value); setResult(null) }} className="ps-8" autoComplete="new-password" placeholder={conn?.has_password ? 'unchanged — type to replace' : ''} /></div></label>
          <label className={label}>TLS
            <select value={f.tls} onChange={(e) => set('tls', e.target.value)} className="mt-1 block h-9 w-full rounded-lg border border-border bg-surface px-2 text-sm">
              <option value="disable">Off</option>{engine === 'postgres' && <option value="prefer">Prefer</option>}<option value="require">Required (encrypt)</option><option value="verify-ca">Verify certificate authority</option><option value="verify-full">Verify CA and host name</option>
            </select></label>
          <label className={cn(label, 'sm:col-span-2')}>Schemas to discover <span className="font-normal text-gray-400">(empty: {engine === 'oracle' ? "the user's own schema" : 'all readable schemas'})</span>
            <Input value={f.schemas} onChange={(e) => set('schemas', e.target.value)} className="mt-1 font-mono" placeholder="SALES, BILLING" /></label>
          <details className="sm:col-span-2 rounded-xl border border-border px-3 py-2">
            <summary className="cursor-pointer text-xs font-bold text-gray-600">Timeouts</summary>
            <div className="mt-2 grid gap-3 sm:grid-cols-2">
              <label className={label}>Connect timeout (s)<Input type="number" min={1} max={120} value={f.connect_timeout_s} onChange={(e) => set('connect_timeout_s', e.target.value)} className="mt-1" /></label>
              <label className={label}>Query timeout (s, 0 = none)<Input type="number" min={0} max={86400} value={f.query_timeout_s} onChange={(e) => set('query_timeout_s', e.target.value)} className="mt-1" /></label>
            </div>
          </details>
        </form>
        {result && <Diagnostics r={result} />}
        <DialogFooter className="gap-2">
          <Button variant="outline" onClick={() => test.mutate(undefined)} disabled={test.isPending}><PlugZap className={cn('h-4 w-4', test.isPending && 'animate-pulse')} /> {test.isPending ? 'Testing…' : 'Test connection'}</Button>
          <span className="flex-1" />
          <Button variant="outline" onClick={onClose}>Cancel</Button>
          <Button type="submit" form="dbc-conn" disabled={save.isPending || !name.trim()}>{conn ? 'Save' : 'Create'}</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

/** The stages of a connection test, each green / red / grey, with the identity and permissions found and the hint for a failure. */
export function Diagnostics({ r }: { r: TestResult }) {
  const order = ['network', 'connect', 'auth', 'query', 'ready']
  const failedAt = r.ok ? null : r.stage
  const steps = [{ id: 'network', label: 'Network' }, { id: 'auth', label: 'Authentication' }, { id: 'query', label: 'Permissions' }, { id: 'ready', label: 'Identity' }]
  const state = (id: string) => {
    if (r.ok) return 'ok'
    const fi = order.indexOf(failedAt === 'connect' ? 'auth' : failedAt ?? '')
    const si = order.indexOf(id)
    return si < fi ? 'ok' : si === fi ? 'fail' : 'skip'
  }
  return (
    <div className={cn('rounded-2xl border p-3', r.ok ? 'border-emerald-300 bg-emerald-50/60' : 'border-red-300 bg-red-50/60')} role="status">
      <ol className="mb-2 flex flex-wrap items-center gap-1.5">
        {steps.map((s, i) => {
          const st = state(s.id)
          return (
            <li key={s.id} className="flex items-center gap-1.5">
              <span className={cn('flex items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-bold', st === 'ok' ? 'bg-emerald-600 text-white' : st === 'fail' ? 'bg-red-600 text-white' : 'bg-gray-200 text-gray-500')}>
                {st === 'ok' ? <CheckCircle2 className="h-3 w-3" /> : st === 'fail' ? <XCircle className="h-3 w-3" /> : <CircleAlert className="h-3 w-3" />}{s.label}</span>
              {i < steps.length - 1 && <span className="h-px w-3 bg-gray-300" aria-hidden />}
            </li>
          )
        })}
        <span className="ms-auto text-[11px] font-bold text-gray-500">{r.latency_ms} ms</span>
      </ol>
      {r.ok && r.identity && (
        <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-0.5 text-xs">
          <dt className="text-gray-500">Server</dt><dd className="font-semibold">{r.identity.version}</dd>
          <dt className="text-gray-500">Database</dt><dd className="font-mono">{r.identity.database} as {r.identity.user}{r.identity.replica ? ' (read replica)' : ''}</dd>
          {r.permissions && <><dt className="text-gray-500">Readable tables</dt><dd>{fmtInt(Number(r.permissions.readable_tables))}</dd></>}
        </dl>
      )}
      {!r.ok && r.error && <div className="text-sm"><b className="text-red-700">{r.error.message}</b>{r.error.hint && <div className="text-gray-700">{r.error.hint}</div>}</div>}
      {r.warnings?.map((w) => <div key={w} className="mt-1 flex gap-1.5 text-[11px] text-amber-800"><ShieldAlert className="mt-0.5 h-3.5 w-3.5 shrink-0" />{w}</div>)}
    </div>
  )
}

function RotateDialog({ conn, onClose }: { conn: Connection; onClose: () => void }) {
  const [pw, setPw] = useState('')
  const go = useAct(() => send('POST', `/connections/${conn.id}/rotate`, { password: pw }), { ok: 'Credentials rotated', invalidate: [['dbc', 'connections', conn.project_id]], onDone: onClose })
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="max-w-md">
        <DialogHeader className="flex-col items-start gap-1"><DialogTitle>Rotate credentials — {conn.name}</DialogTitle><DialogDescription className="block text-xs font-normal leading-snug text-gray-600">The new password replaces the stored one at once; running comparisons keep their open sessions.</DialogDescription></DialogHeader>
        <form id="dbc-rot" onSubmit={(e) => { e.preventDefault(); if (pw) go.mutate(undefined) }}><Input autoFocus type="password" autoComplete="new-password" value={pw} onChange={(e) => setPw(e.target.value)} placeholder="New password" /></form>
        <DialogFooter><Button variant="outline" onClick={onClose}>Cancel</Button><Button type="submit" form="dbc-rot" disabled={!pw || go.isPending}><KeyRound className="h-4 w-4" /> Rotate</Button></DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
