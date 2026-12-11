import { useState } from 'react'
import { useMutation, useQuery } from '@tanstack/react-query'
import { toast } from 'sonner'
import { Download, FileText, Trash2, Upload, MessageSquare, FolderInput } from 'lucide-react'
import { Card, CardContent } from '@/components/ui/card'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { queryClient } from '@/lib/queryClient'
import { StorageMeter } from './StoragePane'
import { fmtBytes, lastLibraryGroup, rememberLibraryGroup, shareToTeam, useTeamUi, type LibItem, type ShareKind } from '@/lib/teamShare'
import { SELECT, can, get, send, qs, type Group, type Status } from './api'
import { useReportViewer } from '@/components/team/ReportViewer'
import { importItem, downloadItemBlob, saveBlob, itemFileName } from './importItem'
import { Hint } from '@/components/ui/hint'
import { ctxMenu } from '@/components/ui/context-menu'
import { confirmDialog } from '@/store/confirm'

export const KIND_ICON: Record<string, string> = { orders_file: '📄', file: '📎', scenario: '🧪', hub_config: '🛰️', db_config: '🗄️', note: '📝', db_diff_report: '⚖️' }
export const KIND_NAME: Record<string, string> = { orders_file: 'Orders file', file: 'File', scenario: 'Scenario', hub_config: 'Hub config', db_config: 'DB config', note: 'Note', db_diff_report: 'DB comparison report' }
interface ListRes { items: LibItem[]; total: number; used_bytes: number; quota_bytes: number; max_item_bytes: number }

