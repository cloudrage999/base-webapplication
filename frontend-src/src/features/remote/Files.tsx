// Files on a server (SFTP): browse, drag & drop to upload (with progress), download, new folder, rename, delete.
// Drag and drop between servers: drag a file onto another server's Files to copy it there (streamed server to server through
// the gateway), or onto a folder of the same server to move it. Drag a file out of the browser onto the desktop to download it
// (Chrome / Edge: a one-time link is fetched while the pointer is over the file).
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { toast } from 'sonner'
import { ArrowUp, Download, File as FileIcon, Folder, FolderPlus, Home, Link2, Loader2, Pencil, RefreshCw, Search, Trash2, Upload } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { apiDownload, apiFetch } from '@/lib/api'
import { BASE_URL } from '@/lib/config'
import { useAuthStore } from '@/store/auth'
import { confirmDialog, promptDialog } from '@/store/confirm'
import { cn } from '@/lib/utils'

interface Entry { name: string; dir: boolean; link: boolean; size: number | null; mtime: number | null; mode: string }
const DND = 'application/x-appbase-file'
interface Dragged { sid: number; server: string; path: string; name: string; size: number | null }
const changed = (sid: number) => window.dispatchEvent(new CustomEvent('remote-files-changed', { detail: sid }))
const fmt = (n: number | null) => { if (n == null) return ''; const u = ['B', 'KB', 'MB', 'GB', 'TB']; let i = 0, v = n; while (v >= 1024 && i < 4) { v /= 1024; i++ } return `${v.toFixed(i ? 1 : 0)} ${u[i]}` }
const join = (a: string, b: string) => (a.endsWith('/') ? a + b : `${a}/${b}`)
const parent = (p: string) => (p === '/' ? '/' : p.replace(/\/[^/]+\/?$/, '') || '/')

/** `incoming`: files dropped somewhere else (e.g. on a terminal) to upload into the folder shown here, once it is loaded.
 *  `compact`: narrow side panel (hides the Modified / Mode columns). */
