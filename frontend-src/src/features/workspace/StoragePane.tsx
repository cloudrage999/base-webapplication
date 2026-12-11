import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import { HardDrive } from 'lucide-react'
import { Card, CardContent, SectionPill } from '@/components/ui/card'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { fmtBytes } from '@/lib/teamShare'
import { cn } from '@/lib/utils'
import { get, send, type Status } from './api'
import { Hint } from '@/components/ui/hint'

interface Mine { quota_bytes: number; custom: boolean; default_bytes: number; used_bytes: number; free_bytes: number; percent: number; by_group: { group_id: number; name: string; bytes: number; items: number }[] }
interface Row { user_id: number; username: string; used_bytes: number; items: number; quota_bytes: number; custom: boolean; percent: number }

export function UsageBar({ percent, className }: { percent: number; className?: string }) {
  const tone = percent >= 100 ? 'bg-danger' : percent >= 85 ? 'bg-amber-500' : 'bg-gradient-primary'
  return <div className={cn('h-2.5 w-full overflow-hidden rounded-full bg-muted', className)} role="progressbar" aria-valuenow={Math.round(percent)} aria-valuemin={0} aria-valuemax={100}><div className={cn('h-full rounded-full transition-all', tone)} style={{ width: `${Math.min(100, percent)}%` }} /></div>
}

/** Compact "x GB of y GB used" meter for the Library header. */
export function StorageMeter() {
  const q = useQuery({ queryKey: ['ws', 'storage'], queryFn: () => get<Mine>('/storage'), staleTime: 15_000 })
  if (!q.data) return null
  const m = q.data
  return (
    <div className="min-w-[180px] text-xs text-gray-600" title={m.percent >= 100 ? 'Storage full - delete files to share more' : 'What you have shared counts against your storage'}>
      <div className="mb-1 flex items-center gap-1 font-semibold"><HardDrive className="h-3.5 w-3.5" aria-hidden />{fmtBytes(m.used_bytes)} of {fmtBytes(m.quota_bytes)}{m.percent >= 100 && <span className="ms-1 rounded bg-danger px-1 text-[10px] text-white">FULL</span>}</div>
      <UsageBar percent={m.percent} />
    </div>
  )
}

function AdminTable() {
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['ws', 'storage-users'], queryFn: () => get<{ default_bytes: number; items: Row[] }>('/storage/users') })
  const [edit, setEdit] = useState<Record<number, string>>({})
  const save = useMutation({
    mutationFn: ({ uid, mb }: { uid: number; mb: number | null }) => send('PUT', `/storage/users/${uid}`, { quota_mb: mb }),
    onSuccess: (_r, v) => { toast.success(v.mb === null ? 'Back to the default limit' : 'Limit saved'); setEdit((e) => { const n = { ...e }; delete n[v.uid]; return n }); void qc.invalidateQueries({ queryKey: ['ws', 'storage-users'] }) },
    onError: (e: Error) => toast.error(e.message),
  })
  if (!q.data) return <p className="text-xs text-gray-500">{q.isError ? (q.error as Error).message : 'Loading…'}</p>
  return (
    <div className="overflow-x-auto">
      <Hint className="mb-2" label={`Default limit ${fmtBytes(q.data.default_bytes)} per user`}>Default limit: {fmtBytes(q.data.default_bytes)} per user (System Configuration → WS_USER_QUOTA_MB). Set a different limit for a user below; leave the box empty and press Default to go back.</Hint>
      <table className="w-full text-xs">
        <thead><tr className="text-start text-gray-500"><th className="py-1">User</th><th>Used</th><th className="w-40">Usage</th><th>Items</th><th>Limit (MB)</th><th /></tr></thead>
        <tbody>{q.data.items.map((r) => (
          <tr key={r.user_id} className="border-t border-border">
            <td className="py-1.5 font-semibold">{r.username}</td>
            <td className="num">{fmtBytes(r.used_bytes)}</td>
            <td><UsageBar percent={r.percent} /></td>
            <td className="num">{r.items}</td>
            <td><Input className="h-8 w-28" inputMode="numeric" placeholder={String(Math.round(r.quota_bytes / 1048576))} value={edit[r.user_id] ?? ''} onChange={(e) => setEdit({ ...edit, [r.user_id]: e.target.value.replace(/\D/g, '') })} aria-label={`Limit for ${r.username} in MB`} />{r.custom && <span className="ms-1 text-[10px] text-primary">custom</span>}</td>
            <td className="whitespace-nowrap">
              <Button size="sm" variant="outline" disabled={!edit[r.user_id]} onClick={() => save.mutate({ uid: r.user_id, mb: Number(edit[r.user_id]) })}>Set</Button>{' '}
              <Button size="sm" variant="ghost" disabled={!r.custom} onClick={() => save.mutate({ uid: r.user_id, mb: null })}>Default</Button>
            </td>
          </tr>))}</tbody>
      </table>
    </div>
  )
}

export function StoragePane({ status }: { status?: Status }) {
  const q = useQuery({ queryKey: ['ws', 'storage'], queryFn: () => get<Mine>('/storage') })
  const m = q.data
  return (
    <div className="space-y-4">
      <Card><CardContent className="space-y-3">
        <SectionPill color="teal">My storage</SectionPill>
        {!m ? <p className="text-sm text-gray-500">{q.isError ? (q.error as Error).message : 'Loading…'}</p> : (
          <>
            <div className="flex items-end justify-between gap-3">
              <div><div className="num text-3xl font-extrabold">{fmtBytes(m.used_bytes)}</div><div className="text-sm text-gray-600">of {fmtBytes(m.quota_bytes)} used{m.custom ? ' (custom limit)' : ''} · {fmtBytes(m.free_bytes)} free</div></div>
              <div className="num text-xl font-bold text-gray-500">{m.percent}%</div>
            </div>
            <UsageBar percent={m.percent} className="h-3.5" />
            {m.percent >= 100 && <p className="rounded-lg bg-danger-light px-3 py-2 text-sm font-semibold text-danger">Storage full. Delete files in Library to share more.</p>}
            {m.percent >= 85 && m.percent < 100 && <p className="rounded-lg bg-warning-light px-3 py-2 text-sm text-gray-800">Your storage is almost full.</p>}
            <div>
              <div className="mb-1 text-xs font-bold uppercase text-gray-500">Where it is used</div>
              {(m.by_group ?? []).length === 0 ? <p className="text-xs text-gray-500">You have not shared anything yet.</p> : (
                <ul className="space-y-1.5 text-sm">{(m.by_group ?? []).map((g) => (
                  <li key={g.group_id} className="flex items-center gap-3"><span className="min-w-0 flex-1 truncate">{g.name}</span><span className="num text-xs text-gray-500">{g.items} item{g.items === 1 ? '' : 's'}</span><span className="num w-24 text-end text-xs font-semibold">{fmtBytes(g.bytes)}</span></li>))}</ul>
              )}
            </div>
          </>
        )}
      </CardContent></Card>
      {status?.platform_admin && <Card><CardContent><SectionPill color="indigo">Storage limits (administrators)</SectionPill><AdminTable /></CardContent></Card>}
    </div>
  )
}