export function LibraryPane({ groups, gid, status }: { groups: Group[]; gid: number | null; status?: Status }) {
  const [g, setG] = useState<number | null>(gid)
  const remembered = lastLibraryGroup()
  const sel = g ?? gid ?? (groups.some((x) => x.id === remembered) ? remembered : null) ?? groups[0]?.id ?? null
  const [kind, setKind] = useState<ShareKind | ''>('')
  const [q, setQ] = useState('')
  const [note, setNote] = useState('')
  const group = groups.find((x) => x.id === sel)
  const list = useQuery({ queryKey: ['ws', 'library', sel, kind, q], enabled: sel != null, queryFn: () => get<ListRes>(`/groups/${sel}/items${qs({ kind, q, limit: 100 })}`), placeholderData: (p) => p })
  const del = useMutation({
    mutationFn: (id: number) => send('DELETE', `/items/${id}`),
    onSuccess: () => { void queryClient.invalidateQueries({ queryKey: ['ws', 'library'] }); void queryClient.invalidateQueries({ queryKey: ['ws', 'storage'] }); toast.success('Removed from the library') },
    onError: (e: Error) => toast.error(e.message),
  })
  const removeItem = async (id: number, title: string) => { if (await confirmDialog({ title: 'Remove item', message: `Remove "${title}" for everyone in the group?`, destructive: true, confirmLabel: 'Remove' })) del.mutate(id) }
  const canShare = can(group?.my_role, 'share')
  const run = (p: Promise<unknown>) => void p.catch((e: Error) => toast.error(e.message))
  const used = list.data?.used_bytes ?? 0, quota = list.data?.quota_bytes ?? 1

  return (
    <Card><CardContent className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <FolderInput className="h-5 w-5 text-primary" aria-hidden />
        <h3 className="font-extrabold">Team library</h3>
        <select className={SELECT} aria-label="Group" value={sel ?? ''} onChange={(e) => { setG(Number(e.target.value)); rememberLibraryGroup(Number(e.target.value)) }}>
          {groups.map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}
        </select>
        <select className={SELECT} aria-label="Kind" value={kind} onChange={(e) => setKind(e.target.value as ShareKind | '')}>
          <option value="">All kinds</option>
          {Object.entries(KIND_NAME).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
        </select>
        <Input className="h-9 w-44" placeholder="Search title…" value={q} maxLength={60} onChange={(e) => setQ(e.target.value)} />
        <div className="ms-auto flex items-center gap-3">
          <StorageMeter />
          <label className={`inline-flex h-9 cursor-pointer items-center gap-1.5 rounded-md bg-gradient-primary px-3 text-sm font-semibold text-white ${canShare ? '' : 'pointer-events-none opacity-50'}`}>
            <Upload className="h-4 w-4" aria-hidden />Upload file
            <input type="file" hidden onChange={(e) => {
              const f = e.target.files?.[0]; e.target.value = ''
              if (f) shareToTeam({ kind: /\.(txt|csv|tsv|orders)$/i.test(f.name) ? 'orders_file' : 'file', title: f.name, filename: f.name, getBlob: async () => f })
            }} />
          </label>
          <Button variant="outline" disabled={!canShare} onClick={() => { if (note.trim()) { shareToTeam({ kind: 'note', title: note.trim().slice(0, 60), payload: { text: note.trim() } }); setNote('') } else toast.info('Type a note in the box below first') }}>Share note</Button>
        </div>
      </div>
      <Input placeholder="Quick note to pin in the library (then press “Share note”)" maxLength={2000} value={note} onChange={(e) => setNote(e.target.value)} />
      {!canShare && group && <Hint>Your role in this group ({group.my_role}) can read and download; Tester or higher can share.</Hint>}
      <div className="h-1.5 overflow-hidden rounded-full bg-muted" title={`${fmtBytes(used)} of ${fmtBytes(quota)} used`}><div className="h-full bg-gradient-primary" style={{ width: `${Math.min(100, (used / quota) * 100)}%` }} /></div>
      {list.isLoading ? <p className="text-sm text-gray-500">Loading…</p> : (list.data?.items.length ?? 0) === 0 ? (
        <p className="rounded-lg bg-muted p-4 text-center text-sm text-gray-600">Nothing here yet. Use the <b>Share</b> buttons in Generate Orders, Orders, Scenarios and Configuration, or upload a file.</p>
      ) : (
        <ul className="divide-y divide-border">
          {list.data!.items.map((it) => (
            <li key={it.id} className="flex flex-wrap items-center gap-2 py-2" {...ctxMenu(() => [
              it.kind !== 'note' && it.kind !== 'db_diff_report' && { label: it.kind === 'orders_file' ? 'Open in Orders' : it.kind === 'file' ? 'Download' : 'Import', icon: FolderInput, onSelect: () => run(importItem(it)) },
              it.kind !== 'note' && { label: 'Save a copy…', icon: Download, onSelect: () => run(downloadItemBlob(it.id).then((b) => saveBlob(b, itemFileName(it)))) },
              { label: 'Discuss in chat', icon: MessageSquare, onSelect: () => useTeamUi.getState().openChat(`g:${it.group_id}`) },
              (it.created_by === status?.user_id || can(group?.my_role, 'manage')) && { label: 'Remove from library', icon: Trash2, danger: true, separatorBefore: true, onSelect: () => void removeItem(it.id, it.title) },
            ])}>
              <span className="text-xl" aria-hidden>{KIND_ICON[it.kind] ?? '📦'}</span>
              <div className="min-w-0 flex-1">
                <div className="truncate font-semibold">{it.title}</div>
                <div className="truncate text-xs text-gray-500">{KIND_NAME[it.kind]} · {fmtBytes(it.size_bytes)}{it.line_count ? ` · ${it.line_count.toLocaleString()} lines` : ''} · {it.created_by_name} · {new Date(it.created_at).toLocaleString()}{it.imports ? ` · used ${it.imports}×` : ''}</div>
                {it.description && <div className="truncate text-xs text-gray-600">{it.description}</div>}
              </div>
              {it.kind === 'db_diff_report' && <Button size="sm" onClick={() => run(get<LibItem>(`/items/${it.id}`).then(async (r) => { const m = await import('@/features/dbcompare/sharedReport'); void useReportViewer.getState().show(it.title, new Blob([m.sharedReportHtml(r.payload, it.title)])) }))}>View report</Button>}
              {it.kind === 'db_diff_report' && <Button size="sm" variant="outline" onClick={() => run(get<LibItem>(`/items/${it.id}`).then(async (r) => { const m = await import('@/features/dbcompare/sharedReport'); m.openSharedRun(r.payload) }))}>Open run</Button>}
              {it.kind === 'file' && /\.html?$/i.test(it.filename ?? '') && <Button size="sm" onClick={() => run(downloadItemBlob(it.id).then((b) => { void useReportViewer.getState().show(it.title, b) }))}>View report</Button>}
              {it.kind !== 'note' && it.kind !== 'db_diff_report' && <Button size="sm" variant={it.kind === 'file' && /\.html?$/i.test(it.filename ?? '') ? 'outline' : 'default'} onClick={() => run(importItem(it))}>{it.kind === 'orders_file' ? 'Open in Orders' : it.kind === 'file' ? 'Download' : 'Import'}</Button>}
              {it.kind === 'note' && <Button size="sm" variant="outline" onClick={() => run(get<LibItem>(`/items/${it.id}`).then((r) => toast((r.payload as { text?: string })?.text ?? '', { duration: 15000 })))}><FileText className="h-4 w-4" aria-hidden />Read</Button>}
              {it.kind !== 'note' && <Button size="sm" variant="outline" aria-label="Download" onClick={() => run(downloadItemBlob(it.id).then((b) => saveBlob(b, itemFileName(it))))}><Download className="h-4 w-4" aria-hidden /></Button>}
              <Button size="sm" variant="outline" aria-label="Discuss in chat" onClick={() => useTeamUi.getState().openChat(`g:${it.group_id}`)}><MessageSquare className="h-4 w-4" aria-hidden /></Button>
              {(it.created_by === status?.user_id || can(group?.my_role, 'manage')) && <Button size="sm" variant="outline" aria-label="Delete" disabled={del.isPending} onClick={() => void removeItem(it.id, it.title)}><Trash2 className="h-4 w-4" aria-hidden /></Button>}
            </li>
          ))}
        </ul>
      )}
    </CardContent></Card>
  )
}
