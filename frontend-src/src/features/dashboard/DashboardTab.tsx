import { Hint } from '@/components/ui/hint'
import { chartInfo } from '@/lib/chartInfo'
import { lazy, Suspense, useEffect, useRef, useState } from 'react'
import { useTabPoll } from '@/lib/tabActive'
import { useQuery } from '@tanstack/react-query'
import { Database, ExternalLink, HardDrive, Plug, Radio, Send, Inbox, Server, Waypoints, type LucideIcon } from 'lucide-react'
import { apiFetch } from '@/lib/api'
import { Card, CardContent, CardHeader, SectionPill } from '@/components/ui/card'
import { Button } from '@/components/ui/button'
import { useLiveStore, ratesPublishedAt } from '@/store/live'
import { StatusGlyph } from '@/components/ui/art'
/** Mounts its children (and so downloads the heavy 3D chunk) only once the block is within ~600 px of the viewport, so the
 *  Dashboard's first paint and first-visit download do not wait for it. */
function WhenNear({ children, height }: { children: React.ReactNode; height: string }) {
  const ref = useRef<HTMLDivElement>(null)
  const [near, setNear] = useState(typeof IntersectionObserver === 'undefined')
  useEffect(() => {
    const el = ref.current
    if (near || !el) return
    const io = new IntersectionObserver((e) => { if (e.some((x) => x.isIntersecting)) { setNear(true); io.disconnect() } }, { rootMargin: '600px 0px' })
    io.observe(el)
    return () => io.disconnect()
  }, [near])
  return near ? <>{children}</> : <div ref={ref} className="grid place-items-center rounded-xl bg-[#04041a] text-xs text-slate-400" style={{ height }}>3D space</div>
}

import { HubSlot } from './hubKeepAlive'
import type { DashboardStatus } from '@/types/api'

// Opens AKHQ (Redpanda browser) for the CURRENT login: the backend mints a short-lived,
// HttpOnly cookie scoped to /akhq/ and AKHQ then shows only this user's topics
// (admins: everything). The new tab is opened synchronously so popup blockers allow it.
async function openRedpanda(setErr: (m: string | null) => void, setBusy: (b: boolean) => void) {
  setErr(null)
  setBusy(true)
  const w = window.open('', '_blank')
  try {
    const r = await apiFetch<{ url: string }>('/api/kafka/session', { method: 'POST' })
    if (w) w.location.href = `${window.location.origin}${r.url}`
    else window.location.href = `${window.location.origin}${r.url}`
  } catch (e) {
    w?.close()
    setErr((e as Error).message)
  } finally {
    setBusy(false)
  }
}

type Level = 'ok' | 'warn' | 'down' | 'idle'

interface Svc {
  key: string
  label: string
  hint: string
  icon: LucideIcon
  level: Level
  text: string
  ms?: number | null
}

// Colours come from the theme variables (--st-*), so every theme and accent keeps the right contrast; amber has no theme variable,
// so it carries its own dark-mode shade.
const LEVEL = {
  ok: { text: 'text-st-accepted', fill: 'rgb(var(--st-accepted))', dot: 'bg-st-accepted', eq: 'from-sky-400 to-violet-500' },
  warn: { text: 'text-amber-700', fill: '#f59e0b', dot: 'bg-amber-400', eq: 'from-amber-300 to-orange-500' },
  down: { text: 'text-st-rejected', fill: 'rgb(var(--st-rejected))', dot: 'bg-st-rejected', eq: 'from-rose-300 to-rose-600' },
  idle: { text: 'text-gray-500', fill: 'rgb(var(--st-pending))', dot: 'bg-st-pending', eq: 'from-slate-300 to-slate-500' },
} as const

function lvl(v: string | undefined, okWord = 'connected'): Level {
  if (v === okWord) return 'ok'
  if (v === 'connecting' || v === 'checking') return 'warn'
  if (v === undefined) return 'idle'          // no answer yet: not "down", just unknown
  if (v === 'not_connected' || v === 'not_configured') return 'idle'
  return 'down'
}

