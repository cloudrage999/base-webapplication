import { useEffect, useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import {
  CheckCircle2,
  Copy,
  Database,
  Download,
  Pencil,
  Plug,
  Plus,
  Server,
  Settings2,
  Trash2,
  Unplug,
  Upload,
  XCircle,
  SlidersHorizontal,
} from 'lucide-react'
import { apiFetch } from '@/lib/api'
import { alertDialog, confirmDialog } from '@/store/confirm'
import { useAuthStore } from '@/store/auth'
import { useSessionStore } from '@/store/session'
import { logOperation } from '@/store/oplog'
import { noteLocalDisconnect, refreshSessionInfo } from '@/lib/session-sync'
import { queryClient } from '@/lib/queryClient'
import { wsManager } from '@/lib/websocket'
import { shareToTeam } from '@/lib/teamShare'
import { Share2 } from 'lucide-react'
import { downloadJson, sanitizeFilename } from '@/lib/export'
import { Card, CardContent, CardHeader, SectionPill } from '@/components/ui/card'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Badge } from '@/components/ui/badge'
import { Checkbox } from '@/components/ui/checkbox'
import { PasswordInput } from '@/components/ui/password-input'
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogFooter } from '@/components/ui/dialog'
import { TestResultDialog } from './TestResultDialog'
import type {
  DbClientInfo,
  DbConfig,
  DbConfigListResponse,
  DbConfigPayload,
  DbTestResponse,
  HubConfig,
  HubConfigDetail,
  HubConfigPayload,
  HubTestConnectionResult,
  SessionCreateResponse,
  SessionEndResponse,
  SystemConfigListResponse,
  SystemConfigRow,
} from '@/types/api'


export function keyTone(key: string) {
  const k = key.toUpperCase()
  if (k.startsWith('REDIS')) return { label: 'Redis', bar: 'bg-rose-500', chip: 'bg-rose-100 text-rose-700' }
  if (k.startsWith('KAFKA')) return { label: 'Kafka', bar: 'bg-amber-500', chip: 'bg-amber-100 text-amber-700' }
  if (k.startsWith('MMTP')) return { label: 'MMTP', bar: 'bg-indigo-500', chip: 'bg-indigo-100 text-indigo-700' }
  if (k.includes('CAPTCHA')) return { label: 'Captcha', bar: 'bg-teal-500', chip: 'bg-teal-100 text-teal-700' }
  if (k.includes('AUDIT') || k.includes('LOG')) return { label: 'Audit', bar: 'bg-sky-500', chip: 'bg-sky-100 text-sky-700' }
  return { label: 'System', bar: 'bg-violet-500', chip: 'bg-violet-100 text-violet-700' }
}

