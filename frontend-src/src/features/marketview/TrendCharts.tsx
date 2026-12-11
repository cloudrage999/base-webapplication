import { useChartBox } from '@/lib/chartBox'
import { useMemo, useState } from 'react'
import { isGap, type Snap } from './history'
import { ChartFrame, Bars3D, TimeSeries3D } from '@/components/charts3d/ChartFrame'
import { DOWN, UP, compact, fmtClock, fmtPrice, niceTicks, timeTicks, useNow } from './chartKit'

const W0 = 900, H0 = 300, L = 12, R = 66, T = 12, B = 26
const lbl = 'fill-current text-gray-500'

interface Line { name: string; color: string; get: (s: Snap) => number | null; fmt: (v: number) => string }

export const SPREAD_LINES: Line[] = [{
  name: 'Spread (bps)', color: '#7c3aed', fmt: (v) => `${v.toFixed(1)} bps`,
  get: (s) => (s.bid != null && s.ask != null && s.bid + s.ask > 0 ? ((s.ask - s.bid) / ((s.ask + s.bid) / 2)) * 10000 : null),   // relative to the middle price, the usual way
}]
export const PRESSURE_LINES: Line[] = [
  { name: 'Bids (buy quantity)', color: UP, fmt: compact, get: (s) => s.bq },
  { name: 'Asks (sell quantity)', color: DOWN, fmt: compact, get: (s) => s.aq },
]

function Empty({ children }: { children: React.ReactNode }) { return <p className="grid h-48 place-items-center text-center text-xs text-gray-500">{children}</p> }

/** Rows for the plot: at most ~600 buckets so a long visit stays smooth. Each bucket keeps its first and last row AND the rows where the
 *  first series is lowest and highest, so a short spike is never thinned away (every-n-th sampling used to drop them). */
function thin(snaps: Snap[], get: (s: Snap) => number | null, max = 600): Snap[] {
  if (snaps.length <= max * 2) return snaps
  const k = Math.ceil(snaps.length / max), out: Snap[] = []
  for (let i = 0; i < snaps.length; i += k) {
    const b = snaps.slice(i, i + k)
    let lo = b[0], hi = b[0], lv = Infinity, hv = -Infinity
    for (const s of b) { const v = get(s); if (v == null) continue; if (v < lv) { lv = v; lo = s } if (v > hv) { hv = v; hi = s } }
    const keep = [b[0], lo, hi, b[b.length - 1]].filter((s, j, a) => a.indexOf(s) === j).sort((x, y) => x.t - y.t)
    out.push(...keep)
  }
  return out
}

