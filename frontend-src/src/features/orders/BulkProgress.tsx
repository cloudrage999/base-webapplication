import { useEffect, useState } from 'react'
import { Layers, Loader2 } from 'lucide-react'
import { cn } from '@/lib/utils'
import type { BulkLive } from '@/store/live'

// Progress for Send N / Send All. Two layers on one track because the
// backend prepares (allocates counters + stores) the WHOLE job before the
// first order leaves: the pale layer is "prepared", the solid layer is
// "sent", so a 100k job no longer looks frozen at 0 % for seconds.
export function BulkProgress({ bulk, stopping, className }: { bulk: BulkLive; stopping?: boolean; className?: string }) {
  // Re-render once a second so elapsed / rate / ETA keep moving even when no progress message arrives.
  const [, tick] = useState(0)
  useEffect(() => {
    if (!bulk.active) return
    const t = setInterval(() => tick((n) => n + 1), 1000)
    return () => clearInterval(t)
  }, [bulk.active])
  if (!bulk.active) return null
  const total = Math.max(1, bulk.total)
  const prepPct = Math.min(100, Math.round((bulk.prepared / total) * 100))
  const sentPct = Math.min(100, Math.round((bulk.done / total) * 100))
  const elapsed = Math.max(0.001, (Date.now() - bulk.startedAt) / 1000)
  const preparing = bulk.phase === 'preparing'
  const base = bulk.baseDone ?? 0
  const rate = !preparing && bulk.done > base ? (bulk.done - base) / elapsed : 0
  const eta = rate > 0 ? Math.ceil((bulk.total - bulk.done) / rate) : null
  return (
    <div className={cn('rounded-xl border border-border bg-muted/50 p-3', className)} role="group" aria-label="Bulk send progress">
      <div className="mb-1.5 flex flex-wrap items-center justify-between gap-2 text-xs">
        <span className="flex items-center gap-1.5 font-semibold text-gray-800">
          {stopping ? <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden /> : <Layers className="h-3.5 w-3.5 text-st-sent" aria-hidden />}
          {stopping ? 'Stopping after the in-flight chunk…' : preparing ? 'Preparing orders (storing before send)…' : 'Sending to hub…'}
        </span>
        <span className="num text-gray-600">
          {bulk.done.toLocaleString()} / {bulk.total.toLocaleString()} sent
          {rate > 0 && <> · {Math.round(rate).toLocaleString()}/s</>}
          {eta !== null && <> · ~{eta}s left</>}
        </span>
      </div>
      <div
        className="relative h-3 w-full overflow-hidden rounded-full bg-gray-200"
        role="progressbar"
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={preparing ? prepPct : sentPct}
        aria-valuetext={preparing ? `Preparing ${prepPct}%` : `Sent ${sentPct}%`}
      >
        <div className="absolute inset-y-0 start-0 rounded-full bg-st-sent/30 transition-[width] duration-200" style={{ width: `${prepPct}%` }} />
        <div className="absolute inset-y-0 start-0 rounded-full bg-st-sent transition-[width] duration-150" style={{ width: `${sentPct}%` }} />
      </div>
      <div className="num mt-1 flex justify-between text-[11px] text-gray-500">
        <span>Prepared {prepPct}%</span>
        <span className="font-semibold text-gray-700">Sent {sentPct}%</span>
      </div>
    </div>
  )
}
