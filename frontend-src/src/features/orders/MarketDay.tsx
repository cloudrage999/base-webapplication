import { useEffect, useRef, useState } from 'react'
import { toast } from 'sonner'
import { CalendarClock, Gauge, Square } from 'lucide-react'
import { apiFetch } from '@/lib/api'
import { Button } from '@/components/ui/button'
import { MIN_ADMIN_PREFIX } from './ordersHelpers'

interface Job { id: string; status: 'running' | 'done' | 'stopped' | 'error'; sent: number; failed?: number; total: number; speed: number; span_s: number; lag_ms: number; max_lag_ms: number; elapsed_s: number; error: string | null }

const SPEEDS = [0.25, 0.5, 1, 2, 5, 10, 50, 100]
const EXACT_GAP_S = 7 * 86400                      // never shorten a pause: the replay keeps the exact gaps of the file
const dur = (s: number) => (s >= 3600 ? `${Math.floor(s / 3600)} h ${Math.round((s % 3600) / 60)} min` : s >= 90 ? `${Math.round(s / 60)} min` : `${Math.round(s)} s`)
const speedLabel = (v: number) => `${v}×`
const SEL = 'h-8 rounded-lg border border-border bg-surface px-2 text-xs font-bold'

/** "Market day": one click. The orders are stamped from the date/time picked above (the first order gets it, every other order keeps its
 *  distance from the first), then the file is sent to the hub with exactly the pauses the orders have between them. Speed can be changed while it runs. */
export function MarketDay({ sendHub, ready, busy, hasFile, pickedDateTime, stampFrom, onFinished, onTick }: { hub: string; sendHub: string | null | undefined; ready: boolean; busy: boolean; hasFile: boolean; pickedDateTime: string; stampFrom: (dt: Date) => Promise<boolean>; onFinished: () => void; onTick: () => void }) {
  const [job, setJob] = useState<Job | null>(null)
  const [starting, setStarting] = useState(false)
  const lastTick = useRef(0)
  const running = job?.status === 'running'

  useEffect(() => { if (sendHub) void apiFetch<{ job: Job | null }>(`/api/market-day/status?hub_name=${encodeURIComponent(sendHub)}`).then((r) => r.job?.status === 'running' && setJob(r.job)).catch(() => {}) }, [sendHub])

  useEffect(() => {
    if (!running || !sendHub) return
    const h = setInterval(async () => {
      try {
        const r = await apiFetch<{ job: Job | null }>(`/api/market-day/status?hub_name=${encodeURIComponent(sendHub)}`)
        if (!r.job) return
        setJob(r.job)
        if (Date.now() - lastTick.current > 3000) { lastTick.current = Date.now(); onTick() }
        if (r.job.status !== 'running') {
          onFinished()
          if (r.job.status === 'done') toast.success('Market day replay finished', { description: `${r.job.sent.toLocaleString()} messages sent in ${dur(r.job.elapsed_s)}${r.job.failed ? `, ${r.job.failed.toLocaleString()} could not be sent` : ''}${r.job.max_lag_ms > 500 ? ` — the sender fell behind the file's pace by up to ${(r.job.max_lag_ms / 1000).toFixed(1)} s (the hub or the network could not keep up)` : ''}.` })
          else if (r.job.status === 'error') toast.error(`Market day replay stopped: ${r.job.error}`)
          else toast.message('Market day replay stopped', { description: `${r.job.sent.toLocaleString()} of ${r.job.total.toLocaleString()} messages were sent.` })
        }
      } catch { /* keep polling */ }
    }, 700)
    return () => clearInterval(h)
  }, [running, sendHub, onFinished, onTick])

  const start = async () => {
    if (!sendHub || starting) return
    setStarting(true)
    try {
      if (pickedDateTime) { const ok = await stampFrom(new Date(pickedDateTime)); if (!ok) return }    // stamp first, so the replay carries the picked day
      await apiFetch('/api/market-day/start', { method: 'POST', body: { hub_name: sendHub, speed: 1, max_gap_s: EXACT_GAP_S, prefix: MIN_ADMIN_PREFIX } })
      setJob({ id: '', status: 'running', sent: 0, total: 0, speed: 1, span_s: 0, lag_ms: 0, max_lag_ms: 0, elapsed_s: 0, error: null })
    } catch (e) { toast.error((e as Error).message) } finally { setStarting(false) }
  }
  const changeSpeed = async (v: number) => {
    if (!sendHub) return
    setJob((j) => (j ? { ...j, speed: v } : j))
    await apiFetch('/api/market-day/speed', { method: 'POST', body: { hub_name: sendHub, speed: v } }).catch(() => {})
  }
  const stop = async () => { if (sendHub) await apiFetch('/api/market-day/stop', { method: 'POST', body: { hub_name: sendHub } }).catch(() => {}) }

  const pct = job && job.total ? Math.min(100, (100 * job.sent) / job.total) : 0
  return (
    <>
      <span className="min-w-[100px] flex-1">
        <Button variant="outline" disabled={!ready || busy || running || starting || !hasFile} onClick={() => void start()} className="w-full min-w-0 overflow-hidden border-amber-500/60 bg-amber-500/10 text-amber-800 hover:bg-amber-500/20">
          <CalendarClock className="h-3.5 w-3.5" /> {starting ? 'Starting…' : 'Market day'}
        </Button>
      </span>

      {running && job && (
        <div className="basis-full rounded-xl bg-gradient-to-r from-amber-500/10 to-rose-500/10 p-3 ring-1 ring-inset ring-amber-400/40" role="status" aria-live="polite">
          <div className="flex flex-wrap items-center gap-3 text-sm">
            <span className="flex items-center gap-2 font-extrabold text-amber-900"><span className="h-2 w-2 animate-pulse rounded-full bg-rose-500" aria-hidden /> Market day replay</span>
            <span className="font-bold tabular-nums">{job.sent.toLocaleString()} / {job.total.toLocaleString()}</span>
            <span className="text-xs text-gray-600">{dur(job.elapsed_s)} elapsed</span>
            {job.lag_ms > 500 && <span className="rounded-full bg-red-100 px-2 py-0.5 text-[11px] font-bold text-red-800">behind the file's pace by {(job.lag_ms / 1000).toFixed(1)} s</span>}
            <label className="ms-auto flex items-center gap-1.5 text-xs font-semibold"><Gauge className="h-3.5 w-3.5" aria-hidden /> Speed
              <select className={SEL} aria-label="Replay speed" value={job.speed} onChange={(e) => void changeSpeed(Number(e.target.value))}>
                {(SPEEDS.includes(job.speed) ? SPEEDS : [...SPEEDS, job.speed].sort((a, b) => a - b)).map((v) => <option key={v} value={v}>{speedLabel(v)}</option>)}
              </select></label>
            <Button size="sm" variant="danger" onClick={() => void stop()}><Square className="h-3 w-3" /> Stop</Button>
          </div>
          <div className="mt-2 h-1.5 overflow-hidden rounded-full bg-black/10"><div className="h-full rounded-full bg-gradient-to-r from-amber-500 to-rose-500 transition-all" style={{ width: `${pct}%` }} /></div>
        </div>
      )}

    </>
  )
}
