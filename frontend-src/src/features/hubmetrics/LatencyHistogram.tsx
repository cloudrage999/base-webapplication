import { memo } from 'react'
import type { LabMetrics } from './types'

// Log-x latency histogram, three series using the app-wide status palette
// (accepted / rejected / executed) so colour means the same thing here as in
// the tiles, history rows and Distribution pie. Plain SVG: no chart library.
const SERIES = [
  { key: 'accepted', label: 'Accepted 0172', cls: 'fill-st-accepted', dot: 'bg-st-accepted' },
  { key: 'rejected', label: 'Rejected', cls: 'fill-st-rejected', dot: 'bg-st-rejected' },
  { key: 'executed', label: 'Executed 0105', cls: 'fill-st-executed', dot: 'bg-st-executed' },
] as const

const fmt = (ms: number) => (ms >= 1000 ? `${(ms / 1000).toFixed(1)}s` : ms >= 10 ? `${ms.toFixed(0)}ms` : `${ms.toFixed(1)}ms`)

export const LatencyHistogram = memo(function LatencyHistogram({ h, p50, p99 }: { h: LabMetrics['histogram']; p50?: number; p99?: number }) {
  const W = 640
  const H = 180
  const padL = 34
  const padB = 22
  const edges = h.edges_ms
  const nb = edges.length - 1
  if (nb < 1) return <p className="py-10 text-center text-sm text-gray-500">No latency samples yet — send some orders.</p>
  const max = Math.max(1, ...SERIES.flatMap((s) => h[s.key]))
  const bw = (W - padL) / nb
  const lo = Math.log(edges[0])
  const hi = Math.log(edges[nb])
  const xOf = (ms: number) => padL + ((Math.log(Math.max(ms, edges[0])) - lo) / Math.max(1e-9, hi - lo)) * (W - padL)
  const ticks = [0, 0.25, 0.5, 0.75, 1].map((f) => Math.exp(lo + f * (hi - lo)))
  return (
    <div>
      <svg viewBox={`0 0 ${W} ${H}`} className="h-auto w-full" role="img" aria-label="Latency histogram, log scale">
        {[0, 0.5, 1].map((f) => (
          <g key={f}>
            <line x1={padL} x2={W} y1={H - padB - f * (H - padB - 6)} y2={H - padB - f * (H - padB - 6)} stroke="var(--chart-grid)" />
            <text x={padL - 4} y={H - padB - f * (H - padB - 6) + 3} textAnchor="end" className="fill-gray-500 num" fontSize="9">
              {Math.round(f * max).toLocaleString()}
            </text>
          </g>
        ))}
        {SERIES.map((s) =>
          h[s.key].map((c, i) =>
            c > 0 ? (
              <rect
                key={`${s.key}${i}`}
                x={padL + i * bw + 0.5}
                width={Math.max(1, bw - 1)}
                y={H - padB - (c / max) * (H - padB - 6)}
                height={(c / max) * (H - padB - 6)}
                className={s.cls}
                opacity={0.7}
              >
                <title>{`${s.label}: ${c.toLocaleString()} in ${fmt(edges[i])}–${fmt(edges[i + 1])}`}</title>
              </rect>
            ) : null,
          ),
        )}
        {p50 ? (
          <g>
            <line x1={xOf(p50)} x2={xOf(p50)} y1={4} y2={H - padB} stroke="currentColor" strokeDasharray="3 3" className="text-gray-600" />
            <text x={xOf(p50) + 3} y={12} fontSize="9" className="fill-gray-700">p50</text>
          </g>
        ) : null}
        {p99 ? (
          <g>
            <line x1={xOf(p99)} x2={xOf(p99)} y1={4} y2={H - padB} stroke="currentColor" strokeDasharray="3 3" className="text-st-rejected" />
            <text x={xOf(p99) - 3} y={12} fontSize="9" textAnchor="end" className="fill-st-rejected">p99</text>
          </g>
        ) : null}
        {ticks.map((t, i) => (
          <text key={i} x={padL + (i / 4) * (W - padL)} y={H - 6} fontSize="9" textAnchor={i === 0 ? 'start' : i === 4 ? 'end' : 'middle'} className="fill-gray-500 num">
            {fmt(t)}
          </text>
        ))}
      </svg>
      <div className="mt-1 flex flex-wrap gap-3 text-[11px] text-gray-600">
        {SERIES.map((s) => (
          <span key={s.key} className="flex items-center gap-1">
            <span className={`inline-block h-2 w-2 rounded-sm ${s.dot}`} /> {s.label}
          </span>
        ))}
        <span className="text-gray-500">x: time-to-response, log scale · y: responses</span>
      </div>
    </div>
  )
})