function buildServices(s: DashboardStatus | undefined): { hub: Svc[]; data: Svc[] } {
  const noHub = !!s && !s.has_active_session
  const hubLevel = (v: string | undefined): Level => (!s || noHub ? 'idle' : lvl(v))
  const hubText = (v: string | undefined) => (!s ? 'Checking…' : noHub ? 'No active hub' : v === 'connected' ? 'Connected' : v === 'connecting' ? 'Connecting…' : 'Disconnected')
  const both = s?.sender === 'connected' && s?.receiver === 'connected'
  const anyConnecting = s?.sender === 'connecting' || s?.receiver === 'connecting'
  const yes = (v: string | undefined) => (v === 'connected' ? 'Connected' : v === 'checking' ? 'Checking…' : v === undefined ? 'Checking…' : 'Down')
  return {
    hub: [
      { key: 'sender', label: 'Sender', hint: 'MMTP order session', icon: Send, level: hubLevel(s?.sender), text: hubText(s?.sender) },
      { key: 'receiver', label: 'Receiver', hint: 'MMTP response session', icon: Inbox, level: hubLevel(s?.receiver), text: hubText(s?.receiver) },
      { key: 'hub', label: 'Hub link', hint: 'Both sessions up', icon: Waypoints, level: !s || noHub ? 'idle' : both ? 'ok' : anyConnecting ? 'warn' : 'down', text: !s ? 'Checking…' : noHub ? 'No active hub' : both ? 'Healthy' : anyConnecting ? 'Connecting…' : 'Degraded' },
    ],
    data: [
      { key: 'db', label: 'PostgreSQL', hint: 'Users, orders, config', icon: Database, level: lvl(s?.database), text: yes(s?.database), ms: s?.database_latency_ms },
      { key: 'redis', label: 'Redis', hint: 'Sessions & cache', icon: HardDrive, level: lvl(s?.redis), text: yes(s?.redis), ms: s?.redis_latency_ms },
      { key: 'kafka', label: 'Kafka / Redpanda', hint: 'Order & response streams', icon: Radio, level: lvl(s?.kafka), text: yes(s?.kafka) },
      { key: 'oracle', label: 'Oracle', hint: 'Reference data', icon: Server, level: lvl(s?.oracle_refdata), text: s?.oracle_refdata === 'not_configured' ? 'Not configured' : yes(s?.oracle_refdata), ms: s?.oracle_latency_ms },
    ],
  }
}

/** Decorative equaliser: moves faster the slower the service answers. Hidden from assistive tech (the text beside it carries the state). */
function Equaliser({ svc, seed }: { svc: Svc; seed: number }) {
  const t = LEVEL[svc.level]
  const dur = svc.ms != null ? Math.min(2.4, Math.max(0.6, 2.4 - svc.ms / 40)) : 1.6
  return (
    <div aria-hidden className="flex h-5 min-w-0 items-end gap-[3px] overflow-hidden">
      {Array.from({ length: 20 }, (_, i) => (
        <i key={i} className={`eq-bar block w-[5px] rounded-full bg-gradient-to-t ${t.eq}`}
          style={{ height: 6 + Math.round(12 * Math.abs(Math.sin(i * 1.3 + seed))), ['--eq-d' as string]: `${dur + (i % 4) * 0.12}s`, animationDelay: `${i * 0.07}s`, opacity: svc.level === 'idle' ? 0.45 : 1 }} />
      ))}
    </div>
  )
}

