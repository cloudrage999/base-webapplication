import { useEffect, useMemo, useRef, useState } from 'react'
import { cn } from '@/lib/utils'
import { useTabPollFn } from '@/lib/tabActive'
import { useQuery } from '@tanstack/react-query'
import { Pause, Play, RotateCcw, Radio } from 'lucide-react'
import { apiFetch } from '@/lib/api'
import { Card, CardContent, SectionPill } from '@/components/ui/card'
import { Button } from '@/components/ui/button'
import { API, Any, Empty, Kpi, SELECT } from './shared'
import { TimelineChart } from './TimelineChart'
import { Hint } from '@/components/ui/hint'
import { SubTabs } from '@/components/ui/SubTabs'

export const COL_A = '#2563eb'
export const COL_B = '#f97316'
export const LIVE = ['queued', 'running']
export const fmtMs = (v?: number | null) => (v === null || v === undefined ? '—' : v >= 1000 ? `${(v / 1000).toFixed(2)} s` : `${v.toFixed(v < 10 ? 2 : 1)} ms`)
export const num = (v?: number | null, d = 0) => (v === null || v === undefined ? '—' : v.toLocaleString(undefined, { maximumFractionDigits: d }))
export const fmtT = (s: number) => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, '0')}`

export function useTimeline(runId: string | null, live: boolean) {
  const tabPoll = useTabPollFn()   // hooks belong inside a component/hook, never at module level (React error #321)
  return useQuery({
    queryKey: ['scn-tl', runId], enabled: !!runId,
    queryFn: () => apiFetch<Any>(`${API}/runs/${runId}/timeline`),
    refetchInterval: live ? tabPoll(1000) : false,
  })
}

/** Running total at playhead `pos` (seconds, fractional): whole seconds before it plus the elapsed part of the current second,
 *  so counters climb smoothly like a video instead of jumping once a second. */
export const cum = (a: number[] = [], pos: number) => {
  const i = Math.floor(pos); let s = 0
  for (let k = 0; k < Math.min(i, a.length); k++) s += a[k] || 0
  if (i < a.length) s += (a[i] || 0) * (pos - i)
  return Math.round(s)
}
export const maxTo = (a: (number | null)[] = [], to: number) => { let m: number | null = null; for (let i = 0; i <= Math.min(to, a.length - 1); i++) if (a[i] !== null && a[i] !== undefined && (m === null || (a[i] as number) > m)) m = a[i] as number; return m }

/** A chart with its title inside a soft panel, so titles never collide with neighbouring blocks. */
export function ChartBox({ title, children }: { title: string; children: React.ReactNode }) {
  return <div className="rounded-xl border border-border bg-muted/30 px-3 pb-2 pt-2.5"><div className="mb-1.5 truncate text-[11px] font-bold uppercase tracking-wide text-gray-500" title={title}>{title}</div>{children}</div>
}

const KIND_LABEL: Record<string, string> = { file: 'file loaded', send: 'send started', segment: 'burst', note: 'note' }

/** Which burst/file the playhead is in and what is happening right now. */
function activity(markers: Any[], s: Any, pos: number) {
  const i = Math.floor(pos)
  const cur = [...markers].filter((m) => (m.kind === 'segment' || m.kind === 'send') && m.t_ms / 1000 <= pos + 0.001).pop()
  const file = [...markers].filter((m) => m.kind === 'file' && m.t_ms / 1000 <= pos + 0.001).pop()
  const sending = (s.sent[i] || 0) > 0, recv = (s.recv[i] || 0) > 0
  return { cur, file, state: sending ? 'sending' : recv ? 'receiving' : 'idle', sendRate: s.sent[i] || 0, recvRate: s.recv[i] || 0 }
}

export type View = 'traffic' | 'latency' | 'both'
export function Side({ title, color, run, tl, pos, wide = true }: { title: string; color: string; run: Any; tl: Any; pos: number; wide?: boolean }) {
  const d = tl?.timeline
  if (!d) return <Card><CardContent><Empty>{run ? 'This run has no recorded timeline (it was made before timelines existed).' : 'Pick a run.'}</Empty></CardContent></Card>
  const s = d.series, i = Math.min(Math.floor(pos), d.seconds - 1), p = Math.min(pos, d.seconds)
  const sent = cum(s.sent, p), recv = cum(s.recv, p)
  const acc = cum(s.acc, p), rej = cum(s.rej, p), exe = cum(s.exe, p), oth = cum(s.oth, p)
  const types: Record<string, number> = {}
  for (let k = 0; k <= i; k++) for (const [t, c] of Object.entries(d.types[k] ?? {})) types[t] = (types[t] ?? 0) + (c as number)
  const markers: Any[] = d.markers ?? []
  const mk = markers.filter((m) => m.kind !== 'send_end').map((m) => ({ t: m.t_ms / 1000, label: m.label, kind: m.kind }))
  const act = activity(markers, s, pos)
  const pct = (n: number) => (recv > 0 ? `${((n / recv) * 100).toFixed(1)}%` : '—')
  return (
    <Card style={{ borderTop: `3px solid ${color}` }}><CardContent className="space-y-3">
      <div className="flex flex-wrap items-center gap-2 rounded-lg bg-muted px-3 py-2 text-xs">
        <span className={`rounded-full px-2 py-0.5 font-bold ${act.state === 'sending' ? 'bg-sky-100 text-sky-700' : act.state === 'receiving' ? 'bg-emerald-100 text-emerald-700' : 'bg-slate-200 text-slate-600'}`}>{act.state === 'sending' ? '▶ sending' : act.state === 'receiving' ? '◀ receiving' : '⏸ idle'}</span>
        {act.cur ? <span className="font-semibold">{act.cur.label}{act.cur.count ? ` · ${num(act.cur.count)} orders` : ''}</span> : <span className="text-gray-500">before the first send</span>}
        {act.file && act.file.label !== act.cur?.label && <span className="rounded bg-purple-100 px-1.5 py-0.5 text-purple-700">file: {act.file.label}</span>}
        <span className="num ms-auto text-gray-600">↑ {num(act.sendRate)}/s · ↓ {num(act.recvRate)}/s</span>
      </div>
      {/* traffic: two charts in a row, each with its own counts; then the latency row: response delay and the server */}
      <div className={cn('grid gap-3', wide && 'lg:grid-cols-2')}>
        <ChartBox title="Orders sent and responses received (msg/s)">
          <div className="mb-2 grid grid-cols-3 gap-2">
            <Kpi label="Orders sent" value={num(sent)} sub={`${num(s.sent[i])}/s now`} />
            <Kpi label="Responses" value={num(recv)} sub={`${num(s.recv[i])}/s now`} />
            <Kpi label="Pending" value={num(Math.max(0, sent - recv))} />
          </div>
          <TimelineChart id="replay:rate" total={d.seconds} upTo={i} cursor={pos} markers={mk} height={210} yTitle="msg/s" series={[{ label: 'sent', color: '#0ea5e9', data: s.sent }, { label: 'received', color: '#16a34a', data: s.recv }]} /></ChartBox>
        <ChartBox title="Responses per second by kind">
          <div className="mb-2 grid grid-cols-2 gap-2 sm:grid-cols-4">
            <Kpi label="Accepted" value={num(acc)} sub={`${pct(acc)} · ${num(s.acc[i])}/s`} />
            <Kpi label="Rejected" value={num(rej)} sub={`${pct(rej)} · ${num(s.rej[i])}/s`} />
            <Kpi label="Executed" value={num(exe)} sub={`${pct(exe)} · ${num(s.exe[i])}/s`} />
            <Kpi label="Other" value={num(oth)} sub={pct(oth)} />
          </div>
          <TimelineChart id="replay:results" total={d.seconds} upTo={i} cursor={pos} markers={mk} height={210} series={[{ label: 'accepted', color: '#16a34a', data: s.acc }, { label: 'rejected', color: '#dc2626', data: s.rej }, { label: 'executed', color: '#2563eb', data: s.exe }, { label: 'other', color: '#9ca3af', data: s.oth }]} /></ChartBox>
      </div>
        <div className="flex flex-wrap gap-1.5 text-[11px]">{Object.entries(types).sort().map(([t, c]) => <span key={t} className="rounded bg-muted px-2 py-0.5 font-mono">{t}: {num(c)}</span>)}</div>
      <div className={cn('grid gap-3', wide && 'lg:grid-cols-2')}>
        <ChartBox title="Response delay (ms)">
          <TimelineChart id="replay:latency" total={d.seconds} upTo={i} cursor={pos} markers={mk} height={210} yTitle="ms" series={[{ label: 'p50', color: '#16a34a', data: s.p50 }, { label: 'p99', color: '#dc2626', data: s.p99 }, { label: 'max', color: '#a855f7', data: s.max, dash: true }]} /></ChartBox>
        <ChartBox title="Market-simulator server">
          <TimelineChart id="replay:server" total={d.seconds} upTo={i} cursor={pos} markers={mk} height={210} series={[{ label: 'event-loop lag p99 (ms)', color: '#f59e0b', data: s.lag_ms }, { label: 'CPU % of one core', color: '#64748b', data: s.cpu_pct }]} /></ChartBox>
      </div>
    </CardContent></Card>
  )
}

/** Event strip under the scrubber: every file load / burst of the longer run, click to jump there.
 *  Labels are packed into up to three lanes by their real pixel width, so neighbouring events never print over each other;
 *  an event that still does not fit keeps its tick (name in the tooltip) instead of overlapping. */
export function EventStrip({ markers, maxT, pos, onSeek }: { markers: Any[]; maxT: number; pos: number; onSeek: (t: number) => void }) {
  const ref = useRef<HTMLDivElement>(null)
  const [w, setW] = useState(900)
  useEffect(() => {
    const el = ref.current; if (!el) return
    const ro = new ResizeObserver(() => setW(el.clientWidth || 900)); ro.observe(el); setW(el.clientWidth || 900)
    return () => ro.disconnect()
  }, [])
  const items = useMemo(() => markers.filter((m) => m.kind !== 'send_end').sort((a, b) => a.t_ms - b.t_ms), [markers])
  const LANES = 3, GAP = 6
  const laid = useMemo(() => {
    const ends = Array<number>(LANES).fill(-1e9)
    return items.map((m) => {
      const x = Math.min(w - 4, (m.t_ms / 1000 / Math.max(maxT, 1)) * w)
      const text = `${m.kind === 'file' ? '📁 ' : '▶ '}${m.label}${m.count ? ` · ${num(m.count)}` : ''}`
      const width = Math.min(220, text.length * 6.3 + 14)
      let lane = -1
      for (let l = 0; l < LANES; l++) if (ends[l] + GAP <= x) { lane = l; break }
      if (lane >= 0) ends[lane] = x + width
      return { m, x, text, width: Math.min(width, w - x), lane }
    })
  }, [items, w, maxT])
  if (!items.length || maxT <= 0) return null
  return (
    <div ref={ref} className="relative overflow-hidden rounded-lg bg-muted" style={{ height: LANES * 20 + 6 }}>
      <div className="pointer-events-none absolute inset-y-0 z-10 w-0.5 bg-red-500" style={{ left: `${Math.min(100, (pos / maxT) * 100)}%` }} />
      {laid.map(({ m, x, text, width, lane }, k) => (
        <button key={k} type="button" onClick={() => onSeek(m.t_ms / 1000)} title={`${KIND_LABEL[m.kind] ?? m.kind}: ${m.label}${m.count ? ` (${num(m.count)} orders)` : ''} - at ${fmtT(m.t_ms / 1000)}`}
          className={`absolute truncate rounded-e border-s-2 text-start text-[10px] font-semibold leading-5 hover:bg-background/70 ${m.kind === 'file' ? 'border-purple-500 text-purple-700' : 'border-amber-500 text-amber-700'}`}
          style={lane >= 0 ? { left: x, top: 3 + lane * 20, width, height: 20, paddingLeft: 4 } : { left: x, top: 0, bottom: 0, width: 4 }}>
          {lane >= 0 ? text : null}
        </button>
      ))}
    </div>
  )
}

const ROWS: [string, (st: Any) => number | null | undefined, (v?: number | null) => string, boolean][] = [
  ['Orders sent', (s) => s.sent, (v) => num(v), false],
  ['Responses received', (s) => s.received, (v) => num(v), false],
  ['Unanswered', (s) => s.unanswered, (v) => num(v), true],
  ['Latency p50', (s) => s.latency_ms?.p50, fmtMs, true],
  ['Latency p90', (s) => s.latency_ms?.p90, fmtMs, true],
  ['Latency p99', (s) => s.latency_ms?.p99, fmtMs, true],
  ['Latency max', (s) => s.latency_ms?.max, fmtMs, true],
  ['Send rate avg', (s) => s.sent_per_s_avg, (v) => `${num(v, 1)}/s`, false],
  ['Receive rate avg', (s) => s.recv_per_s_avg, (v) => `${num(v, 1)}/s`, false],
  ['Receive rate peak', (s) => s.recv_per_s_peak, (v) => `${num(v)}/s`, false],
  ['Rejected', (s) => s.groups?.rejected, (v) => num(v), true],
  ['Duration', (s) => s.duration_s, (v) => `${num(v)} s`, false],
  ['Server loop-lag p99 (max)', (s) => s.server?.loop_lag_p99_ms_max, fmtMs, true],
  ['Server CPU avg', (s) => s.server?.cpu_pct_avg, (v) => `${num(v, 1)} %`, true],
]

/** The measured numbers of a run live in its timeline stats (list rows carry them as `tl_stats`, a full run inside `timeline.stats`). */
const statsOf = (r: Any, fresh?: Any): Any => fresh ?? r?.tl_stats ?? r?.timeline?.stats ?? {}
export function CompareTable({ a, b, sa, sb, la = 'A', lb = 'B' }: { a: Any; b: Any; sa?: Any; sb?: Any; la?: string; lb?: string }) {
  const A = statsOf(a, sa), B = statsOf(b, sb)
  return (
    <Card><CardContent>
      <SectionPill color="indigo">Results side by side</SectionPill>
      <table className="w-full text-xs"><thead><tr className="text-start text-gray-500"><th className="py-1">Metric</th><th className="text-end" style={{ color: COL_A }}>{la}</th><th className="text-end" style={{ color: COL_B }}>{lb}</th><th className="text-end">Change</th></tr></thead>
        <tbody>{ROWS.map(([label, get, fmt, lowerBetter]) => {
          const x = get(A), y = get(B)
          const delta = x !== null && x !== undefined && y !== null && y !== undefined && x !== 0 ? ((y - x) / x) * 100 : null
          const worse = delta !== null && Math.abs(delta) >= 5 && (lowerBetter ? delta > 0 : delta < 0)
          const better = delta !== null && Math.abs(delta) >= 5 && !worse
          return <tr key={label} className="border-t border-border"><td className="py-1">{label}</td><td className="num text-end">{fmt(x)}</td><td className="num text-end">{fmt(y)}</td>
            <td className={`num text-end font-semibold ${worse ? 'text-red-600' : better ? 'text-green-600' : 'text-gray-400'}`}>{delta === null ? '—' : `${delta > 0 ? '+' : ''}${delta.toFixed(1)}%`}</td></tr>
        })}</tbody></table>
      <Hint className="mt-2">Red = more than 5 % worse (higher delay / more rejects, or lower throughput), green = more than 5 % better.</Hint>
    </CardContent></Card>
  )
}


/** Video-style clock shared by the player bar: 20 ticks a second, speed, loop, follow-live and keyboard control. */
export function usePlayer(maxT: number, live: boolean, resetKey: string, markers: Any[]) {
  const [pos, setPos] = useState(0)
  const [playing, setPlaying] = useState(false)
  const [speed, setSpeed] = useState(1)
  const [loop, setLoop] = useState(false)
  const [follow, setFollow] = useState(true)
  const t = useRef(0)
  const seek = (x: number) => { t.current = Math.max(0, Math.min(maxT, x)); setPos(t.current) }
  useEffect(() => {
    if (!playing) return
    let last = performance.now()
    const id = setInterval(() => {
      const now = performance.now(); const dt = (now - last) / 1000; last = now
      let nx = t.current + dt * speed
      if (nx >= maxT) { if (live) nx = maxT; else if (loop) nx = 0; else { nx = maxT; setPlaying(false) } }
      t.current = nx; setPos(nx)
    }, 50)
    return () => clearInterval(id)
  }, [playing, speed, maxT, live, loop])
  useEffect(() => { if (follow && live) seek(maxT) }, [maxT, follow, live]) // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { t.current = 0; setPos(0); setPlaying(false) }, [resetKey])
  useEffect(() => { if (!live && !playing && t.current === 0 && maxT > 1) seek(maxT) }, [maxT]) // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {       // keyboard: space = play/pause, arrows = +-5 s (shift: 30 s)
    const h = (e: KeyboardEvent) => {
      const el = e.target as HTMLElement
      if (el && /INPUT|TEXTAREA|SELECT/.test(el.tagName)) return
      if (e.code === 'Space') { e.preventDefault(); setFollow(false); setPlaying((x) => !x) }
      else if (e.code === 'ArrowRight') seek(t.current + (e.shiftKey ? 30 : 5))
      else if (e.code === 'ArrowLeft') seek(t.current - (e.shiftKey ? 30 : 5))
    }
    window.addEventListener('keydown', h); return () => window.removeEventListener('keydown', h)
  }, [maxT]) // eslint-disable-line react-hooks/exhaustive-deps
  const jump = (dir: 1 | -1) => {
    const ts = markers.filter((m) => m.kind !== 'send_end').map((m) => m.t_ms / 1000).sort((x, y) => x - y)
    const target = dir > 0 ? ts.find((x) => x > t.current + 0.2) : [...ts].reverse().find((x) => x < t.current - 0.5)
    seek(target ?? (dir > 0 ? maxT : 0))
  }
  return { pos, playing, setPlaying, speed, setSpeed, loop, setLoop, follow, setFollow, seek, jump, t }
}

const OVERLAY: Record<'traffic' | 'latency', [string, string, string][]> = {
  traffic: [['Responses received (msg/s)', 'recv', 'msg/s'], ['Orders sent (msg/s)', 'sent', 'msg/s'], ['Accepted per second', 'acc', 'msg/s'], ['Rejected per second', 'rej', 'msg/s']],
  latency: [['Response delay p50 (ms)', 'p50', 'ms'], ['Response delay p99 (ms)', 'p99', 'ms'], ['Server event-loop lag p99 (ms)', 'lag_ms', 'ms'], ['Server CPU (% of one core)', 'cpu_pct', '%']],
}
/** Any number of runs drawn on top of each other (baseline first), for the metrics of the chosen view. */
export function OverlayView({ view, items, pos }: { view: View; items: { label: string; color: string; tl: Any }[]; pos: number }) {
  const ok = items.filter((x) => x.tl?.timeline)
  if (!ok.length) return <Card><CardContent><Empty>No recorded timeline to draw.</Empty></CardContent></Card>
  const n = Math.max(...ok.map((x) => x.tl.timeline.seconds))
  return (
    <div className="grid gap-3 xl:grid-cols-2">
      {(view === 'both' ? [...OVERLAY.traffic, ...OVERLAY.latency] : OVERLAY[view]).map(([title, key, unit]) => (
        <ChartBox key={key} title={title}>
          <TimelineChart id={`wb:${view}:${key}`} total={n} upTo={Math.floor(pos)} cursor={pos} yTitle={unit} height={230} series={ok.map((x) => ({ label: x.label, color: x.color, data: x.tl.timeline.series[key] }))} />
        </ChartBox>
      ))}
    </div>
  )
}
