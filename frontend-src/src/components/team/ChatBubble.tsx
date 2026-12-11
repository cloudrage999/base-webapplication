import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { toast } from 'sonner'
import { MessageCircle, X, Send, Paperclip, ListTodo, CheckCircle2, ArrowLeft, Users, User, SmilePlus, Reply, Pencil, Trash2, Pin, PinOff, Search, Upload, Download, Ban, Forward, LogOut, CheckCheck, MessageSquarePlus, UsersRound, Copy, FileText, FileArchive, FileSpreadsheet, Image as ImageIcon } from 'lucide-react'
import { apiFetch } from '@/lib/api'
import { wsManager } from '@/lib/websocket'
import { queryClient } from '@/lib/queryClient'
import { useTeamUi, type LibItem } from '@/lib/teamShare'
import { WS, can } from '@/features/workspace/api'
import { importItem } from '@/features/workspace/importItem'
import { KIND_ICON, KIND_NAME } from '@/features/workspace/LibraryPane'
import { useTabsStore } from '@/store/tabs'
import { fmtBytes } from '@/lib/teamShare'
import { BASE_URL } from '@/lib/config'
import { useAuthStore } from '@/store/auth'
import { UserAvatar } from '@/components/team/UserAvatar'
import { UserSearch } from '@/components/ui/UserSearch'
import { ctxMenu } from '@/components/ui/context-menu'
import { confirmDialog } from '@/store/confirm'
import { downloadItemBlob, saveBlob } from '@/features/workspace/importItem'
import { copyWithToast } from '@/lib/clipboard'

const C = `${WS}/chat`
interface Msg { id: number; channel: string; group_id: number | null; author_id: number; author_name: string; kind: 'text' | 'item' | 'task' | 'result' | 'system'; body: string; ref_type: string | null; ref_id: number | null; meta: Record<string, any>; created_at: string; edited_at?: string | null; deleted_at?: string | null; reply_to?: number | null; pinned_at?: string | null; author_avatar?: { emoji: string; color: string; name: string; ver: number } | null; reactions?: Record<string, number[]>; reply?: { id: number; author_name: string; body: string; kind: string; deleted: boolean } | null }
const EMOJI = ['👍', '❤️', '😂', '🎉', '🙏', '👀', '✅', '❌', '🔥', '😮', '😢', '🚀']
const dayLabel = (s: string) => { const d = new Date(s), t = new Date(); const y = new Date(); y.setDate(t.getDate() - 1); return d.toDateString() === t.toDateString() ? 'Today' : d.toDateString() === y.toDateString() ? 'Yesterday' : d.toLocaleDateString([], { weekday: 'long', day: 'numeric', month: 'long' }) }
interface Chan { groups: { id: number; name: string; role: string; unread: number; last?: { body: string; author_name: string } | null }[]; dms: { channel: string; with_name: string; unread: number; last?: { body: string } | null }[]; unread: number }

const hue = (n: string) => { let h = 0; for (const ch of n) h = (h * 31 + ch.charCodeAt(0)) % 360; return h }
const hhmm = (s: string) => new Date(s).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })

interface MsgActions { forward: (m: Msg) => void; react: (m: Msg, e: string) => void; reply: (m: Msg) => void; edit: (m: Msg) => void; del: (m: Msg) => void; pin: (m: Msg) => void; jump: (id: number) => void }

const authHeaders = (): Record<string, string> => ({ Authorization: `Bearer ${useAuthStore.getState().authToken}` })
async function fetchFile(id: number, inline = false): Promise<Blob> {
  const res = await fetch(`${BASE_URL}${C}/file/${id}${inline ? '?inline=true' : ''}`, { headers: authHeaders() })
  if (!res.ok) throw new Error(res.status === 404 ? 'The file is no longer available' : `Download failed (${res.status})`)
  return res.blob()
}
function fileIcon(name: string) {
  if (/\.(zip|gz|7z|tar|tgz)$/i.test(name)) return FileArchive
  if (/\.(csv|tsv|xlsx?|orders)$/i.test(name)) return FileSpreadsheet
  if (/\.(png|jpe?g|gif|webp|svg)$/i.test(name)) return ImageIcon
  return FileText
}
function FileCard({ f, mine }: { f: { id: number; name: string; size: number; image?: boolean }; mine: boolean }) {
  const [url, setUrl] = useState<string | null>(null)
  const [big, setBig] = useState(false)
  const [busy, setBusy] = useState(false)
  useEffect(() => {
    if (!f.image) return
    let gone = false, u: string | null = null
    void fetchFile(f.id, true).then((b) => { if (!gone) { u = URL.createObjectURL(b); setUrl(u) } }).catch(() => undefined)
    return () => { gone = true; if (u) URL.revokeObjectURL(u) }
  }, [f.id, f.image])
  const save = async () => { setBusy(true); try { saveBlob(await fetchFile(f.id), f.name) } catch (e) { toast.error((e as Error).message) } finally { setBusy(false) } }
  const Icon = fileIcon(f.name)
  return (
    <div className="mb-1">
      {f.image && url && <button type="button" onClick={() => setBig(true)} aria-label={`Open picture ${f.name}`} className="block overflow-hidden rounded-xl"><img src={url} alt={f.name} className="max-h-56 max-w-full object-cover" /></button>}
      {big && url && <div className="fixed inset-0 z-[200] flex items-center justify-center bg-black/80 p-4" onClick={() => setBig(false)} role="dialog" aria-label={f.name}><img src={url} alt={f.name} className="max-h-full max-w-full rounded-lg" /><button aria-label="Close" className="absolute end-4 top-4 rounded-full bg-white/20 p-2 text-white"><X className="h-5 w-5" /></button></div>}
      <div className={`flex items-center gap-2 rounded-xl p-2 ${mine ? 'bg-black/15' : 'bg-black/5'}`}>
        <span className={`flex h-10 w-10 shrink-0 items-center justify-center rounded-full ${mine ? 'chat-chip' : 'bg-primary text-primary-foreground'}`}><Icon className="h-5 w-5" aria-hidden /></span>
        <div className="min-w-0 flex-1"><div className="truncate font-semibold">{f.name}</div><div className="text-[11px] opacity-80">{fmtBytes(f.size)}</div></div>
        <button aria-label={`Download ${f.name}`} title="Download" disabled={busy} onClick={() => void save()} className="chat-chip shrink-0 rounded-full p-1.5 disabled:opacity-50"><Download className="h-4 w-4" /></button>
      </div>
    </div>
  )
}

