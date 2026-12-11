import { memo, useMemo } from 'react'
import { Chart as ChartJS, CategoryScale, LinearScale, LineElement, PointElement, Tooltip, Legend, Filler, type ChartData, type ChartOptions, type Plugin } from 'chart.js'
import { Line } from 'react-chartjs-2'
import { cssVar, useIsDark } from '@/lib/palette'
import { ChartFrame, TimeSeries3D } from '@/components/charts3d/ChartFrame'

ChartJS.register(CategoryScale, LinearScale, LineElement, PointElement, Tooltip, Legend, Filler)
const compact = new Intl.NumberFormat('en', { notation: 'compact', maximumFractionDigits: 1 })

export interface Series {
  label: string
  color: string
  data: (number | null | undefined)[]
  dash?: boolean
  area?: boolean      // soft gradient under the line (default: on when the chart has at most two series)
}

/** Per-second line chart used by replay, compare, trend and Monitoring.  `upTo` reveals the data progressively
 *  (replay); the x axis keeps its full length so the picture fills in like a recording being played back. */
export interface ChartMarker { t: number; label: string; kind?: string }

const TimelineChart2D = memo(function TimelineChart2D({ series, total, upTo, yTitle, height = 170, labels, logY, markers, cursor, dots }: {
  series: Series[]; total: number; upTo?: number; yTitle?: string; height?: number; labels?: string[]; logY?: boolean
  markers?: ChartMarker[]; cursor?: number; dots?: boolean   // vertical lines: events (file loaded / send started) and the playhead
}) {
  const dark = useIsDark()
  const data: ChartData<'line'> = useMemo(() => ({
    labels: labels ?? Array.from({ length: total }, (_, i) => String(i)),
    datasets: series.map((s) => {
      const area = s.area ?? series.length <= 2
      return {
        label: s.label, borderColor: s.color, borderWidth: 2, borderCapStyle: 'round' as const, borderJoinStyle: 'round' as const,
        pointRadius: (dots ?? (!!labels || total <= 40)) ? 3 : 0, pointHoverRadius: 5, pointBackgroundColor: s.color, pointBorderColor: '#fff', pointBorderWidth: 1.5, tension: 0, cubicInterpolationMode: 'monotone' as const, spanGaps: true,
        borderDash: s.dash ? [5, 4] : undefined, fill: area,
        // vertical gradient: the colour fades out towards the axis
        backgroundColor: (ctx: { chart: ChartJS }) => {
          const { ctx: c, chartArea } = ctx.chart
          if (!area || !chartArea) return s.color + '00'
          const g = c.createLinearGradient(0, chartArea.top, 0, chartArea.bottom)
          g.addColorStop(0, s.color + '55'); g.addColorStop(1, s.color + '04')
          return g
        },
        data: Array.from({ length: total }, (_, i) => (upTo !== undefined && i > upTo ? null : (s.data[i] ?? null))),
      }
    }),
  }), [series, total, upTo, labels, dots])
  const options: ChartOptions<'line'> = useMemo(() => {
    const grid = cssVar('--chart-grid', dark ? '#334155' : '#e5e7eb')
    const tick = cssVar('--muted-foreground', dark ? '#94a3b8' : '#6b7280')
    return {
      animation: false, responsive: true, maintainAspectRatio: false, interaction: { mode: 'index', intersect: false },
      layout: { padding: { top: 4, right: 6 } },
      plugins: {
        legend: { display: series.length > 1, position: 'top', align: 'end', labels: { usePointStyle: true, pointStyle: 'circle', boxWidth: 7, boxHeight: 7, padding: 12, color: tick, font: { size: 11, weight: 600 } } },
        tooltip: { enabled: true, backgroundColor: 'rgba(15,23,42,.94)', titleColor: '#e2e8f0', bodyColor: '#f8fafc', padding: 10, cornerRadius: 10, usePointStyle: true, boxPadding: 4, titleFont: { size: 11 }, bodyFont: { size: 12, weight: 600 } },
      },
      scales: {
        x: { ticks: { color: tick, maxTicksLimit: 8, font: { size: 10 } }, grid: { display: false }, border: { color: grid }, title: labels ? undefined : { display: true, text: 'seconds from start', color: tick, font: { size: 10 } } },
        y: { type: logY ? 'logarithmic' : 'linear', beginAtZero: !logY, ticks: { color: tick, font: { size: 10 }, maxTicksLimit: 5, callback: (v) => (typeof v === 'number' ? compact.format(v) : v) }, grid: { color: grid, tickBorderDash: [3, 4] }, border: { display: false }, title: { display: !!yTitle, text: yTitle, color: tick, font: { size: 10 } } },
      },
    }
  }, [dark, yTitle, series.length, labels, logY])
  const plugin: Plugin<'line'> = useMemo(() => ({
    id: 'marks',
    afterDatasetsDraw(chart) {
      const x = chart.scales.x, y = chart.scales.y
      if (!x || !y || total < 2) return
      const px = (t: number) => { const i = Math.max(0, Math.min(total - 1, Math.floor(t))); const a = x.getPixelForValue(i), b = x.getPixelForValue(Math.min(total - 1, i + 1)); return a + (b - a) * (t - i) }
      const c = chart.ctx
      c.save()
      for (const m of markers ?? []) {
        const X = px(m.t / 1)
        c.strokeStyle = m.kind === 'file' ? '#a855f7' : '#f59e0b'; c.setLineDash([3, 3]); c.lineWidth = 1
        c.beginPath(); c.moveTo(X, y.top); c.lineTo(X, y.bottom); c.stroke()
      }
      if (cursor !== undefined) {
        const X = px(Math.min(cursor, total - 1))
        c.setLineDash([]); c.strokeStyle = '#ef4444'; c.lineWidth = 1.5
        c.beginPath(); c.moveTo(X, y.top); c.lineTo(X, y.bottom); c.stroke()
        // glowing dot where the playhead meets each line
        chart.data.datasets.forEach((ds, di) => {
          const i = Math.min(total - 1, Math.floor(cursor)), v = ds.data[i] as number | null
          if (v === null || v === undefined || !chart.isDatasetVisible(di)) return
          const Y = y.getPixelForValue(v), col = String(ds.borderColor)
          c.setLineDash([]); c.shadowColor = col; c.shadowBlur = 8; c.fillStyle = col
          c.beginPath(); c.arc(X, Y, 3.6, 0, Math.PI * 2); c.fill(); c.shadowBlur = 0
          c.strokeStyle = '#fff'; c.lineWidth = 1.4; c.stroke()
        })
      }
      c.restore()
    },
  }), [markers, cursor, total])
  return <div style={{ height }}><Line data={data} options={options} plugins={[plugin]} /></div>
})

/** 2D (Chart.js) by default; the 2D/3D button swaps in a navigable three.js view of the same series (see components/charts3d). */
export const TimelineChart = memo(function TimelineChart(props: {
  series: Series[]; total: number; upTo?: number; yTitle?: string; height?: number; labels?: string[]; logY?: boolean
  markers?: ChartMarker[]; cursor?: number; dots?: boolean; id: string   // required: every chart keeps its OWN 2D/3D choice under this id
}) {
  const { id, ...rest } = props
  const key = `tl:${id}`
  return (
    <ChartFrame
      id={key}
      label={props.yTitle ?? 'timeline'}
      two={<TimelineChart2D {...rest} />}
      three={() => <TimeSeries3D series={props.series} total={props.total} upTo={props.upTo} labels={props.labels} markers={props.markers} cursor={props.cursor} height={props.height} yTitle={props.yTitle} />}
    />
  )
})
