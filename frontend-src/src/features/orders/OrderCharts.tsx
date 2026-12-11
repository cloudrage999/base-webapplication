import { forwardRef, useMemo } from 'react'
import {
  Chart as ChartJS,
  ArcElement,
  BarElement,
  CategoryScale,
  LinearScale,
  LineElement,
  PointElement,
  Tooltip,
  Legend,
  type ChartData,
  type ChartOptions,
} from 'chart.js'
import { Bar, Line, Pie } from 'react-chartjs-2'
import { cssVar, statusColor, useIsDark } from '@/lib/palette'
import type { OrderStatistics } from '@/types/api'
import { ChartFrame, Donut3D, Bars3D } from '@/components/charts3d/ChartFrame'

ChartJS.register(ArcElement, BarElement, CategoryScale, LinearScale, LineElement, PointElement, Tooltip, Legend)

// Both charts read the app-wide semantic status palette (--st-* variables)
// so they match the tiles / history rows / logs exactly, in either theme.

export function DistributionPie({ stats }: { stats: OrderStatistics }) {
  return (
    <ChartFrame
      id="orders:distribution"
      label="order status distribution"
      two={<DistributionPie2D stats={stats} />}
      three={() => <Donut3D height={400} title="orders" slices={[
        { label: 'Accepted', value: stats.accepted, color: statusColor('accepted') },
        { label: 'Rejected', value: stats.rejected, color: statusColor('rejected') },
        { label: 'Executed', value: stats.executed, color: statusColor('executed') },
        { label: 'Pending', value: stats.pending, color: statusColor('pending') },
      ]} />}
    />
  )
}

function DistributionPie2D({ stats }: { stats: OrderStatistics }) {
  const dark = useIsDark()
  const data: ChartData<'pie'> = useMemo(
    () => ({
      labels: ['Accepted', 'Rejected', 'Executed', 'Pending'],
      datasets: [
        {
          data: [stats.accepted, stats.rejected, stats.executed, stats.pending],
          backgroundColor: [statusColor('accepted'), statusColor('rejected'), statusColor('executed'), statusColor('pending')],
          borderColor: cssVar('--card', '#fff'),
          borderWidth: 2,
        },
      ],
    }),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [stats, dark],
  )
  const options: ChartOptions<'pie'> = useMemo(
    () => ({ plugins: { legend: { position: 'bottom', labels: { boxWidth: 10, font: { size: 11 }, color: cssVar('--chart-text', '#475569') } } } }),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [dark],
  )
  return <div className="relative mx-auto h-[360px] w-full min-w-0 max-w-[460px]"><Pie data={data} options={{ ...options, maintainAspectRatio: false }} aria-label="Order status distribution" role="img" /></div>
}

/** The same four numbers as bars (it has its own 2D / 3D switch, independent of the pie). */
export function DistributionBars({ stats }: { stats: OrderStatistics }) {
  const slices = [
    { label: 'Accepted', value: stats.accepted, color: statusColor('accepted') },
    { label: 'Rejected', value: stats.rejected, color: statusColor('rejected') },
    { label: 'Executed', value: stats.executed, color: statusColor('executed') },
    { label: 'Pending', value: stats.pending, color: statusColor('pending') },
  ]
  return <ChartFrame id="orders:distribution-bars" label="order status bars" two={<DistributionBars2D slices={slices} />} three={() => <Bars3D height={400} title="orders" slices={slices} />} />
}

function DistributionBars2D({ slices }: { slices: { label: string; value: number; color: string }[] }) {
  const dark = useIsDark()
  const data: ChartData<'bar'> = useMemo(() => ({
    labels: slices.map((s) => s.label),
    datasets: [{ data: slices.map((s) => s.value), backgroundColor: slices.map((s) => s.color), borderRadius: 6, maxBarThickness: 64 }],
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }), [slices.map((s) => s.value).join(','), dark])
  const options: ChartOptions<'bar'> = useMemo(() => {
    const text = cssVar('--chart-text', '#475569'), grid = cssVar('--chart-grid', 'rgba(100,116,139,.18)')
    return {
      responsive: true, maintainAspectRatio: false, animation: { duration: 250 },
      plugins: { legend: { display: false } },
      scales: { x: { ticks: { font: { size: 11 }, color: text }, grid: { display: false } }, y: { beginAtZero: true, ticks: { precision: 0, font: { size: 10 }, color: text }, grid: { color: grid } } },
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [dark])
  return <div className="relative h-[360px] w-full min-w-0"><Bar data={data} options={options} aria-label="Order status bars" role="img" /></div>
}

// Dataset order must match what OrdersTab.renderFlowChart() writes:
// 0 = sent, 1 = accepted, 2 = rejected, 3 = executed.
export const FlowLineChart = forwardRef<ChartJS<'line'> | null, object>(function FlowLineChart(_props, ref) {
  const dark = useIsDark()
  const data: ChartData<'line'> = useMemo(() => {
    const ds = (label: string, key: 'sent' | 'accepted' | 'rejected' | 'executed') => ({
      label,
      data: [] as number[],
      borderColor: statusColor(key),
      backgroundColor: statusColor(key, 0.14),
      tension: 0.25,
      pointRadius: 0,
      borderWidth: 2,
    })
    return { labels: [], datasets: [ds('Sent', 'sent'), ds('Accepted', 'accepted'), ds('Rejected', 'rejected'), ds('Executed', 'executed')] }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [dark])
  const options: ChartOptions<'line'> = useMemo(() => {
    const text = cssVar('--chart-text', '#475569')
    const grid = cssVar('--chart-grid', 'rgba(100,116,139,.18)')
    return {
      responsive: true,
      maintainAspectRatio: false,
      animation: false,
      interaction: { mode: 'index', intersect: false },
      scales: {
        x: { ticks: { maxTicksLimit: 8, font: { size: 10 }, color: text }, grid: { display: false } },
        y: { beginAtZero: true, ticks: { precision: 0, font: { size: 10 }, color: text }, grid: { color: grid } },
      },
      plugins: { legend: { position: 'bottom', labels: { boxWidth: 10, font: { size: 11 }, color: text } } },
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [dark])
  return <Line ref={ref as never} data={data} options={options} aria-label="Real-time order flow" role="img" />
})