export function InfraSecretsSection() {
  const { data, error } = useQuery({
    queryKey: ['admin', 'secrets-status'],
    queryFn: () => apiFetch<{ secrets: { name: string; used_by: string; rotate: string; visible: boolean; source: string; length: number | null; fingerprint: string | null; weak: boolean }[]; note: string }>('/api/admin/secrets-status'),
  })
  const INFO = 'These passwords and keys are needed before the app can even reach its database, so they live on the host (docker/.env, handed to containers as Docker secrets) and are changed with the commands below. Values are never shown, only a fingerprint so you can check that everything holds the same one. Application-level keys (Redis URL, Kafka login, captcha, …) are edited in System Configuration above.'
  return (
    <Card noFold className="border-t-4 border-t-rose-400">
      <CardHeader className="flex flex-wrap items-center justify-between gap-2 border-none pb-0">
        <SectionPill icon={Settings2} color="pink" className="mb-0">
          Infrastructure secrets (status only)
        </SectionPill>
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
                    <td className="p-3"><div className="flex items-center gap-2.5"><span className={`h-7 w-1.5 shrink-0 rounded-full ${x.weak ? 'bg-rose-500' : x.visible ? 'bg-emerald-400' : 'bg-slate-300'}`} />
                      <code className="rounded-md bg-slate-100 px-2 py-1 font-mono text-[12.5px] font-semibold text-slate-800">{x.name}</code></div></td>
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

export function SystemConfigSection() {
  const queryClient = useQueryClient()
  const [editingRow, setEditingRow] = useState<SystemConfigRow | null>(null)
  const [editValue, setEditValue] = useState('')

  const { data, isLoading, error } = useQuery({
    queryKey: ['admin', 'system-config'],
    queryFn: () => apiFetch<SystemConfigListResponse>('/api/admin/config'),
  })
  const rows = data?.config ?? []

  const saveMutation = useMutation({
    mutationFn: ({ key, value }: { key: string; value: string }) =>
      apiFetch<{ note?: string }>('/api/admin/config', { method: 'PUT', body: { key, value } }),
    onSuccess: (r) => {
      queryClient.invalidateQueries({ queryKey: ['admin', 'system-config'] })
      toast.success('Configuration updated' + (r?.note ? ` — ${r.note}` : ''))
      setEditingRow(null)
      setTimeout(() => verifyAll(true), 2500)      // give the other backends their ~1 s, then check they all took it
    },
    onError: (err: Error) => toast.error(`Failed to update configuration: ${err.message}`),
  })

  const [verify, setVerify] = useState<{ all_ok?: boolean; backends?: { instance: string; ok: boolean; version: string; applied_at: number }[]; redis?: boolean } | null>(null)
  const verifyAll = async (quiet = false) => {
    try {
      const r = await apiFetch<NonNullable<typeof verify>>('/api/admin/config/verify')
      setVerify(r)
      if (!quiet) toast[r.all_ok ? 'success' : 'warning'](r.all_ok ? `All ${r.backends?.length} backend(s) use the current configuration` : 'Some backends have not applied the latest change yet — check again in a few seconds')
      else if (!r.all_ok) toast.warning('A backend has not applied the change yet — press “Verify on all backends”')
    } catch (e) { if (!quiet) toast.error((e as Error).message) }
  }

  const openEdit = (row: SystemConfigRow) => {
    setEditingRow(row)
    setEditValue(row.is_secret ? '' : row.value ?? '')
  }

  return (
    <Card className="border-t-4 border-t-amber-400">
      <CardHeader className="flex flex-wrap items-center justify-between gap-2 border-none pb-0">
        <SectionPill icon={Settings2} color="amber" className="mb-0">
          System Configuration
        </SectionPill>
        <div className="flex flex-wrap items-center gap-2 text-xs">
          {verify?.backends && (
            <span className={`rounded-full px-2 py-0.5 font-bold ${verify.all_ok ? 'bg-emerald-100 text-emerald-700' : 'bg-amber-100 text-amber-800'}`}
              title={verify.backends.map((b) => `${b.instance}: ${b.ok ? 'up to date' : 'NOT up to date'} (v${b.version})`).join('\n')}>
              {verify.all_ok ? '✓' : '⚠'} {verify.backends.filter((b) => b.ok).length}/{verify.backends.length} backends in sync
            </span>
          )}
          <Button size="sm" variant="outline" onClick={() => verifyAll(false)}>Verify on all backends</Button>
        </div>
      </CardHeader>
      <CardContent>
        {error && <p className="p-4 text-center text-danger">Failed to load system configuration: {(error as Error).message}</p>}
        {!error && isLoading && <p className="p-4 text-center text-gray-400">Loading system configuration…</p>}
        {!error && !isLoading && rows.length === 0 && (
          <p className="p-4 text-center text-gray-500">No configuration keys found.</p>
        )}
        {!error && rows.length > 0 && (
          <div className="overflow-x-auto">
            <div className="overflow-hidden rounded-2xl border border-violet-100 shadow-sm">
            <table className="w-full text-sm">
              <thead>
                <tr className="bg-fill-primary text-start text-xs uppercase tracking-wider text-white">
                  <th className="p-3.5 font-bold">Key</th>
                  <th className="p-3.5 font-bold">Current Value</th>
                  <th className="p-3.5 font-bold">Takes effect</th>
                  <th className="w-20 p-3.5 text-center font-bold">Edit</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((row, idx) => {
                  const tone = keyTone(row.key)
                  return (
                    <tr key={row.key} className={`group border-b border-slate-100 transition-colors last:border-0 hover:bg-violet-50/70 ${idx % 2 ? 'bg-slate-50/60' : 'bg-surface'}`}>
                      <td className="p-3">
                        <div className="flex items-center gap-2.5">
                          <span className={`h-8 w-1.5 shrink-0 rounded-full ${tone.bar}`} />
                          <span className={`rounded-md px-1.5 py-0.5 text-[10px] font-extrabold uppercase tracking-wide ${tone.chip}`}>{tone.label}</span>
                          <code title={row.description ?? ''} className="cursor-help rounded-md bg-slate-100 px-2 py-1 font-mono text-[12.5px] font-semibold text-slate-800">
                            {row.key}
                          </code>
                        </div>
                      </td>
                      <td className="p-3">
                        {row.is_secret ? (
                          <span className="inline-flex items-center gap-1.5 rounded-full bg-amber-100 px-2.5 py-1 text-xs font-bold text-amber-800">
                            🔒 hidden ({row.value ? 'set' : 'not set'})
                          </span>
                        ) : row.value ? (
                          <span className="inline-block max-w-[420px] truncate rounded-lg bg-emerald-50 px-2.5 py-1 font-mono text-[12.5px] font-semibold text-emerald-800 ring-1 ring-emerald-200">
                            {row.value}
                          </span>
                        ) : (
                          <span className="rounded-lg bg-slate-100 px-2.5 py-1 text-xs italic text-slate-400">(empty)</span>
                        )}
                      </td>
                      <td className="p-3 text-xs text-slate-600">{row.applies ?? 'at once'}</td>
                      <td className="p-3 text-center">
                        <Button variant="ghost" size="icon" title="Edit" className="text-violet-600 hover:bg-violet-100" onClick={() => openEdit(row)}>
                          <Pencil className="h-3.5 w-3.5" />
                        </Button>
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
            </div>
          </div>
        )}
      </CardContent>

      <Dialog open={Boolean(editingRow)} onOpenChange={(o) => !o && setEditingRow(null)}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Edit {editingRow?.key}</DialogTitle>
          </DialogHeader>
          <div className="space-y-1.5">
            <Label>{editingRow?.is_secret ? 'New Value (write-only — current value cannot be shown)' : 'Value'}</Label>
            {editingRow?.is_secret ? (
              <PasswordInput value={editValue} onChange={(e) => setEditValue(e.target.value)} placeholder="New value" />
            ) : (
              <Input value={editValue} onChange={(e) => setEditValue(e.target.value)} placeholder="New value" />
            )}
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setEditingRow(null)}>
              Cancel
            </Button>
            <Button
              onClick={() => editingRow && saveMutation.mutate({ key: editingRow.key, value: editValue })}
              disabled={saveMutation.isPending}
            >
              Save
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </Card>
  )
}

// ============================================================
// Shared: export item-selection dialog (used by both Hub and DB
// Configuration's Export button)
// ============================================================

