import { InfoTip } from '@/components/ui/hint'
import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import { Archive, Check, HardDrive, KeyRound, LogIn, Pencil, RotateCcw, ScrollText, Settings2, SlidersHorizontal, type LucideIcon } from 'lucide-react'
import { apiFetch } from '@/lib/api'
import { cn } from '@/lib/utils'
import { Card, CardContent, CardHeader, SectionPill } from '@/components/ui/card'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { PasswordInput } from '@/components/ui/password-input'
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle, DialogFooter } from '@/components/ui/dialog'
import type { SystemConfigListResponse, SystemConfigRow } from '@/types/api'

// Configuration > Settings: the settings an administrator may change while the application runs, grouped, in plain words.
// Install settings (database, Redis, the host name, TLS) and the stack's passwords are not here: they are set on the server
// (docker/.env) because the application needs them before it can start; Configuration > Secrets shows their health.

const GROUP_ICON: Record<string, { icon: LucideIcon; color: 'indigo' | 'green' | 'amber' | 'blue' | 'teal' }> = {
  'Sign-in': { icon: LogIn, color: 'indigo' },
  'Team Workspace storage': { icon: HardDrive, color: 'green' },
  Backups: { icon: Archive, color: 'amber' },
  'Audit log': { icon: ScrollText, color: 'blue' },
}

/** The value as a person reads it: "6 hours", "Administrators", "set" / "not set" for a secret. */
function shown(row: SystemConfigRow, value = row.value ?? '') {
  if (row.is_secret) return value ? 'set' : 'not set'
  if (row.kind === 'choice') return row.choices?.find((c) => c[0] === value)?.[1] ?? value
  if (row.kind === 'int') return value === '' ? '—' : `${Number(value).toLocaleString()}${row.unit ? ` ${row.unit}` : ''}`
  return value || 'empty'
}