function ServiceTile({ svc, seed = 0, action }: { svc: Svc; seed?: number; action?: React.ReactNode }) {
  const t = LEVEL[svc.level]
  const Icon = svc.icon
  return (
    <div className="group relative overflow-hidden rounded-2xl border border-border bg-surface p-3 shadow-card transition-all duration-200 hover:shadow-card-hover">
      <span aria-hidden className="pointer-events-none absolute -end-8 -top-8 h-24 w-24 rounded-full opacity-20 blur-2xl transition-opacity group-hover:opacity-40" style={{ background: t.fill }} />
      <div className="relative flex items-center gap-3">
        <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl text-white shadow-sm" style={{ background: `linear-gradient(135deg, ${t.fill}, var(--primary))` }}>
          <Icon className="h-5 w-5" aria-hidden />
        </span>
        <div className="min-w-0 flex-1">
          <div className="truncate text-sm font-extrabold text-gray-900">{svc.label}</div>
          <div className="truncate text-xs text-gray-500">{svc.hint}</div>
        </div>
        <div className="text-end">
          <div className={`flex items-center justify-end gap-1.5 text-xs font-bold ${t.text}`}>
            <StatusGlyph level={svc.level} />
            <span className="relative flex h-2 w-2">
              {(svc.level === 'ok' || svc.level === 'warn') && <span className={`absolute inline-flex h-full w-full animate-ping rounded-full opacity-60 ${t.dot}`} />}
              <span className={`relative inline-flex h-2 w-2 rounded-full ${t.dot} ${svc.level === 'ok' ? 'heartbeat' : ''}`} />
            </span>
            {svc.text}
          </div>
          {svc.ms != null && <div className="font-mono text-sm font-bold tabular-nums text-info">{svc.ms} ms</div>}
        </div>
      </div>
      <div className="relative mt-2 flex items-end justify-between gap-2"><Equaliser svc={svc} seed={seed} />{action && <div className="shrink-0">{action}</div>}</div>
    </div>
  )
}

function StatusRow({ svc }: { svc: Svc }) {
  const t = LEVEL[svc.level]
  const Icon = svc.icon
  return (
    <div className="flex items-center gap-3 rounded-xl border border-border bg-muted/50 p-3 transition-colors hover:bg-muted">
      <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg text-white" style={{ background: t.fill }}><Icon className="h-4 w-4" aria-hidden /></span>
      <div className="min-w-0 flex-1">
        <div className="truncate text-sm font-bold text-gray-900">{svc.label}</div>
        <div className="truncate text-[11px] text-gray-500">{svc.hint}</div>
      </div>
      <div className={`flex items-center gap-1.5 text-xs font-bold ${t.text}`}><StatusGlyph level={svc.level} />{svc.text}</div>
    </div>
  )
}

