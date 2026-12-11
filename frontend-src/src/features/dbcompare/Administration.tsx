import { useEffect, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Lock, OctagonX, Power, ScrollText, Search, Settings2, ShieldCheck } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { cn } from '@/lib/utils'
import { confirmDialog } from '@/store/confirm'
import { get, send } from './api'
import { ErrorBox, Panel, Skeleton, fmtInt, useAct, when } from './ui'

interface Pol { policies: Record<string, any>; defaults: Record<string, any>; canon_version: string; hash_alg: string; default_normalization: Record<string, any>; is_admin: boolean }
const FIELDS: { k: string; label: string; help: string; min?: number; max?: number }[] = [
  { k: 'max_concurrent_runs', label: 'Concurrent runs', help: 'Worker processes running at once on this deployment', min: 1, max: 50 },
  { k: 'fetch_size', label: 'Fetch size', help: 'Rows per round trip to a database (bounded memory)', min: 100, max: 100000 },
  { k: 'rows_per_bucket', label: 'Rows per partition', help: 'Target size of a hash partition; more partitions = finer checkpoints', min: 1000, max: 5000000 },
  { k: 'max_run_rows', label: 'Max rows per run', help: '0 = no limit; preflight blocks bigger runs', min: 0, max: 10000000000 },
  { k: 'max_stored_differences', label: 'Stored differences per dataset', help: 'Beyond this, differences are counted but not stored', min: 100, max: 10000000 },
  { k: 'export_row_limit', label: 'Export row limit', help: 'Maximum differences per export', min: 1000, max: 50000000 },
  { k: 'max_attempts', label: 'Attempts per run', help: 'Automatic retries of a crashed or failed worker', min: 1, max: 20 },
  { k: 'retention_days', label: 'Retention (days)', help: 'Finished runs and their differences are deleted after this; 0 keeps them', min: 0, max: 3650 },
]

export function Administration() {
  const q = useQuery({ queryKey: ['dbc', 'policies'], queryFn: () => get<Pol>('/policies') })
  const [draft, setDraft] = useState<Record<string, any>>({})
  useEffect(() => { if (q.data) setDraft(q.data.policies) }, [q.data])
  const save = useAct((body: Record<string, any>) => send<Pol>('PATCH', '/policies', body), { ok: 'Policies saved', invalidate: [['dbc', 'policies']] })
  if (q.isLoading) return <Skeleton rows={5} />
  if (q.error) return <ErrorBox error={q.error} />
  const p = q.data!
  const admin = p.is_admin
  const changed = Object.fromEntries(Object.entries(draft).filter(([k, v]) => p.policies[k] !== v && FIELDS.some((f) => f.k === k)))
  const kill = !!p.policies.kill_switch
  return (
    <div className="space-y-3">
      {!admin && <div className="flex items-center gap-2 rounded-2xl border border-border bg-muted/50 px-4 py-2 text-sm text-gray-600"><Lock className="h-4 w-4" /> Read only: administrators change these policies.</div>}
      {kill && (
        <div className="flex flex-wrap items-center gap-3 rounded-2xl border border-red-300 bg-red-50 px-4 py-2 text-sm text-red-800" role="status">
          <OctagonX className="h-4 w-4 shrink-0" /><b>All comparisons are stopped.</b>
          {admin && <Button size="sm" className="ms-auto" disabled={save.isPending} onClick={() => save.mutate({ kill_switch: false })}><Power className="h-3.5 w-3.5" /> Turn off</Button>}
        </div>)}
      <div className="grid gap-3 xl:grid-cols-[minmax(0,1.3fr)_minmax(0,1fr)]">
        <Panel title="Execution limits" icon={Settings2} tone="from-indigo-500 to-violet-500"
          actions={admin && Object.keys(changed).length > 0 && <><Button size="sm" variant="ghost" onClick={() => setDraft(p.policies)}>Discard</Button><Button size="sm" onClick={() => save.mutate(changed)} disabled={save.isPending}>Save {Object.keys(changed).length} change(s)</Button></>}>
          <div className="grid gap-2 md:grid-cols-2">
            {FIELDS.map((f) => {
              const v = draft[f.k], bad = typeof v !== 'number' || !Number.isInteger(v) || (f.min != null && v < f.min) || (f.max != null && v > f.max)
              return (
                <label key={f.k} className={cn('rounded-xl border px-3 py-2', changed[f.k] !== undefined ? 'border-primary/60 bg-primary/5' : 'border-border')}>
                  <div className="flex items-center justify-between gap-2"><span className="text-sm font-bold text-gray-900">{f.label}</span>
                    <input type="number" disabled={!admin} min={f.min} max={f.max} value={v ?? ''} onChange={(e) => setDraft((d) => ({ ...d, [f.k]: e.target.value === '' ? '' : Number(e.target.value) }))}
                      aria-invalid={bad} className={cn('h-8 w-32 rounded-lg border bg-surface px-2 text-end text-sm tabular-nums', bad ? 'border-red-500' : 'border-border')} /></div>
                  <div className="text-[11px] text-gray-500">{f.help} · default {fmtInt(p.defaults[f.k])}</div>
                </label>
              )
            })}
            <label className="flex items-center justify-between gap-2 rounded-xl border border-border px-3 py-2 md:col-span-2">
              <span><span className="block text-sm font-bold text-gray-900">Production runs need an administrator</span><span className="text-[11px] text-gray-500">Only administrators may start runs that read a production connection.</span></span>
              <input type="checkbox" disabled={!admin || save.isPending} checked={!!p.policies.prod_requires_admin} onChange={(e) => save.mutate({ prod_requires_admin: e.target.checked })} /></label>
          </div>
        </Panel>
        <Panel title="Comparison engine" icon={ShieldCheck} tone="from-emerald-500 to-teal-500">
          <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1.5 text-[13px]">
            <dt className="text-gray-500">Normalization rules</dt><dd className="font-mono font-bold">{p.canon_version}</dd>
            <dt className="text-gray-500">Row hash</dt><dd className="font-mono font-bold">{p.hash_alg}</dd>
          </dl>
          <div className="mt-3 text-[11px] font-black uppercase tracking-widest text-gray-500">Default normalization policy</div>
          <div className="mt-1 flex flex-wrap gap-1" data-no-i18n dir="ltr">{Object.entries(p.default_normalization).map(([k, v]) => <span key={k} className="rounded-lg bg-muted px-2 py-0.5 font-mono text-[11px]">{k} = <b>{String(v)}</b></span>)}</div>
        </Panel>
      </div>
      {admin && <AuditLog />}
    </div>
  )
}