function SettingRow({ row, onEdit }: { row: SystemConfigRow; onEdit: () => void }) {
  const isDefault = !row.is_secret && (row.value ?? '') === (row.default ?? '')
  return (
    <div className="flex flex-wrap items-center gap-x-6 gap-y-2 py-3.5" data-setting={row.key}>
      <div className="min-w-[16rem] flex-1">
        <div className="text-sm font-bold text-gray-900">{row.label ?? row.key}</div>
        <p className="mt-0.5 max-w-2xl text-xs leading-relaxed text-gray-500">{row.description}</p>
        <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-0.5 text-[11px] text-gray-400">
          <code className="font-mono" title="The name of this setting (also used by ./manage.sh and in the environment)">{row.key}</code>
          {row.applies && <span>takes effect {row.applies}</span>}
          {row.updated_by && <span>changed by {row.updated_by}{row.updated_at ? ` · ${new Date(row.updated_at).toLocaleString()}` : ''}</span>}
          {row.source === 'environment' && <span title="No value saved here: the value comes from the server's environment">from the server's environment</span>}
        </div>
      </div>
      <div className="flex shrink-0 items-center gap-2">
        <span className={cn('whitespace-nowrap rounded-lg px-2.5 py-1 text-sm font-semibold tabular-nums ring-1',
          row.is_secret ? (row.value ? 'bg-emerald-50 text-emerald-800 ring-emerald-200' : 'bg-gray-50 text-gray-500 ring-gray-200')
            : 'bg-primary/5 text-gray-900 ring-primary/20')}>
          {row.is_secret && <KeyRound className="me-1 inline h-3.5 w-3.5 align-[-2px]" aria-hidden />}{shown(row)}
        </span>
        {!row.is_secret && <span className={cn('w-14 text-[11px]', isDefault ? 'text-gray-400' : 'font-semibold text-amber-700')}>{isDefault ? 'default' : 'changed'}</span>}
        <Button variant="outline" size="sm" onClick={onEdit} aria-label={`Change ${row.label ?? row.key}`}><Pencil className="h-3.5 w-3.5" />Change</Button>
      </div>
    </div>
  )
}

function EditDialog({ row, onClose }: { row: SystemConfigRow | null; onClose: () => void }) {
  const qc = useQueryClient()
  const [value, setValue] = useState('')
  const [forKey, setForKey] = useState<string | null>(null)
  if (row && forKey !== row.key) { setForKey(row.key); setValue(row.is_secret ? '' : row.value ?? '') }
  const save = useMutation({
    mutationFn: (v: string) => apiFetch<{ note?: string }>('/api/admin/config', { method: 'PUT', body: { key: row!.key, value: v } }),
    onSuccess: (r) => {
      qc.invalidateQueries({ queryKey: ['admin', 'system-config'] })
      toast.success(`${row!.label ?? row!.key} saved`, { description: r?.note })
      onClose()
    },
    onError: (err: Error) => toast.error(err.message),
  })
  const num = row?.kind === 'int'
  const n = Number(value)
  const bad = num && (value.trim() === '' || !Number.isInteger(n) || (row?.min != null && n < row.min) || (row?.max != null && n > row.max))
  return (
    <Dialog open={!!row} onOpenChange={(o) => { if (!o) { setForKey(null); onClose() } }}>
      <DialogContent className="max-w-lg">
        <DialogHeader className="flex-col items-start gap-1">
          <DialogTitle>{row?.label ?? row?.key}</DialogTitle>
          <DialogDescription className="text-sm font-normal text-gray-500">{row?.description}</DialogDescription>
        </DialogHeader>
        {row && (
          <form id="setting-form" onSubmit={(e) => { e.preventDefault(); if (!bad) save.mutate(value) }} className="space-y-2">
            {row.kind === 'choice' && (
              <div role="radiogroup" aria-label={row.label} className="grid gap-2">
                {row.choices?.map(([id, label]) => (
                  <button key={id} type="button" role="radio" aria-checked={value === id} onClick={() => setValue(id)}
                    className={cn('flex items-center gap-3 rounded-xl border p-3 text-start text-sm transition-colors',
                      value === id ? 'border-primary bg-primary/5 font-bold text-gray-900' : 'border-border hover:border-primary/60')}>
                    <span className={cn('grid h-5 w-5 shrink-0 place-items-center rounded-full border-2', value === id ? 'border-primary bg-primary text-white' : 'border-gray-300')}>
                      {value === id && <Check className="h-3 w-3" aria-hidden />}
                    </span>{label}
                  </button>
                ))}
              </div>
            )}
            {num && (
              <div>
                <div className="flex items-center gap-2">
                  <Input type="number" inputMode="numeric" autoFocus value={value} min={row.min ?? undefined} max={row.max ?? undefined}
                    onChange={(e) => setValue(e.target.value)} aria-label={row.label} aria-invalid={bad || undefined} className="max-w-[12rem] tabular-nums" />
                  {row.unit && <span className="text-sm font-semibold text-gray-600">{row.unit}</span>}
                </div>
                <p className={cn('mt-1.5 text-xs', bad ? 'font-semibold text-danger' : 'text-gray-500')}>
                  A whole number from {row.min?.toLocaleString()} to {row.max?.toLocaleString()}. Default: {shown(row, row.default ?? '')}.
                </p>
              </div>
            )}
            {row.kind === 'text' && <Input autoFocus value={value} onChange={(e) => setValue(e.target.value)} aria-label={row.label} placeholder="Empty" />}
            {row.is_secret && (
              <div>
                <PasswordInput autoFocus value={value} onChange={(e) => setValue(e.target.value)} placeholder="New value" aria-label={row.label} />
                <p className="mt-1.5 text-xs text-gray-500">The current value is never shown. Saving an empty value removes it.</p>
              </div>
            )}
          </form>
        )}
        <DialogFooter className="items-center gap-2 sm:justify-between">
          {row && !row.is_secret && row.default != null && value !== row.default
            ? <Button variant="ghost" size="sm" onClick={() => setValue(row.default ?? '')}><RotateCcw className="h-3.5 w-3.5" />Use the default</Button>
            : <span />}
          <div className="flex gap-2">
            <Button variant="outline" onClick={onClose}>Cancel</Button>
            <Button type="submit" form="setting-form" disabled={save.isPending || !!bad}>{save.isPending ? 'Saving…' : 'Save'}</Button>
          </div>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

export function SystemConfigSection() {
  const [editing, setEditing] = useState<SystemConfigRow | null>(null)
  const { data, isLoading, error } = useQuery({
    queryKey: ['admin', 'system-config'],
    queryFn: () => apiFetch<SystemConfigListResponse>('/api/admin/config'),
  })
  const rows = data?.config ?? []
  const groups = [...new Set(rows.map((r) => r.group ?? 'Other'))]

  const [verify, setVerify] = useState<{ all_ok?: boolean; backends?: { instance: string; ok: boolean; version: string; applied_at: number }[] } | null>(null)
  const verifyAll = async () => {
    try {
      const r = await apiFetch<NonNullable<typeof verify>>('/api/admin/config/verify')
      setVerify(r)
      toast[r.all_ok ? 'success' : 'warning'](r.all_ok ? `All ${r.backends?.length} backend(s) use the current settings` : 'A backend has not applied the latest change yet: check again in a few seconds')
    } catch (e) { toast.error((e as Error).message) }
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-3 rounded-2xl border border-border bg-surface/80 px-4 py-3 text-sm text-gray-600">
        <SlidersHorizontal className="h-4 w-4 shrink-0 text-primary" aria-hidden />
        <span className="min-w-[14rem] flex-1">Settings you can change while the application runs. A change applies on every backend within about a second and is written to the audit log.</span>
        {verify?.backends && (
          <span className={cn('rounded-full px-2 py-0.5 text-xs font-bold', verify.all_ok ? 'bg-emerald-100 text-emerald-700' : 'bg-amber-100 text-amber-800')}
            title={verify.backends.map((b) => `${b.instance}: ${b.ok ? 'up to date' : 'NOT up to date'}`).join('\n')}>
            {verify.backends.filter((b) => b.ok).length}/{verify.backends.length} backends in sync
          </span>
        )}
        <Button size="sm" variant="outline" onClick={verifyAll} title="Ask every running backend whether it uses the current values">Check all backends</Button>
      </div>
      {error && <p className="p-4 text-center text-danger">Could not load the settings: {(error as Error).message}</p>}
      {!error && isLoading && <p className="p-4 text-center text-gray-400">Loading…</p>}
      {groups.map((g) => {
        const look = GROUP_ICON[g] ?? { icon: Settings2, color: 'teal' as const }
        return (
          <Card key={g} noFold data-setting-group={g}>
            <CardHeader className="border-none pb-0"><SectionPill icon={look.icon} color={look.color} className="mb-0">{g}</SectionPill></CardHeader>
            <CardContent className="divide-y divide-border pt-1">
              {rows.filter((r) => (r.group ?? 'Other') === g).map((r) => <SettingRow key={r.key} row={r} onEdit={() => setEditing(r)} />)}
            </CardContent>
          </Card>
        )
      })}
      <EditDialog row={editing} onClose={() => setEditing(null)} />
    </div>
  )
}

export function SecretsSection() {
  const { data, error } = useQuery({
    queryKey: ['admin', 'secrets-status'],
    queryFn: () => apiFetch<{ secrets: { name: string; label?: string; used_by: string; rotate: string; visible: boolean; source: string; length: number | null; fingerprint: string | null; weak: boolean }[]; note: string }>('/api/admin/secrets-status'),
  })
  const INFO = 'These passwords and keys are needed before the application can reach its own database, so they are kept on the server (docker/.env, handed to the containers as Docker secrets) and changed there with the command shown. Values are never shown: the fingerprint lets you check that every service holds the same one.'
  return (
    <Card noFold className="border-t-4 border-t-rose-400">
      <CardHeader className="flex flex-wrap items-center justify-between gap-2 border-none pb-0">
        <SectionPill icon={KeyRound} color="pink" className="mb-0">Secrets of the stack (status only)</SectionPill>
        <InfoTip text={INFO} />
      </CardHeader>
      <CardContent>
        {error && <p className="p-3 text-center text-danger">{(error as Error).message}</p>}
        {data && (
          <div className="overflow-x-auto">
            <div className="overflow-hidden rounded-2xl border border-rose-100 shadow-sm">
              <table className="w-full text-sm">
                <thead>
                  <tr className="bg-fill-primary text-start text-xs uppercase tracking-wider text-white">
                    <th className="p-3.5 font-bold">Secret</th><th className="p-3.5 font-bold">Used by</th><th className="p-3.5 font-bold">Source</th>
                    <th className="p-3.5 font-bold">Length</th><th className="p-3.5 font-bold">Fingerprint</th><th className="p-3.5 font-bold">Status</th><th className="p-3.5 font-bold">How to change</th>
                  </tr>
                </thead>
                <tbody>{data.secrets.map((x, idx) => (
                  <tr key={x.name} className={`border-b border-slate-100 align-top transition-colors last:border-0 hover:bg-rose-50/70 ${idx % 2 ? 'bg-slate-50/60' : 'bg-surface'}`}>
                    <td className="p-3"><div className="flex items-start gap-2.5"><span className={`mt-0.5 h-8 w-1.5 shrink-0 rounded-full ${x.weak ? 'bg-rose-500' : x.visible ? 'bg-emerald-400' : 'bg-slate-300'}`} />
                      <span><span className="block font-bold text-gray-900">{x.label ?? x.name}</span><code className="font-mono text-[11px] text-gray-400">{x.name}</code></span></div></td>
                    <td className="p-3 text-slate-700">{x.used_by}</td>
                    <td className="p-3"><span className="rounded-md bg-violet-100 px-1.5 py-0.5 text-[11px] font-bold text-violet-700">{x.source}</span></td>
                    <td className="num p-3">{x.length ?? '—'}</td>
                    <td className="p-3">{x.fingerprint ? <span className="rounded-lg bg-emerald-50 px-2 py-1 font-mono text-[12px] font-semibold text-emerald-800 ring-1 ring-emerald-200">{x.fingerprint}</span> : <span className="text-slate-400">—</span>}</td>
                    <td className="p-3">{x.weak
                      ? <span className="rounded-full bg-rose-100 px-2.5 py-1 text-xs font-extrabold text-rose-700">WEAK</span>
                      : x.visible ? <span className="rounded-full bg-emerald-100 px-2.5 py-1 text-xs font-bold text-emerald-700">ok</span>
                      : <span className="rounded-full bg-slate-100 px-2.5 py-1 text-xs font-semibold text-slate-500">n/a here</span>}</td>
                    <td className="p-3"><code className="rounded-md bg-amber-50 px-2 py-1 font-mono text-[11px] text-amber-900 ring-1 ring-amber-200">{x.rotate}</code></td>
                  </tr>))}</tbody>
              </table>
            </div>
          </div>
        )}
      </CardContent>
    </Card>
  )
}