// Every tile reflects a REAL functional check done by the backend (main.py: dashboard_status),
// polled every 5s, and always the CURRENT user's hub/DB pair. "Idle" (grey) means "not in use"
// (no hub selected, Oracle not configured) and is NOT counted as a failure.
// Layout: banner (overall verdict) / 4 platform tiles / hub link topology + link status. Live send/receive rates live in the status bar,
// so they are not repeated here; the topology only borrows them to pace its packets.
// (Old layout: banner / tiles / live traffic + hub link.) The sender,
// receiver and feed states are NOT repeated as big tiles -- the status bar already shows them --
// the hub card only adds what the bar does not (which hub, link verdict).
const fmtRate = (n: number) => (n >= 1000 ? `${(n / 1000).toFixed(2)}k` : n >= 10 ? `${Math.round(n)}` : n.toFixed(1))
/** Send / receive rate with a one-minute history: the same numbers that pace the packets in the 3D scene. */
function LiveTraffic({ send, recv }: { send: number; recv: number }) {
  const hist = useRef<{ s: number[]; r: number[] }>({ s: [], r: [] })
  const cur = useRef({ s: send, r: recv }); cur.current = { s: send, r: recv }
  const [, tick] = useState(0)
  useEffect(() => {
    const id = setInterval(() => { const h = hist.current; h.s.push(cur.current.s); h.r.push(cur.current.r); if (h.s.length > 60) { h.s.shift(); h.r.shift() } tick((n) => n + 1) }, 1000)
    return () => clearInterval(id)
  }, [])
  const max = Math.max(1, ...hist.current.s, ...hist.current.r)
  const line = (a: number[]) => a.map((v, i) => `${(i / 59) * 100 + (60 - a.length) * (100 / 59)},${38 - (v / max) * 34}`).join(' ')
  return (
    <div className="rounded-xl border border-border bg-muted/50 p-3">
      <div className="mb-1 flex items-center justify-between text-[11px] font-bold uppercase tracking-wide text-gray-500"><span>Live traffic · last minute</span></div>
      <div className="flex items-end justify-between gap-3">
        <div><div className="font-mono text-2xl font-extrabold tabular-nums text-st-accepted">{fmtRate(send)}</div><div className="text-[11px] text-gray-500">sent msg/s</div></div>
        <div className="text-end"><div className="font-mono text-2xl font-extrabold tabular-nums text-info">{fmtRate(recv)}</div><div className="text-[11px] text-gray-500">received msg/s</div></div>
      </div>
      <svg viewBox="0 0 100 40" preserveAspectRatio="none" className="mt-2 h-14 w-full" role="img" aria-label="Send and receive rate history, last minute">
        <polyline points={line(hist.current.s)} fill="none" stroke="rgb(var(--st-accepted))" strokeWidth="1.6" vectorEffect="non-scaling-stroke" />
        <polyline points={line(hist.current.r)} fill="none" stroke="#38bdf8" strokeWidth="1.6" strokeDasharray="3 2" vectorEffect="non-scaling-stroke" />
      </svg>
    </div>
  )
}
function SessionInfo({ status }: { status: DashboardStatus | undefined }) {
  const row = (k: string, v: React.ReactNode) => <div className="flex items-center justify-between gap-3 text-sm"><span className="text-gray-500">{k}</span><span className="truncate font-mono font-semibold text-gray-900">{v}</span></div>
  return (
    <div className="rounded-xl border border-border bg-muted/50 p-3">
      <div className="mb-1.5 text-[11px] font-bold uppercase tracking-wide text-gray-500">Active hub session</div>
      <div className="space-y-1">
        {row('Hub', status?.has_active_session ? (status.active_hub_name ?? '-') : 'none')}
        {row('Sender port', status?.sender_port ?? '-')}
        {row('Receiver port', status?.receiver_port ?? '-')}
      </div>
    </div>
  )
}
/** Answer time of the platform services (real measurements from the backend check). */
function Latencies({ items }: { items: Svc[] }) {
  const rows = items.filter((i) => i.ms != null)
  if (!rows.length) return null
  const max = Math.max(10, ...rows.map((r) => r.ms ?? 0))
  return (
    <div className="rounded-xl border border-border bg-muted/50 p-3">
      <div className="mb-1.5 text-[11px] font-bold uppercase tracking-wide text-gray-500">Answer time</div>
      <div className="space-y-1.5">
        {rows.map((r) => (
          <div key={r.key} className="flex items-center gap-2 text-xs">
            <span className="w-20 shrink-0 truncate text-gray-600">{r.label}</span>
            <span className="h-2 flex-1 overflow-hidden rounded-full bg-border"><span className="block h-full rounded-full" style={{ width: `${Math.max(4, ((r.ms ?? 0) / max) * 100)}%`, background: LEVEL[r.level].fill }} /></span>
            <span className="w-14 text-end font-mono font-bold tabular-nums text-info">{r.ms} ms</span>
          </div>
        ))}
      </div>
    </div>
  )
}