function AuditLog() {
  const [q, setQ] = useState(''), [qd, setQd] = useState('')
  useEffect(() => { const t = window.setTimeout(() => setQd(q), 300); return () => window.clearTimeout(t) }, [q])
  const a = useQuery({ queryKey: ['dbc', 'audit', qd], queryFn: () => get<{ events: { id: number; created_at: string; username: string; event_type: string; detail: string; severity: string }[] }>(`/audit?limit=300&q=${encodeURIComponent(qd)}`), placeholderData: (x) => x })
  return (
    <Panel title="Audit trail" icon={ScrollText} tone="from-slate-600 to-slate-800" bodyClass="p-0"
      actions={<div className="relative"><Search className="pointer-events-none absolute start-2 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-gray-400" /><Input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search user or detail…" aria-label="Search the audit trail" className="h-8 w-56 ps-7 text-sm" /></div>}>
      {a.error ? <div className="p-3"><ErrorBox error={a.error} /></div> : (
        <div className="max-h-[460px] overflow-auto">
          <table className="w-full min-w-[720px] text-sm">
            <thead className="sticky top-0 bg-surface"><tr className="border-b border-border text-[11px] uppercase tracking-wider text-gray-500"><th className="p-2 text-start">When</th><th className="p-2 text-start">User</th><th className="p-2 text-start">Event</th><th className="p-2 text-start">Detail</th></tr></thead>
            <tbody>{(a.data?.events ?? []).map((e) => (
              <tr key={e.id} className="border-b border-border/60">
                <td className="whitespace-nowrap p-2 text-[12px] text-gray-500">{when(e.created_at)}</td><td className="p-2 text-[12px] font-bold">{e.username}</td>
                <td className="p-2"><span className={cn('rounded-full px-2 py-0.5 font-mono text-[10px] font-bold', e.severity === 'warning' ? 'bg-amber-100 text-amber-900' : e.severity === 'error' ? 'bg-red-100 text-red-800' : 'bg-slate-100 text-slate-700')}>{e.event_type.replace(/^dbc_/, '')}</span></td>
                <td className="max-w-[520px] truncate p-2 text-[12px] text-gray-700" title={e.detail}>{e.detail}</td>
              </tr>
            ))}{a.data && !a.data.events.length && <tr><td colSpan={4} className="p-6 text-center text-gray-500">No matching event.</td></tr>}</tbody>
          </table>
        </div>
      )}
    </Panel>
  )
}