/** A step line (area for one series) over all the time this visit has seen; hover for the exact values. */
export function TrendChart({ snaps, lines }: { snaps: Snap[]; lines: Line[] }) {
  const { W, H, full } = useChartBox(W0, H0); const PW = W - L - R, PH = H - T - B
  const [hover, setHover] = useState<number | null>(null)
  const pts = useMemo(() => thin(snaps, lines[0].get), [snaps, lines])
  const now = useNow(pts.length > 0)
  if (pts.length < 1) return <Empty>Waiting for the first look at the book. Keep live updates on.</Empty>
  const t0 = pts[0].t, t1 = Math.max(pts[pts.length - 1].t, now), dt = Math.max(1000, t1 - t0)       // the line runs on to now, so a quiet book still draws
  const vals = pts.flatMap((s) => lines.map((l) => l.get(s))).filter((v): v is number => v != null)
  if (!vals.length) return <Empty>One side of the book is empty, so there is nothing to draw yet.</Empty>
  let lo = Math.min(0, ...vals), hi = Math.max(...vals)
  if (hi <= lo) hi = lo + 1
  hi += (hi - lo) * 0.08
  const x = (t: number) => L + ((t - t0) / dt) * PW, y = (v: number) => T + PH - ((v - lo) / (hi - lo)) * PH
  // the step line breaks where nobody watched (isGap): holding the old value across that time would invent a flat market
  const path = (l: Line) => {
    let d = '', prev: number | null = null, ps: Snap | null = null
    for (const s of pts) {
      const v = l.get(s); if (v == null) continue
      const brk = ps != null && isGap(ps, s)
      d += prev == null || brk ? `${brk ? `H${x(ps!.t + 2000).toFixed(1)}` : ''}M${x(s.t).toFixed(1)},${y(v).toFixed(1)}` : `H${x(s.t).toFixed(1)}V${y(v).toFixed(1)}`
      prev = v; ps = s
    }
    return prev == null ? '' : d + `H${x(t1).toFixed(1)}`
  }
  const gaps = pts.flatMap((s, i) => (i > 0 && isGap(pts[i - 1], s) ? [[pts[i - 1].t + 2000, s.t] as const] : []))
  const near = hover != null ? pts.reduce((a, s) => (Math.abs(s.t - hover) < Math.abs(a.t - hover) ? s : a), pts[0]) : null
  const area = lines.length === 1 ? path(lines[0]) : ''
  return (
    <div className="relative">
      <svg viewBox={`0 0 ${W} ${H}`} className="h-auto w-full" role="img" aria-label={lines.map((l) => l.name).join(' and ')}
        onPointerMove={(e) => { const r = e.currentTarget.getBoundingClientRect(); const px = ((e.clientX - r.left) / r.width) * W; setHover(t0 + ((px - L) / PW) * dt) }}
        onPointerLeave={() => setHover(null)}>
        {niceTicks(lo, hi, 4).map((v) => (
          <g key={v}><line x1={L} x2={W - R} y1={y(v)} y2={y(v)} style={{ stroke: 'var(--border)' }} /><text x={W - R + 6} y={y(v) + 4} fontSize="11" className={lbl}>{lines[0].fmt(v)}</text></g>
        ))}
        {timeTicks(t0, t1, 6).map((t) => <text key={t} x={x(t)} y={H - 8} fontSize="11" textAnchor="middle" className={lbl}>{fmtClock(t)}</text>)}
        {gaps.map(([a, b]) => <g key={a}><rect x={x(a)} y={T} width={Math.max(1, x(b) - x(a))} height={PH} className="fill-current text-gray-400" fillOpacity=".08" /><title>No data: the book was not watched</title></g>)}
        {area && !gaps.length && <path d={`${area}V${y(lo)}H${x(pts[0].t)}Z`} fill={lines[0].color} fillOpacity=".12" />}
        {lines.map((l) => <path key={l.name} d={path(l)} fill="none" stroke={l.color} strokeWidth="2" strokeLinejoin="round" />)}
        {near && (
          <g pointerEvents="none">
            <line x1={x(near.t)} x2={x(near.t)} y1={T} y2={T + PH} style={{ stroke: 'var(--border)' }} strokeDasharray="4 3" />
            {lines.map((l) => { const v = l.get(near); return v == null ? null : <circle key={l.name} cx={x(near.t)} cy={y(v)} r="4" fill={l.color} stroke="#fff" strokeWidth="1.5" /> })}
          </g>
        )}
      </svg>
      <div className="mt-1 flex flex-wrap items-center gap-x-4 gap-y-1 text-[11px] text-gray-600">
        {lines.map((l) => { const v = near ? l.get(near) : l.get(pts[pts.length - 1]); return <span key={l.name} className="inline-flex items-center gap-1.5"><i className="inline-block h-2 w-2 rounded-full" style={{ background: l.color }} />{l.name}<b className="tabular-nums text-gray-900">{v != null ? l.fmt(v) : '—'}</b></span> })}
        <span className="ms-auto tabular-nums">{near ? fmtClock(near.t) : fmtClock(t1)}</span>
      </div>
    </div>
  )
}

/** The same lines for the 3D ribbons: resampled to equal time steps (the last value is held) so the ribbons share one time axis. */
export function TrendChart3D({ snaps, lines }: { snaps: Snap[]; lines: Line[] }) {
  const { series, total, labels } = useMemo(() => {
    const pts = snaps.filter((s) => lines.some((l) => l.get(s) != null))
    if (pts.length < 1) return { series: [], total: 0, labels: [] as string[] }
    const N = 120, t0 = pts[0].t, dt = Math.max(1, pts[pts.length - 1].t - t0)
    const series = lines.map((l) => {
      const data: number[] = []; let j = 0, cur = 0
      for (let i = 0; i < N; i++) {
        const t = t0 + (i / (N - 1)) * dt
        while (j < pts.length && pts[j].t <= t) { const v = l.get(pts[j]); if (v != null) cur = v; j++ }
        data.push(cur)
      }
      return { label: l.name, color: l.color, data }
    })
    return { series, total: N, labels: [fmtClock(t0), fmtClock(t0 + dt / 2), fmtClock(t0 + dt)] }
  }, [snaps, lines])
  if (!series.length) return <Empty>Waiting for the first look at the book. Keep live updates on.</Empty>
  return <TimeSeries3D series={series} total={total} labels={labels} height={320} />
}