export function Files({ serverId, serverName = '', maxMb, incoming, compact }: { serverId: number; serverName?: string; maxMb: number; incoming?: { id: number; files: File[] } | null; compact?: boolean }) {
  const [path, setPath] = useState('~')
  const [home, setHome] = useState('')
  const [entries, setEntries] = useState<Entry[] | null>(null)
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)
  const [find, setFind] = useState('')
  const [drag, setDrag] = useState(false)
  const [ups, setUps] = useState<{ id: number; name: string; size: number; sent: number; error?: string }[]>([])

  const load = useCallback(async (p: string) => {
    setLoading(true); setError('')
    try {
      const r = await apiFetch<{ path: string; entries: Entry[] }>(`/api/remote/servers/${serverId}/files?path=${encodeURIComponent(p)}`)
      setPath(r.path); setEntries(r.entries); if (p === '~') setHome(r.path); setFind('')
    } catch (e) { setError((e as Error).message) } finally { setLoading(false) }
  }, [serverId])
  useEffect(() => { void load('~') }, [load])
  const pathRef = useRef(path); pathRef.current = path
  useEffect(() => {                                            // another pane copied or moved something on this server: refresh
    const on = (e: Event) => { if ((e as CustomEvent<number>).detail === serverId) void load(pathRef.current) }
    window.addEventListener('remote-files-changed', on); return () => window.removeEventListener('remote-files-changed', on)
  }, [serverId, load])
  const links = useRef(new Map<string, { url: string; at: number }>())
  const prefetch = (e: Entry) => {                              // a one-time link, so a drag to the desktop can download the file
    if (e.dir) return
    const key = join(path, e.name); const c = links.current.get(key)
    if (c && Date.now() - c.at < 45000) return
    links.current.set(key, { url: '', at: Date.now() })
    apiFetch<{ url: string }>(`/api/remote/servers/${serverId}/files/link?path=${encodeURIComponent(key)}`, { method: 'POST' })
      .then((r) => links.current.set(key, { url: r.url, at: Date.now() })).catch(() => links.current.delete(key))
  }
  const dragStart = (ev: React.DragEvent, e: Entry) => {
    const key = join(path, e.name)
    ev.dataTransfer.setData(DND, JSON.stringify({ sid: serverId, server: serverName, path: key, name: e.name, size: e.size } satisfies Dragged))
    ev.dataTransfer.setData('text/plain', e.name)
    ev.dataTransfer.effectAllowed = 'copyMove'
    const l = links.current.get(key)
    if (l?.url) { ev.dataTransfer.setData('DownloadURL', `application/octet-stream:${e.name}:${new URL(l.url, BASE_URL).href}`); links.current.delete(key) }
  }
  const [over, setOver] = useState<string | null>(null)         // folder row under a dragged file
  const [sel, setSel] = useState<string | null>(null)           // the selected row (a click selects; only the Download button downloads)
  const transfer = async (d: Dragged, dir: string, overwrite = false): Promise<void> => {
    const move = d.sid === serverId
    if (move && parent(d.path) === dir) return
    const t = toast.loading(`${move ? 'Moving' : 'Copying'} ${d.name}${d.size ? ` (${fmt(d.size)})` : ''}${move ? '' : ` from ${d.server || 'the other server'}`}…`)
    try {
      const r = await apiFetch<{ size: number; seconds: number }>('/api/remote/transfer', { method: 'POST', body: { src: d.sid, path: d.path, dst: serverId, dir, overwrite, move } })
      toast.success(`${d.name} ${move ? 'moved' : 'copied'}${move ? '' : ` · ${fmt(r.size)} in ${r.seconds < 1 ? `${Math.round(r.seconds * 1000)} ms` : `${r.seconds.toFixed(1)} s`}`}`, { id: t })
      void load(path); if (move || d.sid !== serverId) changed(d.sid)
    } catch (err) {
      const m = (err as Error).message
      toast.dismiss(t)
      if (/already exists/.test(m) && !overwrite && (await confirmDialog({ title: `Replace ${d.name}?`, message: `A file with this name is already in ${dir}.`, confirmLabel: 'Replace', destructive: true }))) return transfer(d, dir, true)
      if (!/already exists/.test(m)) toast.error(m)
    }
  }
  const dropOn = (ev: React.DragEvent, dir: string) => {
    const raw = ev.dataTransfer.getData(DND)
    if (!raw) return false
    ev.preventDefault(); ev.stopPropagation(); setDrag(false); setOver(null)
    try { void transfer(JSON.parse(raw) as Dragged, dir) } catch { /* not ours */ }
    return true
  }

  const upload = (files: FileList | File[]) => {
    for (const f of Array.from(files)) {
      if (f.size > maxMb * 1024 * 1024) { toast.error(`${f.name}: larger than ${maxMb} MB`); continue }
      const id = Date.now() + Math.random()
      setUps((u) => [...u, { id, name: f.name, size: f.size, sent: 0 }])
      const send = (overwrite: boolean) => {
        const fd = new FormData(); fd.append('path', path); fd.append('overwrite', String(overwrite)); fd.append('file', f, f.name)
        const x = new XMLHttpRequest()
        x.open('POST', `${BASE_URL}/api/remote/servers/${serverId}/files/upload`)
        x.setRequestHeader('Authorization', `Bearer ${useAuthStore.getState().authToken}`)
        x.upload.onprogress = (e) => setUps((u) => u.map((y) => (y.id === id ? { ...y, sent: e.loaded } : y)))
        x.onload = async () => {
          if (x.status === 409 && !overwrite && (await confirmDialog({ title: `Replace ${f.name}?`, message: 'A file with this name is already in this folder.', confirmLabel: 'Replace', destructive: true }))) { send(true); return }
          if (x.status >= 200 && x.status < 300) { setUps((u) => u.filter((y) => y.id !== id)); toast.success(`${f.name} uploaded`); void load(path) }
          else { let d = `HTTP ${x.status}`; try { d = JSON.parse(x.responseText).detail ?? d } catch { /* not JSON */ } setUps((u) => u.map((y) => (y.id === id ? { ...y, error: x.status === 409 ? 'kept the existing file' : d } : y))) }
        }
        x.onerror = () => setUps((u) => u.map((y) => (y.id === id ? { ...y, error: 'network error' } : y)))
        x.send(fd)
      }
      send(false)
    }
  }
  const done = useRef(0)
  useEffect(() => {
    if (!incoming || done.current === incoming.id) return
    if (error && !loading) { done.current = incoming.id; toast.error(`Not uploaded (${incoming.files.length} file${incoming.files.length > 1 ? 's' : ''}): ${error}`); return }
    if (!entries) return
    done.current = incoming.id; upload(incoming.files)
  }, [incoming, entries, error, loading]) // eslint-disable-line react-hooks/exhaustive-deps -- upload uses the current path on purpose
  const op = async (body: Record<string, string>) => {
    try { await apiFetch(`/api/remote/servers/${serverId}/files/op`, { method: 'POST', body }); void load(path) } catch (e) { toast.error((e as Error).message) }
  }
  const mkdir = async () => { const n = await promptDialog({ title: 'New folder', message: `In ${path}` }); if (n?.trim()) void op({ op: 'mkdir', path: join(path, n.trim()) }) }
  const rename = async (e: Entry) => { const n = await promptDialog({ title: `Rename ${e.name}`, message: 'New name', defaultValue: e.name }); if (n?.trim() && n.trim() !== e.name) void op({ op: 'rename', path: join(path, e.name), to: join(path, n.trim()) }) }
  const del = async (e: Entry) => {
    if (await confirmDialog({ title: `Delete ${e.name}?`, message: e.dir ? 'Only an empty folder can be deleted here.' : 'The file is deleted on the server; it cannot be undone.', confirmLabel: 'Delete', destructive: true })) void op({ op: 'delete', path: join(path, e.name) })
  }
  const download = async (e: Entry) => {
    const t = toast.loading(`Downloading ${e.name}…`)
    try { await apiDownload(`/api/remote/servers/${serverId}/files/download?path=${encodeURIComponent(join(path, e.name))}`, e.name); toast.success(`${e.name} downloaded`, { id: t }) } catch (err) { toast.error((err as Error).message, { id: t }) }
  }
  const crumbs = useMemo(() => { const parts = path.split('/').filter(Boolean); return [{ label: '/', p: '/' }, ...parts.map((x, i) => ({ label: x, p: '/' + parts.slice(0, i + 1).join('/') }))] }, [path])
  const shown = (entries ?? []).filter((e) => !find || e.name.toLowerCase().includes(find.toLowerCase()))

  return (
    <div className="flex h-full min-h-0 flex-col gap-2"
      onDragOver={(e) => { if (e.dataTransfer.types.includes('Files') || e.dataTransfer.types.includes(DND)) { e.preventDefault(); e.dataTransfer.dropEffect = 'copy'; setDrag(true) } }}
      onDragLeave={(e) => { if (!e.currentTarget.contains(e.relatedTarget as Node | null)) { setDrag(false); setOver(null) } }}
      onDrop={(e) => { if (dropOn(e, path)) return; e.preventDefault(); setDrag(false); if (e.dataTransfer.files.length) upload(e.dataTransfer.files) }}>
      <div className="flex flex-wrap items-center gap-1.5">
        <Button size="sm" variant="outline" onClick={() => void load(parent(path))} disabled={path === '/'} title="Up one folder"><ArrowUp className="h-3.5 w-3.5" /></Button>
        <Button size="sm" variant="outline" onClick={() => void load('~')} title="Home folder"><Home className="h-3.5 w-3.5" /></Button>
        <nav aria-label="Folder" className="flex min-w-0 flex-1 flex-wrap items-center gap-0.5 rounded-xl border border-border bg-muted/40 px-2 py-1 font-mono text-xs">
          {crumbs.map((c, i) => (
            <span key={c.p} className="inline-flex items-center">
              {i > 1 && <span className="px-0.5 text-gray-400">/</span>}
              <button type="button" onClick={() => void load(c.p)} className={cn('rounded px-1 hover:bg-primary/10 hover:text-primary', i === crumbs.length - 1 && 'font-bold text-gray-900')}>{c.label}</button>
            </span>
          ))}
        </nav>
        {!compact && <div className="relative"><Search className="pointer-events-none absolute start-2 top-2.5 h-3.5 w-3.5 text-gray-400" /><Input value={find} onChange={(e) => setFind(e.target.value)} placeholder="Filter" className="h-9 w-36 ps-7 text-xs" aria-label="Filter files" /></div>}
        <Button size="sm" variant="outline" onClick={() => void mkdir()}><FolderPlus className="h-3.5 w-3.5" />Folder</Button>
        <label className="inline-flex h-8 cursor-pointer items-center gap-1.5 rounded-xl bg-fill-primary px-3 text-xs font-bold text-white shadow-glow"><Upload className="h-3.5 w-3.5" />Upload<input type="file" multiple hidden onChange={(e) => { if (e.target.files) upload(e.target.files); e.target.value = '' }} /></label>
        <Button size="sm" variant="ghost" onClick={() => void load(path)} aria-label="Refresh"><RefreshCw className={cn('h-3.5 w-3.5', loading && 'animate-spin')} /></Button>
      </div>
      {error && <div role="alert" className="rounded-xl border border-red-300 bg-red-50 px-3 py-2 text-xs text-red-900">{error}</div>}
      <div className={cn('relative min-h-[300px] flex-1 overflow-auto rounded-xl border border-border bg-surface', drag && 'ring-4 ring-sky-400')}>
        {!entries ? <div className="grid h-40 place-items-center text-sm text-gray-400">{loading ? <Loader2 className="h-5 w-5 animate-spin" /> : 'Nothing to show'}</div> : (
          <table className="w-full text-sm">
            <thead className="sticky top-0 z-10 bg-muted text-xs text-gray-500"><tr><th className="px-3 py-2 text-start font-semibold">Name</th><th className="px-3 py-2 font-semibold">Size</th>{!compact && <><th className="px-3 py-2 font-semibold">Modified</th><th className="px-3 py-2 font-semibold">Mode</th></>}<th className="w-28" /></tr></thead>
            <tbody>
              {shown.map((e) => (
                <tr key={e.name} aria-selected={sel === e.name} className={cn('group cursor-default select-none border-t border-border hover:bg-primary/5', sel === e.name && 'bg-primary/10', over === e.name && 'bg-sky-100 ring-2 ring-inset ring-sky-400')}
                  onClick={() => setSel(e.name)}
                  draggable={!e.dir} onDragStart={(ev) => dragStart(ev, e)} onPointerEnter={() => prefetch(e)}
                  onDragOver={e.dir ? (ev) => { if (ev.dataTransfer.types.includes(DND)) { ev.preventDefault(); ev.stopPropagation(); ev.dataTransfer.dropEffect = 'move'; setOver(e.name); setDrag(true) } } : undefined}
                  onDragLeave={e.dir ? () => setOver((o) => (o === e.name ? null : o)) : undefined}
                  onDrop={e.dir ? (ev) => { dropOn(ev, join(path, e.name)) } : undefined}
                  onDoubleClick={e.dir ? () => void load(join(path, e.name)) : undefined}>
                  <td className="px-3 py-1.5"><div className="flex items-center gap-2 text-start">
                    {e.dir ? <Folder className="h-4 w-4 shrink-0 text-amber-500" /> : e.link ? <Link2 className="h-4 w-4 shrink-0 text-sky-500" /> : <FileIcon className="h-4 w-4 shrink-0 text-gray-400" />}
                    {e.dir ? <button type="button" className="truncate font-semibold text-gray-900 hover:underline" onClick={() => void load(join(path, e.name))}>{e.name}</button> : <span className="truncate text-gray-800">{e.name}</span>}
                  </div></td>
                  <td className="px-3 py-1.5 text-xs tabular-nums text-gray-500">{e.dir ? '' : fmt(e.size)}</td>
                  {!compact && <><td className="px-3 py-1.5 text-xs text-gray-500">{e.mtime ? new Date(e.mtime * 1000).toLocaleString() : ''}</td>
                  <td className="px-3 py-1.5 font-mono text-[11px] text-gray-500">{e.mode}</td></>}
                  <td className="px-2 py-1"><div className="flex justify-end gap-0.5 opacity-60 group-hover:opacity-100">
                    {!e.dir && <button type="button" className="rounded p-1.5 hover:bg-muted" title={`Download ${e.name}`} aria-label={`Download ${e.name}`} onClick={(ev) => { ev.stopPropagation(); void download(e) }}><Download className="h-3.5 w-3.5" /></button>}
                    <button type="button" className="rounded p-1.5 hover:bg-muted" title="Rename" onClick={() => void rename(e)}><Pencil className="h-3.5 w-3.5" /></button>
                    <button type="button" className="rounded p-1.5 hover:bg-danger-light hover:text-danger" title="Delete" onClick={() => void del(e)}><Trash2 className="h-3.5 w-3.5" /></button>
                  </div></td>
                </tr>
              ))}
              {shown.length === 0 && <tr><td colSpan={compact ? 3 : 5} className="py-8 text-center text-sm text-gray-400">{find ? 'No file matches.' : 'Empty folder. Drop files here to upload them.'}</td></tr>}
            </tbody>
          </table>
        )}
        {drag && !over && <div className="pointer-events-none absolute inset-0 grid place-items-center bg-sky-500/15 text-base font-extrabold text-sky-800"><span className="inline-flex items-center gap-2 rounded-xl bg-white/85 px-4 py-2 shadow"><Upload className="h-5 w-5" />Drop to put it in {path}</span></div>}
      </div>
      {ups.length > 0 && (
        <div className="space-y-1 rounded-xl border border-border bg-muted/40 p-2 text-xs">
          {ups.map((u) => (
            <div key={u.id} className="flex items-center gap-2">
              <span className="w-48 truncate">{u.name}</span>
              <div className="h-1.5 flex-1 overflow-hidden rounded-full bg-muted"><div className={cn('h-full', u.error ? 'bg-red-400' : 'bg-sky-500')} style={{ width: `${(100 * u.sent) / Math.max(1, u.size)}%` }} /></div>
              <span className={cn('w-28 text-end', u.error && 'text-red-600')}>{u.error ?? `${fmt(u.sent)} / ${fmt(u.size)}`}</span>
              {u.error && <button type="button" className="text-gray-400 hover:text-gray-700" onClick={() => setUps((x) => x.filter((y) => y.id !== u.id))}>×</button>}
            </div>
          ))}
        </div>
      )}
      <p className={cn('text-[11px] text-gray-400', compact && 'hidden')}>Home: <span className="font-mono">{home}</span> · select a file and press <Download className="inline h-3 w-3 align-[-2px]" aria-label="Download" /> to download it · drop files here to upload (up to {maxMb} MB each) · drag a file to another server's files to copy it, onto a folder to move it, or out to your desktop</p>
    </div>
  )
}
