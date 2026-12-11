import { fmtDateTime } from '@/lib/time'
import { useEffect, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import { Camera, Save, Trash2 } from 'lucide-react'
import { Card, CardContent, SectionPill } from '@/components/ui/card'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { NoTip as Tooltip } from '@/components/ui/tooltip'
import { cn } from '@/lib/utils'
import { get, send } from './api'
import { UserAvatar, shrinkPicture } from '@/components/team/UserAvatar'
import { BASE_URL } from '@/lib/config'
import { useAuthStore } from '@/store/auth'
import { MfaCard } from '@/components/auth/MfaCard'

export interface Profile {
  user_id: number; username: string; role: string; created_at?: string; last_login?: string | null
  display_name: string; job_title: string; bio: string; avatar_emoji: string; avatar_color: string; avatar_ver: number
  stats: { groups: number; items_shared: number; open_tasks: number; chat_messages: number }
  groups: { id: number; name: string; kind: string; role: string }[]
}
const COLORS = ['#7c3aed', '#2563eb', '#0891b2', '#059669', '#65a30d', '#d97706', '#ea580c', '#dc2626', '#db2777', '#9333ea', '#475569', '#0f172a']
const EMOJI = ['😀', '😎', '🤓', '🧑‍💻', '🦊', '🐼', '🐯', '🦁', '🐸', '🐙', '🦉', '🐺', '🦄', '🐉', '🚀', '⚡', '🔥', '❄️', '🌸', '🌙', '⭐', '🎯', '🎮', '🎧', '☕', '🍕', '🛡️', '⚔️', '🧠', '💎', '🏹', '🧙']

export function Avatar({ name, emoji, color, size = 56 }: { name: string; emoji?: string; color?: string; size?: number }) {
  const bg = color || '#7c3aed'
  return <span aria-hidden className="inline-flex shrink-0 items-center justify-center rounded-full font-extrabold text-white shadow-md" style={{ width: size, height: size, background: `linear-gradient(135deg, ${bg}, ${bg}bb)`, fontSize: size * 0.46 }}>{emoji || (name || '?').slice(0, 2).toUpperCase()}</span>
}
const when = (v?: string | null) => (v ? fmtDateTime(v) : '—')

export function ProfilePane() {
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['ws', 'profile'], queryFn: () => get<Profile>('/profile') })
  const [f, setF] = useState({ display_name: '', job_title: '', bio: '', avatar_emoji: '', avatar_color: '' })
  useEffect(() => { if (q.data) setF({ display_name: q.data.display_name, job_title: q.data.job_title, bio: q.data.bio, avatar_emoji: q.data.avatar_emoji, avatar_color: q.data.avatar_color }) }, [q.data])
  const save = useMutation({
    mutationFn: () => send('PUT', '/profile', f),
    onSuccess: () => { toast.success('Profile saved'); void qc.invalidateQueries({ queryKey: ['ws', 'profile'] }) },
    onError: (e: Error) => toast.error(e.message),
  })
  const [photoBusy, setPhotoBusy] = useState(false)
  const pickPhoto = async (file: File | undefined) => {
    if (!file) return
    if (!/^image\//.test(file.type) && !/\.(png|jpe?g|gif|webp|bmp|avif)$/i.test(file.name)) return void toast.error('Choose a picture (PNG, JPEG, GIF, WebP, BMP or AVIF)')
    if (file.size > 30 * 1024 * 1024) return void toast.error('The picture is larger than 30 MB')
    setPhotoBusy(true)
    try {
      let body: Blob = file
      try { body = await shrinkPicture(file) } catch { /* the browser cannot decode it: send the original, the server checks the type */ }
      const r = await fetch(`${BASE_URL}/api/workspace/profile/avatar`, { method: 'PUT', headers: { Authorization: `Bearer ${useAuthStore.getState().authToken}`, 'Content-Type': body.type || 'application/octet-stream' }, body })
      if (!r.ok) { let d = `HTTP ${r.status}`; try { d = (await r.json()).detail ?? d } catch { /* not JSON */ } throw new Error(String(d)) }
      toast.success('Profile picture updated')
      void qc.invalidateQueries({ queryKey: ['ws', 'profile'] })
    } catch (e) { toast.error((e as Error).message) } finally { setPhotoBusy(false) }
  }
  const removePhoto = async () => {
    setPhotoBusy(true)
    try { await send('DELETE', '/profile/avatar'); void qc.invalidateQueries({ queryKey: ['ws', 'profile'] }); toast.success('Picture removed') } catch (e) { toast.error((e as Error).message) } finally { setPhotoBusy(false) }
  }
  const p = q.data
  if (q.isError) return <Card><CardContent><p className="text-sm text-danger">Could not load your profile: {(q.error as Error).message}</p></CardContent></Card>
  if (!p) return <Card><CardContent><p className="text-sm text-gray-500">Loading…</p></CardContent></Card>
  const shown = f.display_name || p.username
  const dirty = JSON.stringify(f) !== JSON.stringify({ display_name: p.display_name, job_title: p.job_title, bio: p.bio, avatar_emoji: p.avatar_emoji, avatar_color: p.avatar_color })
  return (
    <div className="grid gap-4 lg:grid-cols-[minmax(0,1.3fr)_minmax(0,1fr)]">
      <Card><CardContent className="space-y-4">
        <SectionPill color="indigo">My profile</SectionPill>
        <div className="flex items-center gap-4">
          <UserAvatar uid={p.user_id} ver={p.avatar_ver} name={shown} emoji={f.avatar_emoji} color={f.avatar_color} size={72} />
          <div className="min-w-0">
            <div className="truncate text-xl font-extrabold">{shown}</div>
            <div className="truncate text-sm text-gray-600">{f.job_title || 'No title yet'} · @{p.username} · <span className="uppercase">{p.role}</span></div>
          </div>
        </div>
        <div className="grid gap-3 sm:grid-cols-2">
          <label className="text-xs font-semibold">Display name<Input value={f.display_name} maxLength={60} placeholder={p.username} onChange={(e) => setF({ ...f, display_name: e.target.value })} className="mt-1" /></label>
          <label className="text-xs font-semibold">Job title<Input value={f.job_title} maxLength={80} placeholder="e.g. Trading QA engineer" onChange={(e) => setF({ ...f, job_title: e.target.value })} className="mt-1" /></label>
        </div>
        <label className="block text-xs font-semibold">About me
          <textarea value={f.bio} maxLength={500} rows={3} placeholder="What you work on, when you are around…" onChange={(e) => setF({ ...f, bio: e.target.value })} className="mt-1 w-full rounded-md border border-input bg-surface px-3 py-2 text-sm" /></label>
        <div>
          <div className="mb-1 text-xs font-semibold">Avatar</div>
          <div className="mb-3 flex flex-wrap items-center gap-2">
            <label className={cn('inline-flex cursor-pointer items-center gap-1.5 rounded-lg border border-border bg-surface px-3 py-2 text-xs font-bold hover:bg-muted', photoBusy && 'pointer-events-none opacity-60')}>
              <Camera className="h-4 w-4" aria-hidden /> {p.avatar_ver > 0 ? 'Change picture' : 'Upload a picture'}
              <input type="file" accept="image/png,image/jpeg,image/gif,image/webp,image/bmp,image/avif,.png,.jpg,.jpeg,.gif,.webp,.bmp,.avif" className="hidden" onChange={(e) => { void pickPhoto(e.target.files?.[0]); e.target.value = '' }} />
            </label>
            {p.avatar_ver > 0 && <button type="button" onClick={() => void removePhoto()} disabled={photoBusy} className="inline-flex items-center gap-1.5 rounded-lg px-3 py-2 text-xs font-bold text-danger hover:bg-danger-light"><Trash2 className="h-4 w-4" aria-hidden /> Remove picture</button>}
            <span className="text-[11px] text-gray-500">PNG, JPEG, GIF, WebP, BMP or AVIF, up to 30 MB. It is cropped to a square. A picture replaces the emoji below.</span>
          </div>
          <div className="flex flex-wrap gap-1.5" role="radiogroup" aria-label="Avatar emoji">
            <button type="button" role="radio" aria-checked={!f.avatar_emoji} onClick={() => setF({ ...f, avatar_emoji: '' })} className={cn('h-9 rounded-lg border px-2 text-xs font-bold', !f.avatar_emoji ? 'border-primary ring-2 ring-primary' : 'border-border')}>Aa</button>
            {EMOJI.map((e) => <button key={e} type="button" role="radio" aria-checked={f.avatar_emoji === e} onClick={() => setF({ ...f, avatar_emoji: e })} className={cn('h-9 w-9 rounded-lg border text-lg', f.avatar_emoji === e ? 'border-primary ring-2 ring-primary' : 'border-border hover:bg-muted')}>{e}</button>)}
          </div>
          <div className="mt-2 flex flex-wrap gap-1.5" role="radiogroup" aria-label="Avatar colour">
            {COLORS.map((c) => <button key={c} type="button" role="radio" aria-checked={f.avatar_color === c} aria-label={c} onClick={() => setF({ ...f, avatar_color: c })} className={cn('h-7 w-7 rounded-full border-2', f.avatar_color === c ? 'border-gray-900 ring-2 ring-primary ring-offset-2' : 'border-transparent')} style={{ background: c }} />)}
          </div>
        </div>
        <Button onClick={() => save.mutate()} disabled={!dirty || save.isPending}><Save className="h-4 w-4" /> Save profile</Button>
      </CardContent></Card>
      <div className="space-y-4">
        <Card><CardContent>
          <SectionPill color="teal">My activity</SectionPill>
          <div className="grid grid-cols-2 gap-2 text-center">
            {([['Groups', p.stats.groups], ['Items shared', p.stats.items_shared], ['Open tasks', p.stats.open_tasks], ['Chat messages', p.stats.chat_messages]] as const).map(([k, v]) => (
              <div key={k} className="rounded-xl border border-border bg-muted/50 px-2 py-3"><div className="num text-2xl font-extrabold">{v}</div><div className="text-[11px] font-semibold uppercase text-gray-500">{k}</div></div>
            ))}
          </div>
          <dl className="mt-3 space-y-1 text-xs text-gray-600"><div className="flex justify-between"><dt>Member since</dt><dd>{when(p.created_at)}</dd></div><div className="flex justify-between"><dt>Last sign-in</dt><dd>{when(p.last_login)}</dd></div></dl>
        </CardContent></Card>
        <MfaCard username={p.username} />
        <Card><CardContent>
          <SectionPill color="indigo">My groups</SectionPill>
          <div className="flex flex-wrap gap-1.5">{(p.groups ?? []).map((g) => <span key={g.id} className="rounded-full bg-muted px-2.5 py-1 text-xs font-semibold">{g.kind === 'admins' ? '🛡️ ' : g.kind === 'user' ? '👥 ' : ''}{g.name} <span className="text-gray-500">· {g.role}</span></span>)}
            {(p.groups ?? []).length === 0 && <span className="text-xs text-gray-500">You are not in a group yet.</span>}</div>
        </CardContent></Card>
      </div>
    </div>
  )
}