export function DashboardTab() {
    const [rpErr, setRpErr] = useState<string | null>(null)
  const [rpBusy, setRpBusy] = useState(false)

  const poll5 = useTabPoll(5000)
  const { data: status, isError } = useQuery({
    queryKey: ['dashboard-status'],
    queryFn: () => apiFetch<DashboardStatus>('/api/dashboard/status'),
    refetchInterval: poll5,
  })

  const { hub, data } = buildServices(status)
  const all = [...hub, ...data]
  const active = all.filter((s) => s.level !== 'idle')
  const okCount = active.filter((s) => s.level === 'ok').length
  const downCount = active.filter((s) => s.level === 'down').length
  const warnCount = active.filter((s) => s.level === 'warn').length
  const overall: Level = !status || isError ? 'idle' : downCount > 0 ? 'down' : warnCount > 0 ? 'warn' : 'ok'
  const headline = !status ? (isError ? 'Status unavailable' : 'Checking services…')
    : downCount > 0 ? `${downCount} service${downCount > 1 ? 's' : ''} down`
    : warnCount > 0 ? 'Partially degraded'
    : 'All systems operational'
  const t = LEVEL[overall]
  const hubLink = hub.find((h) => h.key === 'hub')!
  const lv = (k: string) => hub.find((h) => h.key === k)!.level
  // The river must follow the REAL traffic of the active hub session, from the same per-second feed Monitoring uses (hub round-trip
  // metrics: webapp -> hub "sent", hub -> webapp "recv"). It used to read rates published by the Orders tab, which only exist while
  // that tab has been opened, so the dashboard showed a still river for orders sent from anywhere else.
  const poll1 = useTabPoll(1000)
  const live = useQuery({
    queryKey: ['dash-rate'], refetchInterval: poll1, retry: false,
    queryFn: () => apiFetch<{ now: number; series: { t: number; sent: number; recv: number }[] }>(`/api/hubmetrics/live?since=${Math.floor(Date.now() / 1000) - 8}`),
  })
  // Same numbers as the status bar: the Orders tab publishes a rate four times a second from the live WebSocket events, and the
  // river follows that directly (no polling delay). Only when nothing has published recently (orders were sent from elsewhere,
  // or the Orders tab was never opened) does it fall back to the per-second hub metrics.
  const latest = useRef({ rows: [] as { t: number; sent: number; recv: number }[], now: 0, has: false })
  useEffect(() => {
    latest.current = { rows: live.data?.series ?? [], now: live.data?.now ?? Math.floor(Date.now() / 1000), has: !!live.data }
  }, [live.data])
  const smooth = useRef({ s: 0, r: 0 })
  const [rates, setRates] = useState({ s: 0, r: 0 })
  useEffect(() => {
    const id = setInterval(() => {
      const st = useLiveStore.getState()
      let tS: number, tR: number
      if (Date.now() - ratesPublishedAt < 2500) { tS = st.sendRate; tR = st.recvRate }
      else {
        const { rows, now, has } = latest.current
        const done = rows.slice().sort((a, b) => a.t - b.t).filter((x) => x.t < Math.floor(now)).slice(-1)    // the newest finished second
        tS = has && done.length ? done[0].sent || 0 : st.sendRate
        tR = has && done.length ? done[0].recv || 0 : st.recvRate
      }
      const k = 0.5                                              // 5 Hz, so ~0.4 s to follow a change: concurrent to the eye, no flicker
      smooth.current = { s: smooth.current.s + (tS - smooth.current.s) * k, r: smooth.current.r + (tR - smooth.current.r) * k }
      const ns = smooth.current.s < 0.5 ? 0 : smooth.current.s, nr = smooth.current.r < 0.5 ? 0 : smooth.current.r
      setRates((p) => (Math.abs(p.s - ns) < Math.max(0.5, p.s * 0.02) && Math.abs(p.r - nr) < Math.max(0.5, p.r * 0.02) && (ns !== 0) === (p.s !== 0) && (nr !== 0) === (p.r !== 0) ? p : { s: ns, r: nr }))
    }, 200)
    return () => clearInterval(id)
  }, [])
  const sendRate = rates.s
  const recvRate = rates.r

  const blocks: { id: string; label: string; node: React.ReactNode }[] = [
    { id: 'banner', label: 'Status and services', node: (
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-[minmax(0,1.15fr)_repeat(4,minmax(0,1fr))]">
        <div className="relative overflow-hidden rounded-2xl border border-border bg-surface p-3 shadow-card">
          <span aria-hidden className="pointer-events-none absolute inset-0 opacity-70" style={{ background: `linear-gradient(115deg, color-mix(in srgb, ${t.fill} 22%, transparent), color-mix(in srgb, var(--primary) 16%, transparent) 60%)` }} />
          <div className="relative flex h-full items-center gap-3">
            <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl text-white" style={{ background: `linear-gradient(135deg, ${t.fill}, rgb(var(--st-executed)))`, boxShadow: `0 0 18px color-mix(in srgb, ${t.fill} 50%, transparent)` }}><Plug className="h-5 w-5" aria-hidden /></span>
            <div className="min-w-0">
              <div className={`truncate text-base font-extrabold ${overall === 'ok' ? 'bg-gradient-to-r from-pink-500 via-violet-500 to-sky-500 bg-clip-text text-transparent' : t.text}`}>{headline}</div>
              <p className="text-[11px] leading-snug text-gray-600">
                {okCount} of {active.length} healthy{warnCount ? ` · ${warnCount} connecting` : ''}{downCount ? ` · ${downCount} down` : ''}{' · '}{status?.has_active_session ? `hub: ${status.active_hub_name}` : 'no active hub'}
              </p>
            </div>
          </div>
        </div>
        {data.map((s2, i) => (
          <ServiceTile key={s2.key} svc={s2} seed={i * 2.1} action={s2.key === 'kafka' ? (
            <div className="text-end">
              <Button variant="cta" size="sm" disabled={rpBusy} onClick={() => void openRedpanda(setRpErr, setRpBusy)}><ExternalLink className="h-3.5 w-3.5" aria-hidden /><span><span className="hidden 2xl:inline">Open </span>Redpanda</span></Button>
              {rpErr && <p role="alert" className="mt-1 text-[11px] text-danger">{rpErr}</p>}
            </div>
          ) : undefined} />
        ))}
      </div>
    ) },
    { id: 'hublink', label: 'Hub link', node: (
      <div className="grid items-stretch gap-4 xl:grid-cols-[minmax(0,2.1fr)_minmax(0,1fr)]">
        <Card noFold className="h-full overflow-hidden">
          <CardHeader className="border-none pb-0"><SectionPill icon={Waypoints} color="blue" className="mb-0">Hub link · live topology</SectionPill></CardHeader>
          <CardContent>
            <HubSlot height="clamp(360px, calc(100vh - 290px), 680px)" hub={lv('hub')} sender={lv('sender')} receiver={lv('receiver')} hubName={status?.has_active_session ? (status.active_hub_name ?? null) : null} sendRate={sendRate} recvRate={recvRate} senderPort={status?.sender_port} receiverPort={status?.receiver_port} />
          </CardContent>
        </Card>
        <Card noFold className="h-full">
          <CardHeader className="border-none pb-0"><SectionPill icon={Radio} color="teal" className="mb-0">Link status</SectionPill></CardHeader>
          <CardContent className="flex h-full flex-col gap-2.5">
            <StatusRow svc={hubLink} />
            {hub.filter((h) => h.key !== 'hub').map((s2) => <StatusRow key={s2.key} svc={s2} />)}
            <LiveTraffic send={sendRate} recv={recvRate} />
            <SessionInfo status={status} />
            <Latencies items={data} />
          </CardContent>
        </Card>
      </div>
    ) },
  ]
  return (
    <div className="space-y-4">
      {blocks.map((b) => <div key={b.id}>{b.node}</div>)}
    </div>
  )
}