function MsgView({ m, me, canManage, act, onResult, first, last, isGroup }: { m: Msg; me?: number; canManage: boolean; act: MsgActions; onResult: (taskId: number, title: string) => void; first: boolean; last: boolean; isGroup: boolean }) {
  const mine = m.author_id === me
  const [picker, setPicker] = useState(false)
  const openItem = async (id: number) => {
    try { await importItem(await apiFetch<LibItem>(`${WS}/items/${id}`)) } catch (e) { toast.error((e as Error).message) }
  }
  const deleted = !!m.deleted_at
  const editable = mine && !deleted && (m.kind === 'text' || m.kind === 'item')
  const tool = 'rounded-full p-1.5 text-gray-600 hover:bg-muted hover:text-gray-900'
  if (m.kind === 'system') return <div id={`msg-${m.id}`} className="my-1.5 text-center"><span className="rounded-full bg-black/10 px-3 py-1 text-[11px] font-medium text-gray-700 dark:bg-white/10">{m.body}</span></div>
  const av = m.author_avatar
  const shape = mine ? `bg-[linear-gradient(135deg,#7c3aed,#4f46e5)] text-white ${last ? 'rounded-br-md' : ''}` : `border border-border/70 bg-card text-foreground ${last ? 'rounded-bl-md' : ''}`
  return (
    <div id={`msg-${m.id}`} className={`chat-pop group/msg flex items-end gap-2 ${mine ? 'flex-row-reverse' : ''} ${last ? 'mb-2' : 'mb-0.5'}`}>
      {!mine && (last ? <UserAvatar uid={m.author_id} ver={av?.ver ?? 0} name={av?.name || m.author_name} emoji={av?.emoji} color={av?.color || `hsl(${hue(m.author_name)} 65% 50%)`} size={30} /> : <span className="w-[30px] shrink-0" />)}
      <div className={`relative flex min-w-0 max-w-[82%] flex-col ${mine ? 'items-end' : 'items-start'}`}>
        <div {...ctxMenu(() => deleted ? [] : [
          { label: 'Reply', icon: Reply, onSelect: () => act.reply(m) },
          { label: 'React 👍', onSelect: () => act.react(m, '👍') },
          m.kind === 'text' && { label: 'Copy text', icon: Copy, onSelect: () => void copyWithToast(m.body, 'Text copied') },
          (m.kind === 'text' || m.kind === 'item') && { label: 'Forward…', icon: Forward, onSelect: () => act.forward(m) },
          editable && { label: 'Edit', icon: Pencil, onSelect: () => act.edit(m) },
          canManage && { label: m.pinned_at ? 'Unpin' : 'Pin', icon: m.pinned_at ? PinOff : Pin, onSelect: () => act.pin(m) },
          { label: 'Delete…', icon: Trash2, danger: true, separatorBefore: true, onSelect: () => act.del(m) },
        ])} className={`min-w-0 max-w-full whitespace-pre-wrap break-words rounded-2xl px-3 pb-1 pt-1.5 text-sm shadow-sm ${deleted ? 'border border-dashed border-border bg-transparent italic text-gray-500 shadow-none' : shape}`}>
          {!mine && !deleted && first && isGroup && <div className="mb-0.5 text-xs font-bold" style={{ color: `hsl(${hue(m.author_name)} 70% 55%)` }}>{av?.name || m.author_name}</div>}
          {deleted ? <span className="flex items-center gap-1 pb-0.5"><Ban className="h-3.5 w-3.5" aria-hidden />This message was deleted</span> : (<>
            {m.reply && (
              <button type="button" onClick={() => act.jump(m.reply!.id)} className={`mb-1 block w-full rounded-lg border-s-[3px] px-2 py-1 text-start text-xs ${mine ? 'border-white/80 bg-white/15' : 'border-primary bg-primary/10'}`}>
                <b className="block" style={mine ? undefined : { color: `hsl(${hue(m.reply.author_name)} 70% 55%)` }}>{m.reply.author_name}</b><span className="line-clamp-2 opacity-90">{m.reply.deleted ? 'Deleted message' : m.reply.body || m.reply.kind}</span>
              </button>
            )}
            {m.kind === 'task' && (
              <div className="space-y-1">
                <div className="flex items-center gap-1 text-xs font-bold uppercase tracking-wide opacity-90"><ListTodo className="h-3.5 w-3.5" aria-hidden />Task for {m.meta.assignee} · {m.meta.priority}{m.meta.due ? ` · due ${m.meta.due}` : ''}</div>
                <div className="font-semibold">{m.body}</div>
                {m.meta.description && <div className="text-xs opacity-90">{m.meta.description}</div>}
                {(m.meta.items ?? []).map((i: any) => <button key={i.id} className="me-1 rounded bg-black/10 px-1.5 py-0.5 text-xs underline" onClick={() => void openItem(i.id)}>{KIND_ICON[i.kind]} {i.title}</button>)}
                <button className="chat-chip mt-1 block rounded-lg px-2.5 py-1 text-xs font-bold" onClick={() => onResult(m.ref_id!, m.body)}>Reply with result</button>
              </div>
            )}
            {m.kind === 'result' && (
              <div className="space-y-1">
                <div className="flex items-center gap-1 text-xs font-bold uppercase tracking-wide opacity-90"><CheckCircle2 className="h-3.5 w-3.5" aria-hidden />Result · {m.meta.status} · {m.meta.task_title}</div>
                <div>{m.body}</div>
                {(m.meta.items ?? []).map((i: any) => <button key={i.id} className="me-1 rounded bg-black/10 px-1.5 py-0.5 text-xs underline" onClick={() => void openItem(i.id)}>{KIND_ICON[i.kind]} {i.title}</button>)}
              </div>
            )}
            {m.kind === 'item' && (
              <div className="space-y-1">
                <div className={`flex items-center gap-2 rounded-xl p-2 ${mine ? 'bg-black/15' : 'bg-muted'}`}>
                  <span className="text-2xl" aria-hidden>{KIND_ICON[m.meta.item_kind]}</span>
                  <div className="min-w-0">
                    <div className="truncate font-semibold">{m.meta.title}</div>
                    <div className="text-[11px] opacity-80">{KIND_NAME[m.meta.item_kind] ?? 'Item'}{m.meta.size ? ` · ${fmtBytes(m.meta.size)}` : ''}</div>
                  </div>
                  <button className="chat-chip ms-1 shrink-0 rounded-lg px-2.5 py-1 text-xs font-bold" onClick={() => void openItem(m.ref_id!)}>{m.meta.item_kind === 'orders_file' ? 'Open' : m.meta.item_kind === 'file' ? 'Download' : 'Import'}</button>
                  {m.meta.item_kind !== 'note' && <button aria-label="Download" title="Download" className="chat-chip shrink-0 rounded-lg p-1.5" onClick={() => void downloadItemBlob(m.ref_id!).then((b) => saveBlob(b, String(m.meta.title))).catch((e) => toast.error((e as Error).message))}><Download className="h-3.5 w-3.5" /></button>}
                </div>
                {m.body && <div>{m.body}</div>}
              </div>
            )}
            {m.meta?.fwd && <div className="mb-1 flex items-center gap-1 text-xs italic opacity-85"><Forward className="h-3 w-3" aria-hidden />Forwarded from <b>{m.meta.fwd.from}</b></div>}
            {m.meta?.file && <FileCard f={m.meta.file} mine={mine} />}
            {m.kind === 'text' && m.body}
          </>)}
          <div className={`mt-0.5 flex items-center justify-end gap-1 text-[10px] ${deleted ? 'text-gray-500' : 'opacity-70'}`}>
            {m.pinned_at && !deleted ? <Pin className="h-3 w-3" aria-label="Pinned" /> : null}
            {m.edited_at && !deleted ? <span title={`Edited ${new Date(m.edited_at).toLocaleString()}`}>edited</span> : null}
            <span>{hhmm(m.created_at)}</span>
          </div>
        </div>
        {!deleted && m.reactions && Object.keys(m.reactions).length > 0 && (
          <div className={`mt-0.5 flex flex-wrap gap-1 ${mine ? 'justify-end' : ''}`}>
            {Object.entries(m.reactions).map(([e, users]) => {
              const on = me !== undefined && users.includes(me)
              return <button key={e} onClick={() => act.react(m, e)} className={`rounded-full border px-2 py-0.5 text-xs shadow-sm transition-transform hover:scale-105 ${on ? 'border-primary bg-primary/20 font-bold' : 'border-border bg-card'}`} title={on ? 'Remove your reaction' : 'React too'}>{e} {users.length}</button>
            })}
          </div>
        )}
        {!deleted && (
          <div className={`absolute -top-3.5 z-10 flex rounded-full border border-border bg-card px-0.5 py-0.5 opacity-0 shadow-md transition-opacity focus-within:opacity-100 group-hover/msg:opacity-100 ${mine ? 'start-2' : 'end-2'}`}>
            <button className={tool} aria-label="React" title="React" onClick={() => setPicker((v) => !v)}><SmilePlus className="h-3.5 w-3.5" /></button>
            <button className={tool} aria-label="Reply" title="Reply" onClick={() => act.reply(m)}><Reply className="h-3.5 w-3.5" /></button>
            {(m.kind === 'text' || m.kind === 'item') && <button className={tool} aria-label="Forward" title="Forward to another chat" onClick={() => act.forward(m)}><Forward className="h-3.5 w-3.5" /></button>}
            {editable && <button className={tool} aria-label="Edit" title="Edit" onClick={() => act.edit(m)}><Pencil className="h-3.5 w-3.5" /></button>}
            {canManage && <button className={tool} aria-label={m.pinned_at ? 'Unpin' : 'Pin'} title={m.pinned_at ? 'Unpin' : 'Pin'} onClick={() => act.pin(m)}>{m.pinned_at ? <PinOff className="h-3.5 w-3.5" /> : <Pin className="h-3.5 w-3.5" />}</button>}
            <button className={`${tool} hover:!text-danger`} aria-label="Delete" title="Delete…" onClick={() => act.del(m)}><Trash2 className="h-3.5 w-3.5" /></button>
            {picker && (
              <div role="menu" className={`absolute top-8 grid w-44 grid-cols-6 gap-0.5 rounded-xl border border-border bg-surface p-1.5 shadow-lg ${mine ? 'start-0' : 'end-0'}`}>
                {EMOJI.map((e) => <button key={e} role="menuitem" className="rounded p-0.5 text-lg hover:bg-muted" onClick={() => { setPicker(false); act.react(m, e) }}>{e}</button>)}
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  )
}

/** In-window "Delete message" pop-up (same look as the app's pop-ups) with Telegram's two choices. */
function DeleteDialog({ m, canAll, onMe, onAll, onClose }: { m: Msg; canAll: boolean; onMe: () => void; onAll: () => void; onClose: () => void }) {
  useEffect(() => { const k = (e: KeyboardEvent) => { if (e.key === 'Escape') onClose() }; window.addEventListener('keydown', k); return () => window.removeEventListener('keydown', k) }, [onClose])
  const preview = m.body || m.meta?.title || m.meta?.file?.name || m.kind
  return (
    <div className="absolute inset-0 z-40 flex items-center justify-center bg-slate-900/55 p-4" onClick={onClose} role="presentation">
      <div role="alertdialog" aria-modal="true" aria-label="Delete message" className="chat-pop w-full max-w-[19rem] overflow-hidden rounded-2xl border border-border bg-surface text-center shadow-glow-lg" onClick={(e) => e.stopPropagation()}>
        <div className="h-1.5 w-full bg-gradient-to-r from-rose-500 to-orange-500" />
        <div className="p-5">
          <div className="mx-auto mb-3 flex h-14 w-14 items-center justify-center rounded-2xl bg-gradient-to-br from-rose-500 to-orange-500 shadow-[0_10px_30px_rgba(244,63,94,.45)] ring-4 ring-rose-200"><Trash2 className="h-7 w-7 text-white" aria-hidden /></div>
          <h3 className="text-base font-extrabold text-rose-700">Delete message?</h3>
          <p className="mx-auto mt-1.5 line-clamp-2 max-w-full break-words rounded-lg bg-muted px-2 py-1 text-xs text-gray-600">{String(preview)}</p>
          <div className="mt-4 flex flex-col gap-2">
            {canAll && <button autoFocus className="rounded-xl bg-gradient-to-r from-rose-500 to-orange-500 px-3 py-2 text-sm font-bold text-white shadow-md hover:brightness-110" onClick={onAll}>Delete for everyone</button>}
            <button autoFocus={!canAll} className="rounded-xl border border-border bg-card px-3 py-2 text-sm font-bold text-gray-800 hover:bg-muted" onClick={onMe}>Delete for me</button>
            <button className="rounded-xl px-3 py-1.5 text-xs font-semibold text-gray-600 hover:bg-muted" onClick={onClose}>Cancel</button>
          </div>
          <p className="mt-3 text-[11px] leading-snug text-gray-500">{canAll ? '“For me” hides it only from your view. “For everyone” leaves a “deleted” note for the others.' : 'This hides the message from your view only. Other people still see it.'}</p>
        </div>
      </div>
    </div>
  )
}

/** placement 'header': the button sits in the page header (Remote Access), so it never covers a remote screen. */
export function ChatBubble({ userId, variant = 'bubble', placement = 'corner' }: { userId?: number; variant?: 'bubble' | 'full'; placement?: 'corner' | 'header' }) {
  const full = variant === 'full'
  const storeOpen = useTeamUi((s) => s.chatOpen)
  const open = full || storeOpen
  const setOpen = useTeamUi((s) => s.setChatOpen)
  const target = useTeamUi((s) => s.chatTarget)
  const [channel, setChannel] = useState<string | null>(null)
  const [msgs, setMsgs] = useState<Msg[]>([])
  const [hasMore, setHasMore] = useState(false)
  const [text, setText] = useState('')
  const [mode, setMode] = useState<'chat' | 'task' | 'result' | 'attach' | 'dm'>('chat')
  const [resultFor, setResultFor] = useState<{ id: number; title: string } | null>(null)
  const [attach, setAttach] = useState<LibItem[]>([])   // items picked for the next message / task / result
  const [pick, setPick] = useState<LibItem[]>([])
  const [task, setTask] = useState({ title: '', assignee: '', priority: 'med', due: '', description: '' })
  const [members, setMembers] = useState<{ username: string; role: string }[]>([])
  const [dmName, setDmName] = useState('')
  const [backTo, setBackTo] = useState<'chat' | 'task' | 'result'>('chat')
  const [rstatus, setRstatus] = useState<'review' | 'doing' | 'blocked'>('review')
  const [replyTo, setReplyTo] = useState<Msg | null>(null)
  const [editing, setEditing] = useState<Msg | null>(null)
  const [searchOpen, setSearchOpen] = useState(false)
  const [query, setQuery] = useState('')
  const [hits, setHits] = useState<Msg[] | null>(null)
  const [pinned, setPinned] = useState<Msg[]>([])
  const [dragOver, setDragOver] = useState(false)
  const [uploading, setUploading] = useState<{ name: string; pct: number; n: number } | null>(null)
  const [fwd, setFwd] = useState<Msg | null>(null)
  const [delTarget, setDelTarget] = useState<Msg | null>(null)
  const fileRef = useRef<HTMLInputElement>(null)
  const endRef = useRef<HTMLDivElement>(null)
  const chRef = useRef<string | null>(null); chRef.current = channel
  const openRef = useRef(open); openRef.current = open

  const unreadQ = useQuery({ queryKey: ['ws', 'chat', 'unread'], queryFn: () => apiFetch<{ unread: number }>(`${C}/unread`), refetchInterval: () => (document.visibilityState === 'visible' ? 45000 : false), staleTime: 15000 })
  const chans = useQuery({ queryKey: ['ws', 'chat', 'channels'], queryFn: () => apiFetch<Chan>(`${C}/channels`), enabled: open, staleTime: 5000 })
  const gid = channel?.startsWith('g:') ? Number(channel.slice(2)) : null
  const myRole = chans.data?.groups.find((g) => g.id === gid)?.role
  const title = channel?.startsWith('g:') ? chans.data?.groups.find((g) => g.id === gid)?.name ?? 'Group' : chans.data?.dms.find((d) => d.channel === channel)?.with_name ?? 'Direct message'

  const markRead = useCallback((ch: string, last: number) => {
    void apiFetch(`${C}/${encodeURIComponent(ch)}/read?last_id=${last}`, { method: 'POST' }).then(() => {
      void queryClient.invalidateQueries({ queryKey: ['ws', 'chat'] })
    }).catch(() => undefined)
  }, [])

  const load = useCallback(async (ch: string, before?: number) => {
    const r = await apiFetch<{ items: Msg[]; has_more: boolean }>(`${C}/${encodeURIComponent(ch)}/messages?limit=40${before ? `&before=${before}` : ''}`)
    setHasMore(r.has_more)
    setMsgs((cur) => (before ? [...r.items, ...cur] : r.items))
    if (!before && r.items.length) markRead(ch, r.items[r.items.length - 1].id)
  }, [markRead])

  const loadPinned = useCallback((ch: string) => { void apiFetch<{ items: Msg[] }>(`${C}/${encodeURIComponent(ch)}/pinned`).then((r) => setPinned(r.items)).catch(() => undefined) }, [])
  const enter = useCallback((ch: string | null) => { setChannel(ch); setMsgs([]); setMode('chat'); setAttach([]); setResultFor(null); setReplyTo(null); setEditing(null); setSearchOpen(false); setHits(null); setQuery(''); setPinned([]); setText(''); if (ch) { void load(ch).catch((e) => toast.error(e.message)); loadPinned(ch) } }, [load, loadPinned])

  useEffect(() => { if (target) { enter(target.channel) } }, [target, enter])   // "discuss in chat" from the library etc.

  // live push (Redis fan-out on the server); also refreshes badge when closed
  useEffect(() => wsManager.subscribe('ws_chat', (raw) => {
    const m = raw.message as Msg, ch = raw.channel as string
    if (raw.event === 'update') {                       // edit / delete / reaction / pin of an existing message
      if (chRef.current === ch) {
        setMsgs((cur) => cur.map((x) => (x.id === m.id ? m : x)))
        setPinned((cur) => { const rest = cur.filter((x) => x.id !== m.id); return m.pinned_at && !m.deleted_at ? [m, ...rest] : rest })
      }
      return
    }
    if (openRef.current && chRef.current === ch) {
      setMsgs((cur) => (cur.some((x) => x.id === m.id) ? cur : [...cur, m]))
      if (m.author_id !== userId) markRead(ch, m.id)
    } else if (m.author_id !== userId) {
      queryClient.setQueryData<{ unread: number }>(['ws', 'chat', 'unread'], (u) => ({ unread: (u?.unread ?? 0) + 1 }))
      void queryClient.invalidateQueries({ queryKey: ['ws', 'chat', 'channels'] })
    }
  }), [markRead, userId])
  useEffect(() => wsManager.subscribe('__open', () => { void queryClient.invalidateQueries({ queryKey: ['ws', 'chat'] }); if (chRef.current) void load(chRef.current).catch(() => undefined) }), [load])
  useEffect(() => { endRef.current?.scrollIntoView({ block: 'end' }) }, [msgs.length, mode, channel])
  useEffect(() => { if (full && !channel && !target) void chans.refetch() }, [full])  // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { if (open && !channel && !target) void chans.refetch() }, [open])  // eslint-disable-line react-hooks/exhaustive-deps

  const call = async <T,>(f: () => Promise<T>) => { try { return await f() } catch (e) { toast.error((e as Error).message); return undefined } }

  const saveEdit = async () => {
    if (!editing) return
    const r = await call(() => apiFetch<Msg>(`${C}/msg/${editing.id}`, { method: 'PATCH', body: { body: text.trim() } }))
    if (r) { setMsgs((cur) => cur.map((x) => (x.id === r.id ? r : x))); setEditing(null); setText('') }
  }
  const sendMsg = async () => {
    if (editing) return saveEdit()
    if (!channel || (!text.trim() && attach.length === 0)) return
    const body = text.trim(); const items = attach; const rep = replyTo
    setText(''); setAttach([]); setReplyTo(null)
    // one message per attached item (the first carries the text)
    const list: (number | null)[] = items.length ? items.map((i) => i.id) : [null]
    for (let k = 0; k < list.length; k++) {
      const r = await call(() => apiFetch<Msg>(`${C}/${encodeURIComponent(channel)}/messages`, { method: 'POST', body: { body: k === 0 ? body : '', item_id: list[k], reply_to: k === 0 && rep ? rep.id : undefined } }))
      if (!r) { setText(body); setAttach(items); setReplyTo(rep); return }
      setMsgs((cur) => (cur.some((x) => x.id === r.id) ? cur : [...cur, r]))
    }
  }
  const act: MsgActions = {
    forward: (m) => setFwd(m),
    react: (m, e) => void call(() => apiFetch<Msg>(`${C}/msg/${m.id}/react`, { method: 'POST', body: { emoji: e } })).then((r) => r && setMsgs((cur) => cur.map((x) => (x.id === r.id ? r : x)))),
    reply: (m) => { setEditing(null); setReplyTo(m) },
    edit: (m) => { setReplyTo(null); setEditing(m); setText(m.body) },
    del: (m) => setDelTarget(m),
    pin: (m) => void call(() => apiFetch<Msg>(`${C}/msg/${m.id}/pin`, { method: 'POST' })).then((r) => { if (r) { setMsgs((cur) => cur.map((x) => (x.id === r.id ? r : x))); if (channel) loadPinned(channel) } }),
    jump: (id) => { const el = document.getElementById(`msg-${id}`); if (el) { el.scrollIntoView({ block: 'center', behavior: 'smooth' }); el.classList.add('flash-chg'); setTimeout(() => el.classList.remove('flash-chg'), 1500) } else toast.info('That message is older: use "Load earlier messages"') },
  }
  const doDelete = async (m: Msg, scope: 'me' | 'all') => {
    setDelTarget(null)
    const r = await call(() => apiFetch<Msg | { id: number; hidden: boolean }>(`${C}/msg/${m.id}?scope=${scope}`, { method: 'DELETE' }))
    if (!r) return
    if ('hidden' in r) { setMsgs((cur) => cur.filter((x) => x.id !== m.id)); setPinned((cur) => cur.filter((x) => x.id !== m.id)) }
    else setMsgs((cur) => cur.map((x) => (x.id === (r as Msg).id ? (r as Msg) : x)))
    void queryClient.invalidateQueries({ queryKey: ['ws', 'chat', 'channels'] })
  }
  const canDeleteAll = (m: Msg) => !m.deleted_at && m.kind !== 'task' && m.kind !== 'result' && m.kind !== 'system' && (m.author_id === userId || (gid != null && can(myRole, 'manage')))
  const sendOne = (ch: string, f: File, caption: string, replyId: number | null, onPct: (p: number) => void) => new Promise<Msg>((resolve, reject) => {
    const q = new URLSearchParams({ filename: f.name || 'file', caption })
    if (replyId) q.set('reply_to', String(replyId))
    const x = new XMLHttpRequest()
    x.open('POST', `${BASE_URL}${C}/${encodeURIComponent(ch)}/upload?${q}`)
    x.setRequestHeader('Authorization', `Bearer ${useAuthStore.getState().authToken}`)
    x.setRequestHeader('Content-Type', f.type || 'application/octet-stream')
    x.upload.onprogress = (e) => { if (e.lengthComputable) onPct(Math.round((100 * e.loaded) / e.total)) }
    x.onerror = () => reject(new Error('Network error while uploading'))
    x.onload = () => {
      if (x.status >= 200 && x.status < 300) return resolve(JSON.parse(x.responseText) as Msg)
      let d = x.responseText; try { d = JSON.parse(x.responseText).detail ?? d } catch { /* plain text */ }
      reject(new Error(String(d)))
    }
    x.send(f)
  })
  const uploadFiles = async (files: FileList | File[]) => {
    if (!channel) return
    if (myRole === 'Viewer') return toast.error('Viewers can read this chat but not send files')
    const list = Array.from(files).slice(0, 10)
    const caption = text.trim(); const rep = replyTo
    if (caption) setText('')
    setReplyTo(null)
    try {
      for (let i = 0; i < list.length; i++) {
        const f = list[i]
        setUploading({ name: f.name, pct: 0, n: list.length - i })
        try {
          const r = await sendOne(channel, f, i === 0 ? caption : '', i === 0 ? rep?.id ?? null : null, (pct) => setUploading({ name: f.name, pct, n: list.length - i }))
          setMsgs((cur) => (cur.some((x) => x.id === r.id) ? cur : [...cur, r]))
        } catch (e) { toast.error(`${f.name}: ${(e as Error).message}`); if (i === 0 && caption) setText(caption) }
      }
    } finally { setUploading(null) }
  }
  const forwardTo = async (ch: string) => {
    const m = fwd; setFwd(null)
    if (!m) return
    const r = await call(() => apiFetch<Msg>(`${C}/msg/${m.id}/forward`, { method: 'POST', body: { channel: ch } }))
    if (r) { toast.success('Forwarded'); void queryClient.invalidateQueries({ queryKey: ['ws', 'chat', 'channels'] }); if (ch === channel) setMsgs((cur) => (cur.some((x) => x.id === r.id) ? cur : [...cur, r])) }
  }
  const doSearch = async (q: string) => {
    setQuery(q)
    if (!channel || q.trim().length < 2) return setHits(null)
    const r = await call(() => apiFetch<{ items: Msg[] }>(`${C}/${encodeURIComponent(channel)}/search?q=${encodeURIComponent(q.trim())}`))
    if (r) setHits(r.items)
  }
  const openAttach = async () => {
    if (gid == null) return toast.info('Attach library items in a group chat')
    const r = await call(() => apiFetch<{ items: LibItem[] }>(`${WS}/groups/${gid}/items?limit=100`))
    if (r) { setPick(r.items); setBackTo(mode === 'task' || mode === 'result' ? mode : 'chat'); setMode('attach') }
  }
  const openTask = async () => {
    if (gid == null) return
    const r = await call(() => apiFetch<{ items: { username: string; role: string }[] }>(`${C}/g/${gid}/members`))
    if (r) { setMembers(r.items); setTask({ title: '', assignee: r.items[0]?.username ?? '', priority: 'med', due: '', description: '' }); setMode('task') }
  }
  const submitTask = async () => {
    if (!gid) return
    const r = await call(() => apiFetch(`${C}/g/${gid}/task`, { method: 'POST', body: { title: task.title, assignee: task.assignee, priority: task.priority, due_date: task.due || null, description: task.description, item_ids: attach.map((i) => i.id) } }))
    if (r) { setMode('chat'); setAttach([]); toast.success(`Task sent to ${task.assignee}`); void queryClient.invalidateQueries({ queryKey: ['ws'] }) }
  }
  const submitResult = async () => {
    if (!resultFor || !text.trim()) return
    const r = await call(() => apiFetch<Msg>(`${C}/task/${resultFor.id}/result`, { method: 'POST', body: { body: text.trim(), item_ids: attach.map((i) => i.id), status: rstatus } }))
    if (r) { setMsgs((cur) => (cur.some((x) => x.id === r.id) ? cur : [...cur, r])); setMode('chat'); setText(''); setAttach([]); setResultFor(null); void queryClient.invalidateQueries({ queryKey: ['ws'] }) }
  }
  const startDm = async (name: string) => {
    const r = await call(() => apiFetch<{ channel: string }>(`${C}/dm`, { method: 'POST', body: { username: name.trim() } }))
    if (r) { setDmName(''); setNewChat(false); enter(r.channel); void queryClient.invalidateQueries({ queryKey: ['ws', 'chat'] }) }
  }
  const [newChat, setNewChat] = useState(false)
  const [ng, setNg] = useState<{ open: boolean; name: string; members: string[] }>({ open: false, name: '', members: [] })
  const createGroup = async () => {
    const r = await call(() => apiFetch<{ id: number }>(`${WS}/groups`, { method: 'POST', body: { name: ng.name.trim(), members: ng.members.map((username) => ({ username, role: 'Tester' })) } }))
    if (r) { setNg({ open: false, name: '', members: [] }); void queryClient.invalidateQueries({ queryKey: ['ws'] }); enter(`g:${r.id}`); toast.success('Group created') }
  }
  const leaveGroup = async (id: number, name: string, role: string) => {
    if (!(await confirmDialog({ title: 'Leave group', message: role === 'Admin' ? `Leave ${name}? As its Admin, the group passes to its longest-standing member; if you are the last member it is deleted.` : `Leave ${name}? You stop receiving its messages.`, destructive: true, confirmLabel: 'Leave' }))) return
    const r = await call(() => apiFetch(`${WS}/groups/${id}/members/${userId}`, { method: 'DELETE' }))
    if (r) { if (channel === `g:${id}`) enter(null); void queryClient.invalidateQueries({ queryKey: ['ws'] }); toast.success(`You left ${name}`) }
  }
  const deleteGroup = async (id: number, name: string) => {
    if (!(await confirmDialog({ title: 'Delete group', message: `Delete ${name} for everybody, with its messages, tasks and shared items? This cannot be undone.`, destructive: true, confirmLabel: 'Delete group' }))) return
    const r = await call(() => apiFetch(`${WS}/groups/${id}`, { method: 'DELETE' }))
    if (r) { if (channel === `g:${id}`) enter(null); void queryClient.invalidateQueries({ queryKey: ['ws'] }); toast.success(`${name} deleted`) }
  }
  const readAll = (ch: string) => { void apiFetch(`${C}/${encodeURIComponent(ch)}/messages?limit=1`).then((r: any) => { const last = r.items?.[r.items.length - 1]?.id; if (last) markRead(ch, last) }).catch(() => undefined) }

  const unread = unreadQ.data?.unread ?? 0
  const dir = useMemo(() => chans.data, [chans.data])
  const input = 'rounded-md border border-input bg-surface px-2 py-1.5 text-sm'
  const composer = 'rounded-2xl border border-transparent bg-muted px-3.5 py-2 text-sm outline-none transition-colors focus:border-primary focus:bg-card'

  const listPane = (
            <div className="flex-1 overflow-y-auto p-2 text-sm">
            {chans.isLoading && <p className="p-3 text-gray-500">Loading…</p>}
            {dir && dir.groups.length === 0 && dir.dms.length === 0 && <p className="p-3 text-gray-600">No conversations yet. Use <b>New chat</b> to message someone by username, or <b>New group</b> to start a group.</p>}
            {dir?.groups.map((g) => (
              <button key={g.id} onClick={() => enter(`g:${g.id}`)} {...ctxMenu(() => [
                { label: 'Open', icon: MessageCircle, onSelect: () => enter(`g:${g.id}`) },
                { label: 'Mark as read', icon: CheckCheck, disabled: g.unread === 0, onSelect: () => readAll(`g:${g.id}`) },
                g.role === 'Admin' && { label: 'Delete group', icon: Trash2, danger: true, separatorBefore: true, onSelect: () => void deleteGroup(g.id, g.name) },
                { label: 'Leave group', icon: LogOut, danger: true, separatorBefore: g.role !== 'Admin', onSelect: () => void leaveGroup(g.id, g.name, g.role) },
              ])} className={`flex w-full items-center gap-2.5 rounded-xl p-2 text-start transition-colors hover:bg-muted ${channel === `g:${g.id}` ? 'bg-primary/15' : ''}`}>
                <UserAvatar name={g.name} color={`hsl(${hue(g.name)} 65% 48%)`} size={42} />
                <span className="min-w-0 flex-1"><span className="block truncate font-bold">{g.name}</span><span className="block truncate text-xs text-gray-600">{g.last ? <><b className="font-semibold">{g.last.author_name}:</b> {g.last.body}</> : 'No messages yet'}</span></span>
                {g.unread > 0 && <span className="min-w-[20px] rounded-full bg-primary px-1.5 text-center text-[11px] font-bold leading-5 text-primary-foreground">{g.unread}</span>}
              </button>
            ))}
            {dir && dir.dms.length > 0 && <div className="px-2 pb-1 pt-3 text-[11px] font-bold uppercase tracking-wide text-gray-600">Direct messages</div>}
            {dir?.dms.map((d) => (
              <button key={d.channel} onClick={() => enter(d.channel)} {...ctxMenu(() => [
                { label: 'Open', icon: MessageCircle, onSelect: () => enter(d.channel) },
                { label: 'Mark as read', icon: CheckCheck, disabled: d.unread === 0, onSelect: () => readAll(d.channel) },
                { label: 'Copy username', icon: Copy, onSelect: () => void copyWithToast(d.with_name, 'Username copied') },
              ])} className={`flex w-full items-center gap-2.5 rounded-xl p-2 text-start transition-colors hover:bg-muted ${channel === d.channel ? 'bg-primary/15' : ''}`}>
                <UserAvatar name={d.with_name} color={`hsl(${hue(d.with_name)} 65% 48%)`} size={42} />
                <span className="min-w-0 flex-1"><span className="block truncate font-bold">{d.with_name}</span><span className="block truncate text-xs text-gray-600">{d.last?.body}</span></span>
                {d.unread > 0 && <span className="min-w-[20px] rounded-full bg-primary px-1.5 text-center text-[11px] font-bold leading-5 text-primary-foreground">{d.unread}</span>}
              </button>
            ))}
            <div className="mt-3 space-y-2 border-t border-border p-2">
              <div className="flex gap-1.5">
                <button className="flex flex-1 items-center justify-center gap-1.5 rounded-md border border-border bg-card px-2 py-1.5 text-xs font-bold hover:bg-muted" onClick={() => { setNewChat((v) => !v); setNg((x) => ({ ...x, open: false })) }}><MessageSquarePlus className="h-4 w-4" aria-hidden />New chat</button>
                <button className="flex flex-1 items-center justify-center gap-1.5 rounded-md border border-border bg-card px-2 py-1.5 text-xs font-bold hover:bg-muted" onClick={() => { setNg((x) => ({ ...x, open: !x.open })); setNewChat(false) }}><UsersRound className="h-4 w-4" aria-hidden />New group</button>
              </div>
              {newChat && <UserSearch autoFocus placeholder="Find a user to message…" onPick={(u) => void startDm(u.username)} />}
              {ng.open && (
                <div className="space-y-1.5 rounded-xl border border-border bg-card p-2">
                  <input className={`${input} w-full`} maxLength={80} placeholder="Group name" value={ng.name} onChange={(e) => setNg({ ...ng, name: e.target.value })} />
                  <UserSearch placeholder="Add people…" exclude={ng.members} onPick={(u) => setNg((x) => ({ ...x, members: [...x.members, u.username] }))} />
                  {ng.members.length > 0 && <div className="flex flex-wrap gap-1">{ng.members.map((m) => <button key={m} title="Remove" onClick={() => setNg((x) => ({ ...x, members: x.members.filter((y) => y !== m) }))} className="rounded-full bg-primary/15 px-2 py-0.5 text-xs font-semibold">{m} ×</button>)}</div>}
                  <button className="w-full rounded-md bg-primary px-3 py-1.5 text-sm font-semibold text-white disabled:opacity-50" disabled={ng.name.trim().length < 2} onClick={() => void createGroup()}>Create group</button>
                  <p className="text-[11px] text-gray-500">You become the group’s Admin: you can add or remove people, and delete the group.</p>
                </div>
              )}
            </div>
          </div>
  )
  const convoInner = (
    <>
      {(!channel) ? (
        full ? <div className="flex flex-1 items-center justify-center p-6 text-center text-sm text-gray-500">Pick a group or a direct message on the left.<br />Drop files onto a conversation to share them with the group.</div> : listPane
      ) : mode === 'attach' ? (
            <div className="flex flex-1 flex-col overflow-hidden p-2 text-sm">
              <div className="mb-1 font-semibold">Attach from the group library</div>
              <div className="flex-1 space-y-1 overflow-y-auto">
                {pick.length === 0 && <p className="p-3 text-gray-500">The library is empty - share something first.</p>}
                {pick.map((i) => { const on = attach.some((a) => a.id === i.id); return (
                  <button key={i.id} onClick={() => setAttach((a) => (on ? a.filter((x) => x.id !== i.id) : [...a, i].slice(0, 10)))} className={`flex w-full items-center gap-2 rounded-lg border p-2 text-start ${on ? 'border-primary bg-primary/10' : 'border-border'}`}>
                    <span>{KIND_ICON[i.kind]}</span><span className="truncate">{i.title}</span>{on && <CheckCircle2 className="ms-auto h-4 w-4 text-primary" />}
                  </button>) })}
              </div>
              <button className="mt-2 rounded-md bg-primary py-1.5 font-semibold text-white" onClick={() => setMode(backTo)}>Done ({attach.length})</button>
            </div>
          ) : mode === 'task' ? (
            <div className="flex-1 space-y-2 overflow-y-auto p-3 text-sm">
              <div className="font-bold">Send a task</div>
              <input className={`${input} w-full`} placeholder="What needs to be done?" maxLength={200} value={task.title} onChange={(e) => setTask({ ...task, title: e.target.value })} />
              <div className="flex gap-2">
                <select className={`${input} flex-1`} aria-label="Assignee" value={task.assignee} onChange={(e) => setTask({ ...task, assignee: e.target.value })}>{members.map((m) => <option key={m.username}>{m.username}</option>)}</select>
                <select className={input} aria-label="Priority" value={task.priority} onChange={(e) => setTask({ ...task, priority: e.target.value })}>{['low', 'med', 'high', 'urgent'].map((p) => <option key={p}>{p}</option>)}</select>
              </div>
              <input type="date" className={`${input} w-full`} aria-label="Due date" value={task.due} onChange={(e) => setTask({ ...task, due: e.target.value })} />
              <textarea className={`${input} min-h-[70px] w-full`} placeholder="Details (optional)" maxLength={4000} value={task.description} onChange={(e) => setTask({ ...task, description: e.target.value })} />
              <button className="text-xs font-semibold text-primary underline" onClick={() => void openAttach()}>{attach.length ? `${attach.length} library item(s) attached` : 'Attach library items'}</button>
              <div className="flex gap-2"><button className="flex-1 rounded-md border border-border py-1.5" onClick={() => { setMode('chat'); setAttach([]) }}>Cancel</button><button className="flex-1 rounded-md bg-primary py-1.5 font-semibold text-white disabled:opacity-50" disabled={!task.title.trim() || !task.assignee} onClick={() => void submitTask()}>Send task</button></div>
            </div>
          ) : (
            <>
              <div className="chat-wall flex-1 overflow-y-auto px-3 py-2">
                {hasMore && <button className="mx-auto block text-xs font-semibold text-primary underline" onClick={() => msgs[0] && void load(channel, msgs[0].id)}>Load earlier messages</button>}
                {msgs.length === 0 && <p className="mx-auto my-8 w-fit rounded-full bg-black/10 px-4 py-1.5 text-center text-sm text-gray-700 dark:bg-white/10">No messages yet. Say hello 👋</p>}
                {msgs.map((m, i) => {
                  const run = (a?: Msg, b?: Msg) => !!a && !!b && a.author_id === b.author_id && a.kind !== 'system' && b.kind !== 'system' && new Date(a.created_at).toDateString() === new Date(b.created_at).toDateString() && new Date(b.created_at).getTime() - new Date(a.created_at).getTime() < 5 * 60_000
                  return (
                    <div key={m.id}>
                      {(i === 0 || new Date(msgs[i - 1].created_at).toDateString() !== new Date(m.created_at).toDateString()) && <div className="py-2 text-center text-[11px] font-bold tracking-wide text-gray-700"><span className="rounded-full bg-black/10 px-3 py-1 dark:bg-white/10">{dayLabel(m.created_at)}</span></div>}
                      <MsgView m={m} me={userId} canManage={gid != null ? can(myRole, 'manage') : false} act={act} first={!run(msgs[i - 1], m)} last={!run(m, msgs[i + 1])} isGroup={gid != null} onResult={(id, t) => { setResultFor({ id, title: t }); setAttach([]); setMode('result') }} />
                    </div>
                  )
                })}
                <div ref={endRef} />
              </div>
              {attach.length > 0 && mode === 'chat' && <div className="flex flex-wrap gap-1 border-t border-border px-2 pt-1.5 text-xs">{attach.map((a) => <span key={a.id} className="rounded bg-muted px-1.5 py-0.5">{KIND_ICON[a.kind]} {a.title}</span>)}</div>}
              {mode === 'result' && resultFor && (
                <div className="flex items-center gap-2 border-t border-border bg-muted px-2 py-1 text-xs"><b className="truncate">Result for: {resultFor.title}</b>
                  <select className="ms-auto rounded border border-input bg-surface" aria-label="Status" value={rstatus} onChange={(e) => setRstatus(e.target.value as 'review')}><option value="review">finished: submit for review</option><option value="doing">in progress</option><option value="blocked">blocked</option></select>
                  <button aria-label="Cancel result" onClick={() => { setMode('chat'); setResultFor(null) }}><X className="h-4 w-4" /></button></div>
              )}
              {replyTo && <div className="flex items-center gap-2 border-t border-border bg-muted/60 px-3 py-1 text-xs"><Reply className="h-3.5 w-3.5 shrink-0 text-primary" aria-hidden /><span className="min-w-0 flex-1 truncate"><b>{replyTo.author_name}</b> · {replyTo.body || replyTo.meta?.title || replyTo.kind}</span><button aria-label="Cancel reply" onClick={() => setReplyTo(null)}><X className="h-4 w-4" /></button></div>}
              {editing && <div className="flex items-center gap-2 border-t border-border bg-muted/60 px-3 py-1 text-xs"><Pencil className="h-3.5 w-3.5 shrink-0 text-primary" aria-hidden /><span className="min-w-0 flex-1 truncate"><b>Editing message</b> · Enter saves, Esc cancels</span><button aria-label="Cancel edit" onClick={() => { setEditing(null); setText('') }}><X className="h-4 w-4" /></button></div>}
              <div className="flex items-end gap-1.5 border-t border-border bg-surface p-2">
                {!editing && myRole !== 'Viewer' && <><input ref={fileRef} type="file" multiple hidden onChange={(e) => { const f = e.target.files; if (f?.length) void uploadFiles(Array.from(f)); e.target.value = '' }} /><button aria-label="Send a file from this computer" title="Send a file or picture (you can also drag & drop or paste)" className="p-1.5 text-gray-600 hover:text-primary" onClick={() => fileRef.current?.click()}><Upload className="h-5 w-5" /></button></>}
                {gid != null && <button aria-label="Attach library item" title="Attach a library item (scenario, hub / database config, orders file, note)" className="p-1.5 text-gray-600 hover:text-primary" onClick={() => void openAttach()}><Paperclip className="h-5 w-5" /></button>}
                {gid != null && can(myRole, 'admin') && <button aria-label="Send a task (Admins)" className="p-1.5 text-gray-600 hover:text-primary" onClick={() => void openTask()}><ListTodo className="h-5 w-5" /></button>}
                <textarea rows={1} className={`${composer} max-h-28 min-h-[40px] min-w-0 flex-1 resize-none`} placeholder={mode === 'result' ? 'Describe the result…' : myRole === 'Viewer' ? 'Viewers can only read' : 'Message…'} disabled={myRole === 'Viewer'} maxLength={4000} value={text} onChange={(e) => setText(e.target.value)}
                  onPaste={(e) => { const fs = Array.from(e.clipboardData.files); if (fs.length) { e.preventDefault(); void uploadFiles(fs) } }}
                  onKeyDown={(e) => { if (e.key === 'Escape' && editing) { setEditing(null); setText('') } else if (e.key === 'Escape' && replyTo) setReplyTo(null); else if (e.key === 'ArrowUp' && !text) { const mine = [...msgs].reverse().find((x) => x.author_id === userId && !x.deleted_at && x.kind === 'text'); if (mine) act.edit(mine) } else if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); void (mode === 'result' ? submitResult() : sendMsg()) } }} />
                <button aria-label="Send" className="rounded-full bg-[linear-gradient(135deg,#7c3aed,#4f46e5)] p-2.5 text-white shadow-md transition-transform hover:scale-105 disabled:opacity-40 disabled:hover:scale-100" disabled={mode === 'result' ? !text.trim() : !text.trim() && attach.length === 0} onClick={() => void (mode === 'result' ? submitResult() : sendMsg())}><Send className="h-4 w-4" /></button>
              </div>
            </>
          )}
    </>
  )
  const header = (
    <header {...ctxMenu(() => gid == null ? [] : [
      { label: 'Search this chat', icon: Search, onSelect: () => { setSearchOpen(true); setHits(null); setQuery('') } },
      myRole === 'Admin' && { label: 'Delete group', icon: Trash2, danger: true, separatorBefore: true, onSelect: () => void deleteGroup(gid, title) },
      { label: 'Leave group', icon: LogOut, danger: true, separatorBefore: myRole !== 'Admin', onSelect: () => void leaveGroup(gid, title, myRole ?? '') },
    ])} className={`flex items-center gap-2.5 px-3 py-2.5 ${full ? 'border-b border-border bg-surface' : 'bg-[linear-gradient(135deg,#7c3aed,#4f46e5)] text-white'}`}>
      {channel && !full && <button aria-label="Back" onClick={() => enter(null)}><ArrowLeft className="h-5 w-5" /></button>}
      {channel && <UserAvatar name={title} color={`hsl(${hue(title)} 65% 48%)`} size={36} />}
      <div className="min-w-0 flex-1 leading-tight">
        <b className="block truncate">{channel ? title : 'Team chat'}</b>
        {channel && <span className={`block truncate text-[11px] ${full ? 'text-gray-600' : 'text-white/80'}`}>{gid != null ? `Group chat${myRole ? ` · you are ${myRole}` : ''}` : 'Direct message'}</span>}
      </div>
      {gid != null && <button aria-label="Leave group" title="Leave group" onClick={() => void leaveGroup(gid, title, myRole ?? '')}><LogOut className="h-4.5 w-4.5" /></button>}
      {channel && <button aria-label="Search this chat" title="Search this chat" onClick={() => { setSearchOpen((v) => !v); setHits(null); setQuery('') }}><Search className="h-4.5 w-4.5" /></button>}
      {!full && <button aria-label="Close chat" onClick={() => setOpen(false)}><X className="h-5 w-5" /></button>}
    </header>
  )
  const shell = (
    <div className="relative flex min-h-0 flex-1 flex-col" onDragOver={(e) => { if (channel && e.dataTransfer.types.includes('Files')) { e.preventDefault(); setDragOver(true) } }} onDragLeave={() => setDragOver(false)}
      onDrop={(e) => { e.preventDefault(); setDragOver(false); if (e.dataTransfer.files.length) void uploadFiles(e.dataTransfer.files) }}>
      {header}
      {channel && searchOpen && (
        <div className="border-b border-border p-2">
          <input autoFocus className={`${input} w-full`} placeholder="Search messages and file names…" value={query} onChange={(e) => void doSearch(e.target.value)} />
          {hits && <ul className="mt-1 max-h-40 space-y-0.5 overflow-y-auto text-xs">{hits.length === 0 ? <li className="p-1 text-gray-500">No matches</li> : hits.map((h) => <li key={h.id}><button className="w-full truncate rounded px-1.5 py-1 text-start hover:bg-muted" onClick={() => { setSearchOpen(false); act.jump(h.id) }}><b>{h.author_name}</b> · {hhmm(h.created_at)} · {h.body || h.meta?.title}</button></li>)}</ul>}
        </div>
      )}
      {channel && pinned.length > 0 && (
        <button className="flex items-center gap-1.5 border-b border-border bg-muted/60 px-3 py-1 text-start text-xs" onClick={() => act.jump(pinned[0].id)} title="Jump to the pinned message">
          <Pin className="h-3 w-3 shrink-0 text-primary" aria-hidden /><b className="shrink-0">Pinned{pinned.length > 1 ? ` (${pinned.length})` : ''}</b><span className="truncate">{pinned[0].body || pinned[0].meta?.title}</span>
        </button>
      )}
      {convoInner}
      {dragOver && <div className="pointer-events-none absolute inset-0 z-20 flex items-center justify-center rounded-2xl border-2 border-dashed border-primary bg-surface/85 text-sm font-bold text-primary"><Upload className="me-2 h-5 w-5" />Drop to send in this chat</div>}
      {uploading && <div className="absolute inset-x-3 bottom-16 z-20 rounded-xl bg-gray-900/95 px-3 py-2 text-xs text-white shadow-lg" role="status"><div className="flex justify-between gap-2"><span className="truncate">Sending {uploading.name}</span><span>{uploading.pct}%{uploading.n > 1 ? ` · ${uploading.n} left` : ''}</span></div><div className="mt-1.5 h-1.5 overflow-hidden rounded-full bg-white/20"><div className="h-full rounded-full bg-gradient-primary transition-all" style={{ width: `${uploading.pct}%` }} /></div></div>}
      {delTarget && <DeleteDialog m={delTarget} canAll={canDeleteAll(delTarget)} onMe={() => void doDelete(delTarget, 'me')} onAll={() => void doDelete(delTarget, 'all')} onClose={() => setDelTarget(null)} />}
      {fwd && (
        <div className="absolute inset-0 z-30 flex items-center justify-center bg-black/40 p-4" onClick={() => setFwd(null)}>
          <div role="dialog" aria-label="Forward to" className="max-h-full w-full max-w-xs overflow-y-auto rounded-2xl border border-border bg-surface p-3 shadow-xl" onClick={(e) => e.stopPropagation()}>
            <div className="mb-2 flex items-center justify-between"><b className="text-sm">Forward to…</b><button aria-label="Cancel" onClick={() => setFwd(null)}><X className="h-4 w-4" /></button></div>
            <ul className="space-y-0.5 text-sm">
              {(chans.data?.groups ?? []).filter((g) => g.role !== 'Viewer').map((g) => <li key={g.id}><button className="flex w-full items-center gap-2 rounded-lg px-2 py-1.5 text-start hover:bg-muted" onClick={() => void forwardTo(`g:${g.id}`)}><Users className="h-4 w-4 text-primary" aria-hidden /><span className="truncate">{g.name}</span></button></li>)}
              {(chans.data?.dms ?? []).map((d) => <li key={d.channel}><button className="flex w-full items-center gap-2 rounded-lg px-2 py-1.5 text-start hover:bg-muted" onClick={() => void forwardTo(d.channel)}><User className="h-4 w-4 text-primary" aria-hidden /><span className="truncate">{d.with_name}</span></button></li>)}
            </ul>
          </div>
        </div>
      )}
    </div>
  )
  const fab = !open && (
    <button aria-label={`Team chat${unread ? `, ${unread} unread` : ''}`} onClick={() => setOpen(true)} className={`chat-fab fixed ${placement === 'header' ? 'top-[86px] end-8 h-11 w-11' : 'bottom-5 end-5 h-14 w-14'} z-[60] flex items-center justify-center rounded-full bg-gradient-primary text-white shadow-lg transition hover:scale-105`}>
      <MessageCircle className="h-6 w-6" aria-hidden />
      {unread > 0 && <span className="absolute -end-1 -top-1 min-w-[20px] rounded-full bg-danger px-1 text-center text-[11px] font-bold leading-5 text-white">{unread > 99 ? '99+' : unread}</span>}
    </button>
  )
  if (full) {
    return (
      <div className="flex h-[calc(100vh-24rem)] min-h-[440px] overflow-hidden rounded-2xl border border-border bg-surface">
        <aside className="flex w-64 shrink-0 flex-col border-e border-border">{listPane}</aside>
        {shell}
      </div>
    )
  }
  return (
    <>
      {fab}
      {open && (
        <section role="dialog" aria-label="Team chat" className={`chat-panel fixed ${placement === 'header' ? 'top-[86px] end-8 h-[min(620px,calc(100vh-110px))]' : 'bottom-5 end-5 h-[min(620px,calc(100vh-40px))]'} z-[60] flex w-[min(380px,calc(100vw-24px))] flex-col overflow-hidden rounded-2xl border border-border bg-surface shadow-2xl`}>
          {shell}
        </section>
      )}
    </>
  )
}