export function SpreadChart({ snaps }: { snaps: Snap[] }) {
  return <ChartFrame id="mv:spread" label="Spread over time" two={<TrendChart snaps={snaps} lines={SPREAD_LINES} />} three={() => <TrendChart3D snaps={snaps} lines={SPREAD_LINES} />} />
}
export function PressureChart({ snaps }: { snaps: Snap[] }) {
  return <ChartFrame id="mv:pressure" label="Bids and asks over time" two={<TrendChart snaps={snaps} lines={PRESSURE_LINES} />} three={() => <TrendChart3D snaps={snaps} lines={PRESSURE_LINES} />} />
}

/** Volume at price: the resting quantity at the price levels nearest to the middle, buys green and sells red. */
function useLevels(snap: Snap | undefined, n: number) {
  return useMemo(() => {
    if (!snap) return []
    const mid = snap.bid != null && snap.ask != null ? (snap.bid + snap.ask) / 2 : (snap.last ?? snap.bid ?? snap.ask ?? 0)
    return snap.lv.map(([p, q]) => ({ p, q })).sort((a, b) => Math.abs(a.p - mid) - Math.abs(b.p - mid)).slice(0, n).sort((a, b) => b.p - a.p)
  }, [snap, n])
}
function ProfileBars({ levels }: { levels: { p: number; q: number }[] }) {
  const { W, H, full } = useChartBox(W0, H0)
  if (!levels.length) return <Empty>Nothing rests in the book.</Empty>
  const rows = levels, mx = Math.max(...rows.map((r) => Math.abs(r.q))) || 1
  const rh = full ? Math.max(12, (H - 16) / rows.length) : Math.min(22, (H - T - B + 10) / rows.length)
  return (
    <svg viewBox={`0 0 ${W} ${Math.max(120, rows.length * rh + 16)}`} className="h-auto w-full" role="img" aria-label="Volume at price">
      {rows.map((r, i) => {
        const w = (Math.abs(r.q) / mx) * (W - 200), c = r.q > 0 ? UP : DOWN
        return (
          <g key={r.p} transform={`translate(0 ${8 + i * rh})`}>
            <text x={84} y={rh * 0.68} textAnchor="end" fontSize="11" className={lbl}>{fmtPrice(r.p)}</text>
            <rect x={96} y={1} width={Math.max(2, w)} height={rh - 3} rx={3} fill={c} fillOpacity=".82"><title>{`${fmtPrice(r.p)}: ${compact(Math.abs(r.q))} ${r.q > 0 ? 'buy' : 'sell'}`}</title></rect>
            <text x={100 + Math.max(2, w)} y={rh * 0.68} fontSize="11" className="fill-current font-semibold">{compact(Math.abs(r.q))}</text>
          </g>
        )
      })}
    </svg>
  )
}
export function VolumeAtPrice({ snaps }: { snaps: Snap[] }) {
  const { W, H, full } = useChartBox(W0, H0); const PW = W - L - R, PH = H - T - B
  const levels = useLevels(snaps[snaps.length - 1], 24)
  return (
    <ChartFrame id="mv:profile" label="Volume at price" two={<ProfileBars levels={levels} />}
      three={() => levels.length ? <Bars3D slices={[...levels.slice(Math.max(0, Math.floor(levels.length / 2) - 7), Math.floor(levels.length / 2) + 7)].map((r) => ({ label: fmtPrice(r.p), value: Math.abs(r.q), color: r.q > 0 ? '#16a34a' : '#dc2626' }))} /> : <Empty>Nothing rests in the book.</Empty>} />
  )
}
