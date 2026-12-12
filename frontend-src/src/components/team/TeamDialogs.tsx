import { useEffect, useMemo, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { toast } from 'sonner'
import { Share2, FileText, Users, Send, ShieldCheck, Check } from 'lucide-react'
import { Dialog, DialogContent, DialogTitle, DialogDescription, DialogFooter } from '@/components/ui/dialog'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { apiFetch, ApiError } from '@/lib/api'
import { BASE_URL } from '@/lib/config'
import { useAuthStore } from '@/store/auth'
import { queryClient } from '@/lib/queryClient'
import { fmtBytes, rememberLibraryGroup, useTeamUi, type LibItem } from '@/lib/teamShare'
import { WS, can, get, type Group, type Paged } from '@/features/workspace/api'
import { libraryKind } from '@/app/registry'

const ROLE_TONE: Record<string, string> = { Admin: 'bg-violet-100 text-violet-700', Maintainer: 'bg-blue-100 text-blue-700', Tester: 'bg-teal-100 text-teal-700', Analyst: 'bg-amber-100 text-amber-700', Viewer: 'bg-slate-100 text-slate-600' }

/** Coloured banner shared by the team dialogs: gradient, drifting sparkles, the icon in a glowing disc. */
function Hero({ icon: Icon, title, sub, from = 'from-violet-600 via-indigo-600 to-sky-500' }: { icon: typeof FileText; title: React.ReactNode; sub: React.ReactNode; from?: string }) {
  return (
    <div className={`relative -mx-6 -mt-6 mb-4 overflow-hidden bg-gradient-to-br ${from} px-6 pb-5 pt-5 text-white`}>
      <span aria-hidden className="pointer-events-none absolute -end-6 -top-8 h-28 w-28 rounded-full bg-white/15 blur-xl motion-safe:animate-pulse" />
      <span aria-hidden className="pointer-events-none absolute -bottom-10 start-10 h-24 w-24 rounded-full bg-cyan-300/25 blur-xl motion-safe:animate-pulse [animation-delay:700ms]" />
      <div className="relative flex items-center gap-3">
        <span className="relative grid h-12 w-12 shrink-0 place-items-center rounded-2xl bg-white/20 shadow-lg ring-1 ring-white/40 backdrop-blur">
          <Icon className="h-6 w-6" aria-hidden />
          <span aria-hidden className="absolute inset-0 rounded-2xl ring-2 ring-white/30 motion-safe:animate-ping [animation-duration:2.6s]" />
        </span>
        <div className="min-w-0"><DialogTitle className="text-lg font-bold leading-tight text-white">{title}</DialogTitle><DialogDescription className="mt-0.5 text-xs text-white/85">{sub}</DialogDescription></div>
      </div>
    </div>
  )
}

/** Share dialog: any tab calls shareToTeam({...}); this host (mounted once) shows it. */
function ShareDialog() {
  const req = useTeamUi((s) => s.share)
  const close = useTeamUi((s) => s.closeShare)
  const groupsQ = useQuery({ queryKey: ['ws', 'groups'], queryFn: () => get<Paged<Group>>('/groups?limit=200'), enabled: !!req, staleTime: 30000 })
  const groups = useMemo(() => (groupsQ.data?.items ?? []).filter((g) => can(g.my_role, 'share')), [groupsQ.data])
  const [gid, setGid] = useState<number | ''>('')
  const [title, setTitle] = useState('')
  const [desc, setDesc] = useState('')
  const [busy, setBusy] = useState(false)
  useEffect(() => { if (req) { setTitle(req.title); setDesc(req.description ?? ''); setBusy(false) } }, [req])
  useEffect(() => { if (groups.length && (gid === '' || !groups.some((g) => g.id === gid))) setGid(groups[0].id) }, [groups, gid])

  const submit = async () => {
    if (!req || gid === '') return
    setBusy(true)
    try {
      if (req.payload) {
        await apiFetch(`${WS}/groups/${gid}/items`, { method: 'POST', body: { kind: req.kind, title: title.trim(), description: desc.trim(), payload: req.payload } })
      } else if (req.getBlob) {
        const blob = await req.getBlob()
        const token = useAuthStore.getState().authToken
        const q = new URLSearchParams({ kind: req.kind, title: title.trim(), filename: req.filename ?? '', description: desc.trim() })
        const res = await fetch(`${BASE_URL}${WS}/groups/${gid}/items/upload?${q}`, { method: 'POST', headers: { Authorization: `Bearer ${token}`, 'Content-Type': 'application/octet-stream' }, body: blob })
        if (!res.ok) throw new ApiError(res.status, (await res.json().catch(() => ({}))).detail || `HTTP ${res.status}`)
      }
      void queryClient.invalidateQueries({ queryKey: ['ws'] })
      toast.success(`Shared with ${groups.find((g) => g.id === gid)?.name}`)
      rememberLibraryGroup(gid)   // the library opens on this group next, so what was just shared is in view
      close()
    } catch (e) { toast.error(`Could not share: ${(e as Error).message}`) } finally { setBusy(false) }
  }

  const meta = libraryKind(req?.kind ?? 'file')
  const KIcon = meta.icon
  return (
    <Dialog open={!!req} onOpenChange={(o) => { if (!o) close() }}>
      <DialogContent className="max-w-lg" closeClassName="!text-white/80 hover:!bg-white/20 hover:!text-white">
        <Hero icon={Share2} title="Share with your team" sub={<>A copy goes to the group library; members can open, import or download it.</>} />
        <div className="mb-3 flex items-center gap-3 rounded-xl border border-border bg-gradient-to-r from-slate-50 to-white p-2.5">
          <span className={`grid h-10 w-10 shrink-0 place-items-center rounded-xl bg-gradient-to-br ${meta.tone} text-white shadow`}><KIcon className="h-5 w-5" aria-hidden /></span>
          <div className="min-w-0 flex-1"><div className="truncate text-sm font-semibold text-gray-800">{title || req?.title}</div><div className="text-[11px] text-gray-500">{req ? meta.label : ''}</div></div>
          <span className="inline-flex items-center gap-1 rounded-full bg-emerald-100 px-2 py-0.5 text-[11px] font-semibold text-emerald-700"><ShieldCheck className="h-3 w-3" aria-hidden />No passwords</span>
        </div>
        {req?.hint && <p className="mb-2 text-[11px] text-gray-500">{req.hint}</p>}
        {groupsQ.isLoading ? <p className="text-sm text-gray-500">Loading your groups…</p> : groups.length === 0 ? (
          <p className="rounded-lg bg-warning-light p-3 text-sm text-warning">You are not a Tester (or higher) in any group yet. Ask a group admin to add you in <b>Team Workspace → Groups & members</b>.</p>
        ) : (
          <div className="space-y-3">
            <fieldset>
              <legend className="mb-1.5 flex items-center gap-1 text-xs font-semibold text-gray-600"><Users className="h-3.5 w-3.5 text-indigo-500" aria-hidden />Share with</legend>
              <div role="radiogroup" aria-label="Group" className="grid max-h-44 gap-1.5 overflow-auto pe-0.5 sm:grid-cols-2">
                {groups.map((g) => {
                  const on = g.id === gid
                  return (
                    <button key={g.id} type="button" role="radio" aria-checked={on} onClick={() => setGid(g.id)}
                      className={`flex items-center gap-2 rounded-xl border px-2.5 py-2 text-start text-sm transition-all ${on ? 'border-indigo-400 bg-indigo-50 shadow-sm ring-2 ring-indigo-200' : 'border-border bg-surface hover:border-indigo-200 hover:bg-indigo-50/40'}`}>
                      <span className={`grid h-6 w-6 shrink-0 place-items-center rounded-full ${on ? 'bg-indigo-500 text-white' : 'bg-slate-200 text-transparent'}`}><Check className="h-3.5 w-3.5" aria-hidden /></span>
                      <span className="min-w-0 flex-1 truncate font-medium text-gray-800">{g.name}</span>
                      <span className={`shrink-0 rounded-full px-1.5 py-0.5 text-[10px] font-bold ${ROLE_TONE[g.my_role] ?? ROLE_TONE.Viewer}`}>{g.my_role}</span>
                    </button>
                  )
                })}
              </div>
            </fieldset>
            <label className="block text-xs font-semibold text-gray-600">Title<Input className="mt-1 focus-visible:ring-indigo-300" maxLength={200} value={title} onChange={(e) => setTitle(e.target.value)} /></label>
            <label className="block text-xs font-semibold text-gray-600">Note for the team (optional)
              <textarea className="mt-1 min-h-[64px] w-full rounded-md border border-input bg-surface px-3 py-2 text-sm outline-none focus-visible:ring-2 focus-visible:ring-indigo-300" maxLength={2000} value={desc} onChange={(e) => setDesc(e.target.value)} placeholder={req?.notePlaceholder ?? 'What is it for? Anything the team should know?'} />
            </label>
          </div>
        )}
        <DialogFooter>
          <Button variant="outline" onClick={close}>Cancel</Button>
          <Button variant="vivid" disabled={busy || !title.trim() || gid === '' || groups.length === 0} onClick={() => void submit()}><Send className="h-4 w-4" aria-hidden />{busy ? 'Sharing…' : 'Share'}</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

export function TeamDialogs() { return <ShareDialog /> }
export { fmtBytes }
export type { LibItem }
